"""Local file details and explicit, non-recursive access changes."""

import os
import stat

from PySide6.QtCore import QFileInfo, QStorageInfo, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QWidget,
)

from qv.preview.views import human_size


def show(window, insp, path, scan=None):
    try:
        st = os.lstat(path)
    except OSError:
        return
    info = QFileInfo(path)
    folder = stat.S_ISDIR(st.st_mode)
    insp.section("Properties")
    insp.kv("Name", info.fileName() or "/")
    insp.kv(
        "Type",
        "Folder"
        if folder
        else "Symbolic Link"
        if info.isSymLink()
        else window.mime_db.mimeTypeForFile(
            path, window.mime_db.MatchMode.MatchExtension
        ).comment(),
    )
    insp.field(path, lambda: window._copy_path(path))
    if scan:
        prefix = "" if scan["complete"] else "≥ "
        insp.kv("Size", prefix + human_size(scan["total"]))
        insp.kv(
            "Contents", f"{scan.get('files', 0):,} files · {scan['folders']:,} folders"
        )
        if "allocated" in scan:
            insp.kv("On Disk", prefix + human_size(scan["allocated"]))
    elif not folder:
        insp.kv("Size", human_size(st.st_size))
        insp.kv("On Disk", human_size(st.st_blocks * 512))
    for key, stamp in (
        ("Created", info.birthTime()),
        ("Modified", info.lastModified()),
        ("Accessed", info.lastRead()),
    ):
        if stamp.isValid():
            insp.kv(key, stamp.toString("d MMM yyyy, HH:mm:ss"))
    disk = QStorageInfo(info.absoluteFilePath())
    if disk.isReady() and disk.isValid():
        insp.kv("File System", bytes(disk.fileSystemType()).decode(errors="replace"))
        insp.kv("Mount", disk.rootPath())
        insp.kv("Device", bytes(disk.device()).decode(errors="replace"))
        if disk.bytesTotal() > 0:
            insp.kv(
                "Free",
                f"{human_size(disk.bytesAvailable())} of {human_size(disk.bytesTotal())}",
            )
    insp.section("Permissions")
    insp.kv("Owner", info.owner() or str(st.st_uid))
    insp.kv("Group", info.group() or str(st.st_gid))
    mode = insp._add(QLabel(stat.filemode(st.st_mode)))
    if (
        not (folder or stat.S_ISREG(st.st_mode))
        or st.st_uid != os.geteuid()
        or st.st_mode & 0o7000
        or path in window._member_of
        or window._snapshot
        or window._scratch_path
        or window.current_kind == "protected"
    ):
        return
    grid = QGridLayout(insp._add(QWidget()))
    grid.setContentsMargins(0, 0, 0, 0)
    apply = insp._add(QPushButton("Apply Permissions"))
    apply.setObjectName("inspAction")
    apply.setEnabled(False)
    boxes = {}

    def chosen():
        return sum(bit for bit, box in boxes.items() if box.isChecked())

    for col, permission in enumerate(("Read", "Write", "Execute"), 1):
        grid.addWidget(QLabel(permission), 0, col, Qt.AlignCenter)
        for row, who in enumerate(("Owner", "Group", "Other"), 1):
            if col == 1:
                grid.addWidget(QLabel(who), row, 0)
            bit = 1 << (9 - 3 * (row - 1) - col)
            box = boxes[bit] = QCheckBox()
            box.setAccessibleName(f"{who} {permission}")
            box.setChecked(bool(st.st_mode & bit))
            grid.addWidget(box, row, col, Qt.AlignCenter)
            box.toggled.connect(
                lambda: apply.setEnabled(chosen() != stat.S_IMODE(st.st_mode))
            )

    def change():
        nonlocal st
        import html

        requested = chosen()
        if (
            QMessageBox.question(
                window,
                "Change Permissions",
                f"Change <b>{html.escape(path)}</b> from {st.st_mode & 0o777:03o} to {requested:03o}?<br>Only this item will change.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        if (
            window.current_path != path
            or window._shell is None
            or window._shell.inspector is not insp
        ):
            return
        try:
            fd = os.open(path, os.O_PATH | os.O_NOFOLLOW)
            try:
                now = os.fstat(fd)
                if not os.path.samestat(st, now) or st.st_ctime_ns != now.st_ctime_ns:
                    window.notify("Item changed. Reopen the preview first.", "failure")
                    return
                # Pin the inode, including for files with no current read permission.
                os.chmod(f"/proc/self/fd/{fd}", requested)
                st = os.fstat(fd)
            finally:
                os.close(fd)
        except OSError as exc:
            window.notify(str(exc), "failure")
            return
        mode.setText(stat.filemode(st.st_mode))
        apply.setEnabled(False)
        window.notify("Permissions updated", "success")

    apply.clicked.connect(change)


def sample(path):
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            if stat.S_ISREG(os.fstat(fd).st_mode):
                return os.read(fd, 16384)
        finally:
            os.close(fd)
    except OSError:
        return None
