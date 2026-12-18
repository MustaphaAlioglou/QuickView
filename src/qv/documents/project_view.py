"""Local Git views. Git operations run in the repository sandbox."""

import json
from pathlib import Path
from PySide6.QtCore import QProcess, QTimer, Qt
from shiboken6 import isValid
from PySide6.QtGui import QColor, QFontDatabase, QTextFormat, QTextCursor
from PySide6.QtWidgets import (
    QListWidget,
    QPlainTextEdit,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
)
from qv.documents import extra_formats


def root_for(path):
    for root in Path(path).parents:
        if extra_formats._repository_root(root):
            return root
    return None


def plain(text=""):
    edit = QPlainTextEdit()
    edit.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
    edit.setReadOnly(True)
    edit.setLineWrapMode(QPlainTextEdit.NoWrap)
    edit.setPlainText(text)
    return edit


def revision(root, member, code=None):
    tabs = QTabWidget()
    views = {label: plain("Loading…") for label in ("Changes", "Blame", "History")}
    for label, edit in views.items():
        tabs.addTab(edit, label)
    process = QProcess(tabs)
    process.setStandardInputFile(QProcess.nullDevice())

    def display(*_):
        if not isValid(process) or not isValid(tabs):
            return
        try:
            reply = json.loads(bytes(process.readAllStandardOutput()))
        except ValueError:
            reply = {}
        for label, key in (
            ("Changes", "diff"),
            ("Blame", "blame"),
            ("History", "history"),
        ):
            edit = views[label]
            edit.setPlainText(
                reply.get(key)
                or ("No tracked changes." if key == "diff" else "Unavailable.")
            )
        if code is not None and isValid(code):
            code.set_changes(reply.get("marks"))
        edit = views["Changes"]
        highlights = []
        for line, text in enumerate(edit.toPlainText().splitlines()[:4000]):
            if text.startswith(("+", "-", "@@")):
                sel = QTextEdit.ExtraSelection()
                sel.cursor = QTextCursor(edit.document().findBlockByNumber(line))
                sel.format.setProperty(QTextFormat.FullWidthSelection, True)
                sel.format.setBackground(
                    QColor(
                        {"+": "#3446bb75", "-": "#34e76767", "@": "#344b95ea"}[text[0]]
                    )
                )
                highlights.append(sel)
        edit.setExtraSelections(highlights)

    process.finished.connect(display)
    process.errorOccurred.connect(display)
    try:
        command = extra_formats.repository_command(root, member)
    except ValueError:
        display()
    else:
        process.start(command[0], command[1:])
        QTimer.singleShot(6000, process, process.kill)
    return tabs


def overview(window, shell, doc):
    root = window.current_path
    tabs = QTabWidget()
    tree = QTreeWidget()
    tree.setHeaderLabels(["Project", "Details"])
    tree.setColumnWidth(0, 185)

    def group(name, items):
        head = QTreeWidgetItem(tree, [name])
        for key, value in items:
            item = QTreeWidgetItem(head, [str(key), str(value)])
            item.setToolTip(1, str(value).replace("<", "&lt;"))
        head.setExpanded(True)

    group(
        "Overview",
        [
            *doc["stats"],
            ["Contributors", doc["contributors"]],
            ["Diff", " ".join(doc["totals"]) or "Clean"],
        ],
    )
    if doc.get("tracked_storage"):
        group("Tracked Project Files", list(doc["tracked_storage"].items()))
    languages = doc["languages"]
    if languages:
        total = sum(languages.values())
        group(
            "Languages",
            [(k, f"{v} files   ·   {v / total:.0%}") for k, v in languages.items()],
        )
    group(
        "References",
        [("Branches", ", ".join(doc["branches"])), ("Tags", ", ".join(doc["tags"]))],
    )
    tabs.addTab(tree, "Overview")
    split = QSplitter(Qt.Vertical if window.panel.width() < 900 else Qt.Horizontal)
    listing = QListWidget()
    listing.setAccessibleName("Changed Files")
    listing.addItems(["  ".join(row) for row in doc["changes"]] or ["Clean"])
    split.addWidget(listing)
    split.addWidget(plain("Select a changed file."))
    split.setSizes([150, 420])
    split.setStretchFactor(1, 1)

    def choose(index):
        if 0 <= index < len(doc["changes"]):
            old = split.widget(1)
            old.setParent(None)
            old.deleteLater()
            split.addWidget(revision(root, doc["changes"][index][1]))
            split.setStretchFactor(1, 1)

    listing.currentRowChanged.connect(choose)
    tabs.addTab(split, "Changes")
    tabs.addTab(plain("\n".join(doc["graph"])), "History")
    if doc.get("worktrees"):
        worktrees = QTreeWidget()
        worktrees.setRootIsDecorated(False)
        worktrees.setHeaderLabels(["Path", "Branch", "Working Tree"])
        worktrees.setColumnWidth(0, 320)
        for path, branch in doc["worktrees"]:
            status = "Not Inspected"
            if path == "/work":
                path = str(root)
                status = "Modified" if doc["changes"] else "Clean"
            QTreeWidgetItem(worktrees, [path, branch, status])
        tabs.addTab(worktrees, "Worktrees")
    if doc["readme"]:
        # Markdown parsing belongs in the sandboxed file preview.
        tabs.addTab(plain(doc["readme"]), "README")
    if doc["dependencies"]:
        tabs.addTab(
            plain(
                "\n\n".join(
                    f"{name}\n{lines}" for name, lines in doc["dependencies"].items()
                )
            ),
            "Dependencies",
        )
    shell.inspector.section("Languages", "by file")
    for name, count in languages.items():
        shell.inspector.kv(name, count)
    return tabs
