"""VS Code themes are colour data, never executable extensions."""
import io
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
import zipfile

from qv.desktop import code_themes
from qv.rendering import renderers

THEME = {
    "name": "Sun",
    "colors": {"editor.foreground": "#252525", "editor.background": "#fafafa",
               "statusBar.background": "#aaa"},
    "tokenColors": [{"scope": ["storage.type.function.python", "keyword"],
                     "settings": {"foreground": "#bc1234"}}],
}


def pack():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr("extension/package.json", json.dumps({
            "main": "./main.js", "contributes": {"themes": [
                {"label": "Day", "path": "./themes/day.json", "uiTheme": "vs"},
                {"label": "Dusk", "path": "./themes/dusk.json", "uiTheme": "vs-dark"},
            ]}}))
        z.writestr("extension/main.js", "throw Error()")
        z.writestr("extension/themes/day.json", json.dumps(THEME))
        z.writestr("extension/themes/dusk.json", '{// Inherited\n"include":"./day.json",'
                   '"colors":{"editor.background":"#222222",},}')
    return data.getvalue()


class Themes(unittest.TestCase):
    def test_search_only_offers_registry_downloads(self):
        url = "https://open-vsx.org/api/demo/sun/1/file/demo.sun.vsix"
        extensions = [{"name": "sun", "namespace": "demo", "files": {"download": target}}
                      for target in (url, "https://example.org/other", "file:///tmp/no")]
        with patch("qv.desktop.code_themes.fetch", return_value=json.dumps({"extensions": extensions}).encode()) as fetch:
            self.assertEqual(code_themes.search("sun & sky"), [["demo.sun", url]])
            self.assertIn("sun+%26+sky", fetch.call_args.args[0])
        for target in ("file:///etc/passwd", "http://open-vsx.org/api/a", "https://open-vsx.org@other/a"):
            with self.assertRaises(ValueError):
                code_themes.fetch(target)

    def test_variants_inherit_only_theme_data(self):
        day, dusk = code_themes.read_themes(pack())
        self.assertEqual([day["name"], dusk["name"]], ["Day", "Dusk"])
        self.assertEqual(dusk["colors"]["editor.background"], "#222222")
        self.assertEqual(day["tokenColors"], dusk["tokenColors"])
        self.assertNotIn("statusBar.background", day["colors"])
        self.assertNotIn("main", day)

    def test_jsonc_keeps_literal_urls_and_splits_comma_separated_scopes(self):
        theme, = code_themes.read_themes(b'''{
            "name": "https://example.org", /* comment */
            "tokenColors": [{"scope": "keyword, string", "settings": {"foreground": "#ffe"}}],
        }''')
        self.assertEqual(theme["name"], "https://example.org")
        self.assertEqual(theme["tokenColors"], [{"scope": ["keyword", "string"],
                                                "settings": {"foreground": "#ffffee"}}])

    def test_cannot_follow_external_files_or_import_unusable_rules(self):
        for doc in ({"include": "../other.json"}, {}, {"tokenColors": [
                {"scope": "x", "settings": {"foreground": "red; background:url(x)"}}]}):
            with self.assertRaises(ValueError):
                code_themes.read_themes(json.dumps(doc).encode())

    @unittest.skipUnless(shutil.which("node") and Path("src/shiki/node_modules/shiki").is_dir(), "Optional Shiki")
    def test_real_shiki_custom_syntax(self):
        theme, = code_themes.read_themes(json.dumps(THEME).encode())
        result = renderers.highlight_text(io.BytesIO(b"def test(): pass"), "a.py", 256, shiki_theme=theme)
        self.assertEqual(result["engine"], "Shiki")
        self.assertIn("#bc1234", [c.lower() for c in result["styles"]])
