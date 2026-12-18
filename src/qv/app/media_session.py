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
import mmap
import os
import socket
import struct
import subprocess

from PySide6.QtCore import QObject, QSocketNotifier, QTimer
from PySide6.QtGui import QImage

from qv.app.worker_pool import MAX_FRAME_BYTES, build_media_worker_command

# Frame slots the media worker cycles through in shared memory.
MEDIA_SLOTS = 2

log = logging.getLogger("quickview")


class MediaSession(QObject):
    """A jailed QMediaPlayer, driven over a socket.

    The daemon holds no decoder: it sends transport commands, receives
    status, and blits frames the worker has written into shared memory.
    """

    def __init__(self, window, path, max_w, max_h, handlers):
        super().__init__(window)
        self._handlers = handlers
        self._buf = bytearray()
        self._alive = False
        self._mm = None
        self.slot_bytes = max_w * max_h * 4

        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        cmd = build_media_worker_command(child.fileno())
        if cmd is None:
            parent.close()
            child.close()
            QTimer.singleShot(
                0, lambda: handlers["error"]("sandbox refused (no bwrap)")
            )
            return
        try:
            media_fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
        except OSError as exc:
            parent.close()
            child.close()
            reason = str(exc)  # exc is unbound once the except block ends
            QTimer.singleShot(0, lambda: handlers["error"](reason))
            return

        # A memfd is the frame transport: an anonymous shared buffer that
        # crosses the jail as a descriptor, so it works with --unshare-ipc
        # (SysV/POSIX shared memory would not).
        frame_fd = os.memfd_create("quickview-frames")
        os.ftruncate(frame_fd, self.slot_bytes * MEDIA_SLOTS)
        self._mm = mmap.mmap(frame_fd, self.slot_bytes * MEDIA_SLOTS)

        try:
            os.set_inheritable(child.fileno(), True)
            self._proc = subprocess.Popen(
                cmd,
                pass_fds=(child.fileno(),),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            for fd in (media_fd, frame_fd):
                os.close(fd)
            parent.close()
            child.close()
            reason = str(exc)  # exc is unbound once the except block ends
            QTimer.singleShot(0, lambda: handlers["error"](reason))
            return
        finally:
            child.close()

        self._sock = parent
        self._alive = True
        self._notifier = QSocketNotifier(
            parent.fileno(), QSocketNotifier.Type.Read, self
        )
        self._notifier.activated.connect(self._readable)

        # apply_settings replaces the mapping on reload.
        from qv.app.window import SETTINGS
        job = json.dumps({
            "op": "media", "max_w": max_w, "max_h": max_h,
            "slot_bytes": self.slot_bytes,
            "volume": SETTINGS.get("media_volume", 100) / 100,
            "autoplay": SETTINGS.get("media_autoplay", "on") == "on",
            "subtitles": SETTINGS.get("media_subtitles") == "on",
            "artwork": SETTINGS.get("media_artwork", "on") == "on",
        }).encode()
        try:
            parent.sendmsg(
                [struct.pack(">I", len(job))],
                [(
                    socket.SOL_SOCKET, socket.SCM_RIGHTS,
                    array.array("i", [media_fd, frame_fd]),
                )],
            )
            parent.sendall(job)
        except OSError as exc:
            reason = str(exc)  # exc is unbound once the except block ends
            QTimer.singleShot(0, lambda: handlers["error"](reason))
        finally:
            os.close(media_fd)
            os.close(frame_fd)  # the worker and our mmap keep it alive

    # ------------------------------------------------------------ control
    def send(self, msg: dict):
        if not self._alive:
            return
        payload = json.dumps(msg).encode()
        try:
            self._sock.sendall(struct.pack(">I", len(payload)) + payload)
        except OSError:
            self.stop()

    def stop(self):
        if not self._alive:
            return
        self._alive = False
        self._notifier.setEnabled(False)
        try:
            self._sock.close()
        except OSError:
            pass
        try:
            self._proc.kill()
        except OSError:
            pass
        try:
            # Bounded, like Worker.kill(): SIGKILL is already delivered, so
            # this normally returns at once — but a worker wedged in an
            # uninterruptible read on a stalled mount must not take the
            # window, the shortcuts and the IPC socket down with it.
            self._proc.wait(timeout=2)
        except (subprocess.TimeoutExpired, OSError):
            log.warning("media worker %d would not die", self._proc.pid)
        if self._mm is not None:
            self._mm.close()
            self._mm = None

    # ------------------------------------------------------------ reading
    def _readable(self):
        if not self._alive:
            return
        try:
            chunk = self._sock.recv(1 << 16)
        except OSError as exc:
            self._handlers["error"](str(exc))
            self.stop()
            return
        if not chunk:
            self.stop()
            self._handlers["error"]("player exited")
            return
        self._buf += chunk
        while len(self._buf) >= 4:
            (n,) = struct.unpack(">I", self._buf[:4])
            if n > MAX_FRAME_BYTES or len(self._buf) < 4 + n:
                if n > MAX_FRAME_BYTES:
                    self.stop()
                return
            try:
                msg = json.loads(bytes(self._buf[4:4 + n]))
            except ValueError:
                self.stop()
                return
            del self._buf[:4 + n]
            self._dispatch(msg)

    def _dispatch(self, msg: dict):
        kind = msg.get("t")
        if kind == "frame":
            img = self.read_frame(msg)
            if img is not None:
                self._handlers["frame"](img)
        elif kind in self._handlers:
            self._handlers[kind](msg)

    def read_frame(self, msg: dict):
        """Copy one frame out of shared memory as a QImage."""
        if self._mm is None:
            return None
        try:
            slot, w, h = int(msg["slot"]), int(msg["w"]), int(msg["h"])
            stride = int(msg["stride"])
        except (KeyError, TypeError, ValueError):
            return None
        if not 0 <= slot < MEDIA_SLOTS:
            return None  # no such slot to release either
        img = self._copy_frame(slot, w, h, stride)
        # The slot is free for the worker to fill again — either because
        # the pixels are copied out, or because the frame was rejected and
        # there is nothing left to preserve. Until this ack lands, the
        # worker holds off, so a daemon busy with layout can no longer be
        # handed a slot whose contents have already been replaced.
        self.send({"t": "ack", "slot": slot})
        return img

    def _copy_frame(self, slot: int, w: int, h: int, stride: int):
        # The worker is untrusted, so every number is checked before it
        # reaches QImage: a frame claiming w=100000, h=1, stride=4 passes a
        # size check on stride * h alone and then reads far past the slot.
        if w <= 0 or h <= 0:
            return None
        if stride < w * 4:  # Format_RGB32: four bytes a pixel, minimum
            return None
        need = stride * h
        if need <= 0 or need > self.slot_bytes:
            return None
        # Copied, not wrapped: the worker fills this slot again as soon as
        # it is acked, and QImage would still be pointing at it.
        off = slot * self.slot_bytes
        data = bytes(self._mm[off:off + need])
        if len(data) < need:  # a short mmap slice would be read past, too
            return None
        return QImage(data, w, h, stride, QImage.Format.Format_RGB32).copy()
