"""Sandboxed audio and video tools. FFmpeg sees only the inherited media descriptor."""
import os
from pathlib import Path
import tempfile

from PySide6.QtCore import QEvent, QPoint, QProcess, QRect, QTimer, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QInputDialog, QLabel,
    QLineEdit, QProgressDialog, QWidget,
)


from qv.preview.image_views import ImageCanvas


def subtitle_style(size, colour, opacity):
    return (f"background: rgba(0, 0, 0, {round(opacity * 255 / 100)}); color: {colour}; "
            f"font-size: {size}px; padding: 4px;")


class AlbumArt(ImageCanvas):
    def __init__(self, pix, blur):
        super().__init__(pix)
        self.blur = blur
        self.backdrop = None

    def setPixmap(self, pix):
        if self.blur:
            # Downsample once per cover and let Qt interpolate the background.
            side = max(5, 160 // self.blur)
            self.backdrop = pix.scaled(side, side, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        super().setPixmap(pix)

    def paintEvent(self, event):
        if self.backdrop:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.setOpacity(0.52)
            painter.drawPixmap(self.rect(), self.backdrop)
            painter.end()
        super().paintEvent(event)


def command(bwrap, sandbox_flags):
    if not bwrap or not Path("/usr/bin/ffmpeg").is_file():
        return []
    return sandbox_flags(bwrap) + [
        "--", "/usr/bin/ffmpeg", "-nostdin", "-v", "error", "-threads", "2",
        "-protocol_whitelist", "fd", "-fd", "0",
    ]


class _FramePreview(QLabel):
    """Get fixed-size pixels, never encoded images, from the sandbox."""

    def __init__(self, path, cmd, parent=None):
        super().__init__(parent)
        self.cmd = cmd
        self.process = QProcess(self)
        self.process.setStandardInputFile(path)
        self.process.setStandardErrorFile(QProcess.nullDevice())
        self.process.finished.connect(self._finished)
        self.destroyed.connect(self.process.kill)
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(self.process.kill)

    def _run(self, inputs, filters):
        self.deadline.start(10000)
        self.process.start(self.cmd[0], self.cmd[1:] + inputs + ["-i", "fd:"] + filters + [
            "-frames:v", "1", "-pix_fmt", "rgba", "-f", "rawvideo", "pipe:1"])

    def _frame_at(self, position):
        w, h = self.size_px
        self._run(["-ss", str(position / 1000)], [
            "-map", "0:V:0", "-vf",
            f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"])

    def _finished(self, code, status):
        self.deadline.stop()
        payload = bytes(self.process.readAllStandardOutput())
        w, h = self.size_px
        if code or status != QProcess.NormalExit or len(payload) != w * h * 4:
            self._receive(None)
        else:
            self._receive(QPixmap.fromImage(QImage(payload, w, h, QImage.Format_RGBA8888)))


class Analysis(_FramePreview):
    """Render only when requested, with at most one seek or spectrum in flight."""

    def __init__(self, path, cmd, slider, video, shell, columns=3, interval=0):
        super().__init__(path, cmd)
        self.slider, self.video, self.shell = slider, video, shell
        self.size_px = (320, 180) if video else (960, 400)
        self.frames = []
        self.complete = False
        self.positions = []
        self.columns, self.interval = columns, interval * 1000
        self.setAlignment(Qt.AlignCenter)
        self.setText("Waiting for duration…")
        self.setAccessibleName("Storyboard" if video else "Spectrogram")
        self.process.errorOccurred.connect(self._error)
        slider.rangeChanged.connect(self._next)

    def _error(self, error):
        if error == QProcess.FailedToStart:
            self._receive(None)

    def showEvent(self, event):
        super().showEvent(event)
        self._next()

    def _next(self):
        if self.complete or not self.isVisible() or self.process.state() != QProcess.NotRunning:
            return
        duration = self.slider.maximum()
        if not duration:
            return
        if self.video:
            if not self.positions:
                count = self.columns ** 2
                if self.interval:
                    self.positions = list(range(0, duration, self.interval)[:count])
                else:
                    self.positions = [round(duration * (i + 0.5) / count) for i in range(count)]
                self.setToolTip("Click a frame to seek")
                self.setCursor(Qt.PointingHandCursor)
            self._frame_at(self.positions[len(self.frames)])
        else:
            # Limit showspectrumpic's whole-stream sample buffer.
            self._run([], ["-filter_complex",
                "[0:a:0]atrim=end=600,aformat=sample_rates=22050:channel_layouts=mono,"
                "showspectrumpic=s=960x400:legend=0:scale=log:fscale=log:color=intensity"])
        self.setText("Rendering…")

    def _receive(self, pix):
        self.frames.append(pix)
        self.complete = (not self.video or len(self.frames) == len(self.positions)
                         or (pix is None and len(self.frames) == 1))
        if self.complete and not any(self.frames):
            self.setText("Preview unavailable")
        self.update()
        if not self.complete:
            QTimer.singleShot(0, self, self._next)

    def _tile(self, i):
        columns = self.columns
        rows = max(1, (len(self.positions) + columns - 1) // columns)
        return QRect(self.width() * (i % columns) // columns, self.height() * (i // columns) // rows,
                     self.width() // columns, self.height() // rows).adjusted(3, 3, -3, -3)

    def paintEvent(self, event):
        if not any(self.frames):
            return super().paintEvent(event)
        paint = QPainter(self)
        paint.setRenderHint(QPainter.SmoothPixmapTransform)
        if self.video:
            for i, pix in enumerate(self.frames):
                if not pix:
                    continue
                cell = self._tile(i)
                box = QRect(QPoint(), pix.size().scaled(cell.size(), Qt.KeepAspectRatio))
                box.moveCenter(cell.center())
                paint.drawPixmap(box, pix)
                secs = self.positions[i] // 1000
                label = f"{secs // 60}:{secs % 60:02d}"
                stamp = QRect(box.x(), box.y(), paint.fontMetrics().horizontalAdvance(label) + 12, 22)
                paint.fillRect(stamp, QColor(0, 0, 0, 180))
                paint.setPen(Qt.white)
                paint.drawText(stamp, Qt.AlignCenter, label)
        else:
            paint.drawPixmap(self.rect().adjusted(14, 25, -14, -35), self.frames[0])
            secs = min(600, self.slider.maximum() // 1000)
            paint.setPen(QColor(self.shell.theme["text_bright"]))
            paint.drawText(self.rect(), Qt.AlignTop | Qt.AlignHCenter, "Frequency · 11 kHz")
            paint.drawText(self.rect(), Qt.AlignBottom | Qt.AlignHCenter,
                           f"0 Hz   ·   0:00 – {secs // 60}:{secs % 60:02d}   ·   Log Scale")

    def mousePressEvent(self, event):
        if self.video and event.button() == Qt.LeftButton:
            for i, pix in enumerate(self.frames):
                if pix and self._tile(i).contains(event.position().toPoint()):
                    self.slider.setValue(self.positions[i])
                    self.shell.activate_mode("Play")
                    return


class VideoPanel(QWidget):
    """Give the seek bar its own row when frame controls would crowd it."""

    def __init__(self, controls, slider, time_label):
        super().__init__()
        self.controls = controls
        self.slider = slider
        self.time_label = time_label

    def resizeEvent(self, event):
        super().resizeEvent(event)
        inline = self.controls.indexOf(self.slider) >= 0
        if event.size().width() < 540:
            if inline:
                self.layout().insertWidget(1, self.slider)
        elif not inline:
            self.controls.insertWidget(self.controls.indexOf(self.time_label), self.slider, 1)


class Timeline(_FramePreview):
    """A seekable audio waveform or the video frame under the pointer."""

    def __init__(self, path, slider, layout, video, theme, cmd):
        super().__init__(path, cmd, layout.parentWidget())
        self.hide()
        self.slider = slider
        self.video = video
        self.theme = theme
        if video:
            self.size_px = (192, 108)
            self.setObjectName("thumbnail")
            self.setFixedSize(194, 110)
            self.setStyleSheet(f"border: 1px solid {theme['border']}; background: black;")
            self.setAttribute(Qt.WA_TransparentForMouseEvents)
            self.request = None
            self.timer = QTimer(self)
            self.timer.setSingleShot(True)
            self.timer.timeout.connect(self._thumbnail)
            slider.setMouseTracking(True)
            slider.installEventFilter(self)
        else:
            self.size_px = (1024, 60)
            self.setObjectName("waveform")
            self.setAccessibleName("Seek")
            self.setFocusPolicy(Qt.TabFocus)
            self.setFixedHeight(48)
            self.setCursor(Qt.PointingHandCursor)
            self.setToolTip("Click or drag to seek")
            layout.insertWidget(layout.count() - 1, self)
            slider.rangeChanged.connect(self._waveform)

    def _waveform(self, start, end):
        # Bound the sample buffer used by showwavespic for long recordings.
        if 0 < end <= 3600000 and self.process.state() == QProcess.NotRunning:
            self._run([], ["-filter_complex",
                "[0:a:0]aformat=sample_rates=4000:channel_layouts=mono,atrim=end=3600,"
                "showwavespic=s=1024x60:colors=white:scale=sqrt:draw=full"])

    def _thumbnail(self):
        if self.request is None or self.process.state() != QProcess.NotRunning:
            return
        position = self.request
        self.request = None
        self._frame_at(position)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Leave:
            self.timer.stop()
            self.request = None
            self.hide()
        elif event.type() == QEvent.MouseMove and obj.maximum():
            x = int(event.position().x())
            target = obj.mapTo(self.parentWidget(), QPoint(x, 0))
            self.move(max(0, min(self.parentWidget().width() - self.width(),
                                 target.x() - self.width() // 2)),
                      max(0, target.y() - self.height() - 10))
            self.request = min(obj._value_at(x), max(0, obj.maximum() - 100))
            if not self.timer.isActive():
                self.timer.start(120)
        return False

    def _receive(self, pix):
        if self.video:
            if self.request is not None:
                self.timer.start(1)
            if not self.slider.underMouse():
                return
        if pix is None:
            return
        if self.video:
            self.setPixmap(pix)
            self.raise_()
        else:
            self.wave = pix
            self.slider.hide()
        self.show()

    def paintEvent(self, event):
        if self.video:
            super().paintEvent(event)
            return
        paint = QPainter(self)
        area = self.rect().adjusted(14, 0, -14, 0)
        x = round(area.width() * self.slider.value() / max(1, self.slider.maximum()))
        pix = self.wave.copy()
        tint = QPainter(pix)
        tint.setCompositionMode(QPainter.CompositionMode_SourceIn)
        tint.fillRect(pix.rect(), QColor(self.theme["text_muted"]))
        tint.fillRect(0, 0, round(x * pix.width() / max(1, area.width())), pix.height(),
                      QColor(self.theme["accent"]))
        tint.end()
        paint.setRenderHint(QPainter.SmoothPixmapTransform)
        paint.drawPixmap(area, pix)
        paint.setPen(QColor(self.theme["text_bright"]))
        paint.drawLine(area.left() + x, 0, area.left() + x, area.height())

    def mousePressEvent(self, event):
        if not self.video and event.buttons() & Qt.LeftButton:
            self.slider.setSliderDown(True)
            fraction = (event.position().x() - 14) / max(self.width() - 28, 1)
            self.slider.setValue(round(fraction * self.slider.maximum()))

    mouseMoveEvent = mousePressEvent

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.slider.setSliderDown(False)

    def keyPressEvent(self, event):
        targets = {Qt.Key_Home: 0, Qt.Key_End: self.slider.maximum(),
                   Qt.Key_PageUp: self.slider.value() + 5000,
                   Qt.Key_PageDown: self.slider.value() - 5000}
        if event.key() in targets:
            self.slider.setValue(targets[event.key()])
        else:
            super().keyPressEvent(event)


TAGS = {
    "title": "Title", "artist": "Artist", "album": "Album", "album_artist": "Album Artist",
    "track": "Track", "disc": "Disc", "date": "Date", "genre": "Genre", "composer": "Composer",
    "publisher": "Publisher", "bpm": "BPM", "comment": "Comment",
}
MUXERS = {"mp3": "mp3", "flac": "flac", "m4a": "ipod", "m4b": "ipod",
          "mka": "matroska", "ogg": "ogg", "opus": "ogg", "wav": "wav"}
AUDIO_CODECS = {"FLAC": "flac", "MP3": "libmp3lame", "WAV": "pcm_s16le",
                "M4A": "aac", "Opus": "libopus"}


def edit_tags(window, info):
    dialog = QDialog(window)
    dialog.setWindowTitle("Edit Tags")
    form = QFormLayout(dialog)
    form.addRow(QLabel("Save your changes to a new copy."))
    fields = {}
    for key, label in TAGS.items():
        fields[key] = QLineEdit(info.get(key) or "")
        form.addRow(label, fields[key])
    buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    dialog.resize(420, dialog.sizeHint().height())
    accepted = dialog.exec()
    # Unchanged fields may have been shortened by the probe. Preserve them.
    changes = {key: field.text() for key, field in fields.items() if field.isModified()}
    dialog.deleteLater()
    return changes if accepted else {}


def _export(window, source, cmd, title, ext, options, start=None, *, artwork=None):
    """Stream to an unpublished file. Never give the decoder a host pathname."""
    folder = Path(window.archive_origin(source)).parent
    name = Path(source).stem + "-" + title.lower().replace(" ", "-") + "." + ext
    chosen, _ = QFileDialog.getSaveFileName(
        window, title, str(folder / name), f"{ext.upper()} (*.{ext})",
        options=QFileDialog.DontConfirmOverwrite)
    if not chosen:
        return
    target = Path(chosen)
    if target.suffix.lower() != "." + ext:
        target = Path(str(target) + "." + ext)
    if os.path.lexists(target):
        window.notify("Choose a new filename to keep the existing file.", "followup")
        return
    try:
        tmp = tempfile.TemporaryDirectory(dir=target.parent, prefix=".quickview-")
    except OSError:
        window.notify("Cannot create a copy in this folder.", "failure")
        return
    if artwork is not None:
        # Bind a private snapshot, never a live host path or an image sequence.
        cover = Path(tmp.name) / "cover"
        try:
            cover.write_bytes(artwork)
        except OSError:
            tmp.cleanup()
            window.notify("Cannot stage this artwork.", "failure")
            return
        boundary = cmd.index("--")
        cmd = cmd[:boundary] + ["--ro-bind", str(cover), "/cover"] + cmd[boundary:]
    output = Path(tmp.name) / "output"
    progress = QProgressDialog(f"{title}…", "Cancel", 0, 0, window)
    progress.setWindowTitle(title)
    progress.setWindowModality(Qt.WindowModal)
    process = QProcess(progress)
    process.setStandardInputFile(source)
    process.setStandardOutputFile(str(output))
    process.setStandardErrorFile(QProcess.nullDevice())
    progress.canceled.connect(process.kill)
    progress.destroyed.connect(process.kill)

    def done(code, status):
        from shiboken6 import isValid
        if not isValid(progress) or not isValid(window):
            tmp.cleanup()
            return
        canceled = progress.wasCanceled()
        progress.reset()
        progress.deleteLater()
        try:
            if canceled:
                return
            if code or status != QProcess.NormalExit or not output.stat().st_size:
                window.notify("FFmpeg could not export this format or position.", "failure")
                return
            # An existing file, even one created during the export, wins.
            os.link(output, target)
            if window.current_path == source:
                window.notify("Copy saved")
        except OSError:
            window.notify("Cannot save this copy. Try another name or folder.", "failure")
        finally:
            tmp.cleanup()

    process.finished.connect(done)
    process.errorOccurred.connect(
        lambda err: done(1, QProcess.CrashExit) if err == QProcess.FailedToStart else None)
    seek = ["-ss", str(start / 1000)] if start is not None else []
    progress.show()
    process.start(cmd[0], cmd[1:] + seek + ["-i", "fd:"] + options + ["-fd", "1", "fd:"])


def actions(window, path):
    controls = getattr(window, "_media_controls", None)
    if not controls or path != window.current_path or window.current_kind not in ("audio", "video"):
        return []
    info = controls.get("info") or {}
    streams = info.get("streams") or []
    state = controls["state"]
    cmd = controls.get("command")
    video = window.current_kind == "video"

    def timestamp():
        seconds, ms = divmod(state["position"], 1000)
        hours, rest = divmod(seconds, 3600)
        minutes, seconds = divmod(rest, 60)
        window._copy_text(f"{hours:02d}:{minutes:02d}:{seconds:02d}.{ms:03d}", "Timestamp copied")

    def start():
        return min(state["position"], max(0, state["duration"] - 100))

    def gif():
        position = start()
        duration, ok = QInputDialog.getInt(window, "Create GIF", "Seconds From Here", 3, 1, 15)
        if ok:
            _export(window, path, cmd, "Create GIF", "gif", [
                "-map", "0:V:0", "-t", str(duration), "-vf", "fps=12,scale='min(640,iw)':-1",
                "-f", "gif"], position)

    def convert(extract=False):
        title = "Extract Audio" if extract else "Convert"
        audio = extract or not video
        formats = list(AUDIO_CODECS) if audio else ["MP4", "WebM"]
        fmt, ok = QInputDialog.getItem(window, title, "Format", formats, 0, False)
        if not ok:
            return
        ext = fmt.lower()
        if audio:
            options = ["-map", "0:a:0", "-c:a", AUDIO_CODECS[fmt], "-f", MUXERS[ext]]
        else:
            options = ["-map", "0:V:0", "-map", "0:a:0?", "-pix_fmt", "yuv420p"]
            if fmt == "MP4":
                options += ["-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac"]
            else:
                options += ["-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "6",
                            "-c:a", "libopus"]
            options += ["-f", ext]
        _export(window, path, cmd, title, ext, options)

    def retag():
        tags = edit_tags(window, info)
        if tags:
            options = ["-map", "0", "-c", "copy"]
            for key, value in tags.items():
                options += ["-metadata:s:a:0" if MUXERS[ext] == "ogg" else "-metadata", f"{key}={value}"]
            _export(window, path, cmd, "Edit Tags", ext, options + ["-f", MUXERS[ext]])

    result = [("Copy Timestamp", timestamp)]
    text = "\n".join(f"{label}: {info[key]}" for key, label in TAGS.items() if info.get(key))
    if text:
        result.append(("Copy Tags", lambda: window._copy_text(text, "Tags copied")))
    if not cmd:
        return result
    png = ["-frames:v", "1", "-c:v", "png", "-f", "image2pipe"]
    covers = [s["index"] for s in streams if s.get("attached_pic") and type(s.get("index")) is int and 0 <= s["index"] < 64]
    if covers:
        def save_artwork():
            selected = controls.get("art_stream")
            art = selected if selected in covers else covers[0]
            _export(window, path, cmd, "Save Artwork", "png", ["-map", f"0:{art}"] + png)
        result.append(("Save Artwork", save_artwork))
    if video and Path(path).suffix.lower() == ".mp4" and sum(
        s.get("type") == "video" and not s.get("attached_pic") for s in streams
    ) == 1 and len(covers) == 1:
        result.append(("Replace Artwork", lambda: _video_artwork(window, path, cmd, covers[0], True)))
        result.append(("Remove Artwork", lambda: _video_artwork(window, path, cmd, covers[0], False)))
    if video:
        result += [("Save Frame", lambda: _export(window, path, cmd, "Save Frame", "png",
                                                  ["-map", "0:V:0"] + png, start())),
                   ("Create GIF", gif)]
        if not streams or any(s.get("type") == "audio" for s in streams):
            result.append(("Extract Audio", lambda: convert(extract=True)))
    else:
        ext = Path(path).suffix[1:].lower()
        if ext in MUXERS:
            result.append(("Edit Tags", retag))
    result.append(("Convert", convert))
    return result

def _video_artwork(window, path, cmd, stream, replace):
    import stat

    title = "Replace Artwork" if replace else "Remove Artwork"
    options = ["-map", "0", "-map", f"-0:{stream}", "-c", "copy"]
    data = None
    if replace:
        name, _ = QFileDialog.getOpenFileName(window, title, "", "Images (*.png *.jpg *.jpeg)")
        if not name:
            return
        try:
            with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
                info = os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > 16 << 20:
                    raise ValueError
                data = source.read((16 << 20) + 1)
            if len(data) > 16 << 20 or not data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
                raise ValueError
        except (OSError, ValueError):
            window.notify("Choose a PNG or JPEG up to 16 MiB.", "failure")
            return
        codec = "png" if data.startswith(b"\x89") else "mjpeg"
        options = ["-protocol_whitelist", "file", "-f", "image2pipe", "-c:v", codec, "-i", "/cover"] + options
        options.extend(["-map", "1:v:0", "-disposition:v:1", "attached_pic"])
    _export(window, path, cmd, title, "mp4", options + ["-f", "mp4"], artwork=data)
