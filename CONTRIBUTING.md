# Contributing to QuickView

Thanks for helping. Bug reports, format support and documentation fixes are all welcome. Report security problems privately as described in [SECURITY.md](SECURITY.md), not in a public issue.

## Set Up a Checkout

You need Linux, bubblewrap (`bwrap`) and Python 3.10+ with `venv` and `pip`. Rust (`rustc`) is optional and builds the fast launcher client.

```bash
git clone https://github.com/deathrashed/QuickView.git
cd QuickView
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements/ci.txt
```

Use a system Python under `/usr` (CI tests 3.10 and 3.14). Keep `.venv` inside the checkout so workers can read it. This setup runs tests without installing a desktop service. For desktop testing, follow the [install instructions](README.md#install) in a separate checkout.

To work on code highlighting, KaTeX or Mermaid, also install the Node packages with `npm ci` inside `src/shiki/` (Node.js 20+).

## Find Your Way Around

| Path | Contains |
| --- | --- |
| `bin/quickview`, `src/native/`, `src/qv/ipc/` | Launcher, Rust client, Python fallback and socket protocol |
| `src/qv/__main__.py`, `src/qv/app/` | Startup, preview window, navigation and Settings |
| `src/qv/desktop/` | File manager integration, shortcuts, themes and preferences |
| `src/qv/preview/` | Shared views, controls, editing and preview sessions |
| `src/qv/workers/`, `src/qv/rendering/` | Sandboxed jobs, media playback, decoders and standalone render tools |
| `src/qv/documents/`, `src/qv/images/`, `src/qv/media/`, `src/qv/artcraft/` | Format-specific readers and tools |
| `src/shiki/` | Optional Node highlighter |
| `resources/desktop/`, `resources/icons/` | Desktop service menu template and Lucide icons with their licence |
| `resources/documentation/` | README artwork, example SVG and current and historical screenshots |
| `scripts/benchmarks/`, `scripts/docs/` | Preview benchmarks and [screenshot capture](docs/runbooks/screenshots.md) |
| `requirements/` | CI dependency inputs and pinned versions |
| `tests/` | Tests grouped by feature, cross-feature checks in `integration/` and fixtures in `support/` |
| `docs/` | User guides, [rendering boundaries](docs/architecture/rendering.md) and [regression checks](docs/runbooks/regression.md) |

The [glossary](docs/architecture/glossary.md) defines terms such as **Reader**, **Preview Request** and **Fallback**. Use them in names, messages and documentation.

## Make a Change

- Keep parsing of file contents in a sandboxed worker. Describe any new sandbox access, network request or file write in the pull request.
- Add or update a test that fails without your change. Include malformed input for new readers, and check that switching files mid-render leaves the current preview intact.
- Add new modules, icons and test fixtures to the commit. CI starts from a clean checkout.
- Record user-visible changes under **Unreleased** in [CHANGELOG.md](CHANGELOG.md).

## Run the Tests

```bash
make check
make test
```

`make check` requires `rustc` even though the installer can fall back to Python. Without Make, run `.venv/bin/python -m unittest discover -s tests -t .` for the suite.

The suite runs offscreen with a throwaway home folder, so your own settings, cache and running QuickView service do not affect results. Tests for optional tools such as LibreOffice and Shiki skip when the tool is missing. [Regression Checks](docs/runbooks/regression.md) lists focused groups and the desktop checks offscreen tests cannot cover.

CI runs the suite on Python 3.10 and 3.14 with pinned dependencies from `requirements/ci.txt`, builds the Rust client and parses the shell scripts.

## Licensing

QuickView is licensed under GPL-3.0-or-later. By submitting a contribution you agree to license it under the same terms. Third-party assets keep their own licenses, such as the Lucide icons in `resources/icons/lucide/` (ISC).
