"""Public decoder contracts for specialist previews."""

import base64
import io
import json
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from qv.documents import extra_formats
from qv.rendering import renderers
from tests.support.qt import app  # noqa: F401


def package(**files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return data.getvalue()


def read(name, data, **options):
    with tempfile.TemporaryFile() as f:
        f.write(data.encode() if isinstance(data, str) else data)
        f.flush()
        if name.endswith((".jsonl", ".ndjson", ".jsonc", ".json5", ".har", ".geojson")):
            return renderers.json_tree(f.fileno(), name=name)
        return extra_formats.decode(f.fileno(), {"name": name, **options})


class Expanded(unittest.TestCase):
    def test_json_dialects(self):
        for ext in ("jsonl", "ndjson"):
            self.assertEqual(read("a." + ext, '1\n\n{"a":2}')["top"], 2)
            self.assertEqual(read("a." + ext, "1\n\nbroken")["line"], 3)
        self.assertTrue(read("a.jsonc", '{"url":"https://a", /* x */}')["valid"])
        self.assertTrue(
            read("a.json5", "{key:'abc', hex:0x1a, decimal:+.5, // x\n}")["valid"]
        )
        self.assertFalse(read("a.json5", "{x: print(42)}")["valid"])

    def test_har_timing_and_tree(self):
        entries = [
            {
                "startedDateTime": f"2026-01-01T00:00:0{i}Z",
                "time": 42,
                "request": {"method": "GET", "url": "https://a.test/page?key=private"},
                "response": {"status": 200},
            }
            for i in range(2)
        ]
        doc = read("network.har", json.dumps({"log": {"entries": entries}}))
        self.assertTrue(doc["valid"])
        self.assertEqual(doc["waterfall"][1][:2], [1000, 42])
        self.assertNotIn("private", str(doc["waterfall"]))
        self.assertTrue(read("bad.har", '{"log":null}')["valid"])

    def test_geojson_keeps_tree_and_draws_geometry(self):
        doc = read(
            "map.geojson",
            json.dumps(
                {
                    "type": "FeatureCollection",
                    "features": [
                        {
                            "type": "Feature",
                            "properties": {"name": "Start"},
                            "geometry": {"type": "Point", "coordinates": [2, 3]},
                        },
                        {
                            "type": "Feature",
                            "geometry": {
                                "type": "Polygon",
                                "coordinates": [[[2, 3], [3, 4], [4, 3], [2, 3]]],
                            },
                        },
                    ],
                }
            ),
        )
        self.assertTrue(doc["tree"])
        self.assertIn("image_b64", doc["map"])
        self.assertIn(["Waypoint", "Start"], doc["map"]["rows"])
        self.assertTrue(
            read("empty.geojson", '{"type":"Point","coordinates":[]}')["valid"]
        )

    def test_profile_tracks_and_waypoint(self):
        doc = read(
            "walk.gpx",
            '<gpx><wpt lat="1" lon="2"><name>Hill</name></wpt><trk><trkseg>'
            '<trkpt lat="1" lon="2"><ele>20</ele></trkpt><trkpt lat="1" lon="3"><ele>30</ele></trkpt></trkseg></trk></gpx>',
        )
        self.assertIn(["Waypoint", "Hill"], doc["rows"])
        self.assertEqual(doc["profile"][-1][1], 30)
        self.assertEqual(len(doc["profile"]), 2)

    def test_reading_views(self):
        for name, source in [
            ("guide.rst", "Title\n=====\n\n**bold**"),
            ("paper.tex", r"\section{Title} \textbf{bold}"),
            (
                "note.textpack",
                package(**{"Note.textbundle/text.md": "# Title\n\n**bold**"}),
            ),
        ]:
            with self.subTest(name=name):
                doc = read(name, source)
                self.assertIn("<h1", doc["html"])
                self.assertIn("bold", doc["html"])
                self.assertIn("Title", doc["source"])
        self.assertNotIn("<img", read("x.rst", ".. image:: file:///etc/passwd")["html"])

    def test_crash_and_patch(self):
        doc = read(
            "a.crash",
            "Process: Quick [15]\nException Type: BAD_ACCESS\nThread 0 Crashed:\n0 libFoo run + 12",
        )
        self.assertIn(["Exception Type", "BAD_ACCESS"], doc["rows"])
        self.assertIn("libFoo", str(doc["rows"]))
        self.assertIn(
            "SIGABRT",
            str(
                read("a.ips", '{"app_name":"A"}\n{"exception":{"signal":"SIGABRT"}}')[
                    "rows"
                ]
            ),
        )
        for ext in ("diff", "patch"):
            patch = read("a." + ext, "--- a/a\n+++ b/a\n@@ -1 +1 @@\n-old\n+new\n")
            self.assertEqual(patch["rows"][-1], ["1", "old", "1", "new"])

    def test_multiple_patch_hunks_and_files(self):
        diff = "--- a/a\n+++ b/a\n@@ -1 +1 @@\n-a\n+b\n--- a/b\n+++ b/b\n@@ -3 +5 @@\n-x\n+y\n"
        rows = read("changes.diff", diff)["rows"]
        self.assertEqual(rows[2], ["", "a/b", "", "b/b"])
        self.assertEqual(rows[3], ["3", "x", "5", "y"])

    def test_design_metadata(self):
        import plistlib

        procreate = package(
            **{
                "Document.archive": plistlib.dumps(
                    {"$objects": [{"opacity": 0.5}]}, fmt=plistlib.FMT_BINARY
                )
            }
        )
        self.assertIn("Layers", str(read("art.procreate", procreate)["rows"]))
        for ext in ("dwf", "dwfx"):
            drawing = package(
                **{"manifest.xml": '<Manifest><Section Title="Level One"/></Manifest>'}
            )
            self.assertIn("Level One", str(read("drawing." + ext, drawing)["rows"]))

    def test_design_packages(self):
        for ext in ("sketch", "procreate", "dwf", "dwfx"):
            with self.subTest(ext=ext):
                doc = read(
                    "art." + ext,
                    package(
                        **{
                            "pages/a.json": '{"name":"Artboard","layers":[{}]}',
                            "Tiles/a": "data",
                        }
                    ),
                )
                self.assertIn("Tiles/a", str(doc["rows"]))
                if ext == "sketch":
                    self.assertIn("Artboard", str(doc["rows"]))

    @unittest.skipUnless(shutil.which("assimp"), "Assimp unavailable")
    def test_mesh_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            obj = root / "test.obj"
            obj.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
            for ext, fmt in (
                ("glb", "glb2"),
                ("gltf", "gltf2"),
                ("fbx", "fbxa"),
                ("3mf", "3mf"),
            ):
                with self.subTest(ext=ext):
                    path = root / ("model." + ext)
                    subprocess.run(
                        ["assimp", "export", str(obj), str(path), "-f" + fmt],
                        check=True,
                        stdout=subprocess.DEVNULL,
                    )
                    if ext == "gltf":
                        model = json.loads(path.read_text())
                        for buffer in model["buffers"]:
                            raw = (root / buffer["uri"]).read_bytes()
                            buffer["uri"] = (
                                "data:application/octet-stream;base64,"
                                + base64.b64encode(raw).decode()
                            )
                        model["materials"][0]["pbrMetallicRoughness"] = {
                            "baseColorFactor": [1, 0, 0, 1]
                        }
                        path.write_text(json.dumps(model))
                    doc = read(path.name, path.read_bytes())
                    if ext == "gltf":
                        self.assertEqual(doc["colours"], ["#ff0000"])
                    self.assertEqual(len(doc["triangles"]), 1)
                    self.assertEqual(len(doc["colours"]), 1)

    def test_variable_font(self):
        path = Path("/usr/share/fonts/abattis-cantarell-vf-fonts/Cantarell-VF.otf")
        if not path.exists() or not shutil.which("fc-query"):
            self.skipTest("Cantarell VF and fontconfig required")
        doc = read(path.name, path.read_bytes())
        self.assertIn("wght", doc["axes"])
        self.assertIn("en", dict(doc["font_info"])["Languages"])
        self.assertTrue(
            doc["pixels"]
            != read(path.name, path.read_bytes(), axes={"wght": 800})["pixels"]
        )
