#!/usr/bin/env bash
set -euo pipefail
bundle=$(realpath "${1:?Usage: smoke.sh /path/to/quickview.flatpak}")
work=$(mktemp -d /var/tmp/quickview-flatpak-test.XXXXXXXX)
trap 'rm -rf "$work"' EXIT
export HOME="$work" XDG_RUNTIME_DIR="$work" XDG_CONFIG_HOME="$work/config"
export XDG_CACHE_HOME="$work/cache" XDG_DATA_HOME="$work/data" FLATPAK_USER_DIR="$work/flatpak"
unset DISPLAY WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS QUICKVIEW_ALLOW_UNSANDBOXED
id=org.quickview.QuickView
flatpak install --user --bundle --no-deps --no-related -y "$bundle"
run=(flatpak run --user --env=QT_QPA_PLATFORM=offscreen)
timeout 20 "${run[@]}" "$id" --clear-cache
timeout 20 "${run[@]}" --command=python3 "$id" -P - <<'PY'
from pathlib import Path
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPlainTextEdit
from qv.app import window

app = window.QApplication([])
window.apply_settings({**window.SETTINGS, 'close_on_blur': 'off'})
sample = Path('/tmp/sample.txt')
sample.write_text('Flatpak preview')
preview = window.QuickView()
try:
    preview.show_files([str(sample)])
    for _ in range(100):
        QTest.qWait(50)
        if any(edit.toPlainText() == 'Flatpak preview' for edit in preview.findChildren(QPlainTextEdit)):
            print('Flatpak text preview passed')
            break
    else:
        raise RuntimeError('Text preview did not load')
finally:
    preview.dismiss()
    preview.pool.shutdown()
    app.processEvents()
PY
