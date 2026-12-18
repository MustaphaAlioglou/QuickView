"""Offline GPS previews in the isolated document worker."""

import base64
import io
import itertools
import math
import os
import zipfile
from datetime import datetime
from xml.etree import ElementTree

MAPS = {".wkt": "WKT", ".mbtiles": "MBTiles", ".gpkg": "GeoPackage"}
KINDS = {**MAPS, ".gpx": "GPX", ".kml": "KML", ".kmz": "KMZ", ".tcx": "TCX"}


def _point(lat, lon, height=None):
    lat, lon = float(lat), float(lon)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Invalid coordinates")
    if height is not None:
        height = float(height)
        if not -12000 <= height <= 100000:
            raise ValueError("Invalid elevation")
    return lat, lon, height


def _segments(root):
    if root.tag in ("gpx", "trk", "rte"):
        for node in root.iter():
            if node.tag in ("trkseg", "rte", "wpt"):
                points = [node] if node.tag == "wpt" else node
                yield [
                    _point(p.get("lat", ""), p.get("lon", ""), p.findtext("ele"))
                    for p in points
                    if p.tag in ("trkpt", "rtept", "wpt")
                ]
    elif root.tag in ("TrainingCenterDatabase", "Track"):
        for track in root.iter("Track"):
            yield [
                _point(
                    p.findtext("Position/LatitudeDegrees", ""),
                    p.findtext("Position/LongitudeDegrees", ""),
                    p.findtext("AltitudeMeters"),
                )
                for p in track.findall("Trackpoint")
                if p.find("Position") is not None
            ]
    elif root.tag in ("kml", "Placemark"):
        for track in root.iter("Track"):
            segment = []
            for coord in track.findall("coord"):
                if coord.text:
                    lon, lat, *height = coord.text.split()
                    segment.append(_point(lat, lon, *height))
            yield segment
        for node in root.iter("coordinates"):
            segment = []
            for item in (node.text or "").split():
                lon, lat, *height = item.split(",")
                segment.append(_point(lat, lon, *height))
            yield segment


def _distance(a, b):
    lat, lon, _ = a
    y, x, _ = b
    h = (
        math.sin(math.radians(y - lat) / 2) ** 2
        + math.cos(math.radians(lat))
        * math.cos(math.radians(y))
        * math.sin(math.radians(x - lon) / 2) ** 2
    )
    return 12742 * math.asin(math.sqrt(min(1, h)))


def decode(fd, ext, layer=0, mode="elevation"):

    if ext in MAPS:
        from qv.documents import offline_maps

        return offline_maps.decode(fd, ext, layer, mode)
    limit = 8 << 20
    if ext == ".kmz":
        with os.fdopen(os.dup(fd), "rb") as file, zipfile.ZipFile(file) as archive:
            names = [n for n in archive.namelist() if n.lower().endswith(".kml")]
            if not names:
                raise ValueError("No KML document in archive")
            with archive.open("doc.kml" if "doc.kml" in names else names[0]) as member:
                raw = member.read(limit + 1)
    else:
        raw = os.pread(fd, limit + 1, 0)
    if len(raw) > limit or b"<!DOCTYPE" in raw or b"\0" in raw:
        raise ValueError("Expected up to 8 MiB of UTF-8 route XML without a DTD")
    source = raw.decode("utf-8-sig")
    root = ElementTree.fromstring(source)
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    tags = {
        "gpx": ("trk", "rte"),
        "kml": ("Placemark",),
        "TrainingCenterDatabase": ("Track",),
    }
    tracks = [n for n in root.iter() if n.tag in tags.get(root.tag, ())]
    layers = ["All Tracks"]
    if len(tracks) > 1:
        layers.extend(
            (n.findtext("name") or f"Track {i}")[:80]
            for i, n in enumerate(tracks[:200], 1)
        )
        if 0 < layer < len(layers):
            root = tracks[layer - 1]
    segments = [s for s in _segments(root) if s]
    labels = {}
    for node in root.iter("wpt"):
        if node.findtext("name"):
            labels[_point(node.get("lat", ""), node.get("lon", ""))[:2]] = (
                node.findtext("name")[:80]
            )
    for node in root.iter("Placemark"):
        point = node.findtext("Point/coordinates")
        if point and node.findtext("name"):
            lon, lat, *_ = point.strip().split(",")
            labels[_point(lat, lon)[:2]] = node.findtext("name")[:80]
    doc = _render(segments, labels, source, mode)
    if len(layers) > 1:
        doc["layers"] = layers
    timestamps = [
        stamp.text
        for p in root.iter()
        if p.tag in ("trkpt", "rtept", "Trackpoint", "Track")
        for stamp in p
        if stamp.tag in ("time", "Time", "when") and stamp.text
    ]
    if timestamps:
        first, last = timestamps[0], timestamps[-1]
        try:
            # Python 3.10 requires an explicit UTC offset.
            start, end = (
                datetime.fromisoformat(
                    t.removesuffix("Z") + "+00:00" if t.endswith("Z") else t
                )
                for t in (first, last)
            )
            duration = end - start
        except (ValueError, OverflowError, TypeError):
            pass
        else:
            doc["rows"].extend([["Start", first[:64]], ["End", last[:64]]])
            if duration.total_seconds() > 0:
                doc["rows"].append(["Duration", str(duration)])
    return doc


def geojson(doc, mode="elevation"):
    segments, labels = [], {}

    def visit(item, name=""):
        kind = item["type"]
        if kind in ("FeatureCollection", "GeometryCollection"):
            for child in item.get("features", item.get("geometries", [])):
                visit(child)
        elif kind == "Feature":
            if item.get("geometry"):
                visit(
                    item["geometry"],
                    str((item.get("properties") or {}).get("name", ""))[:80],
                )
        else:
            coords = item["coordinates"]
            if kind == "Point":
                paths = [[coords]]
            elif kind == "MultiPoint":
                paths = [[p] for p in coords]
            elif kind == "LineString":
                paths = [coords]
            elif kind in ("Polygon", "MultiLineString"):
                paths = coords
            elif kind == "MultiPolygon":
                paths = itertools.chain.from_iterable(coords)
            else:
                return
            for path in paths:
                line = [_point(p[1], p[0], p[2] if len(p) > 2 else None) for p in path]
                if line:
                    segments.append(line)
                    if name:
                        labels[line[0][:2]] = name

    visit(doc)
    return _render(segments, labels, "", mode)


def _render(segments, labels, source, mode):
    from PIL import Image, ImageDraw, ImageFont

    points = [p for segment in segments for p in segment]
    if not 1 <= len(points) <= 100000:
        raise ValueError("Expected 1–100,000 GPS points")

    distance = ascent = descent = 0
    profiles = []
    for segment in segments:
        if len(segment) < 2:
            continue
        profile = [(distance, segment[0][2])]
        for a, b in itertools.pairwise(segment):
            distance += _distance(a, b)
            if a[2] is not None and b[2] is not None:
                ascent += max(0, b[2] - a[2])
                descent += max(0, a[2] - b[2])
            profile.append((distance, b[2]))
        profiles.append(profile)

    stats = [["Distance", f"{distance:.2f} km"], ["Points", str(len(points))]]
    rows = [*stats, ["Segments", str(len(segments))]]
    if any(
        abs(a[1] - b[1]) > 180 for line in segments for a, b in itertools.pairwise(line)
    ):
        rows.append(["Date Line", "Crossed"])
    labels = dict(itertools.islice(labels.items(), 200))
    rows.extend(["Waypoint", name] for name in labels.values())
    heights = [z for profile in profiles for _, z in profile if z is not None]
    if heights:
        rows.extend(
            [["Lowest", f"{min(heights):.0f} m"], ["Highest", f"{max(heights):.0f} m"]]
        )
    chart = distance > 0 and all(
        z is not None for profile in profiles for _, z in profile
    )
    if chart:
        rows.extend([["Ascent", f"{ascent:.0f} m"], ["Descent", f"{descent:.0f} m"]])

    image = Image.new("RGB", (1200, 900 if chart else 640), "#191c22")
    draw = ImageDraw.Draw(image)
    # Wrap around the first longitude so short date-line crossings stay local.
    origin = points[0][1]
    factor = math.cos(math.radians(sum(p[0] for p in points) / len(points)))
    paths = [
        [(((lon - origin + 180) % 360 - 180) * factor, -lat) for lat, lon, _ in segment]
        for segment in segments
    ]
    xs, ys = zip(*(p for path in paths for p in path))
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    scale = min(1100 / max(max(xs) - min(xs), 1e-9), 540 / max(max(ys) - min(ys), 1e-9))
    try:
        font = ImageFont.load_default(size=24)
    except TypeError:  # Pillow before 10.1
        font = ImageFont.load_default()
    if chart:
        low, high = min(heights), max(heights)

    def track(line, values, width):
        if not chart or mode == "solid" or high == low:
            draw.line(line, "#ffc06b", width=width)
            return
        for pair, (z0,z1) in zip(itertools.pairwise(line),itertools.pairwise(values)):
            t=((z0+z1)/2-low)/(high-low)
            colour=(round(62+190*t),round(178+60*min(t,1-t)),round(252-150*t))
            draw.line(pair, colour, width=width)

    samples = []
    profile_iter = iter(profiles)
    for path, segment in zip(paths, segments):
        line = [(600 + (x - cx) * scale, 320 + (y - cy) * scale) for x, y in path]
        track(line, (p[2] for p in segment), 6)
        draw.ellipse(_marker(line[0]), "#76dfb0")
        if len(line) > 1:
            if chart:
                samples.extend(
                    [d, z, x, y] for (d, z), (x, y) in zip(next(profile_iter), line)
                )
            draw.ellipse(_marker(line[-1]), "#ff8893")
        if label := labels.pop(segment[0][:2], None):
            x, y = line[0]
            draw.text(
                (x + 12 if x < 600 else x - 12, y),
                label[:36],
                anchor="lm" if x < 600 else "rm",
                font=font,
                stroke_width=2,
                stroke_fill="#191c22",
            )
    if chart:
        draw.rectangle((0, 640, 1200, 900), "#242831")
        draw.text((40, 660), f"Elevation   {low:.0f} to {high:.0f} m", font=font)
        draw.text((1160, 660), f"{distance:.2f} km", font=font, anchor="ra")
        for profile in profiles:
            line = [
                (40 + 1120 * d / distance, 860 - 140 * (z - low) / max(1, high - low))
                for d, z in profile
            ]
            track(line,(p[1] for p in profile),4)
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return {
        "profile": samples[: -1 : max(1, math.ceil(len(samples) / 2000))] + samples[-1:]
        if samples
        else [],
        "image_b64": base64.b64encode(buf.getvalue()).decode(),
        "headers": ["Property", "Value"],
        "rows": rows,
        "stats": stats,
        "source": source[:240000],
        "source_title": "Source" if len(source) <= 240000 else "Source (Excerpt)",
    }


def _marker(point):
    x, y = point
    return x - 10, y - 10, x + 10, y + 10
