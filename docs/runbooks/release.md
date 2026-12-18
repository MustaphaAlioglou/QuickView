# Verify a source release

Start at the root of a clean checkout of the reviewed commit. `git archive` excludes uncommitted files, including new modules. Confirm the changelog and redistribution terms for bundled assets before publishing.

## Build Linux packages

Use a clean x86_64 Linux checkout with the contributor environment. Run `make verify` for every candidate, including changes outside the focused test groups. Record skips separately and complete the [Wayland checks](regression.md#desktop-checks). Refresh the optional local `.ua/` graph after structural changes, not as part of the release.

The native build uses nFPM (tested with 2.49.2). The smoke test needs system PySide6, RPM tools, cpio, binutils, tar and zstd. The portable builds need uv, curl, squashfs-tools, xz, Flatpak and the installed `org.freedesktop.Platform//25.08` runtime. They download dependencies. Check library licenses and source distribution obligations before publishing binaries.

Run in Bash from the checkout root. Start with an empty output directory so stale assets cannot enter the manifest.

```bash
set -euo pipefail
out=$(mktemp -d)
echo "$out"
packaging/native/build.sh "$out"
packaging/native/smoke.sh
packaging/appimage/build.sh "$out"
packaging/appimage/smoke.sh "$out/QuickView-x86_64.AppImage"
packaging/flatpak/build.sh "$out"
packaging/flatpak/smoke.sh "$out/quickview.flatpak"
install -m755 packaging/install-quickview.sh "$out/"
(cd "$out" && sha256sum quickview.rpm quickview.deb quickview.pkg.tar.zst \
  QuickView-x86_64.AppImage quickview.flatpak install-quickview.sh > SHA256SUMS &&
  sha256sum -c SHA256SUMS)
```

The native smoke test rebuilds and extracts the packages. It does not resolve dependencies or install them. Test the actual artifacts with each package manager on clean systems before publishing. Check the tag in the installer, packaging scripts and README together. Upload the six files and `SHA256SUMS` alongside the matching source. Remove the README's unpublished notice only after checking the public downloads.

## Build and compare two archives

Run in Bash with GNU tar. The output directory sits outside the checkout.

```bash
set -euo pipefail
test -z "$(git status --porcelain)"
rev=$(git rev-parse HEAD)
name=QuickView-${rev:0:12}
out=$(mktemp -d)
echo "$out"
git archive --prefix="$name/" --format=tar.gz "$rev" > "$out/$name.tar.gz"
git archive --prefix="$name/" --format=tar.gz "$rev" | cmp - "$out/$name.tar.gz"
(cd "$out" && sha256sum "$name.tar.gz" > "$name.tar.gz.sha256")
tar -xzf "$out/$name.tar.gz" -C "$out"
cd "$out/$name"
for file in install.sh uninstall.sh bin/quickview; do test -x "$file"; done
for file in LICENSE resources/icons/lucide/LICENSE resources/desktop/quickview-servicemenu.desktop \
            src/qv/__main__.py src/qv/app/window.py src/qv/workers/preview.py src/native/client.rs \
            src/shiki/package-lock.json requirements/ci.txt resources/documentation/illustrations/Twilight.svg; do
    test -f "$file"
done
for shot in twilight source search; do
    test -s "resources/documentation/screenshots/$shot.png"
done
for path in .github docs/maintainers .venv src/shiki/node_modules bin/quickview-client \
            resources/documentation/screenshots/historical; do
    test ! -e "$path"
done
make check
```

## Test the extracted copy

Follow [contributor setup](../../CONTRIBUTING.md#set-up-a-checkout) starting at the virtual environment step. Install the optional Node packages and run `make test`. Compare skips with CI and run the [desktop checks](regression.md#desktop-checks) in a disposable session. If a file is missing, fix the source and rebuild from a reviewed commit. Keep the archive and its matching checksum together.
