# Preview Guide

[Quick Start](../../README.md#install) · [File Managers](../../README.md#file-managers-and-shortcuts) · [Gallery](https://deathrashed.github.io/QuickView/) · [Readers](#optional-renderers) · [Tools](#preview-tools) · [Settings](#settings)

## What It Previews

| Type                | How                                        |
|---------------------|--------------------------------------------|
| Images (PNG, JPG, WebP, SVG, …) | Scaled preview with dimensions, format, size and camera details. For SVG, switch between **Image** and highlighted XML **Source**. |
| Photoshop (PSD, PSB) | PhotoCraft can inspect supported projects. The built-in reader uses the flattened composite. |
| Krita / OpenRaster (KRA, ORA) | The flattened composite stored in the file |
| QOI and Sigma X3F | QOI requires a compatible Qt image plugin. X3F can use the camera’s embedded JPEG when the raw decoder cannot read the file. |
| Sketch, Procreate, DWG, DWF and DWFx | Inspect the embedded thumbnail when available. For supported ZIP packages, **Package Details** shows Sketch pages and layer counts, Procreate layers with opacity or DWF and DWFx sheets. Use **Browse Archive** to inspect entries. |
| Animated GIFs       | Played inline                              |
| PDFs                | Scrollable multi-page view, Ctrl+F, bookmarks sidebar |
| Illustrator (AI)    | PDF-compatible Illustrator files can use the PDF reader |
| EPUB books          | Laid out as pages, Ctrl+F, chapter sidebar with page numbers |
| HTML                | Rendered page (JS off, network blocked) — titlebar button flips to source view |
| Video / audio (including MKV, MK3D, MKA and WebM) | **Play** includes seeking, loop, speed and mute. Audio shows embedded artwork when Qt supplies it, with music tags at the top of the sidebar. Video shows resolution, frame rate and format. **Streams** lists video, audio and subtitles with technical details from ffprobe. |
| SRT, WebVTT, ASS and SSA | **Formatted** shows start time, end time and dialogue for up to 5,000 cues. Drag the timeline to select a cue or select a row to move the playhead. **Source** shows the original timing and style tags. |
| Markdown            | Formatted notes with local images, code blocks, alerts, task lists and tables. The sidebar lists headings. Press Ctrl+U for **Source**. |
| TextBundle and TextPack | Read bundled Markdown or switch to **Source**. The reader leaves embedded resources unloaded. |
| reStructuredText and LaTeX | Compare **Preview** and **Source**. Docutils disables raw directives and file inclusion. pylatexenc displays prose and math symbols without running TeX. |
| IPS and CRASH | Inspect process, exception, termination and crashed thread frames alongside the original report. |
| DIFF and PATCH | Compare additions and deletions side by side for up to 1,000 unified diff rows. |
| GPX, KML, KMZ and TCX | Zoom into the offline route and check waypoint labels, distance and point count. With complete altitude data, drag the elevation marker and review ascent and descent. |
| GeoJSON | Switch between **Map**, **Tree** and **Source** for named points, lines, polygon outlines and collections. |
| HAR | Compare timings and status codes for up to 1,000 requests in **Waterfall**. **Tree** and **Source** can expose credentials and query strings. |
| JSONL, NDJSON, JSON5 and JSONC | Expand line-delimited records or inspect configuration with comments and trailing commas. JSON5 also accepts single quotes and unquoted keys. |
| JSON and Xcode string catalogs | Browse typed values, expand branches and copy a selected path. Invalid JSON opens as **Source** with the error position. |
| CSV / TSV           | Detected delimiter and header row. Select a column to inspect types, ranges, common values and a histogram. Switch between **Table** and **Source**. |
| Text / code         | Use **Formatted** for syntax highlighting and **Source** for plain text. The preview reads up to 1 MiB and highlights files up to 256 KiB. Click a symbol or configuration section in the sidebar to jump to its line. Empty files display a notice. |
| Apple Bundles and Settings | Browse an .app directory and choose **Bundle Info** to inspect its property list. Plists, entitlements and stringsdict files open as trees. Binary source shows up to 4 KiB in hexadecimal. |
| NumPy (.npy, .npz) | Array shape, type, storage order and up to 32 values for common numeric types. NPZ previews include up to 100 arrays. Object data is never unpickled. |
| GGUF and Safetensors | GGUF v2/v3 shows counts and up to 64 leading scalar metadata fields, stopping at arrays. Safetensors shows its JSON header up to 16 MiB. **Source** shows up to 4 KiB in hex for models and arrays. |
| Archives (ZIP, RAR, 7z, TAR, TGZ, TBZ2, TXZ) | Browse entries in a tree or list. Check encryption, the five largest listed files, expansion ratios and warnings. Press Enter to preview a member in a private temporary location. |
| Gzip, bzip2 and xz | A compressed TAR opens as a tree. A single compressed file opens as one entry, named after the archive without its compression suffix. |
| JAR, WAR, APK, AAB and IPA | Browse the ZIP contents and preview individual members with Enter. |
| Spreadsheets (xlsx, xlsm, ods) | A table per sheet, with tabs along the bottom |
| Older Excel workbooks | GridCraft or LibreOffice can convert binary data. For XLS, xls2csv can recover cells. |
| Office documents | WordCraft or LibreOffice can lay out pages. The built-in reader approximates DOCX and ODT. |
| Slide decks | DeckCraft and LibreOffice can render slides. Otherwise a supported deck can supply an embedded thumbnail and text. |
| Legacy Office | DOC and PPT can fall back to catdoc and catppt. RTF needs a compatible converter. |
| Folders             | Use **Grid** for thumbnails, **List** to sort or **Tree** to expand subfolders. Double-click a **Treemap** tile to open it. The sidebar shows the eight largest extension groups by size across subfolders, largest files and recent changes. Press Enter to preview a selection and Backspace to return. |
| SQLite | Browse up to 200 tables in a read-only snapshot of the database file (64 MiB maximum). Each table shows up to 100 rows and 40 columns. Uncheckpointed WAL changes are outside the snapshot. |
| Docker Compose and Jupyter | Service summaries for Compose YAML. Notebook headings, code and saved text outputs without executing cells or loading embeds. |
| Git folders | Choose **Repository** for branch, working tree changes and recent commits. Requires Git and a regular .git directory. |
| RPM, DEB, Flatpak and AppImage | Package details or contents depending on the format. Type 2 AppImages require unsquashfs. |
| Disk images | Browse supported ISO, DMG, IMG, VHD, VHDX, VDI, VMDK and QCOW2 contents through the installed archive tools. The image stays unmounted. |
| OBJ, STL, GLB, glTF, FBX and 3MF | Drag to rotate a mesh with up to 4,000 triangles and toggle **Lighting**. Assimp reads self-contained GLB, glTF, FBX and 3MF models with diffuse material colours. Texture maps are omitted. |
| Fonts and collections | Try custom sample text, choose a face, browse characters, copy the family name or confirm installation. With FontTools, choose a variable axis, change its value and select **Apply**. Fontconfig reports language coverage for the first face. Supported formats depend on Qt. |
| Palettes, gradients and certificates | GIMP GPL/GGR and JASC PAL colours. X.509 certificate details include issuer and expiry. |
| Other files | Icon, type, size, modified date, permissions and SHA-256 checksum. **View Dependencies** uses readelf for supported binaries. |

## Optional Renderers

Setup detects optional tools under `/usr/bin`. **Settings → Renderers** lets
you choose a reader per format and use **Test Renderer** on a local file
before applying changes. **Settings → Integrations** controls each app’s
previews, sidebar shortcut, **Open With** entry and exports independently.
Open **Options → Preview Details** on a file to check which reader supplied the result. Older cached pages may have no recorded reader.
QuickView does not install desktop apps or change file associations.

- **WordCraft**, **GridCraft** and **DeckCraft** add formatted pages, slide
  grids and notes. A workbook can show formulas and chart titles with source
  ranges. Documents can show an outline and text. Availability depends on
  what the file contains. Export a PDF, text, CSV or a slide from the sidebar.
- **PDF** uses Qt by default. Select PdfCraft for page rendering or use its
  merge, split, rotate, optimise and OCR actions separately. Split saves one
  PDF containing the chosen pages. OCR can fall back to Tesseract English
  for up to 20 pages. That fallback creates a searchable image copy.
- **Creative Projects** uses compatible ArtCraft command-line tools for
  artwork, design, animation, CAD, material, texture and media projects.
  Available views include layers, channels, pages, artboards, assets and
  properties. SoundCraft sessions show details. Linked media outside the
  selected file is unavailable. FilmCraft can display placeholders and may
  refuse export. EffectCraft projects with embedded expressions are skipped.
  Project inputs and individual ArtCraft exports have a 60 MiB limit.
  Exports use **Save Copy** and require a new filename.
- **Enhanced Previews** adds a sampled RGB histogram, EXIF, a seekable
  video storyboard and an audio spectrogram for the first ten minutes.
  Local readers display mail, calendars and contacts (16 MiB and up to 50
  entries). Use **Save Attachment** to save an individual attachment.
  MailCraft can open these files separately.

## Preview Engines

Use **Settings → Engines** or **Preview Support** in setup to choose the
views below. **Scan Again** checks optional local tools. The installer tries
to install Python readers in QuickView’s environment. With npm available,
it also installs the local Shiki, KaTeX and Beautiful Mermaid dependencies.

- **Formatted** Markdown shows local images and SVG badges referenced by
  Markdown or HTML in the document folder and its subfolders. QuickView
  stays offline. It shows the alternative text when an image is unavailable.
- **Rich Notes** adds properties, tasks, tags, wikilinks, footnotes, callouts,
  math, Mermaid, a heading outline and a link graph. Obsidian Canvas files
  have a spatial preview and **Source**. **Local Links** starts off. Enable
  it for same-folder backlinks and Obsidian `![[embeds]]`. This lookup skips
  hidden files, subfolders and symlinks.
- **Compare Selections** aligns text and JSON changes, compares image pixels,
  matches PDF pages, and shows audio waveforms or corresponding video frames.
  Folder comparisons check up to 2,000 entries and 64 MiB of content per side.
  **Unchecked** means the content comparison could not finish for that file.
- **Git Projects** adds **Repository** views for changes, recent history,
  languages by tracked file count, branches, tags, README and dependencies.
  The README tab shows plain text. Open the Markdown file separately for
  a formatted preview. Select a changed file for a diff against HEAD, blame
  and history. Detailed views require a local repository with a real
  `.git` directory.
- **Code Structure** shows symbols, imports, tasks and colours where detected.
  Click a gutter marker to fold a block. Tree-sitter provides folding and
  symbols for supported languages. Universal Ctags can supply extra symbols.
- **PDF Details** adds thumbnails, extracted text, fonts, annotations and
  attachment names to the native PDF view. Signature fields are unverified.
  **Text** requires Poppler’s `pdftotext`. With `pdftoppm` and Tesseract
  installed, **OCR → Read Page** recognises English text on one page.
  Inspection and OCR accept files up to 60 MiB.
- **Photography** adds channel views and camera details with ExifTool.
  LightCraft can show its RAW rendering alongside the embedded preview.
- **Media Analysis** adds artwork selection, synced lyrics from tags or a
  matching `.lrc`, audio and subtitle selection, text subtitle transcripts,
  chapter seeking, HDR details and frame stepping. Variable frame rates can
  make steps approximate. Loudness, bitrate and scene analysis sample up
  to the first two minutes.
- **Additional Formats** covers Graphviz, PlantUML, PostScript and EPS,
  comics, XPS, FictionBook, MOBI, Kindle and DjVu. Ghostscript renders the
  first page. PlantUML falls back to a simple relationship diagram when
  possible. DjVu needs ddjvu. Calibre can help with some unencrypted books.
  Parquet shows a 100-row sample and schema with DuckDB. SQLite includes
  columns, indexes and foreign keys. FontTools adds glyph and kerning data.
- **Project Previews** use available thumbnails, metadata or simplified
  diagrams for Blender, FreeCAD, GIMP, KiCad, draw.io and Kdenlive.
  MusicXML and MuseScore show a thumbnail or pitches by measure. Audacity
  AUP shows track regions. AUP3 files up to 128 MiB show levels in stored
  block order, which can differ from the edited timeline.

## Preview Tools

The sidebar shows up to six actions below the path. **More Actions** holds the
rest. Drag actions or clear their checkboxes in **Settings → Actions**. The
**…** menu keeps the complete list even when the sidebar is hidden.

- **Images** — click a palette swatch to copy its hex colour, sample a pixel,
  switch backgrounds or browse up to 25 nearby images with **Filmstrip**.
  Select two images together for **Compare Images** and drag the divider.
  Rotate, flip, resize, convert or strip metadata on a copy. SVG also offers
  **Export PNG**, **Copy SVG** and conservative **Optimise** for files up to 4 MiB.
- **Media** — click or drag the audio waveform to seek. The slider stays
  available until a waveform loads. With the waveform focused, **Page Up**
  and **Page Down** skip five seconds forward and back. **Home** and **End**
  jump to either end. Hover over the video timeline for a frame preview.
  Save artwork, copy or edit tags, convert media, save a frame, copy the
  timestamp, extract audio or create a 1–15 second GIF.
  These tools use FFmpeg. Waveform generation has a one-hour audio limit and
  a ten-second processing budget. Choose a subtitle track in **Streams**.
- **PDF** — export a page as PNG, copy its document text or save embedded
  images in a ZIP with the Poppler utilities. **Print** asks before sending
  the document to the default printer through lp.
- **Archives and Folders** — search listed entries, test an archive with 7z,
  copy a folder listing, find duplicates by SHA-256 or make a ZIP. The folder
  tools skip symlinks and include hidden files. ZIP creation accepts up to
  20,000 entries and 256 MiB of input. **Treemap** groups the scan by top-level
  entry. Double-click a tile to open it.
- **Hover Previews** — pause over a file for half a second in Grid, List,
  Tree or Treemap. Move away, scroll or press Esc to dismiss the popup
  without changing the selection. Videos show a still frame and audio files
  show embedded artwork when available. Turn this off in **Settings → Folders**.
- **Code** — copy formatted text, compare two files side by side or use
  **Format Code** for Python, JavaScript and SQL. Toggle **Minimap** from
  the **…** menu and click a position to jump. The installer checks for
  Ruff, jsbeautifier and sqlparse in the worker environment.
- **Data** — validate, format, minify or convert JSON and YAML. Filter rows,
  copy the visible column values or export the full delimited file as JSON.
  Text transformations accept UTF-8 files up to 4 MiB. YAML aliases are
  unsupported. File action exports are capped at 60 MiB.

QuickView transformations ask for a new filename and refuse to replace an
existing file. External applications such as Ark handle their own saves.

## Syntax Highlighting

Pygments uses the filename or a recognised script interpreter. For extensionless scripts, QuickView checks the first line. A recognised extension takes precedence. Set a Pygments style in **Settings → Code**.

### Optional Shiki

With system Node.js 20 or newer and npm installed, run this from the QuickView folder.

```bash
npm ci --prefix src/shiki --ignore-scripts --no-audit --no-fund
```

Open **QuickView Settings → Code**, set **Source Highlighting** to **Shiki**
and select **Apply**. **Shiki Theme → Auto** follows the panel’s VS Code theme.
For built-in panels, it chooses GitHub Dark or GitHub Light. Select **Pygments** to switch back.

### VS Code Themes

Choose where to apply the colours in Settings. Both pages share your saved themes.

- **Code → Browse Themes** changes syntax highlighting in source previews and inline editing. Choosing a theme here activates Shiki and updates the code sample.
- **Appearance → Browse Themes** changes QuickView’s panels, sidebars, controls and Settings. This works without Shiki. To match the syntax colours as well, select **Shiki** and set **Shiki Theme** to **Auto**. An explicit syntax theme or custom accent keeps its own colours.

Search [Open VSX](https://open-vsx.org/) for a theme such as Catppuccin or Dracula. Select a result and choose **Download**, or use **Import File** for a local VSIX, JSON or JSONC file. Select a variant, choose **Use Theme**, then **Apply** to save it. **Cancel** in Settings discards the import. Switch saved variants under **Preview Panel** or **Shiki Theme**.

Search sends your query to Open VSX. QuickView reads the package in memory and saves only the selected theme’s name, type, interface colours and TextMate foreground rules under `~/.config/quickview/themes/` (or `$XDG_CONFIG_HOME/quickview/themes/`). It runs no extension code. Previews work offline. For themes that include other files, import the VSIX. Icon packs and themes that rely entirely on semantic tokens are unsupported.

QuickView shows the text first and adds colours in place. The status bar names
the engine that supplied them. Pygments still provides outlines, comment counts,
Markdown code blocks and fallback colours when Shiki cannot highlight a file
or takes longer than three seconds. The existing 256 KiB highlighting limit applies.
The Node process runs inside the same single-file sandbox and reads source from
standard input. It loads only the installed grammars and themes.

Run `.venv/bin/python scripts/benchmarks/shiki.py` to compare median times to first
text and final colours using the offscreen Qt preview and real sandbox workers.
Each file gets one warm-up and twelve measured previews per engine.

## Panel Theme

**Quick Look · Dark** is the default. It uses a dark grey panel, a lighter
sidebar and a round close button on the left. To use your desktop colours
and accent, choose **QuickView Settings → Appearance → Follow System**.
This moves the close button to the right. Existing installations keep their
saved choice.

Both modes use the desktop icon theme by default. **Appearance** lets you override it. Papirus is optional. If your theme
lacks an icon for a file type, QuickView uses a generic file or folder icon.
The configuration name `breeze` means **Follow System** and works with other
icon themes too.

## Inline Editing

Right-click a text, Markdown, HTML, JSON, CSV or SVG preview and choose **Edit Inline**. This opens the complete original source, even when the preview shows formatted text. Preview navigation and live updates pause while you edit. Use **Ctrl+Tab** to reach the buttons, **Ctrl+S** to save or **Esc** to leave. Closing a modified draft offers **Save**, **Discard** and **Cancel**.

The purple frame indicates editing. Syntax highlighting uses the engine and colour scheme from **Settings → Code**. After a short pause in typing, QuickView passes an in-memory snapshot to the sandboxed highlighter. Large drafts and unsupported languages stay editable as plain text.

The editor accepts writable files you own within the text preview limit. It preserves UTF-8 or BOM-marked UTF-16, the original byte order mark and consistent line endings. Use an external editor for links, archive members, mixed line endings or files with special permissions.

If another app changes the original, QuickView keeps your draft open. Choose **Save As…** or press **Ctrl+Shift+S** to pick a folder and a new filename. QuickView opens the saved copy and leaves the original alone. Choosing an existing name or cancelling the picker keeps your edits in place.

## Action Feedback

Short messages appear near the bottom of the preview. Green confirms success, red signals a failed action, yellow flags an error, purple suggests a next step and blue shows information or progress. The filename stays visible.

## Settings

Configuration lives in `$XDG_CONFIG_HOME/quickview/quickview.conf`, normally `~/.config/quickview/quickview.conf`. Apply changes in the dialog and open the next preview. Search for a page, field or choice with **Ctrl+F**. Use **↑** and **↓** to select a result and **Enter** to jump to it.

Use **General → Test Preview** to try unsaved changes on a sample image, folder, document, audio clip or source file. **Reset Section** stages the defaults for the current page’s preferences. **Apply** saves pending changes across pages. **Cancel** discards them.

- **Appearance → File Icons** controls file and folder icons. Settings and preview controls use [bundled Lucide icons](../../resources/icons/lucide/LICENSE) across desktop themes.
- **Documents** groups Office layout, page limits and text limits.
- **Diagnostics → Unavailable** shows missing components. **Copy Report** copies all component checks without the preview log.

| Setting | Default | What it does |
|---------|---------|--------------|
| `[general] live_reload` | `on` | Refresh changed files, folders and both sides of a comparison. Use **Reload** for manual updates. |
| `[general] preview_history` | `off` | Keep up to 20 paths in memory for **Recent Previews**. Use **Clear History** to empty the list. |
| `[general] privacy_mode` | `off` | Clear history and disable preview caching and logging. Existing logs and disk cache remain. |
| `[limits] worker_memory_mb` | `0` | Lower the sandbox worker memory limit in MiB. Zero keeps the built-in limits. |
| `[limits] worker_timeout_s` | `0` | Lower the time allowed per worker job in seconds. Zero keeps the built-in limits. |
| `[appearance] panel_theme` | `quicklook` | Use the dark panel or choose `breeze` to follow the desktop palette |
| `[preview] highlighter` | `pygments` | Choose `pygments` or [`shiki`](#optional-shiki) for source colours |
| `[preview] shiki_theme` | `auto` | Match the panel or pick a theme under **Code** |
| `[preview] code_style` | `one-dark` | Pygments style for source files |
| `[preview] book_theme` | `paper` | Choose page colours from `paper`, `sepia`, `dark`, `gruvbox-dark`, `gruvbox-light` |
| `[preview] text_limit_kb` | `1024` | How much of a text file to read before truncating |
| `[preview] pdf_max_pages` | `50` | Pages rendered from a PDF or office document |
| `[preview] office_engine` | `libreoffice` | Automatic routing allows an available Craft reader, then LibreOffice. Use `builtin` to bypass those converters. |
| `[logging] log_level` | `info` | Choose a log level from `error`, `warning`, `info`, `debug` |
| `[cache] disk_cache_mb` | `256` | Rendered previews kept on disk. `0` disables it |
| `[cache] memory_cache_mb` | `96` | Decoded pixmaps kept in memory |

Environment overrides take priority over the file. See [the settings definitions](../../src/qv/desktop/config.py) for supported values, environment names and limits.
