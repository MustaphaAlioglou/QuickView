"""Additional previews work locally without launching the selected file."""

import importlib.util
import io
import json
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from qv.documents import extra_formats as extra

app = QApplication.instance() or QApplication([])


class Formats(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def decode(self, name, data=None, **options):
        path = self.folder / name
        if data is not None:
            path.write_bytes(data.encode() if isinstance(data, str) else data)
        self.assertTrue(extra.detect(str(path), ""))
        with path.open("rb") as fh:
            doc = extra.decode(fh.fileno(), {"name": name, **options})
        return json.loads(json.dumps(doc, allow_nan=False))

    def test_file_detection_preserves_unrelated_yaml_and_existing_archives(self):
        self.assertTrue(extra.detect("compose.dev.yaml", "text/yaml"))
        self.assertTrue(extra.detect("cache", "application/vnd.sqlite3"))
        for name in ("other.yaml", "archive.zip", "colors.py", "logo.svg", "Dockerfile"):
            self.assertFalse(extra.detect(name, ""))
        self.assertIn(".iso", extra.DISK_IMAGES)

    def test_routes_preview_offline_with_distance_elevation_and_source(self):
        import base64

        from PIL import Image

        samples = {
            "walk.GPX": '<gpx xmlns="urn:gpx"><trk><trkseg><trkpt lat="0" lon="0"><ele>10</ele></trkpt>'
            '<trkpt lat="0" lon="0.01"><ele>35</ele></trkpt></trkseg></trk></gpx>',
            "walk.kml": "<kml><Placemark><LineString><coordinates>0,0,10 0.01,0,35</coordinates>"
            "</LineString></Placemark></kml>",
            "walk.tcx": "<TrainingCenterDatabase><Track>"
            + "".join(
                f"<Trackpoint><Position><LatitudeDegrees>0</LatitudeDegrees>"
                f"<LongitudeDegrees>{lon}</LongitudeDegrees></Position>"
                f"<AltitudeMeters>{height}</AltitudeMeters></Trackpoint>"
                for lon, height in [(0, 10), (0.01, 35)]
            )
            + "</Track></TrainingCenterDatabase>",
        }
        for name, xml in samples.items():
            with self.subTest(name=name):
                doc = self.decode(name, xml)
                self.assertEqual(doc["source"], xml)
                self.assertEqual(dict(doc["stats"])["Distance"], "1.11 km")
                self.assertEqual(dict(doc["rows"])["Ascent"], "25 m")
                with Image.open(
                    io.BytesIO(base64.b64decode(doc["image_b64"]))
                ) as image:
                    self.assertEqual(image.format, "PNG")
                    self.assertGreater(len(image.getcolors(65536)), 2)

    def test_routes_exclude_gaps_and_cross_the_date_line(self):
        doc = self.decode(
            "trip.gpx",
            '<gpx><rte><rtept lat="0" lon="179.99"/>'
            '<rtept lat="0" lon="-179.99"/></rte>'
            '<wpt lat="30" lon="30"/></gpx>',
        )
        self.assertEqual(dict(doc["stats"])["Distance"], "2.22 km")
        self.assertNotIn("Ascent", dict(doc["rows"]))
        self.assertEqual(dict(doc["stats"])["Points"], "3")

    def test_kmz_prefers_doc_kml_and_reads_google_earth_tracks(self):
        import zipfile

        data = io.BytesIO()
        track = (
            '<kml xmlns:gx="http://www.google.com/kml/ext/2.2"><gx:Track>'
            "<gx:coord>0 0 95</gx:coord><gx:coord>0 0.01 60</gx:coord>"
            "</gx:Track></kml>"
        )
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("other.kml", "<kml/>")
            archive.writestr("doc.kml", track)
        doc = self.decode("tour.kmz", data.getvalue())
        self.assertEqual(doc["source"], track)
        self.assertEqual(dict(doc["rows"])["Descent"], "35 m")

    def test_kmz_limits_decompressed_xml(self):
        import zipfile

        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("doc.kml", b" " * (8 << 20) + b"<kml/>")
        with self.assertRaisesRegex(ValueError, "8 MiB"):
            self.decode("large.kmz", data.getvalue())

    def test_route_rejects_invalid_or_unsafe_xml(self):
        for xml in (
            "<gpx/>",
            '<gpx><wpt lat="nan" lon="2"/></gpx>',
            '<gpx><wpt lat="91" lon="2"/></gpx>',
            '<!DOCTYPE gpx [<!ENTITY x "1">]><gpx><wpt lat="&x;" lon="0"/></gpx>',
        ):
            with self.assertRaises(ValueError):
                self.decode("trip.gpx", xml)

    def test_sqlite_tables_are_bounded_and_quoted(self):
        path = self.folder / "sample.db"
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE a (id INT)")
        db.execute('CREATE TABLE "my""table" (x TEXT, data BLOB)')
        db.executemany('INSERT INTO "my""table" VALUES (?, ?)', [("example", b"ab")] * 101)
        db.commit()
        db.close()
        original = path.read_bytes()
        doc = self.decode(path.name, table='my"table')
        self.assertEqual(doc["tables"], ["a", 'my"table'])
        self.assertEqual(doc["headers"], ["x", "data"])
        self.assertEqual(doc["rows"][0], ["example", "2 bytes"])
        self.assertEqual(len(doc["rows"]), 100)
        self.assertTrue(doc["notice"])
        self.assertEqual(original, path.read_bytes())

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "PyYAML unavailable")
    def test_compose_lists_services_and_omits_secrets(self):
        doc = self.decode(
            "docker-compose.yml",
            """services:
  web:
    image: caddy
    ports: ["8080:80"]
    environment: {PASSWORD: hidden}
  api:
    build: .
    depends_on: [web]
""",
        )
        self.assertEqual(doc["rows"][0][:3], ["web", "caddy", "8080:80"])
        self.assertIn("web", doc["rows"][1])
        self.assertNotIn("hidden", str(doc))

    def test_notebook_returns_markdown_source_and_saved_text_only(self):
        notebook = {
            "cells": [
                {"cell_type": "markdown", "source": ["# Hello"]},
                {
                    "cell_type": "code",
                    "source": "print(1)",
                    "outputs": [{"data": {"text/html": "<script>evil</script>", "text/plain": ["1"]}}],
                },
            ]
        }
        doc = self.decode("book.ipynb", json.dumps(notebook))
        self.assertEqual(doc["cells"], [["markdown", "# Hello", ""], ["code", "print(1)", "1"]])

    def test_palette_and_gradient_keep_valid_hex_colours(self):
        doc = self.decode("x.gpl", "GIMP Palette\n255 128 0 Orange\n999 0 0 Bad\n")
        self.assertEqual(doc["swatches"], [["#ff8000", "Orange"]])
        doc = self.decode("x.ggr", "GIMP Gradient\nName: Mix\n1\n0 .5 1 1 0 0 1 0 0 1 1 0 0\n")
        self.assertEqual(doc["gradient"], [[0, "#ff0000"], [1, "#0000ff"]])

    def test_deb_inspects_control_metadata_without_extracting_payload(self):
        control = b"Package: test-pkg\nVersion: 1.2\nDescription: Demo\n"
        buf = io.BytesIO()
        with tarfile.open(mode="w:gz", fileobj=buf) as archive:
            info = tarfile.TarInfo("./control")
            info.size = len(control)
            archive.addfile(info, io.BytesIO(control))

        def entry(name, data):
            header = f"{name:<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(data):<10}`\n"
            return header.encode() + data + b"\n" * (len(data) % 2)

        data = b"!<arch>\n" + entry("debian-binary", b"2.0\n") + entry("control.tar.gz", buf.getvalue())
        doc = self.decode("sample.deb", data)
        self.assertEqual(dict(doc["rows"])["Package"], "test-pkg")
        self.assertEqual(dict(doc["rows"])["Version"], "1.2")

    def test_flatpak_reference_skips_keys(self):
        doc = self.decode("a.flatpakref", "[Flatpak Ref]\nName=org.example.App\nGPGKey=hidden")
        self.assertEqual(dict(doc["rows"])["Name"], "org.example.App")
        self.assertNotIn("hidden", str(doc))
        for name in ("sample.flatpak", "sample.rpm", "sample.AppImage"):
            self.assertTrue(extra.detect(name, ""))

    @unittest.skipUnless(shutil.which("mksquashfs") and shutil.which("unsquashfs"), "squashfs-tools")
    def test_appimage_reads_embedded_squashfs(self):
        (self.folder / "AppRun").write_text("No commands run")
        payload = self.folder / "payload"
        subprocess.run(
            ["mksquashfs", str(self.folder / "AppRun"), str(payload), "-noappend", "-processors", "1"],
            capture_output=True,
            check=True,
        )
        doc = self.decode(
            "test.AppImage", b"\x7fELF\x02\x01\x01\x00AI\x02" + bytes(64) + payload.read_bytes()
        )
        self.assertIn("AppRun", str(doc["rows"]))

    @unittest.skipUnless(shutil.which("openssl"), "openssl")
    def test_certificate_shows_expiry_and_issuer(self):
        if not importlib.util.find_spec("cryptography"):
            self.skipTest("cryptography unavailable")
        path = self.folder / "sample.crt"
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "ed25519",
                "-nodes",
                "-subj",
                "/CN=Sample",
                "-days",
                "1",
                "-keyout",
                str(self.folder / "private"),
                "-out",
                str(path),
            ],
            check=True,
            capture_output=True,
        )
        doc = self.decode(path.name)
        self.assertEqual(dict(doc["rows"])["Issuer"], "CN=Sample")
        self.assertTrue(dict(doc["rows"])["Expires"])
        self.assertNotIn("PRIVATE", str(doc))

    def test_3d_model_is_normalized_and_finite(self):
        mesh = self.decode("test.obj", "v 0 0 0\nv 2 0 0\nv 1 3 0\nf -3 -2 -1\n")
        self.assertEqual(len(mesh["triangles"]), 1)
        self.assertTrue(all(-1 <= value <= 1 for vertex in mesh["triangles"][0] for value in vertex))
        binary = bytes(80) + struct.pack("<I12fH", 1, 0, 0, 1, 0, 0, 0, 2, 0, 0, 1, 3, 0, 0)
        self.assertEqual(mesh["triangles"], self.decode("a.stl", binary)["triangles"])
        with self.assertRaises(ValueError):
            self.decode("bad.obj", "v nan 2 3\nv 2 3 0\nv 1 2 3\nf 1 2 3\n")

    def test_font_renders_user_sample_and_character_sheet(self):
        fonts = list(Path("/usr/share/fonts").rglob("*.ttf"))
        if not fonts:
            self.skipTest("No sample font")
        self.decode("test.ttf", fonts[0].read_bytes(), sample="Hello")
        doc = self.decode("test.ttf", sample="ABC")
        self.assertTrue(doc["family"])
        self.assertNotEqual(doc["pixels"], self.decode("test.ttf", characters=True)["pixels"])

    def test_notebook_displays_markdown_without_fetching_untrusted_html(self):
        from qv.preview.extra_widgets import notebook

        cells = [["markdown", "# Title\n<img src='file:///private'>", ""], ["code", "print(123)", "123"]]
        view = notebook(cells)
        self.addCleanup(view.deleteLater)
        self.assertIn("Title", view.toPlainText())
        self.assertNotIn("# Title", view.toPlainText())
        self.assertIn("print(123)", view.toPlainText())
        self.assertFalse(view.openLinks())

    def test_mesh_drag_and_reset(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest

        from qv.preview.extra_widgets import Mesh

        mesh = Mesh([[[0, 0, 0], [1, 0, 0], [0, 1, 0]]], "#3388ff")
        self.addCleanup(mesh.deleteLater)
        mesh.resize(400, 300)
        mesh.show()
        first = mesh.grab().toImage()
        QTest.mousePress(mesh, Qt.LeftButton, pos=QPoint(200, 200))
        QTest.mouseMove(mesh, QPoint(300, 250))
        QTest.mouseRelease(mesh, Qt.LeftButton, pos=QPoint(300, 250))
        self.assertNotEqual(mesh.grab().toImage(), first)
        mesh.reset()
        self.assertEqual(mesh.grab().toImage(), first)

    def test_window_can_switch_data_tables(self):
        from unittest.mock import patch

        from PySide6.QtWidgets import QComboBox

        from qv.app import window as q
        from tests.support.qt import Job

        with patch.object(q, "SandboxJob", Job):
            w = q.QuickView()
            self.addCleanup(w.deleteLater)
            self.addCleanup(w.dismiss)
            path = self.folder / "store.db"
            path.touch()
            w.show_files([str(path)])
            doc = {
                "kind": "SQLite",
                "headers": ["First"],
                "rows": [["value"]],
                "tables": ["Alpha", "Beta"],
                "table": "Alpha",
            }
            w._render_job.frame(json.dumps(doc).encode())
            self.assertEqual(w._shell.body().item(0, 0).text(), "value")
            w._shell.bar.findChild(QComboBox).setCurrentIndex(1)
            self.assertEqual(w._render_job.request["table"], "Beta")

    def test_install_checks_preview_hash_and_never_overwrites(self):
        from hashlib import sha256

        sample = self.folder / "sample.ttf"
        sample.write_bytes(b"sample")
        digest = sha256(b"sample").hexdigest()
        destination = self.folder / "fonts"
        with self.assertRaises(ValueError):
            extra.install_font(sample, "different", destination)
        extra.install_font(sample, digest, destination)
        with self.assertRaises(FileExistsError):
            extra.install_font(sample, digest, destination)
        self.assertEqual((destination / "sample.ttf").read_bytes(), b"sample")

    @unittest.skipUnless(shutil.which("git") and shutil.which("bwrap"), "git and bwrap")
    def test_repository_status_and_log(self):
        def git(*args):
            subprocess.run(["git", *args], cwd=self.folder, check=True, capture_output=True)

        git("init", "-b", "demo")
        git(
            "-c",
            "user.name=Sample",
            "-c",
            "user.email=sample@example.com",
            "commit",
            "--allow-empty",
            "-m",
            "First",
        )
        (self.folder / "notes").write_text("demo")
        result = subprocess.run(
            extra.repository_command(self.folder), input=b"", capture_output=True, timeout=10, check=False
        )
        if b"namespace" in result.stderr:
            self.skipTest("Namespaces unavailable")
        self.assertEqual(result.returncode, 0, result.stderr)
        doc = json.loads(result.stdout)
        self.assertIn("demo", str(doc["stats"]))
        self.assertIn("notes", str(doc["rows"]))
        self.assertIn("First", str(doc["rows"]))

    def test_font_sample_accepts_space_q_and_enter_without_dismissing(self):
        from unittest.mock import patch

        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLineEdit

        from qv.app import window as q
        from tests.support.qt import Job

        fonts = list(Path("/usr/share/fonts").rglob("*.ttf"))
        if not fonts:
            self.skipTest("No sample font")
        doc = self.decode("sample.ttf", fonts[0].read_bytes())
        with patch.object(q, "SandboxJob", Job), patch.object(q.QuickView, "open_externally") as launch:
            w = q.QuickView()
            self.addCleanup(w.deleteLater)
            self.addCleanup(w.dismiss)
            w.show_files([str(self.folder / "sample.ttf")])
            w._render_job.frame(json.dumps(doc).encode())
            box = w._shell.body().findChild(QLineEdit, "fontSample")
            app.processEvents()
            box.setFocus()
            app.processEvents()
            QTest.keyClicks(box, "A quick look")
            QTest.keyClick(box, Qt.Key_Return)
            launch.assert_not_called()
            self.assertEqual(w._render_job.request["sample"], "A quick look")

    @unittest.skipUnless(shutil.which("mkfs.ext4") and os.path.exists("/usr/bin/7z"), "ext4 tools and 7z")
    def test_disk_image_with_zero_header_is_not_an_empty_tar(self):
        from qv.rendering import renderers

        files = self.folder / "fixtures"
        files.mkdir()
        (files / "notes.txt").write_bytes(b"sample")
        disk = self.folder / "disk.img"
        with disk.open("wb") as out:
            out.truncate(12 << 20)
        subprocess.run(
            ["mkfs.ext4", "-q", "-d", str(files), "-F", str(disk)], check=True, capture_output=True
        )
        with disk.open("rb") as fh:
            doc = renderers.list_archive(fh.fileno(), disk.name)
            self.assertIn("notes.txt", [item[0] for item in doc["entries"]])
            self.assertEqual(
                renderers.read_archive_member(fh.fileno(), "notes.txt", archive_name=disk.name), b"sample"
            )

    def test_show_preserves_author_order_before_user_sorts(self):
        from qv.preview.extra_widgets import body

        doc = {
            "kind": "Repository",
            "headers": ["A", "B"],
            "rows": [["1", "first"], ["3", "second"], ["2", "third"]],
        }
        view = body(None, None, doc, None, None)
        self.addCleanup(view.deleteLater)
        self.assertEqual([view.item(i, 1).text() for i in range(3)], ["first", "second", "third"])

    def test_malformed_worker_reply_is_rejected(self):
        from unittest.mock import patch

        from qv.app import window as q
        from tests.support.qt import Job

        with patch.object(q, "SandboxJob", Job):
            w = q.QuickView()
            self.addCleanup(w.deleteLater)
            self.addCleanup(w.dismiss)
            path = self.folder / "file.db"
            path.touch()
            w.show_files([str(path)])
            w._render_job.frame(b"invalid")
            w._render_job.frame(b'{"kind":"SQLite"}')
            w._render_job.done(False, "invalid")
            self.assertFalse(hasattr(w._shell, "extra_doc"))

    def test_external_reader_marks_truncated_output_instead_of_claiming_exact_count(self):
        from unittest.mock import patch

        from qv.rendering import renderers

        path = self.folder / "example.img"
        path.write_bytes(b"test")
        # A simple stand-in for bsdtar's one-name-per-line output.
        with (
            patch.object(renderers, "ARCHIVE_LIST_BYTES", 12),
            patch.object(
                renderers, "ARCHIVE_TOOLS", [(sys.executable, ["-c", "print('item.txt\\nlonger.txt')"])]
            ),
            path.open("rb") as fh,
        ):
            listing = renderers.list_archive(fh.fileno(), path.name)
        self.assertFalse(listing["count_exact"])
        self.assertTrue(listing["truncated"])
        self.assertEqual([row[0] for row in listing["entries"]], ["item.txt"])


if __name__ == "__main__":
    unittest.main()
