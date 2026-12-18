"""Interactive views of bounded samples returned by the preview worker."""

import bisect
import math

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import (
    QHeaderView,
    QLabel,
    QSlider,
    QStyledItemDelegate,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)


def tracked(image, profile):
    if not profile:
        return image
    if (
        not isinstance(profile, list)
        or len(profile) > 4001
        or any(
            not isinstance(row, list)
            or len(row) != 4
            or any(
                not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > 1e9
                for v in row
            )
            for row in profile
        )
    ):
        return image
    view = QWidget()
    layout = QVBoxLayout(view)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(image, 1)
    marker = image.scene().addEllipse(
        -11, -11, 22, 22, QPen(QColor("white"), 3), QColor("#3974d4")
    )
    cursor = image.scene().addLine(0, 710, 0, 870, QPen(QColor("white"), 2))
    slider = QSlider(Qt.Horizontal)
    slider.setObjectName("elevationTracker")
    slider.setAccessibleName("Elevation Along Route")
    slider.setRange(0, len(profile) - 1)
    label = QLabel()
    label.setAlignment(Qt.AlignCenter)
    layout.addWidget(slider)
    layout.addWidget(label)

    def update(index):
        distance, height, x, y = profile[index]
        marker.setPos(x, y)
        cursor.setPos(40 + 1120 * distance / max(profile[-1][0], 1e-12), 0)
        label.setText(f"{distance:.2f} km   ·   {height:.0f} m")
        slider.setAccessibleDescription(label.text())

    slider.valueChanged.connect(update)
    update(0)
    return view


def _waterfall(rows, accent):
    tree = QTreeWidget()
    tree.setHeaderLabels(["Method", "Status", "Host and Path", "Duration", "Timeline"])
    tree.setRootIsDecorated(False)
    tree.setAccessibleName("Request Waterfall")
    tree.setAlternatingRowColors(True)
    end = 1
    for start, duration, method, status, path in rows[:1000]:
        if not all(
            isinstance(n, (float, int)) and 0 <= n < 1e15 for n in (start, duration)
        ):
            continue
        item = QTreeWidgetItem(tree, [method, status, path, f"{duration:g} ms", ""])
        item.setToolTip(2, path)
        item.setToolTip(4, f"Start +{start:,} ms")
        item.setData(4, Qt.UserRole, (start, duration))
        end = max(end, start + duration)

    class Bar(QStyledItemDelegate):
        def paint(self, painter, option, index):
            super().paint(painter, option, index)
            start, duration = index.data(Qt.UserRole)
            rect = option.rect.adjusted(2, 5, -2, -5)
            width = rect.width()
            if width > 1:
                rect.setLeft(rect.left() + round((width - 2) * start / end))
                rect.setWidth(max(2, round(width * duration / end)))
                painter.fillRect(rect, QColor(accent))

    tree.setItemDelegateForColumn(4, Bar(tree))
    for i in (0, 1, 3):
        tree.header().setSectionResizeMode(i, QHeaderView.ResizeToContents)
    tree.header().setStretchLastSection(False)
    for i in (2, 4):
        tree.header().setSectionResizeMode(i, QHeaderView.Stretch)
    return tree


def json_tabs(tree, doc, theme):
    from qv.artcraft.ui import _preview_pixmap
    from qv.preview.views import ImageView

    tabs = QTabWidget()
    try:
        if doc.get("map"):
            data = doc["map"]
            image = ImageView(_preview_pixmap(data["image_b64"]), "", theme)
            tabs.addTab(tracked(image, data.get("profile")), "Map")
        elif doc.get("waterfall"):
            tabs.addTab(_waterfall(doc["waterfall"], theme["accent"]), "Waterfall")
        else:
            return tree
    except (KeyError, ValueError, TypeError, IndexError, OverflowError, AttributeError):
        return tree
    tabs.addTab(tree, "Tree")
    return tabs


def _time(stamp):
    parts = stamp.replace(",", ".").split(":")
    if len(parts) not in (2, 3):
        raise ValueError("Invalid timestamp")
    ms = round(
        1000
        * (
            float(parts[-1])
            + int(parts[-2]) * 60
            + (int(parts[0]) * 3600 if len(parts) == 3 else 0)
        )
    )
    if not 0 <= ms < 2**31:
        raise ValueError("Invalid timestamp")
    return ms


def cue_timeline(table, shell):
    slider = QSlider(Qt.Horizontal)
    slider.setAccessibleName("Subtitle Timeline")
    slider.setObjectName("cueTimeline")
    slider.setSingleStep(100)
    slider.setPageStep(1000)
    slider.setMinimumWidth(140)
    timings = []
    for index in range(table.topLevelItemCount()):
        item = table.topLevelItem(index)
        try:
            start, end = _time(item.text(0)), _time(item.text(1))
        except (ValueError, OverflowError):
            continue
        if start < end:
            item.setData(0, Qt.UserRole, start)
            timings.append((start, index, end))
    timings.sort()
    slider.setEnabled(bool(timings))
    slider.setRange(0, max((t[2] for t in timings), default=0))

    def seek(ms):
        if timings:
            i = max(0, bisect.bisect_right(timings, (ms, math.inf)) - 1)
            with QSignalBlocker(table):
                table.setCurrentItem(table.topLevelItem(timings[i][1]))

    def select(item):
        if item and item.data(0, Qt.UserRole) is not None:
            with QSignalBlocker(slider):
                slider.setValue(item.data(0, Qt.UserRole))

    slider.valueChanged.connect(seek)
    table.currentItemChanged.connect(select)
    shell.bar.add_control(slider)
    return slider
