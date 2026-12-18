import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget, QPushButton

from qv.app import window as q
from qv.desktop import config
from qv.rendering import renderers
from tests.support.qt import Job, app


class BrowserExpansion(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        jobs = patch.object(q, "SandboxJob", Job)
        jobs.start()
        self.addCleanup(jobs.stop)
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.dismiss)

    def test_preferences(self):
        path = self.root / "settings"
        path.write_text("[folders]\nfolder_mode=auto\n[media]\nsubtitle_cps=256\n")
        settings = config.load(str(path))
        self.assertEqual(settings["folder_mode"], "auto")
        self.assertEqual(settings["subtitle_cps"], 60)
        self.assertEqual(settings["reading_position"], "off")
        self.assertEqual(settings["log_latest"], "on")

    def test_adaptive_navigation(self):
        photos = self.root / "Photos"
        photos.mkdir()
        for name in ("a.jpg", "b.png", "c.jpg", "readme.txt"):
            (photos / name).touch()
        with patch.dict(q.SETTINGS, folder_mode="auto", folder_preview="on"):
            self.w._folder_mode = "Auto"
            self.w.show_files([str(self.root)])
            self.assertEqual(self.w._shell.current_mode, "List")
            self.w.open_externally()
            self.assertEqual(self.w._shell.current_mode, "Grid")
            self.assertIsNotNone(self.w._shell.findChild(q.QWidget, "selectionPreview"))
            back = next(
                b
                for b in self.w._shell.findChildren(QPushButton)
                if b.toolTip() == str(self.root)
            )
            back.click()
            self.assertEqual(self.w.current_path, str(self.root))

    def test_project_storage_avoids_symlinks_and_nested_double_counting(self):
        for path in (
            "node_modules/mod/build/code",
            "target/a",
            ".cache/object",
            "src/main",
        ):
            file = self.root / path
            file.parent.mkdir(parents=True)
            file.write_bytes(b"hello")
        (self.root / "build").symlink_to(self.root / "target")
        with patch.dict(q.SETTINGS, show_hidden="on"):
            scan = q.FolderScanner(str(self.root))
            result = {}
            scan.done.connect(result.update)
            scan.run()
        self.assertEqual(
            result["project"], {"Dependencies": 5, "Build Outputs": 5, "Caches": 5}
        )

    def test_archive_filter_and_encoding_preserve_original_id(self):
        archive = self.root / "test.zip"
        with ZipFile(archive, "w") as z:
            z.writestr("nested/cafe.png", b"photo")
            z.writestr("other/notes.txt", b"memo")
        archive.write_bytes(archive.read_bytes().replace(b"cafe.png", b"caf\xe9.png"))
        with archive.open("rb") as fd:
            listing = renderers.list_archive(fd.fileno(), archive.name)
        self.w.show_files([str(archive)])
        self.w._render_job.frame(json.dumps(listing).encode())
        shell = self.w._shell
        encoding = shell.findChild(QComboBox, "archiveEncoding")
        encoding.setCurrentIndex(encoding.findData("cp1252"))
        category = shell.findChild(QComboBox, "archiveType")
        category.setCurrentText("Images")
        tree = self.w._archive_tree
        self.assertEqual(tree.topLevelItemCount(), 1)
        row = tree.topLevelItem(0).child(0)
        self.assertEqual(row.text(0), "café.png")
        tree.setCurrentItem(row)
        app.processEvents()
        from qv.preview import file_tools

        with patch.object(file_tools, "save_copy") as save:
            file_tools._run(self.w, str(archive), "Extract Selected")
            self.w._action_job.frame(b"photo")
            self.w._action_job.done(True, "")
            self.assertEqual(save.call_args.args[2], "café.png")
        self.w.open_externally()
        self.assertEqual(self.w._render_job.request["member"], listing["entries"][0][0])

    @unittest.skipUnless(shutil.which("zip"), "zip needed to create test fixture")
    def test_encrypted_zip_member(self):
        (self.root / "file").write_bytes(b"hello")
        subprocess.run(
            ["zip", "-q", "-P", "example", "a.zip", "file"], cwd=self.root, check=True
        )
        with (self.root / "a.zip").open("rb") as file:
            with self.assertRaises(RuntimeError):
                renderers.read_archive_member(file.fileno(), "file", password="wrong")
            self.assertEqual(
                renderers.read_archive_member(
                    file.fileno(), "file", password="example"
                ),
                b"hello",
            )

    def test_volume_and_comic_routing(self):
        for name, kind in [
            ("book.cbt", "extra"),
            ("book.cb7", "extra"),
            ("f.zipx", "archive"),
            ("source.tar.lz4", "archive"),
            ("photos.7z.002", "archive"),
        ]:
            path = self.root / name
            path.touch()
            self.assertEqual(self.w.classify(str(path))[0], kind, name)

    def test_palette_finds_actions_for_selection(self):
        path = self.root / "notes.txt"
        path.write_text("notes")
        self.w.show_files([str(path)])
        self.w._render_job.frame(json.dumps({"text": "notes"}).encode())
        self.w.show_actions()
        field = self.w.findChild(QLineEdit, "actionSearch")
        self.assertEqual(
            field.window().palette().window().color(), q.QColor(self.w.theme["bg"])
        )
        field.setText("copy path")
        results = self.w.findChild(QListWidget, "actionResults")
        self.assertEqual(results.count(), 1)
        field.returnPressed.emit()
        self.assertEqual(app.clipboard().text(), str(path))

    def test_batch_conflicts_and_publish_race(self):
        from qv.preview.file_tools import publish_copy
        from qv.preview.quick_actions import plan_images

        paths = [
            self.root / name for name in ("one.png", "one.jpg", "two.jpg", "three.jpg")
        ]
        for p in paths:
            p.touch()
        (self.root / "two.webp").symlink_to(self.root / "missing")
        plan = plan_images(paths, self.root, "webp")
        self.assertEqual(
            [r[2] for r in plan], ["Ready", "Duplicate Name", "Already Exists", "Ready"]
        )
        target = plan[-1][1]
        target.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            publish_copy(target, b"copy")
        self.assertEqual(target.read_bytes(), b"existing")

    @unittest.skipUnless(shutil.which("git") and q.find_bwrap(), "Git sandbox required")
    def test_worktrees_distinguish_local_changes_and_uninspected_locations(self):
        from qv.documents import project_view
        from qv.documents.extra_formats import repository_command

        root = self.root / "repo"
        subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.org",
                "commit",
                "--allow-empty",
                "-qm",
                "base",
            ],
            cwd=root,
            check=True,
        )
        other = self.root / "sibling"
        subprocess.run(
            ["git", "worktree", "add", "-q", "-b", "develop", str(other)],
            cwd=root,
            check=True,
        )
        (root / "new.txt").touch()
        (root / "build").mkdir()
        (root / "build/tracked.txt").touch()
        (root / "build/local.txt").touch()
        subprocess.run(["git", "add", "build/tracked.txt"], cwd=root, check=True)
        result = subprocess.run(
            repository_command(root), input=b"", capture_output=True, check=True
        )
        doc = json.loads(result.stdout)
        self.w.current_path = str(root)
        tabs = project_view.overview(
            self.w, self.w._make_shell(self.w._file_icon(str(root), True)), doc
        )
        self.addCleanup(tabs.deleteLater)
        view = next(
            tabs.widget(i)
            for i in range(tabs.count())
            if tabs.tabText(i) == "Worktrees"
        )
        self.assertEqual(doc["tracked_storage"], {"Build Outputs": 1})
        self.assertEqual(view.topLevelItem(0).text(1), "main")
        self.assertEqual(view.topLevelItem(0).text(2), "Modified")
        self.assertEqual(view.topLevelItem(1).text(0), str(other))
        self.assertEqual(view.topLevelItem(1).text(2), "Not Inspected")

    def test_multipart_distinguishes_missing_part(self):
        from qv.preview.archive_options import volume_notice

        path = self.root / "recording.7z.002"
        self.assertIn("Missing recording.7z.001", volume_notice(path))
        (self.root / "recording.7z.001").touch()
        self.assertNotIn("Missing", volume_notice(path))
        self.assertEqual(volume_notice("data.001"), "")
        (self.root / "Photos.zip.001").touch()
        self.assertNotIn("Missing", volume_notice(self.root / "Photos.zip.002"))

    def test_lz4_limit_applies_to_member(self):
        try:
            import libarchive
        except (ImportError, OSError):
            self.skipTest("libarchive unavailable")
        path = self.root / "test.tar.lz4"
        with libarchive.file_writer(str(path), "ustar", "lz4") as output:
            output.add_file_from_memory("note.txt", 6, b"sample")
        with path.open("rb") as f:
            self.assertEqual(renderers.list_archive(f.fileno(), path.name)["total"], 6)
            self.assertEqual(
                renderers.read_archive_member(
                    f.fileno(), "note.txt", archive_name=path.name
                ),
                b"sample",
            )
            with self.assertRaises(RuntimeError):
                renderers.read_archive_member(
                    f.fileno(), "note.txt", limit=5, archive_name=path.name
                )

    @unittest.skipUnless(
        Path("/usr/bin/7z").exists(), "7z needed for encrypted headers"
    )
    def test_locked_directory_and_member(self):
        (self.root / "sample.txt").write_text("contents")
        subprocess.run(
            ["7z", "a", "-mhe=on", "-pexample", "test.7z", "sample.txt"],
            cwd=self.root,
            check=True,
            capture_output=True,
        )
        with (self.root / "test.7z").open("rb") as file:
            fd = file.fileno()
            self.assertTrue(renderers.list_archive(fd, "test.7z")["locked"])
            listing = renderers.list_archive(fd, "test.7z", password="example")
            self.assertEqual(listing["entries"][0][0], "sample.txt")
            with self.assertRaises(RuntimeError):
                renderers.read_archive_member(
                    fd, "sample.txt", archive_name="test.7z", password="wrong"
                )
            self.assertEqual(
                renderers.read_archive_member(
                    fd, "sample.txt", archive_name="test.7z", password="example"
                ),
                b"contents",
            )

    def test_side_preview_follows_sidebar_visibility(self):
        from PySide6.QtTest import QTest

        (self.root / "note.txt").write_text("A note")
        with patch.dict(q.SETTINGS, folder_preview="on"):
            self.w.show_files([str(self.root)])
            QTest.qWait(260)
            shell = self.w._shell
            preview = shell.findChild(q.QWidget, "selectionPreview")
            self.assertTrue(preview.isVisible())
            self.assertIn("#" + preview.objectName(), preview.styleSheet())
            shell.side_btn.click()
            self.assertFalse(preview.isVisible())
            shell.side_btn.click()
            self.assertTrue(preview.isVisible())

    def test_encrypted_sibling_requires_password(self):
        archive = self.root / "private.zip"
        archive.touch()
        self.w.show_files([str(archive)])
        self.w._render_job.frame(
            json.dumps(
                {"entries": [["a.txt", 1], ["b.txt", 1, False, 1, True]]}
            ).encode()
        )
        self.w._open_member(self.w._archive_tree.topLevelItem(0))
        self.assertEqual(self.w._render_job.request.get("member"), "a.txt")
        self.w._render_job.frame(b"a")
        self.w._render_job.done(True, "")
        app.processEvents()
        with patch(
            "qv.preview.archive_options.QInputDialog.getText",
            return_value=("example", True),
        ):
            self.assertTrue(self.w._step_member(1))
        self.assertEqual(self.w._render_job.request.get("password"), "example")

    def test_locked_listing_only_offers_unlock(self):
        archive = self.root / "private.7z"
        archive.touch()
        self.w.show_files([str(archive)])
        self.w._render_job.frame(b'{"entries":[],"locked":true}')
        self.assertNotIn("Flat List", self.w._shell.available_modes)

    def test_batch_convert_from_comparison(self):
        from PySide6.QtCore import QTimer

        from qv.preview import file_tools

        files = [self.root / name for name in ("a.jpg", "b.jpg")]
        for path in files:
            path.touch()
        self.w.show_files(list(map(str, files)))
        self.assertEqual(self.w.current_kind, "compare")
        actions = dict(
            action for group in self.w._file_actions(str(files[0])) for action in group
        )
        self.assertIn("Batch Convert", actions)

        def confirm():
            dialog = app.activeModalWidget()
            dialog.findChild(QComboBox).setCurrentText("PNG")
            dialog.accept()

        QTimer.singleShot(0, confirm)
        actions["Batch Convert"]()
        for path in files:
            job = self.w._action_job
            self.assertEqual(job.request["format"], "PNG")
            job.frame(path.name.encode())
            job.done(True, "")
            self.assertEqual(path.with_suffix(".png").read_bytes(), path.name.encode())
        self.assertIsNone(self.w._action_job)
        for label in ["Open As", "Language Server", "Stop Language Server"]:
            self.assertIn(label, file_tools.LABELS)
