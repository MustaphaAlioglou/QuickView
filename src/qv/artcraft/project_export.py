# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.
"""User-requested project exports. Both paths are staged in a private worker directory."""

import json

from qv.artcraft.craft import PROJECT_EXPORTS as EXPORTS
from qv.artcraft.creative import _run


def export(app, label, source, dest, index=0):
    suffix = EXPORTS.get(app, {}).get(label)
    if (
        not suffix
        or dest.suffix != suffix
        or source.parent != dest.parent
        or source == dest
        or dest.exists()
        or dest.is_symlink()
        or not 0 <= index < 1_000_000
    ):
        raise ValueError("Invalid export request")
    directory = source.parent
    src, out = str(source), str(dest)
    root = ("--automation-write-root", str(directory))

    def info(*args):
        return json.loads(_run(directory, app, *args))

    def selected(items):
        if index >= len(items):
            raise ValueError(f"No item {index + 1}. This project has {len(items)}.")
        return items[index]

    if app == "designcraft":
        page = ("--page", str(index)) if suffix == ".png" else ()
        args = "run", "--in", src, *page, "--export", out
    elif app == "figcraft":
        pages = info("info", src, "--json", *root)["pages"]
        if label == "Export Frame":
            frame = selected([frame for page in pages for frame in page["frames"]])
            args = "export", src, "--out", out, "--node=" + str(frame["id"]), *root
        else:
            args = (
                "render",
                src,
                "--out",
                out,
                "--page=" + selected(pages)["name"],
                *root,
            )
    elif app == "photocraft":
        if label == "Export Layer":
            layer = selected(info("info", src)["layers"])
            params = json.dumps({"layer": layer["id"], "path": out})
            args = "run", src, "--no-gpu", "--cmd", "layer.exportAs", "--params", params
        else:
            args = "convert", src, out, "--no-gpu"
    elif app == "filmcraft":
        # Keep the CLI's refusal to accept placeholders for missing linked media.
        args = (
            "--project",
            src,
            "export",
            out,
            "--format",
            "h264",
            "--gpu-rendering",
            "off",
        )
    elif app == "lightcraft":
        args = "render", src, "-o", out
    elif app == "vectorcraft":
        board = ("--artboard", str(index)) if suffix == ".png" else ()
        args = "--safe-mode", "convert", src, out, *board
    elif app == "anicraft":
        if index >= info("info", src)["frames"]:
            raise ValueError("Frame outside the animation")
        args = "render", src, "--frame", str(index + 1), "--out", out
    elif app == "effectcraft":
        comp = info("--project", src, "info", "--json", *root)["activeComp"]
        if index >= round(comp["frameRate"] * comp["duration"]):
            raise ValueError("Frame outside the composition")
        args = (
            "--project",
            src,
            "render-frame",
            "--frame",
            str(index),
            "--out",
            out,
            *root,
        )
    elif app == "cadcraft":
        args = "convert", src, out
    elif app == "materialcraft":
        args = "render", src, out, "--graph", str(index), "--size", "2048x2048"
    elif app == "texturecraft":
        args = (
            "render",
            src,
            out,
            "--size",
            "2048x2048",
            "--cpu",
            "--threads",
            "2",
            "--samples",
            "1",
            "--no-prefs",
            "--open-limit-gib",
            "1",
        )
    elif app == "solidcraft":
        args = (
            "run",
            "--in",
            src,
            "--out",
            out,
            "--plugins-dir",
            str(directory / "disabled"),
        )
    elif app == "soundcraft":
        dest.write_bytes(_run(directory, app, "info", src))
        return
    else:
        raise ValueError("Unknown exporter")
    _run(directory, app, *args, timeout=42)
