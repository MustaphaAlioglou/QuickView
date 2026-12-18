"""Controls shared by source, log and document previews."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QComboBox, QWidget


class LogTimeline(QWidget):
    def __init__(self, bins, edit):
        super().__init__()
        self.setObjectName("logTimeline")
        self.setAccessibleName("Log Timeline")
        self.setFixedHeight(48)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.bins = bins
        self.edit = edit
        self.index = 0
        self.peak = max(sum(row[1:]) for row in bins)
        self.describe()

    def paintEvent(self, event):
        p = QPainter(self)
        step = self.width() / len(self.bins)
        for i, row in enumerate(self.bins):
            x = round(i * step)
            y = self.height() - 4
            for amount, colour in zip(
                row[1:], ("#ed6a65", "#dcaa55", "#4e9ede", "#9295a5")
            ):
                if amount:
                    height = max(2, round(amount * 38 / self.peak))
                    y -= height
                    p.fillRect(x, y, max(1, int(step) - 1), height, QColor(colour))
            if i == self.index:
                p.fillRect(
                    x, self.height() - 2, int(step), 2, QColor(self.edit.theme["text"])
                )

    def describe(self):
        line, errors, warnings, info, debug = self.bins[self.index]
        text = f"Line {line} · {errors} errors · {warnings} warnings · {info} info · {debug} debug"
        self.setToolTip(text)
        self.setAccessibleDescription(text)
        self.update()

    def mouseMoveEvent(self, event):
        self.index = min(
            len(self.bins) - 1,
            max(0, int(event.position().x() * len(self.bins) / max(1, self.width()))),
        )
        self.describe()

    def mousePressEvent(self, event):
        self.mouseMoveEvent(event)
        self.edit.go_to_line(self.bins[self.index][0])

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Left, Qt.Key_Right):
            self.index = (
                self.index + (1 if event.key() == Qt.Key_Right else -1)
            ) % len(self.bins)
            self.describe()
            self.edit.go_to_line(self.bins[self.index][0])
        else:
            super().keyPressEvent(event)


def log_controls(window, shell, edit, path, page):
    if not isinstance(page, dict):
        return
    start, end, size = (page.get(k) for k in ("start", "end", "size"))
    if (
        not all(type(n) is int for n in (start, end, size))
        or not 0 <= start <= end <= size
    ):
        return
    insp = shell.inspector
    insp.section("Log Page")
    insp.note(f"Bytes {start:,}–{end:,} of {size:,}")
    from qv.app.window import SETTINGS

    timeline = page.get("timeline")
    if SETTINGS.get("log_timeline", "on") == "on" and isinstance(timeline, list):
        bins = [
            b
            for b in timeline[:32]
            if isinstance(b, list)
            and len(b) == 5
            and all(type(n) is int and 0 <= n <= edit.blockCount() for n in b)
            and b[0]
            and any(b[1:])
        ]
        if bins:
            insp._add(LogTimeline(bins, edit))
    levels = QComboBox()
    levels.setAccessibleName("Log Level")
    levels.addItems(["All", "Errors", "Warnings", "Info", "Debug"])
    levels.setCurrentText(str(page.get("level", "All")))
    insp._add(levels)

    def load(**position):
        if window._shell is shell:
            window.show_text(path, log_page=dict(position, level=levels.currentText()))

    levels.currentTextChanged.connect(lambda _: load(start=start))
    actions = []
    if start:
        actions += [
            ("Beginning", lambda: load(start=0)),
            ("Earlier", lambda: load(end=start)),
        ]
    if end < size:
        actions += [("Later", lambda: load(start=end)), ("Latest", load)]
    lines = page.get("errors")
    errors = (
        [n for n in lines if type(n) is int and 1 <= n <= edit.blockCount()]
        if isinstance(lines, list)
        else []
    )
    if errors:

        def jump(back):
            here = edit.textCursor().blockNumber() + 1
            if back:
                target = next((n for n in reversed(errors) if n < here), errors[-1])
            else:
                target = next((n for n in errors if n > here), errors[0])
            edit.go_to_line(target)

        insp.note(
            f"{len(errors):,}{'+' if len(errors) == 10000 else ''} errors on this page"
        )
        actions += [
            ("Previous Error", lambda: jump(True)),
            ("Next Error", lambda: jump(False)),
        ]
    if actions:
        insp.file_actions(actions, None)
    if end == size:
        edit.go_to_line(edit.blockCount())


def _rules():
    from pathlib import Path

    from PySide6.QtCore import QSettings

    from qv.desktop.config import CONFIG_DIR

    return QSettings(str(Path(CONFIG_DIR) / "languages.ini"), QSettings.IniFormat)


def language_rule(path):
    from pathlib import Path

    path = Path(path)
    rules = _rules()
    for scope, key in (("name", path.name), ("extension", path.suffix.lower())):
        alias = rules.value(f"{scope}/{key}") if key else None
        if isinstance(alias, str) and 0 < len(alias) <= 64:
            return alias, scope
    return None, "automatic"


def open_as(window, language, scope):
    from pathlib import Path

    from qv.app.window import SETTINGS

    path = Path(window.current_path)
    if scope != "once" and SETTINGS["privacy_mode"] != "on":
        rules = _rules()
        key = (
            f"name/{path.name}"
            if scope == "name"
            else f"extension/{path.suffix.lower()}"
        )
        if language:
            rules.setValue(key, language)
        else:
            rules.remove(key)
        rules.sync()
        if rules.status() != rules.Status.NoError:
            window.notify("Could not save the language choice.", "error")
            return
    window.show_text(str(path), language=language if scope == "once" else None)


def choose_language(window):
    from pathlib import Path

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout

    from qv.app.window import SETTINGS

    try:
        from pygments.lexers import get_all_lexers
    except ImportError:
        window.notify("Install Pygments to choose a language.", "error")
        return
    dialog = QDialog(window)
    dialog.setWindowTitle("Open As")
    form = QFormLayout(dialog)
    languages = QComboBox()
    languages.addItem("Automatic", "")
    for name, aliases, *_ in sorted(get_all_lexers(plugins=False)):
        if aliases:
            languages.addItem(name, aliases[0])
    languages.setEditable(True)
    languages.setInsertPolicy(QComboBox.NoInsert)
    languages.completer().setFilterMode(Qt.MatchContains)
    scopes = QComboBox()
    scopes.addItem("This Preview", "once")
    if SETTINGS["privacy_mode"] != "on":
        path = Path(window.current_path)
        scopes.addItem(path.name, "name")
        if path.suffix:
            scopes.addItem("*" + path.suffix.lower(), "extension")
    form.addRow("&Language", languages)
    form.addRow("&Apply To", scopes)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    languages.lineEdit().selectAll()
    path = window.current_path
    if dialog.exec() and path == window.current_path:
        index = languages.findText(languages.currentText(), Qt.MatchFixedString)
        if index >= 0:
            open_as(window, languages.itemData(index), scopes.currentData())
        else:
            window.notify("Choose a language from the list.", "error")
    dialog.deleteLater()


def timestamp(text, duration):
    import re

    if not re.fullmatch(
        r"(?:[0-9]{1,5}:){0,2}[0-9]{1,7}(?:\.[0-9]{1,3})?", text.strip()
    ):
        return None
    parts = [float(n) for n in text.split(":")]
    if any(n >= 60 for n in parts[1:]):
        return None
    ms = round(1000 * sum(n * 60**i for i, n in enumerate(reversed(parts))))
    return ms if ms <= duration else None


def go_to(window):
    from PySide6.QtWidgets import QInputDialog, QSpinBox, QStackedWidget

    from qv.media import inspector

    edit = window._code_view
    controls = window._media_controls
    if edit is not None:
        line, ok = QInputDialog.getInt(
            window,
            "Go to Line",
            "Line",
            edit.textCursor().blockNumber() + 1,
            1,
            edit.blockCount(),
        )
        if ok and edit is window._code_view:
            body = window._shell.body()
            if isinstance(body, QStackedWidget) and body.currentWidget() is not edit:
                window._shell.activate_mode(
                    "Source" if body.indexOf(edit) else "Formatted"
                )
            edit.go_to_line(line)
    elif window._page_scroll and window._pdf_labels:
        scroll = window._page_scroll
        page, ok = QInputDialog.getInt(
            window, "Go to Page", "Page", 1, 1, len(window._pdf_labels)
        )
        if ok and scroll is window._page_scroll:
            if window.current_kind == "pdf" and window._shell:
                window._shell.activate_mode("Pages")
            window.scroll_to_page(page - 1)
    elif controls and controls.get("seek"):
        value, ok = QInputDialog.getText(window, "Go to Time", "Seconds or HH:MM:SS")
        if ok and controls is window._media_controls:
            position = timestamp(value, controls["state"]["duration"])
            if position is not None:
                inspector.seek(window, position)
            else:
                window.notify("Enter a time within this file.", "error")
    elif window._shell:
        for picker in window._shell.findChildren(QSpinBox):
            if picker.accessibleName() == "Page":
                picker.setFocus()
                picker.selectAll()
                return


_POSITION_LIMIT = 40


def _position_file():
    import os
    from pathlib import Path

    state = os.environ.get("XDG_STATE_HOME")
    base = (
        Path(state)
        if state and os.path.isabs(state)
        else Path.home() / ".local" / "state"
    )
    return base / "quickview" / "positions.json"


def _saved_positions():
    import json
    import re

    try:
        with _position_file().open("rb") as stream:
            records = json.loads(stream.read(8192))
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(records, dict) or len(records) > _POSITION_LIMIT:
        return {}
    return {
        key: value
        for key, value in records.items()
        if re.fullmatch("[0-9a-f]{64}", key)
        and type(value) is int
        and 0 <= value <= 2**31 - 1
    }


def _record(positions, key, value):
    positions.pop(key, None)
    positions[key] = value
    if len(positions) > _POSITION_LIMIT:
        del positions[next(iter(positions))]


def track_position(window, view, path, mode):
    import hashlib
    import os

    from PySide6.QtCore import QTimer

    from qv.app.window import SETTINGS

    if (
        SETTINGS.get("reading_position") not in ("on", "persist")
        or SETTINGS["privacy_mode"] == "on"
        or window._snapshot
        or window._scratch_path
        or path in window._member_of
    ):
        return
    try:
        st = os.stat(path)
    except OSError:
        return
    identity = (mode, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    key = hashlib.sha256(repr(identity).encode()).hexdigest()
    bar = view.verticalScrollBar()
    persist = SETTINGS["reading_position"] == "persist"
    window._reading = key, bar, persist
    saved = window._positions.get(key)
    if saved is None and persist:
        saved = _saved_positions().get(key)
    if saved:
        QTimer.singleShot(0, bar, lambda: bar.setValue(saved))


def remember_position(window):
    from qv.app.window import SETTINGS

    reading = getattr(window, "_reading", None)
    window._reading = None
    if SETTINGS["privacy_mode"] == "on" or SETTINGS.get("reading_position") not in (
        "on",
        "persist",
    ):
        window._positions.clear()
    elif reading:
        key, bar, persist = reading
        _record(window._positions, key, bar.value())
        if persist and SETTINGS["reading_position"] == "persist":
            import json

            from qv.desktop.integrations import atomic_write

            positions = _saved_positions()
            _record(positions, key, bar.value())
            try:
                atomic_write(_position_file(), json.dumps(positions))
            except OSError:
                pass  # Session resume still works on a read-only home.


def syntax_style(settings, dark):
    style = settings.get("code_dark" if dark else "code_light", "auto")
    return settings["code_style"] if style == "auto" else style


def profiles(raw):
    import json
    import re

    from qv.desktop import config

    if not isinstance(raw, str) or len(raw) > 16384:
        return {}
    try:
        profiles = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    if not isinstance(profiles, dict):
        return {}
    clean = {}
    for language, values in profiles.items():
        if not isinstance(values, dict) or not 0 < len(language) <= 96:
            continue
        overrides = {}
        for key, value in values.items():
            if (
                key == "code_style"
                and isinstance(value, str)
                and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value)
                or key == "code_weight"
                and value in config._CHOICES["code_weight"]
            ):
                overrides[key] = value
            elif (
                key in ("code_size", "code_indent", "code_spacing")
                and type(value) is int
            ):
                low, high = config._SETTINGS[key][-2:]
                if low <= value <= high:
                    overrides[key] = value
        if overrides:
            clean[language] = overrides
    return clean


def reading_options(settings):
    from qv.desktop import config

    return {
        k: settings[k]
        for k, rule in config._SETTINGS.items()
        if rule[0] == "markdown" and k in settings
    }
