"""Explicit desktop actions for reviewed local files."""

import html
import os
import re
import shlex
import shutil
import stat
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from qv.preview import views


def _identity(window, path):
    if path in window._member_of or window._snapshot or window._scratch_path:
        return None
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISREG(st.st_mode):
        return st.st_dev, st.st_ino, st.st_size, st.st_ctime_ns


def _action(window, shell, path, label, argv, confirm=False):
    original = _identity(window, path)
    if not original:
        return
    button = shell.bar.add_button(label, label)
    button.setFixedWidth(button.fontMetrics().horizontalAdvance(label) + 26)
    button.setStyleSheet(
        f"QPushButton#barBtn {{background:{shell.theme['accent']}; color:{shell.theme['accent_text']}; font-weight:600;}}"
    )
    if not argv:
        button.setDisabled(True)
        button.setToolTip("No compatible desktop application found.")
        return

    def start():
        if (
            confirm
            and QMessageBox.question(
                window,
                "Run Script",
                f"<p>Run <b>{html.escape(path)}</b> with {html.escape(argv[-2])} in your default terminal?</p>"
                "<p>This runs outside the preview sandbox with your account’s permissions. Only run scripts you trust.</p>",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        if window._shell is not shell or original != _identity(window, path):
            window.notify("File changed. Reopen the preview first.", "failure")
            return
        window._launch(argv, path, dismiss=False)

    button.clicked.connect(start)


def script(window, shell, path, text):
    interpreters = {
        ".sh": "sh",
        ".bash": "bash",
        ".zsh": "zsh",
        ".fish": "fish",
        ".py": "python3",
        ".rb": "ruby",
        ".pl": "perl",
    }
    default = interpreters.get(Path(path).suffix.lower())
    if not default:
        return
    if text.startswith("#!"):
        words = text[2:256].split("\n", 1)[0].split()
        if words and words[0] == "/usr/bin/env":
            words = words[1:]
        if len(words) != 1 or os.path.basename(words[0]) not in interpreters.values():
            return
        default = os.path.basename(words[0])
    interpreter = next(
        (
            p
            for p in ("/bin/" + default, "/usr/bin/" + default)
            if os.access(p, os.X_OK)
        ),
        None,
    )
    if not interpreter:
        return
    terminal = _terminal()
    _action(
        window,
        shell,
        path,
        "Run Script",
        terminal and [*terminal, interpreter, "%f"],
        True,
    )


def _terminal():
    return next(
        (
            args
            for args in (
                ["xdg-terminal-exec", "--hold", "--"],
                ["konsole", "--hold", "-e"],
                ["x-terminal-emulator", "-e"],
            )
            if shutil.which(args[0])
        ),
        [],
    )


def package(window, shell, path, doc):
    fields = {str(k): str(v) for k, v in doc["rows"] if v and v != "(none)"}
    name = fields.pop("Name", None) or fields.pop("Package", None) or Path(path).stem
    summary = fields.pop("Summary", None) or fields.pop("Description", None)
    c = shell.theme
    page = QWidget()
    page.setStyleSheet(f"background:{c['bg']};")
    layout = QVBoxLayout(page)
    layout.setContentsMargins(30, 28, 30, 28)
    layout.setSpacing(14)

    def label(value, style):
        item = QLabel(value)
        item.setTextFormat(Qt.PlainText)
        item.setTextInteractionFlags(Qt.TextSelectableByMouse)
        item.setWordWrap(True)
        item.setStyleSheet(style)
        layout.addWidget(item)

    from PySide6.QtGui import QIcon

    ext = Path(path).suffix.lower()
    names = {
        ".rpm": "application-x-rpm",
        ".deb": "application-vnd.debian.binary-package",
    }
    icon = QIcon.fromTheme(names.get(ext, "application-vnd.flatpak"))
    if icon.isNull():
        from PySide6.QtGui import QColor, QPainter, QPixmap

        badge = QPixmap(96, 96)
        badge.fill(Qt.transparent)
        with QPainter(badge) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c["accent"]))
            painter.drawRoundedRect(2, 2, 92, 92, 18, 18)
            painter.setPen(QColor(c["accent_text"]))
            font = painter.font()
            font.setBold(True)
            font.setPixelSize(32)
            painter.setFont(font)
            painter.drawText(
                badge.rect(),
                Qt.AlignCenter,
                {".rpm": "RPM", ".deb": "DEB"}.get(ext, "FP"),
            )
        icon = QIcon(badge)
    shell.bar._icon.setPixmap(icon.pixmap(22, 22))
    pic = QLabel()
    pic.setPixmap(icon.pixmap(54, 54))
    layout.addWidget(pic)
    shell.bar.set_stats(
        [
            ("Format", doc["kind"]),
            ("Version", fields.get("Version")),
            ("Architecture", fields.get("Arch") or fields.get("Architecture")),
            ("Size", views.human_size(os.path.getsize(path))),
        ]
    )
    label(
        doc["kind"] + "   /   SOFTWARE PACKAGE",
        f"color:{c['text_dim']}; font-weight:600;",
    )
    label(name, f"font-size:24px;font-weight:700;color:{c['text']};")
    if summary:
        label(summary, f"font-size:15px;color:{c['text']};")
    if fields.get("Size", "").isdecimal() and len(fields["Size"]) < 20:
        fields["Installed Size"] = views.human_size(int(fields.pop("Size")))
    shell.inspector.clear()
    shell.inspector.section("Package")
    shell.inspector.kv("File Size", views.human_size(os.path.getsize(path)))
    for key, value in fields.items():
        if key in (
            "Arch",
            "Architecture",
            "Version",
            "Release",
            "License",
            "Installed Size",
        ):
            shell.inspector.kv(key, value)
        label(
            key + "     " + value,
            f"background:{c['bg_alt']};color:{c['text']};padding:10px 14px;border-radius:7px;",
        )
    layout.addStretch()
    scroll = QScrollArea()
    scroll.setFrameShape(QScrollArea.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setWidget(page)
    manager = next(
        (
            args
            for args in (
                ["plasma-discover", "--local-filename", "%f"],
                ["gnome-software", "--local-filename", "%f"],
            )
            if shutil.which(args[0])
        ),
        None,
    )
    _action(window, shell, path, "Install", manager)
    if ext in (".rpm", ".deb"):
        terminal = ["sudo", "dnf" if ext == ".rpm" else "apt", "install", path]
        inline = ["pkcon", "--plain", "--noninteractive", "install-local", path]
    else:
        terminal = [
            "flatpak",
            "install",
            "--user",
            "--from" if ext == ".flatpakref" else "--bundle",
            path,
        ]
        inline = [*terminal[:-1], "--noninteractive", "--assumeyes", path]
    install_controls(window, shell, path, inline, terminal)
    return scroll


def project_command(folder):
    from qv.app.window import SETTINGS
    from qv.desktop import config
    from qv.preview.properties import sample

    for name in ("install.sh", "install", "Makefile", "makefile", "GNUmakefile"):
        path = folder / name
        if config.sensitive(str(path), SETTINGS):
            continue
        data = sample(path)
        if not data or b"\0" in data:
            continue
        if name.lower().endswith("makefile"):
            if re.search(rb"(?m)^install[ \t]*:", data):
                return path, ["make", "-f", str(path), "install"]
        elif name == "install.sh" or data.startswith(
            (b"#!/bin/sh", b"#!/bin/bash", b"#!/usr/bin/env bash")
        ):
            return path, [
                "/bin/sh" if data.startswith(b"#!/bin/sh") else "/bin/bash",
                str(path),
            ]
    return None


def clone_command(url, folder):
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.query
            or parts.fragment
            or not re.fullmatch(r"https://[a-zA-Z0-9.:_-]+/[a-zA-Z0-9._/-]+", url)
        ):
            return None
    except ValueError:
        return None
    name = parts.path.rstrip("/").split("/")[-1].removesuffix(".git")
    if not name or name.startswith("."):
        return None
    dest = folder / name
    if os.path.lexists(dest):
        return None
    return [
        "git",
        "-c",
        "protocol.allow=never",
        "-c",
        "protocol.https.allow=always",
        "clone",
        "--progress",
        "--",
        url,
        str(dest),
    ], dest


def _confirm(window, shell, cmd, cwd, warning):
    if getattr(window, "_install_process", None):
        window.notify("Another installation or download is running.", "info")
        return False
    approved = QMessageBox.question(
        window,
        "Review Command",
        f"{warning}<p>Working folder<br><b>{html.escape(str(cwd))}</b></p><pre>{html.escape(shlex.join(cmd))}</pre>",
        QMessageBox.Yes | QMessageBox.No,
        QMessageBox.No,
    )
    return approved == QMessageBox.Yes and window._shell is shell


def _run(window, shell, cmd, cwd, dest=None):
    from PySide6.QtCore import QProcess
    from PySide6.QtWidgets import QPlainTextEdit, QProgressBar

    previous = getattr(shell, "install_panel", None)
    if previous:
        previous.hide()
        previous.deleteLater()
    panel = shell.install_panel = QWidget()
    row = QVBoxLayout(panel)
    state = QLabel("Cloning Repository…" if dest else "Installing…")
    row.addWidget(state)
    bar = QProgressBar()
    bar.setObjectName("installProgress")
    bar.setRange(0, 0)
    bar.setTextVisible(False)
    bar.setFixedHeight(6)
    bar.setStyleSheet(f"QProgressBar::chunk {{background:{shell.theme['accent']};}}")
    row.addWidget(bar)
    log = QPlainTextEdit()
    log.setReadOnly(True)
    log.setMaximumBlockCount(100)
    log.setFixedHeight(76)
    log.setAccessibleName("Command Output")
    row.addWidget(log)
    shell.layout().insertWidget(shell.layout().indexOf(shell.path_bar), panel)
    # The user's confirmed process outlives navigation to a different preview.
    process = window._install_process = QProcess(window)
    process.setWorkingDirectory(str(cwd))
    process.setProcessChannelMode(QProcess.MergedChannels)
    process.setStandardInputFile(QProcess.nullDevice())

    def read():
        data = (
            bytes(process.readAllStandardOutput())
            .decode(errors="replace")
            .replace("\r", "\n")
        )
        if window._shell is shell and data:
            log.appendPlainText(data[-8192:].rstrip())
            pc = re.findall(r"\b(\d{1,3})%", data)
            if pc:
                bar.setRange(0, 100)
                bar.setValue(min(99, int(pc[-1])))

    def finish(ok):
        if window._install_process is not process:
            return
        read()
        window._install_process = None
        process.deleteLater()
        title = "Clone" if dest else "Installation"
        message = title + (" complete" if ok else " failed")
        if window._shell is not shell:
            window.notify(message, "success" if ok else "failure")
            return
        bar.setRange(0, 100)
        bar.setValue(100 if ok else 0)
        state.setText(message)
        if ok and dest:
            open_btn = QPushButton("Open Project")
            open_btn.clicked.connect(lambda: window.show_files([str(dest)]))
            row.addWidget(open_btn)
        close = QPushButton("Close Output")
        close.clicked.connect(panel.hide)
        row.addWidget(close)

    process.readyReadStandardOutput.connect(read)
    process.finished.connect(
        lambda code, status: finish(code == 0 and status == QProcess.NormalExit)
    )
    process.errorOccurred.connect(
        lambda error: finish(False) if error == QProcess.FailedToStart else None
    )
    process.start(cmd[0], cmd[1:])


def install_controls(window, shell, path, inline, terminal):
    path = str(path)
    original = _identity(window, path)
    if not original:
        return
    insp = shell.inspector
    insp.section("Installation")
    insp.field(
        shlex.join(terminal),
        lambda: window._copy_text(shlex.join(terminal), "Command copied"),
    )
    cwd = Path(path).parent

    def start(external):
        cmd = terminal if external else inline
        if not _confirm(
            window,
            shell,
            cmd,
            cwd,
            "Install only from a source you trust. This command runs outside the preview sandbox and can change your system.",
        ):
            return
        if _identity(window, path) != original:
            window.notify("File changed. Reopen the preview first.", "failure")
            return
        if external:
            window._launch([*_terminal(), *cmd], path, dismiss=False)
        else:
            _run(window, shell, cmd, cwd)

    for label, cmd, external in (
        ("Install Here", inline, False),
        ("Install in Terminal", terminal, True),
    ):
        btn = insp._add(QPushButton(label))
        btn.setObjectName("inspAction")
        program = cmd[1] if cmd[0] == "sudo" else cmd[0]
        btn.setEnabled(
            bool(
                shutil.which(cmd[0])
                and shutil.which(program)
                and (not external or _terminal())
            )
        )
        if not btn.isEnabled():
            btn.setToolTip(
                "Requires " + program + (" and a terminal" if external else "")
            )
        btn.clicked.connect(lambda _, ext=external: start(ext))


def projects(window, shell, path):
    from PySide6.QtWidgets import QInputDialog

    folder = Path(path)
    if (
        window._snapshot
        or window._scratch_path
        or path in window._member_of
        or folder.is_symlink()
    ):
        return

    def clone():
        url, ok = QInputDialog.getText(
            window, "Clone Repository", "HTTPS Repository URL"
        )
        if not ok:
            return
        result = clone_command(url.strip(), folder)
        if not result:
            window.notify(
                "Use an HTTPS repository URL with a new folder name.", "failure"
            )
            return
        cmd, dest = result
        if _confirm(
            window,
            shell,
            cmd,
            folder,
            "Download this repository? Installation requires a separate confirmation.",
        ) and not os.path.lexists(dest):
            _run(window, shell, cmd, folder, dest)

    if shutil.which("git") and os.access(path, os.W_OK):
        btn = shell.inspector._add(QPushButton("Clone Repository…"))
        btn.setObjectName("inspAction")
        btn.clicked.connect(clone)
    if detected := project_command(folder):
        target, cmd = detected
        install_controls(window, shell, target, cmd, cmd)
