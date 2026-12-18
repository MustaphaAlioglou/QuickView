# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.
"""Offline ArtCraft preview adapters. Only called in the resource-limited worker."""

import base64
import io
import json
import re
import stat
import subprocess
import tempfile
import zipfile
from pathlib import Path

from qv.artcraft import craft
from qv.workers.craft import _copy

_MAX_INFO = 4 << 20
_MAX_ROWS = 256
_OUT = "preview.png"


def _check_effect(source):
    # Render-frame evaluates JavaScript expressions stored in the composition.
    # Check the parsed object (including escaped keys) before the CLI opens it.
    def check(pairs):
        for key, value in pairs:
            if key in ("expr", "expression", "script") and value:
                raise RuntimeError("Cannot render a project with embedded expressions")
        return None if not pairs else True

    if source.stat().st_size > 16 << 20:
        raise RuntimeError("Effect project too large to check for expressions")
    json.loads(source.read_bytes(), object_pairs_hook=check)


def _run(directory, app, *args, timeout=5):
    if app == "effectcraft":
        _check_effect(directory / args[args.index("--project") + 1])
    # No desktop bridge, shell, project-provided options or real user profile.
    env = {
        "HOME": str(directory),
        "RAYON_NUM_THREADS": "2",
        "QT_QPA_PLATFORM": "offscreen",
    }
    with tempfile.TemporaryFile(dir=directory) as output:
        try:
            subprocess.run(
                [craft.executable(app), *args],
                cwd=directory,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                check=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f"{app} could not read this file") from exc
        output.seek(0)
        data = output.read(_MAX_INFO + 1)
        if len(data) > _MAX_INFO:
            raise RuntimeError("Project details too large")
        return data


def _image(path, width):
    from PIL import Image

    if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_size > 32 << 20:
        raise RuntimeError("Invalid rendered image")
    with Image.open(path, formats=["PNG"]) as image:
        if image.width * image.height > 24_000_000:
            raise RuntimeError("Image too large")
        image.thumbnail((width, width * 2))
        output = io.BytesIO()
        image.save(output, "PNG", compress_level=2)
        return base64.b64encode(output.getvalue()).decode("ascii")


def _names(rows):
    result = []
    for row in rows:
        name = row.get("name") if isinstance(row, dict) else row
        if isinstance(name, str) and name.strip():
            result.append(name.strip()[:256])
            if len(result) == _MAX_ROWS:
                break
    return result


def _sound(raw):
    properties, assets, channels = {}, [], []
    in_files = False
    for line in raw.decode("utf-8", "replace").splitlines():
        key, _, value = line.partition("\t")
        if key == "TRACK NAME:":
            channels.append(value)
        elif key == "Filename":
            in_files = True
        elif not line:
            in_files = False
        elif in_files:
            assets.append(value)
        elif key in (
            "SAMPLE RATE:",
            "BIT DEPTH:",
            "TIMECODE FORMAT:",
        ) or key.startswith("# OF "):
            properties[key.removeprefix("# OF ").strip(":").title()[:50]] = value[:100]
    if not properties:
        raise RuntimeError("Invalid session")
    return {
        "properties": properties,
        "assets": _names(assets),
        "channels": _names(channels),
    }


def _design(source):
    # Native projects contain an index. IDML can be rendered without it.
    try:
        with zipfile.ZipFile(source) as archive:
            with archive.open("document.json") as doc:
                data = json.loads(doc.read(_MAX_INFO))
            pages = sum(len(spread["pages"]) for spread in data["spreads"])
            return {
                "layers": _names(data["layers"]),
                "assets": _names(data["assets"].values()),
                "artboards": [f"Page {n + 1}" for n in range(min(pages, _MAX_ROWS))],
                "properties": {"Pages": str(pages)},
            }
    except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile):
        return {}


def _media_assets(node):
    pending = [node]
    while pending:
        item = pending.pop()
        if item.get("children"):
            pending.extend(reversed(item["children"]))
        else:
            yield item


def _plan(directory, app, src, width, index, details):
    """Inspect a project, then build just the fixed render operation for its format."""

    def info(*args):
        return json.loads(_run(directory, app, *args))

    def fields(data, *keys):
        props = details.setdefault("properties", {})
        for key in keys:
            value = data.get(key)
            if isinstance(value, (int, float, str)) and str(value).strip():
                label = re.sub("([A-Z])", r" \1", key).replace("_", " ").title()
                if key == "fps":
                    label = "FPS"
                if key == "frameRate":
                    value = round(value, 3)
                if key in ("mode", "colorMode"):
                    value = str(value).upper()
                props[label] = str(value)[:256]

    size = str(width)
    square = f"{size}x{size}"
    root = ("--automation-write-root", str(directory))
    if app == "soundcraft":
        details.update(_sound(_run(directory, app, "info", src)))
        return None
    if app == "vectorcraft":
        doc = info("--safe-mode", "info", src)
        fields(doc["info"], "objects", "colorMode", "units", "author")
        details.update(
            artboards=_names(doc["artboards"]), assets=_names(doc.get("fonts", []))
        )
        return (
            "--safe-mode",
            "convert",
            src,
            _OUT,
            "--width",
            size,
            "--artboard",
            str(index),
        )
    if app == "figcraft":
        doc = info("info", src, "--json", *root)
        fields(doc, "nodes", "styles", "images", "variables")
        details["artboards"] = _names(doc["pages"])
        page = doc["pages"][index]
        details["layers"] = _names(page.get("frames", []))
        return "render", src, "--out", _OUT, "--page=" + page["name"], *root
    if app == "designcraft":
        details.update(_design(directory / src))
        return (
            "run",
            "--in",
            src,
            "--page",
            str(index),
            "--scale",
            str(width / 800),
            "--export",
            _OUT,
        )
    if app == "lightcraft":
        return "render", src, "-o", _OUT, "--size", size
    if app == "solidcraft":
        # A positional file can be a script. --in is strictly for design import.
        plugins = str(directory / "disabled")
        doc = info("eval", "--in", src, "--plugins-dir", plugins)
        details["assets"] = _names(doc["bodies"])
        fields(doc, "body_count")
        fields(doc["total"], "faces", "vertices", "edges")
        return (
            "snapshot",
            "--in",
            src,
            "--out",
            _OUT,
            "--width",
            size,
            "--height",
            size,
            "--no-grid",
            "--no-axes",
            "--plugins-dir",
            plugins,
        )
    if app == "effectcraft":
        doc = info("--project", src, "info", "--json", *root)
        comp = doc["activeComp"]
        fields(comp, "name", "width", "height", "frameRate", "duration")
        details.update(
            layers=_names(comp["layers"]), assets=_names(doc["project"]["items"])
        )
        return (
            "--project",
            src,
            "render-frame",
            "--time",
            "0",
            "--max-side",
            size,
            "--out",
            _OUT,
            *root,
        )
    if app == "filmcraft":
        doc = info("--project", src, "inspect")
        seq = doc["sequence"]
        fields(seq, "name", "durationFrames")
        fields(seq["settings"], "preset", "width", "height", "sample_rate")
        details["properties"]["Media"] = "External files unavailable"
        details["assets"] = _names(_media_assets(doc["project"]["root"]))
        details["layers"] = _names(seq["video"] + seq["audio"])
        scale = min(1, width / max(1, seq["settings"]["width"]))
        return (
            "--project",
            src,
            "render",
            "--seconds",
            "0",
            "--out",
            _OUT,
            "--scale",
            str(scale),
            "--allow-offline",
        )
    if app == "texturecraft":
        options = "--threads", "2", "--no-prefs", "--open-limit-gib", "1"
        doc = info("info", src, *options)
        fields(doc.get("mesh") or doc, "vertices", "triangles", "materials")
        layers = doc.get("layers", [])
        details.update(layers=_names(layers), assets=_names(doc.get("textureSets", [])))
        if layers:
            details["channels"] = _names(layers[0].get("channels", {}))
        return (
            "render",
            src,
            _OUT,
            "--size",
            square,
            "--cpu",
            "--samples",
            "1",
            *options,
        )
    doc = info("info", src)
    details["layers"] = _names(doc.get("layers", []))
    if app == "materialcraft":
        details.update(
            artboards=_names(doc["graphs"]), assets=_names(doc["package"]["resources"])
        )
        fields(doc["graphs"][index], "nodes", "kind")
        return "render", src, _OUT, "--size", square, "--graph", str(index)
    if app == "anicraft":
        fields(doc["stage"], "width", "height", "fps")
        fields(doc, "frames")
        details["assets"] = _names(doc["library"])
        return "render", src, "--out", _OUT, "--frame", "1"
    if app == "cadcraft":
        fields(doc, "entityCount", "space")
        details["assets"] = _names(doc.get("blocks", []))
    if app == "photocraft":
        fields(doc, "width", "height", "depth", "mode", "resolution")
        channels = doc["channels"]
        details["channels"] = _names(channels["colors"] + channels["alpha"])
    return "convert", src, _OUT


def preview(fd, name, app, width, index=0):
    """Preview a single descriptor. Never resolve the caller's filename on disk."""
    suffix = Path(name).suffix.lower()
    if app not in craft.CREATIVE or not re.fullmatch(r"\.[a-z0-9]{1,16}", suffix):
        raise RuntimeError("Unsupported project")
    if not 0 <= index < _MAX_ROWS:
        raise RuntimeError("Invalid page")
    width = max(128, min(1600, int(width)))
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        directory = Path(tmp)
        src = "source" + suffix
        try:
            _copy(fd, directory / src)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
        details = {}
        try:
            args = _plan(directory, app, src, width, index, details)
            if args:
                _run(directory, app, *args)
                details["image_b64"] = _image(directory / _OUT, width)
        except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError):
            if not any(details.values()):
                raise RuntimeError(f"{app} could not preview this file") from None
        return details
