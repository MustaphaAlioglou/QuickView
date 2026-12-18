# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.

"""The media controls: the seek bar, the speed menu and mute.

These drive real widgets with a stubbed player, so what they check is the
thing that actually broke — where a click on the timeline lands, and what
goes out over the socket when a control is used.
"""

import os
import sys
from pathlib import Path
import unittest
from unittest.mock import patch
import json
import tempfile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

_app = QApplication.instance() or QApplication([sys.argv[0]])

from qv.app import window as quickview  # noqa: E402
from qv.rendering import renderers


class FakePlayer(quickview.QObject):
    """Stands in for MediaSession, recording what the controls send."""

    def __init__(self, window, path, max_w, max_h, handlers):
        super().__init__(window)
        self.sent = []
        # The controls talk back through these; a test that wants to act
        # like the player reports a position calls one of them.
        self.handlers = handlers

    def send(self, msg):
        self.sent.append(msg)

    def stop(self):
        pass


class MediaControls(unittest.TestCase):
    def setUp(self):
        self.window = quickview.QuickView()
        self.addCleanup(self.window.deleteLater)
        with patch.object(quickview, "MediaSession", FakePlayer), patch.object(quickview, "SandboxJob"):
            self.window.show_media("/does/not/exist.mp4", video=True)
        self.player = self.window.media
        self.buttons = {b.text() or b.accessibleName(): b for b in self.window.findChildren(QPushButton)}
        self.slider = self.window.findChild(quickview.SeekSlider)

    def last(self, kind: str):
        for msg in reversed(self.player.sent):
            if msg.get("t") == kind:
                return msg
        return None


class SeekBar(MediaControls):
    """Clicking the timeline has to seek there, not one page nearer."""

    def setUp(self):
        super().setUp()
        self.slider.setRange(0, 100_000)        # a 100-second clip, in ms
        self.slider.resize(400, 20)

    def click(self, x: int):
        QTest.mouseClick(self.slider, Qt.LeftButton, Qt.NoModifier, QPoint(x, 10))
        return self.slider.value()

    def test_a_click_at_the_start_seeks_to_zero(self):
        self.assertEqual(self.click(0), 0)

    def test_a_click_at_the_end_seeks_to_the_end(self):
        self.assertEqual(self.click(400), 100_000)

    def test_a_click_in_the_middle_lands_in_the_middle(self):
        # Not exact: the handle has width, so the usable travel is a little
        # shorter than the groove. Within a percent of the clip is right.
        self.assertAlmostEqual(self.click(200), 50_000, delta=1_500)

    def test_a_click_sends_a_seek(self):
        self.click(300)
        self.assertEqual(self.last("seek")["position"], self.slider.value())

    def test_keyboard_seeks_once_without_echoing_playback_updates(self):
        self.player.handlers["position"]({"position": 42_000})
        QTest.keyClick(self.slider, Qt.Key_Home)
        self.assertEqual(self.player.sent, [{"t": "seek", "position": 0}])
        self.assertEqual(self.window._media_controls["state"]["position"], 0)

    def test_a_click_is_not_a_page_step(self):
        # The bug this fixes: the default groove is a page-step control, so
        # a click near the end moved the handle by pageStep and no further.
        self.click(360)
        self.assertGreater(self.slider.value(), 80_000)

    def test_the_player_does_not_fight_a_drag(self):
        # While the handle is held, position reports are the player saying
        # where it still is; writing them back yanks the handle away. This
        # has to go through the handler the session actually calls — setting
        # the slider directly would pass with the guard deleted.
        self.slider.setSliderDown(True)
        self.slider.setValue(90_000)
        self.player.handlers["position"]({"position": 5_000})
        self.assertEqual(self.slider.value(), 90_000)

    def test_a_position_report_moves_the_handle_once_the_drag_ends(self):
        self.slider.setSliderDown(False)
        self.player.handlers["position"]({"position": 5_000})
        self.assertEqual(self.slider.value(), 5_000)

    def test_the_readout_follows_the_handle_mid_drag(self):
        # The guard above is on the slider write only: freezing the elapsed
        # time as well leaves a long drag with no clue where it will land.
        self.player.handlers["meta"]({"duration": 100_000})
        self.slider.setSliderDown(True)
        self.slider.setValue(90_000)
        self.player.handlers["position"]({"position": 5_000})
        self.assertIn("1:30", self.readout().text())

    def readout(self):
        for label in self.window.findChildren(QLabel):
            if "/" in label.text():
                return label
        self.fail("no elapsed-time readout")


class SpeedMenu(MediaControls):
    def test_every_rate_is_offered_slowest_first(self):
        menu = self.buttons["1×"].menu()
        self.assertEqual(
            [a.text() for a in menu.actions()],
            ["0.25×", "0.5×", "0.75×", "1×", "1.25×", "1.5×", "2×"],
        )

    def test_choosing_a_rate_sends_it_and_relabels_the_button(self):
        button = self.buttons["1×"]
        for action in button.menu().actions():
            if action.text() == "1.25×":
                action.trigger()
        self.assertEqual(button.text(), "1.25×")
        self.assertEqual(self.last("rate")["rate"], 1.25)

    def test_only_the_chosen_rate_is_ticked(self):
        button = self.buttons["1×"]
        for action in button.menu().actions():
            if action.text() == "0.5×":
                action.trigger()
        ticked = [a.text() for a in button.menu().actions() if a.isChecked()]
        self.assertEqual(ticked, ["0.5×"])

    def test_the_button_fits_the_widest_label_it_can_show(self):
        button = self.buttons["1×"]
        for rate in quickview.PLAYBACK_RATES:
            button.setText(f"{rate:g}×")
            self.assertLessEqual(
                button.sizeHint().width(), button.width(),
                f"{rate:g}× does not fit",
            )


class MuteButton(MediaControls):
    def test_muting_and_unmuting_both_report(self):
        button = self.buttons["Mute"]
        button.click()
        self.assertEqual(button.accessibleName(), "Unmute")
        self.assertIs(self.last("mute")["muted"], True)
        button.click()
        self.assertEqual(button.accessibleName(), "Mute")
        self.assertIs(self.last("mute")["muted"], False)


class ControlRow(MediaControls):
    """The buttons are sized by hand, so the sizes are worth pinning."""

    def test_icon_buttons_have_no_text_and_follow_playback(self):
        for name in ("Pause", "Loop", "Mute"):
            button = self.buttons[name]
            self.assertFalse(button.icon().pixmap(16).isNull())
            self.assertEqual(button.text(), "")
        play = self.buttons["Pause"]
        play.click()
        self.assertEqual(play.accessibleName(), "Play")
        play.click()
        self.assertEqual(play.accessibleName(), "Pause")
        self.player.handlers["eof"]()
        self.assertEqual(play.accessibleName(), "Play")

    def test_the_whole_row_shares_one_height(self):
        heights = {self.buttons[t].height() for t in ("Pause", "1×", "Loop", "Mute")}
        self.assertEqual(heights, {quickview.MEDIA_BUTTON_H})


class MediaDetails(unittest.TestCase):
    def test_cover_replaces_audio_icon_and_is_not_a_video_stream(self):
        w = quickview.QuickView()
        self.addCleanup(w.deleteLater)
        w.current_path, w.current_kind = "a.mp3", "audio"
        with patch.object(quickview, "MediaSession", FakePlayer), patch.object(quickview, "SandboxJob") as job:
            w.show_media(w.current_path, video=False)
            cover = quickview.QImage(60, 60, quickview.QImage.Format_RGB32)
            cover.fill(Qt.red)
            w.media.handlers["frame"](cover)
            art = w._shell.findChild(QLabel, "albumArt")
            self.assertEqual(art.pixmap().toImage().pixelColor(0, 0), Qt.red)
            streams = [dict(type="audio", codec="MP3"),
                       dict(type="video", codec="Motion JPEG", attached_pic=True, width=600, height=600)]
            job.call_args.args[3](json.dumps(dict(streams=streams)).encode())
            labels = [label.text() for label in w._shell.findChildren(QLabel)]
            self.assertIn("Cover Art", labels)
            self.assertNotIn("Resolution", labels)

    def test_format_respects_container_brand(self):
        for brand, name, expected in (("isom", "clip.mp4", "MP4"), ("qt  ", "clip.mp4", "MOV"),
                                      ("M4A ", "song.m4a", "M4A"), ("", "clip.mp4", "MP4")):
            fmt = {"format_long_name": "QuickTime / MOV", "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
                   "tags": {"major_brand": brand}}
            with tempfile.TemporaryFile() as f, patch("subprocess.run") as run, patch("os.path.exists", return_value=True):
                run.return_value.returncode = 0
                run.return_value.stdout = json.dumps({"format": fmt}).encode()
                self.assertEqual(renderers.probe_media(f.fileno(), name)["format"], expected)

    def test_metadata_precedes_stream_details_and_video_has_a_descriptive_label(self):
        for kind, path, fmt in (("audio", "a.mp3", "MP3"), ("video", "v.mp4", "MP4")):
            w = quickview.QuickView()
            self.addCleanup(w.deleteLater)
            w.current_path, w.current_kind = path, kind
            with patch.object(quickview, "MediaSession", FakePlayer), patch.object(quickview, "SandboxJob") as job:
                w.show_media(path, video=kind == "video")
                stream = dict(type=kind, codec="H.264" if kind == "video" else "MP3", language="und")
                if kind == "video":
                    stream.update(width=1920, height=1080, fps=60)
                info = dict(format=fmt, duration=120, streams=[stream], artist="Artist Name", track="5",
                            title="Song Name", date="2022", genre="Rock")
                job.call_args.args[3](json.dumps(info).encode())
            _app.sendPostedEvents(None, quickview.QEvent.DeferredDelete)
            labels = [label.text() for label in w._shell.inspector.findChildren(QLabel)]
            if kind == "video":
                stats = [label.text() for label in w._shell.bar.findChildren(QLabel)]
                self.assertIn("1920 × 1080", stats)
                self.assertIn("60 fps", stats)
            self.assertIn(fmt, labels)
            self.assertNotIn("Undetermined", labels)
            self.assertNotIn("Track 1", labels)
            self.assertIn(kind.title(), labels)
            for tag in ("Artist Name", "5", "2022", "Rock"):
                self.assertLess(labels.index(tag), labels.index("Codec"))


if __name__ == "__main__":
    unittest.main()
