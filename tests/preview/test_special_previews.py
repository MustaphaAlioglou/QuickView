"""Enhanced previews use the existing sandbox, with no external account or app."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.

from qv.app import window as q
from tests.support.qt import Job
from tests.media import test_media_tools
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QPlainTextEdit, QPushButton, QTableWidget


@unittest.skipUnless(shutil.which("ffmpeg") and q.find_bwrap(), "requires FFmpeg and bubblewrap")
class Analysis(unittest.TestCase):
    setUpClass = classmethod(test_media_tools.Scrubbing.setUpClass.__func__)
    show = test_media_tools.Scrubbing.show

    def analyse(self, video, mode):
        with patch.dict(q.SETTINGS, enhanced_previews="on"):
            w = self.show(video)
        w._shell.activate_mode(mode)
        panel = w._media_stack.currentWidget()
        for _ in range(250):
            QTest.qWait(20)
            if panel.complete:
                break
        self.assertTrue(panel.complete)
        self.assertEqual(len(panel.frames), 9 if video else 1)
        self.assertTrue(all(pix and not pix.isNull() for pix in panel.frames))
        return w, panel

    def test_storyboard_seeks_and_returns_to_playback(self):
        w, panel = self.analyse(True, "Storyboard")
        QTest.mouseClick(panel, Qt.LeftButton, pos=panel.rect().center())
        self.assertEqual(w.media.sent[-1], {"t": "seek", "position": 1500})
        self.assertEqual(w._media_stack.currentIndex(), 0)

    def test_audio_spectrogram(self):
        self.analyse(False, "Spectrogram")

    def test_optional(self):
        with patch.dict(q.SETTINGS, enhanced_previews="off"):
            w = self.show(True)
        self.assertEqual(w._media_stack.count(), 2)


class Preview(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for mocked in (patch.object(q, "SandboxJob", Job),
                       patch.dict(q.SETTINGS, enhanced_previews="on", image_metadata=True)):
            mocked.start()
            self.addCleanup(mocked.stop)
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.dismiss)

    def test_photo_tools(self):
        pix = QPixmap(48, 20)
        pix.fill(Qt.red)
        path = str(self.root / "red.jpg")
        pix.save(path)
        self.w.show_files([path])
        self.w._display_image(path, pix, "48×20")
        self.w._probe_job.frame(b'{"camera":"Camera X","iso":"200","tags":{"Orientation":"1"}}')
        shell = self.w._shell
        shell.activate_mode("Histogram")
        self.assertTrue(shell.body().isHidden())
        self.assertEqual(shell.findChild(q.QWidget, "histogram").channels[0][255], 48 * 20)
        shell.activate_mode("EXIF")
        self.assertEqual(len(shell.findChild(QTableWidget).findItems("Camera X", Qt.MatchExactly)), 1)
        self.assertEqual(len(shell.findChild(QTableWidget).findItems("Orientation", Qt.MatchExactly)), 1)
        shell.activate_mode("Image")
        self.assertFalse(shell.body().isHidden())

    def test_mail_worker_and_save(self):
        path = self.root / "letter.eml"
        path.write_bytes(LETTER)
        self.w.show_files([str(path)])
        self.assertEqual(self.w.current_kind, "mail")
        job = self.w._render_job
        self.assertEqual(job.request["op"], "mail")
        from qv.documents import mail_preview
        job.frame(json.dumps(mail_preview.decode(LETTER, ".eml")).encode())
        job.done(True, "")
        shell = self.w._shell
        self.assertIn("Hello!", shell.findChild(QPlainTextEdit).toPlainText())
        shell.activate_mode("Headers")
        self.assertIn("Subject: Hi", shell.findChild(QPlainTextEdit).toPlainText())
        shell.activate_mode("Attachments")
        save = next(b for b in shell.findChildren(QPushButton) if b.text() == "Save Attachment")
        with patch("qv.preview.file_tools.save_copy") as copy:
            save.click()
            job = self.w._render_job
            self.assertEqual(job.request["op"], "mail_attachment")
            job.frame(b"OK")
            copy.assert_called_once_with(self.w, str(path), "letter.txt", b"OK")

    def test_disable_mail(self):
        path = self.root / "file.vcf"
        path.touch()
        with patch.dict(q.SETTINGS, enhanced_previews="off"):
            self.assertNotEqual(self.w.classify(str(path))[0], "mail")

    def test_switch_messages_and_ignore_late_attachment(self):
        from qv.documents import mail_preview
        path = self.root / "inbox.mbox"
        data = b"From a Mon Jan 01 01:00:00 2024\n" + LETTER
        data += b"From b Mon Jan 01 01:20:00 2024\nSubject: Next\n\nWorld"
        path.write_bytes(data)
        self.w.show_files([str(path)])
        job = self.w._render_job
        job.frame(json.dumps(mail_preview.decode(data, ".mbox")).encode())
        job.done(True, "")
        shell = self.w._shell
        messages = shell.body().findChild(QComboBox)
        messages.setCurrentIndex(1)
        self.assertEqual(shell.findChild(QPlainTextEdit).toPlainText(), "World")
        messages.setCurrentIndex(0)
        shell.activate_mode("Attachments")
        save = next(b for b in shell.findChildren(QPushButton) if b.text() == "Save Attachment")
        with patch("qv.preview.file_tools.save_copy") as copy:
            save.click()
            job = self.w._render_job
            messages.setCurrentIndex(1)
            job.frame(b"OK")
            copy.assert_not_called()

    def test_omitted_metadata(self):
        pix = QPixmap(50, 50)
        pix.fill(Qt.red)
        path = str(self.root / "test.jpg")
        pix.save(path)
        with patch.dict(q.SETTINGS, image_metadata=False):
            self.w.show_files([path])
            self.w._display_image(path, pix, "50×50")
        self.assertNotIn("EXIF", self.w._shell.available_modes)
        with patch.dict(q.SETTINGS, enhanced_previews="off"):
            self.w._display_image(path, pix, "50×50")
        self.assertFalse(self.w._shell.available_modes)

    def test_sandboxed_tags(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("needs Pillow")
        from qv.rendering import renderers
        image = Image.new("RGB", (42, 28))
        metadata = image.getexif()
        metadata[274] = 3
        metadata[270] = "Lake"
        path = self.root / "test.jpg"
        image.save(path, exif=metadata)
        with path.open("rb") as file:
            result = renderers.image_metadata(file.fileno(), path.name)
        self.assertEqual(result["tags"]["Orientation"], "3")
        self.assertEqual(result["tags"]["Image Description"], "Lake")


LETTER = b"""Subject: Hi
From: Alice <alice@example.org>
Content-Type: multipart/mixed; boundary=mail

--mail
Content-Type: text/html

<p>Hello!</p><script>unsafe()</script><img src="https://example.org/track">
--mail
Content-Disposition: attachment; filename="../../letter.txt"
Content-Type: text/plain
Content-Transfer-Encoding: base64

T0s=
--mail--
"""


class Mail(unittest.TestCase):
    @unittest.skipUnless(q.find_bwrap(), "requires bubblewrap")
    def test_real_worker(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "test.eml"
        path.write_bytes(LETTER)
        w = q.QuickView()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.pool.shutdown)
        self.addCleanup(w.dismiss)
        with patch.dict(q.SETTINGS, enhanced_previews="on"):
            w.show_files([str(path)])
        for _ in range(200):
            QTest.qWait(15)
            if w._render_job is None:
                break
        self.assertIn("Hello!", w._shell.findChild(QPlainTextEdit).toPlainText())
        w._shell.activate_mode("Attachments")
        save = next(b for b in w._shell.findChildren(QPushButton) if b.text() == "Save Attachment")
        with patch("qv.preview.file_tools.save_copy") as copy:
            save.click()
            for _ in range(200):
                QTest.qWait(15)
                if w._render_job is None:
                    break
            copy.assert_called_once_with(w, str(path), "letter.txt", b"OK")

    def test_mbox_and_attachment(self):
        from qv.documents import mail_preview
        data = b"From a Mon Jan 01 01:00:00 2024\n" + LETTER
        data += b"From b Mon Jan 01 01:20:00 2024\nSubject: Next\n\nHi"
        items = mail_preview.decode(data, ".mbox")
        self.assertEqual([item["title"] for item in items], ["Hi", "Next"])
        self.assertEqual(items[0]["body"].strip(), "Hello!")
        self.assertEqual(items[0]["attachments"][0]["name"], "letter.txt")
        self.assertEqual(mail_preview.attachment(data, ".mbox", 0, 0), b"OK")

    def test_partial_mailbox_skips_incomplete_message(self):
        from qv.documents import mail_preview
        start = b"From a Mon Jan 01 01:00:00 2024\n"
        data = start + LETTER + start + LETTER
        with patch.object(mail_preview, "MAX_BYTES", len(data) - 2):
            self.assertEqual(len(mail_preview.decode(data, ".mbox")), 1)

    def test_long_body_indicates_truncation(self):
        from qv.documents import mail_preview
        data = b"Subject: Long\n\n" + b"x" * (mail_preview.MAX_TEXT + 100)
        item, = mail_preview.decode(data, ".eml")
        self.assertIn("truncated", item["body"].lower())

    def test_contacts_and_events(self):
        from qv.documents import mail_preview
        data = b"BEGIN:VCARD\r\nFN:Jo\r\n hn\r\nTEL;TYPE=CELL:123\r\nEND:VCARD\r\n"
        item, = mail_preview.decode(data, ".vcf")
        self.assertEqual(item["title"], "John")
        self.assertIn("123", item["body"])
        data = b"BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Meet\\, All\nDTSTART:20260504T140000Z\nEND:VEVENT\nEND:VCALENDAR"
        item, = mail_preview.decode(data, ".ics")
        self.assertEqual(item["title"], "Meet, All")
        self.assertIn("2026-05-04 14:00 UTC", item["body"])


if __name__ == "__main__":
    unittest.main()
