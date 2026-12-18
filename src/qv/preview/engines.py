"""Check optional preview engines without loading parsers into the UI."""

import importlib.util
import os

from qv.artcraft import craft

READER_NAMES = dict(craft.NAMES, qtpdf="Qt PDF", builtin="Built In", libreoffice="LibreOffice",
                    cells="Built-in spreadsheet reader", legacy="xls2csv",
                    extract="Embedded thumbnail or extracted text", properties="File details")


class PreviewOutcome:
    """Reader choices and results for one view, independent of later settings."""

    def __init__(self, preferred=None, failed=None):
        self.preferred = preferred
        self.failed = failed
        self.readers = set()
        self.highlighter = None
        self.legacy_advice = ""

    def unavailable(self, tool, preferred):
        if preferred == "builtin":
            self.legacy_advice = ("Built In cannot read this legacy format. Choose Automatic in "
                                  "Settings → Documents → Office Layout and Settings → Renderers.")
        else:
            self.legacy_advice = f"Install LibreOffice for page layout or {tool} for a lightweight preview."

    def record(self, reader, *, page=False):
        if not page:
            self.readers.clear()
        if not isinstance(reader, str) or reader not in READER_NAMES:
            reader = ""
        self.readers.add(reader)
        if reader not in ("", "cells") and self.preferred not in (None, "builtin", reader):
            self.failed = self.preferred

    def describe(self, kind):
        if self.highlighter:
            return "Source highlighting · " + self.highlighter
        return _describe(kind, self.readers, self.failed)


def _describe(kind, readers, failed):
    """Report only known reader names, including when loading an older cache."""
    defaults = {"audio": "Qt Multimedia", "video": "Qt Multimedia", "html": "Qt WebEngine",
                "folder": "Folder browser", "compare": "Comparison", "epub": "Qt text layout"}
    if not readers and kind in ("pdf", "office", "sheets"):
        return "Waiting for the first page or table."
    labels = {READER_NAMES.get(name, "Unrecorded reader") for name in readers}
    active = ", ".join(sorted(labels)) or defaults.get(kind, "Built In")
    lines = ["Preview · " + active]
    if failed in READER_NAMES:
        lines.append(f"Fallback · {READER_NAMES[failed]} could not render the full preview.")
    if "properties" in readers:
        lines.append("No content preview was available for this file.")
    elif "cells" in readers:
        lines.append("Table reads the workbook directly. Formatted uses a page renderer when available.")
    elif "extract" in readers:
        lines.append("The document supplied text or artwork without a full page layout.")
    if failed or kind in ("pdf", "office", "sheets") or readers.intersection(craft.CREATIVE):
        lines.append("Choose a reader in Settings → Renderers.")
    return "\n\n".join(lines)


def executable(name):
    return os.access("/usr/bin/" + name, os.X_OK)


def page_ocr_available():
    return executable("pdftoppm") and executable("tesseract")


def engine_groups(root):
    def reader(name):
        return importlib.util.find_spec(name) is not None

    def package(name):
        return (root / "shiki/node_modules" / name / "package.json").is_file()

    from qv.rendering.renderers import office_suite
    return {
        "Code": {"Universal Ctags": executable("ctags"), "Tree-sitter": reader("tree_sitter"),
                 "Git": executable("git")},
        "Notes": {"KaTeX": package("katex"), "Mermaid": package("beautiful-mermaid"),
                  "Node": executable("node")},
        "Documents": {"LibreOffice": bool(office_suite()), "PDF Details": reader("pypdf"), "PDF Text": executable("pdftotext"),
                      "Poppler": executable("pdffonts"),
                      "Page OCR": page_ocr_available()},
        "Images": {"ExifTool": executable("exiftool"), "LightCraft": executable("lightcraft-cli")},
        "Media": {"FFmpeg": executable("ffmpeg"), "FFprobe": executable("ffprobe")},
        "Formats": {"Assimp": executable("assimp"), "Fontconfig": executable("fc-query"),
                    "Docutils": reader("docutils"), "pylatexenc": reader("pylatexenc"), "JSON5": reader("json5"),
                    "Graphviz": executable("dot"), "DuckDB": reader("duckdb"),
                    "FontTools": reader("fontTools"), "Ghostscript": executable("gs"),
                    "Calibre": executable("ebook-convert"), "Pillow": reader("PIL"),
                    "MuPDF": reader("pymupdf"), "DjVu": executable("ddjvu"),
                    "PlantUML": executable("plantuml"), "ImageMagick": executable("magick")},
    }


def install_help(missing):
    """Point people to the installation location the sandbox actually sees."""
    missing = set(missing)
    python = missing & {"Tree-sitter", "PDF Details", "DuckDB", "FontTools", "Pillow", "MuPDF", "Docutils", "pylatexenc", "JSON5"}
    javascript = missing & {"Shiki", "Node", "KaTeX", "Mermaid"}
    packages = {"PDF Text": "Poppler utilities", "Poppler": "Poppler utilities",
                "Page OCR": "Poppler utilities and Tesseract", "FFprobe": "FFmpeg",
                "LightCraft": "LightCraft CLI",
                "DjVu": "DjVuLibre", "LibreOffice": "LibreOffice Writer, Calc and Impress"}
    system = {packages.get(name, name) for name in missing - python - javascript}
    lines = []
    if system:
        lines.append("Use your Linux package manager to install the system versions of "
                     + ", ".join(sorted(system)) + ".")
    if python:
        lines.append("Run ./install.sh in the Quick View folder to install missing Python readers.")
    if javascript:
        lines.append("For highlighting and notes, install Node.js 20+ and npm, then run "
                     "npm ci --prefix src/shiki --ignore-scripts in the Quick View folder.")
    if lines:
        lines.append("Select Scan Again after installation.")
    return "\n\n".join(lines)
