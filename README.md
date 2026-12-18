<div align="center">
  <h1 align="center"><img align="middle" src="resources/icons/quickview.png" width="11%" alt=""> <img align="middle" src="resources/documentation/illustrations/hero.svg" width="86%" alt="Quick View for Linux — Press Space to Preview a File"></h1>
  <p align="center"><strong>Select a file in Dolphin, press Space and use the arrow keys to browse.</strong><br>Press Space again or Esc to close the preview.</p>
  <p align="center"><a href="#install">Install</a> · <a href="#release-packages">Release Packages</a> · <a href="#file-managers-and-shortcuts">File Managers</a> · <a href="#gallery">Gallery</a> · <a href="#features">Previews</a> · <a href="#settings">Settings</a> · <a href="docs/guides/previews.md">Format Guide</a></p>
</div>

Quick View opens a preview without leaving your file manager. Read a document, jump to a function or look inside a ZIP, then move to the next file with **→**.

## <img src="resources/icons/peek/shortcuts.png" width="32" align="middle" alt=""> Quick start

[Install from source](#install-from-source), then select a file in your [file manager](#file-managers-and-shortcuts) or run `quickview README.md` from this checkout. Try **Ctrl+U** to see the Markdown behind this page. [Find a file type and its views](#features) or [compare two selections](#compare-files).

<a name="gallery"></a>

## <img src="resources/icons/peek/images.png" width="32" align="middle" alt=""> Gallery

**[Explore 24 sample files](https://deathrashed.github.io/QuickView/)** or open the [offline gallery](docs/demo.html) with `xdg-open docs/demo.html` from this checkout.

Search for a filename or extension, then use **↑ ↓** outside the search box to browse. Press **Space** to hide or show the preview. Drag the amber divider in 19 comparisons to see two views of the same file. The gallery uses screenshots captured in Quick View. Open your own files in the app to rotate models, scrub timelines or explore a tree.

| [Routes and Elevation](https://deathrashed.github.io/QuickView/#ridge) | [3D Models](https://deathrashed.github.io/QuickView/#orbit) |
| --- | --- |
| [![Route map with waypoint labels and an elevation profile](resources/documentation/screenshots/demo-ridge.png)](https://deathrashed.github.io/QuickView/#ridge)<br>Follow a hike from the trailhead to the lookout | [![Amber 3D mesh with shaded surfaces](resources/documentation/screenshots/demo-orbit.png)](https://deathrashed.github.io/QuickView/#orbit)<br>Compare the mesh with lighting on and off |

| [Network Requests](https://deathrashed.github.io/QuickView/#loading) | [Unified Patches](https://deathrashed.github.io/QuickView/#patch) |
| --- | --- |
| [![Request durations and status codes in a HAR capture](resources/documentation/screenshots/demo-loading.png)](https://deathrashed.github.io/QuickView/#loading)<br>Find overlapping requests in a HAR waterfall | [![Side-by-side patch with red deletions and green additions](resources/documentation/screenshots/demo-patch.png)](https://deathrashed.github.io/QuickView/#patch)<br>Match removed lines to their replacements |

<details>
<summary><strong>12 More Previews</strong> · Maps, subtitles, fonts, design files, structured data, documents and storage</summary>

| [GeoJSON](https://deathrashed.github.io/QuickView/#loop) | [Subtitles](https://deathrashed.github.io/QuickView/#walk) |
| --- | --- |
| [![Offline route with named points](resources/documentation/screenshots/demo-loop.png)](https://deathrashed.github.io/QuickView/#loop)<br>Compare a map with its geometry tree | [![Subtitle timeline and dialogue with start and end times](resources/documentation/screenshots/demo-walk.png)](https://deathrashed.github.io/QuickView/#walk)<br>Move between timed cues and source text |

| [Variable Fonts](https://deathrashed.github.io/QuickView/#font) | [Design Packages](https://deathrashed.github.io/QuickView/#atlas) |
| --- | --- |
| [![Cantarell specimen with a weight control](resources/documentation/screenshots/demo-font.png)](https://deathrashed.github.io/QuickView/#font)<br>Compare two weights of Cantarell | [![Sketch thumbnail of the Quick View owl](resources/documentation/screenshots/demo-atlas.png)](https://deathrashed.github.io/QuickView/#atlas)<br>Look inside a Sketch project |

| [JSON5](https://deathrashed.github.io/QuickView/#theme) | [JSON Lines](https://deathrashed.github.io/QuickView/#readings) |
| --- | --- |
| [![Typed tree of JSON5 configuration values](resources/documentation/screenshots/demo-theme.png)](https://deathrashed.github.io/QuickView/#theme)<br>Read a configuration file with comments | [![JSON Lines readings expanded into a tree](resources/documentation/screenshots/demo-readings-alt.png)](https://deathrashed.github.io/QuickView/#readings)<br>Expand one sensor record at a time |

| [TextPack](https://deathrashed.github.io/QuickView/#journal) | [reStructuredText](https://deathrashed.github.io/QuickView/#survey) |
| --- | --- |
| [![Formatted field notes with a table and checklist](resources/documentation/screenshots/demo-journal.png)](https://deathrashed.github.io/QuickView/#journal)<br>Read a bundled Markdown journal | [![Survey headings, observations and sample code](resources/documentation/screenshots/demo-survey.png)](https://deathrashed.github.io/QuickView/#survey)<br>Compare the survey notes with their markup |

| [LaTeX](https://deathrashed.github.io/QuickView/#distance) | [Crash Reports](https://deathrashed.github.io/QuickView/#crash) |
| --- | --- |
| [![LaTeX document in reading view](resources/documentation/screenshots/demo-distance.png)](https://deathrashed.github.io/QuickView/#distance)<br>Read a formula without running TeX | [![Process and termination details from an IPS report](resources/documentation/screenshots/demo-crash.png)](https://deathrashed.github.io/QuickView/#crash)<br>Locate the exception and thread frames |

| [Folder Treemaps](https://deathrashed.github.io/QuickView/#folder) | [Archive Warnings](https://deathrashed.github.io/QuickView/#zip) |
| --- | --- |
| [![Folder contents drawn as tiles sized by bytes](resources/documentation/screenshots/demo-folder.png)](https://deathrashed.github.io/QuickView/#folder)<br>See which files use the most space | [![ZIP listing with a warning and largest entries](resources/documentation/screenshots/demo-zip.png)](https://deathrashed.github.io/QuickView/#zip)<br>Check the expansion ratio before extracting |

</details>

### Image Colours and Channels

![Quick View displaying its owl icon with PNG dimensions, alpha channel, colour palette and zoom controls](resources/documentation/screenshots/owl.png)

Open [quickview.png](resources/icons/quickview.png) and click a swatch in **Palette** to copy a colour. Switch to **Channels** to inspect the transparency around the owl.

### One Markdown file, two views

Here’s Quick View rendering its own [plugin guide](docs/guides/plugins.md) with **Settings → Appearance → Books & Markdown** set to **Dark**. **Formatted** turns headings into an outline, keeps links clickable and highlights the shell commands inside the fenced code block.

![Quick View rendering plugins.md with a highlighted shell block and a three-heading outline](resources/documentation/screenshots/markdown.png)

![Ctrl+U switches between the rendered heading and its Markdown source](resources/documentation/illustrations/view-switch.svg)

<details>
<summary><strong>Source</strong> · Inspect the headings, link targets and code fences</summary>

![The same plugins.md file in Source view with Markdown syntax highlighting, line numbers and file statistics](resources/documentation/screenshots/markdown-source.png)

</details>

<details>
<summary><strong>Project README</strong> · SVG artwork, badges and highlighted shell commands</summary>

![Quick View rendering the Audio Agent README in dark mode with a speaker banner, linked badges and a shell block](resources/documentation/screenshots/audio-agent.png)

</details>

<details>
<summary><strong>Tables</strong> · See the documentation index rendered from Markdown</summary>

The two columns come from the pipe-delimited table in [docs/README.md](docs/README.md).

![Quick View rendering the documentation index as a table of tasks and linked guides](resources/documentation/screenshots/table.png)

</details>

### <img src="resources/icons/peek/code.png" width="28" align="middle" alt=""> Read code by symbol

Open [scratchpad.py](src/qv/app/scratchpad.py) and choose `_write` in **Outline** to jump to the draft-saving code. This capture uses Pygments for Python highlighting. **Source** shows plain text for code files. You can change the highlighter and colour scheme in **Settings → Code**.

![Python syntax highlighting in scratchpad.py, with line numbers and a sidebar of functions and methods](resources/documentation/screenshots/python.png)

<details>
<summary><strong>Edit Inline</strong> · See the same Python file in the editor</summary>

The editor replaces the outline with **Cancel**, **Save As…** and **Save** controls. Use **Save As…** for a separate copy or **Ctrl+S** to update the original.

![Quick View inline editor with the Python source and save controls](resources/documentation/screenshots/inline.png)

</details>

<a name="requirements"></a>
<a name="install"></a>

## <img src="resources/icons/peek/integrations.png" width="32" align="middle" alt=""> Install

Quick View runs on **Linux with Wayland or X11**. The `v0.1.0-rc.1` pre-release is **not published yet**. Install from source now or review the planned [x86_64 packages](#release-packages).

### Install from source

You need Git, working **bubblewrap** (`bwrap`) and **Python 3.10+** with `venv` and `pip`. Run these commands as your desktop user. If you already have a checkout, start at `./install.sh` in that folder.

```bash
git clone https://github.com/deathrashed/QuickView.git
cd QuickView
./install.sh
./bin/quickview docs/guides/plugins.md
```

The last command opens the Markdown guide shown above. If setup opens first, finish it and run the last command again. To run setup again, use `./bin/quickview --setup`.

Keep this folder in place. The installer links `~/.local/bin/quickview` to it and sets up a per-user background service through systemd or XDG autostart. It reuses system PySide6 6.4+ when available and can download a private copy into `.venv`. Use `./install.sh --pip-qt` if your distribution’s Qt installation is incomplete.

<details>
<summary>Remove Quick View or Undo a Shortcut</summary>

To undo one integration, deselect its file manager in **Settings → File Managers** and choose **Apply**. Keep `~/.config/quickview/integrations.json` until you restore your original settings.

Run `./uninstall.sh` from the checkout to restore managed integrations and remove the launcher and service. Use `./uninstall.sh --purge` to remove your Quick View settings and virtual environment too. Both options keep your scratchpad draft.

</details>

### Release packages

> [!NOTE]
> `v0.1.0-rc.1` is a local candidate, not yet published. Until the files appear on [GitHub Releases](https://github.com/deathrashed/QuickView/releases), [install from source](#install-from-source).

**Quick install · Fedora, Debian, Ubuntu and Arch Linux (x86_64)**

In an empty directory, download the installer and read it before running it:

```bash
curl -fL -o install-quickview.sh https://github.com/deathrashed/QuickView/releases/download/v0.1.0-rc.1/install-quickview.sh &&
  less install-quickview.sh
```

Press `q` to exit `less`. If you trust the script, run it as your desktop user. It selects the native package for your distribution, checks its SHA-256 checksum and calls your package manager with `sudo`.

```bash
bash install-quickview.sh
```

**Manual install · choose one package (x86_64)**

Download `SHA256SUMS` and one package from the same release into an empty directory. For example, on Fedora you should have:

```text
quickview-download/
├── SHA256SUMS
└── quickview.rpm
```

Open a terminal in that directory and check the download:

```bash
sha256sum --check --ignore-missing SHA256SUMS
```

Continue only if **your package** shows `OK`. This checks for a damaged download, not who published it.

| Platform | Download | Install or run |
| --- | --- | --- |
| Fedora | `quickview.rpm` | `sudo dnf install ./quickview.rpm` |
| Debian or Ubuntu | `quickview.deb` | `sudo apt install ./quickview.deb` |
| Arch Linux | `quickview.pkg.tar.zst` | `sudo pacman -U ./quickview.pkg.tar.zst` |
| Flatpak | `quickview.flatpak` | `flatpak install --user --bundle ./quickview.flatpak` |
| AppImage | `QuickView-x86_64.AppImage` | `chmod +x QuickView-x86_64.AppImage && ./QuickView-x86_64.AppImage SHA256SUMS` |

**Native packages** need Python 3.10+, PySide6 6.4+ and Bubblewrap from your distribution. If your package manager can’t resolve them, use the [source installer](#install-from-source). After installation, run `quickview --setup` to choose your [file manager and shortcut](#file-managers-and-shortcuts). Use your package manager to remove `quickview`.

**AppImage** bundles Python and Qt but needs working `bwrap` on the host. The example above previews the checksum file.

**Flatpak is experimental.** It uses `org.freedesktop.Platform//25.08` and has been tested with plain text inside the sandbox. Formats that need a separate Bubblewrap worker may be unavailable. To open a text file through the desktop document portal, replace the path below with your own:

```bash
flatpak run --user --file-forwarding org.quickview.QuickView//v0.1.0-rc.1 @@ "$HOME/example.txt" @@
```

For host file-manager shortcuts, use a native package or install from source.

<a name="file-managers-and-shortcuts"></a>

## <img src="resources/icons/peek/file-managers.png" width="32" align="middle" alt=""> File Managers and Shortcuts

1. In setup, select the file managers you use. Choose **Space**, **Ctrl+Shift+Space** or **Menu Only**. Space replaces Dolphin’s selection mode shortcut and stays local to the file manager.
2. For Dolphin, enable **Follow Dolphin** if you want the highlighted file and preview to move together. On **Ready**, tick **Test Dolphin Shortcut** and select **Finish**.
3. Press your shortcut on the selected sample in the new Dolphin window. For other file managers, reopen the file manager and try the action below on a local file.

| File Manager | Shortcut | Menu Action |
| --- | --- | --- |
| Dolphin | Space or Ctrl+Shift+Space | Quick View |
| Nautilus (GNOME Files) | Native Space¹ | Scripts → Quick Look |
| Nemo | Native Space¹ | Quick Look |
| Thunar | Space or Ctrl+Shift+Space | Quick Look |
| PCManFM and PCManFM-Qt | Menu only | Quick Look where custom actions are enabled |
| Caja | Menu only | Scripts → Quick Look |
| COSMIC Files | Keeps its own Space behaviour | Open With → Quick View for one file in a supported format |
| Pantheon Files | Menu only | Quick Look via Contractor² |

¹ Native Space needs QtDBus, a running Quick View service and a single local file. Select **Space** during setup. Use the **Quick Look** menu action to compare two files or when Sushi or Nemo Preview owns the preview service.

² Pantheon Files 7.3.3 worked with Contractor 0.3.5 in testing. It looks for `org.elementary.Contractor`, but Contractor 9.0.0 registers `io.elementary.Contractor`, so **Quick Look** is missing with that pairing.

**COSMIC Files 1.12** worked with **Open With** on COSMIC. In isolated GNOME 51 and Cinnamon 6.8 Wayland tests, the menu closed before we could select Quick View. If that happens, run `~/.local/bin/quickview "/path/to/file"` or use another file manager.

**Follow Dolphin** tracks one item in the same local folder. Up and Down move by row in Icons view. Quick View scrolls the selected item into view when Dolphin exposes that control. Following needs PyGObject and AT-SPI. **Enable Desktop Accessibility** also lets other local accessibility clients inspect windows. Turning off following leaves that desktop setting unchanged.

> [!TIP]
> If Space stops responding, right-click the file, dismiss the menu with Esc and retry. In **Settings → Shortcuts**, use **Test Shortcut** to try the saved key or **Repair** to check the action in open windows. Choose **Apply** to restore missing actions. [Older Dolphin versions](docs/architecture/rendering.md#dolphin-shortcuts) may need a new window.

<a name="what-it-previews"></a>
<a name="features"></a>

## <img src="resources/icons/peek/images.png" width="32" align="middle" alt=""> Previews

Use **Ctrl+F** on this page to find an extension such as `.iso`, `.md` or `.xlsx`. In Quick View, use the buttons above the preview to switch views. **Ctrl+U** switches between the preview and its source where available.

[Folders and archives](#folders-archives) · [Code and notes](#code-notes) · [Data](#data-files) · [Documents and books](#documents-books) · [Mail and contacts](#mail-contacts) · [Images and fonts](#images-fonts) · [Creative projects](#creative-projects) · [Video and music](#video-music) · [Compare files](#compare-files)

Quick View checks the file type as well as the extension. The tables show the views available with the relevant **Settings → Engines** options enabled. Image and media support also depends on installed Qt plugins and codecs. If a view is missing, check **… → Preview Details** and [scan for optional renderers](#optional-renderers).

<a name="folders-archives"></a>

### <img src="resources/icons/peek/folders.png" width="28" align="middle" alt=""> Folders, archives and disk images

Use **Tree** to follow a directory down through its subfolders. To find what takes up the most space, switch to **Treemap** and double-click a tile. Pause over a file for half a second to preview it without changing the selection.

![A project folder in Tree view with its file types, largest files, newest files and Repository action](resources/documentation/screenshots/folder-tree.png)

| Select | Views | What you can do |
| --- | --- | --- |
| Folder | Grid, List, Tree, Treemap | Double-click a treemap tile to open it. Check the eight file extensions using the most space across subfolders. Browse thumbnails, sort, search, copy a listing, find duplicates by SHA-256 or make a ZIP. Folder tools include hidden files and skip symlinks. |
| Git project | Repository | Review changes against HEAD, blame, history, branches, tags, tracked languages, dependencies and the plain-text README. Detailed views need Git and a local `.git` directory. |
| `.zip` `.rar` `.7z` `.tar` `.tgz` `.tbz` `.tbz2` `.txz` | Tree, Flat List | Check the expansion ratio, the five largest listed files and unusual expansion warnings. Search entries, compare packed and expanded sizes, extract selected files or test an archive with 7z. ZIP and TAR have built-in readers. |
| `.gz` `.bz2` `.xz` | Tree, Flat List | Browse a compressed TAR or preview the single compressed file. |
| `.jar` `.war` `.apk` `.aab` `.ipa` | Tree, Flat List | Inspect the ZIP contents and open individual resources. |
| `.iso` `.dmg` `.img` `.vhd` `.vhdx` `.vdi` `.vmdk` `.qcow2` | Tree, Flat List | Browse contents without mounting the image when an installed archive tool can read it. |
| `.deb` `.rpm` `.AppImage` `.flatpak` `.flatpakref` `.flatpakrepo` | Package details or contents | Inspect package information without installing it. Type 2 AppImage contents require `unsquashfs`. |
| `.app` directory | Folder views, Bundle Info | Inspect an Apple bundle and its properties. |

In an archive, **Enter** previews one file using a private temporary copy. **Backspace** returns to the listing. **Flat List** brings files from every folder into one searchable list.

| `quickview-icons.zip` | Kaisen Linux `.iso` |
| --- | --- |
| ![Expanded icon folders with app.png selected and compression savings by file](resources/documentation/screenshots/archive-icons.png) | ![Kaisen Linux boot, EFI and installer directories listed by 7z in Quick View](resources/documentation/screenshots/disk-image.png) |

<a name="code-notes"></a>

### <img src="resources/icons/peek/code.png" width="28" align="middle" alt=""> Code, notes and web pages

| Files | Views | What you can do |
| --- | --- | --- |
| Markdown `.md` `.markdown` `.mdown` `.mkd` `.mkdn` | Formatted, Source, Outline, Graph | Read tables, alerts, tasks, local images and highlighted code. **Rich Notes** adds properties, tags, footnotes, callouts, wikilinks, heading navigation and a link graph. |
| `.canvas` · `.mermaid` `.mmd` | Canvas or formatted diagram, Source | Explore an Obsidian canvas or read a Mermaid diagram. Optional local renderers handle Mermaid and KaTeX math. |
| `.html` `.htm` | Rendered, Source | Inspect a local page with JavaScript disabled and network requests blocked. Strict sandbox mode shows text. |
| Scripts and programs, including `.sh` `.bash` `.zsh` `.fish` `.py` `.js` `.jsx` `.ts` `.tsx` `.rs` `.go` `.java` `.kt` `.c` `.cpp` `.cs` `.rb` `.php` `.lua` `.sql` | Formatted, Source, Structure, Changes where available | Jump to a symbol, fold a block, inspect imports and tasks, or use **Minimap** to jump through a long file. **Format Code** supports Python, JavaScript and SQL with the corresponding formatter. |
| `.textbundle` folders and `.textpack` archives | Preview, Source | Read the bundled Markdown note, including lists, tables and code. Images and linked resources stay unloaded. |
| `.rst` and `.tex` | Preview, Source | Docutils formats reStructuredText with file inclusion and raw directives disabled. pylatexenc converts LaTeX headings, prose and math symbols into a reading view without running TeX. |
| `.crash` and `.ips` | Details, Source | Inspect Apple crash reports for the process, exception, termination reason and available frames from the crashed thread. |
| `.diff` and `.patch` | Changes, Source | Compare unified patches side by side with line numbers and coloured deletions and additions. The first 1,000 rows are shown, up to 1,000 characters per side. |
| Text and configuration, including `.txt` `.log` `.ini` `.cfg` `.conf` `.toml` `.xml` `.css` `.env` `.desktop` `.service` | Plain text or highlighted code | Search and copy text. The default read limit is 1 MiB and the highlighting limit is 256 KiB. |

The note, document, crash and patch readers accept up to 2 MiB of text. Their Source tabs show up to 240,000 characters. Use **Ctrl+U** to switch views.

Quick View also recognises the following extensions as text. Syntax colours, folding and symbol navigation depend on the language and installed tools.

| Source or configuration | Extensions |
| --- | --- |
| C, C++, Objective-C and Swift | `.cc` `.cxx` `.h` `.hh` `.hpp` `.m` `.mm` `.swift` |
| Scripts and language tools | `.command` `.ksh` `.pyi` `.pyw` `.pl` `.r` `.rake` `.gemspec` `.kts` |
| Web development | `.mjs` `.cjs` `.cts` `.scss` `.sass` `.less` |
| Builds and project settings | `.mk` `.make` `.cmake` `.dockerfile` `.editorconfig` `.gitignore` `.gitattributes` `.profile` `.properties` `.xcconfig` |
| Bibliographies and translations | `.bib` `.strings` |

**Local Links** is off by default. Enable it for backlinks and Obsidian embeds in the same folder. Quick View skips hidden files, subfolders and symlinks during that lookup.

<details>
<summary><strong>Bash with Shiki</strong> · Jump to a function from the outline</summary>

The outline beside `system_cleanup.sh` lists ten symbols. Select a function to read its implementation without running the script. Pygments is the default highlighter. Choose Shiki or a VS Code theme under **Settings → Code**.

![Shiki highlighting a Bash script with line numbers, a green text banner and a clickable function outline](resources/documentation/screenshots/bash-shiki.png)

</details>

<a name="data-files"></a>

### Tables, databases and structured data

| Files | Views | What you can inspect |
| --- | --- | --- |
| `.geojson` | Map, Tree, Source | Explore named points, lines, polygon outlines, multi-geometries and collections offline. Elevation data enables a linked route marker and profile. |
| `.har` | Waterfall, Tree, Source | Compare start times, durations, methods and status codes for up to 1,000 requests. The waterfall omits credentials and query strings. The tree and source can still contain sensitive data. |
| `.jsonl` `.ndjson` `.json5` `.jsonc` | Tree, Source | Browse newline-delimited records or JSON with comments and trailing commas. The json5 reader also accepts unquoted keys and single quotes. |
| `.json` `.topojson` `.webmanifest` `.xcstrings` | Tree, Source | Expand typed values, copy a field path or locate a JSON syntax error. |
| `.yaml` `.yml` | Text, Compose service summary for matching filenames | Inspect services in `compose.yaml` or `docker-compose.yml`. Validate, format, minify or convert JSON and YAML up to 4 MiB in UTF-8. YAML aliases are unsupported. |
| `.csv` `.tsv` `.tab` `.psv` | Table, Source | Filter rows, inspect a column’s type, range, frequent values and histogram, copy visible values or export the full table as JSON. |
| SQLite `.db` `.db3` `.sqlite` `.sqlite3` | Data, Schema | Browse columns, indexes and foreign keys in a read-only snapshot up to 64 MiB. The sample covers up to 200 tables, 100 rows and 40 columns per table. Changes still in a separate write-ahead log can be missing. |
| `.parquet` | Data, Schema | Inspect column types and sample up to 100 rows with DuckDB. |
| `.ipynb` | Notebook | Read headings, code cells and saved text without running cells or loading embedded content. |
| `.gpx` `.kml` `.kmz` `.tcx` | Preview, Details, Source | Zoom into an offline route drawing with waypoint labels. Drag the elevation slider to follow the route and read altitude and distance. Green marks starts and waypoints, pink marks ends. Check distance, point count and altitude range. Routes with complete altitude data show elevation against distance, ascent and descent. Up to 100,000 points and 8 MiB of UTF-8 XML. KMZ reads `doc.kml` or the first KML file. |
| `.plist` `.entitlements` `.stringsdict` | Formatted, Source | Browse a property tree and inspect the underlying text or binary bytes. |
| `.npy` `.npz` | Formatted, Source | Check shape, data type and storage order. Sample up to 32 numeric values per array without executing object data. |
| `.gguf` `.safetensors` | Formatted, Source | Inspect GGUF v2/v3 counts and leading scalar metadata or the Safetensors JSON header. Binary source shows up to 4 KiB in hex. |

<a name="documents-books"></a>

### <img src="resources/icons/peek/documents.png" width="28" align="middle" alt=""> Documents, spreadsheets and books

| Files | Views | What you can do |
| --- | --- | --- |
| `.pdf` and PDF-compatible `.ai` | Pages, Grid, Text, Details, OCR | Search pages, follow bookmarks, inspect fonts, annotations and attachment names, or export a page as PNG. Poppler extracts text and images. With `pdftoppm` and Tesseract, **Read Page** recognises English text in a scan. Signature fields are unverified. |
| `.docx` `.docm` `.dotx` `.odt` `.doc` `.rtf` | Pages, Outline, Text | Navigate headings or read extracted text. WordCraft and LibreOffice provide page layout. Legacy DOC and RTF need a compatible reader and offer Outline and Text with WordCraft. |
| `.xlsx` `.xlsm` `.ods` `.xls` `.xlsb` | Table, Formatted, Formulas, Charts | Switch sheets using the tabs. Formulas and Charts apply to XLSX and XLSM, plus XLS and XLSB with GridCraft. Layout depends on the reader. |
| `.pptx` `.ppsx` `.ppt` `.pps` `.pot` `.odp` `.deckcraft` | Slides, Grid, Notes | Browse slide thumbnails or read a slide at full size. DeckCraft adds speaker notes. LibreOffice handles ODP layout. Some files provide only a thumbnail or text. |
| `.epub` | Book pages, chapter sidebar | Jump to a chapter, search the book or change the reading theme. |
| `.fb2` `.mobi` `.azw` `.azw3` `.cbz` `.cbr` `.xps` `.oxps` `.djvu` `.djv` | Book or comic preview, text and details as available | Enable **Additional Formats**. Calibre helps with some unencrypted books. DjVu needs `ddjvu`. |
| `.ps` `.eps` | First page | Render a PostScript or EPS page with Ghostscript. |

Quick View renders up to 50 PDF or Office pages by default. PDF inspection and OCR accept files up to 60 MiB. PdfCraft can merge, split, rotate, optimise or run OCR on PDFs. The Tesseract fallback makes a searchable image copy of up to 20 pages.

<a name="mail-contacts"></a>

### Mail, calendars and contacts

| Files | Views | What you can do |
| --- | --- | --- |
| `.eml` `.mbox` | Message, Headers, Attachments | Read messages, check headers and save an individual attachment. |
| `.ics` | Event, Source | Read calendar entries alongside their original fields. |
| `.vcf` `.vcard` | Contact, Source | Inspect contact details and the original vCard. |

These local readers require **Enhanced Previews** and handle up to 50 entries in a file up to 16 MiB. MailCraft can open the files separately.

<a name="images-fonts"></a>

### <img src="resources/icons/peek/images.png" width="28" align="middle" alt=""> Images, colours and fonts

| Files | Views | What you can do |
| --- | --- | --- |
| `.png` `.jpg` `.jpeg` `.webp` `.bmp` `.tif` `.tiff` `.qoi` and other Qt image types | Image, Histogram, EXIF, Channels | Zoom, sample pixels, copy a palette colour, check exposure and inspect alpha. **Photography** adds channels and ExifTool camera details. QOI requires a compatible plugin. |
| Animated `.gif` | Inline animation | Watch the animation in the preview window. |
| `.svg` | Image, Source | Inspect XML, copy the SVG, export PNG or optimise files up to 4 MiB. |
| `.psd` `.psb` `.kra` `.ora` | Composite image | View the flattened artwork stored in the file. PhotoCraft can also inspect supported layers. |
| `.sketch` `.procreate` `.dwf` `.dwfx` | Embedded preview, Package Details, Browse Archive | Inspect the thumbnail and package contents. When present, Quick View lists Sketch pages and layer counts, Procreate layer records with opacity data, and DWF or DWFx sheets. |
| `.dwg` | Embedded preview | Inspect the saved thumbnail when available. |
| RAW `.arw` `.cr2` `.cr3` `.dng` `.nef` `.nrw` `.orf` `.pef` `.raf` `.raw` `.rw2` `.srw` `.x3f` | LightCraft rendering, Embedded, EXIF where available | Compare the developed photo with its embedded preview. Sigma X3F can also use its embedded JPEG. |
| `.gpl` `.pal` `.ggr` | Palette or gradient | Inspect GIMP and JASC colours or a GIMP gradient. |
| `.ttf` `.otf` `.ttc` `.otc` `.woff` `.woff2` | Font sample and characters | Type sample text, choose a face, copy its family name or confirm installation. Qt determines which fonts load. FontTools adds glyph counts, kerning and variable axes. Choose an axis, change its value and press **Apply**. Fontconfig reports language coverage for the first face. |

**Filmstrip** shows up to 25 nearby images. Change the preview background to check transparency, or rotate, flip, resize, convert or remove metadata on a copy.

<a name="creative-projects"></a>

### Design, engineering and creative projects

| Files | Preview | What you can inspect |
| --- | --- | --- |
| `.gv` `.dot` `.puml` `.plantuml` | Graphviz or PlantUML diagram | Follow relationships. A simplified diagram can stand in when PlantUML is unavailable. |
| `.blend` `.blend1` `.fcstd` `.xcf` `.kdenlive` | Preview and project details | Check the available thumbnail and metadata for Blender, FreeCAD, GIMP or Kdenlive. |
| `.kicad_pcb` `.kicad_sch` `.drawio` `.dio` | Diagram and details | Inspect a board, schematic or drawing with the project reader. |
| `.obj` `.stl` `.glb` `.gltf` `.fbx` `.3mf` | Rotatable model | Drag to rotate, scroll to zoom and toggle lighting. Assimp supplies the last four formats and diffuse material colours when available. Use self-contained files. The viewer shows up to 4,000 triangles without texture maps. |
| `.musicxml` `.mxl` `.mscx` `.mscz` | Score thumbnail or pitches | Inspect MusicXML and MuseScore pitches by measure. |
| `.aup` `.aup3` | Track regions or levels | AUP shows regions. AUP3 up to 128 MiB shows levels in stored block order, which can differ from the edited timeline. |

Check **Settings** for available preview engines. The source installer adds the optional Python readers. Install the Assimp command-line tools and Fontconfig through your distribution for model imports and font languages.

**Optional ArtCraft readers** can add Preview, Layers, Channels, Assets, Artboards and Properties when the project supplies them. These extensions need a compatible command-line reader for project inspection.

| Reader | Project files |
| --- | --- |
| DesignCraft · FigCraft | `.designcraft` `.idml` · `.figcraft` `.fig` `.sketch` `.jam` `.penpot` `.xd` |
| PhotoCraft · VectorCraft | `.pcraft` `.pdn` `.psd` `.psb` `.ora` `.kra` · `.vectorcraft` `.drawcraft` `.vctemplate` `.ait` `.afdesign` `.afpub` `.ai` `.eps` `.svg` `.svgz` |
| AniCraft · FilmCraft · EffectCraft | `.anicraft` `.fla` `.xfl` · `.fcproj` · `.ecproj` |
| CADCraft · SolidCraft | `.dxf` `.dwg` `.dwt` · `.sc` `.solidcraft` `.scprt` `.scasm` `.scdwg` `.scdwgt` `.step` `.stp` `.iges` `.igs` `.3mf` |
| MaterialCraft · TextureCraft | `.mcraft` `.sbs` `.mcmat` · `.tcraft` `.glb` `.gltf` `.fbx` `.dae` `.usd` `.usdc` `.usda` `.usdz` `.abc` `.obj` `.ply` `.stl` |
| SoundCraft | `.scraft` session details |

Project inputs and individual ArtCraft exports are limited to 60 MiB. Linked media outside the selected file is unavailable, so FilmCraft may show placeholders or decline an export. Quick View skips EffectCraft projects containing expressions.

<a name="video-music"></a>

### <img src="resources/icons/peek/media.png" width="28" align="middle" alt=""> Video and music

| Files | Views | What you can do |
| --- | --- | --- |
| Video including `.mp4` `.mov` `.mkv` `.mk3d` `.webm` `.avi` `.m4v` | Play, Streams, Storyboard, Transcript | Hover over the timeline for a frame, select audio or subtitles, jump to a chapter, step through frames or inspect HDR details. Transcript uses available text subtitles. |
| Audio including `.flac` `.mp3` `.wav` `.ogg` `.oga` `.opus` `.aac` `.aiff` `.m4a` `.mka` | Play, Streams, Spectrogram, Lyrics | Seek on the waveform, inspect tags and artwork or follow timed lyrics from tags or a matching `.lrc` file. |
| Subtitles `.srt` `.vtt` `.ass` `.ssa` | Formatted, Source | Scrub the timeline to select a cue or click a row to jump to its start. Inspect start times, end times and dialogue for up to 5,000 cues. |

Loop playback, adjust speed or mute the player. FFmpeg adds conversions, tag editing, artwork export, audio extraction, frame capture and 1–15 second GIFs. Storyboard and Spectrogram cover the first ten minutes. Loudness, bitrate and scene analysis sample up to two minutes.

In **Play**, the sidebar shows the codec, resolution and frame rate alongside the video. Use **Storyboard** to jump to a scene or **Save Frame** to keep a still.

![Death live in Eindhoven in Quick View with H.264 stream details, playback controls and frame export actions](resources/documentation/screenshots/concert.png)

For music, drag along the waveform to seek. Quick View shows embedded artwork and tags alongside the audio format, channel count and sample rate.

![Forced Neglect’s Flesh Made Steel playing from a FLAC file with album art, waveform and track metadata](resources/documentation/screenshots/flac.png)

### Inside other files

<details>
<summary><img src="resources/icons/peek/images.png" width="24" align="middle" alt=""> <strong>SVG</strong> · Image and highlighted XML</summary>

The [banner at the top of this page](resources/documentation/illustrations/hero.svg) is itself an SVG. **Image** shows the artwork and its palette. **Ctrl+U** reveals the XML and animation rules.

| Image | Source |
| --- | --- |
| ![SVG banner preview with dimensions, zoom and colour palette](resources/documentation/screenshots/hero-image.png) | ![Highlighted XML and CSS keyframes in hero.svg](resources/documentation/screenshots/hero-source.png) |

</details>

<details>
<summary><img src="resources/icons/peek/folders.png" width="24" align="middle" alt=""> <strong>JSON and ZIP</strong> · Inspect a manifest or browse a source archive</summary>

Expand `KPlugin` in the [Plasma widget manifest](resources/plasma/metadata.json) to inspect its fields. In the ZIP of this repository, **Tree** preserves folders and **Flat List** puts all files in one list. Press **Enter** on a file to preview it and **Backspace** to return.

| Plasma metadata | QuickView source archive |
| --- | --- |
| ![Expanded KPlugin object with typed JSON values](resources/documentation/screenshots/json.png) | ![QuickView.zip showing packed sizes and a breakdown by file type](resources/documentation/screenshots/archive.png) |

</details>

<details>
<summary><img src="resources/icons/peek/media.png" width="24" align="middle" alt=""> <strong>Audio</strong> · From track details to a spectrogram</summary>

Both views show `complete.oga` from the freedesktop sound theme. **Play** shows the Vorbis stream details. **Spectrogram** uses FFmpeg to show how the frequencies change over time.

| Play | Spectrogram |
| --- | --- |
| ![Playback controls and stereo Vorbis metadata for complete.oga](resources/documentation/screenshots/audio.png) | ![Spectrogram of the same notification sound with time and frequency axes](resources/documentation/screenshots/spectrum.png) |

</details>

<details>
<summary><img src="resources/icons/peek/documents.png" width="24" align="middle" alt=""> <strong>PDF</strong> · Read a manual without opening a separate reader</summary>

Here’s the installed `pigz` manual in **Pages**. Switch to **Grid** to browse thumbnails or use **Ctrl+F** to find text.

![The first of three pages in the pigz PDF manual with page and text controls](resources/documentation/screenshots/pdf.png)

</details>

### Certificates and other files

For X.509 certificates (`.crt`, `.cer`, `.der`, `.pem`), check the issuer and expiry date. For files without a dedicated preview, Quick View shows the icon, type, size, modification date and permissions. You can calculate a SHA-256 checksum or inspect ELF dependencies with `readelf`.

<a name="compare-files"></a>

### <img src="resources/icons/peek/focus.png" width="28" align="middle" alt=""> Compare two selections

Enable **Compare Selections** under **Settings → Engines**, select two compatible items together and open Quick View. Choose **Single** to inspect one item on its own.

| Selection | How to compare |
| --- | --- |
| Images | Use **Split** for a side-by-side view, drag the **Slider**, blend the images with **Overlay** or isolate changed pixels with **Difference**. |
| Text or JSON | Read aligned changes side by side. |
| PDFs | Compare corresponding pages. |
| Audio or video | Compare waveforms or inspect corresponding video frames. |
| Folders | Compare up to 2,000 entries and 64 MiB per side. **Unchecked** means Quick View couldn’t finish comparing that file. |

### <img src="resources/icons/peek/actions.png" width="28" align="middle" alt=""> File actions and editing

Look below the path for up to six file actions. **More Actions** and the **…** menu show further options. [Preview tools](docs/guides/previews.md#preview-tools) explains the limits for each action. Quick View asks for a new filename when exporting a transformed copy.

Right-click the preview for actions, or right-click a file in a folder to act on that item. The pin beside **Close** keeps the window open when you switch apps. **New Window** opens a pinned copy you can keep beside another preview. **Presentation** hides the controls while you browse. Press **Esc** to bring them back.

Choose **Edit Inline** to change the source of a [supported text file](docs/guides/previews.md#inline-editing). Syntax colours update as you type. **Save** updates the original. **Save As…** opens a new copy in the folder you choose. **Esc** asks what to do with unsaved changes.

<a name="keys-while-the-preview-is-open"></a>

<details>
<summary>Keyboard Shortcuts</summary>

| Key | Action |
| --- | --- |
| Space, Esc or Q | Close the preview |
| ← / → | Browse the selection or neighbouring files |
| Enter | Open the file, or preview a selected entry in a folder or archive |
| Backspace | Return to the previous listing |
| Ctrl+U | Switch between formatted and source views where available |
| Ctrl+F | Find text or entries in supported views |
| Menu | Show file actions |
| Ctrl+S | Save while editing |
| Ctrl+Shift+S | Save As while editing |
| Ctrl+Shift+P | Pin the window |
| F11 | Toggle fullscreen |
| Ctrl+Q | Quit the background service |

</details>

<a name="setup-and-preferences"></a>
<a name="panel-theme"></a>
<a name="settings"></a>

## <img src="resources/icons/peek/appearance.png" width="32" align="middle" alt=""> Settings

Open **Quick View Settings** from the application menu or run `quickview --settings`. Press **Ctrl+F**, type a page, field or choice and press **Enter** to jump to it. Choose **Apply** and reopen the preview.

![Quick View General settings showing window behaviour, Follow Dolphin, privacy controls and Test Preview](resources/documentation/screenshots/settings-general.png)

### <img src="resources/icons/peek/actions.png" width="28" align="middle" alt=""> Scratchpad and clipboard

Right-click the tray owl to **Preview Clipboard** (text, images or local files) or open **Scratchpad**. Under **Show In**, choose **Dock and Tray**, **Tray Only** (requires KWin scripting) or **Dock Only**. To bring the tray icon back, open **Settings → General → Show In**.

Choose **Preview** in Scratchpad to use the standard text tools, then **Edit Inline** to keep writing. Clipboard text and images use the same tools as `.txt` and `.png` files. Saving edited clipboard text prompts for a new file and leaves the clipboard unchanged. Quick View removes the temporary snapshot when its last window closes unless you copied its path or file, or handed it to another app. Copied local files open directly, so saving edits to those files changes the originals.

Press **Ctrl+N** in a preview or run `quickview --scratchpad` to resume your note. Quick View automatically saves one draft in `$XDG_DATA_HOME/quickview/scratchpad.txt` (normally `~/.local/share/quickview/scratchpad.txt`). **Ctrl+Shift+S** saves a separate copy. To open the scratchpad from anywhere, add **Quick View Scratchpad** in **KDE System Settings → Shortcuts** and assign a key.

![Scratchpad with a saved list of review notes and the Preview, Close, Save As and Save controls](resources/documentation/screenshots/scratchpad-review.png)

<details>
<summary>Keep a separate copy of your draft</summary>

This is the text of the [architecture glossary](docs/architecture/glossary.md) pasted into Scratchpad, not an edit to the Markdown file. If another app changes the draft on disk, use **Save As…** to preserve your edits under a new name before reloading.

![Scratchpad showing the QuickView glossary and Draft saved status](resources/documentation/screenshots/scratchpad.png)

</details>

For the optional Plasma 6 widget, run `kpackagetool6 -t Plasma/Applet -i "$PWD/resources/plasma"` from this checkout, then choose **Add Widgets → Quick View** on your panel. Keep the Quick View service running. To update the widget use `-u` instead of `-i`; to remove it run `kpackagetool6 -t Plasma/Applet -r org.quickview.panel`.

The popup shares your draft with Scratchpad. Formatting buttons insert plain-text markup. Click the eye in the header to switch between your note and the shortcuts for Scratchpad, Preview Clipboard and Settings. Choose **Float in a window** to move or resize either view. Close the floating window to return the widget to the panel.

- **General** controls **Follow Dolphin** and **Close When Inactive**. **Pin Window** keeps a preview open when you switch apps.
- **Live Reload** watches files for changes. Enable **Preview History** under **General** for **Recent Previews**, or use **Privacy Mode** to stop history, preview logging and caching.
- **Appearance** starts with **Quick View · Dark**. Choose **Follow System** for your desktop colours. Quick View uses your desktop icon theme by default. Papirus is optional.
- **Actions** lets you reorder or hide sidebar buttons.
- **Diagnostics → Test Preview** opens local samples. For a particular file, open **… → Preview Details** to see which reader supplied the preview when available.

<details>
<summary>Find Shiki in Settings</summary>

![Quick View Settings with matches for Shiki in the Code section](resources/documentation/screenshots/search.png)

</details>

<a name="preview-engines"></a>
<a name="preview-tools"></a>
<a name="syntax-highlighting"></a>
<a name="optional-shiki"></a>
<a name="optional-renderers"></a>

## <img src="resources/icons/peek/renderers.png" width="32" align="middle" alt=""> Optional Renderers

Start with **Settings → Engines → Scan Again**. In **Renderers**, choose a reader for a format and try **Test Renderer** before applying it.

For a custom file extension, a [preview plugin](docs/guides/plugins.md) can select an existing reader.

| For | Add |
| --- | --- |
| Office layout | WordCraft, GridCraft, DeckCraft or a system LibreOffice installation. Built-in readers cover common modern files. For older files, catdoc, catppt and xls2csv recover text or cells. |
| Photos and creative projects | ExifTool for camera data, LightCraft for RAW and [compatible ArtCraft tools](docs/guides/previews.md#optional-renderers) for supported project formats |
| Sound and video | Qt Multimedia with PipeWire or PulseAudio for playback. FFmpeg and ffprobe add analysis, waveform seeking and exports. |
| PDFs and scans | Qt PDF for pages, Poppler for text and images, Tesseract for OCR |
| Archives | bsdtar, 7z or unrar for additional formats. ZIP and TAR have built-in readers. |
| Source and notes | The installer checks for Pygments and Python-Markdown and tries to install missing packages. Node.js 20+ and npm enable [optional Shiki](docs/guides/previews.md#optional-shiki), KaTeX and Mermaid. |

<a name="what-still-runs-in-the-daemon"></a>
<a name="preview-cache"></a>
<a name="logging--crash-diagnostics"></a>
<a name="sandboxed-rendering"></a>

## <img src="resources/icons/peek/diagnostics.png" width="32" align="middle" alt=""> Sandboxed Rendering

### What happens when you preview a photo?

![Quick View can reuse a cached image or ask an isolated worker to decode it](resources/documentation/illustrations/image-request.svg)

1. **Select a file.** The [launcher](bin/quickview) tries to reach the running viewer over a per-user Unix socket. It uses the [Rust client](src/native/client.rs) when installed or the [Python client](src/qv/ipc/client.py) otherwise. If no viewer answers, it starts one.
2. **Check the cache.** The [window](src/qv/app/window.py) looks for a preview that matches the file and requested size. A hit skips the image decoder.
3. **Decode on a miss.** The [worker pool](src/qv/app/worker_pool.py) passes an open file descriptor to a [preview worker](src/qv/workers/preview.py). Bubblewrap isolates the decoder from the network. The worker sends back pixels for display before the encoded cache copy.
4. **Move to the next photo.** Once the image appears, a complete cache copy can still arrive. It cannot replace the next selection. The [preview lifetime tests](tests/preview/test_preview_lifetime.py) cover late replies and incomplete streams.

**Sandbox limits.** The worker can read application and runtime files, including the checkout. Keep private files outside it. Some views need other access, including HTML rendering, audio playback and optional local note links. See [rendering boundaries and diagnostics](docs/architecture/rendering.md) before previewing sensitive files.

Rendered pages and images can remain in your user cache. Use `quickview --clear-cache` to clear stored previews. See the [settings reference](docs/guides/previews.md#settings) for limits and defaults.

<a name="notes"></a>
<a name="how-it-works"></a>
<a name="tests"></a>
<a name="contributing"></a>
<a name="development"></a>

## <img src="resources/icons/peek/code.png" width="32" align="middle" alt=""> Development

Start with the [contributor guide and source map](CONTRIBUTING.md) to set up `.venv` without installing a desktop service. The [documentation index](docs/README.md) links to the architecture, focused tests and release checklist.

```bash
make verify
```

Run `.venv/bin/python scripts/benchmarks/previews.py --runs 100 --entries 1000` for a short performance check with generated files. The full run defaults to 1,000 text previews and a folder with 100,000 files.

When adding a reader, keep untrusted parsing in a worker. Test malformed input and switching files mid-render. See [Screenshot Capture](docs/runbooks/screenshots.md) to refresh the examples.

<a name="license"></a>

## <img src="resources/icons/peek/documents.png" width="32" align="middle" alt=""> License

<div align="center">

[**𝗚𝗡𝗨 𝗚𝗣𝗟 𝗟𝗜𝗖𝗘𝗡𝗦𝗘**](LICENSE)

<a href="LICENSE"><img src="resources/documentation/badges/gpl.svg" width="180" alt="GNU GPL"></a>

GPL-3.0-or-later · Based on [Mustapha Alioglou’s QuickView](https://github.com/MustaphaAlioglou/QuickView)

</div>
