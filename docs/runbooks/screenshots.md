# Refresh the README screenshots

From a Git checkout with the [contributor environment](../../CONTRIBUTING.md), run:

```bash
.venv/bin/python scripts/docs/capture_readme.py
```

Use the normal Markdown renderer (Qt WebEngine), working Bubblewrap, Pygments, Qt PDF, FFmpeg and ffprobe. The media captures also require `/usr/share/doc/pigz/pigz.pdf` and `/usr/share/sounds/freedesktop/stereo/complete.oga`. If your distribution stores these elsewhere, adjust `pdf` and `audio` in the [capture script](../../scripts/docs/capture_readme.py) to point to those files.

The script captures real Qt widgets offscreen with a temporary home, settings and draft. It opens copies of the README banner, plugin guide, documentation index, Scratchpad source and Plasma manifest. It also creates a ZIP from `git archive HEAD` (committed files only), pastes the project glossary into Scratchpad and searches Settings for Shiki. Audio autoplay is off.

Inspect the [PNGs](../../resources/documentation/screenshots/) before committing. Check for loading messages, personal paths, clipped text and missing syntax colours. Fonts, Qt plugins and icon themes can change the results. The three [animated illustrations](../../resources/documentation/illustrations/) are hand-authored SVGs, not recordings. Edit them directly and keep their reduced-motion states readable. After changing `hero.svg`, refresh its Image and Source captures. The heading icons come from [Peek](../../resources/icons/peek/).

## Earlier Screenshots

The Git checkout keeps earlier captures under `resources/documentation/screenshots/historical/`. They include KDE’s *Next* wallpaper and the Ghostscript manual. Source archives omit these examples.
