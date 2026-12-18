#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
out=${1-"$PWD/dist"}
if [[ $# -gt 1 || $out != /* ]]; then
    printf 'Usage: %s [absolute-output-dir]\n' "$0" >&2
    exit 2
fi
id=org.quickview.QuickView
version=v0.1.0-rc.1
mkdir -p "$out"
work=$(mktemp -d "$out/.flatpak.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
app=$work/app
files=$app/files
flatpak build-init --arch=x86_64 "$app" "$id" org.freedesktop.Platform org.freedesktop.Platform 25.08
uv pip install --only-binary :all: --python-version 3.13 --python-platform x86_64-manylinux_2_39 \
    --target "$files/lib" --link-mode copy -r requirements/ci.txt
# QtNetwork needs GSSAPI, absent from Freedesktop 25.08. Pin the Debian 13
# libraries, not the build host's (which may need a newer OpenSSL or glibc).
mkdir -p "$files/share"
while read -r sha package; do
    stage=$(mktemp -d "$work/deb.XXXXXXXX")
    curl -qfsSL --proto '=https' "https://deb.debian.org/debian/pool/main/k/$package" -o "$stage/lib.deb"
    printf '%s  %s\n' "$sha" "$stage/lib.deb" | sha256sum -c -
    ar p "$stage/lib.deb" data.tar.xz | tar -xJf - -C "$stage"
    cp -a "$stage/usr/lib/x86_64-linux-gnu/"*.so.* "$files/lib/"
    cp -a "$stage/usr/share/doc" "$files/share/"
done <<'DEBS'
0b11ad17be0300b63ad4eeb4c6450fed24d34b7b740f23e5363dcb29ee6d5eba keyutils/libkeyutils1_1.6.3-6_amd64.deb
30847c1fde4240567d7ed3aeab4f655dd591203758b857e85e824045aae70299 krb5/libgssapi-krb5-2_1.21.3-5+deb13u1_amd64.deb
7da07ee674b47f1f0be7cc89317c25310086a1f1761217d0f72e6ae2c5a69b84 krb5/libk5crypto3_1.21.3-5+deb13u1_amd64.deb
47d71d6a7f2e59b9bae5f89602397594805113b95889ad18fa703cd53abafc97 krb5/libkrb5-3_1.21.3-5+deb13u1_amd64.deb
3a0acd8b37955c0e102c756b52c97df2a31f67b96453c35dab70df218d309117 krb5/libkrb5support0_1.21.3-5+deb13u1_amd64.deb
DEBS
mkdir -p "$files/.venv/bin"
ln -s /usr/bin/python3 "$files/.venv/bin/python"
mkdir -p "$files/bin"
sed 's|"$DIR/src/qv/ipc/client.py"|-m qv.ipc.client|' bin/quickview > "$files/bin/quickview"
chmod 755 "$files/bin/quickview"
tar --exclude=__pycache__ -cf - src/qv resources/icons resources/desktop resources/plasma LICENSE | tar -xf - -C "$files"
install -Dm644 resources/icons/quickview.png "$files/share/icons/hicolor/512x512/apps/$id.png"
mkdir -p "$files/share/applications"
cat > "$files/share/applications/$id.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Quick View
Icon=$id
Exec=quickview %F
Categories=Utility;
MimeType=text/plain;
EOF
# Use the document portal for selected files, never grant home access.
flatpak build-finish --command=quickview --socket=wayland --socket=fallback-x11 \
    --env=PYTHONPATH=/app/lib:/app/src --env=PYTHONSAFEPATH=1 --env=QUICKVIEW_STRICT_SANDBOX=1 "$app"
flatpak build-export --arch=x86_64 --subject="Quick View $version" "$work/repo" "$app" "$version"
flatpak build-bundle --arch=x86_64 --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo \
    "$work/repo" "$work/quickview.flatpak" "$id" "$version"
mv -T "$work/quickview.flatpak" "$out/quickview.flatpak"
