"""Extension plugins route previews through the existing readers."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from qv.rendering import renderers
from qv.app import window as q
from tests.support.qt import Job


class PreviewPlugins(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.document = root / "sample.QVNOTE"
        self.document.write_text("# A Note\n")
        self.directory = root / "quickview/plugins"
        self.directory.mkdir(mode=0o700, parents=True)
        self.manifest = self.directory / "qvnote.json"
        for guard in (patch.object(q.config, "CONFIG_DIR", str(self.directory.parent)),
                      patch.object(q, "SandboxJob", Job)):
            guard.start()
            self.addCleanup(guard.stop)
        self.window = q.QuickView()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.dismiss)

    def kind(self):
        return self.window.classify(str(self.document))[0]

    def test_enabled_plugin_opens_the_tree_and_can_be_disabled_without_a_restart(self):
        self.assertEqual(self.kind(), "text")
        example = Path(__file__).resolve().parents[2] / "docs/examples/plugins/qvnote.json"
        self.manifest.write_bytes(example.read_bytes())
        self.manifest.chmod(0o600)
        self.document.write_text('{"name":"Hello"}')
        self.window.show_files([str(self.document)])
        job = self.window._render_job
        self.assertEqual(job.request["op"], "json")
        with self.document.open("rb") as stream:
            job.frame(json.dumps(renderers.json_tree(stream.fileno())).encode())
        job.done(True, "")
        self.assertEqual(self.window._shell.current_mode, "Tree")
        self.window._toggle_source_if_any()
        self.assertEqual(self.window._render_job.request["op"], "text")
        self.manifest.write_text('{"enabled":false, "reader":"json"}')
        self.document.write_text("# A Note\n")
        self.assertEqual(self.kind(), "text")

    def test_invalid_disabled_or_executable_manifests_do_not_override_a_preview(self):
        for data in ('{', '[]', '{"reader":"json"}', '{"enabled":1,"reader":"json"}',
                     '{"enabled":true,"reader":"html"}', '{"enabled":true,"reader":[]}',
                     '{"enabled":true,"reader":"json","command":"anything"}',
                     '{"enabled":true,"reader":"json"}' + ' ' * 4096):
            with self.subTest(data=data[:50]):
                self.manifest.write_text(data)
                self.manifest.chmod(0o600)
                self.assertEqual(self.kind(), "text")

    def test_only_trusted_regular_files_in_the_plugin_directory_are_considered(self):
        sibling = self.document.parent / "qvnote.json"
        sibling.write_text('{"enabled":true,"reader":"csv"}')
        sibling.chmod(0o600)
        self.assertEqual(self.kind(), "text")
        self.manifest.symlink_to(sibling)
        self.assertEqual(self.kind(), "text")
        self.manifest.unlink()
        sibling.rename(self.manifest)
        self.manifest.chmod(0o666)
        self.assertEqual(self.kind(), "text")
        self.manifest.chmod(0o600)
        self.assertEqual(self.kind(), "csv")
        self.directory.chmod(0o777)
        self.assertEqual(self.kind(), "text")
        self.directory.chmod(0o700)
        linked = self.directory.rename(self.directory.with_name("outside"))
        self.directory.symlink_to(linked, target_is_directory=True)
        self.assertEqual(self.kind(), "text")
