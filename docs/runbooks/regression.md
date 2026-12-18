# Regression Checks

Follow the [contributor setup](../../CONTRIBUTING.md#set-up-a-checkout), then run commands from the checkout root. The commands below import `tests`, which sets up a temporary home, removes session bus addresses and defaults Qt to offscreen. Installer tests use substitute commands.

## What to Run

Start with the affected group. Run the full suite for changes to shared behaviour, worker formats, settings defaults or any dependency outside these groups. Check each exit code and record skipped cases separately. A skipped integration still needs a run with its dependency present.

**Installation and Shortcuts**  
The installer and uninstaller manage startup entries and call `src/qv/desktop/integrations.py`. Settings uses the same integration state for Setup. Check that upgrading preserves disabled autostart and that uninstalling from another checkout leaves the active shortcut, backup and socket intact. Run Settings too when changing integration state.

```bash
.venv/bin/python -m unittest tests.integration.test_install tests.desktop.test_integrations tests.ipc.test_ipc tests.desktop.test_preview_bus tests.desktop.test_follow
```

**Settings and Setup**  
`src/qv/app/settings.py` uses `src/qv/desktop/settings_ui.py` for both windows. Check keyboard access, focus indicators, action ordering and pending changes. Compare a staged theme with the saved preview. If Apply fails at the accessibility step, verify that the previous preferences, themes, shortcuts and startup state survive, then retry. Include Installation and Shortcuts when changing recovery order.

```bash
.venv/bin/python -m unittest tests.app.test_settings tests.desktop.test_config tests.desktop.test_theme tests.app.test_ui_polish tests.desktop.test_code_themes
```

**Editing and Export**  
`src/qv/preview/inline_edit.py` calls `file_tools.choose_copy`. Image, mail and creative project exports share the copy logic. Check interrupted writes, missing originals and destinations created after the file picker opens. Run the full suite for changes to copy handling.

```bash
.venv/bin/python -m unittest tests.preview.test_file_tools tests.preview.test_inline_edit tests.images.test_image_tools tests.artcraft.test_craft_project_export
```

**Preview Navigation**  
`src/qv/app/window.py` attaches `navigation.FolderPeek` to folder views and uses `src/qv/preview/session.py` to manage preview jobs. Check that keyboard navigation dismisses the hover preview even with a stationary pointer and that late results stay hidden. Run the full suite for changes to request lifetime.

```bash
.venv/bin/python -m unittest tests.preview.test_preview_tools tests.preview.test_preview_session tests.preview.test_preview_lifetime tests.app.test_navigation tests.app.test_runtime_controls
```

**Preview Details**

Reopen the same file while metadata is pending. Late replies and failed searches must leave the current preview intact. Check the reader shown for cached and newly rendered pages after changing preferences, then switch a workbook between Table and Formatted.

```bash
.venv/bin/python -m unittest tests.preview.test_preview_lifetime tests.preview.test_preview_details tests.media.test_av_insights tests.preview.test_special_previews
```

**Full Suite**  
This includes readers, workers, optional renderers, plugins and downstream views. Use the verbose output to identify missing tools.

```bash
.venv/bin/python -m unittest discover -s tests -t . -v
```

## Desktop Checks

Use a separate Wayland login or isolated compositor with its own home and session bus. Offscreen tests cannot verify speech, desktop activation or focus return.

1. Start Orca, open Setup and advance with Enter. Listen for the step number and heading on each page. Cancel before finishing and verify no shortcut was installed.
2. Complete Setup with Dolphin. Select a file, press Space, navigate past the visible rows and press Escape. Confirm the highlighted file stays visible and Dolphin regains focus.
3. Repeat installation with system Qt and with `--pip-qt` in separate disposable checkouts. Check the login launcher, upgrade, normal removal and purge. Only purge the disposable checkout.

## CI Dependencies

CI uses the same pinned dependency list on Python 3.10 and 3.14. Keep the interpreter
and virtual environment inside the checkout so sandboxed workers can reach them.
The desktop installer still supports distribution packages and optional readers.

Edit `requirements/ci.in` to change the tested dependencies. Refresh the pins with
`uv pip compile --upgrade --no-header --no-annotate --universal --python-version 3.10 requirements/ci.in -o requirements/ci.txt`.
Review the version markers and test both Python versions before merging.
Use `uv pip sync` only in a disposable environment because it removes extra packages.
