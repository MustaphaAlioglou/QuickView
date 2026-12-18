"""An explicitly authorised, read-only language server for one code preview."""

import html
import json
import os
import re
from pathlib import Path

from PySide6.QtCore import QEvent, QProcess, QTimer
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QMessageBox, QTextEdit, QToolTip

from qv.documents.project_view import root_for

_SERVERS = {
    ".py": ("python", "pylsp"),
    ".go": ("go", "gopls"),
    ".rs": ("rust", "rust-analyzer"),
    ".c": ("c", "clangd"),
    ".cpp": ("cpp", "clangd"),
    ".cc": ("cpp", "clangd"),
    ".h": ("c", "clangd"),
    ".hpp": ("cpp", "clangd"),
}
_TOKENS = [
    "class",
    "type",
    "function",
    "method",
    "variable",
    "parameter",
    "property",
    "enum",
]
_LIMIT = 2 << 20


def permitted(root, values):
    trusted = values.get("trusted_projects", "")
    if not trusted:
        return True
    return root is not None and str(root) in {item.strip() for item in trusted.split(",")}


def command(path, root=None):
    from qv.app import window as q

    if not permitted(root, q.SETTINGS):
        return None
    server = _SERVERS.get(path.suffix.lower())
    bwrap = q.find_bwrap()
    if not server or not bwrap or path.is_symlink() or not path.is_file():
        return None
    source, mount = (root, "/work") if root else (path, "/work/" + path.name)
    return q.sandbox_flags(bwrap) + [
        "--ro-bind",
        str(source),
        mount,
        "--chdir",
        "/work",
        "--setenv",
        "PATH",
        "/usr/bin",
        "--",
        "/usr/bin/" + server[1],
    ]


def start(window):
    from qv.app import window as q

    path = Path(window.current_path)
    edit = window._code_view
    if getattr(edit, "server", None):
        edit.server.stop()
        return
    if q.SETTINGS["privacy_mode"] == "on" or not edit or edit.truncated:
        return
    root = root_for(path)
    if not permitted(root, q.SETTINGS):
        window.notify("This repository is outside Trusted Projects in File Rules.", "error")
        return
    cmd = command(path, root)
    if not cmd or not os.access(cmd[-1], os.X_OK):
        program = _SERVERS.get(path.suffix.lower())
        if program:
            window.notify(
                f"Requires /usr/bin/{program[1]}, bubblewrap and a regular file.",
                "error",
            )
        return
    answer = QMessageBox.question(
        window,
        "Trust This Project?",
        f"Start {cmd[-1]} with read access to {html.escape(str(root or path))}? "
        "Language servers can run project tools. Allow only for a trusted project. "
        "The server stops when you leave this preview.",
        QMessageBox.Yes | QMessageBox.Cancel,
        QMessageBox.Cancel,
    )
    if (
        answer == QMessageBox.Yes
        and window._code_view is edit
        and q.SETTINGS["privacy_mode"] != "on"
    ):
        edit.server = Session(edit, path, cmd, root)
        edit.server.errorOccurred.connect(
            lambda *_: (
                window.notify("Language server stopped.", "error")
                if window._code_view is edit and edit.server
                else None
            )
        )


class Session(QProcess):
    def __init__(self, edit, path, cmd, root=None):
        super().__init__(edit)
        self.edit = edit
        self.language = _SERVERS[path.suffix.lower()][0]
        member = path.relative_to(root or path.parent)
        self.uri = (Path("/work") / member).as_uri()
        self.pending = bytearray()
        self.legend = []
        self.hover_id = 2
        self.can_hover = False
        self.setStandardErrorFile(self.nullDevice())
        self.readyReadStandardOutput.connect(self.receive)
        self.started.connect(self.initialize)
        self.start(cmd[0], cmd[1:])
        self.timeout = QTimer(self, singleShot=True, interval=15000)
        self.timeout.timeout.connect(self.stop)
        self.timeout.start()

    def stop(self):
        self.edit.server = None
        self.timeout.stop()
        self.edit.viewport().removeEventFilter(self)
        self.kill()
        self.edit.diagnostics = []
        self.edit.semantic = []
        self.edit._mark_line()

    def send(self, **request):
        data = json.dumps({"jsonrpc": "2.0", **request}).encode()
        self.write(f"Content-Length: {len(data)}\r\n\r\n".encode() + data)

    def initialize(self):
        self.send(
            id=1,
            method="initialize",
            params={
                "processId": None,
                "rootUri": "file:///work",
                "capabilities": {
                    "textDocument": {
                        "hover": {"contentFormat": ["plaintext"]},
                        "semanticTokens": {
                            "requests": {"full": True},
                            "formats": ["relative"],
                            "tokenTypes": _TOKENS,
                            "tokenModifiers": [],
                        },
                    }
                },
            },
        )

    def receive(self):
        if self.bytesAvailable() > 2 * _LIMIT:
            self.stop()
            return
        self.pending.extend(bytes(self.readAllStandardOutput()))
        try:
            while b"\r\n\r\n" in self.pending:
                header, _, body = self.pending.partition(b"\r\n\r\n")
                match = re.search(rb"(?im)^Content-Length: *(\d+)\r?$", header)
                if len(header) > 4096 or not match or not 0 < (length := int(match[1])) <= _LIMIT:
                    raise ValueError("Invalid LSP message")
                if len(body) < length:
                    return
                self.pending = body[length:]
                self.reply(json.loads(body[:length]))
            if len(self.pending) > 4096:
                self.stop()
        except (
            TypeError,
            KeyError,
            AttributeError,
            IndexError,
            ValueError,
            OverflowError,
            RecursionError,
        ):
            self.stop()

    def reply(self, message):
        request = message.get("id")
        result = message.get("result") or {}
        if "method" in message and request is not None:
            self.send(id=request, error={"code": -32601, "message": "Unsupported request"})
        elif message.get("method") == "textDocument/publishDiagnostics":
            data = message["params"]
            if data["uri"] == self.uri:
                self.edit.diagnostics = self.diagnostic_ranges(data["diagnostics"][:200])
                self.edit._mark_line()
        elif request == 1:
            self.timeout.stop()
            capabilities = result["capabilities"]
            self.send(method="initialized", params={})
            self.send(
                method="textDocument/didOpen",
                params={
                    "textDocument": {
                        "uri": self.uri,
                        "languageId": self.language,
                        "version": 1,
                        "text": self.edit.toPlainText(),
                    }
                },
            )
            self.can_hover = capabilities.get("hoverProvider") not in (None, False)
            self.edit.viewport().installEventFilter(self)
            provider = capabilities.get("semanticTokensProvider") or {}
            if provider.get("full") not in (None, False):
                self.legend = provider["legend"]["tokenTypes"]
                self.send(
                    id=2,
                    method="textDocument/semanticTokens/full",
                    params={"textDocument": {"uri": self.uri}},
                )
        elif request == 2:
            self.edit.semantic = self.semantic_ranges(result.get("data", []))
            self.edit._mark_line()
        elif request == self.hover_id and request > 2:
            content = result.get("contents") or ""
            items = content if isinstance(content, list) else [content]
            text = "\n".join(i if isinstance(i, str) else i["value"] for i in items)[:1500]
            if text:
                QToolTip.showText(self.point, "<pre>" + html.escape(text) + "</pre>", self.edit)

    def selection(self, line, start, length):
        block = self.edit.document().findBlockByNumber(line)
        if not block.isValid() or not 0 <= start < start + length <= block.length() - 1:
            return None
        item = QTextEdit.ExtraSelection()
        item.cursor = QTextCursor(block)
        item.cursor.setPosition(block.position() + start)
        item.cursor.setPosition(block.position() + start + length, QTextCursor.KeepAnchor)
        return item

    def diagnostic_ranges(self, rows):
        items = []
        for row in rows:
            first, last = row["range"]["start"], row["range"]["end"]
            length = last["character"] - first["character"] if first["line"] == last["line"] else 1
            # Pyflakes includes the newline, which is not part of the Qt text block.
            line = self.edit.document().findBlockByNumber(first["line"])
            length = min(max(1, length), line.length() - 1 - first["character"])
            if item := self.selection(first["line"], first["character"], length):
                item.format.setUnderlineStyle(QTextCharFormat.WaveUnderline)
                item.format.setUnderlineColor(
                    QColor("#f35d68" if row.get("severity") == 1 else "#d69936")
                )
                item.format.setToolTip(html.escape(row["message"][:900]))
                items.append(item)
        return items

    def semantic_ranges(self, data):
        items = []
        line = column = 0
        for i in range(0, min(25000, len(data)), 5):
            delta, offset, length, token, _ = data[i : i + 5]
            line += delta
            column = offset if delta else column + offset
            kind = self.legend[token]
            if kind not in _TOKENS:
                continue
            if item := self.selection(line, column, length):
                if kind in ("function", "method"):
                    item.format.setFontWeight(QFont.Bold)
                elif kind in ("class", "type", "enum"):
                    item.format.setForeground(QColor(self.edit.theme["accent"]))
                else:
                    item.format.setFontItalic(True)
                items.append(item)
        return items

    def eventFilter(self, obj, event):
        if event.type() == QEvent.ToolTip:
            self.hover(self.edit.cursorForPosition(event.pos()), event.globalPos())
            return True
        return super().eventFilter(obj, event)

    def hover(self, cursor, point):
        for item in self.edit.diagnostics:
            if item.cursor.selectionStart() <= cursor.position() < item.cursor.selectionEnd():
                QToolTip.showText(point, item.format.toolTip(), self.edit)
                return
        if not self.can_hover:
            return
        self.hover_id += 1
        self.point = point
        self.send(
            id=self.hover_id,
            method="textDocument/hover",
            params={
                "textDocument": {"uri": self.uri},
                "position": {
                    "line": cursor.blockNumber(),
                    "character": cursor.positionInBlock(),
                },
            },
        )
