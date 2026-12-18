"""Collect material labels and embedded texture thumbnails in the worker."""

import base64
import io
import json
import struct


def _at(items, index):
    if type(index) is not int or not 0 <= index < len(items):
        raise ValueError("Invalid glTF index")
    return items[index]


def _inline(uri):
    tag, _, payload = uri.partition(",")
    if (
        not tag.startswith("data:")
        or not tag.endswith(";base64")
        or len(payload) > 12 << 20
    ):
        raise ValueError("External or oversized texture")
    return base64.b64decode(payload, validate=True)


def _thumbnail(doc, binary, entry):
    from PIL import Image

    if "uri" in entry:
        data = _inline(entry["uri"])
    else:
        view = _at(doc["bufferViews"], entry["bufferView"])
        buffer = _at(doc["buffers"], view["buffer"])
        start, size = view.get("byteOffset", 0), view["byteLength"]
        raw = _inline(buffer["uri"]) if "uri" in buffer else binary
        if not (0 <= start < start + size <= len(raw) and size <= 8 << 20):
            raise ValueError("Invalid texture size")
        data = raw[start : start + size]
    with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as image:
        width, height = image.size
        if width * height > 16_777_216:
            raise ValueError("Texture exceeds preview limit")
        image.thumbnail((200, 160))
        return [
            f"{width} × {height}",
            image.width,
            image.height,
            base64.b64encode(image.convert("RGBA").tobytes()).decode(),
        ]


def inspect(data, ext):
    binary = b""
    if ext == ".glb":
        length, kind = struct.unpack_from("<I4s", data, 12)
        if kind != b"JSON":
            return []
        end = 20 + length
        if data[end + 4 : end + 8] == b"BIN\0":
            binary = data[end + 8 :]
        data = data[20:end]
    doc = json.loads(data)
    result = []
    for entry in doc.get("images", [])[:8]:
        name = str(entry.get("name") or f"Texture {len(result) + 1}")[:96]
        try:
            result.append([name, *_thumbnail(doc, binary, entry)])
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            result.append([name, "External or unavailable"])
    return result
