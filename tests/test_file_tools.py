import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class Actions(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def run_tool(self, path, action):
        from action_worker import perform

        fd = os.open(path, os.O_RDONLY)
        try:
            return perform(fd, {"action": action, "name": path.name})
        finally:
            os.close(fd)

    def test_folder_zip_and_duplicates_ignore_symlinks(self):
        (self.root / "a").write_text("same")
        (self.root / "b").write_text("same")
        (self.root / "c").write_text("diff")
        (self.root / "link").symlink_to("/etc/passwd")
        (self.root / "empty").mkdir()
        out = self.run_tool(self.root, "Find Duplicates").decode()
        self.assertEqual(set(out.strip().splitlines()), {"a", "b"})
        with zipfile.ZipFile(io.BytesIO(self.run_tool(self.root, "Create Archive"))) as archive:
            self.assertEqual(set(archive.namelist()), {"a", "b", "c", "empty/"})
            self.assertEqual(archive.read("b"), b"same")

    def test_json_yaml_validation_and_conversions(self):
        path = self.root / "data.yaml"
        path.write_text("key: [1, 2]")
        self.assertEqual(json.loads(self.run_tool(path, "Convert")), {"key": [1, 2]})
        self.assertIn(b"key", self.run_tool(path, "Minify"))
        path = self.root / "data.json"
        path.write_text('{"list":[1, 2]}')
        self.assertEqual(self.run_tool(path, "Minify"), b'{"list":[1,2]}')
        self.assertIn(b"\n", self.run_tool(path, "Pretty Print"))
        path.write_text("{")
        with self.assertRaises(ValueError):
            self.run_tool(path, "Validate")

    def test_csv_export_and_source_untouched(self):
        path = self.root / "table.csv"
        path.write_text("name,count\nkit,02\n")
        self.assertEqual(
            json.loads(self.run_tool(path, "Export JSON")), [{"name": "kit", "count": "02"}]
        )
        self.assertEqual(path.read_text(), "name,count\nkit,02\n")
        path.write_text("x,x\na,b\n")
        with self.assertRaises(ValueError):
            self.run_tool(path, "Export JSON")

    def test_corrupt_archive_fails(self):
        path = self.root / "a.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("a", "item")
        self.assertIn(b"passed", self.run_tool(path, "Test Archive"))
        path.write_bytes(b"broken")
        with self.assertRaises(Exception):
            self.run_tool(path, "Test Archive")

    def test_export_respects_delimiter_and_no_header(self):
        path = self.root / "data.psv"
        path.write_text("1|2\n3|4\n")
        self.assertEqual(
            json.loads(self.run_tool(path, "Export JSON")),
            [{"Column 1": "1", "Column 2": "2"}, {"Column 1": "3", "Column 2": "4"}],
        )
        path.write_text("x|y\n3|4\n")
        self.assertEqual(json.loads(self.run_tool(path, "Export JSON")), [{"x": "3", "y": "4"}])


if __name__ == "__main__":
    unittest.main()
