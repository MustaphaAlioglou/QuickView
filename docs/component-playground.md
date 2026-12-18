# QuickView Component Playground

Run from the checkout using the Python environment that has PySide6 installed.

```sh
python scripts/playground.py
```

For a temporary environment with uv, run `uv run --no-project --with PySide6-Essentials python scripts/playground.py`. No QuickView installation, daemon or sample directory is needed.

## Review a design

1. Select **Quick actions**. Click Volume, then drag the slider. Try Viscosity at 0 and 90. Spring affects overshoot. Duration is in milliseconds.
2. Click **Pin reference** to keep a snapshot in a separate window. Try a new accent, radius or motion setting in the original window. **PNG** saves the current study panel.
3. Use **Ctrl+K** to filter, **Ctrl+R** to replay and **Ctrl+T** to change theme. Reduced motion skips large transitions. Off jumps to the finished state.
4. Use **Save** to export a JSON style. **Reset style** returns to the defaults. **Load** validates and imports a complete style preset. The preset covers appearance and motion, not text, selection or window layout.

## What to try

| Studies | Interaction |
| --- | --- |
| Folder overview, Activity rings | Pick a category or resource. The folder total is simulated. |
| Data explorer, Image channels | Hover across samples, switch between bars and area, isolate colours. |
| Cover flow, Media timeline, Image comparison | Page through sample covers, seek on the waveform and scrub the divider. |
| Quick actions, Liquid menu, Theme & menu | Test the capsule, animated menu and theme transition. |
| Search & filters, Profile switcher | Combine text and pills or review a preset description. |
| Notifications, Permission banner, Loading states | Try success, failure, dismissal and placeholder transitions. Copy name writes a sample filename to the clipboard. |
| Code comparison, Shortcuts | Edit short snippets and press Compare. Editors retain 400 blocks. Try shortcut buttons. |

These are visual prototypes. All datasets and artwork are synthetic. Profiles, permissions and file actions are simulated. No preview workers run, no files are scanned, and no app preferences are changed. The optional paint reading measures one canvas paint, excluding layout and desktop compositing. It is not a frame rate.

## Check rendering

```sh
QT_QPA_PLATFORM=offscreen python scripts/playground.py --check
QT_SCALE_FACTOR=1.5 python scripts/playground.py
```

The first command exercises each study in light and dark with motion disabled. Use the second for manual scale testing. Review keyboard focus, label clipping, contrast and rapid switching on the target desktop before promoting any component to production.
