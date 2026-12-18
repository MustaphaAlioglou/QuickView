"""Run .venv/bin/python scripts/docs/capture_gallery.py with Assimp and Cantarell VF installed."""

import io
import json
import math
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHOTS = ROOT / "resources/documentation/screenshots"
sys.path.insert(0, str(ROOT / "src"))


def packed(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return output.getvalue()


def sculpture(folder):
    from math import cos, sin, tau

    source = folder / "Orbit.obj"
    lines = ["mtllib Orbit.mtl", "usemtl Brass"]
    (folder / "Orbit.mtl").write_text("newmtl Brass\nKd 1.0 0.66 0.16\n")
    for i in range(80):
        t = tau * i / 80
        for j in range(16):
            u = tau * j / 16
            radius = 2 + 0.45 * cos(3 * t) + 0.53 * cos(u)
            lines.append(
                f"v {radius * cos(t)} {radius * sin(t)} {0.82 * sin(3 * t) + 0.53 * sin(u)}"
            )
    for i in range(80):
        for j in range(16):
            face = [
                1 + (a % 80) * 16 + b % 16
                for a, b in ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1))
            ]
            lines.append("f " + " ".join(map(str, face)))
    source.write_text("\n".join(lines) + "\n")
    subprocess.run(
        ["assimp", "export", source, folder / "Orbit.glb", "-fglb2"],
        check=True,
        stdout=subprocess.DEVNULL,
    )


def fixtures(folder):
    sculpture(folder)
    points = []
    for i in range(420):
        t = math.tau * i / 420
        radius = (
            1
            + 0.14 * math.sin(5 * t)
            + 0.06 * math.cos(11 * t)
            + 0.02 * math.sin(29 * t)
        )
        points.append(
            [
                round(145 + 0.033 * radius * math.cos(t), 6),
                round(-37 + 0.015 * radius * math.sin(t) + 0.006 * math.cos(t), 6),
                round(
                    415
                    + 80 * math.sin(t * 2)
                    + 35 * math.sin(5 * t)
                    + 8 * math.cos(19 * t)
                ),
            ]
        )
    marks = [(34, "Lookout"), (170, "Creek"), (285, "Camp")]
    track = "".join(
        f'<trkpt lat="{y}" lon="{x}"><ele>{z}</ele></trkpt>\n' for x, y, z in points
    )
    labels = "".join(
        f'<wpt lat="{points[i][1]}" lon="{points[i][0]}"><name>{name}</name></wpt>\n'
        for i, name in marks
    )
    (folder / "Ridge.gpx").write_text(
        f'<gpx version="1.1">\n{labels}<trk><trkseg>\n{track}</trkseg></trk></gpx>'
    )
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [p[:2] for p in points]},
        }
    ]
    for i, name in marks:
        features.append(
            {
                "type": "Feature",
                "properties": {"name": name},
                "geometry": {"type": "Point", "coordinates": points[i][:2]},
            }
        )
    (folder / "Loop.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": features})
    )
    entries = []
    for i, (name, start, ms) in enumerate(
        [
            ("/", 0, 80),
            ("base.css", 80, 120),
            ("main.js", 85, 210),
            ("type.woff2", 150, 194),
            ("owl.png", 170, 92),
            ("icons.svg", 174, 170),
            ("index.json", 289, 116),
            ("route.gpx", 295, 214),
            ("cover.webp", 355, 260),
            ("notes.md", 449, 115),
            ("profile.svg", 487, 108),
            ("app.js", 521, 190),
            ("footer.css", 532, 77),
            ("favicon.ico", 580, 58),
        ]
    ):
        entries.append(
            {
                "startedDateTime": f"2026-01-10T09:30:00.{start:03d}Z",
                "time": ms,
                "request": {
                    "method": "GET",
                    "url": "https://trail.test/" + name.lstrip("/"),
                },
                "response": {"status": 304 if i % 4 == 2 else 200},
            }
        )
    (folder / "Loading.har").write_text(
        json.dumps({"log": {"entries": entries}}, indent=2)
    )
    (folder / "Readings.jsonl").write_text(
        "\n".join(
            json.dumps({"station": n, "height": points[i][2], "active": True})
            for i, n in marks
        )
    )
    (folder / "Theme.json5").write_text("""{
  // Trail colours
  name: 'Woodland',
  palette: {
    sun: '#feb802',
    water: '#3489af',
    forest: '#4a9364',
  },
  labels: ['Lookout', 'Creek', 'Camp'],
  contours: true,
  interval: 25,
}""")
    (folder / "Trail.patch").write_text(
        """diff --git a/trail.py b/trail.py
--- a/trail.py
+++ b/trail.py
@@ -1,10 +1,13 @@
 from pathlib import Path
+import json

-def load(file):
-    return file.read_text()
+def load(path):
+    data = Path(path).read_text()
+    return json.loads(data)

-def label(point):
-    return point.name
+def label(stop):
+    height = stop['height']
+    return f"{height} m"

-for place in stops:
-    print(place)
+for stop in load("ridge.json"):
+    print(label(stop))
""".replace("\n\n", "\n \n")
    )
    (folder / "Report.ips").write_text(
        json.dumps(
            {
                "app_name": "Trail Journal",
                "procName": "TrailJournal",
                "osVersion": "15.2",
                "exception": {"type": "EXC_BAD_ACCESS", "signal": "SIGSEGV"},
                "termination": {"reason": "Invalid address"},
                "faultingThread": 0,
                "threads": [
                    {
                        "triggered": True,
                        "frames": [
                            {"symbol": name}
                            for name in [
                                "Route.point(at:)",
                                "Track.interpolate()",
                                "Elevation.update()",
                                "MapView.draw()",
                                "Window.display()",
                                "Journal.run()",
                                "main",
                            ]
                        ],
                    }
                ],
            },
            indent=2,
        )
    )
    note = """# Ridge Loop

A morning walk along the **north ridge**. Three stops, one creek crossing and a view over the valley.

## Field Notes

| Stop | Elevation | Observation |
| --- | --- | --- |
| Lookout | 520 m | Clear above the canopy |
| Creek | 348 m | Footbridge open |
| Camp | 415 m | Sheltered clearing |

## In the Pack

- Field notebook and pencil
- Camera with a spare battery
- Offline GPX track

> The last section follows the old tramway back to the trailhead.
"""
    (folder / "Journal.textpack").write_bytes(
        packed({"Journal.textbundle/text.md": note})
    )
    (folder / "Survey.rst").write_text("""Ridge Survey
============

The field team recorded **three waypoints** along the loop.

Observations
------------

* The creek level dropped overnight.
* Morning cloud cleared by ten.
* The western path is open again.

Recording a stop
----------------

Use the station name and elevation in metres::

    station = "Lookout"
    elevation = 520

Next Visit
----------

Repeat the survey after the first winter rain.
""")
    (folder / "Distance.tex").write_text(r"""\section{Measuring a Trail}
The route consists of a sequence of sample points. Each point has a latitude, longitude and elevation.
\subsection{Segment Length}
For short distances, use local coordinates in metres.
\[d = \sqrt{\Delta x^2 + \Delta y^2}\]
\subsection{Elevation}
The change in height is $\Delta h = h_2 - h_1$.
Only positive changes contribute to total ascent.
\section{Field Notes}
The measured distance depends on the spacing of the samples.
""")
    (folder / "Atlas.sketch").write_bytes(
        packed(
            {
                "previews/preview.png": (
                    ROOT / "resources/icons/quickview.png"
                ).read_bytes(),
                **{
                    f"pages/{i}.json": json.dumps(
                        {"name": name, "layers": [{}] * (i + 3)}
                    )
                    for i, name in enumerate(
                        ["Cover", "Route Map", "Waypoints", "Elevation", "Legend"]
                    )
                },
            }
        )
    )
    (folder / "Cantarell.otf").write_bytes(
        Path(
            "/usr/share/fonts/abattis-cantarell-vf-fonts/Cantarell-VF.otf"
        ).read_bytes()
    )
    captions = [
        "Morning light on the ridge.",
        "The trail starts beside the creek.",
        "Follow the old tramway north.",
        "The forest opens into a clearing.",
        "A marker points to the summit.",
        "Pause here for the valley view.",
        "The track turns west.",
        "Look for the stones by the water.",
        "Cross the wooden footbridge.",
        "The last climb is short.",
        "Camp is just beyond the bend.",
        "The loop ends at the trailhead.",
    ]
    (folder / "Walk.srt").write_text(
        "\n".join(
            f"{i + 1}\n00:00:{i * 4:02},000 --> 00:00:{i * 4 + 3:02},500\n{line}\n"
            for i, line in enumerate(captions)
        )
    )
    project = folder / "Fieldwork"
    project.mkdir()
    sizes = {
        "Film.mp4": 3200,
        "Audio.flac": 1780,
        "Map.svg": 960,
        "Report.pdf": 830,
        "Journal.md": 410,
        "Cover.png": 1400,
        "Ridge.gpx": 300,
        "Orbit.glb": 1160,
        "Readings.csv": 550,
        "Notes.txt": 145,
    }
    for name, size in sizes.items():
        with (project / name).open("wb") as file:
            file.truncate(1024 * size)
    (folder / "Survey.zip").write_bytes(
        packed(
            {
                **{
                    p.name: p.read_bytes()
                    for p in folder.iterdir()
                    if p.is_file()
                    and p.suffix
                    in (".har", ".gpx", ".glb", ".otf", ".srt", ".textpack", ".geojson")
                },
                "Padded.csv": b"0," * 1200000,
            }
        )
    )


def capture(folder):
    for key in (
        "HOME",
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
        "XDG_DATA_HOME",
        "XDG_RUNTIME_DIR",
    ):
        os.environ[key] = str(folder)
    os.environ.pop("DBUS_SESSION_BUS_ADDRESS", None)
    os.environ.pop("QUICKVIEW_ALLOW_UNSANDBOXED", None)
    screen = folder / "screen.json"
    screen.write_text(
        json.dumps(
            {
                "screens": [
                    {
                        "name": "Gallery",
                        "width": 1440,
                        "height": 960,
                        "logicalDpi": 96,
                        "devicePixelRatio": 1,
                    }
                ]
            }
        )
    )
    os.environ["QT_QPA_PLATFORM"] = f"offscreen:configfile={screen}"
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDoubleSpinBox, QPushButton, QSlider, QTabWidget

    from qv.app import window as q

    app = q.QApplication([])
    q.QIcon.setThemeName("Papirus-Dark")
    q.apply_settings(
        {
            **q.SETTINGS,
            "close_on_blur": "off",
            "book_theme": "dark",
            "creative_projects": "off",
            "hover_previews": "off",
        }
    )
    w = q.QuickView()

    def ready():
        for _ in range(300):
            QTest.qWait(40)
            if (
                w._shell
                and w._shell.body()
                and not w._render_job
                and not w._folder_scan
            ):
                return w._shell.body()
        raise RuntimeError(w.current_path)

    def shot(key):
        w.set_panel_size(1080, 720)
        QTest.qWait(200)
        panel = w.panel.grab()
        print(key, panel.size(), flush=True)
        if not panel.save(str(SHOTS / f"demo-{key}.png")):
            raise OSError(key)

    try:
        for name, key in [
            ("Ridge.gpx", "ridge"),
            ("Loop.geojson", "loop"),
            ("Loading.har", "loading"),
            ("Theme.json5", "theme"),
            ("Readings.jsonl", "readings"),
            ("Trail.patch", "patch"),
            ("Report.ips", "crash"),
            ("Journal.textpack", "journal"),
            ("Survey.rst", "survey"),
            ("Distance.tex", "distance"),
            ("Walk.srt", "walk"),
            ("Orbit.glb", "orbit"),
            ("Atlas.sketch", "atlas"),
            ("Cantarell.otf", "font"),
            ("Survey.zip", "zip"),
            ("Fieldwork", "folder"),
        ]:
            w.show_files([str(folder / name)])
            body = ready()
            if key == "atlas":
                actions = dict(
                    pair for group in w._file_actions(w.current_path) for pair in group
                )
                actions["Package Details"]()
                body = ready()
            if key == "ridge":
                body.findChild(QSlider, "elevationTracker").setValue(157)
            if key == "walk":
                w._shell.findChild(QSlider, "cueTimeline").setValue(20600)
            if key == "folder":
                w._shell.activate_mode("Treemap")
            if key == "font":
                w._shell.findChild(QDoubleSpinBox).setValue(740)
                next(
                    b for b in w._shell.findChildren(QPushButton) if b.text() == "Apply"
                ).click()
                body = ready()
            shot(key)
            if isinstance(body, QTabWidget) and body.count() > 1:
                body.setCurrentIndex(1)
            elif key in ("theme", "readings", "walk"):
                w._toggle_source_if_any()
                ready()
            elif key == "font":
                w._shell.findChild(QDoubleSpinBox).setValue(200)
                next(
                    b for b in w._shell.findChildren(QPushButton) if b.text() == "Apply"
                ).click()
                ready()
            elif key == "orbit":
                next(
                    b
                    for b in w._shell.findChildren(QPushButton)
                    if b.text() == "Lighting"
                ).click()
            elif key == "folder":
                w._shell.activate_mode("List")
            else:
                w.dismiss()
                continue
            shot(key + "-alt")
            w.dismiss()
    finally:
        w.dismiss()
        w.pool.shutdown()
        app.processEvents()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="Gallery-") as tmp:
        fixtures(Path(tmp))
        capture(Path(tmp))
