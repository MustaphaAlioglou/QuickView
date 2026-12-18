"""Read a small, bounded LAS or LAZ sample in the document worker."""

import math
import os
import struct


def decode(fd):
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    import laspy

    header = os.pread(fd, 227, 0)
    if len(header) != 227 or header[:4] != b"LASF":
        raise ValueError("Invalid LAS header")
    offset, records = struct.unpack_from("<II", header, 96)
    size = struct.unpack_from("<H", header, 105)[0]
    if not 227 <= offset <= 8 << 20 or records > 4096 or not 20 <= size <= 1024:
        raise ValueError("Unsupported LAS record size")
    with os.fdopen(os.dup(fd), "rb") as source:
        source.seek(0)
        with laspy.open(
            source, read_evlrs=False, laz_backend=laspy.LazBackend.Lazrs
        ) as reader:
            total = reader.header.point_count
            sample = reader.read_points(min(total, 12000))
            if not len(sample):
                raise ValueError("Empty point cloud")
            points = list(zip(sample.x, sample.z, (-v for v in sample.y)))
            if any(not math.isfinite(v) or abs(v) > 1e15 for p in points for v in p):
                raise ValueError("Invalid point coordinates")
            bounds = [(float(min(a)), float(max(a))) for a in zip(*points)]
            span = max(hi - lo for lo, hi in bounds) or 1
            centre = [(hi + lo) / 2 for lo, hi in bounds]
            colours = []
            if "red" in sample.point_format.dimension_names:
                rgb = list(zip(sample.red, sample.green, sample.blue))
                divisor = 256 if max(map(max, rgb)) > 255 else 1
                colours = ["#" + bytes(int(v) // divisor for v in c).hex() for c in rgb]
            return {
                "stats": [
                    ["Points", int(total)],
                    ["Sample", len(points)],
                    ["Elevation", f"{bounds[1][0]:g} – {bounds[1][1]:g}"],
                ],
                "points": [
                    [round(float(v - c) * 2 / span, 6) for v, c in zip(p, centre)]
                    for p in points
                ],
                "colours": colours,
                "notice": "First 12,000 points." if total > 12000 else "",
            }
