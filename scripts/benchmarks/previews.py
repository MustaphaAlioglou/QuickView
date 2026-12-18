"""Exercise actual isolated Qt previews with generated files and worker sandboxes."""
import argparse
import os
import subprocess
import sys
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter, process_time
from zipfile import ZipFile


def rss():
    return int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2**20


def samples(root):
    from PySide6.QtGui import QImage, QPainter, QPdfWriter

    for i in range(4):
        (root / f"{i}.txt").write_text(f"Sample {i}")
    for width in (512, 6000):
        image = QImage(width, width * 2 // 3, QImage.Format_RGB32)
        image.fill(0xff6090cc)
        if not image.save(str(root / f"{width}.png")):
            raise RuntimeError("Failed to generate image")
        del image
    for count in (1, 200):
        doc = QPdfWriter(str(root / f"{count}.pdf"))
        painter = QPainter(doc)
        for i in range(count):
            if i:
                doc.newPage()
            painter.drawText(100, 300, f"Page {i + 1}")
        painter.end()
        del doc
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=2",
                    "-c:v", "mpeg4", str(root / "movie.mp4")], check=True)
    with ZipFile(root / "large.zip", "w") as archive:
        for i in range(10000):
            archive.writestr(f"group{i // 100}/file{i}.txt", "Hello")


def benchmark(root, runs, entries):
    # Set paths before importing QuickView, which reads the environment on import.
    os.environ.update(HOME=str(root), XDG_RUNTIME_DIR=str(root),
                      XDG_CONFIG_HOME=str(root / "config"), XDG_CACHE_HOME=str(root / "cache"),
                      XDG_DATA_HOME=str(root / "data"), QT_QPA_PLATFORM="offscreen")
    for key in ("DBUS_SESSION_BUS_ADDRESS", "WAYLAND_DISPLAY", "DISPLAY", "QUICKVIEW_ALLOW_UNSANDBOXED"):
        os.environ.pop(key, None)
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from PySide6.QtCore import QEventLoop
    from PySide6.QtTest import QTest

    from qv.app import window as q

    if not q.find_bwrap():
        raise RuntimeError("This benchmark requires bubblewrap")
    app = q.QApplication([])
    q.apply_settings({**q.SETTINGS, "close_on_blur": "off"})
    samples(root)
    w = q.QuickView()

    def ready(path):
        if path.suffix == ".txt":
            return w._code_view and w._code_view.toPlainText() == "Sample " + path.stem
        if path.suffix == ".png":
            return w._shell and w._shell.findChild(q.views.ImageView)
        if path.suffix == ".pdf":
            return w._pdf_labels and not w._pdf_labels[0].pixmap().isNull()
        if path.suffix == ".mp4":
            return w._media_controls and not w._media_controls["subtitle"].parent().pixmap().isNull()
        if path.suffix == ".zip":
            return w._archive_tree and w._archive_tree.topLevelItemCount() > 0
        return w._folder_view is not None

    def measure(name):
        path = root / name
        start = perf_counter()
        w.show_files([str(path)])
        while not ready(path):
            if perf_counter() - start > 25:
                raise RuntimeError(f"No preview for {name}")
            QTest.qWait(2)
        if w.current_path != str(path) or w.panel.grab().isNull():
            raise RuntimeError(f"Wrong preview for {name}")
        return 1000 * (perf_counter() - start)

    try:
        print("First visible frame (ms), fresh session and repeat")
        for name in ("0.txt", "512.png", "1.pdf", "movie.mp4"):
            first = measure(name)
            QTest.qWait(500)
            print(f"{name} {first:.1f} / {measure(name):.1f}")
        for i in range(40):
            w.show_files([str(root / ("512.png", "1.pdf", "movie.mp4", "1.txt")[i % 4])])
            QTest.qWait(10)
        measure("3.txt")
        QTest.qWait(1000)
        if not ready(root / "3.txt"):
            raise RuntimeError("Stale preview replaced the current file")
        print("Rapid switching passed (40 requests plus a final text preview)")
        print(f"Starting RSS {rss():.1f} MiB")
        times = []
        for i in range(runs):
            times.append(measure(f"{i % 4}.txt"))
            if (i + 1) % 100 == 0:
                print(f"{i + 1} previews, RSS {rss():.1f} MiB")
        print(f"Text median {median(times):.1f} ms, p95 {sorted(times)[int(.95 * runs)]:.1f} ms")
        w.dismiss()
        QTest.qWait(1000)
        start, cpu = perf_counter(), process_time()
        loop = QEventLoop()
        q.QTimer.singleShot(3000, loop.quit)
        loop.exec()
        print(f"Idle CPU {100*(process_time()-cpu)/(perf_counter()-start):.2f}% of a core, "
              f"RSS {rss():.1f} MiB")
        for name in ("6000.png", "200.pdf", "large.zip"):
            print(f"{name} {measure(name):.1f} ms")
        w.dismiss()
        folder = root / "folder"
        folder.mkdir()
        for i in range(entries):
            (folder / f"{i}.txt").touch()
        print(f"{entries} files, folder {measure('folder'):.1f} ms")
    finally:
        w.dismiss()
        w.pool.shutdown()
        app.processEvents()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=1000)
    parser.add_argument("--entries", type=int, default=100000)
    args = parser.parse_args()
    if args.runs < 1 or args.entries < 1:
        parser.error("Both counts must be positive")
    with TemporaryDirectory(prefix="quickview-bench-") as tmp:
        benchmark(Path(tmp), args.runs, args.entries)
