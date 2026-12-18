# Verify a source release

Start at the root of a clean checkout of the reviewed commit. `git archive` excludes uncommitted files, including new modules. Confirm the changelog and redistribution terms for bundled assets before publishing.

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
