"""User-enabled reader plugins. Manifests are data, never Python or shell code."""
import json
import os
import re
import stat

from qv.desktop import config


def _trusted(fd):
    info = os.fstat(fd)
    return info.st_uid == os.getuid() and not info.st_mode & 0o022


def reader_for(ext: str) -> str | None:
    """Read one manifest for the lowercase extension, including its leading dot."""
    if not re.fullmatch(r"\.[a-z0-9][a-z0-9_+-]{0,63}", ext):
        return None
    if not os.path.isabs(config.CONFIG_DIR):
        return None
    try:
        folder = os.open(os.path.join(config.CONFIG_DIR, "plugins"),
                         os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if not _trusted(folder):
                return None
            fd = os.open(ext[1:] + ".json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=folder)
            try:
                if not _trusted(fd) or not stat.S_ISREG(os.fstat(fd).st_mode):
                    return None
                raw = os.read(fd, 4097)
            finally:
                os.close(fd)
        finally:
            os.close(folder)
        if len(raw) > 4096:
            return None
        plugin = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if (isinstance(plugin, dict) and plugin.keys() == {"reader", "enabled"}
            and plugin["enabled"] is True
            and plugin["reader"] in ("archive", "csv", "image", "json", "pdf", "text")):
        return plugin["reader"]
    return None
