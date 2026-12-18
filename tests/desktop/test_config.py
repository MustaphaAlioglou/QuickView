# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.

"""Settings parsing. A bad config file must never stop the daemon."""

import os
import sys
from pathlib import Path
import tempfile
import unittest

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.

from qv.desktop import config


class Loading(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "quickview.conf")
        for _, (_s, _k, _d, env, _lo, _hi) in config._SETTINGS.items():
            os.environ.pop(env, None)  # a stray env var would mask the file

    def write(self, text):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_missing_file_gives_defaults(self):
        self.assertEqual(config.load(self.path)["code_style"], "one-dark")

    def test_written_template_matches_the_built_in_defaults(self):
        # Otherwise the file would silently change behaviour just by existing.
        config.write_default_if_missing(self.path)
        self.assertEqual(
            config.load(self.path), config.load(os.path.join(self.dir, "none"))
        )

    def test_template_is_never_overwritten(self):
        self.assertTrue(config.write_default_if_missing(self.path))
        self.write("[preview]\ncode_style = mine\n")
        self.assertFalse(config.write_default_if_missing(self.path))
        self.assertEqual(config.load(self.path)["code_style"], "mine")

    def test_values_are_read(self):
        self.write("[preview]\ncode_style = dracula\npdf_max_pages = 7\n")
        got = config.load(self.path)
        self.assertEqual(got["code_style"], "dracula")
        self.assertEqual(got["pdf_max_pages"], 7)

    def test_a_setting_with_a_fixed_list_rejects_anything_else(self):
        self.write("[preview]\nbook_theme = gruvbox-dark\n")
        self.assertEqual(config.load(self.path)["book_theme"], "gruvbox-dark")
        # A typo must not leave books rendering with no colours at all.
        self.write("[preview]\nbook_theme = grubvox\n")
        self.assertEqual(config.load(self.path)["book_theme"], "paper")
        self.write("[preview]\nbook_theme = GRUVBOX-LIGHT\n")
        self.assertEqual(config.load(self.path)["book_theme"], "gruvbox-light")

    def test_log_level_is_read(self):
        self.write("[logging]\nlog_level = debug\n")
        self.assertEqual(config.load(self.path)["log_level"], "debug")
        self.write("[logging]\nlog_level = ERROR\n")
        self.assertEqual(config.load(self.path)["log_level"], "error")

    def test_a_bad_log_level_falls_back_to_info(self):
        # Silencing the log through a typo would hide exactly the failures
        # someone edits this file to go looking for.
        self.write("[logging]\nlog_level = verbose\n")
        self.assertEqual(config.load(self.path)["log_level"], "info")

    def test_office_engine_is_read_and_a_typo_keeps_the_default(self):
        self.write("[preview]\noffice_engine = Builtin\n")
        self.assertEqual(config.load(self.path)["office_engine"], "builtin")
        self.write("[preview]\noffice_engine = onlyoffice\n")
        self.assertEqual(config.load(self.path)["office_engine"], "libreoffice")

    def test_every_log_level_names_a_logging_constant(self):
        # setup_logging() does getattr(logging, value.upper()).
        import logging
        for level in config._CHOICES["log_level"]:
            self.assertTrue(hasattr(logging, level.upper()), level)

    def test_out_of_range_is_clamped(self):
        self.write("[preview]\npdf_max_pages = 9999999\n")
        self.assertEqual(config.load(self.path)["pdf_max_pages"], 2000)
        self.write("[preview]\npdf_max_pages = -5\n")
        self.assertEqual(config.load(self.path)["pdf_max_pages"], 1)

    def test_a_non_number_falls_back(self):
        self.write("[preview]\ntext_limit_kb = nonsense\n")
        self.assertEqual(config.load(self.path)["text_limit_kb"], 1024)

    def test_a_malformed_file_gives_every_default(self):
        self.write("this is not ini at all {{{")
        self.assertEqual(config.load(self.path), config.load("/nonexistent"))

    def test_invalid_utf8_does_not_stop_startup(self):
        with open(self.path, "wb") as fh:
            fh.write(b"[preview]\ncode_style = \xff\n")
        self.assertEqual(config.load(self.path), config.load("/nonexistent"))

    def test_zero_disables_the_disk_cache(self):
        self.write("[cache]\ndisk_cache_mb = 0\n")
        self.assertEqual(config.load(self.path)["disk_cache_mb"], 0)

    def test_environment_wins_over_the_file(self):
        self.write("[preview]\ncode_style = dracula\n")
        os.environ["QUICKVIEW_CODE_STYLE"] = "nord"
        try:
            self.assertEqual(config.load(self.path)["code_style"], "nord")
        finally:
            del os.environ["QUICKVIEW_CODE_STYLE"]

    # Root reads a mode-000 file regardless, so there the file is not
    # unreadable and the case cannot be set up — as in a container.
    @unittest.skipIf(os.geteuid() == 0, "root can read any file")
    def test_an_unreadable_file_does_not_raise(self):
        self.write("[preview]\ncode_style = dracula\n")
        os.chmod(self.path, 0o000)
        try:
            self.assertEqual(config.load(self.path)["code_style"], "one-dark")
        finally:
            os.chmod(self.path, 0o644)



class Saving(unittest.TestCase):
    def test_settings_preserve_comments_and_custom_values(self):
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quickview.conf"
            path.write_text("# keep\n[preview]\ncode_style = native\n[custom]\nx = yes\n")
            config.save({"panel_theme": "breeze", "pdf_max_pages": 87}, path)
            self.assertIn("# keep", path.read_text())
            self.assertIn("x = yes", path.read_text())
            self.assertEqual(config.load(path)["panel_theme"], "breeze")
            self.assertEqual(config.load(path)["pdf_max_pages"], 87)
            self.assertEqual(config.load(path)["code_style"], "native")


if __name__ == "__main__":
    unittest.main()
