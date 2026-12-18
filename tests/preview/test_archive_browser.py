"""The archive browser keeps unusual paths usable and previews one file at a time."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from qv.rendering import renderers
from qv.app import window as q
from tests.support.qt import Job, app


class ArchiveBrowser(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = self.root / "example.zip"
        jobs = patch.object(q, "SandboxJob", Job)
        jobs.start()
        self.addCleanup(jobs.stop)
        self.window = q.QuickView()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.dismiss)

    def open_archive(self, *names):
        with zipfile.ZipFile(self.archive, "w") as output:
            for name in names:
                output.writestr(name, "hello")
        self.window.show_files([str(self.archive)])
        request = self.window._render_job
        with self.archive.open("rb") as source:
            request.frame(json.dumps(renderers.list_archive(source.fileno(), self.archive.name)).encode())
        request.done(True, "")
        app.processEvents()
        return self.window._shell.body()

    def test_deep_paths_still_preview_with_the_exact_member_name(self):
        name = "sub/" * 1200 + "hello.txt"
        tree = self.open_archive(name)
        self.assertEqual(self.window._shell.available_modes, ("Flat List",))
        self.assertEqual(tree.currentItem().text(0), name)
        self.window.open_externally()
        request = self.window._render_job
        self.assertEqual(request.request["member"], name)
        with self.archive.open("rb") as source:
            request.frame(renderers.read_archive_member(source.fileno(), name))
        request.done(True, "")
        copy = Path(self.window.current_path)
        self.assertEqual(copy.read_text(), "hello")
        self.assertEqual(copy.stat().st_mode & 0o077, 0)
        self.assertEqual(list(self.root.iterdir()), [self.archive])
        self.window.go_back()
        self.assertFalse(copy.exists())
        self.assertEqual(self.window.current_path, str(self.archive))
        self.open_archive("normal.txt")
        self.assertEqual(self.window._shell.current_mode, "Tree")

    def test_many_implied_directories_are_bounded(self):
        tree = self.open_archive(*(f"{i}/" + "dir/" * 50 + "file.txt" for i in range(110)))
        self.assertEqual(self.window._shell.current_mode, "Flat List")
        self.assertEqual(tree.topLevelItemCount(), 110)

    def test_close_releases_the_listing_and_reopening_sees_new_members(self):
        self.open_archive("private/notes.txt")
        self.window.dismiss()
        self.assertIsNone(self.window._archive_data)
        tree = self.open_archive("next.txt")
        self.assertEqual(tree.topLevelItemCount(), 1)
        self.window.open_externally()
        self.assertEqual(self.window._render_job.request["member"], "next.txt")

    def test_implicit_folder_and_its_listing_entry_show_only_once(self):
        for names in [("folder", "folder/data.txt"), ("folder/data.txt", "folder")]:
            with self.subTest(names=names):
                tree = self.open_archive(*names)
                self.assertEqual(tree.topLevelItemCount(), 1)
                self.assertEqual(tree.topLevelItem(0).child(0).text(0), "data.txt")
