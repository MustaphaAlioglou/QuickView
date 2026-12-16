"""Per-user file manager actions. Keep the original files for undo."""
from contextlib import ExitStack
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent
LAUNCHER = ROOT / "bin/quickview"
ACTION = "servicemenu_quickview-servicemenu.desktop::QuickView"
MANAGERS = {"Dolphin": "dolphin", "Nautilus": "nautilus", "Nemo": "nemo",
            "Thunar": "thunar", "PCManFM": "pcmanfm", "PCManFM-Qt": "pcmanfm-qt",
            "Caja": "caja", "COSMIC Files": "cosmic-files", "Pantheon Files": "io.elementary.files"}


def data_home():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def config_home():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def state_file():
    return config_home() / "quickview/integrations.json"


def state():
    if state_file().exists():
        return json.loads(state_file().read_text())
    return {"managers": [], "shortcut": "Space", "files": {}}


def atomic_write(path, text, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w",
                                     encoding="utf-8") as tmp:
        try:
            tmp.write(text)
            tmp.close()
            os.chmod(tmp.name, mode)
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def dolphin_rc():
    return data_home() / "kxmlgui5/dolphin/dolphinui.rc"


def dolphin_shortcuts():
    if not dolphin_rc().exists():
        return []
    action = ET.parse(dolphin_rc()).find(f".//Action[@name='{ACTION}']")
    return shortcuts(action) if action is not None else []


def dolphin_windows():
    """KMainWindow reports registered actions, but not their current bindings."""
    try:
        from PySide6.QtDBus import QDBusConnection, QDBusMessage
    except ImportError:
        return None
    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        return None

    def query(path, interface, method, *args):
        request = QDBusMessage.createMethodCall(service, path, interface, method)
        request.setArguments(list(args))
        reply = bus.call(request, timeout=180)
        if reply.type() == QDBusMessage.ReplyMessage and reply.arguments():
            return reply.arguments()[0]

    windows = []
    services = bus.interface().registeredServiceNames()
    if not services.isValid():
        return None
    for service in services.value():
        if not re.fullmatch(r"org\.kde\.dolphin-\d+", service):
            continue
        xml = query("/dolphin", "org.freedesktop.DBus.Introspectable", "Introspect")
        if not xml:
            return None
        for name in re.findall(r'<node name="(Dolphin_\d+)"', xml):
            path = f"/dolphin/{name}"
            actions = query(path, "org.kde.KMainWindow", "actions")
            if actions is None:
                return None
            title = query(path, "org.freedesktop.DBus.Properties", "Get",
                          "org.qtproject.Qt.QWidget", "windowTitle")
            windows.append((title.variant() if title else name, service, path, ACTION in actions))
    return windows


def open_dolphin_shortcuts(service, path):
    from PySide6.QtDBus import QDBusConnection, QDBusMessage
    bus = QDBusConnection.sessionBus()
    request = QDBusMessage.createMethodCall(service, path, "org.kde.KMainWindow", "activateAction")
    request.setArguments(["options_configure_keybinding"])
    # Dolphin doesn't return from activateAction until the modal dialog closes.
    return bus.isConnected() and bus.interface().isServiceRegistered(service).value() and bus.send(request)


def shortcuts(action):
    return [s.strip() for s in action.get("shortcut", "").split(";") if s.strip()]


def global_owner(key):
    path = config_home() / "kglobalshortcutsrc"
    if not path.exists():
        return None
    group = "KDE"
    for line in path.read_text().splitlines():
        if line.startswith("["):
            group = line.strip("[]")
        elif "=" in line and key in line.split("=", 1)[1].split(",")[0].split("\\t"):
            return group
    return None


def bind_dolphin(original, key):
    root = ET.fromstring(original or '<gui name="dolphin" version="1"/>',
                         parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
    props = root.find("ActionProperties")
    if props is None:
        props = ET.SubElement(root, "ActionProperties")
    for action in props.findall("Action"):
        name = action.get("name")
        if name != ACTION and key in shortcuts(action):
            if name != "toggle_selection_mode" or key != "Space":
                raise ValueError(f"Dolphin uses {key} for {name}. Choose another shortcut.")

    def set_key(name, value):
        action = props.find(f"Action[@name='{name}']")
        if action is None:
            action = ET.SubElement(props, "Action", name=name)
        action.set("shortcut", value)

    existing = props.find(f"Action[@name='{ACTION}']")
    if not key and existing is None:
        return original
    if existing is not None and key in shortcuts(existing):
        return original
    if key == "Space":
        selection = props.find("Action[@name='toggle_selection_mode']")
        keys = shortcuts(selection) if selection is not None else []
        set_key("toggle_selection_mode", "; ".join(k for k in keys if k != key))
    set_key(ACTION, key)
    return ET.tostring(root, encoding="unicode") + "\n"


def desktop_exec():
    path = str(LAUNCHER)
    if any(c in path for c in '\n\r"$' + chr(96) + '\\%'):
        raise ValueError("Move QuickView to a path without desktop command escape characters.")
    return f'"{path}"'


def menu_text():
    template = (ROOT / "quickview-servicemenu.desktop").read_text()
    return template.replace('"@DIR@/bin/quickview"', desktop_exec())


def thunar_actions(original):
    if original is None:
        for directory in os.environ.get("XDG_CONFIG_DIRS", "/etc/xdg").split(":"):
            template = Path(directory) / "Thunar/uca.xml"
            if template.is_file():
                original = template.read_text()
                break
    root = ET.fromstring(original or "<actions/>")
    if root.tag != "actions" or root.find(".//action[unique-id='quickview']") is not None:
        raise ValueError("Check the existing Thunar custom actions before installing.")
    action = ET.SubElement(root, "action")
    for tag, text in (("icon", "document-preview"), ("patterns", "*"),
                      ("name", "Quick Look"), ("unique-id", "quickview"),
                      ("command", desktop_exec() + " %F")):
        ET.SubElement(action, tag).text = text
    for kind in ("directories", "audio-files", "image-files", "other-files",
                 "text-files", "video-files"):
        ET.SubElement(action, kind)
    return ET.tostring(root, encoding="unicode") + "\n"


def thunar_keys(original, key):
    accel = {"Space": "space", "Ctrl+Shift+Space": "<Primary><Shift>space"}[key]
    for line in (original or "").splitlines():
        if line.lstrip().startswith("(gtk_accel_path") and f'"{accel}"' in line:
            raise ValueError(f"Thunar already uses {key}. Choose another shortcut.")
    return (original or "") + f'\n(gtk_accel_path "<Actions>/ThunarActions/uca-action-quickview" "{accel}")\n'


def targets(managers, key):
    files = {}
    if "Dolphin" in managers:
        files[data_home() / "kio/servicemenus/quickview-servicemenu.desktop"] = (menu_text(), 0o755)
        # Apply Menu Only to the original bindings even when already paused.
        files[dolphin_rc()] = (lambda original: bind_dolphin(original, key), None)
    data, cfg = data_home(), config_home()
    cmd = desktop_exec()
    if "Thunar" in managers:
        files[cfg / "Thunar/uca.xml"] = (thunar_actions, None)
        if key:
            files[cfg / "Thunar/accels.scm"] = (lambda orig: thunar_keys(orig, key), None)
    # File-manager scripts get relative names, including names starting with "-".
    script = ("#!/usr/bin/env python3\nimport os, sys\n"
              f"if sys.argv[1:]:\n    os.execl({cmd}, {cmd}, *map(os.path.abspath, sys.argv[1:]))\n")
    if "Nautilus" in managers:
        files[data / "nautilus/scripts/Quick Look"] = (script, 0o755)
    if "Caja" in managers:
        files[cfg / "caja/scripts/Quick Look"] = (script, 0o755)
    if "Nemo" in managers:
        files[data / "nemo/actions/quickview.nemo_action"] = (
            "[Nemo Action]\nName=Quick Look\nIcon-Name=document-preview\n"
            f"Exec={cmd} %U\nSelection=notnone\nExtensions=any;\nQuote=double\n", 0o644)
    if {"PCManFM", "PCManFM-Qt"} & managers:
        files[data / "file-manager/actions/quickview.desktop"] = (
            "[Desktop Entry]\nType=Action\nName=Quick Look\nIcon=document-preview\n"
            "Profiles=preview;\n\n[X-Action-Profile preview]\nName=Quick Look\n"
            f"Exec={cmd} %F\nSchemes=file;\nSelectionCount=>0\n", 0o644)
    if "Pantheon Files" in managers:
        files[data / "contractor/quickview.contract"] = (
            "[Contractor Entry]\nName=Quick Look\n"
            f"MimeType=application/;image/;text/;video/;audio/;inode/directory;\nExec={cmd} %F\n", 0o644)
    if "COSMIC Files" in managers:
        files[data / "applications/quickview-open.desktop"] = (
            "[Desktop Entry]\nType=Application\nName=QuickView\nIcon=document-preview\n"
            f"Exec={cmd} %F\nNoDisplay=true\nTerminal=false\n"
            "MimeType=application/octet-stream;inode/directory;text/plain;text/markdown;"
            "application/pdf;application/json;application/zip;image/png;image/jpeg;"
            "image/webp;audio/mpeg;video/mp4;\n", 0o644)
    return files


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def undo_shared(path, current, original, key):
    # File managers rewrite shared settings on exit. Undo just the entries we added.
    if path == dolphin_rc():
        root = ET.fromstring(current, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
        props = root.find("ActionProperties")
        if props is None:
            return current
        before = ET.fromstring(original or "<gui/>")
        installed = ET.fromstring(bind_dolphin(original, key) or "<gui/>")
        for name in (ACTION, "toggle_selection_mode"):
            query = f".//ActionProperties/Action[@name='{name}']"
            ours, live, prior = (doc.find(query) for doc in (installed, root, before))
            if (ours is None or live is None or shortcuts(live) != shortcuts(ours)
                    or prior is not None and shortcuts(prior) == shortcuts(ours)):
                continue
            if prior is None:
                live.attrib.pop("shortcut", None)
                if len(live.attrib) == 1:
                    props.remove(live)
            else:
                live.set("shortcut", prior.get("shortcut", ""))
        return ET.tostring(root, encoding="unicode") + "\n"
    if path == config_home() / "Thunar/uca.xml":
        root = ET.fromstring(current)
        item = root.find("./action[unique-id='quickview']")
        if item is not None and item.findtext("command") == desktop_exec() + " %F":
            root.remove(item)
        return ET.tostring(root, encoding="unicode") + "\n"
    if path == config_home() / "Thunar/accels.scm":
        ours = thunar_keys("", key).strip()
        return "".join(line for line in current.splitlines(True) if line.strip() != ours)
    raise ValueError(f"{path} changed outside QuickView. Kept your changes.")


def undo_write(path):
    if not path.exists():
        return partial(path.unlink, missing_ok=True)
    return partial(atomic_write, path, path.read_bytes().decode(), stat.S_IMODE(path.stat().st_mode))


def apply(managers, key, *, rollback=None):
    """Plan all writes first. Never revert a file edited after setup."""
    if key and {"Dolphin", "Thunar"} & managers:
        owner = global_owner(key)
        if owner:
            raise ValueError(f"{owner} already uses {key} globally. Choose another shortcut.")
    old = state()
    wanted = targets(managers, key)
    allowed = targets(set(MANAGERS), "Space")
    if any(Path(p) not in allowed for p in old["files"]):
        raise ValueError("Integration paths have changed. Check integrations.json.")
    records, changes = {}, {}
    for path in set(wanted) | {Path(p) for p in old["files"]}:
        if path.is_symlink():
            raise ValueError(f"Refusing to replace a symlink at {path}")
        current = path.read_bytes().decode() if path.exists() else None
        mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600
        saved = old["files"].get(str(path))
        original = saved["original"] if saved else current
        if saved and current is not None and digest(current) != saved["hash"]:
            original = undo_shared(path, current, original, old["shortcut"])
        previous_mode = saved["mode"] if saved else mode
        if path in wanted:
            value, new_mode = wanted[path]
            if callable(value):
                value = value(original)
            elif not saved and current is not None and current != value:
                raise ValueError(f"Another integration already exists at {path}")
            if value is not None:
                records[str(path)] = dict(original=original, mode=previous_mode, hash=digest(value))
            new_mode = new_mode or previous_mode
        else:
            value, new_mode = original, previous_mode
        if current != value or mode != new_mode:
            changes[path] = (value, new_mode, current, mode)

    data = dict(managers=sorted(managers), shortcut=key, files=records)
    with ExitStack() as done:
        for path, (value, mode, current, old_mode) in changes.items():
            if value is None:
                path.unlink(missing_ok=True)
            else:
                atomic_write(path, value, mode)
            if current is None:
                done.callback(path.unlink, missing_ok=True)
            else:
                done.callback(atomic_write, path, current, old_mode)
        restore = undo_write(state_file())
        atomic_write(state_file(), json.dumps(data, indent=2))
        done.callback(restore)
        if "COSMIC Files" in managers or "COSMIC Files" in old["managers"]:
            import subprocess
            if shutil.which("update-desktop-database"):
                refresh = partial(subprocess.run, ["update-desktop-database", str(data_home() / "applications")],
                                  check=False)
                refresh()
                if rollback is not None:
                    # ExitStack restores the desktop entry before rebuilding the cache.
                    rollback.callback(refresh)
        committed = done.pop_all()
        if rollback is not None:
            rollback.callback(committed.close)

PREVIEWERS = {"Nautilus": "org.gnome.NautilusPreviewer", "Nemo": "org.nemo.Preview"}


def provider(manager):
    name = PREVIEWERS[manager]
    dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    if any((p / "dbus-1/services" / (name + ".service")).exists()
           for p in [data_home(), *map(Path, dirs.split(":"))]):
        return "Sushi" if manager == "Nautilus" else "Nemo Preview"
    return None


def launcher_path():
    return data_home() / "applications/quickview-settings.desktop"


def launcher_text():
    return f"""[Desktop Entry]
Type=Application
Name=QuickView Settings
Comment=Configure file previews, shortcuts and appearance
Icon=document-preview
Exec={desktop_exec()} --settings
Terminal=false
Categories=Settings;
Actions=Setup;

[Desktop Action Setup]
Name=QuickView Setup
Exec={desktop_exec()} --setup
"""


def install_launcher():
    path = launcher_path()
    if path.is_symlink() or (path.exists() and path.read_text() != launcher_text()):
        raise ValueError(f"Another settings launcher already exists at {path}")
    atomic_write(path, launcher_text(), 0o644)


def uninstall():
    if state_file().exists():
        apply(set(), "")
        state_file().unlink()
    for path, expected in [(launcher_path(), launcher_text()),
                           (data_home() / "kio/servicemenus/quickview-servicemenu.desktop", menu_text())]:
        if path.is_file() and not path.is_symlink() and path.read_text() == expected:
            path.unlink()


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["install"]:
        install_launcher()
    elif sys.argv[1:] == ["uninstall"]:
        uninstall()
    else:
        sys.exit("Expected install or uninstall")
