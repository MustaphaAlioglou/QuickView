import errno
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
import sys
from unittest.mock import patch

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.


class Actions(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def run_tool(self, path, action):
        from qv.workers.action import perform

        fd = os.open(path, os.O_RDONLY)
        try:
            return perform(fd, {"action": action, "name": path.name})
        finally:
            os.close(fd)

    def test_copy_without_hardlinks_needs_space_for_only_one_copy(self):
        from qv.preview.file_tools import choose_copy

        target = self.root / "on USB.txt"

        class FullDisk(io.FileIO):
            def write(self, data):
                super().write(data[:1])
                raise OSError(errno.ENOSPC, "No space left on device")

        with (
            patch("qv.preview.file_tools.QFileDialog.getSaveFileName", return_value=(str(target), "")),
            patch("qv.preview.file_tools.os.link", side_effect=OSError(errno.EOPNOTSUPP, "No links")),
            patch("qv.preview.file_tools.open", FullDisk, create=True),
        ):
            self.assertEqual(choose_copy(None, "Save As", target, b"complete"), str(target))
        self.assertEqual(target.read_bytes(), b"complete")
        self.assertEqual(list(self.root.iterdir()), [target])

    def test_copy_without_hardlinks_keeps_a_late_dangling_symlink(self):
        from qv.preview.file_tools import choose_copy

        target = self.root / "on USB.txt"

        def compete(*args):
            target.symlink_to("missing")
            raise OSError(errno.EOPNOTSUPP, "No links")

        with (
            patch("qv.preview.file_tools.QFileDialog.getSaveFileName", return_value=(str(target), "")),
            patch("qv.preview.file_tools.os.link", side_effect=compete),
            self.assertRaisesRegex(FileExistsError, "Choose a new filename"),
        ):
            choose_copy(None, "Save As", target, b"complete")
        self.assertEqual(os.readlink(target), "missing")
        self.assertEqual(list(self.root.iterdir()), [target])

    def test_disk_full_during_flush_leaves_no_copy_or_staging_file(self):
        from qv.preview.file_tools import choose_copy

        target = self.root / "on USB.txt"
        with (
            patch("qv.preview.file_tools.QFileDialog.getSaveFileName", return_value=(str(target), "")),
            patch("qv.preview.file_tools.os.fsync", side_effect=OSError(errno.ENOSPC, "No space left on device")),
            self.assertRaisesRegex(OSError, "No space left on device"),
        ):
            choose_copy(None, "Save As", target, b"complete")
        self.assertEqual(list(self.root.iterdir()), [])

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
