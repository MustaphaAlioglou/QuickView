"""End-to-end controls for tabular data and offline graphics."""

import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QStyleOptionViewItem,
    QTableView,
)

from qv.app import window as q
from qv.desktop import config
from qv.documents import extra_formats
from qv.rendering import renderers
from tests.documents.test_expanded_previews import read
from tests.support.qt import Job, app


class DataViews(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        jobs = patch.object(q, "SandboxJob", Job)
        jobs.start()
        self.addCleanup(jobs.stop)
        self.w = q.QuickView()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.dismiss)

    def preview(self, name, data):
        path = self.root / name
        if isinstance(data, str):
            path.write_text(data)
        elif data is not None:
            path.write_bytes(data)
        self.w.show_files([str(path)])
        request = self.w._render_job.request
        with path.open("rb") as f:
            if request["op"] == "csv":
                doc = renderers.delimited_table(f.fileno(), name)
            elif request["op"] == "json":
                doc = renderers.json_tree(f.fileno(), name=name)
            else:
                doc = extra_formats.decode(f.fileno(), request)
        self.w._render_job.frame(json.dumps(doc).encode())
        app.processEvents()
        return self.w._shell

    def test_settings(self):
        from qv.app.settings import Settings

        cfg = self.root / "quickview.ini"
        cfg.write_text(
            "[data]\ndata_numbers=scientific\ndata_page_size=999\ndata_freeze=2\nmodel_light=daylight\n"
        )
        opts = config.load(str(cfg))
        self.assertEqual(opts["data_page_size"], 250)
        self.assertEqual(opts["data_numbers"], "scientific")
        dlg = Settings()
        self.addCleanup(dlg.deleteLater)
        for key in (
            "data_numbers",
            "data_page_size",
            "data_freeze",
            "data_depth",
            "data_colours",
            "data_view",
            "model_background",
            "model_light",
            "route_colours",
        ):
            self.assertIn(key, dlg.fields)

    def test_database_pages_and_diagram(self):
        path = self.root / "music.sqlite"
        db = sqlite3.connect(path)
        db.executescript("""create table artists(id integer primary key);
        create table tracks("artist ID" integer references artists(id));""")
        db.executemany("insert into artists values (?)", [(n,) for n in range(26)])
        db.commit()
        db.close()
        with patch.dict(q.SETTINGS, data_page_size=25):
            shell = self.preview(path.name, None)
            tabs = shell.body()
            self.assertEqual(tabs.widget(0).rowCount(), 25)
            title = [tabs.tabText(i) for i in range(tabs.count())]
            self.assertIn("Relationships", title)
            chart = tabs.widget(title.index("Relationships"))
            self.assertIn("tracks.artist ID", chart.accessibleDescription())
            self.assertIsNotNone(chart.grab())
            next(
                b for b in shell.bar.findChildren(QPushButton) if b.text() == "Next"
            ).click()
            with path.open("rb") as f:
                page = extra_formats.decode(f.fileno(), self.w._render_job.request)
            self.assertEqual(page["rows"], [["25"]])

    def test_csv_display_does_not_change_originals(self):
        source = "count,place,code\n1000,Home,A\n2000,,B\n3000,Away,C\n"
        with patch.dict(
            q.SETTINGS, data_numbers="grouped", data_colours="blue", data_freeze=1
        ):
            shell = self.preview("values.csv", source)
            table = shell.body()
            self.assertEqual(table.item(0, 0).text(), "1000")
            options = []

            def display(row, col):
                style = QStyleOptionViewItem()
                table.itemDelegate().initStyleOption(
                    style, table.model().index(row, col)
                )
                options.append(style)
                return style

            self.assertEqual(display(0, 0).text, "1,000")
            self.assertNotEqual(
                display(0, 0).backgroundBrush, display(2, 0).backgroundBrush
            )
            self.assertNotEqual(
                display(1, 1).backgroundBrush, display(0, 1).backgroundBrush
            )
            frozen = table.findChild(QTableView, "frozenColumns")
            self.assertIs(frozen.model(), table.model())
            self.assertTrue(frozen.isColumnHidden(1))
            self.assertFalse(frozen.isHidden())
            shell.findChild(QSpinBox, "freezeCount").setValue(0)
            self.assertTrue(frozen.isHidden())
            lower = shell.findChild(QLineEdit, "rangeMinimum")
            lower.setText("2000")
            self.assertEqual(display(0, 0).backgroundBrush.style(), Qt.NoBrush)
            toggle = shell.findChild(QPushButton, "distribution")
            toggle.click()
            self.assertTrue(shell.findChild(q.QWidget, "distributionBars").isVisible())
            shell.findChild(QPushButton, "splitSource").click()
            self.assertEqual(
                shell.findChild(QPlainTextEdit, "dataSource").toPlainText(), source
            )
            self.assertIn(
                "Copy Column",
                [
                    label
                    for group in self.w._file_actions(self.w.current_path)
                    for label, _ in group
                ],
            )

    def test_split_depth_and_navigation(self):
        with patch.dict(q.SETTINGS, data_view="split", data_depth="on"):
            shell = self.preview("app.yaml", "root:\n  id: 7\n")
            self.assertIn(
                "id: 7", shell.findChild(QPlainTextEdit, "dataSource").toPlainText()
            )
            item = self.w._json_tree.topLevelItem(0).child(0)
            self.assertNotEqual(item.foreground(0), item.child(0).foreground(0))
            shell.findChild(QPushButton, "splitSource").click()
            self.assertFalse(shell.findChild(QPlainTextEdit, "dataSource").isVisible())

    def test_translation_progress(self):
        data = {
            "strings": {
                "One": {
                    "localizations": {"fr": {"stringUnit": {"state": "translated"}}}
                },
                "Two": {},
            }
        }
        shell = self.preview("demo.xcstrings", json.dumps(data))
        progress = shell.findChild(QProgressBar)
        self.assertEqual((progress.value(), progress.maximum()), (1, 2))

    def test_har_phases_do_not_repeat_tls_or_expose_secrets(self):
        entry = {
            "request": {
                "url": "https://u:private@demo.example/a?token=private",
                "method": "GET",
            },
            "response": {"status": 200},
            "startedDateTime": "2026-01-01T00:00:00Z",
            "time": 80,
            "timings": {"connect": 25, "ssl": 10, "wait": 55},
        }
        shell = self.preview("demo.har", json.dumps({"log": {"entries": [entry]}}))
        bar = shell.body().widget(0)
        self.assertNotIn("private", bar.topLevelItem(0).text(2))
        self.assertTrue(bar.topLevelItem(0).isExpanded())
        self.assertIn("TLS", bar.topLevelItem(0).child(0).text(0))
        self.assertIn("15 ms", bar.topLevelItem(0).child(0).text(0))
        self.assertFalse(bar.grab().isNull())

    def test_gettext_large_catalog(self):
        try:
            import polib
        except ImportError:
            self.skipTest("polib unavailable")
        self.assertTrue(polib)
        shell = self.preview(
            "large.po", "".join(f'msgid "Item {i}"\nmsgstr ""\n\n' for i in range(1050))
        )
        self.assertIsNotNone(shell.body())
        self.assertIn(
            "rows".title(),
            [label.text() for label in shell.inspector.findChildren(q.QLabel)],
        )
        self.assertEqual(shell.findChild(QProgressBar).value(), 0)

    def test_parquet_page_limit(self):
        try:
            import duckdb
        except ImportError:
            self.skipTest("duckdb unavailable")
        path = self.root / "test.parquet"
        with duckdb.connect() as db:
            db.execute(
                "COPY (SELECT * FROM range(101)) TO ? (FORMAT parquet)", [str(path)]
            )
        page = read(path.name, path.read_bytes(), page_size=25, page=2)
        self.assertEqual(page["rows"][0], ["50"])
        self.assertEqual(len(page["rows"]), 25)

    def test_elevation_colour_follows_preference_and_respects_gaps(self):
        import base64

        from PIL import Image

        source = (
            "<gpx><trk><trkseg>"
            + "".join(
                f'<trkpt lat="1" lon="{i}"><ele>{i * 100}</ele></trkpt>'
                for i in range(3)
            )
            + "</trkseg></trk></gpx>"
        )

        def colours(mode):
            doc = read("walk.gpx", source, route_colours=mode)
            with Image.open(io.BytesIO(base64.b64decode(doc["image_b64"]))) as img:
                return img.getpixel((320, 320)), img.getpixel((880, 320))

        left, right = colours("elevation")
        self.assertNotEqual(left, right)
        left, right = colours("solid")
        self.assertEqual(left, right)

    def test_model_controls_and_material_inspection(self):
        with patch.dict(q.SETTINGS, model_light="daylight", model_background="ivory"):
            shell = self.preview(
                "model.obj", "usemtl Lacquer\nv 0 0 0\nv 2 0 0\nv 0 1 0\nf 1 2 3\n"
            )
            mesh = shell.body()
            self.assertEqual(
                mesh.grab().toImage().pixelColor(5, 5), q.QColor("#faf6ed")
            )
            light = shell.findChild(QComboBox, "modelLight")
            self.assertEqual(light.currentData(), "daylight")
            first = mesh.grab().toImage()
            light.setCurrentIndex(light.findData("unlit"))
            self.assertNotEqual(first, mesh.grab().toImage())
            picker = shell.findChild(QComboBox, "materialPicker")
            self.assertIn("Lacquer", picker.currentText())

    @unittest.skipUnless(Path("/usr/bin/assimp").exists(), "Assimp unavailable")
    def test_embedded_gltf_texture(self):
        import base64
        import struct

        from PIL import Image

        raw = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
        png = io.BytesIO()
        Image.new("RGB", (6, 5), "#ac1306").save(png, format="PNG")
        model = {
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0}],
            "meshes": [
                {"primitives": [{"attributes": {"POSITION": 0}, "material": 0}]}
            ],
            "materials": [
                {
                    "name": "Oak",
                    "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}},
                }
            ],
            "buffers": [
                {
                    "byteLength": 36,
                    "uri": "data:application/octet-stream;base64,"
                    + base64.b64encode(raw).decode(),
                }
            ],
            "bufferViews": [{"buffer": 0, "byteLength": 36}],
            "accessors": [
                {
                    "bufferView": 0,
                    "componentType": 5126,
                    "count": 3,
                    "type": "VEC3",
                    "min": [0, 0, 0],
                    "max": [1, 1, 0],
                }
            ],
            "textures": [{"source": 0}],
            "images": [
                {
                    "uri": "data:image/png;base64,"
                    + base64.b64encode(png.getvalue()).decode()
                }
            ],
        }
        shell = self.preview("chair.gltf", json.dumps(model))
        texture = shell.findChild(q.QLabel, "textureSample")
        self.assertIsNotNone(texture)
        self.assertEqual(
            texture.pixmap().toImage().pixelColor(0, 0), q.QColor("#ac1306")
        )

    def test_blank_har_needs_intentional_source_reveal(self):
        with patch.dict(q.SETTINGS, data_view="split"):
            shell = self.preview(
                "none.har", '{"log":{"entries":[], "comment":"confidential"}}'
            )
            self.assertIsNone(shell.findChild(QPlainTextEdit, "dataSource"))

    def test_sort_and_range_on_second_database_column(self):
        path = self.root / "numbers.sqlite"
        db = sqlite3.connect(path)
        db.executescript(
            "create table t(name text,n integer);insert into t values('Anna',10),('Zoe',2)"
        )
        db.close()
        shell = self.preview(path.name, None)
        table = shell.body().widget(0)
        table.setCurrentCell(0, 1)
        self.assertTrue(shell.findChild(QLineEdit, "rangeMinimum").isVisible())
        table.sortItems(1, Qt.AscendingOrder)
        self.assertEqual(table.item(0, 1).text(), "2")

    def test_progress_label_and_split_theme(self):
        shell = self.preview(
            "counts.xcstrings",
            '{"strings":{"One":{"localizations":{"de":{"stringUnit":{"state":"translated"}}}}}}',
        )
        bar = shell.findChild(QProgressBar)
        self.assertIn("1/1", bar.text())
        self.assertEqual(
            shell.findChild(QPushButton, "splitSource").palette().button().color(),
            q.QColor(self.w.theme["btn"]),
        )

    def test_extreme_numbers_still_preview(self):
        shell = self.preview("big.csv", "name,value\nA,1e309\nB,2\nC,-0.1\n")
        self.assertIsNotNone(shell.body())

    def test_distribution_for_text_columns(self):
        shell = self.preview("strings.csv", "animal,quantity\ncat,22\ncat,8\ndog,2\n")
        self.assertIsNotNone(shell.findChild(QPushButton, "distribution"))

    def test_split_label_fits_and_frozen_rows_follow_filters(self):
        from qv.preview.file_tools import filter_rows

        with patch.dict(q.SETTINGS, data_freeze=1):
            shell = self.preview("values.csv", "city,n\nLondon,12\nSydney,5\n")
        table = shell.body()
        button = shell.findChild(QPushButton, "splitSource")
        self.assertGreaterEqual(
            button.width(), button.fontMetrics().horizontalAdvance(button.text()) + 14
        )
        filter_rows(table, "Sydney")
        self.assertTrue(table.frozen.isRowHidden(0))
        self.assertFalse(table.frozen.isRowHidden(1))
        filter_rows(table, "")
        self.assertFalse(table.frozen.isRowHidden(0))

    def test_embedded_texture_is_bounded_and_never_resolves_a_path(self):
        import struct

        from PIL import Image

        from qv.documents import mesh_materials

        pixels = io.BytesIO()
        Image.new("RGB", (300, 200), "green").save(pixels, format="PNG")
        raw = pixels.getvalue()
        doc = json.dumps(
            {
                "images": [{"uri": "file:///should-not-open"}, {"bufferView": 0}],
                "buffers": [{"byteLength": len(raw)}],
                "bufferViews": [{"buffer": 0, "byteLength": len(raw)}],
            }
        ).encode()
        glb = (
            struct.pack(
                "<4sIII4s", b"glTF", 2, 28 + len(raw) + len(doc), len(doc), b"JSON"
            )
            + doc
            + struct.pack("<I4s", len(raw), b"BIN\0")
            + raw
        )
        images = mesh_materials.inspect(glb, ".glb")
        self.assertEqual(images[0][1], "External or unavailable")
        self.assertEqual(images[1][1:3], ["300 × 200", 200])
