"""Creative helpers receive a private copy and return bounded preview data."""

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.

from qv.artcraft import creative


class CreativeTests(unittest.TestCase):
    def setUp(self):
        self.file = tempfile.TemporaryFile()
        self.addCleanup(self.file.close)
        self.file.write(b"project data")
        self.file.flush()
        self.fd = self.file.fileno()

    def test_no_arbitrary_commands_or_paths(self):
        with patch("qv.artcraft.creative.subprocess.run") as run:
            for name, app in [
                ("a.svg", "../../sh"),
                ("a.svg --script", "vectorcraft"),
                ("a.svg", "VECTORCRAFT"),
            ]:
                with self.assertRaises(RuntimeError):
                    creative.preview(self.fd, name, app, 500)
            run.assert_not_called()

    def test_artboard_selection_and_private_copy(self):
        calls = []

        def fake(directory, app, *args):
            self.assertEqual(app, "vectorcraft")
            self.assertEqual(
                (directory / "source.vectorcraft").read_bytes(), b"project data"
            )
            calls.append(args)
            if "info" in args:
                return json.dumps(
                    {
                        "artboards": [{"name": "Cover"}, {"name": "End"}],
                        "info": {"objects": 12},
                    }
                ).encode()
            raise RuntimeError("renderer unavailable")

        with patch("qv.artcraft.creative._run", fake):
            data = creative.preview(
                self.fd, "../../--cmd.vectorcraft", "vectorcraft", 512, 1
            )
        self.assertEqual(data["artboards"], ["Cover", "End"])
        self.assertEqual(data["properties"]["Objects"], "12")
        self.assertEqual(calls[1][calls[1].index("--artboard") + 1], "1")
        self.assertNotIn("image_b64", data)
        self.assertEqual(self.file.tell(), len(b"project data"))

    def test_does_not_evaluate_project_expressions(self):
        self.file.seek(0)
        self.file.write(b'{"transform":{"expr":{"enabled":true,"text":"40"}}}')
        self.file.flush()
        with patch("qv.artcraft.creative.subprocess.run") as run:
            with self.assertRaises(RuntimeError):
                creative.preview(self.fd, "example.ecproj", "effectcraft", 512)
            run.assert_not_called()

    def test_limits(self):
        with patch("qv.artcraft.creative.subprocess.run") as run:
            with patch("os.pread", return_value=b""), self.assertRaises(RuntimeError):
                creative.preview(self.fd, "a.pcraft", "photocraft", 128)
            os.ftruncate(self.fd, 2**30)
            with self.assertRaises(RuntimeError):
                creative.preview(self.fd, "a.pcraft", "photocraft", 128)
            run.assert_not_called()

    def test_audio_session(self):
        text = b"SAMPLE RATE:\t48000\n# OF AUDIO TRACKS:\t1\nFilename\tLocation\nBass\tAudio Files/Bass.wav\n\nTRACK NAME:\tBass\n"
        with patch("qv.artcraft.creative._run", return_value=text) as run:
            data = creative.preview(self.fd, "demo.scraft", "soundcraft", 128)
        self.assertEqual(data["properties"]["Sample Rate"], "48000")
        self.assertEqual(data["assets"], ["Audio Files/Bass.wav"])
        self.assertEqual(data["channels"], ["Bass"])
        self.assertEqual(run.call_count, 1)

    @unittest.skipUnless(
        shutil.which("bwrap") and Path("/usr/bin/vectorcraft-cli").is_file(),
        "requires bubblewrap and VectorCraft",
    )
    def test_real_svg_in_sandbox(self):
        from qv.app import window as quickview

        self.file.seek(0)
        self.file.write(
            b'<svg xmlns="http://www.w3.org/2000/svg" width="60" height="60">'
            b'<rect width="32" height="32" fill="red"/></svg>'
        )
        self.file.flush()
        result = subprocess.run(
            quickview.sandbox_flags(shutil.which("bwrap"))
            + [
                "--chdir",
                str(Path(quickview.__file__).parents[2]),
                "--",
                sys.executable,
                "-B",
                "-c",
                'import json; from qv.artcraft import creative; print(json.dumps(creative.preview(0,"file.svg","vectorcraft",128)))',
            ],
            check=False,
            stdin=self.file,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(base64.b64decode(data["image_b64"]).startswith(b"\x89PNG"))
        self.assertTrue(data["artboards"])


if __name__ == "__main__":
    unittest.main()
