# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.

import array
import json
import logging
import os
import shutil
import socket
import struct
import subprocess
import sys

from PySide6.QtCore import QDeadlineTimer, QObject, QSocketNotifier, QTimer

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECKOUT = os.path.dirname(os.path.dirname(APP_DIR))
WORKER_HELPER = os.path.join(APP_DIR, "workers/preview.py")

# Sanity bound on one frame of a helper's stdout stream. The largest a
# legitimate frame gets is a screen-sized raw image — 21 MB on a 4K panel —
# so anything past this is a broken or hostile helper.
MAX_FRAME_BYTES = 64 * 1024 * 1024

log = logging.getLogger("quickview")

# ---------------------------------------------------------------- sandbox

_warned_no_bwrap = False
_bwrap_path = ...  # ... = not looked up yet; None = not installed


def find_bwrap() -> str | None:
    """shutil.which("bwrap"), resolved once — every render asked before."""
    global _bwrap_path
    if _bwrap_path is ...:
        _bwrap_path = shutil.which("bwrap")
    return _bwrap_path


def _font_binds() -> list:
    """Read-only binds that let Qt find fonts *and* their prebuilt cache.

    Without these the jail has no /etc/fonts, so fontconfig rebuilds its
    index on every single spawn: measured 583 ms vs 148 ms for a one-page
    PDF. /etc/fonts alone is worse than neither (749 ms) — it turns on the
    scan without supplying the cache that makes it cheap — so the config
    is only bound when a cache is there to go with it.
    """
    # The jail runs with --clearenv and HOME=/tmp, so fontconfig looks for
    # a user cache in /tmp/.cache/fontconfig — binding ~/.cache/fontconfig
    # at its real path leaves it invisible in there, which is how a system
    # with no /var/cache/fontconfig ended up with /etc/fonts and no usable
    # cache: the 749 ms worst case above.
    caches = []
    if os.path.isdir("/var/cache/fontconfig"):
        caches.append(("/var/cache/fontconfig", "/var/cache/fontconfig"))
    user = os.path.expanduser("~/.cache/fontconfig")
    if os.path.isdir(user):
        caches.append((user, "/tmp/.cache/fontconfig"))
    if not caches or not os.path.isdir("/etc/fonts"):
        return []
    binds = ["--ro-bind", "/etc/fonts", "/etc/fonts"]
    for src, dest in caches:
        binds += ["--ro-bind", src, dest]
    return binds


def _toplevel_binds() -> list:
    """Recreate the host's /lib, /lib64, /bin, /sbin inside the jail.

    Only /usr is bound, so the loader's own path has to be rebuilt. Where
    these point differs per distro — /lib64 -> usr/lib on Arch, but
    usr/lib64 on Fedora and Debian, where guessing "usr/lib" leaves the
    jail with no ld.so and every helper dies before main() — so copy the
    host's real link target rather than assume one. A distro that never
    merged /usr has these as real directories: bind those read-only.
    """
    flags = []
    for path in ("/lib", "/lib64", "/bin", "/sbin"):
        if os.path.islink(path):
            flags += ["--symlink", os.readlink(path), path]
        elif os.path.isdir(path):
            flags += ["--ro-bind", path, path]
    return flags


def sandbox_flags(bwrap: str) -> list:
    """The jail every helper runs in: read-only /usr + this app dir, no
    network, no writes, no capabilities, its own everything."""
    return [
        bwrap,
        "--ro-bind", "/usr", "/usr",
        *_toplevel_binds(),
        "--proc", "/proc",
        "--dev", "/dev",
        "--tmpfs", "/tmp",
        "--ro-bind", CHECKOUT, CHECKOUT,
        *_font_binds(),
        # The loader's cache of where libraries live. Without it a library
        # found only through /etc/ld.so.conf.d (Fedora's pipewire libjack,
        # which ffprobe links) cannot be loaded. A list of paths, no more.
        *(["--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache"]
          if os.path.exists("/etc/ld.so.cache") else []),
        "--unshare-all",
        "--cap-drop", "ALL",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--setenv", "QT_QPA_PLATFORM", "offscreen",
        "--setenv", "HOME", "/tmp",
        "--setenv", "XDG_RUNTIME_DIR", "/tmp",
    ]


# --------------------------------------------------------- worker pool
# The jail costs ~3 ms; importing PySide6 in the helper costs ~150 ms. So
# the helper is booted *before* it is needed and parked on a socket, and the
# file reaches it as a file descriptor (SCM_RIGHTS) rather than a bind
# mount — the jail then needs no access to the user's filesystem at all.
#
# Isolation is unchanged from the old throwaway helpers: a worker handles
# one file and exits. What changed is who waits for the boot — a spare, not
# the user.

WORKER_SPARES = 2
JOB_TIMEOUT_MS = 20000
MEDIA_HELPER = os.path.join(APP_DIR, "workers/media.py")


def build_worker_command(fd: int) -> list | None:
    """bwrap command for a warm worker, or None when we must refuse.

    Note what is *not* here: no --ro-bind of any user file. The worker sees
    /usr, this app dir and fonts, and gets its file as a descriptor.
    """
    helper = [sys.executable, WORKER_HELPER, str(fd)]
    bwrap = find_bwrap()
    if bwrap:
        return sandbox_flags(bwrap) + ["--"] + helper
    if os.environ.get("QUICKVIEW_ALLOW_UNSANDBOXED") == "1":
        return helper
    global _warned_no_bwrap
    if not _warned_no_bwrap:
        _warned_no_bwrap = True
        log.warning(
            "bwrap not found — refusing to decode untrusted files "
            "(install bubblewrap, or set QUICKVIEW_ALLOW_UNSANDBOXED=1 "
            "to accept the risk)"
        )
    return None


class Worker:
    """A booted, idle, jailed process waiting for its one job."""

    def __init__(self, proc, sock):
        self.proc = proc
        self.sock = sock
        self.err = bytearray()
        # Drained from the moment it is spawned, not from the moment it is
        # given a job: a spare that chatters during Qt's boot (a broken font
        # cache, QT_LOGGING_RULES) would otherwise fill the 64 KiB pipe
        # buffer and block before it ever reads its request.
        self._errnotifier = QSocketNotifier(
            proc.stderr.fileno(), QSocketNotifier.Type.Read
        )
        self._errnotifier.activated.connect(self._drain_err)

    def _drain_err(self):
        try:
            chunk = os.read(self.proc.stderr.fileno(), 4096)
        except OSError:
            self._errnotifier.setEnabled(False)
            return
        if not chunk:
            self._errnotifier.setEnabled(False)
            return
        # Bounded: a hostile file can make Qt chatter indefinitely and we
        # only ever log the first few hundred characters.
        if len(self.err) < 4096:
            self.err += chunk

    def kill(self):
        self._errnotifier.setEnabled(False)
        for close in (self.sock.close, self.proc.kill):
            try:
                close()
            except OSError:
                pass
        try:
            # Reap it. SIGKILL is already delivered, so this returns at once;
            # skipping the wait would leave one zombie per preview behind in
            # a daemon that runs for weeks.
            self.proc.wait(timeout=2)
        except (subprocess.TimeoutExpired, OSError):
            log.warning("worker %d would not die", self.proc.pid)
        try:
            self.proc.stderr.close()
        except OSError:
            pass


class WorkerPool:
    """Keeps a couple of workers pre-booted so a preview never waits."""

    def __init__(self):
        self._spares = []
        self._closed = False

    def prime(self):
        """Top the pool back up. Cheap: fork+exec returns immediately and
        the Qt import happens in the child while the user reads."""
        while not self._closed and len(self._spares) < WORKER_SPARES:
            w = self._spawn()
            if w is None:
                return  # refused (no bwrap) — callers fall back
            self._spares.append(w)

    def take(self) -> Worker | None:
        if self._closed:
            return None
        while self._spares:
            w = self._spares.pop(0)
            if w.proc.poll() is None:  # still alive
                QTimer.singleShot(0, self.prime)
                return w
            log.debug("discarding dead spare worker")
            w.kill()
        w = self._spawn()  # pool was empty or stale — pay the boot cost
        QTimer.singleShot(0, self.prime)
        return w

    def shutdown(self):
        self._closed = True  # A queued prime() may still run on the next Qt turn.
        for w in self._spares:
            w.kill()
        self._spares.clear()

    def _spawn(self) -> Worker | None:
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        cmd = build_worker_command(child.fileno())
        if cmd is None:
            parent.close()
            child.close()
            return None
        try:
            os.set_inheritable(child.fileno(), True)
            proc = subprocess.Popen(
                cmd,
                pass_fds=(child.fileno(),),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
        except OSError as exc:
            log.warning("worker spawn failed: %s", exc)
            parent.close()
            child.close()
            return None
        finally:
            child.close()
        return Worker(proc, parent)


def build_media_worker_command(fd: int) -> list | None:
    """Jail for the media player: the standard one plus an audio socket.

    Playing sound is the single capability the media worker has that the
    render workers don't. PipeWire (and its PulseAudio shim) are reached
    through sockets under the real XDG_RUNTIME_DIR, so they are bound into
    the jail's /tmp, which is where its XDG_RUNTIME_DIR points. Everything
    else — the filesystem, the network, the user's files — stays shut off.
    """
    helper = [sys.executable, MEDIA_HELPER, str(fd)]
    bwrap = find_bwrap()
    if not bwrap:
        if os.environ.get("QUICKVIEW_ALLOW_UNSANDBOXED") == "1":
            return helper
        return None
    run_dir = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    audio = []
    for name in ("pipewire-0", "pulse"):
        src = os.path.join(run_dir, name)
        if os.path.exists(src):
            audio += ["--ro-bind", src, f"/tmp/{name}"]
    if os.path.isdir("/etc/pipewire"):
        audio += ["--ro-bind", "/etc/pipewire", "/etc/pipewire"]
    if not audio:
        log.warning("no PipeWire/PulseAudio socket found — preview is muted")
    return sandbox_flags(bwrap) + audio + ["--"] + helper


class SandboxJob(QObject):
    """One file parsed by one jailed worker, asynchronously.

    on_frame(payload) fires per frame as it arrives (so PDF page 1 shows
    while page 2 renders); on_done(ok, error) fires exactly once. Frames are
    length-prefixed the same way the standalone helpers stream them.
    """

    def __init__(self, pool, path, job, on_frame, on_done, parent=None,
                 timeout_ms: int = JOB_TIMEOUT_MS):
        super().__init__(parent)
        self._on_frame = on_frame
        self._on_done = on_done
        self._buf = bytearray()
        self.header = {}  # the worker's reply header: {"ok": ..., "count": N}
        self._header = None
        self._err = bytearray()
        self._done = False
        # Set by the worker's end-of-stream marker. Without it, a worker
        # that dies halfway looks exactly like one that finished.
        self._complete = False
        self._worker = pool.take()
        if self._worker is None:
            QTimer.singleShot(0, self, lambda: self._finish(False, "sandbox refused"))
            return

        try:
            flags = os.O_RDONLY | os.O_CLOEXEC
            if job.get("hover"):
                flags |= os.O_NONBLOCK | os.O_NOFOLLOW
            fd = os.open(path, flags | os.O_NONBLOCK if job.get("op") == "compare" else flags)
        except OSError as exc:
            self._worker.kill()
            self._worker = None
            # Bound now: Python unbinds exc when the except block ends, so a
            # lambda reading it later raised NameError and never finished.
            reason = str(exc)
            QTimer.singleShot(0, self, lambda: self._finish(False, reason))
            return

        sock = self._worker.sock
        self._notifier = QSocketNotifier(
            sock.fileno(), QSocketNotifier.Type.Read, self
        )
        self._notifier.activated.connect(self._readable)
        # stderr is drained by the Worker itself, from spawn time.
        # Keep the inactivity watchdog even when a total budget is configured.
        self._watchdog = QTimer(self)
        self._watchdog.setSingleShot(True)
        self._watchdog.timeout.connect(
            lambda: self._finish(False, "timed out")
        )
        # apply_settings replaces the mapping on reload.
        from qv.app.window import SETTINGS
        limit_ms = SETTINGS["worker_timeout_s"] * 1000
        self._deadline = QDeadlineTimer(limit_ms) if limit_ms else None
        self._timeout_ms = min(timeout_ms, limit_ms or timeout_ms)
        self._watchdog.start(self._timeout_ms)

        fds = array.array("i", [fd])
        try:
            extra = "merge_path" if job.get("op") == "craft_export" else "second_path"
            if extra in job:
                job = job.copy()
                fds.append(os.open(job.pop(extra), os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK))
            payload = json.dumps(dict(job, memory_mb=SETTINGS["worker_memory_mb"])).encode()
            sock.sendmsg(
                [struct.pack(">I", len(payload))],
                [(socket.SOL_SOCKET, socket.SCM_RIGHTS, fds)],
            )
            sock.sendall(payload)
        except OSError as exc:
            reason = str(exc)
            QTimer.singleShot(0, self, lambda: self._finish(False, reason))
        finally:
            for sent in fds:
                os.close(sent)  # the worker holds its own copy now

    # ------------------------------------------------------------ reading
    def _readable(self):
        if self._done:
            return
        try:
            chunk = self._worker.sock.recv(1 << 16)
        except OSError as exc:
            self._finish(False, str(exc))
            return
        if not chunk:  # worker exited
            if self._complete:
                self._finish(True)
            elif self._header is None:
                self._finish(False, "worker closed the socket")
            else:
                # Frames arrived but the end marker never did: the worker
                # died partway (a page it could not render, a kill). Saying
                # "ok" here is what let a PDF that stopped at page 7 of 50
                # be reported as a complete render.
                self._finish(False, "worker stopped before finishing")
            return
        remaining = self._deadline.remainingTime() if self._deadline is not None else self._timeout_ms
        if remaining <= 0:
            self._finish(False, "timed out")
            return
        self._watchdog.start(min(self._timeout_ms, remaining))
        self._buf += chunk
        while len(self._buf) >= 4:
            (n,) = struct.unpack(">I", self._buf[:4])
            if n > MAX_FRAME_BYTES:
                self._finish(False, f"absurd frame length {n}")
                return
            if len(self._buf) < 4 + n:
                return
            payload = bytes(self._buf[4:4 + n])
            del self._buf[:4 + n]
            if self._header is not None and n == 0:
                self._complete = True  # end-of-stream marker
                continue
            if self._header is None:
                try:
                    header = json.loads(payload)
                    if (not isinstance(header, dict) or not isinstance(header.get("ok"), bool)
                            or (header["ok"] and (type(header.get("count")) is not int or header["count"] < 0))
                            or not isinstance(header.get("error", ""), str)):
                        raise ValueError
                except (ValueError, RecursionError):
                    self._finish(False, "malformed worker header")
                    return
                self.header = self._header = header
                if not header["ok"]:
                    self._finish(False, header.get("error", "failed"))
                    return
                continue
            self._on_frame(payload)

    def _finish(self, ok: bool, error: str = ""):
        if self._done:
            return
        self._done = True
        self.cancel()
        if not ok and self._err:
            error = f"{error}: " + self._err.decode(
                "utf-8", errors="replace"
            ).strip()[:500]
        self._on_done(ok, error)
        # One job object per preview *and* per prefetch would otherwise pile
        # up as children of the window for the life of a daemon that runs
        # for weeks. Queued, so it outlives the callback above.
        self.deleteLater()

    def cancel(self):
        """Stop listening and kill the worker. Safe to call twice."""
        if self._done and self._worker is None:
            return  # already torn down; the C++ side may be gone with it
        self._done = True
        for attr in ("_notifier", "_watchdog"):
            obj = getattr(self, attr, None)
            if obj is not None:
                obj.setEnabled(False) if isinstance(
                    obj, QSocketNotifier
                ) else obj.stop()
        if self._worker is not None:
            self._err = self._worker.err  # collected since it was spawned
            self._worker.kill()
            self._worker = None
        # Also covers a job cancelled from outside, which never reaches
        # _finish. deleteLater() twice is harmless.
        self.deleteLater()
