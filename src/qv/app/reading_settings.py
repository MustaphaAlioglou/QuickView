"""Source appearance, per-language preferences and Markdown test pages."""

import json
from io import BytesIO

from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from qv.desktop import config
from qv.preview import code_view, developer


def _language_dialog(parent, field, styles):
    from pygments.lexers import get_all_lexers

    profiles = developer.profiles(field.currentData())
    dialog = QDialog(parent)
    dialog.setWindowTitle("Language Overrides")
    dialog.setObjectName("preferences")
    form = QFormLayout(dialog)
    language = QComboBox()
    names = {name for name, *_ in get_all_lexers(plugins=False)} | {"Log"}
    language.addItems(sorted(profiles) + sorted(names - profiles.keys()))
    language.setCurrentText(next(iter(profiles), "Python"))
    form.addRow("Language", language)
    fields = {}
    for key, label in (
        ("code_style", "Pygments Style"),
        ("code_size", "Font Size"),
        ("code_indent", "Tab Width"),
        ("code_weight", "Font Weight"),
        ("code_spacing", "Line Gap"),
    ):
        if key in ("code_style", "code_weight"):
            editor = QComboBox()
            editor.addItem("Use Default", None)
            for item in styles if key == "code_style" else config._CHOICES[key]:
                editor.addItem(item, item)
        else:
            editor = QSpinBox()
            low, high = config._SETTINGS[key][-2:]
            editor.setRange(low - 1, high)
            editor.setSpecialValueText("Use Default")
        form.addRow(label, editor)
        fields[key] = editor
    buttons = QDialogButtonBox(QDialogButtonBox.Cancel | QDialogButtonBox.Ok)
    remove = buttons.addButton("Remove", QDialogButtonBox.DestructiveRole)
    form.addRow(buttons)

    def populate():
        current = profiles.get(language.currentText(), {})
        remove.setEnabled(bool(current))
        for key, editor in fields.items():
            if isinstance(editor, QSpinBox):
                editor.setValue(current.get(key, editor.minimum()))
            else:
                editor.setCurrentIndex(max(0, editor.findData(current.get(key))))

    language.currentIndexChanged.connect(populate)
    populate()
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    remove.clicked.connect(lambda: dialog.done(2))
    answer = dialog.exec()
    dialog.deleteLater()
    if not answer:
        return
    key = language.currentText()
    current = {}
    for name, editor in fields.items():
        if isinstance(editor, QSpinBox):
            if editor.value() != editor.minimum():
                current[name] = editor.value()
        elif editor.currentData():
            current[name] = editor.currentData()
    if current and answer == 1:
        profiles[key] = current
    else:
        profiles.pop(key, None)
    raw = json.dumps(profiles, sort_keys=True)
    if len(raw) > 16384:
        parent.status.setText(
            "Language settings exceed 16 KiB. Remove an override first."
        )
        return
    if profiles:
        while field.count() > 1:
            field.removeItem(1)
        field.addItem(", ".join(sorted(profiles)), raw)
    field.setCurrentIndex(int(bool(profiles)))


def code_options(settings, page, styles):
    toggle = QPushButton("Advanced Appearance")
    toggle.setCheckable(True)
    page.addWidget(toggle)
    panel = QWidget()
    settings.advanced_code = toggle
    settings.code_options = panel
    panel.setVisible(False)
    toggle.toggled.connect(panel.setVisible)
    page.addWidget(panel)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(0, 0, 0, 0)
    form = settings.pairs(layout)
    settings.field(form, "code_weight", "Weight")
    settings.field(form, "code_spacing", "Line Gap").setSuffix(" px")
    for key, label in (
        ("code_ligatures", "Ligatures"),
        ("code_invisibles", "Whitespace && Endings"),
        ("code_rainbow", "Rainbow Guides"),
        ("code_matches", "Match Brackets"),
        ("code_line", "Current Line"),
        ("code_swatches", "Colour Swatches"),
        ("log_timeline", "Log Timeline"),
    ):
        settings.field(form, key, label)
    values = settings.values["code_profiles"]
    items = [("No Overrides", "{}")]
    if values != "{}":
        items.append(
            (", ".join(sorted(developer.profiles(values))) or "Invalid Rules", values)
        )
    field = settings.field(form, "code_profiles", "Language Rules", items)
    button = QPushButton("Edit Language Overrides")
    button.setEnabled(field.isEnabled() and len(styles) > 1)
    button.clicked.connect(lambda: _language_dialog(settings, field, styles))
    layout.addWidget(button)
    settings.section(layout, "Compare Syntax Themes")
    row = QHBoxLayout()
    layout.addLayout(row)
    for mode in ("light", "dark"):
        column = QVBoxLayout()
        row.addLayout(column, 1)
        form = settings.form(column)
        settings.field(
            form, "code_" + mode, mode.title(), [("Use Default", "auto"), *styles]
        )
        sample = QPlainTextEdit()
        sample.setReadOnly(True)
        sample.setObjectName(mode + "Sample")
        sample.setAccessibleName(mode.title() + " Syntax Preview")
        sample.setFixedHeight(128)
        column.addWidget(sample)
    for name in ("code_weight", "code_light", "code_dark"):
        settings.fields[name].currentIndexChanged.connect(settings.preview_code)
    for name in ("code_ligatures", "code_invisibles"):
        settings.fields[name].toggled.connect(settings.preview_code)
    settings.fields["code_spacing"].valueChanged.connect(settings.preview_code)


def sample_code(settings, code, dark):
    from qv.rendering.renderers import highlight_text

    fields = settings.fields
    values = {
        name: field.value() if isinstance(field, QSpinBox) else field.currentData()
        for name, field in fields.items()
        if name.startswith("code_")
    }
    code_view.configure_font(settings.code_sample, values)
    for mode, bg, fg in (
        ("light", "#ffffff", "#24292f"),
        ("dark", "#181c25", "#d4d8e0"),
    ):
        sample = settings.code_options.findChild(QPlainTextEdit, mode + "Sample")
        style = developer.syntax_style(values, mode == "dark")
        doc = highlight_text(BytesIO(code.encode()), "demo.py", 1024, style)
        sample.setStyleSheet(
            f"QPlainTextEdit {{background:{bg};color:{fg};padding:6px;}}"
        )
        code_view.configure_font(sample, values)
        sample.setPlainText(code)
        paint(sample, doc)
    return developer.syntax_style(values, dark)


def paint(sample, result):
    cursor = QTextCursor(sample.document())
    cursor.select(QTextCursor.Document)
    cursor.setCharFormat(QTextCharFormat())
    for start, length, index in result.get("spans", []):
        colour = QTextCharFormat()
        colour.setForeground(QColor(result["styles"][index]))
        cursor.setPosition(start)
        cursor.setPosition(start + length, QTextCursor.KeepAnchor)
        cursor.setCharFormat(colour)


def markdown_page(dialog, note):
    import tempfile

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QFileDialog, QLineEdit, QTextBrowser

    from qv.app import worker_pool
    from qv.rendering.markdown import safe_css

    class Preview(QTextBrowser):
        def loadResource(self, *_):
            return None

    page = dialog.page("Markdown", "markdown", "Markdown Reading")
    form = dialog.pairs(page)
    dialog.field(
        form,
        "markdown_theme",
        "Theme",
        [
            ("Use Book Theme", "book"),
            ("GitHub", "github"),
            *config._CHOICES["markdown_theme"][2:],
        ],
    )
    dialog.field(
        form,
        "reading_font",
        "Font",
        [("Theme Font", "theme"), *((name, name) for name in QFontDatabase.families())],
    )
    for key, label, suffix in (
        ("reading_size", "Text Size", " px"),
        ("reading_width", "Column Width", " px"),
        ("reading_leading", "Line Height", "%"),
        ("reading_gap", "Paragraph Gap", " px"),
        ("reading_headings", "Heading Scale", "%"),
    ):
        dialog.field(form, key, label).setSuffix(suffix)
    dialog.field(form, "markdown_tables", "Tables")
    dialog.field(form, "markdown_remote", "Remote Images")
    page.addWidget(note("Load HTTPS images automatically in Markdown web previews. Image hosts can see your IP address. Privacy Mode blocks downloads."))
    form = dialog.form(page)
    styles = dialog.fields["code_style"]
    dialog.field(
        form,
        "markdown_code",
        "Code Block Theme",
        [
            ("Use Code Style", "auto"),
            *[styles.itemData(i) for i in range(styles.count())],
        ],
    )
    sheet = QLineEdit()
    sheet.setObjectName("search")
    sheet.setMinimumWidth(262)
    sheet.setMaxLength(8192)
    sheet.setText(dialog.values["markdown_css"])
    sheet.setPlaceholderText("h1 { color: #b34752; }")
    dialog.register(form, "markdown_css", "Custom CSS", sheet)
    load = QPushButton("Import Stylesheet")
    load.setEnabled(sheet.isEnabled())
    page.addWidget(load)
    hint = note(
        "The live sample uses Qt’s text layout. Custom CSS and table styles appear in the web preview."
    )
    page.addWidget(hint)

    def choose():
        filename, _ = QFileDialog.getOpenFileName(
            dialog, "Import Stylesheet", "", "CSS (*.css)"
        )
        if not filename:
            return
        try:
            with open(filename, encoding="utf-8-sig") as file:
                css = safe_css(file.read(8193))
        except (OSError, UnicodeError):
            css = ""
        if css:
            sheet.setText(css)
            hint.setText("Imported local styles. Apply to use them for Markdown.")
        else:
            hint.setText(
                "Use up to 8,192 characters of UTF-8 CSS without resource loads, at-rules or markup."
            )

    load.clicked.connect(choose)
    dialog.section(page, "Live Preview")
    source = dialog.markdown_source = QPlainTextEdit()
    source.setAccessibleName("Markdown Sample Editor")
    source.setPlainText(
        "# Weekend Notes\n\nThe first **spring** hike.\n\n- Pack lunch\n- Bring a map\n\n```python\nprint('Trail')\n```"
    )
    preview = dialog.markdown_sample = Preview()
    preview.setAccessibleName("Markdown Sample Preview")
    preview.setOpenLinks(False)
    row = QHBoxLayout()
    for widget in (source, preview):
        widget.setMinimumHeight(198)
        row.addWidget(widget, 1)
    page.addLayout(row, 1)
    pool = worker_pool.WorkerPool()
    dialog.markdown_job = None
    timer = QTimer(dialog, singleShot=True, interval=210)

    def stop():
        timer.stop()
        if dialog.markdown_job:
            dialog.markdown_job.cancel()
            dialog.markdown_job = None
        pool.shutdown()

    dialog.finished.connect(stop)
    dialog.destroyed.connect(pool.shutdown)

    def render():
        if not source.isVisible():
            return
        if dialog.markdown_job:
            dialog.markdown_job.cancel()
            dialog.markdown_job = None
        text = source.toPlainText()[:16000]
        if not text.strip():
            preview.clear()
            return
        options = {}
        for key in developer.reading_options(dialog.values):
            control = dialog.fields[key]
            options[key] = (
                control.value()
                if isinstance(control, QSpinBox)
                else control.text()
                if isinstance(control, QLineEdit)
                else control.currentData()
            )
        request = {
            "op": "mdhtml",
            "name": "Test.md",
            "notes": False,
            "theme": dialog.fields["book_theme"].currentData(),
            "style": dialog.fields["code_style"].currentData(),
            "reading": {**options, "sample": True},
        }

        def received(data):
            try:
                result = json.loads(data)["html"]
                if isinstance(result, str) and len(result) < 1024 * 1024:
                    preview.setHtml(result)
                    return
            except (ValueError, TypeError, KeyError, RecursionError):
                pass
            preview.setPlainText("Preview unavailable.")

        def finished(ok, error):
            dialog.markdown_job = None
            if not ok:
                preview.setPlainText("The sandbox could not render this sample.")

        try:
            with tempfile.TemporaryFile() as file:
                file.write(text.encode())
                file.flush()
                dialog.markdown_job = worker_pool.SandboxJob(
                    pool,
                    f"/proc/self/fd/{file.fileno()}",
                    request,
                    received,
                    finished,
                    dialog,
                )
        except OSError:
            preview.setPlainText("Could not prepare the sample.")

    timer.timeout.connect(render)
    source.textChanged.connect(timer.start)
    dialog.nav.currentRowChanged.connect(lambda _: timer.start())
    for key in (*developer.reading_options(dialog.values), "book_theme", "code_style"):
        control = dialog.fields[key]
        signal = (
            control.valueChanged
            if isinstance(control, QSpinBox)
            else control.textChanged
            if isinstance(control, QLineEdit)
            else control.currentIndexChanged
        )
        signal.connect(lambda *_: timer.start())
