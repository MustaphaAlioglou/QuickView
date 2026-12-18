"""Follow one local Dolphin view. AT-SPI calls stay off QuickView's GUI thread."""
import json
import os
from pathlib import Path
import re
import select
import sys
from urllib.parse import unquote


def desktop_accessibility(*, enable=False):
    try:
        import gi
        gi.require_version("Atspi", "2.0")
        from gi.repository import Gio, GLib
    except (ImportError, ValueError) as exc:
        raise ValueError("Install PyGObject and AT-SPI to follow Dolphin.") from exc
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        target = ("org.a11y.Bus", "/org/a11y/bus", "org.freedesktop.DBus.Properties")
        prop = ("org.a11y.Status", "IsEnabled")
        options = (None, Gio.DBusCallFlags.NONE, 1000, None)
        if enable:
            args = GLib.Variant("(ssv)", (*prop, GLib.Variant("b", True)))
            bus.call_sync(*target, "Set", args, *options)
        return bus.call_sync(*target, "Get", GLib.Variant("(ss)", prop), *options).unpack()[0]
    except GLib.Error as exc:
        raise ValueError("The desktop accessibility service is unavailable.") from exc


def adjacent(index, direction, columns, count, compact):
    step = columns if direction in ("up", "down") and not compact else 1
    target = index + (-step if direction in ("up", "left") else step)
    return target if 0 <= target < count else index


def selection(view):
    if view.get_n_selected_children() == 1:
        return view.get_selected_child(0)


def matches_folder(view, folder):
    uri = view.get_description().rpartition("file://")[2]
    return uri.startswith("/") and os.path.normpath(unquote(uri)) == folder


def find_view(atspi, folder, filename):
    def lists(node, depth=0):
        if not node or depth > 14 or not node.get_state_set().contains(atspi.StateType.SHOWING):
            return
        role = node.get_role()
        if role == atspi.Role.LIST:
            if matches_folder(node, folder):
                child = selection(node)
                if child and child.get_name() == filename:
                    yield node
            return
        if role not in (atspi.Role.MENU_BAR, atspi.Role.TOOL_BAR, atspi.Role.TREE, atspi.Role.TABLE):
            for child in node:
                yield from lists(child, depth + 1)

    candidates = []
    for app in atspi.get_desktop(0):
        if not app or (app.get_name() or "").lower() != "dolphin":
            continue
        for frame in app:
            if frame and frame.get_role() == atspi.Role.FRAME:
                for view in lists(frame):
                    if frame.get_state_set().contains(atspi.StateType.ACTIVE):
                        return frame, view
                    candidates.append((frame, view))
    return candidates[0] if len(candidates) == 1 else None


def reveal(frame, path):
    """Let Dolphin set its keyboard cursor and scroll the selection into view."""
    from gi.repository import Gio, GLib

    try:
        window = re.fullmatch(r"(?:.*\.)?Dolphin#([1-9][0-9]*)", frame.get_accessible_id() or "")
        if not window:
            return False
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        target = (f"org.kde.dolphin-{frame.get_process_id()}", f"/dolphin/Dolphin_{window[1]}",
                  "org.kde.dolphin.MainWindow")
        options = (None, Gio.DBusCallFlags.NO_AUTO_START, 350, None)
        uri = Path(path).as_uri()
        # openFiles could create a tab if the item disappeared from the view.
        visible, = bus.call_sync(*target, "isItemVisibleInAnyView", GLib.Variant("(s)", (uri,)), *options)
        if not visible:
            return False
        bus.call_sync(*target, "openFiles", GLib.Variant("(asb)", ([uri], False)), *options)
        return True
    except (AttributeError, GLib.Error):
        return False


def move(atspi, frame, view, item, direction, folder):
    index = item.get_index_in_parent()
    count = view.get_child_count()
    if not 0 <= index < count or count < 2:
        return
    # Compact mode fills columns vertically. AT-SPI reports those as rows.
    first = view.get_child_at_index(0).get_extents(atspi.CoordType.WINDOW)
    second = view.get_child_at_index(1).get_extents(atspi.CoordType.WINDOW)
    target = adjacent(index, direction, max(1, view.get_n_columns()), count, first.x == second.x)
    if target == index:
        return
    name = view.get_child_at_index(target).get_name()
    if not name or name in (".", "..") or "/" in name:
        return
    path = os.path.join(folder, name)
    if not os.path.exists(path) or reveal(frame, path):
        return
    if view.select_child(target) and not view.deselect_child(index):
        view.deselect_child(target)


def keep_above():
    """KWin ignores Qt's stay-on-top hint on Wayland. Set it on just this surface."""
    from gi.repository import Gio, GLib

    def call(path, interface, method, args=None):
        return bus.call_sync("org.kde.KWin", path, "org.kde.kwin." + interface, method,
                             args, None, Gio.DBusCallFlags.NO_AUTO_START, 500, None)

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        with os.fdopen(os.memfd_create("quickview"), "wb") as script:
            script.write(f"""
                for (const w of workspace.windowList())
                    if (w.pid === {os.getppid()} && w.caption === "Quick View") w.keepAbove = true;
            """.encode())
            script.flush()
            source = f"/proc/{os.getpid()}/fd/{script.fileno()}"
            index, = call("/Scripting", "Scripting", "loadScript", GLib.Variant("(s)", (source,)))
            if index >= 0:
                path = f"/Scripting/Script{index}"
                try:
                    call(path, "Script", "run")
                finally:
                    call(path, "Script", "stop")
    except (OSError, GLib.Error):
        pass  # Selection following also works without KWin scripting.


def main(path):
    try:
        if not desktop_accessibility():
            return
    except ValueError:
        return
    from gi.repository import Atspi as A

    A.set_timeout(350, 700)
    folder, filename = os.path.split(path)
    source = find_view(A, folder, filename)
    if not source:
        return
    frame, view = source
    if os.environ.get("WAYLAND_DISPLAY"):
        keep_above()
    last = None
    while True:
        frame.clear_cache()
        view.clear_cache()
        if not view.get_state_set().contains(A.StateType.SHOWING) or not matches_folder(view, folder):
            return
        active = frame.get_state_set().contains(A.StateType.ACTIVE)
        item = selection(view)
        name = item.get_name() if item else None
        if (active, name) != last:
            print(json.dumps([active, name]), flush=True)
            last = active, name
        if select.select([sys.stdin], [], [], 0.12)[0]:
            # Buffered readline can strand repeated arrows until another key arrives.
            command = sys.stdin.buffer.raw.readline().decode("ascii")
            if not command:
                return
            # A simultaneous click takes precedence over a queued arrow.
            current = selection(view)
            if current and current.get_name() == name and matches_folder(view, folder):
                move(A, frame, view, current, command.strip(), folder)


if __name__ == "__main__":
    main(sys.argv[1])
