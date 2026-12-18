import base64
from contextlib import closing
import importlib.util
import io
from pathlib import Path
import tempfile
import shutil
import sqlite3
import unittest
import zipfile
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.

from qv.app import window as q
from qv.documents import extra_formats as extra
from tests.support.qt import app  # noqa: F401 - Initialize QApplication.


class Readers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def read(self, name, **opts):
        with (self.root / name).open("rb") as f:
            self.assertTrue(extra.detect(name, ""))
            return extra.decode(f.fileno(), dict(name=name, **opts))

    @unittest.skipUnless(shutil.which("dot"), "Graphviz")
    def test_graph(self):
        sample = self.root / "test.gv"
        sample.write_text("digraph G { Alpha -> Beta }")
        doc = self.read(sample.name)
        self.assertIn("Alpha", doc["source"])
        self.assertTrue(base64.b64decode(doc["image_b64"]).startswith(b"\x89PNG"))
        w = q.QuickView()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.dismiss)
        w.current_path = str(sample)
        w.current_kind = "extra"
        shell = w._make_shell(w._file_icon(str(sample)))
        extra._present(w, str(sample), shell, doc, {})
        self.assertGreaterEqual(shell.body().count(), 2)

    @unittest.skipUnless(importlib.util.find_spec("duckdb"), "DuckDB")
    def test_parquet(self):
        import duckdb

        path = self.root / "data.parquet"
        with duckdb.connect() as conn:
            conn.execute(f"copy (select 42 as answer) to '{path}' (format parquet)")
        doc = self.read(path.name)
        self.assertEqual(doc["headers"], ["answer"])
        self.assertEqual(doc["rows"], [["42"]])

    def test_schema(self):
        path = self.root / "data.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.executescript(
                "create table root (id int primary key); create table child(id int references root(id)); create index child_idx on child(id);"
            )
        doc = self.read(path.name, table="child")
        self.assertIn("child_idx", str(doc["schema"]))
        self.assertIn("root", str(doc["schema"]))

    def test_comic(self):
        from PIL import Image

        with zipfile.ZipFile(self.root / "demo.cbz", "w") as z:
            for i, colour in enumerate(("red", "green")):
                buf = io.BytesIO()
                Image.new("RGB", (60, 70), colour).save(buf, "PNG")
                z.writestr(f"page{10 if i == 0 else 2}.png", buf.getvalue())
            z.writestr("sample.txt", "text")
        first = self.read("demo.cbz")
        self.assertEqual(first["pages"], 2)
        self.assertIn("page2.png", str(first["rows"]))
        self.assertNotEqual(
            first["image_b64"], self.read("demo.cbz", page=1)["image_b64"]
        )


if __name__ == "__main__":
    unittest.main()
