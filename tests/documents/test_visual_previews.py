"""Geographic, 3D and timed media previews through the worker and window."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QComboBox

from qv.app import window as q
from tests.documents.test_expanded_previews import read
from tests.support.qt import Job, app


class VisualPreviews(unittest.TestCase):
    def preview(self, name, doc):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / name
        path.touch()
        jobs = patch.object(q, "SandboxJob", Job)
        jobs.start()
        self.addCleanup(jobs.stop)
        w = q.QuickView()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.dismiss)
        w.show_files([str(path)])
        w._render_job.frame(json.dumps(doc).encode())
        app.processEvents()
        return w

    def test_choose_track_and_show_times_across_dateline(self):
        source = """<gpx>
        <trk><name>Other</name><trkseg><trkpt lat="5" lon="4"/></trkseg></trk>
        <trk><name>Crossing</name><trkseg>
        <trkpt lat="0" lon="179.99"><time>2026-01-01T23:59:00Z</time></trkpt>
        <trkpt lat="0" lon="-179.99"><time>2026-01-02T00:00:30Z</time></trkpt>
        </trkseg></trk></gpx>"""
        w = self.preview("route.gpx", read("route.gpx", source))
        picker = w._shell.bar.findChild(QComboBox, "mapLayer")
        self.assertIsNotNone(picker)
        picker.setCurrentText("Crossing")
        rows = dict(
            read("route.gpx", source, layer=w._render_job.request["layer"])["rows"]
        )
        self.assertEqual(rows["Distance"], "2.22 km")
        self.assertEqual(rows["Duration"], "0:01:30")
        self.assertEqual(rows["Start"], "2026-01-01T23:59:00Z")
        self.assertEqual(rows["End"], "2026-01-02T00:00:30Z")
        self.assertEqual(rows["Date Line"], "Crossed")

    def test_wkt_and_geopackage_features(self):
        import importlib.util
        import sqlite3
        import struct

        if not importlib.util.find_spec("shapely"):
            self.skipTest("Shapely unavailable")
        route = read("hike.wkt", "LINESTRING (0 0, 0 0.01)")
        self.assertEqual(dict(route["stats"])["Distance"], "1.11 km")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "map.gpkg"
            db = sqlite3.connect(path)
            db.executescript("""
                CREATE TABLE gpkg_contents(table_name TEXT, data_type TEXT);
                CREATE TABLE gpkg_geometry_columns(table_name TEXT, column_name TEXT, srs_id INTEGER);
                INSERT INTO gpkg_contents VALUES ('marks', 'features');
                INSERT INTO gpkg_geometry_columns VALUES ('marks', 'geom', 4326);
                CREATE TABLE marks(geom BLOB);
            """)
            db.execute(
                "INSERT INTO marks VALUES (?)",
                (struct.pack("<2sBBIBIdd", b"GP", 0, 1, 4326, 1, 1, 5, 3),),
            )
            db.commit()
            db.close()
            points = read("map.gpkg", path.read_bytes())
            self.assertEqual(points["layers"], ["marks"])
            self.assertEqual(dict(points["stats"])["Points"], "1")
            self.assertTrue(points["image_b64"])

    def test_offline_mbtiles_mosaic_obeys_tms_order_and_zoom(self):
        import base64
        import io
        import sqlite3

        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "map.mbtiles"
            db = sqlite3.connect(path)
            db.execute(
                "CREATE TABLE tiles(zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB)"
            )
            for zoom, y, colour in ((0, 0, "green"), (1, 0, "blue"), (1, 1, "red")):
                buf = io.BytesIO()
                Image.new("RGB", (16, 16), colour).save(buf, "PNG")
                db.execute(
                    "INSERT INTO tiles VALUES (?,0,?,?)", (zoom, y, buf.getvalue())
                )
            db.commit()
            db.close()
            doc = read("map.mbtiles", path.read_bytes(), layer=1)
            self.assertEqual(doc["layers"], ["Zoom 0", "Zoom 1"])
            with Image.open(io.BytesIO(base64.b64decode(doc["image_b64"]))) as image:
                self.assertEqual(image.getpixel((2, 2))[:3], (255, 0, 0))
                self.assertEqual(image.getpixel((2, image.height - 2))[:3], (0, 0, 255))

    def test_mesh_inspection(self):
        from PySide6.QtWidgets import QPushButton

        doc = read("mesh.obj", "v 0 0 0\nv 3 0 0\nv 0 5 0\nf 1 2 3")
        self.assertEqual(dict(doc["stats"])["Vertices"], 3)
        self.assertEqual(dict(doc["stats"])["Size"], "3 × 5 × 0")
        w = self.preview("mesh.obj", doc)
        camera = w._shell.bar.findChild(QComboBox, "cameraPreset")
        self.assertIsNotNone(camera)
        camera.setCurrentText("Front")
        body = w._shell.body()
        front = body.grab().toImage()
        wireframe = next(
            b for b in w._shell.bar.findChildren(QPushButton) if b.text() == "Wireframe"
        )
        wireframe.click()
        self.assertNotEqual(body.grab().toImage(), front)
        wireframe.click()
        camera.setCurrentText("Top")
        self.assertNotEqual(body.grab().toImage(), front)

    def test_points_with_original_rgb_and_elevation(self):
        import importlib.util
        import io

        if not importlib.util.find_spec("laspy"):
            self.skipTest("No laspy installed")
        import laspy
        import numpy as np

        sample = laspy.create(point_format=3, file_version="1.2")
        sample.x, sample.y, sample.z = (
            np.arange(3),
            np.arange(3),
            np.array([10, 40, 90]),
        )
        sample.red = [65535, 0, 0]
        for compressed in (
            [False, True] if laspy.LazBackend.detect_available() else [False]
        ):
            data = io.BytesIO()
            sample.write(data, do_compress=compressed)
            name = "points.laz" if compressed else "points.las"
            doc = read(name, data.getvalue())
            self.assertEqual(dict(doc["stats"])["Points"], 3)
            self.assertEqual(doc["colours"][0], "#ff0000")
            w = self.preview(name, doc)
            self.assertIsNotNone(w._shell.bar.findChild(QComboBox, "cameraPreset"))
            self.assertTrue(w._shell.body().grab().width())

    def test_subtitle_checks_retain_rows_and_jump_to_cue(self):
        from PySide6.QtWidgets import QPushButton, QSpinBox, QTreeWidget

        cues = [
            ["00:00:01", "00:00:05", "one"],
            ["00:00:04", "00:00:05", "012345678901234567890123"],
            ["00:00:30", "00:00:32", "two"],
            ["00:00:40", "00:00:39", "three"],
            ["00:90:99", "oops", "bad"],
        ]
        with patch.dict(q.SETTINGS, subtitle_cps=20, subtitle_gap=10):
            w = self.preview("test.srt", {"text": "source", "cues": cues})
        body = w._shell.body()
        tree = body.findChild(QTreeWidget)
        self.assertIn("Overlap", tree.topLevelItem(1).text(3))
        self.assertIn("24", tree.topLevelItem(1).text(3))
        self.assertIn("Gap", tree.topLevelItem(2).text(3))
        self.assertIn("Duration", tree.topLevelItem(3).text(3))
        self.assertIn("Time", tree.topLevelItem(4).text(3))
        body.findChild(QSpinBox, "subtitleSpeed").setValue(30)
        self.assertNotIn("24", tree.topLevelItem(1).text(3))
        tree.setCurrentItem(tree.topLevelItem(0))
        next(
            b for b in body.findChildren(QPushButton) if b.text() == "Next Issue"
        ).click()
        self.assertEqual(tree.currentItem().text(2), cues[1][2])
        w._shell.activate_mode("Source")
        self.assertTrue(w._code_view.isVisible())

    def test_torrent_tree_sorts_by_combined_size(self):
        w = self.preview(
            "sample.torrent",
            {
                "kind": "Torrent",
                "headers": ["File", "Bytes"],
                "rows": [["a/first", "9"], ["b/second", "5"], ["b/third", "8"]],
            },
        )
        tree = w._shell.body()
        self.assertEqual(tree.topLevelItem(0).text(1), "13")
        self.assertEqual(tree.topLevelItem(0).child(0).text(0), "third")
