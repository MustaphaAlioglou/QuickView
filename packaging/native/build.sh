#!/usr/bin/env bash
# Requires nFPM 2.x, Python 3 and GNU coreutils. No root or network access needed.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
out=${1-"$repo/dist"}
if [[ $# -gt 1 || $out != /* ]]; then
    printf 'Usage: %s [absolute-output-dir]\n' "$0" >&2
    exit 2
fi
umask 022
mkdir -p "$out"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
app=usr/lib/quickview
mkdir -p "$app/bin"
# Keep the checkout launcher's IPC fallback and settings dispatch, using distro Qt.
sed 's|^PY=.*|PY=/usr/bin/python3|' "$repo/bin/quickview" > "$app/bin/quickview"
chmod 755 "$app/bin/quickview"
install -Dm644 "$repo/LICENSE" usr/share/doc/quickview/copyright
python3 -I -B - "$repo" "$app" <<'PY'
from pathlib import Path
import shutil
import sys

repo, app = map(Path, sys.argv[1:])
for folder in ('src/qv', 'src/shiki', 'resources/icons', 'resources/desktop', 'resources/plasma'):
    shutil.copytree(repo / folder, app / folder,
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc', 'node_modules', '.*'))
sys.path.insert(0, str(app / 'src'))
from qv.desktop import integrations

integrations.LAUNCHER = Path('/usr/bin/quickview')
for path, text in integrations.desktop_entries().items():
    target = Path('usr/share/applications') / path.name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)
for path, source in integrations.icon_links().items():
    target = Path('usr/share') / path.relative_to(integrations.data_home())
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
PY

# Arch uses an attached alphabetic prerelease; RPM and Debian sort '~' before final.
export PKG_VERSION=0.1.0~rc.1
config="$repo/packaging/native/nfpm.yaml"
nfpm package -f "$config" -p rpm -t quickview.rpm
nfpm package -f "$config" -p deb -t quickview.deb
PKG_VERSION=${PKG_VERSION/\~/} nfpm package -f "$config" -p archlinux -t quickview.pkg.tar.zst
mv quickview.{rpm,deb,pkg.tar.zst} "$out/"
