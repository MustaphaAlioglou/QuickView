"""Project export jobs only run allowlisted, parameterized commands."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.

from qv.artcraft import project_export as exports


class ExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "source.pcraft"
        self.source.write_bytes(b"original")
        self.dest = Path(temp.name) / "out.png"
        runner = patch("qv.artcraft.project_export._run", side_effect=self.command)
        self.runner = runner.start()
        self.addCleanup(runner.stop)

    def command(self, directory, app, *args, **kwargs):
        if "info" in args:
            return json.dumps(self.doc).encode()
        self.dest.write_bytes(b"render")
        return b""

    def test_unknown_action_and_bad_dest_are_rejected_before_launch(self):
        for app, label, dest in [
            ("unknown", "Export Frame", self.dest),
            ("photocraft", "run", self.dest),
            ("photocraft", "Flatten Image", self.source),
            ("photocraft", "Flatten Image", self.dest.with_suffix(".exe")),
        ]:
            with self.assertRaises(ValueError):
                exports.export(app, label, self.source, dest)
        self.runner.assert_not_called()
        self.assertEqual(self.source.read_bytes(), b"original")

    def test_layer_export_uses_layer_identifier(self):
        self.doc = {"layers": [{"id": 72}, {"id": 91}]}
        exports.export("photocraft", "Export Layer", self.source, self.dest, index=1)
        args = self.runner.call_args.args
        self.assertEqual(json.loads(args[args.index("--params") + 1])["layer"], 91)

    def test_frame_export_skips_empty_pages(self):
        self.doc = {"pages": [{"frames": []}, {"frames": [{"id": 23}]}]}
        exports.export("figcraft", "Export Frame", self.source, self.dest)
        self.assertIn("--node=23", self.runner.call_args.args)

    def test_invalid_index_prevents_unintended_export(self):
        self.doc = {"layers": [{"id": 72}]}
        for index in (-1, 1):
            with self.assertRaises(ValueError):
                exports.export(
                    "photocraft", "Export Layer", self.source, self.dest, index
                )
        self.assertFalse(self.dest.exists())

    def test_animation_frame_index(self):
        self.doc = {"frames": 5}
        exports.export("anicraft", "Render Frame", self.source, self.dest, index=2)
        args = self.runner.call_args.args
        self.assertEqual(args[args.index("--frame") + 1], "3")


if __name__ == "__main__":
    unittest.main()
