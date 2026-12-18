"""Small, offline map samples for the isolated document worker."""

import base64
import io
import math
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from qv.documents import routes


def _geometries(values, crs, mode):
    # Limit NumPy's virtual memory and thread pool inside the worker.
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    import shapely

    if crs not in (4326, 3857):
        raise ValueError("Expected WGS 84 or Web Mercator coordinates.")
    features = []
    count = 0
    for value in values:
        if isinstance(value, str):
            shape = shapely.from_wkt(value)
        else:
            if not isinstance(value, bytes) or value[:3] != b"GP\0" or len(value) < 9:
                raise ValueError("Invalid GeoPackage header")
            envelope = (value[3] >> 1) & 7
            if envelope > 4:
                raise ValueError("Invalid GeoPackage envelope")
            offset = 8 + (0, 32, 48, 48, 64)[envelope]
            shape = shapely.from_wkb(value[offset:])
        count += shapely.get_num_coordinates(shape)
        if count > 100000:
            raise ValueError("Map exceeds the preview limit")
        if shape.is_empty:
            continue
        if crs == 3857:
            from shapely.ops import transform

            def project(x, y, z=None):
                lon = math.degrees(x / 6378137)
                lat = math.degrees(math.atan(math.sinh(y / 6378137)))
                return (lon, lat) if z is None else (lon, lat, z)

            shape = transform(project, shape)
        features.append(shape.__geo_interface__)
    doc = routes.geojson({"type": "GeometryCollection", "geometries": features}, mode)
    doc["rows"].extend(
        [["Features", str(len(features))], ["Coordinates", f"EPSG:{crs}"]]
    )
    return doc


def _tiles(db, table, zoom, tms):
    from PIL import Image

    bounds = db.execute(
        f'SELECT min(tile_column),max(tile_column),min(tile_row),max(tile_row) FROM "{table}" WHERE zoom_level=?',
        (zoom,),
    ).fetchone()
    if not all(isinstance(n, int) and 0 <= n < 2**32 for n in bounds):
        raise ValueError("Invalid tile index")
    a, b, c, d = bounds
    # Start from a populated tile, including for sparse maps.
    x0, y0 = db.execute(
        f'SELECT tile_column,tile_row FROM "{table}" WHERE zoom_level=? ORDER BY tile_row, tile_column LIMIT 1',
        (zoom,),
    ).fetchone()
    w, h = min(4, b - x0 + 1), min(4, d - y0 + 1)
    mosaic = None
    for x, y, data in db.execute(
        f'SELECT tile_column,tile_row,tile_data FROM "{table}" WHERE zoom_level=? AND tile_column BETWEEN ? AND ? AND tile_row BETWEEN ? AND ? LIMIT 16',
        (zoom, x0, x0 + w - 1, y0, y0 + h - 1),
    ):
        with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as tile:
            if not 1 <= tile.width == tile.height <= 2048:
                raise ValueError("Expected a square raster tile")
            if mosaic is None:
                size = min(tile.width, 256)
                mosaic = Image.new("RGB", (w * size, h * size), "#191c22")
            row = h - 1 - (y - y0) if tms else y - y0
            mosaic.paste(
                tile.convert("RGB").resize((size, size)), ((x - x0) * size, row * size)
            )
    if mosaic is None:
        raise ValueError("No raster tiles")
    buf = io.BytesIO()
    mosaic.save(buf, "PNG")
    return {
        "headers": ["Property", "Value"],
        "rows": [
            ["Table", table],
            ["Zoom", str(zoom)],
            ["Columns", f"{a}–{b}"],
            ["Rows", f"{c}–{d}"],
        ],
        "stats": [["Zoom", zoom], ["Grid", f"{w} × {h}"]],
        "image_b64": base64.b64encode(buf.getvalue()).decode(),
        "notice": "Raster sample of up to 4 × 4 tiles.",
    }


def decode(fd, ext, layer, mode="elevation"):
    from qv.documents.extra_readers import _read

    if ext == ".wkt":
        text = _read(fd, 2 << 20).decode("utf-8-sig")
        doc = _geometries([text], 4326, mode)
        doc["source"] = text[:240000]
        return doc
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "map.db"
        path.write_bytes(_read(fd, 64 << 20))
        with closing(
            sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
        ) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            if hasattr(db, "setlimit"):
                db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 4 << 20)
            mb = ext == ".mbtiles"
            tables = (
                [("tiles", "tiles")]
                if mb
                else db.execute(
                    "SELECT table_name, data_type FROM gpkg_contents WHERE data_type IN ('features','tiles') ORDER BY table_name LIMIT 64"
                )
            )
            choices = []
            for name, kind in tables:
                if not isinstance(name, str) or len(name) > 256:
                    continue
                table = name.replace('"', '""')
                if kind == "tiles":
                    for (z,) in db.execute(
                        f'SELECT DISTINCT zoom_level FROM "{table}" ORDER BY zoom_level LIMIT 32'
                    ):
                        if isinstance(z, int) and 0 <= z <= 32:
                            choices.append(
                                (("" if mb else name + " · ") + f"Zoom {z}", table, z)
                            )
                else:
                    choices.append((name, table, None))
                if len(choices) >= 200:
                    break
            if not 0 <= layer < min(200, len(choices)):
                raise ValueError("No map layer")
            name, table, z = choices[layer]
            if z is not None:
                doc = _tiles(db, table, z, mb)
            else:
                col, crs = db.execute(
                    "SELECT column_name,srs_id FROM gpkg_geometry_columns WHERE table_name=?",
                    (name,),
                ).fetchone()
                col = col.replace('"', '""')
                values = db.execute(
                    f'SELECT "{col}" FROM "{table}" WHERE "{col}" IS NOT NULL LIMIT 1000'
                )
                doc = _geometries((v for (v,) in values), crs, mode)
                doc["notice"] = "Up to 1,000 features from the selected layer."
            doc["layers"] = [choice[0] for choice in choices[:200]]
            return doc
