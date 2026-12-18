"""Archive display options never change the member passed to the worker."""

import re
from pathlib import Path

from PySide6.QtWidgets import QComboBox, QInputDialog, QLineEdit

VOLUME = re.compile(r"(?i)(?:\.(?:7z|zip|tar)\.\d{3,5}|\.part\d{1,5}\.rar|\.[zr]\d\d)$")


def volume_notice(path):
    name = Path(path).name
    match = VOLUME.search(name)
    if not match:
        return ""
    suffix = match.group()
    digits = re.search(r"\d+(?=\.rar$|$)", suffix, re.IGNORECASE)
    first = "0" if suffix.lower().startswith(".r") else "1"
    part = (
        suffix[: digits.start()]
        + first.zfill(len(digits.group()))
        + suffix[digits.end() :]
    )
    first_name = name[: match.start()] + part
    if suffix.lower().startswith(".r"):
        first_name = name[: match.start()] + ".rar"
    elif re.fullmatch(r"\.z\d{2}", suffix, re.IGNORECASE):
        first_name = name[: match.start()] + ".zip"
    missing = not Path(path).with_name(first_name).is_file()
    return (
        "Split archive. "
        + (f"Missing {first_name}. " if missing else "")
        + "Quick View reads only this volume. Join the parts in an archive manager to preview all files."
    )


def controls(window, listing, kinds):
    data = window._archive_data
    rows = data["rows"]
    inspector = window._shell.inspector
    inspector.section("Browse")
    category = QComboBox()
    category.setAccessibleName("File Type")
    category.setObjectName("archiveType")
    category.addItems(["All Types", *sorted(set(kinds.values()))])
    inspector._add(category)
    encoding = QComboBox()
    encoding.setObjectName("archiveEncoding")
    encoding.setAccessibleName("Filename Encoding")
    encoding.addItem("Automatic Encoding", "")
    for label, code in (
        ("Western", "cp1252"),
        ("Cyrillic", "cp866"),
        ("Japanese", "cp932"),
        ("Chinese", "gbk"),
        ("Korean", "cp949"),
        ("UTF-8", "utf-8"),
    ):
        encoding.addItem(label, code)
    if listing.get("tool") == "zipfile":
        inspector._add(encoding)
    else:
        encoding.setParent(category)
        encoding.hide()
    legacy = set(listing.get("legacy_names", ()))

    def apply():
        if window._archive_data is not data:
            return
        code = encoding.currentData()
        labels = {}
        filtered = []
        for name, size, directory, packed, encrypted in rows:
            if category.currentIndex() and (
                directory or kinds[name] != category.currentText()
            ):
                continue
            label = name
            if code and name in legacy:
                try:
                    label = name.encode("cp437").decode(code)
                except UnicodeError:
                    pass
            labels[name] = label
            filtered.append((name, size, directory, packed, encrypted))
        data["filtered"] = filtered
        data["labels"] = labels
        window._set_archive_mode(window._shell.current_mode)

    encoding.currentIndexChanged.connect(apply)
    category.currentIndexChanged.connect(apply)


def unlock_listing(window, path, mime):
    job = {}
    if ask_password(window, job) and window.current_path == path:
        window.clear_content()
        window.show_archive(path, mime, job["password"])


def ask_password(window, job):
    data = window._archive_data
    path = window.current_path
    password, accepted = QInputDialog.getText(
        window, "Encrypted File", "Archive Password", QLineEdit.Password
    )
    if (
        not accepted
        or not password
        or window._archive_data is not data
        or window.current_path != path
    ):
        return False
    if len(password.encode()) > 1024 or any(char in password for char in "\n\r\0"):
        window.notify("Use a single-line password up to 1,024 bytes.", "failure")
        return False
    job["password"] = password
    return True
