#!/usr/bin/env bash
# Removes what install.sh put on this machine. The repo itself is left
# alone — delete the directory yourself when you are done with it.
set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"

KEEP_SETTINGS=1
PURGE_VENV=0
for arg in "$@"; do
    case "$arg" in
        --purge)  KEEP_SETTINGS=0; PURGE_VENV=1 ;;
        -h|--help)
            cat <<'USAGE'
Usage: ./uninstall.sh [--purge]

Removes the Quick View daemon, file manager actions, application launchers,
command on PATH, preview cache and logs. Scratchpad notes survive even --purge.

  --purge   also delete ~/.config/quickview (your settings) and the
            project's .venv, which is the ~400 MB PySide6 install.
USAGE
            exit 0 ;;
        *) echo "uninstall: unknown option $arg (try --help)" >&2; exit 2 ;;
    esac
done

CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
SERVICE="$CONFIG/systemd/user/quickview.service"
AUTOSTART="$CONFIG/autostart/quickview-daemon.desktop"
LINK="$HOME/.local/bin/quickview"
# Integrations, settings and the socket are shared by all checkouts.
if [[ -L "$LINK" && ! "$LINK" -ef "$DIR/bin/quickview" ]]; then
    echo "Left Quick View installed. $LINK points to another checkout." >&2
    exit 0
fi

# Older installs wrote the alias to the startup entry and the launcher link.
PREVIOUS="$DIR/bin/quickview"
if [[ -L "$LINK" ]]; then
    PREVIOUS="$(readlink "$LINK")"
fi
for file in "$SERVICE" "$AUTOSTART"; do
    [[ -e "$file" || -L "$file" ]] || continue
    key=Exec
    [[ "$file" = "$SERVICE" ]] && key=ExecStart
    if [[ -L "$file" || ! -f "$file" ]] ||
       ! grep -Fxq -e "$key=\"$DIR/bin/quickview\" --daemon" -e "$key=\"$PREVIOUS\" --daemon" "$file"; then
        echo "Left Quick View installed. Cannot verify ownership of $file." >&2
        exit 0
    fi
done

# Restore file manager settings before removing the backups or stopping the daemon.
python3 "$DIR/src/qv/desktop/integrations.py" uninstall

# Disable the daemon before removing its unit to avoid dangling symlinks.
if [[ -f "$SERVICE" && ! -L "$SERVICE" ]]; then
    systemctl --user disable --now quickview.service 2>/dev/null || true
    rm -f "$SERVICE"
    systemctl --user daemon-reload 2>/dev/null || true
fi
# The XDG autostart entry, used on systemd-less setups.
if [[ -f "$AUTOSTART" && ! -L "$AUTOSTART" ]]; then
    rm -f "$AUTOSTART"
fi
# Any daemon still resident. Matching on "--daemon" is not enough: when the
# launcher finds no daemon it starts window.py with the *file* as its
# argument, and that instance becomes the daemon — so match the checkout.
# pkill interprets its pattern as an extended regular expression.
DIR_RE="$(printf '%s' "$DIR" | sed 's/[][\\.^$*+?(){}|]/\\&/g')"
# An upgrade can leave a daemon running from the old top-level path.
pkill -f "^$DIR_RE/\.venv/bin/python $DIR_RE/((src/)?quickview\.py|src/qv/__main__\.py)( |$)" 2>/dev/null || true
# The socket outlives a killed daemon, and a stale one makes the next start
# think an instance is already running.
SOCKET="${XDG_RUNTIME_DIR:-/tmp}/quickview-$(id -u)"
if [[ -S "$SOCKET" && ! -L "$SOCKET" && -O "$SOCKET" ]]; then
    rm -f "$SOCKET"
fi


# Only our own symlink: someone else's quickview on PATH is not ours to
# delete, so check where it points before removing it.
if [[ -L "$LINK" && "$LINK" -ef "$DIR/bin/quickview" ]]; then
    rm -f "$LINK"
elif [ -e "$LINK" ]; then
    echo "left $LINK alone — it is not a link into this checkout"
fi

DATA="${XDG_DATA_HOME:-$HOME/.local/share}/quickview"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/quickview"
# XDG roots can coincide. Never recursively delete the directory holding notes.
if [[ ! "$CACHE" -ef "$DATA" ]]; then
    rm -rf -- "$CACHE"
fi
if [[ ! -L "$DATA" && -d "$DATA" ]]; then
    for log in "$DATA"/quickview.log "$DATA"/quickview.log.* "$DATA"/crash.log; do
        if [[ ${log##*/} =~ ^(quickview\.log(\.[0-9]+)?|crash\.log)$ && ! -L "$log" && -f "$log" ]]; then
            rm -f -- "$log"
        fi
    done
fi
rm -f "$DIR/bin/quickview-client"

if [ "$KEEP_SETTINGS" -eq 0 ]; then
    if [[ ! "$CONFIG/quickview" -ef "$DATA" ]]; then
        rm -rf -- "$CONFIG/quickview"
    fi
else
    echo "kept your settings in $CONFIG/quickview"
    echo "  (./uninstall.sh --purge removes those too)"
fi
if [ "$PURGE_VENV" -eq 1 ]; then
    rm -rf "$DIR/.venv"
fi

echo "Uninstalled. The checkout at $DIR was not touched."
