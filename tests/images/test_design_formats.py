"""Selected-project previews use only the open file, even when assets are linked."""

import base64
import gzip
import io
import os
import struct
import tempfile
import unittest
import zipfile
import zlib
from urllib.parse import quote
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.

from PySide6.QtGui import QImage
from tests.support.qt import app
from qv.rendering.renderers import _encode
from qv.images import design_formats as design


class Projects(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = app

    def preview(self, ext, data):
        with tempfile.TemporaryFile() as f:
            f.write(data)
            f.flush()
            result = design.decode(f.fileno(), "scene." + ext)
        for row in result["rows"]:
            self.assertEqual(len(row), len(result["headers"]))
            self.assertTrue(all(isinstance(v, str) for v in row))
        return result

    def image(self, result):
        png = base64.b64decode(result["image_b64"])
        self.assertTrue(png.startswith(b"\x89PNG"))
        img = QImage.fromData(png)
        self.assertFalse(img.isNull())
        self.assertLessEqual(max(img.width(), img.height()), 1600)
        return img

    def test_blend_thumbnail_is_bottom_up_and_gzip_supported(self):
        pixels = struct.pack("<ii", 1, 2) + bytes.fromhex("00ff00ff ff0000ff")
        scene = b"BLENDER-v402" + struct.pack("<4sI16x", b"TEST", len(pixels)) + pixels
        for extension, data in (("blend", scene), ("blend1", gzip.compress(scene))):
            result = self.preview(extension, data)
            self.assertEqual(self.image(result).pixelColor(0, 0).name(), "#ff0000")
            self.assertIn("4.02", str(result["stats"]))

    def test_extended_blender_header_and_zstandard(self):
        scene = b"BLENDER17-01v0501" + struct.pack("<4sIQQQii", b"TEST", 0, 0, 12, 1, 1, 1)
        scene += bytes.fromhex("ff0000ff")
        self.assertEqual(self.image(self.preview("blend", scene)).pixelColor(0, 0).name(), "#ff0000")
        try:
            from compression.zstd import compress
        except ImportError:
            return
        result = self.preview("blend", compress(scene))
        self.assertIn("Zstandard", str(result["stats"]))
        self.assertIn("5.01", str(result["stats"]))
        self.image(result)

    def test_freecad_objects_and_embedded_preview(self):
        doc = b'<Document><Objects><Object type="Part::Feature" name="Base"/></Objects></Document>'
        img = QImage(20, 20, QImage.Format.Format_ARGB32)
        img.fill(0xFF00FF00)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("Document.xml", doc)
            z.writestr("thumbnails/Thumbnail.png", _encode(img))
        result = self.preview("FCStd", out.getvalue())
        self.assertIn("Part::Feature", str(result["rows"]))
        self.assertIn("Base", result["source"])
        self.assertEqual(self.image(result).pixelColor(0, 0).name(), "#00ff00")

    def test_gimp_layer_summary_without_decodable_pixels(self):
        header = b"gimp xcf v011\0" + struct.pack(">IIII8xQQ", 400, 600, 0, 150, 54, 0)
        layer = struct.pack(">IIII", 400, 600, 1, 6) + b"Paint\0"
        result = self.preview("xcf", header + layer)
        self.assertIn("Paint", str(result["rows"]))
        self.assertIn("600", str(result["stats"]))

    @unittest.skipUnless(os.access("/usr/bin/magick", os.X_OK), "ImageMagick required")
    def test_gimp_composite_from_run_length_encoded_tile(self):
        def words(*values):
            return struct.pack(">" + "I" * len(values), *values)

        # A 2x2 red RGBA tile in an uncompressed project with RLE pixel data.
        data = b"gimp xcf file\0" + words(2, 2, 0, 17, 1) + b"\1" + words(0, 0)
        data += words(len(data) + 12, 0, 0)
        data += words(2, 2, 1, 6) + b"Paint\0" + words(6, 4, 255, 8, 4, 1, 0, 0)
        data += words(len(data) + 8, 0)
        data += words(2, 2, 4, len(data) + 20, 0)
        data += words(2, 2, len(data) + 16, 0)
        data += bytes.fromhex("03ff 0300 0300 03ff")
        doc = self.preview("xcf", data)
        self.assertEqual(self.image(doc).pixelColor(0, 0).name(), "#ff0000")

    def test_kicad_board_and_schematic(self):
        board = b'(kicad_pcb (footprint "R_0402" (at 10 10) (property "Reference" "R1")) (segment (start 10 10) (end 50 20) (layer "F.Cu")))'
        schematic = b'(kicad_sch (symbol (lib_id "Device:R") (at 10 10) (property "Reference" "R1")) (wire (pts (xy 10 10) (xy 40 20))))'
        for ext, raw in (("kicad_pcb", board), ("kicad_sch", schematic)):
            result = self.preview(ext, raw)
            self.assertIn("R1", str(result["rows"]))
            self.assertEqual(result["source"], raw.decode())
            self.image(result)

    def test_drawio_plain_and_compressed_diagrams(self):
        xml = b'<mxGraphModel><root><mxCell id="a" value="Start" vertex="1"><mxGeometry x="5" y="5" width="80" height="30" /></mxCell><mxCell id="b" value="End" vertex="1"><mxGeometry x="105" y="55" width="80" height="30" /></mxCell><mxCell edge="1" source="a" target="b" /></root></mxGraphModel>'
        packed = base64.b64encode(zlib.compress(quote(xml).encode())[2:-4])
        for data in (xml, b'<mxfile><diagram name="Plan">' + packed + b"</diagram></mxfile>"):
            result = self.preview("drawio", data)
            self.assertIn("Start", str(result["rows"]))
            self.assertIn("End", str(result["rows"]))
            self.image(result)

    def test_kdenlive_timeline_and_asset_refs(self):
        raw = b'<mlt><profile frame_rate_num="25" frame_rate_den="1"/><chain id="c"><property name="resource">missing.mp4</property></chain><playlist id="playlist0"><blank length="12"/><entry producer="c" in="2" out="76"/></playlist></mlt>'
        result = self.preview("kdenlive", raw)
        self.assertIn("missing.mp4", str(result["rows"]))
        self.assertIn("playlist0", str(result["rows"]))
        self.image(result)

    def test_reject_invalid_or_excessive_documents(self):
        for kind, data in (
            ("drawio", b'<!DOCTYPE root [<!ENTITY a "huge">]><mxGraphModel/>'),
            ("kicad_pcb", b"(kicad_pcb " + 500 * b"("),
            ("blend", b"foo"),
            ("xcf", b"bar"),
            ("kdenlive", b"<html/>"),
        ):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.preview(kind, data)


if __name__ == "__main__":
    unittest.main()
