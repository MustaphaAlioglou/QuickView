"""Embedded poster selection and copy-only video artwork changes."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLabel

from qv.app import window as q
from qv.media import tools
from tests.media.test_media import FakePlayer
from tests.support.qt import Job, app


class VideoArtwork(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "clip.mp4"
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.pool.shutdown)
        self.addCleanup(self.w.dismiss)
        self.w.current_path, self.w.current_kind = str(self.path), "video"

    def show(self, streams):
        with (
            patch.object(q, "MediaSession", FakePlayer),
            patch.object(q, "SandboxJob", Job),
            patch.dict(q.SETTINGS, media_insights="on", media_artwork="on"),
        ):
            self.w.show_media(str(self.path), True)
            self.w._probe_job.frame(json.dumps({"streams": streams}).encode())
        return self.w._shell

    def test_cover_picker_controls_preview_and_export(self):
        with patch.object(tools, "command", return_value=["ffmpeg"]):
            shell = self.show(
                [
                    {"type": "video", "index": 0},
                    {"type": "video", "index": 2, "attached_pic": True},
                    {"type": "video", "index": 3, "attached_pic": True},
                ]
            )
        picker = shell.findChild(QComboBox, "coverPicker")
        self.assertIsNotNone(picker)
        with patch.object(q, "SandboxJob", Job):
            picker.setCurrentIndex(2)
        job = shell.media_jobs["cover"]
        self.assertEqual(job.request["stream"], 3)
        job.frame(bytes([200, 100, 80, 255]) * 640 * 640)
        job.done(True, "")
        self.assertFalse(shell.findChild(QLabel, "videoCover").pixmap().isNull())
        with patch.object(tools, "_export") as export:
            dict(tools.actions(self.w, str(self.path)))["Save Artwork"]()
            self.assertIn("0:3", export.call_args.args[5])

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe") and q.find_bwrap(),
        "FFmpeg and bubblewrap required",
    )
    def test_replace_embedded_art_in_new_mp4_without_touching_original(self):
        from PIL import Image

        art = self.path.with_suffix(".png")
        Image.new("RGB", (32, 32), "red").save(art)
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=size=96x96:duration=0.2",
                "-i",
                str(art),
                "-map",
                "0:v",
                "-map",
                "1:v",
                "-c:v:0",
                "mpeg4",
                "-c:v:1",
                "copy",
                "-disposition:v:1",
                "attached_pic",
                str(self.path),
            ],
            check=True,
        )
        original = self.path.read_bytes()
        Image.new("RGB", (64, 64), "blue").save(art)
        self.show(
            [
                {"type": "video", "index": 0},
                {"type": "video", "index": 1, "attached_pic": True},
            ]
        )
        for action, name in (
            ("Replace Artwork", "updated.mp4"),
            ("Remove Artwork", "clean.mp4"),
            ("Save Artwork", "cover.png"),
        ):
            target = self.path.with_name(name)
            with (
                patch.object(
                    tools.QFileDialog, "getOpenFileName", return_value=(str(art), "")
                ),
                patch.object(
                    tools.QFileDialog, "getSaveFileName", return_value=(str(target), "")
                ),
            ):
                dict(tools.actions(self.w, str(self.path)))[action]()
                for _ in range(200):
                    app.processEvents()
                    if target.exists():
                        break
                    QTest.qWait(20)
            self.assertEqual(self.path.read_bytes(), original)
            self.assertTrue(target.exists(), self.w.toast.accessibleName())
            if name.endswith(".png"):
                with Image.open(target) as picture:
                    self.assertEqual(picture.size, (32, 32))
                continue
            result = subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(target)]
            )
            streams = json.loads(result)["streams"]
            self.assertEqual(
                [(s["width"], s["disposition"]["attached_pic"]) for s in streams],
                [(96, 0), (64, 1)] if action == "Replace Artwork" else [(96, 0)],
            )
