#!/usr/bin/env python3
# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.
"""Warm, jailed preview worker for QuickView.

Usage: workers/preview.py <socket-fd>

The daemon spawns this inside bubblewrap *before* it is needed, so PySide6
is already imported by the time a file shows up — that import, not the jail
(~3 ms), is what made the old spawn-per-file helpers cost ~150 ms each.

Because the file arrives as a file descriptor over SCM_RIGHTS, the jail
needs no access to the user's filesystem at all: nothing but /usr, this app
dir and the fonts are visible in here.

Wire protocol on the socket, both directions framed as 4-byte big-endian
length + payload:

    daemon -> worker   one JSON request {"op": ..., ...}, with the target
                       file's fd attached as ancillary data

The "text" op answers with JSON rather than pixels: the file's text plus the
colour spans of its syntax (see renderers.highlight_text). So does
"pdfsearch", which returns the rectangles of a query's matches already in
page pixels.
    worker -> daemon   one JSON header {"ok": true, "count": N} (or
                       {"ok": false, "error": "..."}), then N frames, each
                       flushed as it is produced, then a zero-length frame
                       as the end-of-stream marker

Frames are encoded images (PNG, or JPEG for the cache copy of a
photograph), with one exception: the "image" op sends two, the first being
raw ARGB32 pixels — the header carries "w", "h", "stride", "fmt" and
"orig" — and the second the encoded copy for the daemon's disk cache.
Zoom requests omit the cache copy and prefetch requests omit the raw frame.
Compressing pixels to move them between two processes on one machine cost
more than the decode did; see renderers.raw_frame and encode_cached.

The marker is what tells the daemon a stream ended because it was finished
rather than because the worker died: once the header has gone out there is
no way to take it back, so a failure after that point closes the socket
without a marker and explains itself on stderr (which the daemon collects).

One worker handles exactly one file and then exits: that keeps per-file
isolation identical to the old throwaway helpers while the daemon hides the
startup cost behind a pre-spawned spare.
"""

import array
import json
import os
import socket
import struct
import sys

if not __package__:
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from qv.rendering import renderers

# Animation bounds — a GIF header may claim far more frames than it has.
ANIM_MAX_FRAMES = 512
ANIM_MAX_BYTES = 256 * 1024 * 1024


def send(sock: socket.socket, payload: bytes):
    sock.sendall(struct.pack(">I", len(payload)) + payload)


def recv_request(sock: socket.socket) -> tuple[dict, int]:
    """Read the one request, returning (job, fd). Raises on a short read."""
    fds = array.array("i")
    header = b""
    # The fd rides on the first recvmsg; the JSON may need more reads.
    chunk, anc, _flags, _addr = sock.recvmsg(4, socket.CMSG_SPACE(8))
    for level, type_, data in anc:
        if level == socket.SOL_SOCKET and type_ == socket.SCM_RIGHTS:
            fds.frombytes(data[: len(data) - (len(data) % fds.itemsize)])
    if len(chunk) < 4 or not fds:
        raise RuntimeError("truncated request")
    (size,) = struct.unpack(">I", chunk)
    while len(header) < size:
        part = sock.recv(size - len(header))
        if not part:
            raise RuntimeError("truncated request body")
        header += part
    job = json.loads(header)
    job.pop("merge_fd", None)
    job.pop("second_fd", None)
    if len(fds) == 2:
        job["merge_fd" if job.get("op") == "craft_export" else "second_fd"] = fds[1]
    return job, fds[0]


def limit_memory(job):
    """A preference may tighten, never replace, a format's safety cap."""
    import resource

    ceiling = {"pdf_details": 2048, "creative": 4096, "craft_export": 4096,
               "extra": 3072, "action": 2048, "av_info": 2048}.get(job.get("op"))
    requested = job.get("memory_mb")
    if requested:
        ceiling = min(requested, ceiling or 4096)
    if ceiling:
        limit = ceiling << 20
        inherited = resource.getrlimit(resource.RLIMIT_AS)
        resource.setrlimit(resource.RLIMIT_AS, tuple(
            limit if bound == resource.RLIM_INFINITY else min(limit, bound) for bound in inherited))


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    sock = socket.socket(fileno=int(sys.argv[1]))

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    # Imported before the socket read so the whole Qt boot happens while the
    # worker is still a spare — the point of the pool.
    from PySide6.QtCore import QFile, QIODevice
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication([sys.argv[0]])  # noqa: F841 — the parsers need it

    job, fd = recv_request(sock)
    src = QFile()
    # A folder arrives as a directory descriptor, which QFile will not open;
    # the "thumbs" op reads files relative to it instead.
    if job.get("op") not in ("thumbs", "action", "compare", "extra") and not src.open(
            fd, QIODevice.OpenModeFlag.ReadOnly):
        send(sock, json.dumps({"ok": False, "error": "cannot open fd"}).encode())
        return 1

    op = job.get("op")
    state = {"header": False}

    def header(count: int):
        state["header"] = True
        send(sock, json.dumps({"ok": True, "count": count}).encode())

    try:
        limit_memory(job)
        if op == "image":
            # Two frames, in this order on purpose. The raw pixels let the
            # daemon paint immediately; the encoded copy that follows is
            # only for its disk cache, so that cost lands in here, after the
            # image is already on screen, instead of in front of it.
            zoom = job.get("zoom", False)
            img, orig = renderers.decode_image(src, job["max_w"], job["max_h"], zoom=zoom)
            # "raw": False is the daemon's prefetch, which only warms the
            # disk cache — sending it pixels it will drop is megabytes of
            # copying for nothing.
            want_raw = job.get("raw", True)
            geom = {}
            raw = b""
            if want_raw:
                raw, geom = renderers.raw_frame(img)
            state["header"] = True
            send(sock, json.dumps(
                {"ok": True, "count": 2 if want_raw and not zoom else 1,
                 "orig": orig, **geom}
            ).encode())
            if want_raw:
                send(sock, raw)
            # Read back by the daemon's cache-hit path, which still takes
            # the dimensions from this chunk — Qt carries it through JPEG as
            # a comment marker as well as through PNG's tEXt.
            if not zoom:
                img.setText("QuickView:OrigSize", orig)
                send(sock, renderers.encode_cached(img))
        elif op == "pdf":
            first = True
            if job.get("engine") == "pdfcraft":
                from qv.workers import craft as craft_worker
                import resource
                resource.setrlimit(resource.RLIMIT_FSIZE, (64 << 20, 64 << 20))
                # QtPdf needs a large virtual address reservation. Limit the CLI separately.
                pages = craft_worker.pdf_pages(fd, src, job)
            else:
                pages = renderers.render_pdf(src, job["page_w"], job["max_pages"],
                                             job.get("start", 0), job.get("scale", 1.0))
            for count, png in pages:
                if first:
                    header(count)
                    first = False
                send(sock, png)
            if first:  # a zero-page document
                header(0)
        elif op == "text":
            page = None
            if "log_page" in job:
                import io

                from qv.rendering.log_page import read_page

                page = read_page(fd, job["limit"], **job["log_page"])
                if page is not None:
                    src = io.BytesIO(page.pop("text").encode())

            def enrich(doc):
                if page:
                    doc["log_page"] = page
                elif job.get("structure") and not job.get("language"):
                    from qv.documents import source_info
                    source_info.enrich(doc, job["name"])

            def preview(doc):
                enrich(doc)
                header(2)
                send(sock, json.dumps(doc).encode())

            doc = renderers.highlight_text(
                src, job.get("name", ""), job["limit"],
                job.get("style", "one-dark"), shiki_theme=job.get("shiki_theme"),
                on_preview=preview, excerpt=job.get("hover", False), language=job.get("language"),
                styles=job.get("styles"),
            )
            if state["header"]:
                doc = {key: doc[key] for key in ("engine", "styles", "spans")}
            else:
                enrich(doc)
                header(1)
            send(sock, json.dumps(doc).encode())
        elif op == "pdf_details":
            import resource
            from qv.documents import pdf_info
            resource.setrlimit(resource.RLIMIT_FSIZE, (64 << 20, 64 << 20))
            details = pdf_info.inspect(fd, job["limit"], job.get("page"))
            header(1)
            send(sock, json.dumps(details).encode())
        elif op == "pdfsearch":
            # Answers with JSON, not pixels: the rectangles are already in
            # page pixels, so the daemon paints them without owning a parser
            # or repeating the render geometry.
            header(1)
            send(sock, json.dumps(renderers.search_pdf(
                src, job.get("query", ""), job["page_w"], job["max_pages"],
            )).encode())
        elif op in ("creative", "craft_export"):
            import resource
            resource.setrlimit(resource.RLIMIT_FSIZE, (64 << 20, 64 << 20))
            if op == "creative":
                from qv.artcraft import creative
                doc = creative.preview(fd, job["name"], job["app"], job["width"], job.get("index", 0))
                data = json.dumps(doc).encode()
            else:
                from qv.workers import craft as craft_worker
                data = craft_worker.export(fd, job)
            if not data or len(data) > 60 << 20:
                raise ValueError("Expected a result up to 60 MiB.")
            header(1)
            send(sock, data)
        elif op == "compare":
            from qv.workers import comparison as compare_worker
            frames = compare_worker.compare(fd, job["second_fd"], job)
            header(len(frames))
            for data in frames:
                send(sock, data)
        elif op == "extra":
            from qv.documents import extra_formats
            import resource
            from qv.media.score_formats import AUP3_MAX_BYTES
            # AUP3 needs one full-size private SQLite snapshot.
            limit = AUP3_MAX_BYTES if job["name"].lower().endswith(".aup3") else 64 << 20
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
            doc = extra_formats.decode(fd, job)
            header(1)
            send(sock, json.dumps(doc).encode())
        elif op in ("mail", "mail_attachment"):
            from qv.documents import mail_preview
            payload = mail_preview.render(src, job)
            header(1)
            send(sock, payload)
        elif op == "image_export":
            from qv.images import tools as image_tools
            payload = image_tools.export(src, job)
            header(1)
            send(sock, payload)
        elif op == "action":
            from qv.workers import action as action_worker
            import resource
            resource.setrlimit(resource.RLIMIT_FSIZE, (64 << 20, 64 << 20))
            data = action_worker.perform(fd, job)
            if len(data) > action_worker.MAX_OUTPUT:
                raise ValueError("Result exceeds the 60 MiB export limit.")
            header(1 if data else 0)
            if data:
                send(sock, data)
        elif op == "archive":
            # Takes the raw descriptor, not the QFile: zipfile/tarfile want a
            # Python file object and the external listers read /dev/fd.
            header(1)
            send(sock, json.dumps(
                renderers.list_archive(fd, job.get("name", ""),
                                       16 if job.get("hover") else renderers.ARCHIVE_MAX_ENTRIES,
                                       password=job.get("password"))
            ).encode())
        elif op == "av_info":
            from qv.media import av_insights
            import resource
            resource.setrlimit(resource.RLIMIT_FSIZE, (16 << 20, 16 << 20))
            payload = av_insights.decode(fd, job["kind"], job.get("stream", 0))
            header(1)
            send(sock, payload)
        elif op == "imgmeta":
            meta = renderers.image_metadata(fd, job.get("name", ""))
            if job.get("photo_insights") and os.path.exists("/usr/bin/exiftool"):
                from qv.media import av_insights
                av_insights.enrich_photo(fd, meta)
            header(1)
            send(sock, json.dumps(meta).encode())
        elif op == "probe":
            header(1)
            send(sock, json.dumps(renderers.probe_media(fd, job.get("name", ""))).encode())
        elif op == "csv":
            header(1)
            send(sock, json.dumps(
                renderers.delimited_table(fd, job.get("name", ""))).encode())
        elif op == "json":
            header(1)
            send(sock, json.dumps(renderers.json_tree(fd, name=job.get("name", ""),
                route_colours=job.get("route_colours","elevation"))).encode())
        elif op == "thumbs":
            names = job.get("names") or []
            if not isinstance(names, list):
                raise RuntimeError("names must be a list")
            names = names[:renderers.FOLDER_THUMB_MAX]
            header(len(names))
            for thumb in renderers.folder_thumbs(fd, names, job.get("size", 160), job.get("quality", 85),
                                                covers=job.get("covers") is True):
                # Zero length is the end-of-stream marker, so a file that
                # could not be read is one NUL byte instead.
                send(sock, thumb or b"\0")
        elif op == "member":
            # One archive member's bytes, chunked to stay under the
            # daemon's frame cap. Read whole first: the header has to say
            # how many frames follow, and a failure must come before it.
            data = renderers.read_archive_member(
                fd, job.get("member", ""), archive_name=job.get("name", ""), password=job.get("password"))
            chunk = 4 * 1024 * 1024
            parts = [data[i:i + chunk] for i in range(0, len(data), chunk)]
            header(len(parts))
            for part in parts:
                send(sock, part)
        elif op == "epub":
            # Page images like the office path, but the header carries the
            # book's table of contents as well: the chapters are a property
            # of the layout that produced the pages, so they are computed
            # once, in here, and travel with the first frame.
            first = True
            for info, png in renderers.epub_pages(
                fd, job.get("name", ""), job["page_w"],
                job["max_pages"], job.get("start", 0),
                theme=job.get("theme", renderers.DEFAULT_BOOK_THEME),
                scale=job.get("scale", 1.0),
            ):
                if first:
                    state["header"] = True
                    send(sock, json.dumps({
                        "ok": True, "count": info["count"], "kind": "pages",
                        "toc": info["chapters"], "title": info.get("title", ""),
                    }).encode())
                    first = False
                send(sock, png)
            if first:
                raise RuntimeError("no pages laid out")
        elif op == "canvas":
            from qv.documents import notes
            if os.fstat(fd).st_size > 4 << 20:
                raise ValueError("Canvas exceeds 4 MiB")
            doc = notes.canvas(os.pread(fd, 4 << 20, 0))
            header(1)
            send(sock, json.dumps(doc).encode())
        elif op == "mdhtml":
            related = {}
            if "second_fd" in job:
                from qv.documents import notes
                directory = job["second_fd"]
                try:
                    text = os.pread(fd, renderers.MARKDOWN_MAX_BYTES, 0).decode("utf-8", "replace")
                    related = notes.siblings(directory, job["name"], text)
                except OSError:
                    pass
                finally:
                    os.close(directory)
            doc = renderers.markdown_html(
                fd, job.get("name", ""),
                job.get("theme", renderers.DEFAULT_BOOK_THEME),
                job.get("style", "native"), notes=job.get("notes", True), siblings=related,
                reading=job.get("reading"),
            )
            header(1)
            send(sock, json.dumps(doc).encode())
        elif op == "markdown":
            # Page images, like the office and epub paths: Qt's Markdown
            # parser runs in here, and the daemon only ever sees pixels.
            first = True
            for info, png in renderers.markdown_pages(
                fd, job.get("name", ""), job["page_w"], job["max_pages"],
                job.get("start", 0),
                job.get("theme", renderers.DEFAULT_BOOK_THEME),
                job.get("scale", 1.0),
                job.get("style", "one-dark"), reading=job.get("reading"),
            ):
                if first:
                    # The headings travel with the pages, as a book's
                    # chapters do — same header, same sidebar.
                    state["header"] = True
                    send(sock, json.dumps({
                        "ok": True, "count": info["count"], "kind": "pages",
                        "toc": info["chapters"],
                    }).encode())
                    first = False
                send(sock, png)
            if first:
                raise RuntimeError("nothing to render")
        elif op == "epubsearch":
            # The book equivalent of "pdfsearch", and the same answer
            # shape: the daemon paints rectangles without knowing which
            # kind of document produced them.
            header(1)
            send(sock, json.dumps(renderers.search_epub(
                fd, job.get("query", ""),
                job["page_w"], job["max_pages"],
                job.get("theme", renderers.DEFAULT_BOOK_THEME),
            )).encode())
        elif op == "pdfoutline":
            # The bookmarks, for the sidebar. A separate op rather than a
            # field on the render's header: the render streams from a
            # generator that has already sent its header by the time a
            # second parse of the document could finish.
            header(1)
            send(sock, json.dumps(renderers.pdf_outline(
                src, job["page_w"], job.get("max_pages", 50)
            )).encode())
        elif op == "sheets":
            # A workbook as a grid of text, one entry per sheet: the daemon
            # shows it in a table with tabs rather than as page images.
            header(1)
            send(sock, json.dumps(renderers.read_workbook(
                fd, job.get("name", ""), job.get("engine", "libreoffice")
            )).encode())
        elif op == "officeinfo":
            header(1)
            send(sock, json.dumps(renderers.office_info(
                fd, job.get("engine", "builtin")
            )).encode())
        elif op == "office":
            # Two shapes of answer, and the header says which: laid-out
            # page images when the document can be rendered, or a JSON
            # payload (embedded thumbnail plus text) when it cannot, which
            # is what happens for a slide deck.
            first = True
            try:
                for count, png in renderers.office_pages(
                    fd, job.get("name", ""), job["page_w"],
                    job["max_pages"], job.get("start", 0),
                    job.get("engine", "libreoffice"),
                    job.get("scale", 1.0),
                ):
                    if first:
                        state["header"] = True
                        send(sock, json.dumps(
                            {"ok": True, "count": count, "kind": "pages"}
                        ).encode())
                        first = False
                    send(sock, png)
            except Exception as exc:
                if not first:
                    raise  # already streaming: the trailer's absence reports it
                print("office_pages: %s" % exc, file=sys.stderr)
            if first:  # nothing rendered — fall back to thumbnail and text
                doc = renderers.office_preview(
                    fd, job.get("name", ""), job["limit"], job.get("engine", "builtin")
                )
                state["header"] = True
                send(sock, json.dumps(
                    {"ok": True, "count": 1, "kind": "doc"}
                ).encode())
                send(sock, json.dumps(doc).encode())
        elif op == "anim":
            first = True
            for count, delay, png in renderers.render_anim(
                src, job["max_w"], job["max_h"], ANIM_MAX_FRAMES, ANIM_MAX_BYTES
            ):
                if first:
                    header(count)
                    first = False
                # Frame delay rides in front of the PNG: 4 bytes, then bytes.
                send(sock, struct.pack(">I", delay) + png)
            if first:
                raise RuntimeError("no frames decoded")
        else:
            raise RuntimeError(f"unknown op: {op!r}")
        send(sock, b"")  # end of stream: everything above got through
    except Exception as exc:  # a hostile file must not look like a crash
        if state["header"]:
            # Too late for {"ok": false}: the daemon has taken the header
            # and reads anything further as a frame. Closing without the
            # marker is what tells it this stream is truncated.
            print(exc, file=sys.stderr)
        else:
            try:
                send(sock, json.dumps({"ok": False, "error": str(exc)}).encode())
            except OSError:
                pass  # daemon moved on and closed the socket
        return 1
    finally:
        sock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
