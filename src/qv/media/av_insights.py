"""Bounded metadata and media analysis in the one-shot sandbox."""
import json
import os
import re
import subprocess
import tempfile


def _run(fd, args, *, stderr=False, limit=2 << 20):
    os.lseek(fd, 0, os.SEEK_SET)
    with tempfile.TemporaryFile() as output:
        subprocess.run(args, stdin=fd, stdout=subprocess.DEVNULL if stderr else output,
                       stderr=output if stderr else subprocess.DEVNULL,
                       timeout=8, check=True, env={'HOME': '/tmp', 'PATH': '/usr/bin'})
        output.seek(0)
        data = output.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Result too large")
        return data


def photo(fd):
    # Explicit fields omit temporary filenames, binary payloads and maker-note offsets.
    fields = ("Make Model LensModel ImageSize FileType MIMEType Orientation BitDepth "
              "ColorSpace ProfileDescription ProfileVersion ColorComponents Compression "
              "ColorMode ExposureTime ExposureProgram MeteringMode Flash WhiteBalance "
              "ShutterSpeed FNumber ISO FocalLength FocalLengthIn35mmFormat DateTimeOriginal "
              "GPSLatitude GPSLongitude GPSAltitude GPSPosition Artist Copyright Creator "
              "Rating Label Software HistoryAction HistorySoftwareAgent ModifyDate")
    doc, = json.loads(_run(fd, ['/usr/bin/exiftool', '-j', '-s', *('-'+field for field in fields.split()), '-']))
    tags = {}
    for key, value in doc.items():
        if key in fields.split():
            label = re.sub(r'(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])', ' ', key)
            tags[label] = str(value)[:256]
    result = {'tags': tags}
    for prop, tag in (('gps', 'GPSPosition'), ('icc', 'ProfileDescription'), ('camera', 'Model'),
                      ('lens', 'LensModel'), ('taken', 'DateTimeOriginal')):
        if doc.get(tag):
            result[prop] = str(doc[tag])[:200]
    return result


def enrich_photo(fd, meta):
    try:
        extra = photo(fd)
    except (ValueError, OSError, subprocess.SubprocessError, RecursionError):
        return
    meta["tags"] = {**extra.pop("tags"), **meta.get("tags", {})}
    for key, value in extra.items():
        if not meta.get(key):
            meta[key] = value


def _embedded(fd):
    from PIL import Image
    import io
    for tag in ('PreviewImage', 'JpgFromRaw', 'ThumbnailImage'):
        raw = _run(fd, ['/usr/bin/exiftool', '-b', '-' + tag, '-'], limit=12 << 20)
        if raw:
            with Image.open(io.BytesIO(raw), formats=['JPEG', 'PNG']) as image:
                if image.width * image.height > 32_000_000:
                    continue
                image.thumbnail((1280, 1280))
                image = image.convert('RGBA')
                return image.width.to_bytes(2, "big") + image.height.to_bytes(2, "big") + image.tobytes()
    raise ValueError("No embedded image")


def _bitrate(fd, stream):
    """Report a packet-weighted range in approximately one-second windows."""
    raw = _run(fd, ["/usr/bin/ffprobe", "-v", "error", "-select_streams", f"a:{stream}",
                    "-read_intervals", "%+120", "-show_packets", "-show_entries",
                    "packet=duration_time,size", "-of", "csv=p=0", "-protocol_whitelist", "fd",
                    "-fd", "0", "fd:"])
    rates = []
    duration = size = 0
    for packet in raw.splitlines():
        values = packet.split(b",")
        if len(values) < 2 or not values[1].isdigit():
            continue
        seconds = float(values[0])
        if not 0 < seconds < 10:
            continue
        duration += seconds
        size += int(values[1])
        if duration >= 0.95:
            rates.append(round(size * .008 / duration))
            size = duration = 0
    if rates:
        return f"{min(rates)}–{max(rates)} kb/s" if min(rates) != max(rates) else f"{rates[0]} kb/s"


def _loudness(fd, stream, args):
    raw = _run(fd, [*args, '-map', '0:a:' + str(stream), '-af',
                    'atrim=end=120,ebur128=peak=true:framelog=verbose', '-f', 'null', '-'], stderr=True)
    summary = raw.decode(errors='replace').rsplit('Summary:', 1)[-1]
    stats = {}
    for key, title in (('I', 'Integrated'), ('LRA', 'Loudness Range'), ('Peak', 'True Peak')):
        match = re.search(rf'\b{key}:\s+([-\d.inf]+ [a-zA-Z]+)', summary)
        if match:
            stats[title] = match.group(1)
    if not stats:
        raise ValueError("Loudness unavailable")
    try:
        if rate := _bitrate(fd, stream):
            stats["Bit Rate"] = rate
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    return stats


def decode(fd, kind, stream):
    from qv.rendering.renderers import _subtitle_cues
    if type(stream) is not int or not 0 <= stream < 64:
        raise ValueError('Invalid stream')
    args = ['/usr/bin/ffmpeg', '-nostdin', '-threads', '2', '-v', 'info' if kind == 'loudness' else 'error',
            '-protocol_whitelist', 'fd', '-fd', '0', '-i', 'fd:']
    if kind == 'photo':
        data = photo(fd)
    elif kind == 'embedded':
        return _embedded(fd)
    elif kind == 'lrc':
        os.lseek(fd, 0, os.SEEK_SET)
        data = os.read(fd, 65536).decode("utf-8-sig", errors="replace")
    elif kind == 'scenes':
        raw = _run(fd, [*args, '-map', '0:V:0', '-t', '120', '-vf',
                        "trim=end=120,fps=3,scale=160:90,select='gt(scene,0.30)',metadata=print:file=-",
                        '-fps_mode', 'vfr', '-f', 'null', '-'])
        data = [round(1000 * float(t)) for t in re.findall(rb"pts_time:([0-9.]+)", raw)][:100]
    elif kind == 'poster':
        return _run(fd, [*args, '-map', '0:v:0', '-frames:v', '1', '-vf',
                         'scale=720:440:force_original_aspect_ratio=decrease',
                         '-c:v', 'png', '-f', 'image2pipe', 'pipe:1'])
    elif kind == 'cover':
        data = _run(fd, [*args, '-map', f'0:{stream}', '-frames:v', '1', '-vf',
                         'scale=640:640:force_original_aspect_ratio=decrease,pad=640:640:(ow-iw)/2:(oh-ih)/2',
                         '-pix_fmt', 'rgba', '-f', 'rawvideo', 'pipe:1'])
        if len(data) != 640 * 640 * 4:
            raise ValueError('No cover')
        return data
    elif kind == 'transcript':
        srt = _run(fd, [*args, '-map', f'0:s:{stream}', '-f', 'srt', 'pipe:1']).decode(errors='replace')
        data = []
        def timestamp(text):
            h, m, s = text.replace(',', '.').split(':')
            return round(1000 * (3600 * int(h) + 60 * int(m) + float(s)))

        for start, end, line in _subtitle_cues(srt.replace('\r\n', '\n'), 'srt')[:5000]:
            pos, stop = timestamp(start), timestamp(end)
            if 0 <= pos < stop < 2**31:
                data.append([pos, line[:512], stop])
        data.sort(key=lambda row: row[0])
    elif kind == 'loudness':
        data = _loudness(fd, stream, args)
    else:
        raise ValueError('Unknown analysis')
    return json.dumps(data).encode()
