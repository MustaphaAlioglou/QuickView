"""QuickView presentation of sandboxed project previews and explicit exports."""

import base64
from functools import partial
import json
from pathlib import Path

from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QInputDialog,
    QListWidget,
    QMessageBox,
    QStackedWidget,
)
import craft
import views


def _preview_pixmap(encoded):
    png = base64.b64decode(encoded, validate=True)
    pix = QPixmap()
    if (
        not png.startswith(b"\x89PNG\r\n\x1a\n")
        or int.from_bytes(png[16:20], "big") > 1600
        or int.from_bytes(png[20:24], "big") > 3200
        or not pix.loadFromData(png, "PNG")
    ):
        raise ValueError
    return pix


def _decode(data):
    if len(data) > 24 << 20:
        raise ValueError
    doc = json.loads(data)
    if not isinstance(doc, dict):
        raise ValueError
    pages = {}
    if doc.get("image_b64"):
        pages["Preview"] = _preview_pixmap(doc["image_b64"])
    for key in ("Layers", "Channels", "Assets", "Artboards"):
        rows = doc.get(key.lower(), [])
        if (
            not isinstance(rows, list)
            or len(rows) > 256
            or not all(isinstance(r, str) for r in rows)
        ):
            raise ValueError
        if rows:
            pages[key] = rows
    props = doc.get("properties", {})
    if not isinstance(props, dict) or len(props) > 100:
        raise ValueError
    if props:
        pages["Properties"] = [f"{k}    {v}" for k, v in props.items()]
    if not pages:
        raise ValueError
    return pages, props


def show(window, path, app, index=0):
    import quickview as q

    window.clear_content()
    shell = window._make_shell(window._file_icon(path))
    shell.status.set_parts([f"Loading {craft.NAMES[app]}…"])
    width = min(1600, max(800, window.panel.width()))
    try:
        key = q.cache_key(
            path,
            Path(path).stat(),
            width,
            index,
            "project-1-" + craft.cache_key(path, q.SETTINGS),
        )
    except OSError:
        window.show_file(path, activate=False, native=True)
        return

    def present(data):
        if window._shell is not shell:
            return False
        try:
            pages, props = _decode(data)
        except (ValueError, TypeError, RecursionError, OverflowError):
            return False
        window._clear_widgets()
        modes = list(pages)
        if (app == "lightcraft" and "Preview" in pages and Path("/usr/bin/exiftool").is_file()
                and q.SETTINGS.get("enhanced_previews", "on") == "on"
                and q.SETTINGS.get("photo_insights", "on") == "on"):
            modes.append("Embedded")
            if q.SETTINGS.get("image_metadata"):
                modes.append("EXIF")
        if window.current_kind == "svg":
            modes.append("Source")
        compact = len(modes) > 4 and window.panel.width() < 900
        view = window._make_shell(
            window._file_icon(path), modes if len(modes) > 1 and not compact else ()
        )
        colours = window.theme
        view.setStyleSheet(
            view.styleSheet()
            + "\n"
            + "QComboBox { background: %(btn)s; color: %(text)s; padding: 4px 8px; "
            "border: 1px solid %(line)s; border-radius: 5px; }"
            "QComboBox:hover { background: %(btn_hover)s; }"
            "QAbstractItemView { background: %(bg)s; color: %(text)s; border: none; "
            "selection-background-color: %(accent)s; selection-color: %(accent_text)s; }"
            "QListWidget::item { padding: 6px 12px; }" % colours
        )
        if compact:
            selector = QComboBox()
            selector.setAccessibleName("View")
            selector.addItems(modes)
            selector.textActivated.connect(view.mode_changed.emit)
            view.bar.add_control(selector)
        view.project_index = index
        stats = [("Renderer", craft.NAMES[app])]
        ext = Path(path).suffix[1:].lower()
        if ext != app and len(modes) < 5:
            stats.append(("Format", ext.upper()))
        view.bar.set_stats(stats)
        stack = QStackedWidget()
        view.set_body(stack)
        for title, rows in pages.items():
            if title == "Preview":
                image = views.ImageView(rows, "", window.theme)
                image.fitted.connect(
                    window._zoom_bar(view.status, (1, 800), 100, image.zoom, image.fit)
                )
                stack.addWidget(image)
            else:
                items = QListWidget()
                items.setAccessibleName(title)
                items.addItems(rows)
                items.setWordWrap(True)
                if title == "Artboards":
                    items.setCurrentRow(index)
                    items.itemActivated.connect(
                        lambda item, w=items: show(window, path, app, w.row(item))
                    )
                stack.addWidget(items)

        def switch(mode):
            if mode == "Source":
                window.toggle_mode()
                return
            if mode in ("Embedded", "EXIF"):
                import image_tools
                image_tools.raw_mode(window, view, stack, path, mode)
            else:
                stack.setCurrentIndex(modes.index(mode))
            view.status.setVisible(mode == "Preview")

        view.mode_changed.connect(switch)
        if props:
            view.inspector.section("Properties")
            for label, value in props.items():
                view.inspector.kv(label, value)
        if len(pages.get("Artboards", [])) > 1:
            picker = QComboBox()
            picker.setAccessibleName(
                {"designcraft": "Page", "materialcraft": "Graph"}.get(app, "Artboard")
            )
            picker.setMaximumWidth(145)
            picker.addItems(pages["Artboards"])
            picker.setCurrentIndex(index)
            picker.activated.connect(lambda i: show(window, path, app, i))
            view.bar.add_control(picker)
        window._path_actions(view.inspector, path)
        return True

    cached = q.cache_read(key)
    if cached and present(cached):
        return
    job = dict(op="creative", app=app, name=Path(path).name, width=width, index=index)
    frames = []

    def done(ok, error):
        if window._shell is not shell:
            return
        window._render_job = None
        if ok and frames and present(frames[0]):
            q.cache_write(key, frames[0])
        else:
            window.show_file(path, activate=False, native=True)

    window._render_job = q.SandboxJob(
        window.pool, path, job, frames.append, done, window
    )


def actions(window, path, settings):
    ext = Path(path).suffix.lower()
    app = craft.APPS.get(ext)
    if not app:
        return []
    result = []
    if craft.enabled(app, settings, "sidebar"):
        result.append(
            (
                craft.NAMES[app],
                lambda: window._launch([craft.executable(app, False), "%f"], path),
            )
        )
    if craft.enabled(app, settings, "convert"):
        for label, suffix in craft.exports(app, ext).items():
            result.append((label, partial(_export, window, path, app, label, suffix)))
    return result


def _export(window, path, app, label, suffix):
    from quickview import SandboxJob
    from file_tools import save_copy

    source = Path(path)
    job = dict(op="craft_export", name=source.name, app=app, label=label, index=0)
    if label == "Merge PDFs":
        other, _ = QFileDialog.getOpenFileName(
            window, label, str(source.parent), "PDF (*.pdf *.PDF)"
        )
        if not other:
            return
        job["merge_path"] = other
    elif label == "Split PDF":
        pages, ok = QInputDialog.getText(window, label, "Pages (1,3,5-8)")
        if not ok:
            return
        job["pages"] = pages.strip()
    else:
        for noun in ("Frame", "Layer", "Page", "Artboard", "Slide"):
            if noun in label:
                current = getattr(window._shell, "project_index", 0)
                number, ok = QInputDialog.getInt(
                    window, label, noun, current + 1, 1, 10000
                )
                if not ok:
                    return
                job["index"] = number - 1
                break
    if label == "Render Material":
        job["index"] = getattr(window._shell, "project_index", 0)
    data = bytearray()

    def done(ok, error):
        if window._action_job is not task:
            return
        window._action_job = None
        if ok and data:
            name = source.stem + "-" + label.lower().replace(" ", "-") + suffix
            save_copy(window, path, name, data)
        else:
            QMessageBox.warning(
                window, label, error[:500] or "Could not create this copy."
            )

    if window._action_job:
        window._action_job.cancel()
    window._flash_title(label + "…")
    task = window._action_job = SandboxJob(
        window.pool, path, job, data.extend, done, window, timeout_ms=60000
    )
