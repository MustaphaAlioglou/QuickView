import os
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QWidget
from preview_bus import Preview

app = QApplication.instance() or QApplication([])


class NativePreview(unittest.TestCase):
    def test_local_selection_toggle_and_close(self):
        window = QWidget()
        self.addCleanup(window.deleteLater)
        window.current_path = ""
        window.show_files = Mock(side_effect=lambda paths: window.show())
        window.dismiss = Mock(side_effect=window.hide)
        preview = Preview(window)
        for uri in ("https://host/a", "file://host/share/a", "file:relative", "file:///bad%00path"):
            preview.ShowFile(uri, "", True, "")
        window.show_files.assert_not_called()
        preview.ShowFile("file:///tmp/a%20b", "wayland:1", True, "")
        window.show_files.assert_called_once_with(["/tmp/a b"])
        self.assertTrue(preview.Visible)
        window.current_path = "/tmp/a b"
        preview.ShowFile("file:///tmp/a%20b", 123, True)
        self.assertFalse(window.isVisible())
        preview.ShowFile("file:///tmp/a%20b", 123, False)
        preview.Close()
        self.assertFalse(preview.Visible)


if __name__ == "__main__":
    unittest.main()
