# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.

"""Every Qt test module creates a QApplication, never a QGuiApplication.

The widget tests need a QApplication in particular. A process gets exactly
one application object, and a QGuiApplication made first cannot be upgraded
later — so a module that made one would, by being imported first, abort every
widget test after it. Since QApplication is a QGuiApplication, the modules
that need only the latter lose nothing by asking for the former, and the
suite then works however it is started: discovered from the repo root or
from inside tests/, or a single file run directly.

Importing this package also points HOME and the XDG directories at a
throwaway folder and drops the session buses. Otherwise a contributor's own
QuickView settings, cache, running daemon or Dolphin session would change
results: a saved Tree folder view, for one, fails the folder navigation tests.
"""
import atexit
import os
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
_home = tempfile.mkdtemp(prefix="quickview-tests-")
atexit.register(shutil.rmtree, _home, ignore_errors=True)
os.environ["HOME"] = _home
for _name, _path in (("XDG_CONFIG_HOME", ".config"), ("XDG_DATA_HOME", ".local/share"),
                     ("XDG_STATE_HOME", ".local/state"), ("XDG_CACHE_HOME", ".cache"),
                     ("XDG_RUNTIME_DIR", "")):
    os.environ[_name] = os.path.join(_home, _path) if _path else _home
for _name in ("DBUS_SESSION_BUS_ADDRESS", "AT_SPI_BUS_ADDRESS"):
    os.environ.pop(_name, None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
