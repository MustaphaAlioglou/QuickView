"""Measure a warm QuickView request through the first fully coloured Qt frame."""
import os
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(ROOT))
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtTest import QTest
from qv.app import window as q


def measure(window, path, engine):
    q.SETTINGS["highlighter"] = engine.lower()
    start = perf_counter()
    window.show_files([str(path)])
    while window._code_view is None:
        if perf_counter() - start > 10:
            raise RuntimeError(f"Preview timed out for {path.name}")
        QTest.qWait(1)
    window.panel.grab()
    first = (perf_counter() - start) * 1000
    elapsed = first
    if engine == "Shiki":
        while window._render_job is not None:
            if perf_counter() - start > 10:
                raise RuntimeError(f"Shiki timed out for {path.name}")
            QTest.qWait(1)
        window.panel.grab()
        elapsed = (perf_counter() - start) * 1000
    labels = [label.text() for label in window._shell.status.findChildren(q.QLabel)]
    if engine not in labels or window._code_view.toPlainText() != path.read_text():
        raise RuntimeError(f"Expected {engine} for {path.name}, got {labels}")
    window.dismiss()
    QTest.qWait(200)  # let the pool replace its single-use worker
    return first, elapsed


if __name__ == "__main__":
    if not q.find_bwrap():
        sys.exit("This comparison requires bubblewrap.")
    app = q.QApplication([])
    # An offscreen window can lose focus between consecutive samples.
    q.apply_settings({**q.SETTINGS, "code_style": "one-dark", "shiki_theme": "github-dark",
                      "close_on_blur": "off"})
    window = q.QuickView()
    window.pool.prime()
    QTest.qWait(400)
    runs = 12
    print(f"Median ms to first text / final colours, {runs} runs per engine")
    try:
        for path in (ROOT / "shiki/highlight.mjs", ROOT / "qv/desktop/config.py", ROOT / "qv/preview/views.py"):
            results = {"Pygments": [], "Shiki": []}
            for i in range(runs + 1):
                for engine in (results if i % 2 else reversed(results)):
                    ms = measure(window, path, engine)
                    if i:
                        results[engine].append(ms)
            print(path.name, path.stat().st_size, "bytes")
            for name, times in results.items():
                first, final = zip(*times)
                print(f"  {name} {median(first):.1f} / {median(final):.1f}")
    finally:
        window.pool.shutdown()
