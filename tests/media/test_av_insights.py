"""Behaviour of optional photo and playback tools."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.

from qv.app import window as q
from tests.support.qt import Job
from tests.media.test_media import FakePlayer
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QComboBox, QTableWidget, QPushButton, QLabel
from PySide6.QtTest import QTest


class Preview(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        guards = (patch.dict(q.SETTINGS, enhanced_previews="on", image_metadata=True,
                             photo_insights="on", media_insights="on", media_autoplay="on"),
                  patch.object(q, "MediaSession", FakePlayer),
                  patch.object(q.media_tools, "command", return_value=["/bin/false"]))
        for guard in guards:
            guard.start()
            self.addCleanup(guard.stop)
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.pool.shutdown)
        self.addCleanup(self.w.dismiss)

    def media(self, video, streams, **info):
        self.w.current_path = str(self.root / ("clip.mkv" if video else "song.mp3"))
        self.w.current_kind = "video" if video else "audio"
        with patch.object(q, "SandboxJob", Job):
            self.w.show_media(self.w.current_path, video)
            self.w.media.handlers["meta"]({"duration": 5000})
            self.w._probe_job.frame(json.dumps(dict(streams=streams, **info)).encode())
        return self.w._shell

    def test_reopened_media_ignores_late_tracks_and_keeps_probe_failure_local(self):
        self.media(True, [{"type": "video", "fps": 24}])
        old = self.w._probe_job
        self.w.clear_content()
        self.media(True, [{"type": "video", "fps": 30}])
        current = self.w._probe_job
        old.frame(b'{"streams":[{"type":"video","fps":60}]}')
        old.done(False, "late")
        self.assertIs(self.w._probe_job, current)
        self.assertEqual(self.w._media_controls["info"]["streams"][0]["fps"], 30)
        self.w._preview_error = "render warning"
        current.done(False, "probe failed")
        self.assertEqual(self.w._preview_error, "render warning")
        self.assertIsNone(self.w._probe_job)

    def test_audio_and_subtitle_selection_and_frame_step(self):
        shell = self.media(True, [dict(type="video", fps=25, color_transfer="smpte2084"),
                                  dict(type="audio"), dict(type="audio", language="fra"),
                                  dict(type="subtitle", language="eng")])
        self.assertIn("HDR (PQ)", [w.text() for w in shell.findChildren(QLabel)])
        shell.findChild(QComboBox, "audioTrack").setCurrentIndex(1)
        self.assertEqual(self.w.media.sent[-1], {"t": "audio", "index": 1})
        with patch.object(q, "SandboxJob", Job):
            shell.findChild(QComboBox, "subtitleTrack").setCurrentIndex(1)
            job = shell.media_jobs["transcript"]
            job.frame(json.dumps([[500, "Hello", 2000]]).encode())
            job.done(True, "")
        self.assertEqual(self.w.media.sent[-1], {"t": "subtitle", "index": 0})
        self.w.media.handlers["position"]({"position": 1000})
        self.assertEqual(shell.findChild(QLabel, "subtitle").text(), "Hello")
        step = next(b for b in shell.findChildren(QPushButton) if b.accessibleName() == "Next Frame")
        self.assertEqual(step.objectName(), "tocBtn")
        step.click()
        self.assertEqual(self.w.media.sent[-2:], [{"t": "pause"}, {"t": "seek", "position": 1040}])

    def test_narrow_video_keeps_seek_bar_usable_with_frame_buttons(self):
        shell = self.media(True, [dict(type="video", fps=25)])
        self.w.resize(730, 580)
        self.w.show()
        QTest.qWait(30)
        slider = shell.findChild(q.SeekSlider)
        self.assertGreaterEqual(slider.width(), 160)
        QTest.mouseClick(slider, Qt.LeftButton, pos=slider.rect().center())
        self.assertAlmostEqual(self.w.media.sent[-1]["position"], 2500, delta=50)
        shell.inspector.hide()
        QTest.qWait(30)
        self.assertGreaterEqual(slider.width(), 160)
        play = next(b for b in shell.findChildren(QPushButton) if b.accessibleName() == "Pause")
        self.assertLess(abs(play.geometry().center().y() - slider.geometry().center().y()), 3)

    def test_narrow_header_keeps_media_modes_legible(self):
        shell = self.media(True, [dict(type="video", width=1920, height=1080, fps=25),
                                  dict(type="audio"), dict(type="subtitle")],
                           chapters=[dict(title="Index", start=0)], duration=3660, format="Matroska")
        self.w.resize(680, 560)
        self.w.show()
        QTest.qWait(30)
        for button in shell.segmented.findChildren(QPushButton):
            self.assertTrue(button.isVisible())
            self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text()) + 24)
        for stat in shell.bar.findChildren(QLabel, "statVal"):
            if stat.isVisible():
                self.assertGreaterEqual(stat.width(), stat.sizeHint().width())

        narrow = sum(stat.isVisible() for stat in shell.bar.findChildren(QLabel, "statVal"))
        self.w.resize(1460, 580)
        QTest.qWait(20)
        self.assertGreater(sum(stat.isVisible() for stat in shell.bar.findChildren(QLabel, "statVal")), narrow)

    def test_synced_lyrics(self):
        shell = self.media(False, [dict(type="audio")], lyrics="[00:01.20]One\n[00:03.050]Two")
        shell.activate_mode("Lyrics")
        table = shell.findChild(QTableWidget, "cueTable")
        self.w.media.handlers["position"]({"position": 3100})
        self.assertEqual(table.currentRow(), 1)
        table.cellClicked.emit(0, 1)
        self.assertEqual(self.w.media.sent[-1], {"t": "seek", "position": 1200})

    def test_narrow_audio_chooser_tracks_delayed_lyrics_and_wide_buttons(self):
        (self.root / "song.lrc").write_text("[00:01.00]One")
        shell = self.media(False, [dict(type="audio")])
        self.w.resize(340, 560)
        self.w.show()
        QTest.qWait(20)
        picker = shell.bar.findChild(QComboBox, "viewMode")
        self.assertIsNotNone(picker)
        self.assertTrue(picker.isVisible())
        self.assertEqual(picker.findText("Lyrics"), -1)
        changes = []
        shell.mode_changed.connect(changes.append)
        for _ in range(12):
            QTest.keyClick(self.w.focusWidget(), Qt.Key_Tab)
            if picker.hasFocus():
                break
        self.assertTrue(picker.hasFocus())
        QTest.keyClick(picker, Qt.Key_Down)
        self.assertEqual(changes, ["Streams"])
        self.assertEqual(shell.body().currentIndex(), 1)
        job = shell.media_jobs["lrc"]
        job.frame(json.dumps("[00:01.00]One").encode())
        job.done(True, "")
        self.assertGreaterEqual(picker.findText("Lyrics"), 0)
        self.assertEqual(picker.currentText(), "Streams")
        shell.activate_mode("Lyrics")
        self.assertEqual(picker.currentText(), "Lyrics")
        self.assertIs(shell.body().currentWidget(), shell.cues)
        self.w.resize(1200, 560)
        QTest.qWait(20)
        self.assertFalse(picker.isVisible())
        button = next(b for b in shell.bar.findChildren(QPushButton) if b.text() == "Lyrics")
        self.assertTrue(button.isVisible() and button.isChecked())
        self.assertEqual(changes, ["Streams", "Lyrics"])

    def test_artwork_picker(self):
        shell = self.media(False, [dict(type="audio"), dict(type="video", index=1, attached_pic=True),
                                  dict(type="video", index=2, attached_pic=True)])
        with patch.object(q, "SandboxJob", Job):
            shell.findChild(QComboBox, "coverPicker").setCurrentIndex(1)
        self.assertEqual(shell.media_jobs["cover"].request["stream"], 2)

    def test_chapter_seek_and_off_switch(self):
        shell = self.media(True, [dict(type="video")], chapters=[dict(title="Opening", start=1.5)])
        shell.activate_mode("Streams")
        QTest.mouseClick(shell.findChild(QLabel, "inspSym").parent(), Qt.LeftButton)
        self.assertEqual(self.w._media_stack.currentIndex(), 0)
        self.assertEqual(self.w.media.sent[-1], {"t": "seek", "position": 1500})
        with patch.dict(q.SETTINGS, media_insights="off"):
            shell = self.media(False, [dict(type="audio")], lyrics="Hello")
            self.assertNotIn("Lyrics", shell.available_modes)

    def test_sidecar_lyrics(self):
        song = self.root / "song.mp3"
        song.touch()
        song.with_suffix(".lrc").write_text("[00:03.75]Line")
        shell = self.media(False, [dict(type="audio")])
        job = shell.media_jobs["lrc"]
        job.frame(json.dumps("[00:03.75]Line").encode())
        job.done(True, "")
        self.assertIn("Lyrics", shell.available_modes)
        self.assertEqual(shell.cues.positions, [3750])

    @unittest.skipUnless(Path("/usr/bin/exiftool").is_file(), "needs ExifTool")
    def test_raw_embedded_mode(self):
        import base64
        from qv.artcraft import ui as craft_ui
        from PySide6.QtWidgets import QStackedWidget
        path = self.root / "photo.dng"
        image = QPixmap(12, 12)
        image.fill(Qt.red)
        image.save(str(path), "PNG")
        self.w.current_path = str(path)
        with patch.object(q, "SandboxJob", Job), patch.object(q, "cache_read") as read:
            read.return_value = json.dumps({"image_b64": base64.b64encode(path.read_bytes()).decode()})
            craft_ui.show(self.w, str(path), "lightcraft")
            shell = self.w._shell
            shell.activate_mode("Embedded")
            job = shell.raw_jobs[0]
            self.assertEqual(job.request["kind"], "embedded")
            job.frame(b"\x00\x03\x00\x03" + b"\xff" * 36)
            job.done(True, "")
        stack = shell.findChild(QStackedWidget)
        self.assertIsInstance(stack.currentWidget(), q.views.ImageView)
        self.assertEqual(stack.currentWidget().item.pixmap().width(), 3)

    def test_channel_pixels(self):
        p = QPixmap(36, 24)
        p.fill(Qt.red)
        path = str(self.root / "image.png")
        p.save(path)
        with patch.object(q, "SandboxJob", Job):
            self.w.show_files([path])
            self.w._display_image(path, p, "36×24")
        shell = self.w._shell
        shell.activate_mode("Channels")
        self.assertEqual(shell.findChild(QLabel, "Red").pixmap().toImage().pixelColor(0, 0).name(), "#ffffff")
        self.assertEqual(shell.findChild(QLabel, "Green").pixmap().toImage().pixelColor(0, 0).name(), "#000000")
        self.assertEqual(shell.findChild(QLabel, "Alpha").pixmap().toImage().pixelColor(0, 0).name(), "#ffffff")

    @unittest.skipUnless(q.find_bwrap() and shutil.which('ffmpeg'), 'needs FFmpeg')
    def test_real_analysis_in_worker(self):
        srt = self.root / 'sample.srt'
        srt.write_text('1\n00:00:01,400 --> 00:00:02,900\nFirst\n')
        source = self.root / 'clip.mkv'
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=duration=4',
                        '-i', str(srt), '-c:a', 'flac', '-c:s', 'srt', str(source)], check=True)
        cues = self.decode(source, 'transcript')
        self.assertEqual(json.loads(cues)[0], [1400, 'First', 2900])
        stats = json.loads(self.decode(source, 'loudness'))
        self.assertIn('LUFS', stats['Integrated'])
        self.assertIn('dB', stats['True Peak'])
        self.assertIn('kb/s', stats['Bit Rate'])

    @unittest.skipUnless(q.find_bwrap() and shutil.which('ffmpeg'), 'needs FFmpeg')
    def test_scene_markers_in_worker(self):
        source = self.root / 'cut.mkv'
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi',
                        '-i', 'color=black:s=160x120:d=1', '-f', 'lavfi',
                        '-i', 'color=white:s=160x120:d=1', '-filter_complex',
                        'concat=n=2:v=1:a=0', '-c:v', 'ffv1', str(source)], check=True)
        self.assertEqual(json.loads(self.decode(source, "scenes")), [1000])

    @unittest.skipUnless(q.find_bwrap() and shutil.which('exiftool'), 'needs ExifTool')
    def test_exiftool_in_worker(self):
        from PIL import Image
        path = self.root / 'img.jpg'
        image = Image.new('RGB', (16, 40))
        exif = image.getexif()
        exif[271] = 'My Camera'
        image.save(path, exif=exif)
        data = json.loads(self.decode(path, 'photo'))
        self.assertEqual(data['tags']['Make'], 'My Camera')
        self.assertEqual(data['tags']['Image Size'], '16x40')

    def test_probe_tags_and_hdr(self):
        from qv.rendering import renderers
        fmt = dict(tags=dict(initial_key='Cm', TBPM='137', **{'lyrics-eng': '[00:00.50]Sky'}))
        with tempfile.TemporaryFile() as f, patch('subprocess.run') as command, patch('os.path.exists', return_value=True):
            command.return_value.returncode = 0
            command.return_value.stdout = json.dumps(dict(format=fmt, streams=[dict(color_primaries='bt2020')])).encode()
            doc = renderers.probe_media(f.fileno())
        self.assertEqual(doc['key'], 'Cm')
        self.assertEqual(doc['bpm'], '137')
        self.assertEqual(doc['streams'][0]['color_primaries'], 'bt2020')
        self.assertEqual(doc['lyrics'], '[00:00.50]Sky')

    @unittest.skipUnless(q.find_bwrap() and shutil.which("ffmpeg"), "needs FFmpeg")
    def test_embedded_cover_in_worker(self):
        from PIL import Image
        cover = self.root / "cover.jpg"
        Image.new("RGB", (120, 120), color="red").save(cover)
        song = self.root / "song.flac"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=0.5",
                        "-i", str(cover), "-map", "0", "-map", "1", "-c:v", "copy",
                        "-disposition:v:0", "attached_pic", str(song)], check=True)
        pixels = self.decode(song, "cover", 1)
        self.assertEqual(len(pixels), 640 * 640 * 4)
        self.assertGreater(pixels[0], 220)
        still = q.QImage.fromData(self.decode(song, "poster"))
        self.assertFalse(still.isNull())
        self.assertGreater(still.pixelColor(0, 0).red(), 220)

    @unittest.skipUnless(q.find_bwrap() and shutil.which("exiftool"), "needs ExifTool")
    def test_embedded_photo_in_worker(self):
        from PIL import Image
        photo = self.root / "photo.jpg"
        thumb = self.root / "thumb.jpg"
        Image.new("RGB", (320, 480), color="green").save(photo)
        Image.new("RGB", (72, 95), color="blue").save(thumb)
        subprocess.run(["/usr/bin/exiftool", "-overwrite_original", "-ThumbnailImage<=" + str(thumb),
                        str(photo)], stdout=subprocess.DEVNULL, check=True)
        pixels = self.decode(photo, "embedded")
        self.assertEqual(pixels[:4], bytes((0, 72, 0, 95)))
        self.assertEqual(len(pixels), 4 + 72 * 95 * 4)

    def decode(self, source, kind, stream=0):
        data, result = [], []
        q.SandboxJob(self.w.pool, str(source), dict(op='av_info', kind=kind, stream=stream),
                     data.append, lambda ok, error: result.append((ok, error)), self.w)
        for _ in range(300):
            if result:
                break
            QTest.qWait(25)
        self.assertTrue(result and result[0][0], result)
        return data[0]


if __name__ == "__main__":
    unittest.main()
