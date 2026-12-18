"""First-run setup and the QuickView Settings window."""
import configparser
from contextlib import suppress
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from xml.etree import ElementTree as ET

from PySide6.QtCore import Qt, QDir, QEvent, QProcess, QTemporaryDir, QTimer, QSize, QUrl
from PySide6.QtGui import (QColor, QDesktopServices, QFontDatabase, QIcon, QKeySequence,
                           QPalette, QPixmap, QShortcut, QTextCursor)
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDialog, QFormLayout,
    QFileDialog, QFrame, QGridLayout, QHBoxLayout, QKeySequenceEdit, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QStackedWidget,
    QSizePolicy, QStyledItemDelegate, QVBoxLayout, QWidget,
)

if not __package__:
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from qv.app import profiles
from qv.desktop import code_themes
from qv.desktop import config
from qv.artcraft import craft
from qv.desktop.dolphin_follow import desktop_accessibility
from qv.desktop import integrations as fm
from qv.preview import engines
from qv.desktop import theme
from qv.desktop import settings_ui
from qv.app.settings_diagnostics import (
    engine_report, office_layout, show_diagnostics as show_diagnostics, support_checks,
)
from qv.app.settings_samples import CODE, SAMPLES, make_sample, sample_image

ERRORS = (OSError, ValueError, ET.ParseError, configparser.Error)
KEYS = {"find_key": "Find", "fullscreen_key": "Full Screen", "source_key": "Source",
        "pin_key": "Pin", "scratchpad_key": "Scratchpad"}


def command(*args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=2).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def startup_state():
    return command("systemctl", "--user", "is-enabled", "quickview.service")


def set_startup(enabled):
    try:
        subprocess.run(["systemctl", "--user", "enable" if enabled else "disable",
                        "quickview.service"], capture_output=True, check=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Could not change startup. Check the Quick View user service.") from exc


def apply_settings(changes, staged_themes, *, shortcuts, startup, enable_access):
    with fm.transaction() as undo:
        for theme_id in staged_themes.keys() & {changes.get("shiki_theme"), changes.get("panel_theme")}:
            target = code_themes.directory() / (theme_id + ".json")
            with fm.replacing(target, undo):
                fm.atomic_write(target, json.dumps(staged_themes[theme_id]))
        if shortcuts is not None:
            fm.apply(*shortcuts, rollback=undo)
        path = Path(config.CONFIG_FILE).resolve()
        if changes or not path.exists():
            with fm.replacing(path, undo):
                config.save(changes, path)
        if startup is not None:
            set_startup(startup)
            undo.callback(set_startup, not startup)
        if enable_access and not desktop_accessibility(enable=True):
            raise ValueError("Could not enable desktop accessibility. Retry or uncheck it to continue.")


def shiki_installed():
    node = shutil.which("node", path=os.defpath)
    version = command(node, "--version") if node else ""
    major = version.lstrip("v").split(".")[0]
    return (major.isdigit() and int(major) >= 20
            and (fm.ROOT / "shiki/node_modules/shiki/package.json").is_file())


def default_manager():
    desktop = command("xdg-mime", "query", "default", "inode/directory").lower()
    if desktop == "com.system76.cosmicfiles.desktop":
        desktop = "cosmic-files"
    for name, executable in fm.MANAGERS.items():
        if executable in desktop and shutil.which(executable):
            if name == "PCManFM" and "pcmanfm-qt" in desktop:
                continue
            return name
    return None


def note(text):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setObjectName("note")
    label.setWordWrap(True)
    return label


class Settings(QDialog):
    def __init__(self, setup=False):
        super().__init__()
        self.setup = setup
        self.setWindowTitle("Quick View Setup" if setup else "Quick View Settings")
        self.setObjectName("preferences")
        self.resize(960, 720)
        self.values = config.load(config.CONFIG_FILE)
        self.fields = {}
        self.staged_themes = {}
        self.saved_themes = []
        for path in sorted(code_themes.directory().glob("vs-*.json")):
            if code_themes.CUSTOM.fullmatch(path.stem) and (data := code_themes.resolve(path.stem)):
                self.saved_themes.append((data["name"], path.stem))
        self.managers = {}
        self.samples = None
        self.state = fm.state()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        row = QHBoxLayout()
        row.setSpacing(0)
        outer.addLayout(row, 1)
        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(214)
        sidebar = QVBoxLayout(rail)
        sidebar.setContentsMargins(12, 15, 10, 10)
        sidebar.setSpacing(12)
        row.addWidget(rail)
        self.nav = QListWidget()
        self.nav.setAccessibleName("Setup Steps" if setup else "Settings Sections")
        self.nav.setObjectName("nav")
        self.nav.setIconSize(QSize(30, 30))
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.pages = QStackedWidget()
        body = QVBoxLayout()
        row.addLayout(body, 1)
        header = QFrame()
        header.setObjectName("header")
        top = QHBoxLayout(header)
        top.setContentsMargins(24, 12, 18, 12)
        self.heading = QLabel()
        self.heading.setObjectName("heading")
        top.addWidget(self.heading, 1)
        self.reset = QPushButton("Reset Section")
        self.reset.setObjectName("reset")
        self.reset.setToolTip("Restore the defaults for these fields. Choose Apply to save.")
        self.reset.clicked.connect(self.reset_section)
        top.addWidget(self.reset)
        body.addWidget(header)
        body.addWidget(self.pages, 1)
        if not setup:
            self.search = QLineEdit()
            palette = self.search.palette()
            base = palette.color(QPalette.Base).name()
            ink = theme.readable(palette.color(QPalette.PlaceholderText).name(),
                                 {"bg": base, "bg_alt": base, "text": palette.color(QPalette.Text).name()})
            palette.setColor(QPalette.PlaceholderText, QColor(ink))
            self.search.setPalette(palette)
            self.search.setObjectName("search")
            self.search.setPlaceholderText("Search Settings")
            self.search.setAccessibleName("Search Settings")
            self.search.setClearButtonEnabled(True)
            self.search_icon = self.search.addAction(QIcon(), QLineEdit.LeadingPosition)
            self.search_icon.triggered.connect(self.search.setFocus)
            self.results = QListWidget()
            self.results.setAccessibleName("Search Results")
            self.results.setObjectName("results")
            self.results.setWordWrap(True)
            self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.results.hide()
            sidebar.addWidget(self.search)
            sidebar.addWidget(self.results)
            self.search.textChanged.connect(self.find_settings)
            self.results.itemClicked.connect(self.open_result)
            self.search.installEventFilter(self)
            self.results.installEventFilter(self)
            self.nav.viewport().installEventFilter(self)
            QShortcut(QKeySequence.Find, self, activated=self.search.setFocus)
        sidebar.addWidget(self.nav)


        if setup:
            page = self.page("Welcome", "focus", "Preview Files")
            page.addWidget(note("Select a file and press Space in a supported file manager. "
                                "Use the arrow keys to browse, then press Space or Esc to close."))
            self.demo = QPushButton("  Welcome.png")
            self.demo.setIcon(QIcon(QPixmap.fromImage(sample_image())))
            self.demo.setIconSize(QSize(64, 40))
            self.demo.setAccessibleName("Preview Sample")
            self.demo.setObjectName("demo")
            self.demo.setCheckable(True)
            self.demo.toggled.connect(self.toggle_demo)
            page.addWidget(self.demo)
            page.addWidget(note("Try it here. Press Space or click the image to toggle its preview."))
            page.addWidget(note("Choose the integrations you want. Nothing is installed until "
                                "you select Finish. You can change these choices later in Quick View Settings."))
        else:
            self.general_page()
        self.manager_page()
        self.shortcut_page()
        self.appearance_page()
        if setup:
            self.setup_pages()
        else:
            profiles.page(self, note)
            self.preference_pages()
            self.renderer_pages()
            self.engine_fields(self.page("Engines", "engines", "Preview Engines"))
            self.view_pages()
            self.data_page()
            self.code_page()
            from qv.app import reading_settings
            reading_settings.markdown_page(self, note)
            self.actions_page()
            self.performance_page()
            self.diagnostics_page()

        self.fields["privacy_mode"].toggled.connect(self.check_privacy)
        self.check_privacy()
        footer = QFrame()
        footer.setObjectName("footer")
        outer.addWidget(footer)
        controls = QHBoxLayout(footer)
        controls.setContentsMargins(18, 10, 18, 10)
        controls.setSpacing(8)
        self.pending = QLabel()
        self.pending.setObjectName("pending")
        controls.addWidget(self.pending)
        self.status = note("")
        self.status.setObjectName("status")
        controls.addWidget(self.status, 1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        controls.addWidget(cancel)
        self.back = QPushButton("Back")
        self.back.clicked.connect(lambda: self.nav.setCurrentRow(self.nav.currentRow() - 1))
        controls.addWidget(self.back)
        self.next = QPushButton()
        self.next.setObjectName("primary")
        self.next.clicked.connect(self.advance)
        controls.addWidget(self.next)
        if not setup:
            for field in (*self.fields.values(), *self.managers.values(), *self.integrations.values(),
                          self.key, self.startup, self.enable_access):
                if isinstance(field, QCheckBox):
                    field.toggled.connect(self.update_pending)
                elif isinstance(field, QSpinBox):
                    field.valueChanged.connect(self.update_pending)
                elif isinstance(field, QKeySequenceEdit):
                    field.keySequenceChanged.connect(self.update_pending)
                elif isinstance(field, QLineEdit):
                    field.textChanged.connect(self.update_pending)
                else:
                    field.currentIndexChanged.connect(self.update_pending)
            self.action_list.itemChanged.connect(self.update_pending)
            self.action_list.model().rowsMoved.connect(self.update_pending)
            self.update_pending()
        for combo in self.findChildren(QComboBox):
            combo.setItemDelegate(QStyledItemDelegate(combo))
        self.apply_palette()
        for key in ("panel_theme", "accent"):
            self.fields[key].currentIndexChanged.connect(self.apply_palette)
        if not setup:
            for key in ("high_contrast", "large_controls"):
                self.fields[key].toggled.connect(self.apply_palette)
            for key in ("global_font", "density"):
                self.fields[key].currentIndexChanged.connect(self.apply_palette)
            self.fields["ui_scale"].valueChanged.connect(self.apply_palette)
        self.nav.currentRowChanged.connect(self.switch)
        self.nav.setCurrentRow(0)

    def update_pending(self):
        try:
            count = len(self.changes())
        except ValueError as error:
            self.pending.setText("Check Shortcuts" if "shortcut" in str(error).lower() or "assigned" in str(error) else "Check Settings")
            self.status.setText(str(error))
            return
        count += sum((self.selection() != self.initial, self.key.currentData() != self.state["shortcut"],
                      self.startup.isChecked() != self.autostart, self.enable_access.isChecked(),
                      getattr(self, "repair_requested", False)))
        label = "1 Unsaved Change" if count == 1 else f"{count} Unsaved Changes"
        self.pending.setText(label if count else "No Changes")
        self.status.clear()

    def section_fields(self):
        page = self.pages.currentWidget()
        return {k: w for k, w in self.fields.items() if page.isAncestorOf(w)}

    def reset_section(self):
        for key, widget in self.section_fields().items():
            if config._SETTINGS[key][3] in os.environ:
                continue
            value = config._SETTINGS[key][2]
            profiles.set_field(widget, value)

    def apply_palette(self):
        c = self.colours()
        self.control_colours = c
        style = settings_ui.STYLE.substitute(c, icons=theme.ICONS.as_posix()) + theme.SCROLLBARS.substitute(c)
        if not self.setup:
            values = {key: self.fields[key].currentData() for key in ("density", "global_font", "large_controls")}
            values["ui_scale"] = self.fields["ui_scale"].value()
            self.setFont(theme.interface_font(values))
            if values["large_controls"] != "on":
                style += "QListWidget#nav::item { min-height: 18px; padding: 0 8px; }"
            style = theme.interface_style(style, values)
            size = QSize(52, 32) if values["large_controls"] == "on" else QSize(42, 26)
            for switch in self.findChildren(settings_ui.Switch):
                switch.setFixedSize(size)
            self.preview_panel()
            self.preview_toolbar()
        self.setStyleSheet(style)
        self.reset.setIcon(theme.icon("rotate-ccw", c["text_faint"]))
        if not self.setup:
            self.search_icon.setIcon(theme.icon("search", c["text_faint"]))
            self.search_icon.setToolTip("Search Settings (Ctrl+F)")
            self.copy_report.setIcon(theme.icon("copy", c["text"]))
        self.refresh_button.setIcon(theme.icon("refresh-cw", c["text"]))

    def find_settings(self, text):
        query = text.strip().casefold()
        self.results.clear()
        self.nav.setVisible(not query)
        self.results.setVisible(bool(query))
        if not query:
            return
        for i in range(self.pages.count()):
            page = self.pages.widget(i).widget()
            title = self.nav.item(i).text()
            if query in title.casefold():
                item = QListWidgetItem(title, self.results)
                item.setData(Qt.UserRole, (i, self.nav))
            widgets = page.findChildren(QWidget, options=Qt.FindDirectChildrenOnly)
            if self.code_options in widgets:
                widgets.extend(self.code_options.findChildren(QWidget, options=Qt.FindDirectChildrenOnly))
            for widget in widgets:
                if isinstance(widget, QLabel) and widget.buddy():
                    label, target = widget.text().replace("&&", "&"), widget.buddy()
                elif isinstance(widget, (QCheckBox, QPushButton)) and not isinstance(widget, settings_ui.Switch):
                    label, target = widget.text() or widget.accessibleName(), widget
                else:
                    continue
                if target.isHidden():
                    continue
                if query in label.casefold() or (isinstance(target, QComboBox)
                                                 and target.findText(query, Qt.MatchContains) >= 0):
                    item = QListWidgetItem(f"{label}\n{title}", self.results)
                    item.setData(Qt.UserRole, (i, target))
        if not self.results.count():
            QListWidgetItem("No Matches", self.results).setFlags(Qt.NoItemFlags)
        self.results.setCurrentRow(0)

    def open_result(self, item):
        if item and (match := item.data(Qt.UserRole)):
            index, target = match
            self.search.clear()
            self.nav.setCurrentRow(index)
            if self.code_options.isAncestorOf(target):
                self.advanced_code.setChecked(True)
            target.setFocus(Qt.ShortcutFocusReason)
            if target is not self.nav:
                self.pages.currentWidget().ensureWidgetVisible(target)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize and obj is self.nav.viewport() and self.nav.count():
            size = min(30, max(18, obj.height() // self.nav.count() - 5))
            self.nav.setIconSize(QSize(size, size))
        if event.type() == QEvent.KeyPress:
            if event.key() == Qt.Key_Escape and self.search.text():
                self.search.clear()
                self.search.setFocus()
                return True
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.open_result(self.results.currentItem())
                return True
            if obj is self.search and event.key() in (Qt.Key_Down, Qt.Key_Up):
                row = self.results.currentRow() + (1 if event.key() == Qt.Key_Down else -1)
                if 0 <= row < self.results.count():
                    self.results.setCurrentRow(row)
                return True
        return super().eventFilter(obj, event)

    def page(self, title, icon, heading):
        path = theme.ARTWORK / "peek" / f"{icon}.png"
        artwork = QIcon(str(path))
        artwork.addFile(str(path), mode=QIcon.Selected)
        item = QListWidgetItem(artwork, title, self.nav)
        item.setData(Qt.UserRole + 1, heading)
        widget = QWidget()
        area = QScrollArea()
        area.setAccessibleName(heading)
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        widget.setObjectName("page")
        area.setWidget(widget)
        self.pages.addWidget(area)
        page = QVBoxLayout(widget)
        page.setContentsMargins(24, 16, 24, 24)
        page.setSpacing(9)
        page.setAlignment(Qt.AlignTop)
        return page

    def switch(self, index):
        self.pages.setCurrentIndex(index)
        self.heading.setText(self.nav.item(index).data(Qt.UserRole + 1))
        self.reset.setVisible(not self.setup and bool(self.section_fields()))
        if self.setup:
            from PySide6 import QtGui
            self.pending.setText(f"Step {index + 1} of {self.pages.count()}")
            if self.isVisible() and hasattr(QtGui, "QAccessibleAnnouncementEvent") and QtGui.QAccessible.isActive():
                message = f"{self.pending.text()} {self.heading.text()}"
                QtGui.QAccessible.updateAccessibility(QtGui.QAccessibleAnnouncementEvent(self.heading, message))
        self.back.setVisible(self.setup and index > 0)
        last = index == self.pages.count() - 1
        self.next.setText(("Finish" if last else "Next") if self.setup else "Apply")
        self.next.setDefault(True)
        if last:
            self.refresh()
        if self.setup and index == 0:
            self.demo.setFocus()
        if self.nav.item(index).text() == "Code":
            self.preview_code()

    def advance(self):
        if self.setup and self.pages.currentIndex() < self.pages.count() - 1:
            self.nav.setCurrentRow(self.nav.currentRow() + 1)
        else:
            self.save()

    def toggle_demo(self, on):
        self.demo.setText("" if on else "  Welcome.png")
        self.demo.setIconSize(QSize(320, 200) if on else QSize(64, 40))

    def keyPressEvent(self, event):
        if self.setup and self.pages.currentIndex() == 0 and event.key() == Qt.Key_Space:
            if not event.isAutoRepeat():
                self.demo.toggle()
            return
        super().keyPressEvent(event)

    def samples_row(self, page, kind="Image"):
        row = QHBoxLayout()
        page.addLayout(row)
        sample = QComboBox()
        sample.setAccessibleName("Sample Type")
        sample.addItems(list(SAMPLES))
        if not self.setup:
            sample.addItem("Folder")
        sample.setCurrentText(kind)
        row.addWidget(QLabel("Sample Type"))
        row.addStretch()
        sample.setFixedWidth(144)
        row.addWidget(sample)
        button = QPushButton("Test Preview")
        button.clicked.connect(lambda: self.test_preview(sample.currentText()))
        row.addWidget(button)
        page.addWidget(note("Samples use your saved settings. Press Space or Esc to close." if self.setup else
                            "Try these changes on a local sample before applying them. Press Esc to close."))

    def test_preview(self, kind):
        try:
            if not self.samples:
                self.samples = tempfile.TemporaryDirectory(prefix="quickview-samples-")
                self.destroyed.connect(self.samples.cleanup)
            folder = Path(self.samples.name)
            for sample in SAMPLES if kind == "Folder" else (kind,):
                path = folder / ("Welcome." + SAMPLES[sample])
                if not path.exists():
                    make_sample(path, sample)
            if self.setup:
                subprocess.Popen([fm.LAUNCHER, path])
            else:
                self.preview_path(str(folder if kind == "Folder" else path))
        except ERRORS as exc:
            self.status.setText(str(exc))

    def general_page(self):
        page = self.page("General", "general", "General")
        startup = startup_state()
        self.autostart = startup == "enabled"
        form = self.form(page, "Window")
        self.startup = settings_ui.Switch(self.autostart)
        self.startup.setAccessibleName("Autostart")
        self.startup.setEnabled(startup in ("enabled", "disabled"))
        form.addRow("Autostart", self.startup)
        form.setAlignment(self.startup, Qt.AlignRight)
        if not self.startup.isEnabled():
            page.addWidget(note("Startup requires the Quick View systemd user service."))
        self.field(form, "show_in", "Show In", theme.SHOW_IN)
        page.addWidget(note("The dock icon appears only while a window is open."))
        form = self.pairs(page)
        self.field(form, "position", "Window Position", [("Centre", "centre"), ("Remember", "remember")])
        self.field(form, "open_mode", "Open", [("Default App", "default"), ("Choose App", "choose")])
        self.navigation_fields(page)
        self.section(page, "Test Preview")
        self.samples_row(page)

    def navigation_fields(self, page):
        form = self.pairs(page, "Browsing")
        self.field(form, "close_on_blur", "Close When Inactive")
        self.field(form, "live_reload", "Live Reload")
        self.field(form, "follow_dolphin", "Follow Dolphin")
        self.field(form, "reading_position", "Resume Reading", [
            ("Off", "off"), ("This Session", "on"), ("Across Launches", "persist")])
        page.addWidget(note("Across Launches saves up to 40 reading positions without file paths."))
        page.addWidget(note("Browse with the arrow keys. Pin Window keeps the preview open when you switch apps."))
        self.follow_status = note("")
        page.addWidget(self.follow_status)
        self.enable_access = settings_ui.CheckBox("Enable Desktop Accessibility")
        page.addWidget(self.enable_access, 0, Qt.AlignLeft)
        form = self.pairs(page, "Privacy")
        self.field(form, "preview_history", "Preview History")
        self.field(form, "privacy_mode", "Privacy Mode")
        page.addWidget(note("Privacy Mode clears session history and stops new cache writes and logs. "
                            "Existing files remain."))

    def check_privacy(self):
        private = self.fields["privacy_mode"].currentData() == "on"
        for key in ("preview_history", "reading_position", "preview_cache", "log_level", "markdown_remote"):
            if key in self.fields:
                self.fields[key].setEnabled(not private and config._SETTINGS[key][3] not in os.environ)
        if hasattr(self, "log"):
            self.read_log()

    def check_follow(self):
        self.enable_access.hide()
        if "Dolphin" not in self.selection():
            message = "Select Dolphin in File Managers to follow its selection."
        elif self.fields["follow_dolphin"].currentData() == "off":
            message = "Follow Dolphin is off. Desktop accessibility stays unchanged."
        else:
            try:
                if desktop_accessibility():
                    message = "Ready to follow Dolphin. Quick View keeps the selected item in view."
                else:
                    self.enable_access.show()
                    message = ("Following Dolphin needs desktop accessibility. Enabling it lets other local "
                               "accessibility clients inspect application windows. Leave it off to browse "
                               "inside Quick View only.")
            except ValueError as exc:
                message = str(exc)
        if self.enable_access.isHidden():
            self.enable_access.setChecked(False)
        self.follow_status.setText(message)

    def document_fields(self, form):
        self.field(form, "office_engine", "Office Layout", [("Automatic", "libreoffice"), ("Built In", "builtin")])
        self.field(form, "pdf_max_pages", "Page Limit")
        self.field(form, "text_limit_kb", "Text Limit (KiB)")
        form.addRow(note("Automatic tries installed Office renderers and falls back to built-in readers. "
                         "Built In overrides all three Office choices on the Renderers page."))

    def manager_page(self):
        page = self.page("File Managers", "file-managers", "File Managers")
        default = default_manager()
        selected = set(self.state["managers"])
        if not fm.state_file().exists():
            if default:
                selected.add(default)
            if (fm.data_home() / "kio/servicemenus/quickview-servicemenu.desktop").exists():
                selected.add("Dolphin")
        self.initial = selected.copy()
        page.addWidget(note("Select where Quick View appears. Unchecking a managed integration "
                            "restores its previous files. Restart the affected file manager after setup."))
        actions = {"Dolphin": "Quick View", "Nautilus": "Scripts", "Nemo": "Quick Look",
                   "Caja": "Scripts", "Thunar": "Custom Action", "COSMIC Files": "Open With",
                   "Pantheon Files": "Contractor"}
        form = self.form(page)
        form.setLabelAlignment(Qt.AlignLeft)
        form.setVerticalSpacing(6)
        for name, exe in fm.MANAGERS.items():
            check = settings_ui.CheckBox(name)
            check.setChecked(name in selected)
            self.managers[name] = check
            info = [actions.get(name, "Shared Action")]
            if name == default:
                info.append("default")
            if not shutil.which(exe):
                info.append("not detected")
            form.addRow(check, note(" · ".join(info)))
        page.addWidget(note("PCManFM and PCManFM-Qt share one menu action. COSMIC Files keeps its own Space shortcut."))

    def shortcut_page(self):
        page = self.page("Shortcuts", "shortcuts", "Preview Shortcut")
        self.key = QComboBox()
        for label, key in (("Space", "Space"), ("Ctrl+Shift+Space", "Ctrl+Shift+Space"),
                           ("Menu Only", "")):
            self.key.addItem(label, key)
        self.key.setCurrentIndex(max(0, self.key.findData(self.state["shortcut"])))
        self.key.setAccessibleName("File Manager Shortcut")
        form = self.form(page)
        form.addRow("File Manager Shortcut", self.key)
        self.key.setFixedWidth(184)
        form.setAlignment(self.key, Qt.AlignRight)
        form.addRow("Dolphin && Thunar", note("Both shortcuts work. Space replaces Dolphin’s selection mode. "
                                              "Custom shortcuts stay intact."))
        form.addRow("Nautilus && Nemo", note("Choose Space for native previews. Quick View keeps Sushi or "
                                             "Nemo Preview if installed."))
        form.addRow("Other Managers", note("Use the actions shown under File Managers."))
        self.shortcuts = note("")
        self.shortcuts.setObjectName("info")
        page.addWidget(self.shortcuts)
        if self.setup:
            self.test_dolphin = settings_ui.CheckBox("Test Dolphin Shortcut", self)
        else:
            self.test_dolphin = QPushButton("Test Shortcut")
            self.test_dolphin.clicked.connect(self.try_dolphin)
            buttons = QHBoxLayout()
            page.addLayout(buttons)
            buttons.addWidget(self.test_dolphin)
            repair = QPushButton("Repair")
            repair.clicked.connect(self.repair)
            buttons.addWidget(repair)
            buttons.addStretch()
            self.dolphin_windows = QComboBox()
            self.dolphin_windows.setAccessibleName("Dolphin Window")
            self.dolphin_windows.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            page.addWidget(self.dolphin_windows)
            self.dolphin_shortcuts = QPushButton("Dolphin Shortcuts")
            self.dolphin_shortcuts.clicked.connect(self.open_dolphin_shortcuts)
            page.addWidget(self.dolphin_shortcuts)
        self.dolphin_version = command("dolphin", "--version") if shutil.which("dolphin") else ""
        self.key.currentIndexChanged.connect(self.check_shortcuts)
        for check in self.managers.values():
            check.toggled.connect(self.check_shortcuts)
        self.check_shortcuts()
        if self.setup:
            self.navigation_fields(page)
        self.managers["Dolphin"].toggled.connect(self.check_follow)
        self.fields["follow_dolphin"].toggled.connect(self.check_follow)
        if not self.setup:
            self.section(page, "Quick View Shortcuts")
            page.addWidget(note("These shortcuts work in a preview. Select a field and press a new shortcut."))
            form = self.pairs(page)
            for key, label in KEYS.items():
                widget = QKeySequenceEdit(QKeySequence(self.values[key]))
                widget.setMaximumSequenceLength(1)
                self.register(form, key, label, widget)
            page.addWidget(note("For a global shortcut, add Quick View Scratchpad in KDE System Settings → Shortcuts."))

    def check_shortcuts(self):
        if not self.setup:
            self.dolphin_windows.clear()
            self.dolphin_windows.hide()
            self.dolphin_shortcuts.hide()
        lines = []
        key = self.key.currentData()
        managers = self.selection()
        trial = bool(self.dolphin_version and "Dolphin" in managers and key)
        self.test_dolphin.setVisible(trial)
        if not trial:
            self.test_dolphin.setChecked(False)
        try:
            if key and {"Dolphin", "Thunar"} & managers:
                owner = fm.global_owner(key)
                if owner:
                    lines.append(f"{owner} uses {key} globally. Choose another shortcut.")
                if "Dolphin" in managers and fm.dolphin_rc().exists():
                    fm.bind_dolphin(fm.dolphin_rc().read_text(), key)
                path = fm.config_home() / "Thunar/accels.scm"
                if "Thunar" in managers and path.exists():
                    other = "\n".join(line for line in path.read_text().splitlines()
                                      if "uca-action-quickview" not in line)
                    fm.thunar_keys(other, key)
        except ERRORS as exc:
            lines.append(str(exc))
        if self.dolphin_version and "Dolphin" in managers:
            version = self.dolphin_version
            match = re.search(r"(\d+)\.(\d+)", version)
            if not self.setup:
                saved = []
                try:
                    saved = fm.dolphin_shortcuts()
                    keys = ", ".join(saved) or "not assigned"
                except ERRORS:
                    keys = "cannot read Dolphin settings"
                lines.append(f"{version.capitalize()}  ·  Saved shortcut: {keys}")
                self.test_dolphin.setEnabled(key in saved)
                if key:
                    lines.append(f"Test Shortcut opens a sample in a new Dolphin window. Press {key} there."
                                 if key in saved else "Apply your changes before testing this shortcut.")
            if key and match and tuple(map(int, match.groups())) < (26, 12):
                lines.append("Before 26.12, a desktop settings refresh can drop the shortcut. "
                             "Right-click → Quick View also opens the preview.")
            if key:
                lines.append(f"If {key} stops working, right-click the file, press Esc, then retry {key}.")
        for name in fm.PREVIEWERS:
            owner = fm.provider(name) if name in managers and key == "Space" else None
            if owner:
                lines.append(f"{name} already uses {owner}. Menu action only.")
        self.shortcuts.setText("\n".join(lines) or "No known conflicts in the selected file managers.")

    def selection(self):
        return {name for name, check in self.managers.items() if check.isChecked()}

    def try_dolphin(self):
        folder = QTemporaryDir(QDir.temp().filePath("quickview-test-XXXXXX"))
        try:
            if not folder.isValid():
                raise OSError(folder.errorString())
            sample = Path(folder.filePath("QuickView.png"))
            if not sample_image().save(str(sample)):
                raise OSError("Could not create the test image.")
            sample.chmod(0o600)
            original = sample.stat()
            subprocess.Popen(["dolphin", "--new-window", "--select", str(sample)])
        except ERRORS as exc:
            if folder.isValid():
                folder.remove()
            message = f"Could not start the shortcut test. {exc}"
        else:
            # Keep user edits and anything dropped into the open folder.
            folder.setAutoRemove(False)

            def cleanup():
                with suppress(OSError):
                    current = sample.lstat()
                    if (os.path.samestat(current, original) and current.st_size == original.st_size
                            and current.st_mtime_ns == original.st_mtime_ns):
                        sample.unlink()
                with suppress(OSError):
                    sample.parent.rmdir()

            self.finished.connect(cleanup)
            self.destroyed.connect(cleanup)
            message = (f"Press {self.key.currentData()} on {sample.name} in the new Dolphin "
                       "window. If Quick View opens, the shortcut works. Press Esc to close the preview.")
        if self.setup:
            QMessageBox.information(self, "Test Shortcut", "Settings saved. " + message)
        else:
            self.status.setText(message)

    def repair(self):
        self.check_shortcuts()
        self.repair_requested = True
        self.update_pending()
        self.status.setText("Apply to recreate missing actions and save shortcuts.")
        if "Dolphin" not in self.selection() or not self.key.currentData():
            return
        windows = fm.dolphin_windows()
        if windows is None:
            info = "Cannot check open windows. Find Quick View in Dolphin’s Configure Keyboard Shortcuts."
        elif not windows:
            info = "No open Dolphin windows found."
        else:
            for title, service, path, registered in windows:
                if registered:
                    self.dolphin_windows.addItem(title, (service, path))
            count = self.dolphin_windows.count()
            self.dolphin_windows.setVisible(count > 1)
            self.dolphin_shortcuts.setVisible(count > 0)
            info = f"Quick View is registered in {count} of {len(windows)} open Dolphin windows."
            if count:
                info += (" Dolphin does not report the active key. To check the binding, "
                         "open Dolphin Shortcuts and search for Quick View.")
            if count < len(windows):
                info += " For missing actions, choose Apply and open a new Dolphin window."
        self.shortcuts.setText(self.shortcuts.text() + "\n" + info)

    def open_dolphin_shortcuts(self):
        if not fm.open_dolphin_shortcuts(*self.dolphin_windows.currentData()):
            self.status.setText("Cannot reach that Dolphin window. Choose Repair to check again.")

    def section(self, page, title):
        row = QHBoxLayout()
        label = QLabel(title)
        label.setObjectName("section")
        row.addWidget(label)
        line = QFrame()
        line.setObjectName("rule")
        line.setFixedHeight(1)
        row.addWidget(line, 1)
        page.addLayout(row)
        return row

    def pairs(self, page, title=None):
        if title:
            self.section(page, title)
        fields = settings_ui.Pairs()
        page.addLayout(fields)
        return fields

    def form(self, page, title=None):
        if title:
            self.section(page, title)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        form.setVerticalSpacing(6)
        form.setHorizontalSpacing(18)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        page.addLayout(form)
        return form

    def field(self, form, key, label, choices=None):
        value = self.values[key]
        if config._CHOICES.get(key) == ("on", "off") or key in ("image_metadata", "image_filmstrip"):
            widget = settings_ui.Switch(value)
        elif isinstance(value, int) and choices is None:
            widget = QSpinBox()
            widget.setAlignment(Qt.AlignCenter)
            widget.setRange(*config._SETTINGS[key][-2:])
            widget.setValue(value)
        else:
            widget = QComboBox()
            widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            widget.setMinimumContentsLength(14)
            for item in choices or config._CHOICES[key]:
                name, data = item if isinstance(item, tuple) else (item.replace("-", " ").title(), item)
                widget.addItem(name, data)
            if widget.findData(value) < 0:
                widget.addItem(str(value), value)
            widget.setCurrentIndex(widget.findData(value))
        self.register(form, key, label, widget)
        return widget

    def register(self, form, key, label, widget):
        if config._SETTINGS[key][3] in os.environ:
            widget.setEnabled(False)
            widget.setToolTip("Overridden by " + config._SETTINGS[key][3])
        widget.setAccessibleName(label.replace("&&", "&"))
        form.addRow(label, widget)
        if isinstance(widget, QComboBox) and isinstance(form, settings_ui.Pairs):
            widget.setFixedWidth(124)
        elif isinstance(widget, QComboBox):
            widget.setFixedWidth(242 if key in ("code_font", "icon_theme", "panel_theme", "shiki_theme") else 184)
        elif isinstance(widget, (QSpinBox, QKeySequenceEdit)):
            widget.setFixedWidth(136 if key.startswith("worker_") else 118)
        if isinstance(form, QFormLayout):
            form.setAlignment(widget, Qt.AlignRight | Qt.AlignVCenter)
        self.fields[key] = widget

    def appearance_page(self):
        page = self.page("Appearance", "appearance", "Appearance")
        self.panel_sample = QFrame()
        self.panel_sample.setObjectName("preview")
        self.panel_sample.setFixedHeight(130)
        layout = QHBoxLayout(self.panel_sample)
        layout.setContentsMargins(18, 12, 12, 12)
        sample = QLabel()
        sample.setPixmap(QPixmap.fromImage(sample_image().scaledToHeight(96, Qt.SmoothTransformation)))
        sample.setAlignment(Qt.AlignCenter)
        layout.addWidget(sample, 1)
        self.side_sample = note("Image\n960 × 600")
        self.side_sample.setObjectName("details")
        self.side_sample.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.side_sample)
        page.addWidget(self.panel_sample)
        header = self.section(page, "Window")
        browse = QPushButton("Browse Themes")
        browse.clicked.connect(lambda: self.browse_themes("panel_theme"))
        header.addWidget(browse)
        form = self.form(page)
        panel = self.field(form, "panel_theme", "Preview Panel",
                           [("Quick View · Dark", "quicklook"), ("Follow System", "breeze"), *self.saved_themes])
        browse.setEnabled(panel.isEnabled())
        accent = self.field(form, "accent", "Accent", [("Default", "system"), ("Blue", "#397bd3"),
                            ("Violet", "#8256ce"), ("Green", "#27775b"), ("Orange", "#bd591d")])
        custom = QPushButton("Custom Colour")
        custom.setEnabled(accent.isEnabled())
        custom.clicked.connect(self.choose_colour)
        form.addRow("", custom)
        form.setAlignment(custom, Qt.AlignRight)
        form = self.pairs(page)
        radius = self.field(form, "corner_radius", "Corner Radius")
        width = self.field(form, "sidebar_width", "Sidebar Width")
        for spin in (radius, width):
            spin.setSuffix(" px")
            spin.valueChanged.connect(self.preview_panel)
        icons = {folder.parent.name for root in QIcon.themeSearchPaths() if not root.startswith(":")
                 for folder in Path(root).glob("*/index.theme")}
        form = self.form(page, "Content")
        self.field(form, "icon_theme", "File Icons", [("System · " + (QIcon.themeName() or "Qt"), "system"),
                   *((name, name) for name in sorted(icons, key=str.casefold))])
        self.field(form, "book_theme", "Books && Markdown")
        panel.currentIndexChanged.connect(self.preview_panel)
        accent.currentIndexChanged.connect(self.preview_panel)
        self.preview_panel()
        page.addWidget(note("Browse Themes applies VS Code colours across Quick View. "
                            "For syntax colours only, use Code. File icons keep their own theme."))

    def choose_colour(self):
        accent = self.fields["accent"]
        colour = QColorDialog.getColor(QColor(self.colours()["accent"]), self, "Accent")
        if colour.isValid():
            if accent.findData(colour.name()) < 0:
                accent.addItem(colour.name(), colour.name())
            accent.setCurrentIndex(accent.findData(colour.name()))

    def colours(self):
        key = self.fields["panel_theme"].currentData()
        colours = theme.load(self.staged_themes.get(key, key), QApplication.palette(),
                             self.fields["accent"].currentData())
        if "high_contrast" in self.fields and self.fields["high_contrast"].isChecked():
            theme.contrast(colours)
        return colours

    def preview_panel(self):
        c = self.colours()
        radius = self.fields["corner_radius"].value()
        self.side_sample.setFixedWidth(self.fields["sidebar_width"].value() // 2)
        self.panel_sample.setStyleSheet(f"""
            QFrame#preview {{ background: {c['bg']}; border: 1px solid {c['border']}; border-radius: {radius}px; }}
            QLabel {{ color: {c['text']}; font-size: 14px; }}
            QLabel#details {{ background: {c['bg_alt']}; border-left: 3px solid {c['accent']}; }}
        """)

    def view_pages(self):
        page = self.page("Documents", "documents", "Documents")
        self.document_fields(self.form(page, "Layout and Limits"))
        self.section(page, "Test Preview")
        self.samples_row(page, "Document")
        page = self.page("Images", "images", "Images")
        form = self.form(page, "Canvas")
        zoom = self.field(form, "image_zoom", "Initial Zoom")
        zoom.setSuffix("%")
        zoom.setSpecialValueText("Fit")
        self.field(form, "image_background", "Background")
        form = self.pairs(page, "Checkerboard")
        self.field(form, "checker_theme", "Colours")
        self.field(form, "checker_size", "Square Size").setSuffix(" px")
        form = self.pairs(page, "Details")
        self.field(form, "image_overlay", "Fullscreen Overlay")
        self.field(form, "image_filmstrip", "Filmstrip")
        self.field(form, "image_metadata", "Metadata")
        page.addWidget(note("The filmstrip shows nearby images. Metadata adds camera and file details to the sidebar."))
        self.section(page, "Test Preview")
        self.samples_row(page)
        page = self.page("Media", "media", "Audio & Video")
        form = self.form(page, "Playback")
        self.field(form, "media_volume", "Volume").setSuffix("%")
        form = self.pairs(page)
        for key, label in [("media_autoplay", "Autoplay"), ("media_loop", "Loop"),
                           ("media_artwork", "Album Artwork"), ("media_subtitles", "Embedded Subtitles")]:
            self.field(form, key, label)
        self.field(form, "audio_waveform", "Audio Waveform")
        self.field(form, "video_thumbnails", "Hover Frames")
        self.field(form, "artwork_blur", "Artwork Blur").setSpecialValueText("Off")
        form = self.pairs(page, "Storyboard")
        self.field(form, "storyboard_columns", "Grid Size").setSuffix(" across")
        interval = self.field(form, "storyboard_interval", "Frame Interval")
        interval.setSuffix(" s")
        interval.setSpecialValueText("Auto")
        page.addWidget(note("Auto samples the full video. A fixed interval starts at the beginning and fills one square grid."))
        self.section(page, "Test Preview")
        self.samples_row(page, "Audio")
        form = self.pairs(page, "Subtitle Appearance")
        size = self.field(form, "subtitle_size", "Font Size")
        size.setSuffix(" px")
        colour = self.field(form, "subtitle_colour", "Colour")
        opacity = self.field(form, "subtitle_opacity", "Background")
        opacity.setSuffix("%")
        sample = QLabel("A sample subtitle")
        sample.setObjectName("subtitleSample")
        sample.setAlignment(Qt.AlignCenter)
        page.addWidget(sample)

        def preview():
            from qv.media.tools import subtitle_style
            sample.setStyleSheet(subtitle_style(size.value(), colour.currentData(), opacity.value()))

        size.valueChanged.connect(preview)
        opacity.valueChanged.connect(preview)
        colour.currentIndexChanged.connect(preview)
        preview()
        form = self.pairs(page, "Subtitle Checks")
        self.field(form, "subtitle_cps", "Reading Speed").setSuffix(" chars/s")
        self.field(form, "subtitle_gap", "Long Gap").setSuffix(" s")
        page = self.page("Folders", "folders", "Folders")
        form = self.form(page, "Layout")
        self.field(form, "folder_mode", "View")
        self.field(form, "folder_zoom", "Initial Zoom").setSuffix("%")
        self.field(form, "folder_sort", "Sort By")
        self.field(form, "show_hidden", "Show Hidden Files")
        self.field(form, "dim_hidden", "Dim Hidden Files")
        self.field(form, "hover_previews", "Hover Previews")
        self.field(form, "folder_preview", "Selection Preview")
        form = self.pairs(page, "Gallery")
        self.field(form, "folder_labels", "Thumbnail Labels",
                   [("Name", "name"), ("Name + Size", "size"), ("Name + Date", "modified"), ("None", "none")])
        self.field(form, "slideshow_seconds", "Slideshow Delay").setSuffix(" s")
        self.field(form, "folder_badges", "File Badges")
        self.field(form, "folder_covers", "Folder Mosaics")
        self.field(form, "folder_git", "Git Badges")
        self.field(form, "folder_remember", "Remember Layouts")
        page.addWidget(note("Press F5 in a folder to start or pause a slideshow. Remembered layouts include view and zoom."))
        page.addWidget(note("Auto uses Grid when most files are images and List otherwise."))
        self.section(page, "Test Preview")
        self.samples_row(page, "Folder")

    def data_page(self):
        page = self.page("Data", "data", "Data and 3D")
        form = self.form(page, "Tables and Trees")
        self.field(form, "data_view", "Default Data View", [("Rendered", "table"), ("Split With Source", "split")])
        self.field(form, "data_page_size", "Database Page Size").setSuffix(" rows")
        self.field(form, "data_numbers", "Number Format")
        self.field(form, "data_colours", "Heatmap Colours")
        self.field(form, "data_freeze", "Frozen Columns")
        self.field(form, "data_depth", "Colour Nested Keys")
        page.addWidget(note("Formatting leaves copied values unchanged. Database sorting covers the current page."))
        form = self.form(page, "Maps and 3D")
        self.field(form, "route_colours", "Track Colours")
        self.field(form, "model_light", "Lighting")
        self.field(form, "model_background", "Background")

    def code_page(self):
        page = self.page("Code", "code", "Code")
        header = self.section(page, "Highlighting")
        browse = QPushButton("Browse Themes")
        browse.setToolTip("Search Open VSX or import a VS Code theme for Shiki")
        browse.clicked.connect(lambda: self.browse_themes("shiki_theme"))
        header.addWidget(browse)
        form = self.form(page)
        styles = {self.values["code_style"]}
        try:
            from pygments.styles import get_all_styles
            styles.update(get_all_styles())
        except ImportError:
            pass
        self.field(form, "highlighter", "Source Highlighting",
                   [("Pygments", "pygments"), ("Shiki", "shiki")])
        self.field(form, "code_style", "Pygments Style", sorted(styles))
        choices = [(name.replace("-", " ").title().replace("Github", "GitHub"), name)
                   for name in config._CHOICES["shiki_theme"]]
        selector = self.field(form, "shiki_theme", "Shiki Theme", choices + self.saved_themes)
        engine = self.fields["highlighter"]
        available = shiki_installed()
        browse.setEnabled(available and selector.isEnabled() and
                          (engine.isEnabled() or engine.currentData() == "shiki"))
        if not available:
            engine.model().item(engine.findData("shiki")).setEnabled(False)
            page.addWidget(note("Shiki needs system Node.js 20+ and the optional Shiki package. "
                                "Quick View will use Pygments until both are installed."))

        hint = note("")
        page.addWidget(hint)

        def update_theme():
            shiki = engine.currentData() == "shiki"
            form.setRowVisible(self.fields["shiki_theme"], shiki)
            hint.setText("Auto follows the panel. Pygments handles Markdown and fallback colours." if shiki else
                         "For a light panel, try the friendly Pygments style.")

        engine.currentIndexChanged.connect(update_theme)
        update_theme()
        editor = self.form(page, "Editor")
        fonts = [(name, name) for name in QFontDatabase.families() if QFontDatabase.isFixedPitch(name)]
        self.field(editor, "code_font", "Font", [("Monospace", "monospace"), *fonts])
        editor = self.pairs(page)
        self.field(editor, "code_size", "Font Size").setSuffix(" px")
        self.field(editor, "code_indent", "Tab Width")
        self.field(editor, "code_wrap", "Wrap Lines")
        self.field(editor, "code_minimap", "Minimap")
        self.field(editor, "code_sticky", "Pin Current Scope")
        self.field(editor, "code_gutter_changes", "Git Markers")
        self.field(editor, "log_latest", "Latest Logs First")
        self.section(page, "Preview")
        self.code_sample = QPlainTextEdit()
        self.code_sample.setAccessibleName("Code Preview")
        self.code_sample.setReadOnly(True)
        self.code_sample.setFixedHeight(112)
        page.addWidget(self.code_sample)
        from qv.app import reading_settings
        reading_settings.code_options(self, page, sorted(styles))
        page.addStretch()
        self.fields["code_wrap"].toggled.connect(self.preview_code)
        for name in ("code_font", "code_style", "shiki_theme", "highlighter"):
            self.fields[name].currentIndexChanged.connect(self.preview_code)
        for name in ("code_size", "code_indent"):
            self.fields[name].valueChanged.connect(self.preview_code)
        self.sample_job = None
        self.preview_code()

    def browse_themes(self, target):
        browser = settings_ui.ThemeBrowser(self, target)
        browser.exec()
        browser.deleteLater()

    def use_theme(self, data, target="shiki_theme"):
        key = code_themes.identifier(data)
        if code_themes.resolve(key) is None:
            self.staged_themes[key] = data
        for field in ("panel_theme", "shiki_theme"):
            selector = self.fields.get(field)
            if selector is None:
                continue
            index = selector.findData(key)
            if index < 0:
                selector.addItem(data["name"], key)
            else:
                selector.setItemText(index, data["name"])
        # Restoring a missing file keeps the same selection, so Qt emits no index change.
        if self.fields[target].currentData() == key and key in self.staged_themes:
            if not self.setup:
                self.update_pending()
            if target == "panel_theme":
                self.apply_palette()
                self.preview_panel()
            else:
                self.preview_code()
        self.fields[target].setCurrentIndex(self.fields[target].findData(key))
        if target == "shiki_theme":
            engine = self.fields["highlighter"]
            engine.setCurrentIndex(engine.findData("shiki"))

    def preview_code(self):
        from qv.rendering.renderers import highlight_text
        sample, c = self.code_sample, self.colours()
        from qv.app import reading_settings
        wrap = self.fields["code_wrap"].currentData() == "on"
        sample.setLineWrapMode(QPlainTextEdit.WidgetWidth if wrap else QPlainTextEdit.NoWrap)
        sample.setStyleSheet("QPlainTextEdit { padding: 10px; }")
        # This is a fixed, local example. User files are only highlighted in the jail.
        code = CODE.replace("    ", " " * self.fields["code_indent"].value())
        sample.setPlainText(code)

        style = reading_settings.sample_code(self, code, QColor(c["bg"]).lightness() < 128)
        reading_settings.paint(sample, highlight_text(BytesIO(code.encode()), "demo.py", 1024, style))
        if self.sample_job:
            self.sample_job.kill()
        if (self.fields["highlighter"].currentData() != "shiki" or
                not self.nav.currentItem() or self.nav.currentItem().text() != "Code"):
            return
        name = self.fields["shiki_theme"].currentData()
        panel = self.fields["panel_theme"].currentData()
        name = code_themes.syntax(self.staged_themes.get(name, name), self.staged_themes.get(panel, panel),
                                  QColor(c["bg"]).lightness() < 128)
        node = shutil.which("node", path=os.defpath)
        if not node:
            return
        job = self.sample_job = QProcess(self)

        def finished(rc, _status):
            from shiboken6 import isValid
            if not isValid(job) or not isValid(sample):
                return
            if job == self.sample_job:
                self.sample_job = None
                if not rc:
                    try:
                        reading_settings.paint(sample, json.loads(bytes(job.readAllStandardOutput())))
                        sample.setStyleSheet(sample.styleSheet() + code_themes.editor_style(name))
                    except (ValueError, KeyError, IndexError):
                        pass
            job.deleteLater()

        job.finished.connect(finished)
        job.start(node, ["--max-old-space-size=128", str(fm.ROOT / "shiki/highlight.mjs")])
        job.write(json.dumps({"text": code, "languages": ["python"], "theme": name}).encode())
        job.closeWriteChannel()
        QTimer.singleShot(3000, job, job.kill)

    def actions_page(self):
        from qv.preview.file_tools import LABELS
        page = self.page("Actions", "actions", "Sidebar Actions")
        page.addWidget(note("Tick the actions to show. Drag or press Alt+Up or Alt+Down to reorder them. "
                            "The menu still offers all actions available for each file."))
        self.action_list = QListWidget()
        self.action_list.setAccessibleName("Sidebar Actions")
        self.action_list.setMinimumHeight(310)
        self.action_list.setDragDropMode(QAbstractItemView.InternalMove)
        self.action_list.setDefaultDropAction(Qt.MoveAction)
        page.addWidget(self.action_list, 1)
        row = QHBoxLayout()
        page.addLayout(row)
        up = QPushButton("Move Up")
        down = QPushButton("Move Down")
        reset = QPushButton("Restore Defaults")
        row.addWidget(up)
        row.addWidget(down)
        row.addStretch()
        row.addWidget(reset)
        actions = self.action_list

        def update_buttons():
            up.setEnabled(actions.isEnabled() and actions.currentRow() > 0)
            down.setEnabled(actions.isEnabled() and 0 <= actions.currentRow() < actions.count() - 1)

        def move(offset):
            source = actions.currentRow()
            root = actions.rootIndex()
            # Qt inserts before the destination row, including when moving down.
            actions.model().moveRow(root, source, root, source + (-1 if offset < 0 else 2))
            actions.scrollToItem(actions.currentItem())
            actions.setFocus()

        QShortcut(QKeySequence("Alt+Up"), actions, context=Qt.WidgetShortcut, activated=up.click)
        QShortcut(QKeySequence("Alt+Down"), actions, context=Qt.WidgetShortcut, activated=down.click)
        up.clicked.connect(lambda: move(-1))
        down.clicked.connect(lambda: move(1))
        actions.currentRowChanged.connect(update_buttons)
        actions.model().rowsMoved.connect(update_buttons)
        order = self.values["action_order"].split("|")
        disabled = self.values["disabled_actions"].split("|")
        self.original_order = list(dict.fromkeys([name for name in order if name in LABELS] + list(LABELS)))

        def populate(names, hidden):
            self.action_list.clear()
            for name in names:
                item = QListWidgetItem(name, self.action_list)
                item.setCheckState(Qt.Unchecked if name in hidden else Qt.Checked)
                item.setFlags(item.flags() & ~Qt.ItemIsDropEnabled)
        self.populate_actions = populate
        populate(self.original_order, disabled)
        reset.clicked.connect(lambda: populate(LABELS, []))
        if any(config._SETTINGS[key][3] in os.environ for key in ("action_order", "disabled_actions")):
            self.action_list.setEnabled(False)
            reset.setEnabled(False)
            page.addWidget(note("An environment variable overrides sidebar actions."))
        update_buttons()

    def preview_toolbar(self):
        from qv.preview import layout, views
        values = {k: self.fields[k].currentData() for k in ("density", "show_icons", "metadata", "format_accents")}
        colours = self.colours()
        if values["format_accents"] == "on" and not self.fields["high_contrast"].isChecked():
            colours["accent"] = layout.COLOURS["image"]
        bar = self.layout_sample
        bar.setStyleSheet(views.STYLE.substitute(colours))
        bar.configure(values, colours)
        bar._icon.setPixmap(layout.format_icon("image", colours).pixmap(18))
        bar.set_stats([("Dimensions", "2400 × 1600"), ("Format", "JPEG"), ("Size", "1.8 MiB")])

    def preference_pages(self):
        from qv.preview import views
        page = self.page("Layouts", "layouts", "Preview Layouts")
        self.layout_sample = views.InfoBar("image-x-generic")
        page.addWidget(self.layout_sample)
        form = self.pairs(page, "Window")
        self.field(form, "inspector_open", "Show Inspector")
        self.field(form, "remember_layout", "Remember Sizes")
        self.field(form, "reading_mode", "Focus on Reading")
        self.field(form, "panel_shadow", "Panel Shadow")
        self.field(form, "opacity", "Opacity").setSuffix("%")
        self.field(form, "animation_ms", "View Transition").setSuffix(" ms")
        page.addWidget(note("Drag the inspector divider or the panel’s bottom right corner. Remember Sizes keeps both widths and panel height by preview type for this session."))
        form = self.pairs(page, "Toolbar")
        self.field(form, "metadata", "Metadata")
        self.field(form, "format_accents", "Format Accents")
        self.field(form, "show_icons", "Format Icons")
        self.field(form, "density", "Density")
        self.fields["metadata"].currentIndexChanged.connect(self.preview_toolbar)
        for key in ("show_icons", "format_accents"):
            self.fields[key].toggled.connect(self.preview_toolbar)
        page.addWidget(note("Focus on Reading hides controls on documents. Toggle Focus Mode in Options to bring them back."))
        self.samples_row(page)
        page = self.page("Accessibility", "accessibility", "Typography and Accessibility")
        form = self.form(page, "Interface")
        self.field(form, "global_font", "Interface Font", [("System", "system"), *QFontDatabase.families()])
        self.field(form, "ui_scale", "Interface Scale").setSuffix("%")
        self.field(form, "large_controls", "Larger Controls")
        self.field(form, "high_contrast", "High Contrast")
        self.field(form, "colour_hints", "Text and Symbol Hints")
        self.field(form, "reduced_motion", "Reduce Motion")
        page.addWidget(note("Reading and source fonts have independent controls under Markdown and Code."))
        self.samples_row(page)
        page = self.page("File Rules", "file-rules", "File Associations and Privacy")
        def entry(form, key, title, hint):
            field = QLineEdit(self.values[key])
            field.setObjectName("search")
            field.setMaxLength(4096)
            field.setPlaceholderText(hint)
            field.setMinimumWidth(310)
            self.register(form, key, title, field)
        form = self.form(page, "File Associations")
        entry(form, "reader_rules", "Preview Reader", "*.notes=markdown, AppConfig=json")
        entry(form, "view_rules", "Default View", "*.zip=Flat List, *.json=Tree")
        page.addWidget(note("Separate rules with commas. Exact filenames win over patterns. Readers include text, markdown, json, csv, archive, image and pdf. Use a view name from the preview toolbar."))
        form = self.form(page, "Privacy")
        entry(form, "sensitive_files", "Protected Files", "*.key, *.secret, credentials.*")
        entry(form, "trusted_projects", "Trusted Projects", "/home/me/project, /home/me/another")
        page.addWidget(note("Protected filenames block automatic file previews. Listing project roots restricts language servers to those exact repositories. Starting one still requires confirmation."))
        clear = QPushButton("Clear Saved Positions")
        clear.clicked.connect(self.clear_positions)
        page.addWidget(clear, 0, Qt.AlignLeft)
        self.samples_row(page, "Code")

    def clear_positions(self):
        from qv.preview.developer import _position_file
        try:
            _position_file().unlink(missing_ok=True)
        except OSError as exc:
            self.status.setText(str(exc))
        else:
            self.status.setText("Saved positions cleared. Open previews can save again on close.")

    def performance_page(self):
        page = self.page("Performance", "performance", "Performance")
        form = self.pairs(page, "Cache and Thumbnails")
        for key, label in [("memory_cache_mb", "Memory Cache (MiB)"), ("disk_cache_mb", "Disk Cache (MiB)"),
                           ("thumbnail_limit", "Thumbnail Limit"), ("thumbnail_quality", "Thumbnail Quality")]:
            self.field(form, key, label)
        self.fields["thumbnail_quality"].setSuffix("%")
        self.field(form, "preload", "Preload Nearby Images")
        form = self.pairs(page, "Worker Limits")
        memory = self.field(form, "worker_memory_mb", "Worker Memory (MiB)")
        memory.setSingleStep(256)
        memory.setSpecialValueText("Automatic")
        timeout = self.field(form, "worker_timeout_s", "Worker Timeout (s)")
        timeout.setSpecialValueText("Automatic")
        page.addWidget(note("Limit each preview worker’s virtual memory and total processing time. "
                            "Automatic keeps built-in safety limits. Lower limits may prevent larger "
                            "files from opening."))
        self.section(page, "Disk Usage")
        self.cache_usage = note("")
        page.addWidget(self.cache_usage)
        clear = QPushButton("Clear Disk Cache")
        clear.clicked.connect(self.clear_cache)
        page.addWidget(clear, 0, Qt.AlignLeft)
        self.measure_cache()

    def measure_cache(self):
        from qv.app.window import CACHE_DIR
        try:
            sizes = [p.stat().st_size for p in Path(CACHE_DIR).glob("*") if p.is_file() and not p.is_symlink()]
            self.cache_usage.setText(f"{len(sizes):,} cached previews  ·  {sum(sizes) / 1048576:.1f} MiB on disk")
        except OSError:
            self.cache_usage.setText("Cache size unavailable.")

    def clear_cache(self):
        result = command(str(fm.LAUNCHER), "--clear-cache")
        self.status.setText(result or "Could not confirm cache cleanup.")
        self.measure_cache()

    def engine_fields(self, page):
        form = self.pairs(page, "Notes")
        for key, label in (("notes_preview", "Rich Notes"), ("notes_links", "Local Links"),
                           ("smart_compare", "Compare Selections"), ("project_preview", "Git Projects"),
                           ("code_insights", "Code Structure"), ("photo_insights", "Photography"),
                           ("pdf_insights", "PDF Details"), ("media_insights", "Media Analysis"),
                           ("extra_readers", "Additional Formats")):
            self.field(form, key, label)
            if key == "notes_links":
                page.addWidget(note("Local Links finds backlinks and Obsidian embeds in the same folder. "
                                    "Local Markdown images work with either setting."))
                form = self.pairs(page, "Analysis")
        header = self.section(page, "Local Tools")
        self.show_help = QPushButton("Installation")
        self.show_help.setCheckable(True)
        header.addWidget(self.show_help)
        button = QPushButton("Scan Again")
        button.clicked.connect(self.refresh)
        header.addWidget(button)
        self.engine_list = note("")
        self.engine_list.setObjectName("info")
        self.engine_list.setTextFormat(Qt.RichText)
        page.addWidget(self.engine_list)
        self.install_help = note("")
        self.install_help.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.show_help.toggled.connect(self.install_help.setVisible)
        page.addWidget(self.install_help)
        if not self.setup:
            page.addWidget(note("Add plugins beside quickview.conf in the plugins folder. See docs/guides/plugins.md."))

    def scan_engines(self, shiki):
        report, missing = engine_report(fm.ROOT, shiki)
        self.engine_list.setText(report)
        self.install_help.setText(engines.install_help(missing))
        self.show_help.setVisible(bool(missing))
        self.install_help.setVisible(bool(missing) and self.show_help.isChecked())

    def renderer_fields(self, page):
        available = [name for app, name in craft.NAMES.items() if app in craft.EXTENSIONS and craft.installed(app)]
        self.section(page, "Rendering")
        detected = note(f"{len(available)} ArtCraft renderers detected. See Integrations for individual tools."
                        if available else "Built-in renderers available.")
        detected.setToolTip(", ".join(sorted(available)))
        page.addWidget(detected)
        page.addWidget(note("The sandbox reads only the selected project file. Linked assets may be missing. "
                            "Disable caching to prevent saving or reusing rendered previews."))
        form = self.pairs(page)
        self.field(form, "enhanced_previews", "Enhanced Previews")
        self.field(form, "creative_projects", "Creative Projects")
        self.field(form, "preview_cache", "Preview Cache")

    def renderer_pages(self):
        page = self.page("Renderers", "renderers", "Preview Renderers")
        self.renderer_fields(page)
        page.addWidget(note("Automatic keeps the built-in PDF, SVG and standard image views. "
                            "For Office files it tries ArtCraft, then LibreOffice and lightweight readers. "
                            "Unavailable renderers fall back automatically."))
        form = self.pairs(page, "File Types")
        for kind, app in craft.TYPES.items():
            choices = [("Automatic", "auto"), ("Built In", "builtin"), (craft.NAMES[app], app)]
            if app in craft.OFFICE:
                choices.append(("LibreOffice", "libreoffice"))
            label = kind.upper() if kind in ("pdf", "raw") else kind.title()
            self.field(form, kind + "_renderer", label, choices)
        test = QPushButton("Test Renderer")
        test.clicked.connect(self.test_renderer)
        page.addWidget(test, 0, Qt.AlignLeft)
        page = self.page("Integrations", "integrations", "ArtCraft Integrations")
        page.addWidget(note("Exports save a new copy. Quick View uses its local reader for mail previews."))
        grid = QGridLayout()
        grid.setVerticalSpacing(1)
        page.addLayout(grid)
        self.integrations = {}
        features = ("preview", "sidebar", "open", "convert")
        disabled = self.values["craft_disabled"].split("|")
        for col, label in enumerate(("Application", "Preview", "Sidebar", "Open With", "Export", "Status")):
            heading = QLabel(label)
            heading.setObjectName("column")
            grid.addWidget(heading, 0, col, Qt.AlignCenter if 1 <= col <= 4 else Qt.AlignLeft)
        for row, app in enumerate(sorted(craft.EXTENSIONS), 1):
            name = craft.NAMES[app]
            grid.addWidget(QLabel(name), row, 0)
            gui = craft.installed(app, False)
            cli = craft.installed(app)
            for col, feature in enumerate(features, 1):
                if feature == "preview" and app == "mailcraft":
                    continue
                if feature == "convert" and app not in craft.EXPORTS:
                    continue
                key = app + ":" + feature
                box = settings_ui.CheckBox()
                box.setObjectName("integration")
                box.setAccessibleName(name + " " + feature.title())
                box.setChecked(key not in disabled)
                box.setEnabled("QUICKVIEW_CRAFT_DISABLED" not in os.environ and
                               (cli if feature in ("preview", "convert") else gui))
                self.integrations[key] = box
                grid.addWidget(box, row, col, Qt.AlignCenter)
            status = "Detected" if gui and cli else (
                "CLI Only" if cli else "App Only" if gui else "Missing")
            state = note(status)
            state.setWordWrap(False)
            grid.addWidget(state, row, 5)
        self.add_artcraft_link(page)

    def add_artcraft_link(self, page):
        self.artcraft_link = QPushButton("Get ArtCraft")
        self.artcraft_link.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://getartcraft.com/")))
        page.addWidget(self.artcraft_link, 0, Qt.AlignLeft)

    def test_renderer(self):
        path, _ = QFileDialog.getOpenFileName(self, "Test Renderer")
        if path:
            self.preview_path(path)

    def preview_path(self, path):
        from qv.app import window as q
        try:
            values = self.values | self.changes()
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        if not hasattr(self, "test_window"):
            self.test_window = q.QuickView()
            self.finished.connect(lambda: self.test_window.dismiss())
            self.finished.connect(lambda: self.test_window.pool.shutdown())
        # Focus can return to Settings while the file chooser closes.
        for field in ("shiki_theme", "panel_theme"):
            values[field] = self.staged_themes.get(values[field], values[field])
        self.test_window._pending_settings = values | {"close_on_blur": "off"}
        self.test_window.show_files([path])

    def setup_pages(self):
        page = self.page("Preview Support", "engines", "Preview Support")
        self.document_fields(self.form(page))
        self.renderer_fields(page)
        self.engine_fields(page)
        page.addWidget(note("Choose individual apps in Settings → Renderers and Integrations."))
        self.add_artcraft_link(page)
        self.health(page)
        page = self.page("Test Preview", "images", "Test Preview")
        self.samples_row(page)
        page.addWidget(note("After setup, try a file in your file manager to verify the shortcut."))
        page = self.page("Ready", "performance", "Ready")
        page.addWidget(self.test_dolphin, 0, Qt.AlignLeft)
        self.summary = note("")
        page.addWidget(self.summary)
        page.addWidget(note("Press Finish to save your choices. Reopen the affected file managers "
                            "to load new shortcuts."))
        page.addWidget(note("Preview Shortcuts\n\nSpace or Esc     Close\nArrow Keys     Browse\n"
                            + "\n".join(f"{self.values[k]}     {label}" for k, label in KEYS.items())))

    def diagnostics_page(self):
        page = self.page("Diagnostics", "diagnostics", "Diagnostics")
        self.health(page)
        self.field(self.form(page, "Preview Log"), "log_level", "Log Level")
        self.log = QPlainTextEdit()
        self.log.setAccessibleName("Preview Log")
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("No log entries yet.")
        self.log.setMinimumHeight(80)
        self.log.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        page.addWidget(self.log, 1)
        self.samples_row(page)

    def read_log(self):
        from qv.app.window import LOG_FILE
        if self.fields["privacy_mode"].currentData() == "on":
            self.log.clear()
            self.log.setPlaceholderText("Privacy Mode is on.")
            return
        self.log.setPlaceholderText("No log entries yet.")
        try:
            with open(LOG_FILE, "rb") as stream:
                stream.seek(max(0, os.fstat(stream.fileno()).st_size - 16384))
                self.log.setPlainText(stream.read(16384).decode(errors="replace"))
                self.log.moveCursor(QTextCursor.End)
        except OSError:
            self.log.clear()

    def health(self, page):
        row = QHBoxLayout()
        page.addLayout(row)
        self.health_summary = note("")
        row.addWidget(self.health_summary, 1)
        self.missing = QPushButton("Unavailable")
        self.missing.setCheckable(True)
        row.addWidget(self.missing)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh)
        self.fields["office_engine"].currentIndexChanged.connect(self.refresh)
        row.addWidget(self.refresh_button)
        self.checks = settings_ui.Checks()
        self.missing.toggled.connect(self.checks.filter_missing)
        if not self.setup:
            self.copy_report = QPushButton("Copy Report")
            self.copy_report.setToolTip("Copy all checks without log entries")
            self.copy_report.clicked.connect(self.copy_checks)
            row.addWidget(self.copy_report)
        page.addWidget(self.checks)
        self.refresh()

    def copy_checks(self):
        QApplication.clipboard().setText(self.checks.text())
        self.status.setText("Report copied")

    def refresh(self):
        from qv.app.window import daemon_already_running
        self.check_follow()
        shiki = shiki_installed()
        self.scan_engines(shiki)
        running = daemon_already_running()
        sandbox = shutil.which("bwrap")
        rows, missing = support_checks(running=running, sandbox=sandbox, shiki=shiki)
        self.health_summary.setText(f"{len(rows) - missing} of {len(rows)} detected")
        self.missing.setText(f"Unavailable ({missing})")
        if not missing:
            self.missing.setChecked(False)
        self.missing.setEnabled(bool(missing))
        values = self.values | {key: widget.currentData() for key, widget in self.fields.items()
                                if key.endswith("_renderer") or key in ("office_engine", "enhanced_previews")}
        if not self.setup:
            values["craft_disabled"] = self.disabled_integrations()
        rows.insert(2, office_layout(values))
        self.checks.populate(rows, self.colours())
        self.checks.filter_missing(self.missing.isChecked())
        if hasattr(self, "log"):
            self.read_log()
        if hasattr(self, "summary"):
            self.check_shortcuts()
            self.summary.setText("\n".join([
                "Enhanced Previews  ·  " + self.fields["enhanced_previews"].currentText(),
                "Local Links  ·  " + self.fields["notes_links"].currentText(),
                "Compare Selections  ·  " + self.fields["smart_compare"].currentText(),
                "Privacy Mode  ·  " + self.fields["privacy_mode"].currentText(),
                "Preview Cache  ·  " + ("Off" if self.fields["privacy_mode"].currentData() == "on"
                                        else self.fields["preview_cache"].currentText()),
                "File Managers  ·  " + (", ".join(sorted(self.selection())) or "None"),
                "Shortcut  ·  " + self.key.currentText(),
                "Test Dolphin Shortcut opens a sample in a new window after Finish."
                if not self.test_dolphin.isHidden() else "",
                "Close When Inactive  ·  " + self.fields["close_on_blur"].currentText(),
                "Follow Dolphin  ·  " + self.fields["follow_dolphin"].currentText(),
                "Enable Desktop Accessibility" if self.enable_access.isChecked() else self.follow_status.text(),
                "Daemon  ·  " + ("Running" if running else "Not running"),
                "Sandbox  ·  " + ("Detected" if sandbox else "Missing bubblewrap"),
                self.shortcuts.text(),
            ]))

    def disabled_integrations(self):
        saved = self.values["craft_disabled"]
        original = set(saved.split("|")) - {"none", ""}
        disabled = original.difference(self.integrations)
        disabled.update(key for key, box in self.integrations.items() if not box.isChecked())
        return saved if disabled == original else "|".join(sorted(disabled)) or "none"

    def changes(self):
        from qv.preview.file_tools import LABELS
        changes = {}
        reserved = {"Q": "Close", "Ctrl+Q": "Quit", "Enter": "Open", "Menu": "Options",
                    "Space": "Close", "Esc": "Close", "Return": "Open", "Left": "Previous",
                    "Right": "Next", "Up": "Previous", "Down": "Next", "Backspace": "Back"}
        for name, widget in self.fields.items():
            if isinstance(widget, QKeySequenceEdit):
                value = widget.keySequence().toString(QKeySequence.PortableText)
                if not value:
                    raise ValueError(f"Choose a shortcut for {KEYS[name]}.")
                if value in reserved:
                    raise ValueError(f"{value} is already assigned to {reserved[value]}.")
                reserved[value] = KEYS[name]
            elif isinstance(widget, QLineEdit):
                value = widget.text().strip()
                if name in ("reader_rules", "view_rules"):
                    config.rules(value, readers=name=="reader_rules")
                if name == "markdown_css" and value and value != self.values[name]:
                    from qv.rendering.markdown import safe_css
                    if not safe_css(value):
                        raise ValueError("Use local CSS without resource loads, at-rules or markup.")
            else:
                value = widget.value() if isinstance(widget, QSpinBox) else widget.currentData()
            restoring = name in ("panel_theme", "shiki_theme") and value in self.staged_themes
            if widget.isEnabled() and (value != self.values[name] or restoring):
                changes[name] = value
        if not self.setup:
            disabled = self.disabled_integrations()
            if disabled != self.values["craft_disabled"]:
                changes["craft_disabled"] = disabled
        if not self.setup and self.action_list.isEnabled():
            items = [self.action_list.item(i) for i in range(self.action_list.count())]
            order = [item.text() for item in items]
            hidden = [item.text() for item in items if item.checkState() == Qt.Unchecked]
            if order != self.original_order:
                changes["action_order"] = "default" if order == list(LABELS) else "|".join(order)
            if set(hidden) != set(self.values["disabled_actions"].split("|")) - {"none"}:
                changes["disabled_actions"] = "|".join(hidden) or "none"
        return changes

    def save(self):
        managers = self.selection()
        key = self.key.currentData()
        try:
            changes = self.changes()
            shortcuts = None
            if (self.setup or not fm.state_file().exists() or managers != self.initial
                    or key != self.state["shortcut"] or getattr(self, "repair_requested", False)):
                shortcuts = managers, key
            startup = None
            if not self.setup and self.startup.isEnabled() and self.startup.isChecked() != self.autostart:
                startup = self.startup.isChecked()
            apply_settings(changes, self.staged_themes, shortcuts=shortcuts, startup=startup,
                           enable_access=self.enable_access.isChecked())
        except ERRORS as exc:
            self.status.setText(str(exc))
            return
        if self.setup and self.test_dolphin.isChecked():
            self.try_dolphin()
        self.accept()


if __name__ == "__main__":
    import sys
    app = QApplication(sys.argv)
    app.setApplicationName("Quick View Settings")
    app.setWindowIcon(QIcon(str(theme.APP_ICON)))
    app.setDesktopFileName("quickview-settings")
    try:
        window = Settings(setup="--setup" in sys.argv or not fm.state_file().exists())
    except ERRORS as exc:
        QMessageBox.warning(None, "Quick View Settings", str(exc))
        sys.exit(1)
    from qv.desktop.tray import announce_settings
    window.show()
    announce_settings(window)
    sys.exit(app.exec())
