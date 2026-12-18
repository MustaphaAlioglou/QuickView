"""QuickView actions. Only explicit saves write to the user's filesystem."""

import errno
import os
from qv.artcraft import craft
from qv.preview import engines
import shutil
import subprocess
import tempfile
from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QMessageBox,
    QPlainTextEdit,
    QTableWidget,
    QVBoxLayout,
)


def _rename_new(source, destination):
    # Linux renameat2 publishes the staged bytes without overwriting even a dangling symlink.
    import ctypes

    rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if rename is None:
        raise OSError("Safe copying is unavailable on this drive. Choose another folder.")
    at_fdcwd, rename_noreplace = -100, 1
    if rename(at_fdcwd, os.fsencode(source), at_fdcwd, os.fsencode(destination), rename_noreplace):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def choose_copy(parent, title, suggested, data):
    path, _ = QFileDialog.getSaveFileName(
        parent, title, str(suggested),
        options=QFileDialog.DontConfirmOverwrite,
    )
    if not path:
        return None
    return publish_copy(path, data)


def publish_copy(path, data):
    # Publish a complete copy without replacing a file created while the picker was open.
    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=Path(path).parent, prefix=".quickview-", delete=False) as output:
            staged = Path(output.name)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        try:
            os.link(staged, path)
        except OSError as exc:
            if exc.errno not in (errno.EOPNOTSUPP, errno.EPERM, errno.ENOSYS):
                raise
            _rename_new(staged, path)
            staged = None
    except FileExistsError:
        raise FileExistsError("Choose a new filename to keep the existing file.") from None
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
    return path


def save_copy(window, source, suggested_name, data):
    parent = Path.home() if getattr(window, '_snapshot', None) else Path(window.archive_origin(source)).parent
    try:
        if not choose_copy(window, "Save Copy", parent / Path(suggested_name).name, data):
            return False
    except FileExistsError as exc:
        window.notify(str(exc), "followup")
        return False
    except OSError as exc:
        window.notify(f"Save failed — {exc.strerror or exc}", "failure")
        return False
    window.notify("Copy saved")
    return True


LABELS = (
    "Open With",
    "Copy Image",
    "Set Wallpaper",
    "Copy File",
    "Show Location",
    "Terminal",
    "Rotate",
    "Flip",
    "Resize",
    "Convert",
    "Batch Convert",
    "Copy Colour",
    "Remove Metadata",
    "Export PNG",
    "Copy SVG",
    "Optimise",
    "Change Background",
    "Filmstrip",
    "Compare Images",
    "Save Artwork",
    "Copy Tags",
    "Edit Tags",
    "Save Frame",
    "Create GIF",
    "Extract Audio",
    "Copy Timestamp",
    "Copy Metadata",
    "Export Page",
    "Copy Text",
    "Extract Images",
    "Print",
    "Extract Selected",
    "Test Archive",
    "Search Contents",
    "Extract Here",
    "Extract To…",
    "Copy Formatted",
    "Format Code",
    "Compare Formatting",
    "Compare Files",
    "Compare",
    "Edit Inline",
    "Edit Text",
    "Copy Contents",
    "Open As",
    "Language Server",
    "Stop Language Server",
    "Pretty Print",
    "Minify",
    "Validate",
    "Export JSON",
    "Copy Column",
    "Copy As…",
    "Filter Rows",
    "Install Font",
    "Copy Name",
    "View Characters",
    "Copy Listing",
    "Create Archive",
    "Find Duplicates",
    "Checksum",
    "Permissions",
    "View Dependencies",
    "Repository",
    "Show Folder",
    "Bundle Info",
    *(craft.NAMES[app] for app in craft.EXTENSIONS),
    *dict.fromkeys(label for exports in craft.EXPORTS.values() for label in exports),
    "Export Session",
)


def sidebar(actions, settings):
    hidden = settings["disabled_actions"].split("|")
    order = settings["action_order"].split("|")
    visible = [a for a in actions if a[0] not in hidden]
    return sorted(visible, key=lambda a: order.index(a[0]) if a[0] in order else len(order))


def column_text(table, column):
    return "\n".join(
        table.item(row, column).text() if table.item(row, column) else ""
        for row in range(table.rowCount())
        if not table.isRowHidden(row)
    )


def table_text(table, fmt, column=None):
    import csv
    import io
    import json

    columns = range(table.columnCount()) if column is None else [column]
    header = [table.horizontalHeaderItem(i).text() if table.horizontalHeaderItem(i)
              else f"Column {i+1}" for i in columns]
    rows = [[cell.text() if (cell := table.item(r, c)) else "" for c in columns]
            for r in range(table.rowCount()) if not table.isRowHidden(r)]
    if fmt == "JSON":
        return json.dumps([header, *rows] if column is None else [r[0] for r in rows],
                          ensure_ascii=False)
    if fmt == "Markdown":
        def line(row):
            return "| " + " | ".join(v.replace("\\", "\\\\").replace("|", "\\|")
                                     .replace("\n", "<br>") for v in row) + " |"
        return "\n".join(line(row) for row in [header, ["---"] * len(header), *rows])
    out = io.StringIO()
    csv.writer(out).writerows([header, *rows])
    return out.getvalue()


def filter_rows(table, query):
    query = query.casefold()
    for row in range(table.rowCount()):
        table.setRowHidden(
            row,
            bool(query)
            and not any(
                item and query in item.text().casefold()
                for item in (table.item(row, col) for col in range(table.columnCount()))
            ),
        )
        if getattr(table, "frozen", None):
            table.frozen.setRowHidden(row, table.isRowHidden(row))


def _report(window, title, text, other=None):
    dialog = QDialog(window)
    dialog.setWindowTitle(title)
    dialog.resize(950 if other else 620, 520)
    layout = QVBoxLayout(dialog)
    row = QHBoxLayout()
    layout.addLayout(row)
    edits = []
    for data in (text, other):
        if data is None:
            continue
        edit = QPlainTextEdit()
        edit.setReadOnly(True)
        edit.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        edit.setPlainText(data)
        row.addWidget(edit)
        edits.append(edit)
    if len(edits) == 2:
        a, b = (edit.verticalScrollBar() for edit in edits)
        a.valueChanged.connect(b.setValue)
        b.valueChanged.connect(a.setValue)
    buttons = QDialogButtonBox(QDialogButtonBox.Close)
    buttons.rejected.connect(dialog.reject)
    buttons.addButton("Copy", QDialogButtonBox.ActionRole).clicked.connect(
        lambda: QGuiApplication.clipboard().setText(text)
    )
    layout.addWidget(buttons)
    dialog.exec()
    dialog.deleteLater()


def _run(window, path, action):
    from qv.app.window import SandboxJob

    source = Path(path)
    worker_action = "Format Code" if action == "Compare Formatting" else action
    job = {"op": "action", "action": worker_action, "name": source.name}
    name = source.stem + "-formatted" + source.suffix
    target = path
    if action == "Compare Files":
        target = next((s for s in window.selection if s != path), None)
        if not target:
            target, _ = QFileDialog.getOpenFileName(window, action, str(source.parent))
        if not target:
            return
    elif action == "Extract Selected":
        item = window._archive_tree.currentItem() if window._archive_tree else None
        member = item.data(0, Qt.UserRole) if item else None
        if not member:
            window.notify("Select a file first", "followup")
            return
        job["member"] = member
        from qv.preview.archive_options import ask_password
        if member in window._archive_data["encrypted"] and not ask_password(window, job):
            return
        name = Path(item.text(0)).name
    elif action == "Export Page":
        scroll = window._page_scroll
        current = 1
        if scroll and window._pdf_labels:
            center = scroll.verticalScrollBar().value() + scroll.viewport().height() // 2
            current = (
                min(
                    range(len(window._pdf_labels)),
                    key=lambda i: abs(window._pdf_labels[i].geometry().center().y() - center),
                )
                + 1
            )
        page, ok = QInputDialog.getInt(
            window, action, "Page", current, 1, max(1, len(window._pdf_labels))
        )
        if not ok:
            return
        job["page"] = page
        name = f"{source.stem}-page-{page}.png"
    elif action == "Extract Images":
        name = source.stem + "-images.zip"
    elif action == "Create Archive":
        name = source.name + ".zip"
    elif action == "Export JSON":
        name = source.stem + ".json"
    elif action == "Convert":
        name = source.stem + (".json" if source.suffix.lower() in (".yml", ".yaml") else ".yaml")
    elif action == "Minify":
        name = source.stem + ".min" + source.suffix

    data = bytearray()

    def done(ok, error):
        if window._action_job is not task:
            return
        window._action_job = None
        if not ok:
            window.notify(error[:500] or "The file could not be processed.", "failure")
        elif action == "Copy Text":
            if data.strip():
                window._copy_text(data.decode(errors="replace"), "Copied")
            else:
                window.notify("No text found", "info")
        elif action in ("Validate", "Test Archive"):
            window.notify(data.decode(errors="replace"))
        elif action in ("Checksum", "View Dependencies", "Find Duplicates"):
            _report(window, action, data.decode(errors="replace"))
        elif action in ("Compare Files", "Compare Formatting") and window._code_view:
            _report(
                window,
                "Original    |    Formatted" if action == "Compare Formatting" else f"{source.name}    |    {Path(target).name}",
                window._code_view.toPlainText(),
                data.decode(errors="replace"),
            )
        else:
            save_copy(window, path, name, data)

    if window._action_job:
        window._action_job.cancel()
    window.notify(action + "…", "info")
    task = window._action_job = SandboxJob(window.pool, target, job, data.extend, done, window)


def _print(window, path):
    if (
        QMessageBox.question(window, "Print", "Print this PDF on the default printer?")
        != QMessageBox.Yes
    ):
        return
    try:
        subprocess.run(["lp", "--", path], capture_output=True, check=True, timeout=10)
        window.notify("Sent to printer")
    except (OSError, subprocess.SubprocessError) as exc:
        window.notify(f"Print failed — {exc}", "failure")


def actions(window, path):
    kind = window.current_kind
    ext = Path(path).suffix.lower()
    result = []

    def tools(*labels):
        result.extend((name, partial(_run, window, path, name)) for name in labels)

    if kind == "folder" and getattr(window, "_folder_entries", None):
        result.append(
            (
                "Copy Listing",
                lambda: window._copy_text(
                    "\n".join(entry[0] for entry in window._folder_entries[1]), "Listing copied"
                ),
            )
        )
        tools("Create Archive", "Find Duplicates")
    if kind == "archive":
        tools("Extract Selected")
        if shutil.which("7z"):
            tools("Test Archive")
        result.append(("Search Contents", window.open_find))
    if kind == "pdf":
        for label, program in (
            ("Export Page", "pdftoppm"),
            ("Copy Text", "pdftotext"),
            ("Extract Images", "pdfimages"),
        ):
            if engines.executable(program):
                tools(label)
        if shutil.which("lp"):
            result.append(("Print", partial(_print, window, path)))
    if kind == "csv":
        tools("Export JSON")
        table = window._shell.body() if window._shell else None
        if table and not isinstance(table, QTableWidget):
            table = table.findChild(QTableWidget)
        if isinstance(table, QTableWidget):

            def filter_table():
                query, ok = QInputDialog.getText(window, "Filter Rows", "Contains (empty shows all)")
                if ok:
                    filter_rows(table, query)

            def copy_as():
                choices = [f"{scope} · {fmt}" for scope in ("Visible Rows", "Column")
                           for fmt in ("CSV", "JSON", "Markdown")]
                choice, ok = QInputDialog.getItem(window, "Copy As", "Selection", choices, 0, False)
                if ok:
                    scope, fmt = choice.split(" · ")
                    column = max(0, table.currentColumn()) if scope == "Column" else None
                    window._copy_text(table_text(table, fmt, column), f"{fmt} copied")

            result.extend(
                [
                    (
                        "Copy Column",
                        lambda: window._copy_text(
                            column_text(table, max(0, table.currentColumn())), "Column copied"
                        ),
                    ),
                    ("Copy As…", copy_as),
                    ("Filter Rows", filter_table),
                ]
            )
    if (kind == "json" and ext not in (".xml", ".csproj", ".opml")) or ext in (".yaml", ".yml"):
        tools("Pretty Print", "Minify", "Validate", "Convert")
    if window._code_view is not None:
        if ext in (".py", ".pyw", ".pyi", ".js", ".cjs", ".mjs", ".jsx", ".sql"):
            tools("Format Code", "Compare Formatting")
        result.append(("Copy Formatted", partial(_copy_formatted, window)))
        tools("Compare Files")
    if kind == "other" or (kind != "folder" and os.access(path, os.X_OK)):
        import stat

        def permissions():
            try:
                mode = os.stat(path).st_mode
            except OSError as exc:
                window.notify(str(exc), "error")
                return
            QMessageBox.information(
                window, "Permissions", f"{stat.filemode(mode)}   ({stat.S_IMODE(mode):04o})"
            )

        tools("Checksum")
        result.append(("Permissions", permissions))
        if shutil.which("readelf") and window.mime_db.mimeTypeForFile(path).name() in (
            "application/x-executable",
            "application/x-sharedlib",
            "application/x-pie-executable",
        ):
            tools("View Dependencies")
    return result


def _copy_formatted(window):
    from PySide6.QtCore import QMimeData
    from PySide6.QtGui import QTextCursor, QTextDocumentFragment

    cursor = window._code_view.textCursor()
    if not cursor.hasSelection():
        cursor.select(QTextCursor.Document)
    mime = QMimeData()
    mime.setHtml(QTextDocumentFragment(cursor).toHtml())
    mime.setText(cursor.selection().toPlainText())
    QGuiApplication.clipboard().setMimeData(mime)
    window.notify("Formatted text copied")
