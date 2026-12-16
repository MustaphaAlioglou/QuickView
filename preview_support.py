"""Check optional preview engines without loading parsers into the UI."""

import importlib.util
import os


def executable(name):
    return os.access("/usr/bin/" + name, os.X_OK)


def page_ocr_available():
    return executable("pdftoppm") and executable("tesseract")


def engine_groups(root):
    def reader(name):
        return importlib.util.find_spec(name) is not None

    def package(name):
        return (root / "shiki/node_modules" / name / "package.json").is_file()

    return {
        "Code": {"Universal Ctags": executable("ctags"), "Tree-sitter": reader("tree_sitter"),
                 "Git": executable("git")},
        "Notes": {"KaTeX": package("katex"), "Mermaid": package("beautiful-mermaid"),
                  "Node": executable("node")},
        "Documents": {"PDF Details": reader("pypdf"), "PDF Text": executable("pdftotext"),
                      "Poppler": executable("pdffonts"),
                      "Page OCR": page_ocr_available()},
        "Images": {"ExifTool": executable("exiftool"), "LightCraft": executable("lightcraft-cli")},
        "Media": {"FFmpeg": executable("ffmpeg"), "FFprobe": executable("ffprobe")},
        "Formats": {"Graphviz": executable("dot"), "DuckDB": reader("duckdb"),
                    "FontTools": reader("fontTools"), "Ghostscript": executable("gs"),
                    "Calibre": executable("ebook-convert"), "Pillow": reader("PIL"),
                    "MuPDF": reader("pymupdf"), "DjVu": executable("ddjvu"),
                    "PlantUML": executable("plantuml"), "ImageMagick": executable("magick")},
    }
