"""Gallery and media preferences through preview windows."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QLabel

from qv.app import window as q
from qv.desktop import config
from tests.media.test_media import FakePlayer
from tests.support.qt import Job, app


class GalleryMedia(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.root = Path(tmp.name)
        self.addCleanup(tmp.cleanup)
        for guard in (
            patch.object(q, "SandboxJob", Job),
            patch.object(q, "MediaSession", FakePlayer),
            patch.object(q.media_tools, "command", return_value=["ffmpeg"]),
            patch.dict(q.SETTINGS, privacy_mode="off", enhanced_previews="on"),
        ):
            guard.start()
            self.addCleanup(guard.stop)
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.pool.shutdown)
        self.addCleanup(self.w.dismiss)

    def media(self, video):
        self.w.current_kind = "video" if video else "audio"
        self.w.current_path = str(self.root / ("test.mp4" if video else "test.mp3"))
        self.w.show_media(self.w.current_path, video)
        self.w.show()
        app.processEvents()
        return self.w._shell

    def test_video_settings_and_contact_sheet(self):
        q.SETTINGS.update(
            video_thumbnails="off",
            subtitle_colour="yellow",
            subtitle_size=29,
            subtitle_opacity=50,
            storyboard_columns=2,
            storyboard_interval=4,
        )
        shell = self.media(True)
        self.assertIsNone(shell.findChild(QLabel, "thumbnail"))
        self.w.media.handlers["subtitle"]({"text": "Hi"})
        subtitle = shell.findChild(QLabel, "subtitle")
        self.assertEqual(subtitle.font().pixelSize(), 29)
        self.assertEqual(subtitle.palette().windowText().color(), QColor("yellow"))
        self.assertIn("128", subtitle.styleSheet())
        with patch.object(q.media_tools.Analysis, "_frame_at"):
            shell.activate_mode("Storyboard")
            self.w.media.handlers["meta"]({"duration": 15000})
            sheet = shell.findChild(q.media_tools.Analysis)
            self.assertEqual(sheet.positions, [0, 4000, 8000, 12000])
            self.assertGreater(sheet._tile(2).y(), sheet._tile(0).y())

    def test_waveform_switch_and_blurred_art(self):
        q.SETTINGS.update(artwork_blur=20, audio_waveform="off")
        shell = self.media(False)
        self.assertIsNone(shell.findChild(QLabel, "waveform"))
        art = shell.findChild(QLabel, "albumArt")
        cover = QPixmap(20, 20)
        cover.fill(Qt.red)
        art.setPixmap(cover)
        pixel = art.grab().toImage().pixelColor(2, 2)
        self.assertGreater(pixel.red(), pixel.blue() + 15)

    def test_checkerboard_and_fullscreen_photo_inspector(self):
        q.SETTINGS.update(
            image_background="checker",
            checker_theme="dark",
            checker_size=19,
            image_overlay="on",
        )
        path = str(self.root / "file.png")
        Path(path).touch()
        self.w.show_files([path])
        pix = QPixmap(20, 20)
        pix.fill(Qt.transparent)
        self.w._display_image(path, pix, "20 × 20")
        view = self.w._shell.image_tools.view
        brush = view.backgroundBrush().textureImage()
        self.assertEqual(brush.width(), 38)
        self.assertLess(brush.pixelColor(0, 0).lightness(), 140)
        label = view.findChild(QLabel, "photoOverlay")
        self.assertTrue(label.isHidden())
        self.w.toggle_fullscreen()
        self.assertFalse(label.isHidden())
        self.assertIn("20 × 20", label.text())
        self.w.toggle_fullscreen()
        self.assertTrue(label.isHidden())

    def test_settings_save_gallery_media_and_images(self):
        from qv.app.settings import Settings

        with patch.object(config, "CONFIG_FILE", str(self.root / "settings")):
            dlg = Settings()
            self.addCleanup(dlg.deleteLater)
            for name in (
                "folder_mode",
                "folder_labels",
                "folder_badges",
                "folder_git",
                "folder_covers",
                "folder_remember",
                "slideshow_seconds",
                "audio_waveform",
                "video_thumbnails",
                "artwork_blur",
                "storyboard_columns",
                "storyboard_interval",
                "subtitle_colour",
                "subtitle_size",
                "subtitle_opacity",
                "checker_size",
                "checker_theme",
                "image_overlay",
            ):
                self.assertIn(name, dlg.fields)
            dlg.fields["folder_mode"].setCurrentText("Masonry")
            dlg.fields["artwork_blur"].setValue(34)
            dlg.fields["subtitle_size"].setValue(33)
            self.assertIn("33px", dlg.findChild(QLabel, "subtitleSample").styleSheet())
            dlg.fields["checker_size"].setValue(22)
            dlg.save()
            loaded = config.load(config.CONFIG_FILE)
            self.assertEqual(loaded["artwork_blur"], 34)
            self.assertEqual(loaded["folder_mode"], "masonry")
            self.assertEqual(loaded["checker_size"], 22)

    def photos(self):
        for name in ["a.jpg", "b.png", "secret.png", "readme.txt"]:
            (self.root / name).write_bytes(b"x" * 20)
        q.SETTINGS.update(
            sensitive_files="secret*", folder_badges="on", folder_labels="size"
        )
        self.w.show_files([str(self.root)])
        app.processEvents()
        return self.w._shell

    def test_thumbnail_presets_badges_and_filmstrip_slideshow(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QComboBox, QPushButton

        shell = self.photos()
        grid = self.w._folder_view
        self.assertNotIn("secret.png", self.w._thumb_job.request["names"])
        preset = shell.findChild(QComboBox, "gallerySize")
        preset.setCurrentText("XL")
        self.assertEqual(grid.iconSize().width(), 224)
        self.assertIn("20 bytes", grid.item(0).data(Qt.AccessibleDescriptionRole))
        self.assertIn("JPG", grid.item(0).data(Qt.AccessibleDescriptionRole))
        QTest.keyClick(grid, Qt.Key_F5)
        self.assertEqual(shell.current_mode, "Filmstrip")
        strip = self.w._folder_view
        self.assertFalse(strip.isWrapping())
        button = next(
            b
            for b in shell.findChildren(QPushButton)
            if b.accessibleName() == "Slideshow (F5)"
        )
        self.assertTrue(button.isChecked())
        self.assertEqual(button.objectName(), "barBtn")
        QTest.qWait(250)
        self.assertTrue(shell.findChild(q.QWidget, "filmPreview").isVisible())
        timer = shell.findChild(q.QTimer, "slideTimer")
        self.assertTrue(timer.isActive())
        timer.timeout.emit()
        self.assertEqual(strip.currentItem().text(), "b.png")
        timer.timeout.emit()
        self.assertEqual(strip.currentItem().text(), "a.jpg")
        QTest.keyClick(strip, Qt.Key_F5)
        self.assertFalse(timer.isActive())

    def test_auto_mode_counts_only_listed_files(self):
        self.w.FOLDER_MAX_LISTED = 2
        self.w._folder_mode = "Auto"
        for index in range(3):
            (self.root / str(index)).mkdir()
        self.w.show_files([str(self.root)])
        self.assertEqual(self.w._shell.current_mode, "List")

    def test_masonry_uses_real_thumbnail_ratios(self):
        from PySide6.QtCore import QBuffer
        from PySide6.QtTest import QTest

        for i in range(20):
            (self.root / f"z{i}.txt").touch()
        shell = self.photos()
        shell.activate_mode("Masonry")
        self.assertEqual(shell.current_mode, "Masonry")
        grid = self.w._folder_view
        for w, h in ((110, 50), (50, 110)):
            pix = QPixmap(w, h)
            pix.fill(Qt.cyan)
            data = QBuffer()
            data.open(QBuffer.WriteOnly)
            pix.save(data, "PNG")
            self.w._thumb_job.frame(bytes(data.data()))
        QTest.qWait(120)
        rectangles = [grid.visualItemRect(grid.item(i)) for i in range(grid.count())]
        self.assertLess(rectangles[0].height(), rectangles[1].height())
        first_col = [rect for rect in rectangles if rect.x() == rectangles[0].x()]
        self.assertEqual(first_col[1].y(), first_col[0].bottom() + 1)
        self.assertLessEqual(
            max(r.bottom() for r in rectangles),
            grid.verticalScrollBar().maximum() + grid.viewport().height(),
        )
        for i, rect in enumerate(rectangles):
            self.assertTrue(rect.isValid())
            self.assertEqual(grid.itemAt(rect.center()), grid.item(i))
            self.assertFalse(
                any(other.intersects(rect) for other in rectangles[i + 1 :])
            )

    def test_independent_folder_layouts_and_privacy(self):
        from PySide6.QtWidgets import QSlider

        folder = self.root / "sub"
        folder.mkdir()
        q.SETTINGS.update(folder_remember="on")
        shell = self.photos()
        shell.activate_mode("List")
        shell.zoom.findChild(QSlider).setValue(150)
        self.w.show_files([str(folder)])
        self.assertEqual(self.w._shell.current_mode, "Grid")
        self.w._shell.activate_mode("Tree")
        self.w.show_files([str(self.root)])
        self.assertEqual(self.w._shell.current_mode, "List")
        self.assertEqual(self.w._folder_zoom, 150)
        q.SETTINGS.update(privacy_mode="on")
        self.w.show_files([str(self.root)])
        self.assertEqual(self.w._shell.current_mode, "Grid")
        self.assertEqual(self.w._folder_zoom, 100)

    def test_cover_mosaic_refuses_hidden_and_symlinked_images(self):
        import os

        from qv.rendering import renderers

        d = self.root / "album"
        d.mkdir()
        pix = QPixmap(15, 15)
        pix.fill(Qt.green)
        pix.save(str(self.root / "secret.png"))
        pix.save(str(d / ".hidden.png"))
        (d / "alias.png").symlink_to(self.root / "secret.png")
        (self.root / "link").symlink_to(d)
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)

        def covers():
            return list(
                renderers.folder_thumbs(fd, ["album", "link"], 128, covers=True)
            )

        self.assertEqual(covers(), [None, None])
        for i, colour in enumerate([Qt.red, Qt.blue, Qt.yellow, Qt.cyan]):
            pix.fill(colour)
            pix.save(str(d / f"{i}.png"))
        mosaic, link = covers()
        self.assertIsNone(link)
        decoded = q.QImage.fromData(mosaic)
        self.assertEqual(decoded.width(), 128)
        self.assertEqual(
            len({decoded.pixelColor(x, y).name() for x in (32, 96) for y in (32, 96)}),
            4,
        )
        q.SETTINGS.update(folder_covers="on")
        self.w.show_files([str(self.root)])
        self.assertIn("album", self.w._thumb_job.request["names"])
        self.assertTrue(self.w._thumb_job.request["covers"])

    def test_sandboxed_git_badges_on_changed_files(self):
        import subprocess

        from PySide6.QtTest import QTest

        if not q.find_bwrap():
            self.skipTest("Git sandbox unavailable")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        q.SETTINGS.update(folder_git="on", project_preview="on")
        self.photos()
        item = self.w._folder_view.item(0)
        for _ in range(100):
            QTest.qWait(25)
            if "Untracked" in item.toolTip():
                break
        self.assertIn("Untracked", item.toolTip())

    def test_filmstrip_and_compare_exclude_sensitive_files(self):
        self.photos()
        image = str(self.root / "a.jpg")
        self.assertNotIn(
            str(self.root / "secret.png"), q.image_tools._neighbours(image)
        )
        self.w.selection = [image, str(self.root / "secret.png")]
        self.w.current_kind = "image"
        self.w.current_path = image
        self.w._display_image(image, QPixmap(22, 22), "22 × 22")
        self.assertNotIn("Compare Images", dict(q.image_tools.actions(self.w, image)))
        self.w._shell.image_tools.toggle_strip()
        self.assertIsNone(self.w._shell.image_tools.strip)

    def test_dock_resizes_with_sidebar(self):
        q.SETTINGS.update(folder_preview="on")
        shell = self.photos()
        shell.set_side_width(330)
        preview = shell.findChild(q.QWidget, "selectionPreview")
        self.assertEqual(preview.width(), 330)
