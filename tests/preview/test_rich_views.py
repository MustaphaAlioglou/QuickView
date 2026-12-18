# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.

"""What the jail hands the rich views: JSON trees, CSV columns, text facts,
and folder thumbnails that stay inside their folder."""

import io
import os
import sys
from pathlib import Path
import tempfile
import unittest

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

_app = QApplication.instance() or QApplication([sys.argv[0]])

from qv.rendering import renderers  # noqa: E402


def fd_of(data: bytes) -> int:
    fh = tempfile.TemporaryFile()
    fh.write(data)
    fh.flush()
    fd = os.dup(fh.fileno())
    fh.close()
    return fd


class JsonTree(unittest.TestCase):
    def tree(self, data: bytes, **kw) -> dict:
        fd = fd_of(data)
        try:
            return renderers.json_tree(fd, **kw)
        finally:
            os.close(fd)

    def test_apple_metadata(self):
        import plistlib
        for fmt in (plistlib.FMT_XML, plistlib.FMT_BINARY):
            for ext in ("entitlements", "stringsdict", "plist"):
                data = plistlib.dumps({"DisplayName": "Demo"}, fmt=fmt)
                doc = self.tree(data, name="Info." + ext)
                self.assertIn("Demo", str(doc["tree"]))

    def test_model_headers_and_array_samples(self):
        import io
        import struct
        import zipfile
        header = b"{'descr':'<i4','fortran_order':False,'shape':(2,)}\n"
        npy = b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header)) + header + struct.pack("<ii", 42, 11)
        npz = io.BytesIO()
        with zipfile.ZipFile(npz, "w") as archive:
            archive.writestr("scores.npy", npy)
        safe = b'{"weight":{"shape":[2],"dtype":"F32","data_offsets":[0,8]}}'
        for ext, data, expected in (
            ("npy", npy, "42"),
            ("npz", npz.getvalue(), "scores.npy"),
            ("safetensors", struct.pack("<Q", len(safe)) + safe + bytes(8), "weight"),
            ("gguf", struct.pack("<4sIQQ", b"GGUF", 3, 77, 0), "77"),
        ):
            with self.subTest(ext=ext):
                doc = self.tree(data, name="model." + ext)
                self.assertIn(expected, str(doc["tree"]))
                self.assertEqual(doc["format"], ext.upper())

    def test_gguf_metadata_stops_before_token_arrays(self):
        import struct
        data = (struct.pack("<4sIQQ", b"GGUF", 3, 77, 2) +
                struct.pack("<Q12sIQ4s", 12, b"general.name", 8, 4, b"Demo") +
                struct.pack("<Q6sI", 6, b"tokens", 9))
        self.assertIn("Demo", str(self.tree(data, name="test.gguf")["tree"]))

    def test_binary_previews_reject_bogus_header_sizes(self):
        with self.assertRaises(ValueError):
            self.tree(b"\xff" * 8, name="bad.safetensors")

    def test_counts_cover_the_whole_document(self):
        doc = self.tree(b'{"a": 1, "b": [true, null, "x"], "c": {"d": 1.5}}')
        self.assertTrue(doc["valid"])
        self.assertEqual(doc["nodes"], 8)
        self.assertEqual(doc["depth"], 2)
        self.assertEqual(doc["top"], 3)
        self.assertEqual(doc["by_type"]["number"], 2)

    def test_children_keep_document_order(self):
        root = self.tree(b'{"z": 1, "a": 2, "m": 3}')["tree"]
        self.assertEqual([child[1] for child in root[4]], ["z", "a", "m"])

    def test_the_tree_stops_at_the_cap_but_the_counts_do_not(self):
        doc = self.tree(b"[" + b",".join(b"1" for _ in range(50)) + b"]",
                        max_nodes=10)
        self.assertTrue(doc["truncated"])
        self.assertEqual(len(doc["tree"][4]), 10)
        self.assertEqual(doc["nodes"], 51)

    def test_invalid_json_says_where(self):
        doc = self.tree(b'{"a": 1,\n "b": }')
        self.assertFalse(doc["valid"])
        self.assertEqual(doc["line"], 2)


class Delimited(unittest.TestCase):
    def table(self, text: str, name: str = "t.csv") -> dict:
        fd = fd_of(text.encode())
        try:
            return renderers.delimited_table(fd, name)
        finally:
            os.close(fd)

    def test_a_tsv_with_a_header(self):
        doc = self.table("date\tplace\ttemp\n2026-09-01\tA\t11.5\n"
                         "2026-09-02\tB\t17.4\n2026-09-03\tA\t12\n", "w.tsv")
        self.assertEqual(doc["delimiter"], "Tab")
        self.assertTrue(doc["header"])
        self.assertEqual(doc["names"], ["date", "place", "temp"])
        self.assertEqual(doc["row_count"], 3)
        date, place, temp = doc["columns"]
        self.assertEqual(date["type"], "Date")
        self.assertEqual(place["type"], "Text")
        self.assertEqual(place["unique"], 2)
        self.assertEqual(temp["type"], "Decimal")
        self.assertEqual((temp["min"], temp["max"]), (11.5, 17.4))
        self.assertEqual(sum(temp["hist"]), 3)

    def test_the_delimiter_is_sniffed(self):
        doc = self.table("a;b\n1;2\n3;4\n")
        self.assertEqual(doc["delimiter"], "Semicolon")
        self.assertEqual(doc["columns"][0]["type"], "Integer")


class TextFacts(unittest.TestCase):
    def facts(self, data: bytes, name: str = "a.py") -> dict:
        return renderers.highlight_text(io.BytesIO(data), name, 1 << 20,
                                        "native")

    def test_line_endings_and_indentation(self):
        stats = self.facts(b"def f():\r\n    return 1\r\n")["stats"]
        self.assertEqual(stats["endings"], "CRLF")
        self.assertEqual(stats["indent"], "4 spaces")
        self.assertEqual(stats["lines"], 2)

    def test_the_outline_lists_definitions_and_one_imports_row(self):
        out = self.facts(b"import os\nimport sys\n\nclass A:\n"
                         b"    def f(self):\n        pass\n")
        kinds = [(kind, name) for kind, name, _line, _indent in out["outline"]]
        self.assertEqual(kinds[0], ("I", "Imports · 2"))
        self.assertIn(("C", "A"), kinds)
        self.assertIn(("f", "f"), kinds)

    def test_comment_only_lines_are_counted(self):
        stats = self.facts(b"# one\nx = 1  # trailing\n# two\n")["stats"]
        self.assertEqual(stats["comment_lines"], 2)


class FolderThumbs(unittest.TestCase):
    def test_thumbnails_stay_inside_the_folder(self):
        with tempfile.TemporaryDirectory() as outside, \
                tempfile.TemporaryDirectory() as folder:
            img = QImage(40, 30, QImage.Format.Format_RGB32)
            img.fill(QColor("#336699"))
            img.save(os.path.join(folder, "ok.png"))
            img.save(os.path.join(outside, "secret.png"))
            os.symlink(os.path.join(outside, "secret.png"),
                       os.path.join(folder, "link.png"))
            fd = os.open(folder, os.O_RDONLY)
            try:
                got = list(renderers.folder_thumbs(
                    fd, ["ok.png", "link.png", "../x.png",
                         os.path.join(outside, "secret.png")], 64))
            finally:
                os.close(fd)
        self.assertIsNotNone(got[0])
        self.assertEqual(got[1:], [None, None, None])


class ImageMeta(unittest.TestCase):
    def test_dimensions_and_alpha_are_read(self):
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as fh:
            path = fh.name
        try:
            img = QImage(64, 48, QImage.Format.Format_RGBA8888)
            img.fill(QColor(10, 20, 30, 128))
            img.save(path)
            fd = os.open(path, os.O_RDONLY)
            try:
                meta = renderers.image_metadata(fd, "shot.png")
            finally:
                os.close(fd)
        finally:
            os.unlink(path)
        self.assertEqual((meta["width"], meta["height"]), (64, 48))
        self.assertEqual(meta["format"], "PNG")
        self.assertTrue(meta["alpha"])


class MarkdownHtml(unittest.TestCase):
    def render_md(self, text: str) -> dict:
        fd = fd_of(text.encode("utf-8"))
        try:
            return renderers.markdown_html(fd, "doc.md", "dark", "native")
        finally:
            os.close(fd)

    def test_code_blocks_get_copy_link_and_highlighting(self):
        out = self.render_md("# Top\n\n```python\ndef hi():\n    return 1\n```\n")
        self.assertIn("quickview-copy:", out["html"])
        self.assertIn("code-lang", out["html"])
        self.assertEqual([t["id"] for t in out["toc"]], ["top"])

    def test_copy_preserves_literal_handlers_but_live_html_loses_them(self):
        import base64
        code = '<button onclick="save()">Save</button>'
        html = self.render_md(f'```html\n{code}\n```\n\n<img alt="a > b" onerror="oops()">')["html"]
        self.assertIn("quickview-copy:" + base64.urlsafe_b64encode(code.encode()).decode(), html)
        self.assertNotIn("oops()", html)

    def test_alerts_tables_tasks_and_script_stripping(self):
        out = self.render_md(
            "> [!IMPORTANT]\n> Keep this.\n\n"
            "- [x] Done\n- [ ] Todo\n\n"
            "| a | b |\n|---|---|\n| 1 | 2 |\n\n"
            "<script>alert(1)</script>\n"
        )
        self.assertIn("alert-important", out["html"])
        self.assertIn('type="checkbox" checked', out["html"])
        self.assertIn("<table>", out["html"])
        self.assertNotIn("<script>", out["html"])


if __name__ == "__main__":
    unittest.main()
