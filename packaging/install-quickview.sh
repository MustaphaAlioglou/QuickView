#!/usr/bin/env bash
set -euo pipefail

base=https://github.com/deathrashed/QuickView/releases/download/v0.1.0-rc.1
. /etc/os-release
case "$(uname -m):${ID:-}" in
    x86_64:fedora) asset=quickview.rpm; manager=(dnf install) ;;
    x86_64:debian|x86_64:ubuntu) asset=quickview.deb; manager=(apt install) ;;
    x86_64:arch) asset=quickview.pkg.tar.zst; manager=(pacman -U) ;;
    *) echo 'Quick install supports x86_64 Fedora, Debian, Ubuntu and Arch Linux.' >&2; exit 1 ;;
esac

tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
for file in SHA256SUMS "$asset"; do
    curl -q --proto '=https' -fsSL "$base/$file" > "$tmp/$file"
done
checksum=$(cd "$tmp" && sha256sum "$asset")
if ! grep -Fxq -- "$checksum" "$tmp/SHA256SUMS"; then
    echo "Checksum missing or incorrect for $asset. Nothing installed." >&2
    exit 1
fi
sudo "${manager[@]}" "$tmp/$asset"
