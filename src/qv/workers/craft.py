"""Explicit conversions and PDF rendering, inside the disposable worker."""

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from qv.artcraft import craft


def _copy(fd, dest):
    attrs = os.fstat(fd)
    if not stat.S_ISREG(attrs.st_mode) or not 0 < attrs.st_size <= 60 << 20:
        raise ValueError("Choose a regular file up to 60 MiB.")
    with dest.open("xb") as output:
        while output.tell() < attrs.st_size:
            chunk = os.pread(
                fd, min(1 << 20, attrs.st_size - output.tell()), output.tell()
            )
            if not chunk:
                raise ValueError("Incomplete input.")
            output.write(chunk)


def _run(directory, app, *args):
    program = "/usr/bin/tesseract" if app == "tesseract" else craft.executable(app)
    command = [program, *args]
    # QtPdf reserves a large virtual address range in the parent worker.
    if (
        app == "pdfcraft"
        and args[0] == "render"
        and os.access("/usr/bin/prlimit", os.X_OK)
    ):
        command = ["/usr/bin/prlimit", "--as=4294967296", "--", *command]
    with tempfile.TemporaryFile(dir=directory) as log:
        try:
            subprocess.run(
                command,
                cwd=directory,
                check=True,
                timeout=30,
                env={
                    "HOME": str(directory),
                    "RAYON_NUM_THREADS": "2",
                    "OMP_THREAD_LIMIT": "2",
                },
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.DEVNULL,
            )
        except (subprocess.SubprocessError, OSError):
            raise RuntimeError(
                f"{app} could not process this file. Check the format and page range."
            ) from None
        log.seek(0)
        return log.read(1 << 20)


def _ocr(source, output):
    directory = source.parent
    try:
        _run(
            directory,
            "pdfcraft",
            "batch",
            source,
            "--steps",
            "ocr",
            "--out-dir",
            "batch",
        )
        (directory / "batch" / source.name).rename(output)
        return
    except (RuntimeError, OSError):
        if not Path("/usr/bin/tesseract").exists():
            raise RuntimeError(
                "OCR requires PdfCraft recognition models or Tesseract."
            ) from None
    count = json.loads(_run(directory, "pdfcraft", "info", source))["pages"]
    if not 1 <= count <= 20:
        raise ValueError("Split the file into sections of up to 20 pages for OCR.")
    size = 0
    with (directory / "images.txt").open("w") as listing:
        for page in range(1, count + 1):
            image = directory / f"{page}.png"
            _run(
                directory,
                "pdfcraft",
                "render",
                source,
                "--page",
                str(page),
                "--dpi",
                "180",
                "--out",
                image,
            )
            size += image.stat().st_size
            if size > 60 << 20:
                raise ValueError("Too much image data. Split the file before OCR.")
            print(image, file=listing)
    _run(directory, "tesseract", "images.txt", output.stem, "-l", "eng", "pdf")


def export(fd, job):
    app, label = job["app"], job["label"]
    ext = Path(job["name"]).suffix.lower()
    suffix = craft.exports(app, ext).get(label)
    index = job.get("index", 0)
    if not suffix or not 0 <= index < 10000:
        raise ValueError("Unsupported conversion.")
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        if app in craft.OFFICE:
            ext = {
                ".ppsx": ".pptx",
                ".dotx": ".docx",
                ".docm": ".docx",
                ".xlsm": ".xlsx",
            }.get(ext, ext)
        source, output = root / ("source" + ext), root / ("output" + suffix)
        _copy(fd, source)
        if label == "Export Slide":
            _run(root, app, "render", source, "--slide", str(index), output)
        elif app in craft.OFFICE:
            _run(root, app, "convert", source, output)
        elif label == "Normalise Audio":
            _run(root, app, "convert", source, output, "--normalize")
        elif label == "Merge PDFs":
            other = root / "other.pdf"
            _copy(job["merge_fd"], other)
            _run(root, app, "combine", source, other, "--out", output)
        elif label == "Split PDF":
            pages = job["pages"]
            if len(pages) > 256 or not re.fullmatch(
                r"[1-9]\d{0,3}(?:[,-][1-9]\d{0,3})*", pages
            ):
                raise ValueError("Enter page numbers or ranges such as 1,3,5-8.")
            _run(root, app, "extract", source, "--pages", pages, "--out", output)
        elif label == "Rotate Page":
            _run(
                root,
                app,
                "edit",
                source,
                "--out",
                output,
                "--rotate",
                f"{index + 1}:90",
            )
        elif label == "Optimise PDF":
            _run(
                root, app, "batch", source, "--steps", "optimize", "--out-dir", "batch"
            )
            output = root / "batch" / source.name
        elif label == "OCR":
            _ocr(source, output)
        else:
            from qv.artcraft import project_export

            project_export.export(app, label, source, output, index)
        if (
            not stat.S_ISREG(output.lstat().st_mode)
            or not 0 < output.stat().st_size <= 60 << 20
        ):
            raise ValueError("Expected an export up to 60 MiB.")
        return output.read_bytes()


def pdf_pages(fd, src, job):
    from qv.rendering import renderers
    from PySide6.QtGui import QImage
    from PySide6.QtCore import Qt

    width, limit = job["page_w"], job["max_pages"]
    start, scale = job.get("start", 0), job.get("scale", 1.0)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        source, output = root / "source.pdf", root / "page.png"
        try:
            _copy(fd, source)
            doc = renderers._open_pdf(src)
            total = doc.pageCount()
            count = min(total, limit)
            for i in range(max(0, start), count):
                w, h = renderers._page_px(doc, i, width)
                sw, sh, used = renderers._scaled_px(w, h, scale)
                dpi = max(
                    1, min(600, round(72 * sw / max(1, doc.pagePointSize(i).width())))
                )
                _run(
                    root,
                    "pdfcraft",
                    "render",
                    source,
                    "--page",
                    str(i + 1),
                    "--dpi",
                    str(dpi),
                    "--out",
                    output,
                )
                image = QImage(str(output))
                output.unlink()
                if image.isNull():
                    raise RuntimeError("Page not rendered")
                image = image.scaled(
                    sw, sh, Qt.IgnoreAspectRatio, Qt.SmoothTransformation
                )
                image.setText("QuickView:PageCount", str(total))
                image.setText("QuickView:Renderer", "pdfcraft")
                image.setText("QuickView:Scale", "%.4f" % used)
                yield count, renderers._encode(image)
                start = i + 1
        except (RuntimeError, ValueError, OSError):
            src.seek(0)
            yield from renderers.render_pdf(src, width, limit, start, scale)
