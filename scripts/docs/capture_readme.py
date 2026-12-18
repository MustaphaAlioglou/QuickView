"""Run .venv/bin/python scripts/docs/capture_readme.py to refresh the README screenshots in resources/documentation/screenshots."""
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
ARTWORK = ROOT / "resources" / "documentation"
HERE = ARTWORK / "screenshots"
sys.path.insert(0, str(ROOT / "src"))


def main(directory):
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR"):
        os.environ[key] = str(directory)
    os.environ.pop("DBUS_SESSION_BUS_ADDRESS", None)
    screen = directory / "screen.json"
    screen.write_text(json.dumps({"screens": [{"name": "README", "width": 1440, "height": 960,
                                              "logicalDpi": 96, "devicePixelRatio": 1}]}))
    os.environ["QT_QPA_PLATFORM"] = f"offscreen:configfile={screen}"
    from PySide6.QtTest import QTest
    from qv.app import window as q
    from qv.app.settings import Settings

    app = q.QApplication([])
    q.QIcon.setThemeName("Papirus-Dark")
    q.apply_settings({**q.SETTINGS, "close_on_blur": "off"})
    window = q.QuickView()
    source = directory / "Twilight.svg"
    shutil.copy(ARTWORK / "illustrations" / source.name, source)
    try:
        window.show_files([str(source)])
        for name, ready in (("twilight", lambda: window._shell and window._shell.findChild(q.views.ImageView)),
                            ("source", lambda: window._code_view)):
            if name == "source":
                window.toggle_mode()
            for _ in range(500):
                QTest.qWait(20)
                if ready():
                    break
            else:
                raise RuntimeError(f"No {name} preview")
            QTest.qWait(300)
            if not window.panel.grab().save(str(HERE / f"{name}.png")):
                raise OSError(name)
        window.dismiss()
        dialog = Settings()
        dialog.show()
        dialog.nav.setCurrentItem(dialog.nav.findItems("Code", q.Qt.MatchExactly)[0])
        dialog.search.setFocus()
        QTest.keyClicks(dialog.search, "Shiki")
        QTest.qWait(250)
        if not dialog.grab().save(str(HERE / "search.png")):
            raise OSError("search")
        dialog.reject()
    finally:
        window.dismiss()
        window.pool.shutdown()
        app.processEvents()


if __name__ == "__main__":
    with TemporaryDirectory(prefix="QuickView-") as tmp:
        main(Path(tmp))
