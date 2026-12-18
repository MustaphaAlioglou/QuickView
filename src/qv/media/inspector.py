"""Optional playback controls and timestamped views for the current preview."""
from bisect import bisect_right
import json
from pathlib import Path
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)


def _lyrics(value):
    lines = value[:65536].splitlines()[:3000]
    times = re.compile(r"\[(\d{1,3}):([0-5]?\d(?:\.\d{1,3})?)\]")
    offset = re.search(r"\[offset:([+-]?\d{1,6})\]", value, re.I)
    correction = int(offset[1]) if offset else 0
    rows = []
    for line in lines:
        stamps = times.findall(line)[:8]
        if stamps:
            lyric = times.sub("", line).strip()
            for minute, second in stamps:
                ms = round((int(minute) * 60 + float(second)) * 1000) - correction
                rows.append([max(0, ms), lyric[:512]])
    return sorted(rows)[:3000] or [[None, line[:512]] for line in lines]


def _request(window, shell, kind, stream, callback, *, path=None):
    from qv.app.window import SandboxJob
    jobs = shell.media_jobs
    if previous := jobs.pop(kind, None):
        previous.cancel()
    payload = []

    def done(ok, error):
        if window._shell is shell and jobs.get(kind) is task:
            jobs.pop(kind)
            data = payload[0] if ok and payload else None
            if data and kind != "cover":
                try:
                    data = json.loads(data)
                except (ValueError, RecursionError):
                    data = None
            callback(data)

    task = jobs[kind] = SandboxJob(window.pool, path or window.current_path,
                                  dict(op="av_info", kind=kind, stream=stream),
                                  payload.append, done, window)


def _picker(shell, title, name, labels):
    box = QComboBox()
    box.setObjectName(name)
    box.setAccessibleName(title)
    box.setToolTip(title)
    box.setMaximumWidth(200)
    box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    box.addItems(labels)
    box.setStyleSheet(
        "QComboBox { background: %(btn)s; color: %(text)s; border: 1px solid %(line)s; "
        "border-radius: 5px; padding: 4px; }"
        "QComboBox QAbstractItemView { background: %(bg_alt)s; color: %(text)s; "
        "selection-background-color: %(accent)s; selection-color: %(accent_text)s; }" % shell.theme)
    return box


def seek(window, position):
    controls = window._media_controls
    controls["seek"](int(position))
    window._shell.activate_mode("Play")


class Cues(QTableWidget):
    def __init__(self, window):
        super().__init__(0, 2)
        self.window = window
        self.positions = []
        self.setObjectName("cueTable")
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setShowGrid(False)
        self.verticalHeader().hide()
        self.horizontalHeader().hide()
        self.horizontalHeader().setStretchLastSection(True)
        self.setColumnWidth(0, 90)
        self.setStyleSheet("QTableWidget::item { padding: 4px 10px; }")
        self.cellClicked.connect(self.jump)
        self.cellActivated.connect(self.jump)
        self.track = None
        self.captions = []

    def load_track(self, shell, track):
        if track == self.track:
            return
        self.track = track
        self.captions = []
        self.populate([[None, "Reading subtitles…"]])

        def show(rows):
            self.captions = rows or []
            self.populate([r[:2] for r in self.captions])
            self.sync(self.window._media_controls["state"]["position"])

        _request(self.window, shell, "transcript", track, show)

    def jump(self, row, _col):
        if self.positions:
            self.window._media_controls["seek"](self.positions[row])

    def sync(self, position):
        if not self.positions:
            return
        i = bisect_right(self.positions, position) - 1
        if self.captions and self.window._shell.subtitle_track == self.track:
            label = self.window._media_controls["subtitle"]
            text = self.captions[i][1] if i >= 0 and self.captions[i][2] > position else ""
            label.setText(text)
            label.setVisible(bool(text))
        if not self.isHidden():
            if i != self.currentRow():
                self.setCurrentCell(i, 1)
                if i >= 0:
                    self.scrollToItem(self.item(i, 1))

    def populate(self, rows):
        if not rows:
            rows = [[None, "No text available for this track."]]
        self.setRowCount(len(rows))
        self.positions = [ms for ms, _ in rows] if rows[0][0] is not None else []
        self.setColumnHidden(0, not self.positions)
        for index, (ms, line) in enumerate(rows):
            if self.positions:
                self.setItem(index, 0, QTableWidgetItem(self.window._clock(ms / 1000)))
            self.setItem(index, 1, QTableWidgetItem(line))
        if not self.isHidden():
            self.resizeRowsToContents()
            self.sync(self.window._media_controls["state"]["position"])

    def showEvent(self, event):
        super().showEvent(event)
        shell = self.window._shell
        if not shell or not self.window._media_controls:
            return
        if self.window.current_kind == "video":
            track = max(0, shell.subtitle_track)
            self.load_track(shell, track)
        self.resizeRowsToContents()
        self.sync(self.window._media_controls["state"]["position"])


def configure(window, shell, tree, controls, info, video, tracks, attachments, settings):
    """Keep secondary playback choices above the stream table, off the play surface."""
    panel = QWidget()
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(0, 0, 0, 0)
    row = QHBoxLayout()
    row.setContentsMargins(12, 8, 12, 4)
    layout.addLayout(row)
    shell.media_jobs = {}
    shell.subtitle_track = -1

    def choose(kind, index):
        if kind == "subtitle":
            shell.subtitle_track = index
            controls["subtitle"].clear()
            controls["subtitle"].hide()
            if controls["command"] and index >= 0:
                shell.cues.load_track(shell, index)
        window.media.send({"t": kind, "index": index})

    video_view = controls["subtitle"] is not None
    audio_index = 0
    for kind, title in (("audio", "Audio"), ("subtitle", "Subtitles")):
        choices = [s for s in tracks if s["type"] == kind]
        if not choices or (kind == "subtitle" and not video_view):
            continue
        labels = [f"{title} {i} · " + (window._language(st.get("language")) or st.get("title")
                  or window._short_codec(st.get("codec"))) for i, st in enumerate(choices, 1)]
        if kind == "subtitle":
            labels.insert(0, "Subtitles Off")
            shell.subtitle_track = 0 if settings.get("media_subtitles") == "on" else -1
            if controls["command"]:
                shell.set_mode_visible("Transcript", True)
            if controls["command"] and shell.subtitle_track >= 0:
                shell.cues.load_track(shell, shell.subtitle_track)
        else:
            audio_index = next((i for i, st in enumerate(choices) if st.get("default")), 0)
            if len(choices) == 1:
                continue
        picker = _picker(shell, title, kind + "Track", labels)
        picker.setCurrentIndex(shell.subtitle_track + 1 if kind == "subtitle" else audio_index)
        picker.currentIndexChanged.connect(lambda i, k=kind: choose(k, i - int(k == "subtitle")))
        row.addWidget(picker, 1)

    if not video_view:
        _lyrics_view(window, shell, info)
    _frame_controls(controls, video_view, video)
    covers = [s for s in attachments if s.get("attached_pic") and isinstance(s.get("index"), int)]
    if controls["command"] and settings.get("media_artwork") == "on" and covers and (video_view or len(covers) > 1):
        labels = [s.get("title") or f"Artwork {n}" for n, s in enumerate(covers, 1)]
        if video_view:
            labels.insert(0, "Show Artwork…")
            art = QLabel()
            art.setObjectName("videoCover")
            art.setAccessibleName("Video Artwork")
            art.setAlignment(Qt.AlignCenter)
            art.hide()
            layout.addWidget(art)
        else:
            art = controls["art"]
        picker = _picker(shell, "Artwork", "coverPicker", labels)
        picker.setMinimumWidth(144)
        if video_view:
            row.addWidget(picker)
        else:
            controls["art_layout"].addWidget(picker, 0, Qt.AlignCenter)

        def cover(data):
            if data and len(data) == 640 * 640 * 4:
                image = QImage(data, 640, 640, QImage.Format_RGBA8888)
                pix = QPixmap.fromImage(image)
                if video_view:
                    pix = pix.scaled(192, 192, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    art.show()
                art.setPixmap(pix)
            else:
                window.notify("Artwork unavailable", "error")

        def select_cover(i):
            if video_view:
                art.hide()
                if i == 0:
                    if previous := shell.media_jobs.pop("cover", None):
                        previous.cancel()
                    controls.pop("art_stream", None)
                    return
                i -= 1
            controls["art_stream"] = covers[i]["index"]
            _request(window, shell, "cover", controls["art_stream"], cover)

        picker.currentIndexChanged.connect(select_cover)

    _loudness_controls(window, shell, controls, tracks, audio_index, row, layout, panel)
    _scene_controls(window, shell, controls, video_view, video, row, layout)
    if not row.count():
        row.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(tree, 1)
    return panel


def _scene_controls(window, shell, controls, video_view, video, row, layout):
    if controls["command"] and video_view and video:
        detect = QPushButton("Scenes")
        detect.setObjectName("openBtn")
        detect.setToolTip("Find scene changes in the first two minutes")
        row.addWidget(detect)
        scenes = _picker(shell, "Scene Changes", "scenePicker", [])
        scenes.setMinimumWidth(184)
        scenes.hide()
        layout.addWidget(scenes, 0, Qt.AlignCenter)

        def show_scenes(times):
            scenes.clear()
            if times:
                count = "1 Cut" if len(times) == 1 else f"{len(times)} Cuts"
                scenes.addItem(f"{count} · First 2 min")
                for ms in times:
                    scenes.addItem(window._clock(ms / 1000) + f".{ms % 1000:03d}", ms)
            else:
                scenes.addItem("No Cuts Found" if times == [] else "Analysis Unavailable")
            scenes.show()
            detect.hide()

        def analyse_scenes():
            detect.setEnabled(False)
            detect.setText("Scanning…")
            _request(window, shell, "scenes", 0, show_scenes)

        scenes.activated.connect(lambda i: seek(window, scenes.itemData(i)) if i else None)
        detect.clicked.connect(analyse_scenes)


def _loudness_controls(window, shell, controls, tracks, audio_index, row, layout, panel):
    if controls["command"] and any(st["type"] == "audio" for st in tracks):
        button = QPushButton("Loudness")
        button.setObjectName("openBtn")
        button.setToolTip("Measure the first two minutes of the selected audio stream")
        row.addWidget(button)
        result = QLabel()
        result.setWordWrap(True)
        result.setTextFormat(Qt.PlainText)
        result.setAlignment(Qt.AlignCenter)
        result.hide()
        layout.addWidget(result)

        def display(stats):
            button.setEnabled(True)
            text = "   ·   ".join(f"{k}  {v}" for k, v in stats.items()) if stats else "Analysis unavailable"
            result.setText(f"Audio {measured[0] + 1}   ·   Up to 2 min\n{text}".replace(" dB", "\u00a0dB"))
            result.show()

        measured = [0]

        def analyse():
            button.setEnabled(False)
            result.setText("Measuring…")
            result.show()
            audio = panel.findChild(QComboBox, "audioTrack")
            measured[0] = audio.currentIndex() if audio else audio_index
            _request(window, shell, "loudness", measured[0], display)

        button.clicked.connect(analyse)


def _frame_controls(controls, video_view, video):
    if video_view and (fps := video.get("fps")) and 0.1 <= fps <= 1000:
        def step(direction):
            state = controls["state"]
            if state["playing"]:
                controls["toggle"]()
            target = round(state["position"] + direction * 1000 / fps)
            controls["seek"](max(0, min(target, state["duration"])))

        for slot, direction, name, icon in (
            (1, -1, "Previous Frame", "step-back"),
            (2, 1, "Next Frame", "step-forward"),
        ):
            button = QPushButton()
            button.setObjectName("tocBtn")
            button.setFixedSize(28, 28)
            controls["icon"](button, name, icon)
            button.clicked.connect(lambda _, d=direction: step(d))
            controls["buttons"].insertWidget(slot, button)


def _lyrics_view(window, shell, info):
    def load_lyrics(value):
        if value:
            shell.cues.populate(_lyrics(value))
            shell.set_mode_visible("Lyrics", True)

    load_lyrics(info.get("lyrics"))
    if not shell.cues.positions and window.current_path:
        path = Path(window.current_path).with_suffix(".lrc")
        try:
            if not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= 65536:
                _request(window, shell, "lrc", 0, load_lyrics, path=str(path))
        except OSError:
            pass
