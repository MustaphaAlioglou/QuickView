"""Bounded, offline note extensions and Obsidian Canvas decoding for the worker."""

import base64
import html
import io
import json
import os
import re
import secrets
import stat
import subprocess
from pathlib import Path
from urllib.parse import quote, unquote
from xml.etree import ElementTree as ET

WIKI = r"(!?)\[\[([^\]\n|#]{1,240})(?:#[^\]\n|]{0,240})?(?:\|([^\]\n]{1,240}))?\]\]"


def filename(target):
    return target if Path(target).suffix else target + ".md"


def _visible(name):
    return name and not name.startswith(".") and "/" not in name and "\\" not in name and "\0" not in name


def siblings(directory, name, text):
    """Optional sibling reads are limited to visible regular files directly beside the note."""
    result = {"backlinks": [], "files": {}}
    wanted = {filename(m[2]) for m in re.finditer(WIKI, text) if m[1]}
    wanted.update(unquote(m) for m in re.findall(r"!\[[^\]\n]{0,240}\]\(([^)\n]{1,240})\)", text))
    with os.scandir(directory) as entries:
        for n, entry in enumerate(entries):
            if n >= 1000 or len(result["files"]) >= 72:
                break
            key = entry.name
            if not _visible(key) or key == name:
                continue
            markdown = key.lower().endswith(".md")
            if not markdown and (
                key not in wanted
                or Path(key).suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp", ".gif")
            ):
                continue
            if markdown and n >= 100:
                continue
            if not markdown and len(result["files"]) >= 8:
                continue
            try:
                if not entry.is_file(follow_symlinks=False):
                    continue
                fd = os.open(key, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                with os.fdopen(fd, "rb") as fh:
                    if not stat.S_ISREG(os.fstat(fd).st_mode):
                        continue
                    data = fh.read(65536 if markdown else 2 << 20)
            except OSError:
                continue
            if markdown:
                linked = data.decode("utf-8", "replace")
                if any(filename(m[2]) == name for m in re.finditer(WIKI, linked)):
                    result["backlinks"].append(Path(key).stem)
                if key in wanted:
                    result["files"][key] = linked[:2048]
            else:
                result["files"][key] = data
    return result


def _image(data):
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "GIF", "WEBP"]) as image:
            if image.width * image.height > 16_000_000:
                return ""
            image.thumbnail((560, 380))
            output = io.BytesIO()
            image.save(output, "PNG")
            return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")
    except (OSError, ValueError, Image.DecompressionBombError):
        return ""


def _frontmatter(text):
    match = re.match(
        r"\A\ufeff?---[ \t]*\r?\n(.{0,8192}?)\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|$)", text, re.DOTALL
    )
    if not match:
        return {}, text
    try:
        import yaml
    except ImportError:
        return {}, text
    try:
        doc = yaml.safe_load(match[1])
    except (yaml.YAMLError, ValueError, RecursionError, OverflowError):
        return {}, text
    if not isinstance(doc, dict):
        return {}, text
    fields = {}
    for key, value in list(doc.items())[:32]:
        values = value[:32] if isinstance(value, list) else [value]
        if isinstance(key, str) and all(not isinstance(v, (dict, list, set, tuple)) for v in values):
            fields[key[:64]] = ", ".join(str(v) for v in values if v is not None)[:512]
    return fields, text[match.end() :]


class Note:
    def __init__(self, text, related):
        fields, self.text = _frontmatter(text)
        tags = re.split(r"[,\s]+", fields.get("tags", ""))
        self.info = {
            "properties": fields,
            "links": [],
            "backlinks": related.get("backlinks", []),
            "tags": [t.lstrip("#") for t in tags if t],
        }
        self.files = related.get("files", {})
        self.images = {}
        self.blocks = []
        self.fallback = []
        self.token = "qv" + secrets.token_hex(12)
        self.image_limit = 420 * 1024
        self.text_limit = 48 * 1024

    def image(self, key):
        data = self.files.get(key)
        if not isinstance(data, bytes) or self.image_limit <= 0:
            return ""
        if key not in self.images:
            self.images[key] = _image(data)
        url = self.images[key]
        if len(url) > self.image_limit:
            return ""
        self.image_limit -= len(url)
        return url

    def placeholder(self, kind, source, fallback):
        if len(self.blocks) >= 64 or len(source) > 8192:
            return fallback
        self.blocks.append((kind, source))
        self.fallback.append(fallback)
        return self.token + str(len(self.blocks)) + "x"

    def register(self, md):
        from markdown.inlinepatterns import InlineProcessor
        from markdown.treeprocessors import Treeprocessor
        from markdown.util import AtomicString

        note = self

        class Wiki(InlineProcessor):
            def handleMatch(self, m, data):
                target = m[2].strip()
                key = filename(target)
                label = m[3] or target
                if target and target not in note.info["links"] and len(note.info["links"]) < 128:
                    note.info["links"].append(target)
                link = ET.Element("span", {"class": "wikilink"})
                if _visible(key):
                    link.tag = "a"
                    link.set("href", quote(key))
                link.text = AtomicString(label)
                if (
                    m[1]
                    and isinstance(note.files.get(key), str)
                    and len(note.files[key]) <= note.text_limit
                ):
                    note.text_limit -= len(note.files[key])
                    link.tag = "span"
                    link.set("class", "note-embed")
                    link.text = AtomicString(label + "\n" + note.files[key])
                elif m[1]:
                    src = note.image(key)
                    if src:
                        link = ET.Element("img", {"src": src, "alt": label})
                return link, m.start(0), m.end(0)

        class Math(InlineProcessor):
            def handleMatch(self, m, data):
                kind = "display" if m[1] else "inline"
                raw = note.placeholder(kind, m[1] or m[2], html.escape(m[0]))
                return AtomicString(raw), m.start(0), m.end(0)

        class Content(Treeprocessor):
            def run(self, root):
                for el in root.iter():
                    if el.tag == "img" and not el.get("src", "").startswith("data:"):
                        src = note.image(unquote(el.get("src", "")))
                        if src:
                            el.set("src", src)
                        else:
                            label = el.get("alt", "") or el.get("src", "")
                            el.attrib.clear()
                            el.tag = "span"
                            el.text = label
                    content = "" if el.tag in ("code", "pre") else el.text or ""
                    for tag in re.findall(r"(?<!\S)#([\w/-]{1,80})", content + " " + (el.tail or "")):
                        if len(note.info["tags"]) < 64 and tag not in note.info["tags"]:
                            note.info["tags"].append(tag)

        md.inlinePatterns.register(Wiki(WIKI, md), "wiki", 183)
        md.inlinePatterns.register(
            Math(r"(?<!\\)\$\$([^$]{1,4096})\$\$|(?<![\\$])\$(?!\s)([^\n$]{1,2048})(?<!\s)\$", md),
            "math",
            184,
        )
        md.treeprocessors.register(Content(md), "note-info", 15)

    def finish(self, body, palette):
        self.info["tasks"] = [body.count('type="checkbox" checked'), body.count('<li class="task">')]
        if not self.blocks:
            return body
        script = Path(__file__).with_name("shiki") / "notes.mjs"
        args = {"blocks": self.blocks, "bg": palette["bg"], "fg": palette["fg"]}
        try:
            output = subprocess.run(
                ["/usr/bin/node", "--max-old-space-size=128", str(script)],
                input=json.dumps(args).encode(),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=True,
            )
            results = json.loads(output.stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            results = [None] * len(self.blocks)
        for i, fallback in enumerate(self.fallback):
            body = body.replace(self.token + str(i + 1) + "x", results[i] or fallback, 1)
        return body


def canvas(data):
    doc = json.loads(data)
    if (
        not isinstance(doc, dict)
        or not isinstance(doc.get("nodes"), list)
        or not isinstance(doc.get("edges", []), list)
    ):
        raise TypeError("Invalid Canvas")
    nodes = {}
    labels = {"text": "text", "file": "file", "link": "url", "group": "label"}
    for node in doc["nodes"][:256]:
        if not isinstance(node, dict) or not isinstance(node.get("id"), str) or len(node["id"]) > 256:
            continue
        box = [node.get(k) for k in ("x", "y", "width", "height")]
        if not all(type(v) in (float, int) and abs(v) <= 1_000_000 for v in box) or min(box[2:]) < 1:
            continue
        kind = str(node.get("type"))
        if kind in labels:
            nodes[node["id"]] = {
                "box": box,
                "kind": kind,
                "label": str(node.get(labels[kind], kind))[:512],
                "color": str(node.get("color", ""))[:7],
            }
    if not nodes:
        raise ValueError("Canvas has no visible nodes")
    edges = []
    for edge in doc.get("edges", [])[:512]:
        if not isinstance(edge, dict):
            continue
        a, b = str(edge.get("fromNode")), str(edge.get("toNode"))
        if a in nodes and b in nodes:
            edges.append([a, b, str(edge.get("label", ""))[:80]])
    return {"nodes": nodes, "edges": edges}
