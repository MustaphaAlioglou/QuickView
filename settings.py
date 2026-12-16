"""First-run setup and the QuickView Settings window."""
import configparser
from contextlib import ExitStack
import importlib.util
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from xml.etree import ElementTree as ET

from PySide6.QtCore import Qt, QProcess, QTimer, QSize, QPoint
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QIcon, QImage, QKeySequence,
                           QLinearGradient, QPainter, QPdfWriter, QPixmap, QPolygon, QTextCharFormat, QTextCursor)
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDialog, QFormLayout,
    QFileDialog, QFrame, QGridLayout, QHBoxLayout, QKeySequenceEdit, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QStackedWidget,
    QVBoxLayout, QWidget,
)

import config
import craft
from dolphin_follow import desktop_accessibility
import integrations as fm
import preview_support
import theme

ERRORS = (OSError, ValueError, ET.ParseError, configparser.Error)
KEYS = {"find_key": "Find", "fullscreen_key": "Full Screen", "source_key": "Source",
        "pin_key": "Pin"}
SAMPLES = {"Image": "png", "Audio": "wav", "Document": "pdf", "Code": "py"}
CODE = 'def welcome(name):\n    return f"Hello, {name}!"\n\nprint(welcome("QuickView"))'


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
        raise ValueError("Could not change startup. Check the QuickView user service.") from exc


def sample_image():
    image = QImage(960, 600, QImage.Format_RGB32)
    gradient = QLinearGradient(0, 0, 0, 460)
    gradient.setColorAt(0, QColor("#536cb4"))
    gradient.setColorAt(0.68, QColor("#f6ac93"))
    gradient.setColorAt(1, QColor("#ffdcac"))
    painter = QPainter(image)
    painter.fillRect(image.rect(), gradient)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#fff2c9"))
    painter.drawEllipse(580, 150, 166, 166)
    for colour, heights in [
        ("#7e6891", (395, 314, 184, 305, 214, 380, 291, 263, 341)),
        ("#51477b", (202, 261, 387, 344, 408, 382, 320, 395, 419)),
        ("#292b59", (366, 395, 434, 512, 501, 429, 414, 340, 260)),
    ]:
        painter.setBrush(QColor(colour))
        painter.drawPolygon(QPolygon([QPoint(i * 120, y) for i, y in enumerate(heights)]
                                     + [QPoint(960, 600), QPoint(0, 600)]))
    painter.end()
    return image


def make_sample(path, kind):
    if kind == "Code":
        path.write_text(CODE)
    elif kind == "Audio":
        import math
        import wave
        with wave.open(str(path), "wb") as stream:
            stream.setparams((1, 1, 16000, 0, "NONE", ""))
            for tone in (262, 330, 392, 523):
                stream.writeframes(bytes(round(128 + 22 * math.sin(i * math.pi / 8000)
                                               * math.sin(i * math.tau * tone / 16000))
                                         for i in range(8000)))
    elif kind == "Document":
        writer = QPdfWriter(str(path))
        writer.setResolution(96)
        painter = QPainter(writer)
        painter.setFont(QFont("Sans Serif", 24))
        painter.drawText(40, 70, "Welcome to QuickView")
        painter.setFont(QFont("Sans Serif", 13))
        painter.drawText(40, 120, "Try zooming in, then press Space to close this document.")
        painter.end()
    elif not sample_image().save(str(path)):
        raise OSError("Could not generate the image sample.")


def shiki_installed():
    node = shutil.which("node", path=os.defpath)
    version = command(node, "--version") if node else ""
    major = version.lstrip("v").split(".")[0]
    return (major.isdigit() and int(major) >= 20
            and (fm.ROOT / "shiki/node_modules/shiki/package.json").is_file())


def default_manager():
    desktop = command("xdg-mime", "query", "default", "inode/directory").lower()
    for name, executable in fm.MANAGERS.items():
        if executable in desktop and shutil.which(executable):
            if name == "PCManFM" and "pcmanfm-qt" in desktop:
                continue
            return name
    return None


def note(text):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    return label


class Settings(QDialog):
    def __init__(self, setup=False):
        super().__init__()
        self.setup = setup
        self.setWindowTitle("QuickView Setup" if setup else "QuickView Settings")
        self.setWindowIcon(QIcon.fromTheme("document-preview"))
        self.resize(820, 640)
        self.values = config.load(config.CONFIG_FILE)
        self.fields = {}
        self.managers = {}
        self.samples = None
        self.state = fm.state()
        self.setStyleSheet("""
            QListWidget { border: none; border-radius: 9px; background: palette(alternate-base); }
            QListWidget::item { padding: 8px; border-radius: 6px; }
            QListWidget::item:selected { background: palette(highlight); color: palette(highlighted-text); }
            QComboBox, QSpinBox, QKeySequenceEdit { min-height: 26px; }
            QPushButton { min-height: 25px; padding: 2px 10px; }
            QLabel#heading { font-size: 21px; font-weight: 600; }
            QPushButton#demo { font-size: 18px; min-height: 220px; border-radius: 12px; background: palette(alternate-base); }
            QPushButton#demo:checked { background: #1c1c1c; color: #ebebeb; }
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 18, 18, 16)
        row = QHBoxLayout()
        outer.addLayout(row, 1)
        self.nav = QListWidget()
        self.nav.setFixedWidth(190)
        self.pages = QStackedWidget()
        row.addWidget(self.nav)
        row.addWidget(self.pages, 1)

        if setup:
            page = self.page("Welcome", "document-preview", "Preview Files")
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
                                "you select Finish. You can change these choices later in QuickView Settings."))
        else:
            self.general_page()
        self.manager_page()
        self.shortcut_page()
        self.appearance_page()
        if setup:
            self.setup_pages()
        else:
            self.renderer_pages()
            self.engine_fields(self.page("Engines", "preferences-plugin", "Preview Engines"))
            self.view_pages()
            self.code_page()
            self.actions_page()
            self.performance_page()
            self.diagnostics_page()

        self.status = note("")
        outer.addWidget(self.status)
        controls = QHBoxLayout()
        outer.addLayout(controls)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        controls.addWidget(cancel)
        controls.addStretch()
        self.back = QPushButton("Back")
        self.back.clicked.connect(lambda: self.nav.setCurrentRow(self.nav.currentRow() - 1))
        controls.addWidget(self.back)
        self.next = QPushButton()
        self.next.clicked.connect(self.advance)
        controls.addWidget(self.next)
        self.nav.currentRowChanged.connect(self.switch)
        self.nav.setCurrentRow(0)

    def page(self, title, icon, heading):
        self.nav.addItem(QListWidgetItem(QIcon.fromTheme(icon), title))
        widget = QWidget()
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setWidget(widget)
        self.pages.addWidget(area)
        page = QVBoxLayout(widget)
        page.setContentsMargins(20, 8, 8, 8)
        page.setSpacing(13)
        page.setAlignment(Qt.AlignTop)
        label = note(heading)
        label.setObjectName("heading")
        page.addWidget(label)
        return page

    def switch(self, index):
        self.pages.setCurrentIndex(index)
        self.back.setVisible(self.setup and index > 0)
        last = index == self.pages.count() - 1
        self.next.setText(("Finish" if last else "Next") if self.setup else "Apply")
        self.next.setDefault(True)
        if self.setup and last:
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

    def samples_row(self, page):
        row = QHBoxLayout()
        page.addLayout(row)
        sample = QComboBox()
        sample.addItems(list(SAMPLES))
        row.addWidget(sample, 1)
        button = QPushButton("Test Preview")
        button.clicked.connect(lambda: self.test_preview(sample.currentText()))
        row.addWidget(button)
        page.addWidget(note("Samples are generated locally and open with your saved settings. "
                            "Press Space or Esc to close the preview."))

    def test_preview(self, kind):
        try:
            if not self.samples:
                self.samples = tempfile.TemporaryDirectory(prefix="quickview-samples-")
                self.destroyed.connect(self.samples.cleanup)
            path = Path(self.samples.name) / ("Welcome." + SAMPLES[kind])
            if not path.exists():
                make_sample(path, kind)
            subprocess.Popen([fm.LAUNCHER, path])
        except ERRORS as exc:
            self.status.setText(str(exc))

    def general_page(self):
        page = self.page("General", "preferences-system", "General")
        startup = startup_state()
        self.autostart = startup == "enabled"
        self.startup = QCheckBox("Autostart")
        self.startup.setChecked(self.autostart)
        self.startup.setEnabled(startup in ("enabled", "disabled"))
        page.addWidget(self.startup)
        if not self.startup.isEnabled():
            page.addWidget(note("Startup requires the QuickView systemd user service."))
        form = self.form(page)
        self.field(form, "position", "Window Position", [("Centre", "centre"), ("Remember", "remember")])
        self.field(form, "open_mode", "Open", [("Default App", "default"), ("Choose App", "choose")])
        self.navigation_fields(page)
        self.document_fields(self.form(page))
        self.samples_row(page)

    def navigation_fields(self, page):
        form = self.form(page)
        self.field(form, "close_on_blur", "Close When Inactive")
        self.field(form, "follow_dolphin", "Follow Dolphin")
        page.addWidget(note("Use the arrow keys to browse. Pin Window keeps a preview open when you switch apps."))
        self.follow_status = note("")
        page.addWidget(self.follow_status)
        self.enable_access = QCheckBox("Enable Desktop Accessibility")
        page.addWidget(self.enable_access)

    def check_follow(self):
        self.enable_access.hide()
        if "Dolphin" not in self.selection():
            message = "Select Dolphin in File Managers to follow its selection."
        elif self.fields["follow_dolphin"].currentData() == "off":
            message = "Follow Dolphin is off. Desktop accessibility stays unchanged."
        else:
            try:
                if desktop_accessibility():
                    message = "Ready to follow Dolphin. QuickView keeps the selected item in view."
                else:
                    self.enable_access.show()
                    message = ("Following Dolphin needs desktop accessibility. Enabling it lets other local "
                               "accessibility clients inspect application windows. Leave it off to browse "
                               "inside QuickView only.")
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
        page = self.page("File Managers", "system-file-manager", "File Managers")
        default = default_manager()
        selected = set(self.state["managers"])
        if not fm.state_file().exists():
            if default:
                selected.add(default)
            if (fm.data_home() / "kio/servicemenus/quickview-servicemenu.desktop").exists():
                selected.add("Dolphin")
        self.initial = selected.copy()
        page.addWidget(note("Select where Quick Look appears. Unchecking a managed integration "
                            "restores its previous files. Restart the affected file manager after setup."))
        actions = {"Dolphin": "Quick Look", "Nautilus": "Scripts", "Nemo": "Quick Look",
                   "Caja": "Scripts", "Thunar": "Custom Action", "COSMIC Files": "Open With",
                   "Pantheon Files": "Contractor"}
        form = self.form(page)
        form.setLabelAlignment(Qt.AlignLeft)
        form.setVerticalSpacing(10)
        for name, exe in fm.MANAGERS.items():
            check = QCheckBox(name)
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
        page = self.page("Shortcuts", "preferences-desktop-keyboard", "Preview Shortcut")
        self.key = QComboBox()
        for label, key in (("Space", "Space"), ("Ctrl+Shift+Space", "Ctrl+Shift+Space"),
                           ("Menu Only", "")):
            self.key.addItem(label, key)
        self.key.setCurrentIndex(max(0, self.key.findData(self.state["shortcut"])))
        page.addWidget(self.key)
        page.addWidget(note("Dolphin and Thunar can use either shortcut. Space replaces Dolphin’s "
                            "selection mode binding. Existing custom conflicts are left untouched."))
        page.addWidget(note("Nautilus and Nemo use their native Space preview when Space is selected. "
                            "If Sushi or Nemo Preview is installed, QuickView leaves it in place. "
                            "Other file managers use the actions on the previous page."))
        self.shortcuts = note("")
        page.addWidget(self.shortcuts)
        if not self.setup:
            repair = QPushButton("Repair")
            repair.clicked.connect(self.repair)
            page.addWidget(repair)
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
        self.fields["follow_dolphin"].currentIndexChanged.connect(self.check_follow)
        if not self.setup:
            page.addWidget(note("Inside QuickView, select a field and press a new shortcut."))
            form = self.form(page)
            for key, label in KEYS.items():
                widget = QKeySequenceEdit(QKeySequence(self.values[key]))
                widget.setMaximumSequenceLength(1)
                self.register(form, key, label, widget)

    def check_shortcuts(self):
        if not self.setup:
            self.dolphin_windows.clear()
            self.dolphin_windows.hide()
            self.dolphin_shortcuts.hide()
        lines = []
        key = self.key.currentData()
        managers = self.selection()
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
                try:
                    keys = ", ".join(fm.dolphin_shortcuts()) or "not assigned"
                except ERRORS:
                    keys = "cannot read Dolphin settings"
                lines.append(f"{version}  ·  Saved shortcut: {keys}")
            if key and match and tuple(map(int, match.groups())) < (26, 12):
                lines.append("Before 26.12, a desktop settings refresh can drop the shortcut. "
                             "Right-click → Quick Look also opens the preview.")
            if key:
                lines.append(f"If {key} stops working, right-click the selected file in Dolphin, "
                             f"press Esc to close the menu, then try {key} again.")
        for name in fm.PREVIEWERS:
            owner = fm.provider(name) if name in managers and key == "Space" else None
            if owner:
                lines.append(f"{name} already uses {owner}. Menu action only.")
        self.shortcuts.setText("\n".join(lines) or "No known conflicts in the selected file managers.")

    def selection(self):
        return {name for name, check in self.managers.items() if check.isChecked()}

    def repair(self):
        self.check_shortcuts()
        self.status.setText("Apply to recreate missing actions and save shortcuts.")
        self.repair_requested = True
        if "Dolphin" not in self.selection() or not self.key.currentData():
            return
        windows = fm.dolphin_windows()
        if windows is None:
            info = "Cannot check open windows. Find Quick Look in Dolphin’s Configure Keyboard Shortcuts."
        elif not windows:
            info = "No open Dolphin windows found."
        else:
            for title, service, path, registered in windows:
                if registered:
                    self.dolphin_windows.addItem(title, (service, path))
            count = self.dolphin_windows.count()
            self.dolphin_windows.setVisible(count > 1)
            self.dolphin_shortcuts.setVisible(count > 0)
            info = f"Quick Look is registered in {count} of {len(windows)} open Dolphin windows."
            if count:
                info += (" Dolphin does not report the active key. To check the binding, "
                         "open Dolphin Shortcuts and search for Quick Look.")
            if count < len(windows):
                info += " For missing actions, choose Apply and open a new Dolphin window."
        self.shortcuts.setText(self.shortcuts.text() + "\n" + info)

    def open_dolphin_shortcuts(self):
        if not fm.open_dolphin_shortcuts(*self.dolphin_windows.currentData()):
            self.status.setText("Cannot reach that Dolphin window. Choose Repair to check again.")

    def form(self, page):
        form = QFormLayout()
        form.setVerticalSpacing(14)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        page.addLayout(form)
        return form

    def field(self, form, key, label, choices=None):
        value = self.values[key]
        if isinstance(value, int) and choices is None:
            widget = QSpinBox()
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
        form.addRow(label, widget)
        self.fields[key] = widget

    def appearance_page(self):
        page = self.page("Appearance", "preferences-desktop-theme", "Appearance")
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
        form = self.form(page)
        panel = self.field(form, "panel_theme", "Preview Panel",
                           [("Quick Look · Dark", "quicklook"), ("Follow System", "breeze")])
        accent = self.field(form, "accent", "Accent", [("Default", "system"), ("Blue", "#397bd3"),
                            ("Violet", "#8256ce"), ("Green", "#27775b"), ("Orange", "#bd591d")])
        custom = QPushButton("Custom Colour")
        custom.setEnabled(accent.isEnabled())
        custom.clicked.connect(self.choose_colour)
        form.addRow("", custom)
        radius = self.field(form, "corner_radius", "Corner Radius")
        width = self.field(form, "sidebar_width", "Sidebar Width")
        for spin in (radius, width):
            spin.setSuffix(" px")
            spin.valueChanged.connect(self.preview_panel)
        icons = {folder.parent.name for root in QIcon.themeSearchPaths() if not root.startswith(":")
                 for folder in Path(root).glob("*/index.theme")}
        self.field(form, "icon_theme", "Icons", [("System · " + (QIcon.themeName() or "Qt"), "system"),
                   *((name, name) for name in sorted(icons, key=str.casefold))])
        self.field(form, "book_theme", "Books && Markdown")
        panel.currentIndexChanged.connect(self.preview_panel)
        accent.currentIndexChanged.connect(self.preview_panel)
        self.preview_panel()
        page.addWidget(note("Follow System uses the desktop palette. Missing icons fall back to Qt."))

    def choose_colour(self):
        accent = self.fields["accent"]
        colour = QColorDialog.getColor(QColor(self.colours()["accent"]), self, "Accent")
        if colour.isValid():
            if accent.findData(colour.name()) < 0:
                accent.addItem(colour.name(), colour.name())
            accent.setCurrentIndex(accent.findData(colour.name()))

    def colours(self):
        colours = theme.load(self.fields["panel_theme"].currentData(), self.palette())
        accent = self.fields["accent"].currentData()
        if QColor.isValidColorName(accent):
            colours["accent"] = QColor(accent).name()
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
        form = self.form(self.page("Images", "image-x-generic", "Images"))
        zoom = self.field(form, "image_zoom", "Initial Zoom")
        zoom.setSuffix("%")
        zoom.setSpecialValueText("Fit")
        self.field(form, "image_background", "Background")
        binary = [("On", 1), ("Off", 0)]
        self.field(form, "image_filmstrip", "Filmstrip", binary)
        self.field(form, "image_metadata", "Metadata", binary)
        form = self.form(self.page("Media", "audio-x-generic", "Audio & Video"))
        self.field(form, "media_volume", "Volume").setSuffix("%")
        for key, label in [("media_autoplay", "Autoplay"), ("media_loop", "Loop"),
                           ("media_artwork", "Album Artwork"), ("media_subtitles", "Embedded Subtitles")]:
            self.field(form, key, label)
        form = self.form(self.page("Folders", "folder", "Folders"))
        self.field(form, "folder_mode", "View")
        self.field(form, "folder_zoom", "Initial Zoom").setSuffix("%")
        self.field(form, "folder_sort", "Sort By")
        self.field(form, "show_hidden", "Show Hidden Files")

    def code_page(self):
        page = self.page("Code", "text-x-script", "Code")
        form = self.form(page)
        form.setVerticalSpacing(10)
        styles = {self.values["code_style"]}
        try:
            from pygments.styles import get_all_styles
            styles.update(get_all_styles())
        except ImportError:
            pass
        self.field(form, "highlighter", "Source Highlighting",
                   [("Pygments", "pygments"), ("Shiki", "shiki")])
        self.field(form, "code_style", "Pygments Style", sorted(styles))
        self.field(form, "shiki_theme", "Shiki Theme",
                   [(name.replace("-", " ").title().replace("Github", "GitHub"), name)
                    for name in config._CHOICES["shiki_theme"]])
        engine = self.fields["highlighter"]
        if not shiki_installed():
            engine.model().item(engine.findData("shiki")).setEnabled(False)
            page.addWidget(note("Shiki needs system Node.js 20+ and the optional Shiki package. "
                                "QuickView will use Pygments until both are installed."))

        hint = note("")
        page.addWidget(hint)

        def update_theme():
            shiki = engine.currentData() == "shiki"
            form.setRowVisible(self.fields["shiki_theme"], shiki)
            hint.setText("Auto matches the panel. Pygments supplies fallback colours and "
                         "highlights code blocks in Markdown." if shiki else
                         "For a light panel, try the friendly Pygments style.")

        engine.currentIndexChanged.connect(update_theme)
        update_theme()
        fonts = [(name, name) for name in QFontDatabase.families() if QFontDatabase.isFixedPitch(name)]
        self.field(form, "code_font", "Font", [("Monospace", "monospace"), *fonts])
        self.field(form, "code_size", "Font Size").setSuffix(" px")
        self.field(form, "code_indent", "Tab Width")
        self.field(form, "code_wrap", "Wrap Lines")
        self.field(form, "code_minimap", "Minimap")
        self.code_sample = QPlainTextEdit()
        self.code_sample.setReadOnly(True)
        self.code_sample.setFixedHeight(136)
        page.addWidget(self.code_sample)
        for name in ("code_font", "code_style", "shiki_theme", "highlighter", "code_wrap"):
            self.fields[name].currentIndexChanged.connect(self.preview_code)
        for name in ("code_size", "code_indent"):
            self.fields[name].valueChanged.connect(self.preview_code)
        self.sample_job = None
        self.preview_code()

    def preview_code(self):
        from renderers import highlight_text
        sample, c = self.code_sample, self.colours()
        font = QFont(self.fields["code_font"].currentData())
        font.setPixelSize(self.fields["code_size"].value())
        sample.setFont(font)
        wrap = self.fields["code_wrap"].currentData() == "on"
        sample.setLineWrapMode(QPlainTextEdit.WidgetWidth if wrap else QPlainTextEdit.NoWrap)
        sample.setStyleSheet(f"background: {c['bg']}; color: {c['text']}; border-radius: 8px; padding: 6px;")
        # This is a fixed, local example. User files are only highlighted in the jail.
        code = CODE.replace("    ", " " * self.fields["code_indent"].value())
        sample.setPlainText(code)

        def paint(result):
            cursor = QTextCursor(sample.document())
            cursor.select(QTextCursor.Document)
            cursor.setCharFormat(QTextCharFormat())
            for start, length, index in result.get("spans", []):
                colour = QTextCharFormat()
                colour.setForeground(QColor(result["styles"][index]))
                cursor.setPosition(start)
                cursor.setPosition(start + length, QTextCursor.KeepAnchor)
                cursor.setCharFormat(colour)

        paint(highlight_text(BytesIO(code.encode()), "demo.py", 1024, self.fields["code_style"].currentData()))
        if self.sample_job:
            self.sample_job.kill()
        if (self.fields["highlighter"].currentData() != "shiki" or
                not self.nav.currentItem() or self.nav.currentItem().text() != "Code"):
            return
        name = self.fields["shiki_theme"].currentData()
        if name == "auto":
            name = "github-dark" if QColor(c["bg"]).lightness() < 128 else "github-light"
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
                        paint(json.loads(bytes(job.readAllStandardOutput())))
                    except (ValueError, KeyError, IndexError):
                        pass
            job.deleteLater()

        job.finished.connect(finished)
        job.start(node, ["--max-old-space-size=128", str(fm.ROOT / "shiki/highlight.mjs")])
        job.write(json.dumps({"text": code, "languages": ["python"], "theme": name}).encode())
        job.closeWriteChannel()
        QTimer.singleShot(3000, job, job.kill)

    def actions_page(self):
        from file_tools import LABELS
        page = self.page("Actions", "edit-select-all", "Sidebar Actions")
        page.addWidget(note("Tick the actions to show and drag to reorder them. "
                            "The menu still offers all actions available for each file."))
        self.action_list = QListWidget()
        self.action_list.setMinimumHeight(310)
        self.action_list.setDragDropMode(QAbstractItemView.InternalMove)
        self.action_list.setDefaultDropAction(Qt.MoveAction)
        page.addWidget(self.action_list, 1)
        reset = QPushButton("Restore Defaults")
        page.addWidget(reset)
        order = self.values["action_order"].split("|")
        disabled = self.values["disabled_actions"].split("|")
        self.original_order = list(dict.fromkeys([name for name in order if name in LABELS] + list(LABELS)))

        def populate(names, hidden):
            self.action_list.clear()
            for name in names:
                item = QListWidgetItem(name, self.action_list)
                item.setCheckState(Qt.Unchecked if name in hidden else Qt.Checked)
                item.setFlags(item.flags() & ~Qt.ItemIsDropEnabled)
        populate(self.original_order, disabled)
        reset.clicked.connect(lambda: populate(LABELS, []))
        if any(config._SETTINGS[key][3] in os.environ for key in ("action_order", "disabled_actions")):
            self.action_list.setEnabled(False)
            reset.setEnabled(False)
            page.addWidget(note("An environment variable overrides sidebar actions."))

    def performance_page(self):
        page = self.page("Performance", "speedometer", "Performance")
        form = self.form(page)
        for key, label in [("memory_cache_mb", "Memory Cache (MiB)"), ("disk_cache_mb", "Disk Cache (MiB)"),
                           ("thumbnail_limit", "Thumbnail Limit"), ("thumbnail_quality", "Thumbnail Quality")]:
            self.field(form, key, label)
        self.fields["thumbnail_quality"].setSuffix("%")
        self.cache_usage = note("")
        page.addWidget(self.cache_usage)
        clear = QPushButton("Clear Disk Cache")
        clear.clicked.connect(self.clear_cache)
        page.addWidget(clear)
        self.measure_cache()

    def measure_cache(self):
        from quickview import CACHE_DIR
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
        form = self.form(page)
        for key, label in (("notes_preview", "Rich Notes"), ("notes_links", "Local Links"),
                           ("smart_compare", "Compare Selections"), ("project_preview", "Git Projects"),
                           ("code_insights", "Code Structure"), ("photo_insights", "Photography"),
                           ("pdf_insights", "PDF Details"), ("media_insights", "Media Analysis"),
                           ("extra_readers", "Additional Formats")):
            self.field(form, key, label)
            if key == "notes_links":
                form.addRow(note("Local Links lets a note read notes and images in its folder for backlinks and embeds. "
                                 "Leave it off to keep notes isolated."))
        self.engine_list = note("")
        page.addWidget(self.engine_list)
        button = QPushButton("Scan Again")
        button.clicked.connect(self.refresh)
        page.addWidget(button)

    def scan_engines(self):
        lines = []
        missing = []
        for group, tools in preview_support.engine_groups(fm.ROOT).items():
            found = []
            for label, available in tools.items():
                (found if available else missing).append(label)
            if found:
                lines.append(group + "  ·  " + ", ".join(found))
        if missing:
            lines.append("Unavailable  ·  " + ", ".join(missing))
        self.engine_list.setText("\n".join(lines))

    def renderer_fields(self, page):
        available = [name for app, name in craft.NAMES.items() if app in craft.EXTENSIONS and craft.installed(app)]
        page.addWidget(note("Detected  ·  " + (", ".join(sorted(available)) or "Built In")))
        page.addWidget(note("Enhanced previews run locally in the sandbox. Project previews can only read "
                            "the selected file, so linked assets may be missing. Turn off caching to avoid "
                            "reusing or saving rendered pages and images."))
        form = self.form(page)
        self.field(form, "enhanced_previews", "Enhanced Previews")
        self.field(form, "creative_projects", "Creative Projects")
        self.field(form, "preview_cache", "Preview Cache")
        return form

    def renderer_pages(self):
        page = self.page("Renderers", "document-preview", "Preview Renderers")
        form = self.renderer_fields(page)
        page.addWidget(note("Automatic keeps the built-in PDF, SVG and standard image views. "
                            "For Office files it tries ArtCraft, then LibreOffice and lightweight readers. "
                            "Unavailable renderers fall back automatically."))
        for kind, app in craft.TYPES.items():
            choices = [("Automatic", "auto"), ("Built In", "builtin"), (craft.NAMES[app], app)]
            if app in craft.OFFICE:
                choices.append(("LibreOffice", "libreoffice"))
            self.field(form, kind + "_renderer", kind.upper() if kind in ("pdf", "raw") else kind.title(), choices)
        test = QPushButton("Test Renderer")
        test.clicked.connect(self.test_renderer)
        page.addWidget(test)
        page = self.page("Integrations", "preferences-plugin", "ArtCraft Integrations")
        page.addWidget(note("Choose which tools can preview, open or export files. Exports always save a new copy. "
                            "Mail previews use QuickView’s local reader."))
        grid = QGridLayout()
        page.addLayout(grid)
        self.integrations = {}
        features = ("preview", "sidebar", "open", "convert")
        disabled = self.values["craft_disabled"].split("|")
        for col, label in enumerate(("Application", "Preview", "Sidebar", "Open With", "Export", "Status")):
            grid.addWidget(QLabel(label), 0, col)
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
                box = QCheckBox()
                box.setAccessibleName(name + " " + feature.title())
                box.setChecked(key not in disabled)
                box.setEnabled("QUICKVIEW_CRAFT_DISABLED" not in os.environ and
                               (cli if feature in ("preview", "convert") else gui))
                self.integrations[key] = box
                grid.addWidget(box, row, col, Qt.AlignCenter)
            status = "Detected" if gui and cli else (
                "CLI Only" if cli else "App Only" if gui else "Missing")
            grid.addWidget(QLabel(status), row, 5)
        link = QLabel('<a href="https://getartcraft.com/">Get ArtCraft</a>')
        link.setOpenExternalLinks(True)
        page.addWidget(link)

    def test_renderer(self):
        import quickview as q
        path, _ = QFileDialog.getOpenFileName(self, "Test Renderer")
        if not path:
            return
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
        self.test_window._pending_settings = values | {"close_on_blur": "off"}
        self.test_window.show_files([path])

    def setup_pages(self):
        page = self.page("Preview Support", "preferences-plugin", "Preview Support")
        self.document_fields(self.form(page))
        self.renderer_fields(page)
        self.engine_fields(page)
        page.addWidget(note("Choose individual apps in Settings → Renderers and Integrations."))
        link = QLabel('<a href="https://getartcraft.com/">Get ArtCraft</a>')
        link.setOpenExternalLinks(True)
        page.addWidget(link)
        self.health(page)
        page = self.page("Test Preview", "document-preview", "Test Preview")
        self.samples_row(page)
        page.addWidget(note("After setup, try a file in your file manager to verify the shortcut."))
        page = self.page("Ready", "dialog-ok", "Ready")
        self.summary = note("")
        page.addWidget(self.summary)
        page.addWidget(note("Press Finish to save your choices. Reopen the affected file managers "
                            "to load new shortcuts."))
        page.addWidget(note("Preview Shortcuts\n\nSpace or Esc     Close\nArrow Keys     Browse\n"
                            + "\n".join(f"{self.values[k]}     {label}" for k, label in KEYS.items())))

    def diagnostics_page(self):
        page = self.page("Diagnostics", "dialog-information", "Diagnostics")
        self.health(page)
        self.field(self.form(page), "log_level", "Log Level")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("No log entries yet.")
        self.log.setMinimumHeight(125)
        page.addWidget(self.log)
        self.samples_row(page)
        self.read_log()

    def read_log(self):
        from quickview import LOG_FILE
        try:
            with open(LOG_FILE, "rb") as stream:
                stream.seek(max(0, os.fstat(stream.fileno()).st_size - 16384))
                self.log.setPlainText(stream.read(16384).decode(errors="replace"))
                self.log.moveCursor(QTextCursor.End)
        except OSError:
            self.log.clear()

    def health(self, page):
        self.checks = note("")
        page.addWidget(self.checks)
        check = QPushButton("Refresh")
        check.clicked.connect(self.refresh)
        self.fields["office_engine"].currentIndexChanged.connect(self.refresh)
        page.addWidget(check)
        self.refresh()

    def refresh(self):
        from renderers import office_suite
        from quickview import daemon_already_running
        self.check_follow()
        self.scan_engines()
        running = daemon_already_running()
        sandbox = shutil.which("bwrap")
        status = [("QuickView Daemon", running), ("Sandbox · bubblewrap", sandbox),
                  ("Media Metadata · ffprobe", preview_support.executable("ffprobe")),
                  ("Exports & Scrubbing · FFmpeg", preview_support.executable("ffmpeg")),
                  ("Source · Shiki", shiki_installed()),
                  ("Page OCR · pdftoppm + Tesseract", preview_support.page_ocr_available()),
                  ("PdfCraft OCR Fallback · Tesseract",
                   craft.installed("pdfcraft") and preview_support.executable("tesseract")),
                  ("Legacy Office · catdoc / catppt / xls2csv",
                   all(preview_support.executable(tool) for tool in ("catdoc", "catppt", "xls2csv")))]
        for name, tool in (("PDF Page Export", "pdftoppm"), ("PDF Text", "pdftotext"),
                           ("PDF Images", "pdfimages"), ("Git Repositories", "git")):
            status.append((f"{name} · {tool}", preview_support.executable(tool)))
        for name, tool in (("Archive Testing", "7z"), ("AppImage", "unsquashfs"),
                           ("Printing", "lp"), ("Binary Dependencies", "readelf")):
            status.append((f"{name} · {tool}", shutil.which(tool)))
        for name, module in [("PDF", "QtPdf"), ("Web Previews", "QtWebEngineWidgets"),
                             ("Playback", "QtMultimedia"), ("Native Space · GNOME / Nemo", "QtDBus")]:
            status.append((name, importlib.util.find_spec("PySide6." + module)))
        lines = [f"{name}  ·  {'Detected' if ok else 'Unavailable'}" for name, ok in status]
        office = self.fields["office_engine"].currentData() == "libreoffice" and office_suite()
        lines.insert(2, "Office Layout  ·  " + ("LibreOffice" if office else "Built In"))
        values = self.values | {key: widget.currentData() for key, widget in self.fields.items()
                                if key.endswith("_renderer") or key in ("office_engine", "enhanced_previews")}
        engines = [craft.renderer("test." + ext, values) for ext in ("docx", "xlsx", "pptx")]
        names = [craft.NAMES[engine] for engine in engines if engine in craft.NAMES]
        if names:
            lines[2] = "Office Layout  ·  " + ", ".join(names) + "  ·  Built In Fallback"
        self.checks.setText("\n".join(lines))
        if hasattr(self, "log"):
            self.read_log()
        if hasattr(self, "summary"):
            self.check_shortcuts()
            self.summary.setText("\n".join([
                "Enhanced Previews  ·  " + self.fields["enhanced_previews"].currentText(),
                "Local Links  ·  " + self.fields["notes_links"].currentText(),
                "Compare Selections  ·  " + self.fields["smart_compare"].currentText(),
                "Preview Cache  ·  " + self.fields["preview_cache"].currentText(),
                "File Managers  ·  " + (", ".join(sorted(self.selection())) or "None"),
                "Shortcut  ·  " + self.key.currentText(),
                "Close When Inactive  ·  " + self.fields["close_on_blur"].currentText(),
                "Follow Dolphin  ·  " + self.fields["follow_dolphin"].currentText(),
                "Enable Desktop Accessibility" if self.enable_access.isChecked() else self.follow_status.text(),
                "Daemon  ·  " + ("Running" if running else "Not running"),
                "Sandbox  ·  " + ("Detected" if sandbox else "Missing bubblewrap"),
                self.shortcuts.text(),
            ]))

    def changes(self):
        from file_tools import LABELS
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
            else:
                value = widget.value() if isinstance(widget, QSpinBox) else widget.currentData()
            if widget.isEnabled() and value != self.values[name]:
                changes[name] = value
        if not self.setup:
            original = set(self.values["craft_disabled"].split("|")) - {"none", ""}
            disabled = original.difference(self.integrations)
            disabled.update(key for key, box in self.integrations.items() if not box.isChecked())
            if disabled != original:
                changes["craft_disabled"] = "|".join(sorted(disabled)) or "none"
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
            with ExitStack() as undo:
                if (self.setup or not fm.state_file().exists() or managers != self.initial
                        or key != self.state["shortcut"] or getattr(self, "repair_requested", False)):
                    fm.apply(managers, key, rollback=undo)
                path = Path(config.CONFIG_FILE).resolve()
                if changes or not path.exists():
                    restore = fm.undo_write(path)
                    config.save(changes, path)
                    undo.callback(restore)
                if not self.setup and self.startup.isEnabled() and self.startup.isChecked() != self.autostart:
                    set_startup(self.startup.isChecked())
                    undo.callback(set_startup, self.autostart)
                if self.enable_access.isChecked() and not desktop_accessibility(enable=True):
                    raise ValueError("Could not enable desktop accessibility. Retry or uncheck it to continue.")
                undo.pop_all()
        except ERRORS as exc:
            self.status.setText(str(exc))
            return
        self.accept()


if __name__ == "__main__":
    import sys
    from PySide6.QtWidgets import QApplication
    app = QApplication(sys.argv)
    app.setApplicationName("QuickView Settings")
    app.setDesktopFileName("quickview-settings")
    try:
        window = Settings(setup="--setup" in sys.argv or not fm.state_file().exists())
    except ERRORS as exc:
        QMessageBox.warning(None, "QuickView Settings", str(exc))
        sys.exit(1)
    window.show()
    sys.exit(app.exec())
