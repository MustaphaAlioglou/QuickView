"""File-specific preview presentation and public entry points."""

import json
import os
from pathlib import Path

if __name__ == "__main__":
    # repository_command runs this file with python -I, without qv on sys.path.
    import runpy

    runpy.run_path(
        str(Path(__file__).with_name("extra_readers.py")), run_name="__main__"
    )
else:
    from qv.documents.extra_readers import (
        DISK_IMAGES as DISK_IMAGES,
        FONTS,
        MIB,
        PACKAGES as PACKAGES,
        PALETTES as PALETTES,
        PROJECT_DIRS as PROJECT_DIRS,
        SQLITE as SQLITE,
        _kind,
        _read,
        decode as decode,
        detect as detect,
        is_environment as is_environment,
    )


def _present(window, path, shell, doc, options):
    from qv.preview.extra_widgets import body

    def reload(**updates):
        show(window, path, **{**options, **updates})

    shell.bar.set_stats([("Format", doc["kind"]), *doc.get("stats", [])])
    shell.inspector.clear()
    shell.inspector.section("Details")
    for key, value in doc.get("font_info", []):
        shell.inspector.kv(key, value)
    if doc["kind"] == "Repository" and "changes" in doc:
        shell.inspector.kv("Contributors", str(doc["contributors"]))
        shell.inspector.kv("Branches", str(len(doc["branches"])))
    elif "rows" in doc:
        shell.inspector.kv("Rows", str(len(doc["rows"])))
    elif "cells" in doc:
        shell.inspector.kv("Cells", str(len(doc["cells"])))
    elif "swatches" in doc:
        shell.inspector.kv("Colours", str(len(doc["swatches"])))
    else:
        shell.inspector.kv("Format", doc["kind"])
    from qv.app.window import SETTINGS

    if doc["kind"] in ("RPM", "Debian", "Flatpak") and Path(path).suffix.lower() != ".flatpakrepo":
        from qv.preview.launch import package
        shell.set_body(package(window, shell, path, doc))
    elif (
        doc.get("kind") == "Repository"
        and "changes" in doc
        and SETTINGS["project_preview"] == SETTINGS["enhanced_previews"] == "on"
    ):
        from qv.documents.project_view import overview

        shell.set_body(overview(window, shell, doc))
    else:
        if any(key in doc for key in ("image_b64", "schema", "source")):
            from qv.preview.extra_widgets import document_view

            shell.set_body(document_view(window, shell, doc, options, reload))
        else:
            shell.set_body(body(window, shell, doc, options, reload))
    shell.extra_doc = {k: doc[k] for k in ("kind", "family", "digest") if k in doc}
    shell.extra_options = options
    window._path_actions(shell.inspector, path)
    if doc.get("notice"):
        shell.banner.show_message(doc["notice"])


def show(window, path, **options):
    window.clear_content()
    shell = window._make_shell(window._file_icon(path))
    mime = window.mime_db.mimeTypeForFile(path).name()
    job = dict(
        op="extra",
        name=os.path.basename(path),
        mime=mime,
        ink=window.theme["text"],
        **options,
    )
    kind = _kind(job["name"], mime)
    if kind in ("SQLite", "Parquet"):
        from qv.app.window import SETTINGS

        job["page_size"] = SETTINGS["data_page_size"]
    elif kind in ("GPX", "KML", "KMZ", "TCX", "WKT", "GeoPackage"):
        from qv.app.window import SETTINGS

        job["route_colours"] = SETTINGS["route_colours"]
    shell.bar.set_stats([("Format", kind)])
    shell.status.set_parts(["Loading…"])

    def frame(data):
        if len(data) > 24 * MIB:
            return
        try:
            doc = json.loads(data)
            if not isinstance(doc, dict) or doc.get("kind") != kind:
                return
            if not all(
                isinstance(doc.get(k, []), list) and len(doc.get(k, [])) <= limit
                for k, limit in (
                    ("rows", 2000 if kind == "Gettext" else 1000),
                    ("headers", 40),
                    ("schema", 1000),
                    ("stats", 40),
                )
            ):
                return
            if not isinstance(doc.get("source", ""), str) or not isinstance(
                doc.get("pages", 0), int
            ):
                return
            if len(doc.get("triangles", [])) > 4000 or len(doc.get("cells", [])) > 200:
                return
            shell.status.set_parts([])
            _present(window, path, shell, doc, options)
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            RecursionError,
            OverflowError,
        ):
            return  # A malformed frame follows the ordinary failure path in done().

    def done(ok, error):
        if not hasattr(shell, "extra_doc"):
            if kind == "TextBundle":
                window.clear_content()
                window.current_kind = "folder"
                window.show_folder(path)
            elif kind in (
                "Comic",
                "KMZ",
                "TextPack",
                "Sketch",
                "Procreate",
                "DWF",
                "DWFx",
            ):
                window.clear_content()
                window.current_kind = "archive"
                window.show_archive(path, mime)
            elif kind in (
                "Notebook",
                "Lockfile",
                "BibTeX",
                "Gettext",
                "Compose",
                "Graphviz",
                "PlantUML",
                "WKT",
                "GPX",
                "KML",
                "TCX",
                "Patch",
                "Crash Report",
                "LaTeX",
                "reStructuredText",
            ):
                window.clear_content()
                window.show_text(
                    path, warning=("Could not read this document.", "Showing source")
                )
            else:
                shell.status.set_parts([])
                message = f"Could not preview this {kind} file."
                if kind in ("GeoPackage", "MBTiles"):
                    message = "Expected raster tiles or WGS 84 / Web Mercator features in a map up to 64 MiB. Vector layers require Shapely."
                if kind == "Point Cloud":
                    message = "Point cloud previews require laspy and, for LAZ, lazrs."
                if kind == "DjVu" and not os.access("/usr/bin/ddjvu", os.X_OK):
                    message = "Install DjVuLibre for DjVu previews."
                if kind == "3D Model" and Path(path).suffix.lower() not in (
                    ".obj",
                    ".stl",
                ):
                    message = (
                        "Could not load this mesh. Use a self-contained model."
                        if os.access("/usr/bin/assimp", os.X_OK)
                        else "Install Assimp for this 3D format."
                    )
                shell.banner.show_message(message, "warn")
                window._path_actions(shell.inspector, path)

    window.render_request.start(path, job, frame, done)


def install_font(path, digest, directory):
    from hashlib import sha256

    path = Path(path)
    with path.open("rb") as src:
        data = _read(src.fileno(), 32 * MIB)
    if sha256(data).hexdigest() != digest or path.suffix.lower() not in FONTS:
        raise ValueError("The file changed. Reopen the preview first.")
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / path.name).open("xb") as out:
        out.write(data)


def _confirm_install(window, path, digest):
    from PySide6.QtCore import QStandardPaths
    from PySide6.QtWidgets import QMessageBox

    directory = (
        Path(QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation))
        / "fonts"
    )
    if (
        QMessageBox.question(
            window, "Install Font", "Install this font for your account?"
        )
        != QMessageBox.Yes
    ):
        return
    try:
        install_font(path, digest, directory)
    except FileExistsError:
        window.notify("A font with this filename already exists", "followup")
    except (OSError, ValueError):
        window.notify("Could not install the font", "failure")
    else:
        window.notify("Font installed")


def actions(window, path):
    shell = window._shell
    doc = getattr(shell, "extra_doc", {})
    kind = doc.get("kind")
    if kind == "Repository":
        return [("Show Folder", lambda: window.show_file(path))]
    if window.current_kind == "folder" and _repository_root(path):
        return [("Repository", lambda: _show_repository(window, path))]
    if kind == "Font":

        def characters():
            show(
                window, path, **{**shell.extra_options, "characters": True, "start": 0}
            )

        buttons = [
            ("Copy Name", lambda: window._copy_text(doc["family"], "Name copied")),
            ("View Characters", characters),
        ]
        if path not in window._member_of:
            buttons.append(
                ("Install Font", lambda: _confirm_install(window, path, doc["digest"]))
            )
        return buttons
    if kind in ("Palette", "Gradient"):

        def copy():
            from PySide6.QtCore import Qt
            from PySide6.QtWidgets import QListWidget

            item = shell.body().findChild(QListWidget).currentItem()
            if item:
                window._copy_text(item.data(Qt.UserRole), "Colour copied")

        return [("Copy Colour", copy)]
    return []


def _repository_root(path):
    git = Path(path) / ".git"
    config = git / "config"
    return (
        git.is_dir()
        and not git.is_symlink()
        and config.is_file()
        and not config.is_symlink()
    )


def repository_command(path, member=None):
    from qv.app import window as q

    bwrap = q.find_bwrap()
    if member is not None and (
        not member or Path(member).is_absolute() or ".." in Path(member).parts
    ):
        raise ValueError("Invalid repository path.")
    if not bwrap or not _repository_root(path):
        raise ValueError("Repository preview unavailable.")
    # Git can invoke programs from local config. Replace it with empty stdin
    # in the jail and expose only a read-only view of this repository.
    return q.sandbox_flags(bwrap) + [
        "--ro-bind",
        os.path.abspath(path),
        "/work",
        "--ro-bind-data",
        "0",
        "/work/.git/config",
        "--chdir",
        "/work",
        "--setenv",
        "GIT_CONFIG_NOSYSTEM",
        "1",
        "--setenv",
        "GIT_OPTIONAL_LOCKS",
        "0",
        "--",
        "/usr/bin/python3",
        "-I",
        os.path.abspath(__file__),
        "--repository",
        *([member] if member else []),
    ]


def _show_repository(window, path):
    from PySide6.QtCore import QProcess, QTimer

    try:
        command = repository_command(path)
    except ValueError as error:
        window.notify(str(error), "error")
        return
    window.clear_content()
    shell = window._make_shell(window._file_icon(path, is_dir=True))
    shell.status.set_parts(["Reading repository…"])
    process = QProcess(shell)
    process.setStandardInputFile(QProcess.nullDevice())

    def finished(*_):
        from shiboken6 import isValid

        if (
            not isValid(process)
            or window._shell is not shell
            or hasattr(shell, "extra_doc")
        ):
            return
        shell.status.set_parts([])
        try:
            doc = json.loads(bytes(process.readAllStandardOutput()))
        except ValueError:
            doc = {
                "kind": "Repository",
                "headers": ["Changes"],
                "rows": [],
                "notice": "Could not read this repository.",
            }
        _present(window, path, shell, doc, {})

    process.finished.connect(finished)
    process.errorOccurred.connect(finished)
    process.start(command[0], command[1:])
    QTimer.singleShot(8000, process, process.kill)
