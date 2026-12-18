# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.

"""Lexer choice for text previews.

Mostly about the `#!` fallback: people keep personal scripts extensionless
and rely on the shebang to say what they are, and Pygments' own content
guessing is both slow and wrong too often to use (see _shebang_lexer).
"""

import io
import sys
from pathlib import Path
import unittest

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.

from qv.rendering import renderers

try:
    import pygments  # noqa: F401
except ImportError:  # highlighting is optional, and so is testing it
    pygments = None


def lexer_for(name, text):
    """The lexer name highlight_text() settles on, or None."""
    return renderers.highlight_text(
        io.BytesIO(text.encode()), name, 1 << 20
    )["lexer"]


class HoverExcerpt(unittest.TestCase):
    def test_excerpt_preserves_decoding_without_running_analysis(self):
        from unittest.mock import patch
        for encoding in ("utf-8-sig", "utf-16"):
            raw = "Café\r\n🎵".encode(encoding)
            with patch.object(renderers, "text_stats", side_effect=AssertionError):
                doc = renderers.highlight_text(io.BytesIO(raw + b"extra"), "test.py",
                                               len(raw), excerpt=True)
            self.assertEqual(doc, {"text": "Café\n🎵"})


@unittest.skipIf(pygments is None, "Pygments is not installed")
class Shiki(unittest.TestCase):
    code = "# 🎵\r\ndef greet(name):\r\n    return 'Hi ' + name\r\n"

    def preview(self, theme=None):
        return renderers.highlight_text(io.BytesIO(self.code.encode()), "hello.py", 4096,
                                         shiki_theme=theme)

    def test_missing_or_slow_shiki_keeps_the_pygments_preview(self):
        import subprocess
        from unittest.mock import patch
        expected = self.preview()
        self.assertEqual(expected["engine"], "Pygments")
        for error in (FileNotFoundError(), subprocess.TimeoutExpired("node", 3)):
            with patch("subprocess.run", side_effect=error) as run:
                self.assertEqual(self.preview("nord"), expected)
                run.assert_called_once()

    def test_default_and_large_previews_do_not_launch_node(self):
        from unittest.mock import patch
        with patch("subprocess.run") as run:
            self.preview()
            renderers.highlight_text(io.BytesIO(b"plain prose"), "note.txt", 100, shiki_theme="nord")
            data = b"X" * (renderers.HIGHLIGHT_MAX_BYTES + 1)
            doc = renderers.highlight_text(io.BytesIO(data), "a.py", len(data), shiki_theme="nord")
            self.assertFalse(doc["spans"])
            run.assert_not_called()

    def test_real_shiki_preserves_outline_and_uses_qt_offsets(self):
        import shutil
        from pathlib import Path
        if not (shutil.which("node") and
                (Path(renderers.__file__).parents[2] / "shiki/node_modules/shiki").is_dir()):
            self.skipTest("Optional Shiki is not installed")
        original = self.preview()
        doc = self.preview("github-dark")
        self.assertEqual(doc["engine"], "Shiki")
        self.assertEqual(doc["text"], original["text"])
        self.assertEqual(doc["outline"], original["outline"])
        self.assertEqual(doc["stats"], original["stats"])
        self.assertNotEqual(doc["styles"], original["styles"])
        data = doc["text"].encode("utf-16-le")
        tokens = [data[start * 2:(start + length) * 2].decode("utf-16-le")
                  for start, length, _ in doc["spans"]]
        self.assertIn("def", tokens)
        self.assertIn("return", tokens)


@unittest.skipIf(pygments is None, "Pygments is not installed")
class Shebangs(unittest.TestCase):
    def test_plain_interpreters(self):
        for line, want in [
            ("#!/bin/bash", "Bash"),
            ("#!/bin/sh", "Bash"),
            ("#!/usr/bin/perl -w", "Perl"),
            ("#!/usr/bin/awk -f", "Awk"),
            ("#!/usr/bin/lua", "Lua"),
        ]:
            with self.subTest(line=line):
                self.assertEqual(lexer_for("script", line + "\nbody\n"), want)

    def test_env_forms(self):
        # `env` itself is never the interpreter; the first token that is
        # neither a flag nor an assignment is.
        for line, want in [
            ("#!/usr/bin/env python3", "Python"),
            ("#!/usr/bin/env -S deno run --allow-net", "TypeScript"),
            ("#!/usr/bin/env FOO=bar ruby", "Ruby"),
        ]:
            with self.subTest(line=line):
                self.assertEqual(lexer_for("script", line + "\nbody\n"), want)

    def test_a_versioned_interpreter_falls_back_to_the_base_name(self):
        self.assertEqual(lexer_for("s", "#!/usr/bin/python3.12\nx = 1\n"),
                         "Python")

    def test_names_pygments_would_get_wrong_are_mapped(self):
        # get_lexer_by_name has no "node", and resolves "v" to Verilog.
        self.assertEqual(lexer_for("s", "#!/usr/bin/env node\nlet x = 1;\n"),
                         "JavaScript")
        self.assertIsNone(lexer_for("s", "#!/usr/bin/v\nfn main() {}\n"))

    def test_a_known_extension_still_wins(self):
        # Otherwise a stray shebang would recolour a file whose extension
        # already says exactly what it is.
        self.assertEqual(lexer_for("keep.py", "#!/bin/bash\nimport os\n"),
                         "Python")

    def test_no_shebang_stays_plain(self):
        self.assertIsNone(lexer_for("notes", "just some prose\n"))

    def test_malformed_shebangs_do_not_raise(self):
        for text in ("#!\n", "#!   \n", "#!/\n", "#!/usr/bin/nonesuch\n",
                     "#!" + "x" * 5000 + "\n", "#!/usr/bin/env\n",
                     "#!/usr/bin/env -S\n", "#!/usr/bin/env FOO=bar\n"):
            with self.subTest(text=text[:20]):
                self.assertIsNone(lexer_for("script", text))

    def test_a_shebang_actually_produces_colour(self):
        got = renderers.highlight_text(
            io.BytesIO(b'#!/bin/bash\nfor f in *; do echo "$f"; done\n'),
            "deploy", 1 << 20,
        )
        self.assertEqual(got["lexer"], "Bash")
        self.assertTrue(got["spans"])
        self.assertTrue(got["styles"])

    def test_spans_stay_inside_the_text(self):
        # The daemon validates these too, but an off-by-one here would mean
        # every line of a shebang script is coloured one character over.
        got = renderers.highlight_text(
            io.BytesIO(b"#!/usr/bin/env python3\nimport os\nprint(os.name)\n"),
            "runner", 1 << 20,
        )
        for start, length, index in got["spans"]:
            self.assertGreaterEqual(start, 0)
            self.assertLessEqual(start + length, len(got["text"]))
            self.assertIn(index, range(len(got["styles"])))


@unittest.skipIf(pygments is None, "Pygments is not installed")
class Extensions(unittest.TestCase):
    def test_configuration_and_vector_languages(self):
        for name, source, language in [
            ("konsolerc", "[Desktop Entry]\nDefaultProfile=rd.profile", "INI"),
            ("kdeglobals", "[General]\nColorScheme=Dark", "INI"),
            (".env.local", "EDITOR=vim", "Bash"),
            (".profile", "export EDITOR=vim", "Bash"),
            ("Work.profile", "[General]\nName=Work", "INI"),
            ("catalog.xcstrings", '{"key": true}', "JSON"),
            ("session.har", '{"log": {}}', "JSON"),
            ("settings.jsonc", '{"key": true}', "JSON"),
            ("logo.svg", '<svg width="24"/>', "XML"),
        ]:
            with self.subTest(name=name):
                doc = renderers.highlight_text(io.BytesIO(source.encode()), name, 4096)
                self.assertEqual(doc["lexer"], language)
                self.assertTrue(doc["spans"])
                if name == "konsolerc":
                    self.assertIn(["§", "Desktop Entry", 1, 0], doc["outline"])

    def test_source_and_build_files_have_a_formatter(self):
        for ext in ("swift m mm c cc cpp cxx h hh hpp cs java kt kts go rs py pyi pyw "
                    "rb rake gemspec js mjs cjs jsx ts tsx cts php sh bash zsh ksh fish "
                    "command sql css scss sass less yaml yml toml ini cfg conf properties "
                    "env mk make dockerfile cmake gitignore editorconfig gitattributes "
                    "xcconfig entitlements strings stringsdict log crash diff patch").split():
            with self.subTest(ext=ext):
                self.assertTrue(lexer_for("file." + ext, "name: value\n# note"))

    def test_utf16_strings_keep_the_original_text(self):
        text = '"name" = "Über";'
        doc = renderers.highlight_text(io.BytesIO(text.encode("utf-16")), "Base.strings", 4096)
        self.assertEqual(doc["text"], text)

    def test_timed_subtitles_preserve_source_and_readable_dialogue(self):
        for ext, source in [
            ("srt", "1\n00:00:01,000 --> 00:00:02,000\n<i>Hello, world</i>"),
            ("vtt", "WEBVTT\n\nid\n00:01.000 --> 00:02.000 align:start\nHello, world"),
            ("ass", "[Events]\nDialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,{\\i1}Hello, world"),
            ("ssa", "[Events]\nDialogue: Marked=0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Hello, world"),
        ]:
            with self.subTest(ext=ext):
                doc = renderers.highlight_text(io.BytesIO(source.encode()), "captions." + ext, 4096)
                self.assertEqual(doc["text"], source)
                self.assertEqual(doc["cues"][0][-1], "Hello, world")

    def test_a_known_extension_needs_no_shebang(self):
        self.assertEqual(lexer_for("a.py", "import os\n"), "Python")

    def test_an_unknown_extension_and_no_shebang_is_plain(self):
        self.assertIsNone(lexer_for("a.zzz", "whatever\n"))

    def test_a_bad_style_name_degrades_to_plain_text(self):
        # Must not read as "unknown extension" and must not raise.
        got = renderers.highlight_text(
            io.BytesIO(b"import os\n"), "a.py", 1 << 20, "no-such-style"
        )
        self.assertEqual(got["spans"], [])
        self.assertEqual(got["text"], "import os\n")


if __name__ == "__main__":
    unittest.main()
