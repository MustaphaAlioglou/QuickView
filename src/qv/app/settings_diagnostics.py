"""Preview details and support reports shared by setup and Settings."""
from html import escape
import importlib.util
import os
import shutil

from PySide6.QtWidgets import QMessageBox

from qv.artcraft import craft
from qv.preview import engines


def show_diagnostics(window, path, values):
    details = window._outcome.describe(window.current_kind)
    edit = getattr(window, "_code_view", None)
    if getattr(edit, "language", None):
        details += f"\nLanguage: {edit.language} · {edit.match_rule or 'Automatic'}"
    failure = getattr(window, "_preview_error", "")
    if failure.startswith("timed out"):
        details += "\n\nThe preview worker timed out. Check the timeout in Settings → Performance."
    elif failure.startswith("sandbox refused"):
        details += "\n\nThe sandbox could not start. Check bubblewrap in Settings → Diagnostics."
    elif failure:
        details += "\n\nThe reader could not finish. Check the file and Settings → Engines."
        if values["worker_memory_mb"]:
            details += " A low memory limit in Performance can prevent decoding."
    if not os.path.exists(path):
        details += "\n\nThe file is no longer available."
    elif not os.access(path, os.R_OK):
        details += "\n\nYou do not have permission to read this file."
    elif window._outcome.legacy_advice:
        details += "\n\n" + window._outcome.legacy_advice
    if values["privacy_mode"] == "on":
        details += "\n\nPrivacy Mode is on. Preview logging, caching and history are off."
    QMessageBox.information(window, "Preview Details", details)


def engine_report(root, shiki):
    lines = []
    missing = []
    groups = engines.engine_groups(root)
    groups.setdefault("Code", {})["Shiki"] = shiki
    for group, tools in groups.items():
        found = []
        for label, available in tools.items():
            (found if available else missing).append(label)
        if found:
            lines.append((group, found))
    if missing:
        lines.append(("Unavailable", missing))
    rows = "".join(f'<tr><td width="108"><b>{escape(group)}</b></td>'
                   f'<td>{escape(", ".join(names))}</td></tr>' for group, names in lines)
    return f'<table width="100%" cellspacing="2">{rows}</table>', missing


def support_checks(*, running, sandbox, shiki):
    status = [("Quick View Daemon", running), ("Sandbox · bubblewrap", sandbox),
              ("Media Metadata · ffprobe", engines.executable("ffprobe")),
              ("Exports & Scrubbing · FFmpeg", engines.executable("ffmpeg")),
              ("Source · Shiki", shiki),
              ("Page OCR · pdftoppm + Tesseract", engines.page_ocr_available()),
              ("PdfCraft OCR Fallback · Tesseract",
               craft.installed("pdfcraft") and engines.executable("tesseract")),
              ("Legacy Office · catdoc / catppt / xls2csv",
               all(engines.executable(tool) for tool in ("catdoc", "catppt", "xls2csv")))]
    for name, tool in (("PDF Page Export", "pdftoppm"), ("PDF Text", "pdftotext"),
                       ("PDF Images", "pdfimages"), ("Git Repositories", "git")):
        status.append((f"{name} · {tool}", engines.executable(tool)))
    for name, tool in (("Archive Testing", "7z"), ("AppImage", "unsquashfs"),
                       ("Printing", "lp"), ("Binary Dependencies", "readelf")):
        status.append((f"{name} · {tool}", shutil.which(tool)))
    for name, module in [("PDF", "QtPdf"), ("Web Previews", "QtWebEngineWidgets"),
                         ("Playback", "QtMultimedia"), ("Native Space · GNOME / Nemo", "QtDBus")]:
        status.append((name, importlib.util.find_spec("PySide6." + module)))
    rows = [(name, "Detected" if ok else "Unavailable") for name, ok in status]
    return rows, sum(not ok for _, ok in status)


def office_layout(values):
    from qv.rendering.renderers import office_suite
    office_engines = [craft.renderer("test." + ext, values) for ext in ("docx", "xlsx", "pptx")]
    names = [craft.NAMES[engine] for engine in office_engines if engine in craft.NAMES]
    if "libreoffice" in office_engines and office_suite():
        names.append("LibreOffice")
    return ("Office Layout" + ("  ·  " + ", ".join(names) if names else ""),
            "Built In Fallback" if names else "Built In")
