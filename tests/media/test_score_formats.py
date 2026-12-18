"""Scores and audio projects are decoded from one read-only descriptor."""

import base64
import io
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.

from PIL import Image

from qv.media import score_formats as score

MUSIC = """<?xml version="1.0"?>
<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">
<score-partwise><work><work-title>Study</work-title></work>
<part-list><score-part id="P1"><part-name>Violin</part-name></score-part></part-list>
<part id="P1"><measure><note><pitch><step>G</step><octave>4</octave></pitch></note></measure></part>
</score-partwise>"""

MUSE = """<museScore><Score><metaTag name="workTitle">March</metaTag>
<Part><Staff id="1"/><trackName>Piano</trackName></Part>
<Staff id="1"><Measure><voice><Chord><Note><pitch>55</pitch></Note></Chord></voice></Measure></Staff>
</Score></museScore>"""


class ScoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sample"

    def decode(self, name, data=None):
        if data is not None:
            self.path.write_text(data)
        with self.path.open("rb") as fh:
            doc = score.decode(fh.fileno(), name)
        self.assertIn(Path(name).suffix.lower(), score.KINDS)
        for row in doc["rows"]:
            self.assertEqual(len(row), len(doc["headers"]))
            self.assertTrue(all(isinstance(c, str) for c in row))
        if doc.get("image_b64"):
            img = Image.open(io.BytesIO(base64.b64decode(doc["image_b64"])))
            self.assertEqual(img.format, "PNG")
            self.assertLessEqual(max(img.size), 1600)
        return json.loads(json.dumps(doc, allow_nan=False))

    def test_musicxml_and_musescore(self):
        for name, data, title, part in (
            ("Study.MUSICXML", MUSIC, "Study", "Violin"),
            ("March.mscx", MUSE, "March", "Piano"),
        ):
            doc = self.decode(name, data)
            self.assertEqual(dict(doc["stats"])["Title"], title)
            self.assertIn(part, doc["rows"][0])
            self.assertIn("G", str(doc["rows"]))
            self.assertIn("<", doc["source"])
            self.assertTrue(doc["image_b64"])

    def test_mxl_manifest_and_mscz_thumbnail(self):
        with zipfile.ZipFile(self.path, "w") as archive:
            archive.writestr("metadata.xml", "<metadata/>")
            archive.writestr(
                "META-INF/container.xml",
                '<container><rootfiles><rootfile full-path="scores/main.xml" /></rootfiles></container>',
            )
            archive.writestr("scores/main.xml", MUSIC)
        self.assertEqual(dict(self.decode("study.mxl")["stats"])["Title"], "Study")
        png = io.BytesIO()
        Image.new("RGB", (72, 110), "pink").save(png, "PNG")
        with zipfile.ZipFile(self.path, "w") as archive:
            archive.writestr("March.mscx", MUSE)
            archive.writestr("Thumbnails/thumbnail.png", png.getvalue())
        art = self.decode("March.mscz")["image_b64"]
        self.assertEqual(Image.open(io.BytesIO(base64.b64decode(art))).size, (72, 110))

    def test_aup_uses_track_offsets_and_sample_rate(self):
        doc = self.decode(
            "voice.aup",
            '<project xmlns="http://audacity.sourceforge.net/xml/" rate="44100"><wavetrack name="Voice" rate="44100"><waveclip offset="1"><sequence numsamples="88200"/></waveclip></wavetrack><labeltrack name="Notes"><label t="1" t1="2"/></labeltrack></project>',
        )
        self.assertIn("Voice", doc["rows"][0])
        self.assertIn("Notes", doc["rows"][1])
        self.assertIn("3.00 s", doc["rows"][0])
        self.assertTrue(doc["image_b64"])

    def create_aup3(self):
        db = sqlite3.connect(self.path)
        db.execute(
            "create table sampleblocks(blockid integer primary key,summin real,summax real,sumrms real,samples blob)"
        )
        db.execute("insert into sampleblocks values(1,-0.5,0.8,0.2,zeroblob(256))")
        db.commit()
        db.close()

    def test_aup3_readonly_sample_blocks(self):
        self.create_aup3()
        before = self.path.read_bytes()
        doc = self.decode("voice.aup3")
        self.assertIn("0.800", doc["rows"][0])
        self.assertTrue(doc["image_b64"])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertNotIn("source", doc)

    def test_aup3_above_64_mib_in_worker(self):
        from qv.app import window as q
        import tests.support.qt  # noqa: F401 - Initialize QApplication.
        from PySide6.QtCore import QEventLoop, QTimer

        if not q.find_bwrap():
            self.skipTest("Requires bubblewrap")
        self.create_aup3()
        with self.path.open("ab") as fh:
            fh.truncate(65 << 20)
        window = q.QuickView()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.pool.shutdown)
        loop = QEventLoop()
        frames, result = [], []

        def done(ok, error):
            result.append((ok, error))
            loop.quit()

        q.SandboxJob(window.pool, str(self.path), dict(op="extra", name="voice.aup3"),
                     frames.append, done, window)
        QTimer.singleShot(12000, loop, loop.quit)
        loop.exec()
        self.assertTrue(result and result[0][0], result)
        self.assertIn("0.800", json.loads(frames[0])["rows"][0])

    def test_reject_entities_and_oversized_projects(self):
        with self.assertRaises(ValueError):
            self.decode(
                "bad.musicxml",
                '<!DOCTYPE x [<!ENTITY test "test">]><score-partwise>&test;</score-partwise>',
            )
        with self.path.open("wb") as fh:
            fh.truncate(2048 * 1024 * 1024)
        with self.assertRaises(ValueError):
            self.decode("bad.aup3")


if __name__ == "__main__":
    unittest.main()
