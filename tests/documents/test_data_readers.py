"""Exercise the data reader contracts exposed to the preview window."""

import importlib.util
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from qv.documents import extra_formats
from qv.rendering import renderers
from tests.support.qt import app  # noqa: F401


class DataReaders(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def read(self, name, data=None, **options):
        path = self.root / name
        if data is not None:
            path.write_bytes(data.encode() if isinstance(data, str) else data)
        with path.open("rb") as f:
            return extra_formats.decode(f.fileno(), {"name": name, **options})

    def tree(self, name, data):
        path = self.root / name
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        with path.open("rb") as f:
            return renderers.json_tree(f.fileno(), name=name)

    def check_pages(self, name):
        first = self.read(name)
        self.assertTrue(first["has_next"])
        self.assertEqual(len(first["rows"]), 100)
        last = self.read(name, page=1)
        self.assertFalse(last["has_next"])
        self.assertEqual(last["rows"], [["100"]])

    def test_sqlite_pages(self):
        with sqlite3.connect(self.root / "test.db") as db:
            db.execute("CREATE TABLE t(id INTEGER PRIMARY KEY)")
            db.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(101)])
        db.close()
        self.check_pages("test.db")

    @unittest.skipUnless(importlib.util.find_spec("duckdb"), "DuckDB unavailable")
    def test_parquet_pages(self):
        import duckdb

        with duckdb.connect() as db:
            db.execute(
                "COPY (SELECT * FROM range(101)) TO ? (FORMAT parquet)",
                [str(self.root / "test.parquet")],
            )
        self.check_pages("test.parquet")

    def test_structured_configs(self):
        manifest = self.tree("deployment.yaml", "kind: Pod\n---\nkind: Deployment\n")
        self.assertTrue(manifest["valid"])
        self.assertEqual(manifest["documents"], 2)
        self.assertIn("Deployment", str(manifest["tree"]))
        self.assertFalse(self.tree("a.yml", "a: &x [1]\nb: *x")["valid"])
        self.assertFalse(self.tree("a.yml", "x: !!python/name:sys.exit")["valid"])
        markup = self.tree(
            "data.xml", '<test n="2"><step>First</step><step>Last</step></test>'
        )
        self.assertTrue(markup["valid"])
        self.assertIn("@n", str(markup["tree"]))
        self.assertIn("Last", str(markup["tree"]))
        self.assertFalse(self.tree("data.xml", "<!DOCTYPE root><root/>")["valid"])
        self.assertEqual(self.tree("data.xml", "<test>\n</err>")["line"], 2)

    def test_quarto_callouts_and_code(self):
        path = self.root / "note.qmd"
        path.write_text(
            "Subject\n:   Definition\n\n!!! tip\n    Read it\n\n```{python}\nprint(42)\n```"
        )
        with path.open("rb") as source:
            html = renderers.markdown_html(source.fileno(), path.name)["html"]
        self.assertIn("<dd>Definition</dd>", html)
        self.assertIn('class="admonition tip"', html)
        self.assertIn('class="code-lang">python', html)
        self.assertIn("Wrap Lines", html)

    def test_har_request_summary_and_catalog_coverage(self):
        entry = {
            "request": {
                "url": "https://x:private@service.local/data?q=private",
                "method": "GET",
                "headers": [{"name": "Cookie", "value": "private"}],
            },
            "response": {"status": 200, "bodySize": 42},
            "timings": {"connect": 2, "wait": 5, "ssl": -1},
            "time": 12,
            "startedDateTime": "2026-01-01T00:00:00Z",
        }
        rows = self.tree("net.har", json.dumps({"log": {"entries": [entry, entry]}}))[
            "waterfall"
        ]
        self.assertIn("Wait 5 ms", rows[0][5])
        self.assertIn("84 B", rows[0][5])
        self.assertNotIn("private", str(rows))
        catalog = {
            "sourceLanguage": "en",
            "strings": {
                "city": {
                    "localizations": {"de": {"stringUnit": {"state": "translated"}}}
                },
                "name": {},
            },
        }
        matrix = self.tree("app.xcstrings", json.dumps(catalog))["translations"]
        self.assertEqual(matrix["rows"], [["city", "Translated"], ["name", "Missing"]])
        self.assertIn("1/2", matrix["headers"][1])

    def test_notebook_saved_figures_and_execution_order(self):
        import base64
        import io

        from PIL import Image

        from qv.preview.extra_widgets import notebook

        for ext in ("PNG", "JPEG"):
            output = io.BytesIO()
            Image.new("RGB", (7, 5), "orange").save(output, ext)
            data = {
                "image/" + ext.lower(): base64.b64encode(output.getvalue()).decode(),
                "text/html": "<script>network()</script>",
            }
            doc = self.read(
                "demo.ipynb",
                json.dumps(
                    {
                        "cells": [
                            {
                                "cell_type": "code",
                                "execution_count": 42,
                                "outputs": [{"data": data}],
                            }
                        ]
                    }
                ),
            )
            self.assertNotIn("network()", str(doc))
            self.assertEqual(doc["figures"][0][:3], [1, 7, 5])
            view = notebook(doc["cells"], doc["figures"], doc["executions"])
            self.assertIn("[42]", view.toPlainText())
            self.assertIn("\ufffc", view.toPlainText())
            view.deleteLater()

    def test_filtered_table_copy(self):
        from PySide6.QtWidgets import QTableWidget, QTableWidgetItem

        from qv.preview import file_tools

        self.assertEqual(renderers.table_delimiter("sample.ssv", "x,y\na,b"), ";")
        table = QTableWidget(2, 2)
        self.addCleanup(table.deleteLater)
        table.setHorizontalHeaderLabels(["A", "B"])
        for i, value in enumerate(["x,y", "a|b", "hidden", "hidden"]):
            table.setItem(i // 2, i % 2, QTableWidgetItem(value))
        table.setRowHidden(1, True)
        self.assertEqual(
            file_tools.table_text(table, "CSV").splitlines(), ["A,B", '"x,y",a|b']
        )
        self.assertIn(r"a\|b", file_tools.table_text(table, "Markdown"))
        self.assertEqual(json.loads(file_tools.table_text(table, "JSON", 1)), ["a|b"])

    def test_environment_masks_without_expanding_variables(self):
        name = ".env.production"
        data = "export KEY=hidden\nOTHER=$(date)\nSECRET='line\nline3'\n"
        masked = self.read(name, data)
        self.assertNotIn("hidden", str(masked))
        self.assertNotIn("line3", str(masked))
        shown = self.read(name, data, reveal=1)
        self.assertEqual(shown["rows"][1][1], "$(date)")
        self.assertNotIn("hidden", str(shown))

    def test_lockfiles_show_versions_and_redact_sources(self):
        cargo = self.read(
            "Cargo.lock",
            '[[package]]\nname="demo"\nversion="1.2"\nsource="git+https://token@git.test/id"',
        )
        self.assertEqual(cargo["rows"][0][:2], ["demo", "1.2"])
        self.assertNotIn("token", str(cargo["rows"]))
        npm = self.read(
            "package-lock.json",
            '{"packages":{"":{"dependencies":{"demo":"*"}},"node_modules/demo":{"version":"1.4"}}}',
        )
        self.assertIn("Direct", npm["rows"][0])
        self.assertEqual(
            self.read("go.sum", "test.org/c v1.5 h1:xyz")["rows"][0][1], "v1.5"
        )
        self.assertEqual(
            self.read("yarn.lock", 'demo@^1.2:\n  version "1.2.1"')["rows"][0][1],
            "1.2.1",
        )

    @unittest.skipUnless(importlib.util.find_spec("bencode2"), "bencode2 unavailable")
    def test_torrent_paths_and_tracker_privacy(self):
        import bencode2

        payload = {
            b"announce": b"https://token@tracker.test/private",
            b"info": {
                b"name": b"project",
                b"files": [{b"path": [b"sub", b"day.png"], b"length": 9}],
                b"piece length": 16384,
            },
        }
        doc = self.read("movie.torrent", bencode2.bencode(payload))
        self.assertEqual(doc["rows"], [["project/sub/day.png", "9"]])
        self.assertIn("tracker.test", str(doc))
        self.assertNotIn("private", str(doc))
        self.assertNotIn("token", str(doc))

    @unittest.skipUnless(
        importlib.util.find_spec("bibtexparser"), "bibtexparser unavailable"
    )
    def test_bibliography(self):
        doc = self.read(
            "article.bib",
            "@article{key,author={Jean},title={Your <script>},year={1986}}",
        )
        self.assertIn("Jean", doc["html"])
        self.assertIn("key", doc["html"])
        self.assertNotIn("<script>", doc["html"])
        self.assertTrue(doc["source"].startswith("@article"))

    def test_web_archive_ignores_scripts_and_remote_content(self):
        from email.message import EmailMessage

        page = EmailMessage()
        page.set_content(
            '<h1>Book</h1><script>something()</script><img src="https://example.org/tracker.png">',
            subtype="html",
        )
        doc = self.read("book.mhtml", page.as_bytes())
        self.assertIn("Book", doc["html"])
        self.assertNotIn("something", doc["html"])
        self.assertNotIn("tracker", doc["html"])
        self.assertEqual(doc["rows"][0][0], "text/html")

    def test_torrent_tree_and_artwork_size_guards(self):
        from PySide6.QtWidgets import QTreeWidget

        from qv.preview.extra_widgets import body, document_view

        doc = {
            "kind": "Torrent",
            "headers": ["File", "Bytes"],
            "rows": [["Book/Cover.png", "20"], ["Book/a.txt", "4"]],
        }
        tree = body(None, None, doc, {}, None)
        self.addCleanup(tree.deleteLater)
        self.assertIsInstance(tree, QTreeWidget)
        self.assertEqual(tree.topLevelItem(0).childCount(), 2)
        self.assertEqual(tree.topLevelItem(0).text(1), "24")
        with self.assertRaises(ValueError):
            document_view(
                None,
                None,
                {
                    "kind": "Web Archive",
                    "html": "<p>ok</p>",
                    "images": [[8192, 8192, "A"]],
                },
                {},
                None,
            )

    def test_model_shape_and_payload_warnings(self):
        import struct

        safe = b'{"weight":{"shape":[2,3],"dtype":"F32","data_offsets":[0,24]}}'
        safe = struct.pack("<Q", len(safe)) + safe
        gguf = struct.pack("<4sIQQ", b"GGUF", 3, 1, 0) + struct.pack(
            "<Q1sIQQIQ", 1, b"w", 2, 2, 3, 0, 0
        )
        gguf = gguf.ljust(96, b"\0")
        for name, prefix in (("x.gguf", gguf), ("x.safetensors", safe)):
            root = self.tree(name, prefix + bytes(24))["tree"]
            fields = {child[1]: child[2] for child in root[4]}
            self.assertEqual(fields["Parameters"], 6)
            self.assertIn("F32", str(root))
            self.assertNotIn("Warning", fields)
            self.assertIn("Warning", str(self.tree(name, prefix + bytes(1))["tree"]))

    @unittest.skipUnless(importlib.util.find_spec("bencode2"), "bencode2 unavailable")
    def test_torrent_v2_and_invalid_lengths(self):
        import bencode2

        entry = {b"length": 4096}
        info = {
            b"name": b"collection",
            b"meta version": 2,
            b"file tree": {b"album": {b"song": {b"": entry}}},
        }
        data = lambda: bencode2.bencode({b"info": info})
        self.assertEqual(
            self.read("album.torrent", data())["rows"], [["album/song", "4096"]]
        )
        entry[b"length"] = -1
        with self.assertRaises(ValueError):
            self.read("album.torrent", data())

    def test_config_pairs_can_still_compare_in_text_mode(self):
        from types import SimpleNamespace

        from qv.preview.comparison import kind_for

        paths = [self.root / "a.yaml", self.root / "b.yml"]
        for path in paths:
            path.write_text("x: 1")
        window = SimpleNamespace(
            selection=paths, classify=lambda _: ("json", "text/yaml")
        )
        self.assertEqual(kind_for(window), "text")

    def test_multi_document_yaml_actions(self):
        from qv.workers.action import structured

        self.assertEqual(
            json.loads(structured("kind: Pod\n---\nkind: Job", ".yaml", "Convert")),
            [{"kind": "Pod"}, {"kind": "Job"}],
        )

    def test_mdc_text_and_environment_precede_mime_types(self):
        from types import SimpleNamespace

        from PySide6.QtCore import QMimeDatabase

        from qv.app.window import QuickView

        mime = QMimeDatabase()
        fake = SimpleNamespace(
            mime_db=SimpleNamespace(
                mimeTypeForFile=lambda _: mime.mimeTypeForName("image/png"),
                mimeTypeForData=mime.mimeTypeForData,
            )
        )
        for name, content, kind in (
            (".env.eml", b"SECRET=value", "extra"),
            (".env.tar.lz4", b"SECRET=value", "extra"),
            ("rules.mdc", b"# Rules", "markdown"),
            ("photo.mdc", b"\x00\x01\x02", "image"),
        ):
            with self.subTest(name=name):
                path = self.root / name
                path.write_bytes(content)
                self.assertEqual(QuickView.classify(fake, str(path))[0], kind)

    @unittest.skipUnless(importlib.util.find_spec("polib"), "polib unavailable")
    def test_gettext_coverage(self):
        source = """msgid ""
msgstr "Language: fr\\nPlural-Forms: nplurals=2; plural=n>1;\\n"

msgid "One"
msgstr "Un"

#, fuzzy
msgid "Unknown"
msgstr "Possible"

msgid "Save"
msgstr ""

msgid "File"
msgid_plural "Files"
msgstr[0] "Fichier"
msgstr[1] ""

#~ msgid "Removed"
#~ msgstr "Ancien"
"""
        doc = self.read("fr.po", source)
        self.assertEqual(doc["headers"][1], "fr")
        self.assertEqual(
            self.read("blank.po", 'msgid "New"\nmsgstr ""\n')["headers"][1], "Status"
        )
        self.assertEqual(
            [r[1] for r in doc["rows"]],
            ["Translated", "Fuzzy", "Missing", "Incomplete"],
        )
        self.assertEqual(dict(doc["stats"])["Translated"], "1/4")
        self.assertEqual(doc["source"], source)
