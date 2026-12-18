# Rendering and Diagnostics

[Quick Start](../../README.md#install) · [Preview Guide](../guides/previews.md) · [Dolphin Shortcuts](#dolphin-shortcuts) · [Logs](#logs)

## From Selection to Preview

The [launcher](../../bin/quickview) passes local paths to a running QuickView process through a Unix socket. The installer builds a Rust client if it finds `rustc`. Otherwise QuickView uses the Python client. Both send requests through the same [protocol](../../src/qv/ipc/protocol.py).

The [desktop process](../../src/qv/app/window.py) owns the window, current selection and cache. It starts spare workers so a new file can use a fresh process without waiting for every Qt import. A preview request owns its background jobs. Changing files cancels outstanding work. Switching views of the same file can keep a stream alive. An image cache write can finish after the window moves on.

### What a Worker Can Read

For ordinary single-file decoding, QuickView passes a file descriptor to a [worker](../../src/qv/workers/preview.py). Bubblewrap isolates the worker from the network and gives it read-only access to application and runtime files. That includes the QuickView checkout, so keep private data outside the checkout. Some operations need more access.

- The [media worker](../../src/qv/workers/media.py) connects to a local audio socket and hands video frames back in shared memory. If the audio socket is unavailable, playback may be silent.
- Folder thumbnails and comparisons need directory access. **Local Links** allows same-folder lookup for Obsidian embeds and backlinks. It starts off.
- In formatted Markdown the desktop process reads up to 128 referenced local images from the document folder and its subfolders, up to 8 MiB each and 24 MiB in total. It skips hidden paths, symlinks, absolute paths and parent directory references. It passes image data to the view without granting the page filesystem or network access. Archive members and symlinked documents skip these reads.
- Opening a member inside an archive creates a temporary copy for preview. Projects that rely on neighbouring files may show placeholders when a renderer can only read the selected file.
- HTML uses Qt WebEngine with JavaScript and plugins disabled and requests restricted to local file and data URLs. Set `QUICKVIEW_STRICT_SANDBOX=1` in the service environment to use source view for HTML.
- The desktop process still handles file discovery, type detection, cached images, worker output and some fallback paths such as limited plain text. External applications launched through **Open With** have their own permissions.

If a worker cannot start, a file may show only its details or plain text. Check **Settings → Diagnostics** and your distribution’s bubblewrap support. The developer override `QUICKVIEW_ALLOW_UNSANDBOXED=1` removes worker isolation. Leave it unset for normal use.

## How Readers Handle Files

**Images.** The built-in Photoshop reader uses the flattened composite when present. It can skip compressed rows when scaling down. Some files only have a thumbnail. Krita and OpenRaster projects can supply `mergedimage.png` or a smaller preview. PDF-compatible Illustrator files use the PDF reader.

**Documents.** Pages arrive progressively. A PDF bookmark or EPUB chapter can point partway down a page. EPUB search repeats the layout to locate words on the rendered pages. Book colours affect the page cache, independently of the panel theme.

**Office.** Automatic rendering can use a compatible ArtCraft reader, then a system LibreOffice installation. A Flatpak copy of LibreOffice cannot serve as the system converter in this sandbox. The built-in document layout can omit headers, wrapped illustrations and some vector images. Slide decks may fall back to a thumbnail or text. See [Optional Renderers](../guides/previews.md#optional-renderers) for per-format choices.

**Spreadsheets.** The built-in grid preserves cell positions in sparse rows. It handles common dates, currency and percentages, but unusual number formats can show the underlying number. The preview limits each sheet to 2,000 rows, 64 columns and 512 characters per cell.

## Cache and Privacy

**Settings → General → Privacy Mode** clears recent paths and disables preview caching and logging. It leaves earlier logs and cached files on disk. **Preview History** is off by default and lasts only until the service exits.

**Settings → Performance** lets you reduce memory and time limits for sandboxed decoding jobs. These limits do not cap the desktop process or media playback. If a file stops rendering, check **Preview Details** and restore the defaults with zero.

The service keeps recent images in memory. The disk cache normally lives in `~/.cache/quickview/previews/` and can include page images, project previews and converted workbook data. Use **Settings → Performance → Clear Disk Cache** or `quickview --clear-cache`. Clearing disk files leaves in-memory images available until eviction or shutdown.

## Dolphin Shortcuts

A saved key, a registered menu action and a working shortcut are separate checks. **Settings → Shortcuts → Test Shortcut** opens a new Dolphin window with a temporary image selected. Press your saved key there. Close Settings when finished to remove the unchanged sample.

If the test succeeds but an older window ignores Space, right-click the selected file in that window, press Esc and try again. **Repair** checks whether open windows registered **Quick Look**. Dolphin does not report the active key. Use **Dolphin Shortcuts** to inspect the binding or **Apply** to restore missing actions.

On affected Dolphin releases before 26.12, a settings refresh can drop a shortcut from memory. Opening another window can help. KDE changed [shortcut retention](https://github.com/KDE/dolphin/commit/d90c6f4628218f59dba6df36ca82b65fa14f3b2d) and [action refresh](https://github.com/KDE/dolphin/commit/ec0786daa67d08bb32c308cc2e4ddb5bcf66989d).

## Logs

Check **Settings → Diagnostics** for recent events. QuickView normally writes `quickview.log` and native crash traces in `crash.log` under `~/.local/share/quickview/`. Logs can include filenames and full paths. Remove sensitive details before sharing them.

For a systemd user service, check status and the last 50 journal entries with the following commands.

```bash
systemctl --user status quickview.service
journalctl --user -u quickview.service -n 50 --no-pager
```

When reporting a problem, include the file format, the reader shown under **Preview Details**, the desktop and file manager versions, and whether the sample in **Diagnostics** also fails.
