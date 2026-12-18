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
    tree.setRootIsDecorated(True)
    tree.setAccessibleName("Request Waterfall")
    tree.setObjectName("dataTree")
    tree.setAlternatingRowColors(True)
    end = 1
    colours = {"Blocked":"#85899b", "DNS":"#a275ec", "Connect":"#f2a34f", "TLS":"#e2748a",
               "Send":"#46b9bb", "Wait":"#66a2ee", "Receive":"#6ab783"}
    for start, duration, method, status, path, details, *timing in rows[:1000]:
        if not all(
            isinstance(n, (float, int)) and 0 <= n < 1e15 for n in (start, duration)
        ):
            continue
        item = QTreeWidgetItem(tree, [method, status, path, f"{duration:g} ms", ""])
        item.setToolTip(2, path.replace("<", "&lt;"))
        item.setToolTip(4, details)
        child = QTreeWidgetItem(item, [details])
        child.setFirstColumnSpanned(True)
        child.setToolTip(0, details)
        phases = []
        for label, value in (timing[0][:7] if timing else []):
            if label in colours and type(value) in (int,float) and 0<value<=1e12:
                phases.append((label, value))
                part=QTreeWidgetItem(item,[label,"","",f"{value:g} ms"])
                part.setForeground(0, QColor(colours[label]))
        item.setData(4, Qt.UserRole, (start, duration, phases))
        end = max(end, start + duration)

    class Bar(QStyledItemDelegate):
        def paint(self, painter, option, index):
            super().paint(painter, option, index)
            timing = index.data(Qt.UserRole)
            if not timing:
                return
            start, duration, phases = timing
            rect = option.rect.adjusted(2, 5, -2, -5)
            width = rect.width()
            if width > 1:
                rect.setLeft(rect.left() + round((width - 2) * start / end))
                rect.setWidth(max(2, round(width * duration / end)))
                painter.fillRect(rect, QColor(accent))
                total = max(duration,sum(value for _,value in phases))
                left,elapsed=rect.left(),0
                width=rect.width()
                for label,value in phases:
                    elapsed+=value
                    rect.setRight(left+round(width*elapsed/total)-1)
                    painter.fillRect(rect,QColor(colours[label]))
                    rect.setLeft(rect.right()+1)

    tree.currentItemChanged.connect(
        lambda item, _: item.setExpanded(True) if item and not item.parent() else None)
    tree.setItemDelegateForColumn(4, Bar(tree))
    if tree.topLevelItemCount():
        tree.setCurrentItem(tree.topLevelItem(0))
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
        elif doc.get("translations"):
            matrix = doc["translations"]
            coverage = QTreeWidget()
            coverage.setHeaderLabels(matrix["headers"][:40])
            coverage.setRootIsDecorated(False)
            coverage.setObjectName("dataTree")
            coverage.setAlternatingRowColors(True)
            for row in matrix["rows"][:1000]:
                QTreeWidgetItem(coverage, row[:40])
            coverage.setSortingEnabled(True)
            coverage.resizeColumnToContents(0)
            from PySide6.QtWidgets import QComboBox
            from qv.preview.data_views import progress

            panel=QWidget()
            layout=QVBoxLayout(panel)
            languages=QComboBox()
            languages.setAccessibleName("Translation Coverage")
            languages.addItems(matrix["headers"][1:40])
            bar=progress("Translated",0,coverage.topLevelItemCount())
            def update(i):
                if i<0:
                    return
                bar.setValue(sum(row[i+1]=="Translated" for row in matrix["rows"][:1000] if len(row)>i+1))
                coverage.scrollTo(coverage.model().index(0,i+1))
            languages.currentIndexChanged.connect(update)
            if languages.count():
                layout.addWidget(languages)
                layout.addWidget(bar)
                update(0)
            layout.addWidget(coverage)
            tabs.addTab(panel, "Translations")
        else:
            return tree
    except (KeyError, ValueError, TypeError, IndexError, OverflowError, AttributeError):
        return tree
    tabs.addTab(tree, "Tree")
    return tabs


def _time(stamp):
    parts = stamp.replace(",", ".").split(":")
    if len(parts) not in (2, 3) or not 0 <= float(parts[-1]) < 60 or not 0 <= int(parts[-2]) < 60:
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


def cue_timeline(table, shell, settings):
    slider = QSlider(Qt.Horizontal)
    slider.setAccessibleName("Subtitle Timeline")
    slider.setObjectName("cueTimeline")
    slider.setSingleStep(100)
    slider.setPageStep(1000)
    slider.setMinimumWidth(140)
    timings = []
    problems = {}
    for index in range(table.topLevelItemCount()):
        item = table.topLevelItem(index)
        try:
            start, end = _time(item.text(0)), _time(item.text(1))
        except (ValueError, OverflowError):
            problems[index] = "Invalid Time"
            continue
        if start >= end:
            problems[index] = "Invalid Duration"
        else:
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
    return slider, _cue_checks(table, timings, problems, settings, shell.theme["accent"])


def _cue_checks(table, timings, problems, settings, shell_accent):
    from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSpinBox

    pane = QWidget()
    layout = QVBoxLayout(pane)
    layout.setContentsMargins(0, 0, 0, 0)
    row = QHBoxLayout()
    layout.addLayout(row)
    layout.addWidget(table, 1)
    table.setHeaderLabels(["Start", "End", "Dialogue", "Checks"])
    table.header().setStretchLastSection(False)
    table.header().setSectionResizeMode(2, QHeaderView.Stretch)
    table.header().setSectionResizeMode(3, QHeaderView.ResizeToContents)
    speed = QSpinBox()
    speed.setObjectName("subtitleSpeed")
    speed.setAccessibleName("Reading Speed in Characters Per Second")
    speed.setRange(5, 60)
    speed.setValue(settings.get("subtitle_cps", 20))
    speed.setSuffix(" cps")
    gap = QSpinBox()
    gap.setAccessibleName("Long Gap in Seconds")
    gap.setRange(1, 120)
    gap.setValue(settings.get("subtitle_gap", 10))
    gap.setPrefix("Gap > ")
    gap.setSuffix(" s")
    count = QLabel()
    button = QPushButton("Next Issue")
    button.setObjectName("openBtn")
    row.setContentsMargins(8, 4, 8, 0)
    row.addWidget(count)
    row.addStretch()
    for control in (speed, gap, button):
        row.addWidget(control)
    issues = []

    def check():
        last = 0
        notes = problems.copy()
        for start, index, end in timings:
            flags = []
            if start < last:
                flags.append("Overlap")
            elif last and start - last > 1000 * gap.value():
                flags.append(f"Gap {(start-last)/1000:g} s")
            last = max(last, end)
            cps = len(table.topLevelItem(index).text(2).strip()) * 1000 / (end - start)
            if cps > speed.value():
                flags.append(f"{cps:.1f} cps")
            notes[index] = " · ".join(flags)
        issues.clear()
        for i in range(table.topLevelItemCount()):
            item = table.topLevelItem(i)
            item.setText(3, notes[i])
            if notes[i]:
                issues.append(i)
            item.setForeground(3, QColor(shell_accent) if notes[i] else table.palette().text())
        count.setText(f"{len(issues)} flagged")
        button.setEnabled(bool(issues))

    def jump():
        if issues:
            index = table.indexOfTopLevelItem(table.currentItem())
            target = issues[bisect.bisect_right(issues, index) % len(issues)]
            table.setCurrentItem(table.topLevelItem(target))

    button.clicked.connect(jump)
    speed.valueChanged.connect(check)
    gap.valueChanged.connect(check)
    check()
    return pane
