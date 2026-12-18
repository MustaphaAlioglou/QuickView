# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.

"""Zoomable and fit-to-panel image previews."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPixmap, QTransform
from PySide6.QtWidgets import QFrame, QGraphicsScene, QGraphicsView, QLabel, QSizePolicy


class ImageView(QGraphicsView):
    """Keep the scene in original image pixels, even for a downsampled preview."""

    fitted = Signal(int)

    def __init__(self, pix, dims, theme):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setFrameShape(QFrame.NoFrame)
        self.setBackgroundBrush(QColor(theme["bg"]))
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        try:
            w, h = map(int, dims.split("×"))
            if not (0 < w <= 10_000_000 and 0 < h <= 10_000_000):
                raise ValueError
        except ValueError:
            w, h = pix.width(), pix.height()
        self.setSceneRect(0, 0, w, h)
        self.item = self.scene().addPixmap(pix)
        self.item.setTransformationMode(Qt.SmoothTransformation)
        self.set_image(pix)
        self.auto_fit = True

    def set_image(self, pix):
        rect = self.sceneRect()
        self.item.setPixmap(pix)
        self.item.setTransform(QTransform.fromScale(
            rect.width() / pix.width(), rect.height() / pix.height()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.auto_fit:
            self.fit()

    def fit(self):
        self.auto_fit = True
        box = self.maximumViewportSize()
        rect = self.sceneRect()
        if min(box.width(), box.height()) <= 24:
            return
        scale = min(1, (box.width() - 24) / rect.width(),
                    (box.height() - 24) / rect.height())
        self.setTransform(QTransform.fromScale(scale, scale))
        self.centerOn(rect.center())
        self.fitted.emit(max(1, round(scale * 100)))

    def zoom(self, percent):
        self.auto_fit = False
        self.setTransform(QTransform.fromScale(percent / 100, percent / 100))


class ImageCanvas(QLabel):
    """A centred image that scales down to fit the panel without forcing it to grow."""

    def __init__(self, pix: QPixmap):
        super().__init__()
        self._pix = pix
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(1, 1)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setContentsMargins(12, 12, 12, 12)

    def setPixmap(self, pix: QPixmap):
        self._pix = pix
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        if self._pix.isNull():
            return
        avail = self.contentsRect().size()
        if avail.width() < 2 or avail.height() < 2:
            return
        dpr = self.devicePixelRatioF() or 1.0
        target = avail * dpr
        if (self._pix.width() <= target.width()
                and self._pix.height() <= target.height()):
            shown = self._pix
        else:
            shown = self._pix.scaled(
                target, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            shown.setDevicePixelRatio(dpr)
        super().setPixmap(shown)
