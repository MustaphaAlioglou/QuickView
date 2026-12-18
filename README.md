<div align="center">
  <h1 align="center"><img src="resources/documentation/illustrations/hero.svg" width="1040" alt="Quick View for Linux — Press Space to Preview a File"></h1>
  <p align="center"><strong>Select a file in Dolphin, press Space and use the arrow keys to browse.</strong><br>Press Space again or Esc to close the preview.</p>
  <p align="center"><a href="#install">Install</a> · <a href="#file-managers-and-shortcuts">File Managers</a> · <a href="#features">Previews</a> · <a href="#settings">Settings</a> · <a href="docs/guides/previews.md">Format Guide</a></p>
</div>

![Quick View showing Twilight.svg with a zoom slider, image details and file actions](resources/documentation/screenshots/twilight.png)

<details>
<summary>View the Same SVG as Source</summary>

Choose **Source** or press **Ctrl+U** to inspect the XML. Switch back to **Image** to see the result.

![The same Quick View window showing the highlighted XML for Twilight.svg](resources/documentation/screenshots/source.png)

</details>

<a name="requirements"></a>
<a name="install"></a>

## <img src="resources/documentation/icons/download.svg" width="22" alt=""> Install

Quick View runs on **Linux with Wayland or X11**. You need working **bubblewrap** (`bwrap`) and **Python 3.10+** with `venv` and `pip`. Run these commands as your desktop user. If you already have a checkout, start at `./install.sh` in that folder.

```bash
git clone https://github.com/deathrashed/QuickView.git
cd QuickView
./install.sh
./bin/quickview resources/documentation/illustrations/Twilight.svg
```

The last command opens the illustration above. If setup opens first, finish it before trying the sample. To run setup again, use `./bin/quickview --setup`.

Keep this folder in place. The installer links `~/.local/bin/quickview` to it and sets up a per-user background service through systemd or XDG autostart. It reuses system PySide6 6.4+ when available and can download a private copy into `.venv`. Use `./install.sh --pip-qt` if your distribution’s Qt installation is incomplete.

<details>
<summary>Remove Quick View or Undo a Shortcut</summary>

To undo one integration, deselect its file manager in **Settings → File Managers** and choose **Apply**. Keep `~/.config/quickview/integrations.json` until you restore your original settings.

Run `./uninstall.sh` from the checkout to restore managed integrations and remove the launcher and service. Use `./uninstall.sh --purge` to remove your Quick View settings and virtual environment too. Both options keep your scratchpad draft.

</details>

<a name="file-managers-and-shortcuts"></a>

## <img src="resources/documentation/icons/folder.svg" width="22" alt=""> File Managers and Shortcuts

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

## <img src="resources/documentation/icons/preview.svg" width="22" alt=""> Previews

| Select | Try |
| --- | --- |
| A photo or SVG | Zoom, sample a colour, inspect camera data or export a copy. Use **Filmstrip** for nearby images. |
| A track or video | Drag the waveform to seek, hover over the video timeline or inspect **Streams**. The player shows available cover art and the sidebar lists music tags. |
| A PDF, book or Office file | Jump through bookmarks or chapters, read a slide deck or switch sheets in a workbook. |
| A folder or archive | Switch views, search entries and press Enter to preview a member. Backspace returns to the listing. |
| Code, notes or data | Follow a symbol, read formatted Markdown, expand JSON or filter a table. Switch to **Source** to inspect the original text. |
| Two compatible items | Compare text, images, PDF pages, folders or media. Choose **Single** to inspect one item. |

The [format guide](docs/guides/previews.md#what-it-previews) covers additional formats, optional readers and file size limits. Look below the path for file actions. **More Actions** and the **…** menu show further options.

Right-click the preview for actions, or right-click a file in a folder to act on that item. The pin beside **Close** keeps the window open when you switch apps. **New Window** opens a pinned copy you can keep beside another preview. **Presentation** hides the controls while you browse. Press **Esc** to bring them back.

Choose **Edit Inline** to change the source of a [supported text file](docs/guides/previews.md#inline-editing). A purple border marks the editor, and syntax colours update as you type. **Save** updates the original. **Save As…** opens a new copy in the folder you choose. **Esc** asks what to do with unsaved changes.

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

## <img src="resources/documentation/icons/controls.svg" width="22" alt=""> Settings

Open **Quick View Settings** from the application menu or run `quickview --settings`. Press **Ctrl+F**, type a page, field or choice and press **Enter** to jump to it. Choose **Apply** and reopen the preview.

Right-click the tray owl to **Preview Clipboard** (text, images or local files) or open **Scratchpad**. Under **Show In**, choose **Dock and Tray**, **Tray Only** (requires KWin scripting) or **Dock Only**. To bring the tray icon back, open **Settings → General → Show In**.

Choose **Preview** in Scratchpad to use the standard text tools, then **Edit Inline** to keep writing. Clipboard text and images use the same tools as `.txt` and `.png` files. Saving edited clipboard text prompts for a new file and leaves the clipboard unchanged. Quick View removes the temporary snapshot when its last window closes unless you copied its path or file, or handed it to another app. Copied local files open directly, so saving edits to those files changes the originals.

Press **Ctrl+N** in a preview or run `quickview --scratchpad` to resume your note. Quick View automatically saves one draft in `$XDG_DATA_HOME/quickview/scratchpad.txt` (normally `~/.local/share/quickview/scratchpad.txt`). **Ctrl+Shift+S** saves a separate copy. To open the scratchpad from anywhere, add **Quick View Scratchpad** in **KDE System Settings → Shortcuts** and assign a key.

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

## <img src="resources/documentation/icons/tools.svg" width="22" alt=""> Optional Renderers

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

## <img src="resources/documentation/icons/shield.svg" width="22" alt=""> Sandboxed Rendering

Quick View sends decoding jobs to local workers isolated by bubblewrap. Some views need other access, including HTML rendering, audio playback and optional local note links. See [rendering boundaries and diagnostics](docs/architecture/rendering.md) before previewing sensitive files.

Rendered pages and images can remain in your user cache. Use `quickview --clear-cache` to clear stored previews. See the [settings reference](docs/guides/previews.md#settings) for limits and defaults.

<a name="notes"></a>
<a name="how-it-works"></a>
<a name="tests"></a>
<a name="contributing"></a>
<a name="development"></a>

## <img src="resources/documentation/icons/code.svg" width="22" alt=""> Development

Start with the [contributor guide and source map](CONTRIBUTING.md) to set up `.venv` without installing a desktop service. The [documentation index](docs/README.md) links to the architecture, focused tests and release checklist.

```bash
make check
make test
```

Run `.venv/bin/python scripts/benchmarks/previews.py --runs 100 --entries 1000` for a short performance check with generated files. The full run defaults to 1,000 text previews and a folder with 100,000 files.

When adding a reader, keep untrusted parsing in a worker. Test malformed input and switching files mid-render. See [Screenshot Capture](docs/runbooks/screenshots.md) to refresh the examples.

<a name="license"></a>

## <img src="resources/documentation/icons/license.svg" width="22" alt=""> License

<div align="center">

[**𝗚𝗡𝗨 𝗚𝗣𝗟 𝗟𝗜𝗖𝗘𝗡𝗦𝗘**](LICENSE)

<a href="LICENSE"><img src="resources/documentation/badges/gpl.svg" width="180" alt="GNU GPL"></a>

GPL-3.0-or-later · Based on [Mustapha Alioglou’s QuickView](https://github.com/MustaphaAlioglou/QuickView)

</div>
