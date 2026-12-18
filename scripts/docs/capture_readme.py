"""Run .venv/bin/python scripts/docs/capture_readme.py to refresh the README screenshots in resources/documentation/screenshots."""
import json
import os
from pathlib import Path
import shutil
import subprocess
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
    os.environ.pop('QUICKVIEW_ALLOW_UNSANDBOXED', None)
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtTest import QTest
    from qv.app import window as q
    from qv.app.settings import Settings

    app = q.QApplication([])
    q.QIcon.setThemeName("Papirus-Dark")
    q.apply_settings({**q.SETTINGS, "close_on_blur": "off", "media_autoplay": "off",
                      "book_theme": "dark"})
    window = q.QuickView()
    # Keep local checkout paths out of the captured sidebars.
    def copy(relative):
        return shutil.copy(ROOT / relative, directory)

    source = copy('resources/documentation/illustrations/hero.svg')
    guide = copy('docs/guides/plugins.md')
    index = copy('docs/README.md')
    code = copy('src/qv/app/scratchpad.py')
    metadata = copy('resources/plasma/metadata.json')
    archive = directory / 'QuickView.zip'
    subprocess.run(['git', 'archive', '--format=zip', '-o', str(archive), 'HEAD'],
                   cwd=ROOT, check=True)
    pdf = Path('/usr/share/doc/pigz/pigz.pdf')
    audio = Path('/usr/share/sounds/freedesktop/stereo/complete.oga')

    def capture(name, ready, viewer=window):
        for _ in range(500):
            QTest.qWait(20)
            if ready():
                QTest.qWait(300)
                if not viewer.panel.grab().save(str(HERE / f'{name}.png')):
                    raise OSError(name)
                return
        raise RuntimeError(f'No {name} preview')

    def page_ready():
        return window._pdf_labels and not window._pdf_labels[0].pixmap().isNull()

    try:
        window.show_files([str(source)])
        capture('hero-image', lambda: window._shell and window._shell.findChild(q.views.ImageView))
        window.toggle_mode()
        capture('hero-source', lambda: window._code_view)
        window.dismiss()
        for path, name in ((index, 'table'), (guide, 'markdown')):
            window.show_files([str(path)])
            capture(name, lambda: (view := window.panel.findChild(QWebEngineView))
                    and view.page().contentsSize().height() > 0)
            if path == guide:
                window.toggle_mode()
                capture('markdown-source', lambda: window._code_view)
            window.dismiss()
        window.show_files([str(code)])
        capture('python', lambda: window._code_view)
        window._edit_inline()
        capture('inline', lambda: window._editor)
        window.dismiss()
        for path, name, ready in (
            (metadata, 'json', lambda: getattr(window, '_json_tree', None)),
            (pdf, 'pdf', page_ready),
            (archive, 'archive', lambda: window._archive_tree),
        ):
            window.show_files([str(path)])
            capture(name, ready)
            window.dismiss()
        window.show_files([str(audio)])
        capture('audio', lambda: window._media_controls and window._media_controls['info'])
        window._shell.activate_mode('Spectrogram')
        capture('spectrum', lambda: any(window._media_stack.currentWidget().frames))
        window.dismiss()
        window.open_scratchpad()
        pad = window.scratchpad
        try:
            pad._editor.editor.insertPlainText((ROOT / 'docs/architecture/glossary.md').read_text())
            capture('scratchpad', lambda: pad._editor.path.exists(), pad)
        finally:
            pad.close()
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
