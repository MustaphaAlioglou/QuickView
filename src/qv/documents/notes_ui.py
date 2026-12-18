"""QuickView note outline, link graph and Obsidian Canvas."""

import base64
import html
import json
import os
import stat
from pathlib import Path
from urllib.parse import unquote, urlsplit

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsScene,
    QGraphicsView,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
)


_IMAGE_TYPES = {
    ".svg": "svg+xml", ".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg",
    ".gif": "gif", ".webp": "webp", ".avif": "avif", ".bmp": "bmp",
}


def local_images(folder, sources):
    """Read only referenced images. Never follow a symlink, even in a subfolder."""
    images = {}
    remaining = 24 << 20
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    for src in sources[:128]:
        try:
            url = urlsplit(src)
            path = Path(unquote(url.path))
            kind = _IMAGE_TYPES.get(path.suffix.lower())
            if (not kind or url.scheme or url.netloc or path.is_absolute()
                    or any(part.startswith(".") or "\\" in part for part in path.parts)):
                continue
            directory = os.open(folder, flags | os.O_DIRECTORY)
            try:
                for part in path.parts[:-1]:
                    child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
                    os.close(directory)
                    directory = child
                fd = os.open(path.name, flags, dir_fd=directory)
            finally:
                os.close(directory)
            try:
                info = os.fstat(fd)
                limit = min(remaining, 8 << 20)
                if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
                    continue
                data = os.read(fd, info.st_size)
                if len(data) != info.st_size:
                    continue
            finally:
                os.close(fd)
            remaining -= len(data)
            images[src] = f"data:image/{kind};base64," + base64.b64encode(data).decode("ascii")
        except (OSError, ValueError):
            continue
    return images


class ImageReader(QObject):
    done = Signal(object)

    def __init__(self, folder, sources, remote=False):
        from threading import Event
        super().__init__()
        self.folder = folder
        self.sources = sources
        self.remote = remote
        self.cancelled = Event()

    def run(self):
        images = local_images(self.folder, self.sources)
        if self.remote:
            from qv.documents.remote_images import load
            images.update(load([src for src in self.sources if src.lower().startswith("https://")], self.cancelled))
        if not self.cancelled.is_set():
            self.done.emit(images)


class Board(QGraphicsView):
    def __init__(self, window, shell, nodes, edges):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setFrameShape(QGraphicsView.NoFrame)
        self.setRenderHint(QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        theme = window.theme
        self.setBackgroundBrush(QColor(theme["bg"]))
        colors = ["#e36d79", "#e09250", "#e4b74c", "#5bb779", "#52a7cd", "#b38cde"]
        rects = {}
        for key, node in nodes.items():
            rect = rects[key] = QRectF(*node["box"])
            color = node["color"]
            border = QColor(colors[int(color) - 1] if color in list("123456") else color)
            if not border.isValid():
                border = QColor(theme["btn_hover"])
            group = node["kind"] == "group"
            card = self.scene().addRect(
                rect, QPen(border, 2), QColor(theme["bg_alt"] if group else theme["surface"])
            )
            card.setZValue(-2 if group else 0)
            card.setFlag(QGraphicsItem.ItemClipsChildrenToShape)
            label = self.scene().addText("")
            label.setParentItem(card)
            label.setPlainText(node["label"])
            label.setDefaultTextColor(QColor(theme["text"]))
            label.setTextWidth(max(1, rect.width() - 16))
            label.setPos(rect.topLeft() + QPointF(8, 5))
            card.setToolTip(html.escape(node["label"]))
        for a, b, text in edges:
            start, end = rects[a].center(), rects[b].center()
            pen = QPen(QColor(theme["text_muted"]), 1.6)
            self.scene().addLine(start.x(), start.y(), end.x(), end.y(), pen).setZValue(-1)
            if text:
                tag = self.scene().addSimpleText(text)
                tag.setBrush(QColor(theme["text_soft"]))
                tag.setPos((start + end) / 2 - tag.boundingRect().center() - QPointF(0, 12))
        self.setSceneRect(self.scene().itemsBoundingRect().adjusted(-20, -20, 20, 20))
        self.auto_fit = True
        self.sync = window._zoom_bar(shell.zoom, (1, 800), 100, self.zoom, self.fit)

    def fit(self):
        self.auto_fit = True
        self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)
        self.sync(round(self.transform().m11() * 100))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.auto_fit:
            self.fit()

    def zoom(self, percent):
        self.auto_fit = False
        self.resetTransform()
        self.scale(percent / 100, percent / 100)


def show_canvas(window, path):
    window.show_message("Loading Canvas…")

    def frame(data):
        try:
            doc = json.loads(data)
            nodes, edges = doc["nodes"], doc["edges"]
            if not isinstance(nodes, dict) or not 0 < len(nodes) <= 256 or len(edges) > 512:
                return
            window._clear_widgets()
            shell = window._make_shell(window._file_icon(path), ("Canvas", "Source"))
            board = Board(window, shell, nodes, edges)
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError, IndexError):
            return
        shell.set_body(board)
        shell.bar.set_stats([("Nodes", len(nodes)), ("Connections", len(edges))])
        shell.mode_changed.connect(lambda m: window._set_mode(path, m))
        shell.inspector.section("Contents")
        shell.inspector.items(
            [
                (
                    None,
                    node["label"].split("\n")[0],
                    node["kind"].title(),
                    lambda item=node: board.centerOn(QRectF(*item["box"]).center()),
                )
                for node in list(nodes.values())[:80]
            ]
        )
        window._path_actions(shell.inspector, path)

    def done(ok, error):
        if not window._shell or not isinstance(window._shell.body(), Board):
            window.show_text(path)

    window.render_request.start(path, {"op": "canvas"}, frame, done)


def _graph(window, shell, title, notes):
    nodes = {"note": {"label": title, "kind": "file", "box": [0, 0, 153, 56], "color": "5"}}
    edges = []
    for key, side in (("backlinks", -1), ("links", 1)):
        labels = notes[key][:32]
        for i, label in enumerate(labels):
            name = key + str(i)
            y = 85 * (i - (len(labels) - 1) / 2)
            nodes[name] = {
                "label": label,
                "kind": "file",
                "box": [side * 212, y, 153, 56],
                "color": "4" if side < 0 else "6",
            }
            edges.append([name, "note", ""] if side < 0 else ["note", name, ""])
    return Board(window, shell, nodes, edges)


def show_note(window, path, view, doc, jump):
    note, toc, stats = doc["notes"], doc["toc"], doc["stats"]
    modes = ["Formatted", "Source"]
    if toc:
        modes.append("Outline")
    if note["links"] or note["backlinks"]:
        modes.append("Graph")
    shell = window._make_shell(window._file_icon(path), modes)
    stack = QStackedWidget()
    stack.addWidget(view)
    shell.set_body(stack)
    words = stats["words"]
    done, total = note["tasks"]
    diagram = Path(path).suffix.lower() in (".mmd", ".mermaid")
    if diagram:
        shell.bar.set_stats(
            [("Format", "Mermaid"), ("Lines", stats["lines"]), ("Encoding", stats["encoding"])]
        )
    else:
        shell.bar.set_stats(
            [
                ("Format", "Markdown"), ("Words", f"{words:,}"),
                ("Reading Time", f"{max(1, round(words / 230))} min"),
                ("Tasks", f"{done}/{total}" if total else None),
            ]
        )
    insp = shell.inspector
    insp.section("Document")
    if diagram:
        insp.kv(
            "Renderer", "Beautiful Mermaid" if "data:image/svg+xml;base64," in doc["html"] else "Source"
        )
    else:
        insp.kv("Format", "Markdown")
        insp.kv("Headings", len(toc))
        insp.kv("Words", f"{words:,}")
        insp.kv("Lines", stats["lines"])
        insp.kv("Encoding", stats["encoding"])
        if stats["images"]:
            insp.kv("Images", stats["images"])
        if stats["links"]:
            insp.kv("Links", stats["links"])
    if not diagram and stats["code_blocks"]:
        insp.kv("Code Blocks", stats["code_blocks"])
    if total:
        insp.kv("Tasks", f"{done} of {total}")
    if note["tags"]:
        insp.kv("Tags", "  ".join("#" + tag for tag in note["tags"]))
    fields = {k: v for k, v in note["properties"].items() if k.lower() != "tags"}
    if fields:
        insp.section("Properties")
        for key, value in fields.items():
            insp.kv(html.escape(key.replace("_", " ").title()[:20]), value)

    def navigate(slug):
        shell.activate_mode("Formatted")
        jump(slug)

    if toc:
        tree = QTreeWidget()
        tree.setHeaderHidden(True)
        tree.setIndentation(18)
        current = {}
        for entry in toc:
            depth = entry["level"]
            item = QTreeWidgetItem(current.get(depth - 1, tree), [entry["title"]])
            item.setData(0, Qt.UserRole, entry["id"])
            current[depth] = item
            current = {d: row for d, row in current.items() if d <= depth}
        tree.expandAll()
        tree.itemActivated.connect(lambda item, col: navigate(item.data(0, Qt.UserRole)))
        tree.itemClicked.connect(lambda item, col: navigate(item.data(0, Qt.UserRole)))
        stack.addWidget(tree)
        insp.section("Outline", str(len(toc)))
        insp.symbols(
            [
                ("§", entry["title"], "", entry["level"], lambda slug=entry["id"]: navigate(slug))
                for entry in toc[:40]
            ]
        )

    def open_note(target):
        from qv.documents.notes import filename

        name = filename(target)
        if not name or name.startswith(".") or "/" in name or "\0" in name:
            return
        linked = Path(path).with_name(name)
        if not linked.is_symlink() and linked.is_file():
            window._open_folder_child(str(linked))
        else:
            window.notify("Note unavailable", "error")

    for group in ("links", "backlinks"):
        if note[group]:
            insp.section("Linked Notes" if group == "links" else "Backlinks", str(len(note[group])))
            insp.items(
                [(None, title, "", lambda target=title: open_note(target)) for title in note[group][:32]]
            )
    window._path_actions(insp, path)
    graph = None

    def switch(mode):
        nonlocal graph
        if mode == "Source":
            window._set_mode(path, mode)
            return
        if mode == "Graph" and graph is None:
            graph = _graph(window, shell, Path(path).stem, note)
            stack.addWidget(graph)
        shell.zoom.setVisible(mode == "Graph")
        stack.setCurrentWidget(graph if mode == "Graph" else tree if mode == "Outline" else view)

    shell.mode_changed.connect(switch)
    avail = window.screen_avail()
    window.set_panel_size(max(920, int(avail.width() * 0.58)), int(avail.height() * 0.85))
