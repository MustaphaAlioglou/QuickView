"""QuickView media preferences, scrubbing and sandboxed exports."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from qv.app import window as q
from tests.media.test_media import FakePlayer

app = QApplication.instance() or QApplication([])


class MediaPreferences(unittest.TestCase):
    def show(self, video=True):
        w = q.QuickView()
        self.addCleanup(w.deleteLater)
        w.current_path, w.current_kind = ("clip.mkv", "video") if video else ("song.mp3", "audio")
        with patch.object(q, "MediaSession", FakePlayer), patch.object(q, "SandboxJob"):
            w.show_media(w.current_path, video)
        return w

    def test_paused_looped_video_and_subtitles(self):
        with patch.dict(q.SETTINGS, media_autoplay="off", media_loop="on", media_subtitles="on"):
            w = self.show()
        buttons = {b.accessibleName(): b for b in w.findChildren(QPushButton)}
        self.assertIn("Play", buttons)
        self.assertTrue(buttons["Loop"].isChecked())
        w.media.handlers["eof"]()
        self.assertEqual(w.media.sent[-1], {"t": "play"})
        w.media.handlers["subtitle"]({"text": "Speak <loudly>"})
        subtitle = w.findChild(QLabel, "subtitle")
        self.assertEqual(subtitle.text(), "Speak <loudly>")
        self.assertEqual(subtitle.textFormat(), Qt.PlainText)

    def test_hide_artwork(self):
        with patch.dict(q.SETTINGS, media_artwork="off"):
            w = self.show(video=False)
        self.assertTrue(w.findChild(QLabel, "albumArt").isHidden())

    def test_storyboard_waits_for_duration_before_choosing_frames(self):
        with patch("qv.media.tools.command", return_value=["ffmpeg"]), \
             patch.object(q.media_tools.Analysis, "_frame_at") as render:
            w = self.show()
            w.show()
            w._shell.activate_mode("Storyboard")
            render.assert_not_called()
            w.media.handlers["meta"]({"duration": 90_000})
            render.assert_called_once_with(5_000)

    def test_actions_survive_missing_probe(self):
        with patch.object(q, "SandboxJob") as job:
            w = q.QuickView()
            self.addCleanup(w.deleteLater)
            self.addCleanup(w.dismiss)
            w.current_path, w.current_kind = "sample.mp4", "video"
            with patch.object(q, "MediaSession", FakePlayer):
                w.show_media(w.current_path, True)
            job.call_args.args[4](False, "No ffprobe")
            buttons = w._shell.inspector.findChildren(QPushButton, "inspAction")
            enabled = [b.text() for b in buttons if b.isEnabled() and not b.isHidden()]
            self.assertIn("Open With", enabled)
            self.assertIn("Copy Timestamp", enabled)

    def test_gif_starts_where_clicked(self):
        from qv.media import tools as media_tools
        w = self.show()
        controls = w._media_controls
        controls["command"] = ["ffmpeg"]
        controls["state"].update(duration=5000, position=300)

        def choose(*args):
            controls["state"]["position"] = 2400
            return 2, True

        with patch("qv.media.tools.QInputDialog.getInt", side_effect=choose), \
             patch("qv.media.tools._export") as export:
            dict(media_tools.actions(w, w.current_path))["Create GIF"]()
            self.assertEqual(export.call_args.args[-1], 300)


@unittest.skipUnless(shutil.which("ffmpeg") and q.find_bwrap(), "requires FFmpeg and bubblewrap")
class Scrubbing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        cls.path = str(cls.root / "sample.mkv")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=96x84:duration=3", "-f", "lavfi", "-i",
                        "sine=frequency=600:duration=3", "-c:v", "ffv1", "-c:a", "flac",
                        cls.path], check=True)

    def show(self, video):
        w = q.QuickView()
        self.addCleanup(w.deleteLater)
        self.addCleanup(setattr, w, "current_path", None)
        self.addCleanup(w.hide)
        w.current_path, w.current_kind = self.path, "video" if video else "audio"
        with patch.object(q, "MediaSession", FakePlayer), patch.object(q, "SandboxJob"):
            w.show_media(self.path, video)
        w.show()
        w.media.handlers["meta"]({"duration": 3000})
        app.processEvents()
        return w

    def wait_visible(self, widget):
        for i in range(200):
            if widget.isVisible():
                return
            QTest.qWait(20)
        self.fail("No media preview produced")

    def test_real_waveform_seeks(self):
        w = self.show(False)
        wave = w.findChild(q.QWidget, "waveform")
        self.assertIsNotNone(wave)
        self.wait_visible(wave)
        self.assertGreater(wave.width(), 120)
        slider = w.findChild(q.SeekSlider)
        self.assertFalse(slider.isVisible())
        QTest.mousePress(wave, Qt.LeftButton, pos=wave.rect().center())
        self.assertTrue(slider.isSliderDown())
        w.media.handlers["position"]({"position": 100})
        self.assertAlmostEqual(slider.value(), 1500, delta=30)
        QTest.mouseRelease(wave, Qt.LeftButton, pos=wave.rect().center())
        self.assertFalse(slider.isSliderDown())
        QTest.mouseClick(wave, Qt.LeftButton, pos=wave.rect().center())
        self.assertAlmostEqual(w.media.sent[-1]["position"], 1500, delta=30)
        self.assertEqual(w._media_controls["state"]["position"], w.media.sent[-1]["position"])

    def test_audio_slider_remains_when_waveform_unavailable(self):
        with patch("qv.media.tools.command", return_value=[]):
            w = self.show(False)
        self.assertTrue(w.findChild(q.SeekSlider).isVisible())
        self.assertIsNone(w.findChild(q.QWidget, "waveform"))

    def test_real_video_thumbnail_on_hover(self):
        w = self.show(True)
        slider = w.findChild(q.SeekSlider)
        thumb = w.findChild(QLabel, "thumbnail")
        self.assertIsNotNone(thumb)
        QTest.mouseMove(slider, slider.rect().topLeft())
        QTest.mouseMove(slider, slider.rect().center())
        self.wait_visible(thumb)
        self.assertFalse(thumb.pixmap().isNull())
        self.assertTrue(slider.isVisible())
        self.assertFalse(w.media.sent)

    def test_destroyed_preview_cancels_export_and_cleans_partial_copy(self):
        from qv.media import tools as media_tools
        owner = q.QuickView()
        owner.current_path = self.path
        target = self.root / "cancelled.webm"
        with patch("qv.media.tools.QFileDialog.getSaveFileName", return_value=(str(target), "")), \
                patch("PySide6.QtWidgets.QMessageBox.warning") as warning, patch("sys.excepthook") as errors:
            media_tools._export(owner, self.path, media_tools.command(q.find_bwrap(), q.sandbox_flags),
                                "Convert", "webm", ["-map", "0:v:0", "-f", "webm"])
            owner.deleteLater()
            QTest.qWait(125)
            errors.assert_not_called()
            warning.assert_not_called()
            self.assertFalse(target.exists())
            self.assertFalse(list(self.root.glob(".quickview-*")))

    def export(self, w, action, name):
        from qv.media import tools as media_tools
        target = self.root / name
        with patch("qv.media.tools.QFileDialog.getSaveFileName", return_value=(str(target), "")), \
             patch("PySide6.QtWidgets.QMessageBox.warning") as warning:
            dict(media_tools.actions(w, self.path))[action]()
            for i in range(200):
                if target.exists() or warning.called:
                    break
                QTest.qWait(20)
            warning.assert_not_called()
            self.assertGreater(target.stat().st_size, 0)
        return target

    def test_video_actions_use_the_playback_position_and_keep_the_source(self):
        from qv.media import tools as media_tools
        w = self.show(True)
        original = Path(self.path).read_bytes()
        w._media_controls["info"] = {"streams": [{"type": "audio"}]}
        w.media.handlers["position"]({"position": 1234})
        dict(media_tools.actions(w, self.path))["Copy Timestamp"]()
        self.assertEqual(app.clipboard().text(), "00:00:01.234")
        frame = self.export(w, "Save Frame", "snapshot.png")
        self.assertEqual(q.QImage(str(frame)).width(), 96)
        with patch("qv.media.tools.QInputDialog.getInt", return_value=(1, True)):
            gif = self.export(w, "Create GIF", "sample.gif")
            self.assertTrue(gif.read_bytes().startswith(b"GIF"))
        with patch("qv.media.tools.QInputDialog.getItem", return_value=("WAV", True)):
            audio = self.export(w, "Extract Audio", "sample.wav")
            self.assertTrue(audio.read_bytes().startswith(b"RIFF"))
        self.assertEqual(Path(self.path).read_bytes(), original)
        with patch("qv.media.tools.QFileDialog.getSaveFileName", return_value=(str(frame), "")), \
             patch("PySide6.QtWidgets.QMessageBox.warning") as warning:
            dict(media_tools.actions(w, self.path))["Save Frame"]()
            warning.assert_not_called()
            self.assertIn("#A88BFA", w.toast.styleSheet())
            self.assertIn("new filename", w.toast.accessibleName())

    def test_copy_tags_convert_and_retag(self):
        from qv.media import tools as media_tools
        w = self.show(False)
        w._media_controls["info"] = {"artist": "Band", "title": "Song"}
        dict(media_tools.actions(w, self.path))["Copy Tags"]()
        self.assertIn("Artist: Band", app.clipboard().text())
        with patch("qv.media.tools.QInputDialog.getItem", return_value=("FLAC", True)):
            audio = self.export(w, "Convert", "converted.flac")
            self.assertTrue(audio.read_bytes().startswith(b"fLaC"))
        w.current_path = str(audio)
        with patch("qv.media.tools.edit_tags", return_value={"title": "New Song"}), \
             patch.object(self, "path", str(audio)):
            tagged = self.export(w, "Edit Tags", "tagged.flac")
        title = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
                                         "format_tags=title", "-of", "csv=p=0", str(tagged)])
        self.assertEqual(title.strip(), b"New Song")

    def test_embedded_art_and_video_conversion(self):
        video = self.show(True)
        with patch("qv.media.tools.QInputDialog.getItem", return_value=("WebM", True)):
            result = self.export(video, "Convert", "converted.webm")
        self.assertTrue(result.read_bytes().startswith(bytes.fromhex("1a45dfa3")))
        track = str(self.root / "song.flac")
        subprocess.run(["ffmpeg", "-v", "error", "-i", self.path, "-map", "0:a",
                        "-map", "0:v", "-frames:v", "1", "-c:v", "png", "-c:a", "copy",
                        "-disposition:v", "attached_pic", track], check=True)
        with patch.object(self, "path", track):
            w = self.show(False)
            w._media_controls["info"] = {"streams": [{"attached_pic": True, "index": 1}]}
            art = self.export(w, "Save Artwork", "cover.png")
            self.assertEqual(q.QImage(str(art)).width(), 96)


if __name__ == "__main__":
    unittest.main()
