"""Read only tensor metadata. Offsets in both formats are relative to the payload."""

import math
import os
import struct
from collections import Counter


def safetensors(header, size):
    widths = {
        "BOOL": 1,
        "U8": 1,
        "I8": 1,
        "I16": 2,
        "U16": 2,
        "BF16": 2,
        "F16": 2,
        "U32": 4,
        "I32": 4,
        "F32": 4,
        "F64": 8,
        "I64": 8,
        "U64": 8,
    }
    types = Counter()
    parameters = 0
    ranges = []
    inconsistent = False
    for key, tensor in header.items():
        if key == "__metadata__":
            continue
        shape = tensor["shape"]
        if (
            not isinstance(shape, list)
            or len(shape) > 64
            or any(type(n) is not int or not 0 <= n < 2**63 for n in shape)
        ):
            raise ValueError("Invalid tensor shape")
        count = math.prod(shape)
        dtype = tensor["dtype"]
        types[dtype] += 1
        parameters += count
        start, end = tensor["data_offsets"]
        ranges.append((start, end))
        if type(start) is not int or type(end) is not int:
            raise ValueError("Invalid tensor offset")
        if (
            end < start
            or end > size
            or (dtype in widths and end - start != widths[dtype] * count)
        ):
            inconsistent = True
    previous = 0
    for start, end in sorted(ranges):
        inconsistent |= previous != start
        previous = end
    doc = {
        "Tensor Count": len(ranges),
        "Parameters": parameters,
        "Data Types": dict(types),
        "Payload Bytes": size,
        "Declared Bytes": previous,
    }
    if inconsistent or previous != size:
        doc["Warning"] = "Tensor sizes or offsets disagree with the payload."
    doc["Header"] = header
    return doc


def gguf(fh, limit):
    magic, version, tensors, fields = struct.unpack("<4sIQQ", fh.read(24))
    if magic != b"GGUF" or version not in (2, 3):
        raise ValueError("Unsupported GGUF header")

    def read(n):
        if fh.tell() + n > limit:
            raise ValueError("GGUF metadata exceeds preview limit")
        data = fh.read(n)
        if len(data) != n:
            raise ValueError("Truncated GGUF header")
        return data

    def number(fmt):
        return struct.unpack("<" + fmt, read(struct.calcsize("<" + fmt)))[0]

    def string():
        length = number("Q")
        if length > 65536:
            raise ValueError("GGUF metadata string too long")
        return read(length).decode("utf-8", "replace")

    meta = {}
    doc = {
        "Version": version,
        "Tensors": tensors,
        "Metadata Fields": fields,
        "Metadata Preview": meta,
    }
    scalar = {
        0: "B",
        1: "b",
        2: "H",
        3: "h",
        4: "I",
        5: "i",
        6: "f",
        7: "?",
        10: "Q",
        11: "q",
        12: "d",
    }
    try:
        if fields > 4096 or tensors > 100000:
            raise ValueError("Too many fields or tensors for preview")
        alignment = 32
        for i in range(fields):
            key = string()
            kind = number("I")
            if kind == 9:
                subtype, count = number("I"), number("Q")
                if subtype == 8 and count <= 500000:
                    for _ in range(count):
                        read(number("Q"))
                elif subtype in scalar:
                    read(count * struct.calcsize("<" + scalar[subtype]))
                else:
                    raise ValueError("Unsupported GGUF array")
                continue
            if kind == 8:
                value = string()
            elif kind in scalar:
                value = number(scalar[kind])
            else:
                raise ValueError("Unsupported GGUF metadata type")
            if i < 64:
                meta[key] = value
            if key == "general.alignment":
                if type(value) is not int or not (0 < value <= 65536) or value % 8:
                    raise ValueError("Invalid GGUF alignment")
                alignment = value
        types = Counter()
        formats = {
            0: ("F32", 4),
            1: ("F16", 2),
            2: ("Q4_0", 0),
            8: ("Q8_0", 0),
            30: ("BF16", 2),
        }
        parameters = minimum = 0
        for _ in range(tensors):
            string()
            rank = number("I")
            if not 1 <= rank <= 4:
                raise ValueError("Invalid GGUF tensor rank")
            count = math.prod(number("Q") for _ in range(rank))
            dtype = number("I")
            label, width = formats.get(dtype, (f"GGML {dtype}", 0))
            types[label] += 1
            parameters += count
            offset = number("Q")
            if offset % alignment:
                raise ValueError("Misaligned GGUF tensor")
            minimum = max(minimum, offset + max(1, count * width))
        start = (fh.tell() + alignment - 1) // alignment * alignment
        available = max(0, os.fstat(fh.fileno()).st_size - start)
        doc.update(
            {
                "Parameters": parameters,
                "Data Types": dict(types),
                "Payload Bytes": available,
                "Minimum Bytes": minimum,
            }
        )
        if available < minimum:
            doc["Warning"] = (
                "Tensor data is truncated or an offset falls outside the payload."
            )
    except ValueError as exc:
        doc["Warning"] = str(exc)
    return doc
