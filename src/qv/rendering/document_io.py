#!/usr/bin/env python3
# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.
"""Rewound worker inputs and bounded reads from document packages."""

OFFICE_MAX_MEMBER_BYTES = 16 * 1024 * 1024
OFFICE_MAX_THUMB_BYTES = 8 * 1024 * 1024


def _rewound(fd: int):
    """A private, rewound file object over an inherited descriptor."""
    import os

    os.lseek(fd, 0, os.SEEK_SET)
    return os.fdopen(os.dup(fd), "rb")


def _member_xml(zf, member: str):
    """Parse one zip member as XML, bounded, with entities left unresolved."""
    from xml.etree import ElementTree as ET

    info = zf.getinfo(member)
    if info.file_size > OFFICE_MAX_MEMBER_BYTES:
        raise RuntimeError("%s is implausibly large" % member)
    with zf.open(member) as fh:
        data = fh.read(OFFICE_MAX_MEMBER_BYTES)
    # ET's parser does not expand external entities and caps internal ones,
    # so a billion-laughs document fails here rather than eating the worker.
    return ET.fromstring(data)


def _stash_image(zf, member: str, images: dict) -> bool:
    if member in images:
        return True
    try:
        info = zf.getinfo(member)
    except KeyError:
        return False
    if info.file_size > OFFICE_MAX_THUMB_BYTES:
        return False
    with zf.open(member) as fh:
        images[member] = fh.read(OFFICE_MAX_THUMB_BYTES)
    return True
