#!/usr/bin/env bash
# Requires Linux x86_64, uv, curl and squashfs-tools.
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
out=${1-"$root/dist"}
if [[ $# -gt 1 || $out != /* ]]; then
    printf 'Usage: %s [absolute-output-dir]\n' "$0" >&2
    exit 2
fi
[[ $(uname -sm) == 'Linux x86_64' ]] || { printf 'Requires Linux x86_64\n' >&2; exit 1; }
mkdir -p "$out"
work=$(mktemp -d "$out/.quickview.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
app=$work/AppDir
mkdir -p "$app/bin" "$app/resources" "$work/runtime"

# Keep Python under the same read-only root that Bubblewrap mounts for workers.
uv python install --no-bin --install-dir "$work/python" 3.12.16 >&2
mv "$work/python/cpython-3.12.16-linux-x86_64-gnu" "$app/.venv"
uv pip install --python "$app/.venv/bin/python" --target "$app/.venv/lib/python3.12/site-packages" \
    --only-binary :all: -r "$root/requirements/ci.txt" >&2
install -m755 "$root/bin/quickview" "$app/bin/quickview"
ln -s bin/quickview "$app/AppRun"
cp "$root/LICENSE" "$app/"
cp -R "$root/resources/"{icons,desktop,plasma} "$app/resources/"
mkdir -p "$app/src/qv"
tar -C "$root/src" --exclude=__pycache__ --exclude='*.pyc' -cf - qv | tar -C "$app/src" -xf -
cp "$app/resources/icons/quickview.png" "$app/quickview.png"
ln -s quickview.png "$app/.DirIcon"
cat > "$app/quickview.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=QuickView
Exec=quickview %F
Icon=quickview
Categories=Utility;Viewer;
X-AppImage-Version=0.1.0-rc.1
EOF

runtime=$work/runtime/runtime-x86_64
curl -fsSL https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64 -o "$runtime"
printf '%s  %s\n' 2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d "$runtime" | sha256sum -c - >&2
mksquashfs "$app" "$work/fs" -noappend -all-root -no-xattrs -comp zstd -processors 2 -mem 256M -no-progress >&2
image=$out/QuickView-x86_64.AppImage
cat "$runtime" "$work/fs" > "$work/image"
chmod 755 "$work/image"
mv -T "$work/image" "$image"
printf '%s\n' "$image"
