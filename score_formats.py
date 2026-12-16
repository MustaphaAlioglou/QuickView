"""Read-only worker previews of scores and Audacity projects."""

import base64
import io
import math
import os
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path
from xml.etree import ElementTree as ET

KINDS = {
    ".musicxml": "MusicXML",
    ".mxl": "MusicXML",
    ".mscx": "MuseScore",
    ".mscz": "MuseScore",
    ".aup": "Audacity",
    ".aup3": "Audacity",
}
MIB = 1 << 20
AUP3_MAX_BYTES = 128 * MIB
COLORS = ("#72bae5", "#f6bc70", "#a4d393", "#ba9ae1", "#ef8d99")
PITCHES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def _png(image):
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _xml(data):
    if b"<!ENTITY" in data.replace(b"\0", b""):
        raise ValueError("XML entities are unsupported.")
    root = ET.fromstring(data)
    for el in root.iter():
        el.tag = el.tag.rsplit("}", 1)[-1]
    return root


def _member(archive, name, limit=8 * MIB):
    with archive.open(name) as file:
        data = file.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Score exceeds the preview limit.")
    return data


def _compressed(fd):
    from PIL import Image

    with os.fdopen(os.dup(fd), "rb") as file, zipfile.ZipFile(file) as archive:
        names = archive.namelist()
        score = None
        if "META-INF/container.xml" in names:
            manifest = _xml(_member(archive, "META-INF/container.xml", 131072))
            score = next(
                (r.get("full-path") for r in manifest.iter("rootfile") if r.get("full-path") in names), None
            )
        if not score:
            score = next(
                (
                    f
                    for f in names
                    if not f.startswith("META-INF/") and f.lower().endswith((".mscx", ".xml", ".musicxml"))
                ),
                None,
            )
        if not score:
            raise ValueError("No score in archive.")
        image = None
        if "Thumbnails/thumbnail.png" in names:
            try:
                with Image.open(
                    io.BytesIO(_member(archive, "Thumbnails/thumbnail.png", 4 * MIB)), formats=["PNG"]
                ) as thumb:
                    if thumb.width * thumb.height <= 12_000_000:
                        thumb.thumbnail((1500, 1500))
                        image = _png(thumb)
            except (OSError, ValueError, Image.DecompressionBombError):
                pass
        return _member(archive, score), image


def _number(text, default=0):
    try:
        value = float(text)
        if math.isfinite(value) and abs(value) <= 1e12:
            return value
    except (TypeError, ValueError, OverflowError):
        pass
    return default


def _pitch(note):
    pitch = note.find("pitch")
    if pitch is None:
        return None
    step = pitch.findtext("step")
    if step in PITCHES:
        value = (
            (int(_number(pitch.findtext("octave"))) + 1) * 12
            + PITCHES.index(step)
            + int(_number(pitch.findtext("alter")))
        )
    else:
        value = int(_number(pitch.text, -1))
    return value if 0 <= value <= 127 else None


def _key(value):
    return PITCHES[value % 12] + str(value // 12 - 1)


def _roll(points, count):
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (1200, 400), "#202329")
    draw = ImageDraw.Draw(image)
    low = max(0, min(p for _, _, p in points) - 2)
    high = max(low + 12, max(p for _, _, p in points) + 2)
    dy = 360 / (high - low + 1)
    dx = 1100 / count
    for p in range(low, high + 1):
        y = 20 + (high - p) * dy
        if p % 12 == 0:
            draw.text((18, y), _key(p), fill="#e5e8f1")
        if "#" in PITCHES[p % 12]:
            draw.rectangle((66, y, 1166, y + dy), fill="#2b2e35")
    for i in range(count):
        draw.line((66 + dx * i, 18, 66 + dx * i, 380), fill="#505866")
        if i % 2 == 0:
            draw.text((68 + dx * i, 382), str(i + 1), fill="#a3b0c0")
    for part, beat, p in points:
        x, y = 67 + beat * dx, 20 + (high - p) * dy
        draw.rounded_rectangle(
            (x, y, min(1167, x + max(3, min(38, dx / 5))), y + max(2, dy - 1)),
            2,
            fill=COLORS[part % len(COLORS)],
        )
    return _png(image)


def _parts(root):
    if root.tag == "museScore":
        names = {}
        for part in root.findall("Score/Part"):
            for staff in part.findall("Staff"):
                names[staff.get("id")] = part.findtext("trackName") or part.findtext("Instrument/longName")
        for staff in root.findall("Score/Staff"):
            yield names.get(staff.get("id")), staff.findall("Measure")
    elif root.tag == "score-partwise":
        names = {p.get("id"): p.findtext("part-name") for p in root.findall("part-list/score-part")}
        for part in root.findall("part"):
            yield names.get(part.get("id")), part.findall("measure")
    elif root.tag == "score-timewise":
        names = {p.get("id"): p.findtext("part-name") for p in root.findall("part-list/score-part")}
        grouped = {}
        for part in root.findall("measure/part"):
            grouped.setdefault(part.get("id"), []).append(part)
        for key, measures in grouped.items():
            yield names.get(key), measures
    else:
        raise ValueError("Unsupported score format.")


def _score(root, thumbnail):
    title = (
        root.findtext("work/work-title")
        or root.findtext("movement-title")
        or root.findtext("Score/metaTag[@name='workTitle']")
    )
    author = root.findtext("identification/creator[@type='composer']") or root.findtext(
        "Score/metaTag[@name='composer']"
    )
    rows, points = [], []
    max_bars = 0
    for i, (name, measures) in enumerate(_parts(root)):
        if i >= 128:
            break
        max_bars = max(max_bars, len(measures))
        pitches = []
        for index, measure in enumerate(measures):
            keys = [
                key for n in measure.iter() if n.tag in ("note", "Note") and (key := _pitch(n)) is not None
            ]
            pitches.extend(keys)
            if index < 32 and len(points) < 12000:
                points.extend((i, index + j / len(keys), key) for j, key in enumerate(keys[:256]))
        extent = f"{_key(min(pitches))} – {_key(max(pitches))}" if pitches else "—"
        rows.append([(name or f"Part {i + 1}")[:128], str(len(measures)), str(len(pitches)), extent])
    stats = [
        [k, v[:240]]
        for k, v in (
            ("Title", title),
            ("Composer", author),
            ("Parts", str(len(rows))),
            ("Measures", str(max_bars)),
        )
        if v
    ]
    doc = {
        "headers": ["Part", "Measures", "Notes", "Pitch Range"],
        "rows": rows,
        "stats": stats,
        "notice": "Up to 128 parts.",
    }
    if thumbnail:
        doc.update(image_b64=thumbnail, notice="Embedded score preview.")
    elif points:
        doc.update(
            image_b64=_roll(points, min(max_bars, 32)),
            notice="Pitch by measure · Up to 32 measures in note order, with approximate spacing.",
        )
    return doc


def _audacity(root):
    from PIL import Image, ImageDraw

    if root.tag != "project":
        raise ValueError("Invalid Audacity project.")
    rows, lanes = [], []
    rate = max(1, _number(root.get("rate"), 44100))
    for track in root:
        if len(rows) >= 100:
            break
        if track.tag not in ("wavetrack", "labeltrack", "notetrack", "timetrack"):
            continue
        spans = []
        clips = track.findall("waveclip")
        for clip in (clips or [track])[:256]:
            start = _number(clip.get("offset"))
            length = sum(max(0, _number(s.get("numsamples"))) for s in clip.iter("sequence"))
            spans.append((start, start + length / max(1, _number(track.get("rate"), rate))))
        if track.tag == "labeltrack":
            spans = [
                (_number(label.get("t")), _number(label.get("t1")))
                for label in track.findall("label")[:256]
            ]
        end = max((x[1] for x in spans), default=0)
        rows.append(
            [track.get("name", "Untitled")[:128], track.tag[:-5].title(), str(len(spans)), f"{end:.2f} s"]
        )
        lanes.append(spans)
    doc = {
        "headers": ["Track", "Type", "Regions", "End"],
        "rows": rows,
        "stats": [["Rate", f"{rate:g} Hz"], ["Tracks", str(len(rows))]],
        "notice": "Track regions only · Up to 100 tracks and 256 regions per track. External audio stays unopened.",
    }
    end = max((e for spans in lanes for _, e in spans), default=0)
    if end > 0:
        image = Image.new("RGB", (1100, 48 * min(24, len(rows))), "#202329")
        draw = ImageDraw.Draw(image)
        for i, spans in enumerate(lanes[:24]):
            draw.text((10, i * 48 + 16), str(i + 1), fill="#eeeeee")
            for start, stop in spans:
                a, b = sorted(max(0, min(1050, int(v / end * 1050))) for v in (start, stop))
                draw.rectangle((32 + a, i * 48 + 6, 34 + b, i * 48 + 42), fill=COLORS[i % len(COLORS)])
        doc["image_b64"] = _png(image)
    return doc


def _sample_blocks(fd):
    # sqlite3 resolves /proc/self/fd outside the worker. Copy in chunks to its private tmpfs.
    from PIL import Image, ImageDraw

    size = os.fstat(fd).st_size
    if size > AUP3_MAX_BYTES:
        raise ValueError(f"Audacity projects are limited to {AUP3_MAX_BYTES // MIB} MiB.")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "audio.db"
        with path.open("wb") as dest:
            for pos in range(0, size, MIB):
                dest.write(os.pread(fd, MIB, pos))
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            if hasattr(db, "setlimit"):
                db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 8 * MIB)
            if not db.execute(
                "SELECT 1 FROM pragma_table_list WHERE name='sampleblocks' AND type='table'"
            ).fetchone():
                raise ValueError("Missing Audacity sample blocks.")
            count = db.execute("SELECT count(*) FROM sampleblocks").fetchone()[0]
            rows = []
            levels = []
            for key, lo, hi, rms in db.execute(
                "SELECT blockid,summin,summax,sumrms FROM sampleblocks ORDER BY blockid LIMIT 512"
            ):
                levels.append([_number(v) for v in (lo, hi, rms)])
                if len(rows) < 100:
                    rows.append([str(key)[:32], *(f"{v:.3f}" for v in levels[-1])])
    doc = {
        "headers": ["Block", "Minimum", "Maximum", "RMS"],
        "rows": rows,
        "stats": [["Sample Blocks", str(count)]],
        "notice": "Stored block levels in ID order · First 512 blocks in the chart and 100 rows. Timeline edits are excluded.",
    }
    if levels:
        image = Image.new("RGB", (1100, 320), "#202329")
        draw = ImageDraw.Draw(image)
        draw.line((10, 160, 1090, 160), fill="#505866")
        step = 1080 / len(levels)
        for i, (lo, hi, rms) in enumerate(levels):
            x = 10 + (i + 0.5) * step
            for a, b, color in ((lo, hi, COLORS[0]), (-rms, rms, COLORS[2])):
                draw.line(
                    (x, 160 - 145 * max(-1, min(a, 1)), x, 160 - 145 * max(-1, min(b, 1))),
                    fill=color,
                    width=max(1, min(72, int(step) - 1)),
                )
        doc["image_b64"] = _png(image)
    return doc


def decode(fd, name):
    ext = Path(name).suffix.lower()
    if ext == ".aup3":
        return _sample_blocks(fd)
    thumb = None
    if ext in (".mxl", ".mscz"):
        if os.fstat(fd).st_size > 128 * MIB:
            raise ValueError("Compressed score exceeds 128 MiB.")
        data, thumb = _compressed(fd)
    else:
        data = os.pread(fd, 8 * MIB + 1, 0)
        if len(data) > 8 * MIB:
            raise ValueError("Project XML exceeds 8 MiB.")
    root = _xml(data)
    doc = _audacity(root) if ext == ".aup" else _score(root, thumb)
    doc["source"] = data[: 256 * 1024].decode("utf-8-sig", "replace")
    return doc
