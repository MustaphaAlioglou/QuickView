"""Readable note, diagram and Canvas previews stay offline."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import tests  # noqa: F401 - Isolate HOME, XDG paths and session buses for direct runs.

from qv.rendering import renderers


class Notes(unittest.TestCase):
    def render(self, text, **kwargs):
        with tempfile.TemporaryFile() as source:
            source.write(text.encode())
            source.flush()
            return renderers.markdown_html(source.fileno(), "Example.md", **kwargs)

    def test_metadata_and_wiki_links_respect_code(self):
        doc = self.render("""---
title: A Note
tags: [kde, guide]
aliases:
  - Another Name
---
# Setup
[[Linux Tips#Fonts|Typography]] and [[Settings]]. #fedora
- [x] Installed
- [ ] Pending

> [!example] A Callout
> Content

Footnote[^1]

[^1]: A reference

`[[Ignore]] #not-a-tag`

```md
[[Hidden]]
- [ ] Ignore
```
""")
        self.assertEqual(doc["notes"]["properties"]["title"], "A Note")
        self.assertEqual(doc["notes"]["tags"], ["kde", "guide", "fedora"])
        self.assertEqual(doc["notes"]["tasks"], [1, 2])
        self.assertEqual(doc["notes"]["links"], ["Linux Tips", "Settings"])
        body = doc["html"].split("<body>")[1]
        self.assertIn("Typography", body)
        self.assertNotIn("aliases:", body)
        self.assertIn("[[Ignore]]", body)
        self.assertIn("alert-example", body)
        self.assertIn('class="footnote"', body)
        self.assertEqual(doc["toc"][0]["title"], "Setup")

    def test_disabled_and_malformed(self):
        self.assertNotIn("notes", self.render("[[Test]]", notes=False))
        doc = self.render("---\ninvalid: [\n---\n[[<script>alert()</script>]]\n![[../other.png]]")
        self.assertIn("invalid:", doc["html"])
        self.assertNotIn("<script>", doc["html"])
        self.assertNotIn("file://", doc["html"])
        self.assertNotIn('src="../other.png"', doc["html"])

    @unittest.skipUnless(Path("src/shiki/node_modules/katex").is_dir(), "Optional note engines")
    def test_equations_and_mermaid(self):
        doc = self.render(
            "Inline $x^2$ and `$ignore$`.\n\n$$\\frac{1}{2}$$\n\n```mermaid\nflowchart TD\nA-->B\n```"
        )
        self.assertIn("<msup>", doc["html"])
        self.assertIn("<mfrac>", doc["html"])
        self.assertIn("<code>$ignore$</code>", doc["html"])
        self.assertIn("data:image/svg+xml;base64,", doc["html"])
        self.assertNotIn("<script", doc["html"])

    def test_missing_engine_preserves_source(self):
        with patch("subprocess.run", side_effect=OSError):
            doc = self.render("Math $x^2$\n\n```mermaid\nflowchart TD\nA-->B\n```")
        self.assertIn("$x^2$", doc["html"])
        self.assertIn("flowchart", doc["html"])

    def test_backlinks_and_safe_embeds(self):
        from PIL import Image

        from qv.documents import notes

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            Image.new("RGB", (40, 20), "red").save(folder / "Picture.png")
            (folder / "Related.md").write_text("Read [[Example|this]].")
            (folder / ".secret.md").write_text("[[Example]]")
            (folder / "shortcut.png").symlink_to(folder / "Picture.png")
            (folder / "shortcut.md").symlink_to(folder / "Related.md")
            text = "![[Picture.png]] ![[shortcut.png]] ![[Related]] ![[../Escape]]"
            fd = os.open(tmp, os.O_DIRECTORY)
            try:
                siblings = notes.siblings(fd, "Example.md", text)
            finally:
                os.close(fd)
            doc = self.render(text, siblings=siblings)
            self.assertEqual(doc["notes"]["backlinks"], ["Related"])
            self.assertEqual(doc["html"].count("data:image/png;base64,"), 1)
            self.assertIn("Read", doc["html"])
            self.assertNotIn("data:image/png;base64,", self.render(text)["html"])

    def test_repeated_transclusions_have_a_total_budget(self):
        doc = self.render("![[Related]] " * 200, siblings={"files": {"Related.md": "A" * 2048}})
        self.assertLess(len(doc["html"]), 100 * 1024)

    def test_readme_images_and_markdown_in_disclosures(self):
        text = """<p align="center"><img src="docs/hero.svg" width="100%"></p>

![App](docs/app%20view.png)

<details open>
<summary>Install</summary>

Follow [the guide](guide.md) for **Linux**.

</details>

```html
<details>
```
"""
        for notes in (False, True):
            html = self.render(text, notes=notes)["html"]
            self.assertIn('img src="docs/hero.svg" width="100%"', html)
            self.assertIn('src="docs/app%20view.png"', html)
            self.assertIn('<a href="guide.md">the guide</a> for <strong>Linux</strong>', html)
            self.assertIn('img-src data:;', html)
            self.assertNotIn('markdown=', html)

    def test_readme_images_are_bounded_and_confined_to_visible_files(self):
        from qv.documents.notes_ui import local_images

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            (docs / "a b.svg").write_bytes(b"<svg/>")
            (root / "screen.PNG").write_bytes(b"png")
            (root / ".secret.png").write_bytes(b"secret")
            (root / "notes.md").write_text("private")
            (root / "link").symlink_to(docs)
            (root / "sym.png").symlink_to(root / "screen.PNG")
            os.mkfifo(root / "pipe.png")
            with (root / "big.png").open("wb") as file:
                file.truncate(33 << 20)
            sources = ["./docs/a%20b.svg?v=1", "screen.PNG", "missing.png", "big.png",
                       "https://example.org/x.png", "//host/img.png", "notes.md",
                       "link/a b.svg", "sym.png", ".secret.png", "pipe.png", "x%00.png",
                       "docs/%2e%2e/screen.PNG", str(root / "screen.PNG"),
                       (root / "screen.PNG").as_uri()]
            self.assertEqual(local_images(root, sources), {
                sources[0]: "data:image/svg+xml;base64,PHN2Zy8+",
                sources[1]: "data:image/png;base64,cG5n",
            })

    def test_image_named_directory_does_not_leak_descriptors(self):
        from qv.documents.notes_ui import local_images

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "folder.png").mkdir()
            before = len(os.listdir("/proc/self/fd"))
            self.assertEqual(local_images(tmp, ["folder.png"]), {})
            self.assertLessEqual(len(os.listdir("/proc/self/fd")), before)

    def test_canvas_ignores_invalid_nodes_and_edges(self):
        from qv.documents import notes

        data = json.dumps(
            {
                "nodes": [
                    {
                        "id": "hello",
                        "type": "text",
                        "text": "Hello!",
                        "x": 0,
                        "y": 0,
                        "width": 240,
                        "height": 100,
                    },
                    {
                        "id": "ref",
                        "type": "file",
                        "file": "Note.md",
                        "x": 350,
                        "y": 0,
                        "width": 240,
                        "height": 100,
                    },
                    {"id": "bogus", "type": "file", "x": 1e100, "y": 0, "width": 100, "height": 100},
                ],
                "edges": [
                    {"fromNode": "hello", "toNode": "ref", "label": "Related"},
                    {"fromNode": "ref", "toNode": "bogus"},
                ],
            }
        ).encode()
        doc = notes.canvas(data)
        self.assertEqual(len(doc["nodes"]), 2)
        self.assertEqual(len(doc["edges"]), 1)
        with self.assertRaises(ValueError):
            notes.canvas(b'{"nodes":["bad"]}')


class NoteViews(unittest.TestCase):
    def setUp(self):
        from qv.app import window as q
        from tests.support.qt import Job

        self.q = q
        self.real_job = q.SandboxJob
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for guard in (
            patch.object(q, "SandboxJob", Job),
            patch.dict(q.SETTINGS, notes_preview="on", notes_links="off"),
            patch.dict(os.environ, QUICKVIEW_STRICT_SANDBOX="0"),
        ):
            guard.start()
            self.addCleanup(guard.stop)
        self.w = q.QuickView()
        self.addCleanup(q.QApplication.sendPostedEvents, None, q.QEvent.DeferredDelete)
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.dismiss)

    def test_canvas_zoom_to_source(self):
        from PySide6.QtWidgets import QGraphicsView, QSlider

        name = self.root / "Lab.canvas"
        name.write_text("{}")
        self.w.show_files([str(name)])
        job = self.w._render_job
        self.assertEqual(job.request["op"], "canvas")
        job.frame(
            b'{"nodes":{"a":{"box":[0,0,320,110],"kind":"text","color":"1","label":"Idea"}},"edges":[]}'
        )
        job.done(True, "")
        shell = self.w._shell
        self.assertIsInstance(shell.body(), QGraphicsView)
        shell.status.findChild(QSlider).setValue(160)
        self.assertAlmostEqual(shell.body().transform().m11(), 1.6)
        shell.activate_mode("Source")
        self.assertEqual(self.w._render_job.request["op"], "text")

    def test_notes_are_local_only_by_default(self):
        for name in ("README.md", "graph.mmd", "graph.mermaid"):
            path = self.root / name
            path.write_text("[[Test]]")
            self.w.show_files([str(path)])
            self.assertEqual(self.w._render_job.request["op"], "mdhtml")
            self.assertNotIn("second_path", self.w._render_job.request)
        with patch.dict(self.q.SETTINGS, notes_links="on"):
            self.w.show_file(str(self.root / "README.md"))
            self.assertEqual(self.w._render_job.request["second_path"], str(self.root))

    def test_formatted_preview_loads_local_artwork_without_enabling_backlinks(self):
        from PySide6.QtCore import QEventLoop, QTimer
        from PySide6.QtWebEngineCore import QWebEngineScript
        from PySide6.QtWebEngineWidgets import QWebEngineView
        from PIL import Image

        docs = self.root / "docs"
        docs.mkdir()
        (docs / "badge.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="80" height="32"></svg>'
        )
        Image.new("RGB", (60, 30)).save(docs / "a b.png")
        path = self.root / "README.md"
        path.write_text('<img src="docs/badge.svg" height="28">\n\n'
                        '![App](docs/a%20b.png)\n\n![Unavailable](../other.png)')
        self.w.show_files([str(path)])
        job = self.w._render_job
        with path.open("rb") as source:
            job.frame(json.dumps(renderers.markdown_html(source.fileno(), path.name)).encode())
        job.done(True, "")
        page = self.w.findChild(QWebEngineView).page()
        loop = QEventLoop()
        result = []

        def check():
            page.runJavaScript("""
                document.images.length === 2 && document.images[0].naturalWidth === 80 &&
                document.images[0].height === 28 && document.images[1].naturalWidth === 60 &&
                document.body.innerText.includes("Unavailable")
            """, QWebEngineScript.ScriptWorldId.ApplicationWorld, checked)

        def checked(ok):
            if ok:
                result.append(ok)
                loop.quit()
            else:
                QTimer.singleShot(50, loop, check)

        QTimer.singleShot(5000, loop, loop.quit)
        check()
        loop.exec()
        self.assertEqual(result, [True])

    def test_mermaid_summary_shows_format_instead_of_zero_words(self):
        from PySide6.QtWidgets import QLabel, QWidget

        from qv.documents import notes_ui

        path = self.root / "graph.mmd"
        path.write_text("graph LR")
        with path.open("rb") as source:
            doc = renderers.markdown_html(source.fileno(), path.name)
        notes_ui.show_note(self.w, str(path), QWidget(), doc, lambda slug: None)
        labels = [w.text() for w in self.w._shell.bar.findChildren(QLabel)]
        self.assertIn("Mermaid", labels)
        self.assertNotIn("Words", labels)

    def test_outline_graph_source_switch(self):
        from PySide6.QtWidgets import QGraphicsView, QTreeWidget, QWidget

        from qv.documents import notes_ui

        path = self.root / "Example.md"
        path.write_text("# Intro\n[[Guide]]")
        self.w.current_path = str(path)
        self.w.current_kind = "markdown"
        with path.open("rb") as source:
            doc = renderers.markdown_html(source.fileno(), path.name)
        view = QWidget()
        jumps = []
        notes_ui.show_note(self.w, str(path), view, doc, jumps.append)
        shell = self.w._shell
        shell.activate_mode("Graph")
        self.assertIsInstance(shell.body().currentWidget(), QGraphicsView)
        shell.activate_mode("Outline")
        outline = shell.body().currentWidget()
        self.assertIsInstance(outline, QTreeWidget)
        outline.itemActivated.emit(outline.topLevelItem(0), 0)
        self.assertEqual(jumps, ["intro"])
        self.assertIs(shell.body().currentWidget(), view)
        shell.activate_mode("Source")
        self.assertEqual(self.w._render_job.request["op"], "text")

    def test_real_mdhtml_worker(self):
        from PySide6.QtCore import QEventLoop, QTimer

        from qv.app.window import find_bwrap

        if not find_bwrap():
            self.skipTest("requires bubblewrap")
        path = self.root / "Note.md"
        path.write_text("# Title\n[[Guide]] and $a^2$")
        (self.root / "Guide.md").write_text("[[Note]]")
        loop = QEventLoop()
        frames = []
        done = []
        real = self.real_job
        task = real(
            self.w.pool,
            str(path),
            {"op": "mdhtml", "name": path.name, "notes": True, "second_path": str(self.root)},
            frames.append,
            lambda ok, err: (done.append((ok, err)), loop.quit()),
            self.w,
        )
        self.addCleanup(task.cancel)
        self.addCleanup(self.w.pool.shutdown)
        QTimer.singleShot(7000, loop, loop.quit)
        loop.exec()
        self.assertTrue(done and done[0][0], done)
        self.assertEqual(json.loads(frames[0])["notes"]["backlinks"], ["Guide"])


if __name__ == "__main__":
    unittest.main()
