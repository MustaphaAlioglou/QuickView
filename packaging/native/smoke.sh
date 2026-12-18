#!/usr/bin/env bash
# Build and run each extracted package without installing it.
set -euo pipefail
here=$(dirname "$(realpath "$0")")
work=$(mktemp -d /var/tmp/quickview-native.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
"$here/build.sh" "$work/out"
mkdir rpm deb arch
rpm -qp --qf '%{NAME} %{VERSION}-%{RELEASE} %{ARCH}\n' out/quickview.rpm | grep -Fx 'quickview 0.1.0~rc.1-1 x86_64'
rpm2cpio out/quickview.rpm | (cd rpm && cpio -idm --quiet)
ar p out/quickview.deb control.tar.gz | tar xzO | grep -Fx 'Version: 0.1.0~rc.1-1'
ar p out/quickview.deb data.tar.gz | tar xz -C deb
tar --zstd -xf out/quickview.pkg.tar.zst -C arch
grep -Fx 'pkgver = 0.1.0rc.1-1' arch/.PKGINFO
grep -Fx 'arch = x86_64' arch/.PKGINFO
export HOME="$work" XDG_CACHE_HOME="$work/cache" XDG_CONFIG_HOME="$work/config" XDG_RUNTIME_DIR="$work"
unset PYTHONPATH PYTHONHOME
for root in rpm deb arch; do
    test -s "$root/usr/share/icons/hicolor/512x512/apps/quickviewowl.png"
    grep -F -- '--settings' "$root/usr/share/applications/quickview-settings.desktop"
    timeout 15 "$root/usr/bin/quickview" --clear-cache
done
