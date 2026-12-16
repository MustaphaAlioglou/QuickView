"""Bounded source analysis in the text worker. No project code is loaded."""

import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

LANGUAGES = dict(
    py="python",
    pyi="python",
    js="javascript",
    jsx="javascript",
    mjs="javascript",
    ts="typescript",
    tsx="typescript",
    rs="rust",
    c="c",
    cpp="cpp",
    cc="cpp",
    hpp="cpp",
    h="cpp",
    go="go",
    java="java",
)


def _tree(text, ext):
    from tree_sitter import Parser, Language

    module = importlib.import_module("tree_sitter_" + LANGUAGES[ext])
    suffix = ("_tsx" if ext == "tsx" else "_typescript") if ext in ("tsx", "ts") else ""
    parser = Parser(Language(getattr(module, "language" + suffix)()))
    cursor = parser.parse(text.encode()).walk()
    folds = {}
    symbols = []
    for _ in range(90000):
        node = cursor.node
        start, end = node.start_point.row + 1, node.end_point.row + 1
        if end > start and node.is_named and node.parent is not None:
            if node.type in (
                "block",
                "class_body",
                "statement_block",
                "compound_statement",
                "object",
                "array",
                "dictionary",
                "list",
                "declaration_list",
                "arguments",
                "comment",
                "field_declaration_list",
            ):
                folds[start] = end
        if node.is_named and (
            "definition" in node.type
            or "declaration" in node.type
            or node.type.endswith("_item")
        ):
            name = node.child_by_field_name("name")
            if name and len(symbols) < 400:
                signature = node.child_by_field_name("parameters")
                value = (name.text + (signature.text if signature else b""))[
                    :160
                ].decode(errors="replace")
                symbols.append(
                    [node.type[0].upper(), value, start, node.start_point.column]
                )
                if end > start:
                    folds[start] = end
        if cursor.goto_first_child():
            continue
        while not cursor.goto_next_sibling():
            if not cursor.goto_parent():
                return symbols, list(folds.items())[:1500]
    return symbols, list(folds.items())[:1500]


def _tags(text, ext):
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / ("file." + ext)
        src.write_text(text)
        with tempfile.TemporaryFile() as out:
            subprocess.run(
                [
                    "/usr/bin/ctags",
                    "--options=NONE",
                    "--output-format=json",
                    "--fields=+nKZSe",
                    "-f",
                    "-",
                    str(src),
                ],
                stdout=out,
                stderr=subprocess.DEVNULL,
                timeout=1,
                check=True,
            )
            out.seek(0)
            rows = []
            for raw in out.read(512000).splitlines()[:600]:
                tag = json.loads(raw)
                if tag.get("kind") in (
                    "import",
                    "local",
                    "parameter",
                    "anonymous",
                ) or not tag.get("line"):
                    continue
                name = tag["name"] + (tag.get("signature") or "")
                rows.append(
                    [
                        tag["kind"][0].upper(),
                        name[:160],
                        tag["line"],
                        int(bool(tag.get("scope"))),
                    ]
                )
            return sorted(rows, key=lambda r: r[2])[:400]


def enrich(doc, name):
    text = doc.get("text", "")
    ext = Path(name).suffix[1:].lower()
    if not text or len(text) > 512000 or not re.fullmatch("[a-z0-9]{1,12}", ext):
        return
    symbols = []
    if ext in LANGUAGES:
        try:
            symbols, folds = _tree(text, ext)
            doc["folds"] = [list(f) for f in folds]
        except (ImportError, AttributeError, ValueError, TypeError, RuntimeError):
            pass
    if os.access("/usr/bin/ctags", os.X_OK):
        try:
            symbols = _tags(text, ext) or symbols
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            pass
    if symbols:
        doc["symbols"] = symbols
        doc["outline"] = symbols
    imports, tasks, colours = [], [], []
    for number, line in enumerate(text.splitlines()[:16000], 1):
        line = line.strip()[:500]
        if len(imports) < 120 and re.match(
            r"(?:from |import |use |require[ (]|#include|using )", line
        ):
            imports.append(["I", line[:150], number, 0])
        if len(tasks) < 120 and re.search(r"\b(TODO|FIXME|NOTE|HACK)\b", line):
            tasks.append(["!", line[:150], number, 0])
        if len(colours) < 60:
            for colour in re.findall(r"#[A-Fa-f0-9]{6}\b|#[A-Fa-f0-9]{3}\b", line)[:5]:
                colours.append(["#", colour, number, 0])
    doc.update(imports=imports, tasks=tasks, colours=colours)


def validate(info, lines):
    for key in ("symbols", "imports", "tasks", "colours", "outline"):
        rows = info.get(key)
        info[key] = (
            [
                row
                for row in rows[:400]
                if isinstance(row, list)
                and len(row) == 4
                and isinstance(row[0], str)
                and isinstance(row[1], str)
                and isinstance(row[2], int)
                and 1 <= row[2] <= lines
                and isinstance(row[3], int)
            ]
            if isinstance(rows, list)
            else []
        )
    folds = info.get("folds")
    return (
        {
            row[0]: row[1]
            for row in folds[:1500]
            if isinstance(row, list)
            and len(row) == 2
            and all(isinstance(n, int) for n in row)
            and 0 < row[0] < row[1] <= lines
        }
        if isinstance(folds, list)
        else {}
    )


def structure(info):
    from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem
    from PySide6.QtGui import QColor
    from PySide6.QtCore import Qt

    tree = QTreeWidget()
    tree.setHeaderLabels(["Structure", "Line"])
    tree.setColumnWidth(0, 380)
    for key in ("symbols", "imports", "tasks", "colours"):
        if not info.get(key):
            continue
        head = QTreeWidgetItem(tree, [key.title()])
        for _, text, line, _ in info[key]:
            row = QTreeWidgetItem(head, [text, str(line)])
            row.setData(0, Qt.UserRole, line)
            if key == "colours":
                row.setBackground(0, QColor(text))
                row.setForeground(
                    0, QColor("black" if QColor(text).lightness() > 128 else "white")
                )
        head.setExpanded(True)
    return tree
