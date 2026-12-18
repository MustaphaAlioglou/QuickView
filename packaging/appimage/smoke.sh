#!/usr/bin/env bash
set -euo pipefail
image=$(realpath "${1:?Usage: smoke.sh QuickView-x86_64.AppImage}")
work=$(mktemp -d /var/tmp/quickview-test.XXXXXXXX)
trap 'rm -rf "$work"' EXIT
cd "$work"
export TMPDIR="$work"
"$image" --appimage-extract >/dev/null
export HOME="$work" XDG_RUNTIME_DIR="$work" XDG_CONFIG_HOME="$work/config"
export XDG_CACHE_HOME="$work/cache" XDG_DATA_HOME="$work/data" QT_QPA_PLATFORM=offscreen
unset DISPLAY WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS QUICKVIEW_ALLOW_UNSANDBOXED
timeout 15 squashfs-root/AppRun --clear-cache
squashfs-root/.venv/bin/python -I - <<'PY'
import sys
from pathlib import Path
from PySide6.QtGui import QPainter, QPdfWriter
from PySide6.QtTest import QTest

sys.path.insert(0, str(Path("squashfs-root/src").resolve()))
from qv.app import window

from qv.desktop.integrations import menu_text

assert 'Exec=' in menu_text()
assert window.find_bwrap()
app = window.QApplication([])
window.apply_settings({**window.SETTINGS, "close_on_blur": "off"})
sample = str(Path("preview.pdf").resolve())
writer = QPdfWriter(sample)
painter = QPainter(writer)
painter.drawText(100, 300, "QuickView")
painter.end()
del writer
preview = window.QuickView()
try:
    preview.show_files([sample])
    for attempt in range(500):
        if preview._pdf_labels and not preview._pdf_labels[0].pixmap().isNull():
            assert preview.current_path == sample and not preview.panel.grab().isNull()
            print("Sandboxed PDF preview passed")
            break
        QTest.qWait(50)
    else:
        raise RuntimeError("No PDF preview")
finally:
    preview.dismiss()
    preview.pool.shutdown()
    app.processEvents()
PY
