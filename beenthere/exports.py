"""Streaming file formats shared by the map, consolidation and Python callers."""
import csv
from dataclasses import dataclass
from itertools import groupby, islice
import json
from math import cos, radians, sin
from operator import itemgetter
from pathlib import Path

from . import APP_NAME
from .operation import checkpoint, finish

RADIUS_M = 6_371_000
EXTENSIONS = {"csv": ".csv", "xyz": ".csv", "obj": ".obj", "geojson": ".geojson"}
XYZ_FIELDS = ("x", "y", "z", "elapsed_s", "segment_s", "segment_id", "timestamp_ms",
              "source_id", "observation_id", "sample_kind", "left_observation_id",
              "right_observation_id", "conflict", "latitude", "longitude", "altitude_m",
              "accuracy_m", "metres_per_unit", "layout")


@dataclass(frozen=True)
class Options:
    format: str = "csv"
    layout: str = "local"
    metres_per_unit: int = 1

    def __post_init__(self):
        if self.format not in EXTENSIONS or self.layout not in ("local", "globe"):
            raise ValueError("Unknown format or coordinate layout.")
        if self.metres_per_unit not in (1, 1000):
            raise ValueError("Choose metres or kilometres.")


def _project(rows, options):
    """Y-up coordinates. Keep each segment on one side of the projection seam."""
    origin = None
    scale = options.metres_per_unit
    for row in rows:
        lat, lon = row["latitude"], row["longitude"]
        height = row.get("altitude_m") or 0
        if options.layout == "globe":
            radius = (RADIUS_M + height) / scale
            ring = radius * cos(radians(lat))
            xyz = ring * sin(radians(lon)), radius * sin(radians(lat)), ring * cos(radians(lon))
        else:
            if origin is None:
                origin = lat, lon
                east = RADIUS_M * cos(radians(lat)) / scale
                previous = None
            if row["segment_id"] != previous:
                shift = -360 * round((lon - origin[1]) / 360)
                previous = row["segment_id"]
            xyz = (east * radians(lon + shift - origin[1]), height / scale,
                   RADIUS_M * radians(origin[0] - lat) / scale)
        yield row, xyz


def _xyz(stream, rows, options):
    writer = csv.DictWriter(stream, fieldnames=XYZ_FIELDS, extrasaction="ignore")
    writer.writeheader()
    start = previous = None
    for row, (x, y, z) in _project(rows, options):
        t = row["timestamp_ms"]
        if start is None:
            start = t
        if row["segment_id"] != previous:
            segment_start = t
            previous = row["segment_id"]
        writer.writerow(dict(row, x=x, y=y, z=z, elapsed_s=(t-start)/1000,
                             segment_s=(t-segment_start)/1000, layout=options.layout,
                             metres_per_unit=options.metres_per_unit))


def _obj(stream, rows, options):
    stream.write(f"# {APP_NAME} | {options.layout} | Y up | {options.metres_per_unit} m/unit\n")
    index = 0
    for segment, points in groupby(_project(rows, options), key=lambda pair: pair[0]["segment_id"]):
        first = index + 1
        for row, (x, y, z) in points:
            index += 1
            if index == first:
                stream.write(f"g segment_{segment}_source_{row['source_id']}\n")
            if row["sample_kind"] == "interpolated":
                stream.write(f"# interpolated {row['timestamp_ms']} {row['left_observation_id']} "
                             f"{row['right_observation_id']}\n")
            stream.write(f"v {x:.9f} {y:.9f} {z:.9f}\n")
        if first == index:
            stream.write(f"p {index}\n")
        else:
            stream.write("l")
            for i in range(first, index + 1, 2048):
                checkpoint()
                stream.write(" " + " ".join(map(str, range(i, min(index + 1, i + 2048)))))
            stream.write("\n")


def _geojson(stream, rows):
    """Limit coordinate arrays in memory. Parts share an endpoint for continuity."""
    stream.write('{"type":"FeatureCollection","features":[')
    separator = ""
    for segment, points in groupby(rows, key=itemgetter("segment_id")):
        part, tail = 0, []
        while batch := list(islice(points, 4096)):
            chunk = tail + batch
            tail = [chunk[-1]]
            coords = [[r["longitude"], r["latitude"]] for r in chunk]
            props = dict(segment_id=segment, part=part, source_id=chunk[0]["source_id"])
            for key in ("timestamp_ms", "altitude_m", "accuracy_m", "conflict", "observation_id",
                        "sample_kind", "left_observation_id", "right_observation_id"):
                props[key] = [r.get(key) for r in chunk]
            geometry = (dict(type="Point", coordinates=coords[0]) if len(chunk) == 1
                        else dict(type="LineString", coordinates=coords))
            stream.write(separator)
            stream.write(json.dumps(dict(type="Feature", properties=props, geometry=geometry),
                                    separators=(",", ":"), allow_nan=False))
            separator = ","
            part += 1
    stream.write("]}\n")


def write(destination, records, fields, options=Options()):
    """Return the input sample count. Never replace a file or retain partial output."""
    count = 0

    def rows():
        nonlocal count
        for record in records:
            checkpoint(f"Exporting · {count:,} rows" if count % 25000 == 0 else None)
            count += 1
            if options.format == "csv":
                yield record
            else:
                row = dict(record)
                row.setdefault("sample_kind", "observed")
                yield row

    output = Path(destination)
    stream = output.open("x", encoding="utf-8", newline="")
    try:
        with stream:
            if options.format == "csv":
                writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
                writer.writeheader()
                for row in rows():
                    writer.writerow(row if isinstance(row, dict) else dict(row))
            elif options.format == "xyz":
                _xyz(stream, rows(), options)
            elif options.format == "obj":
                _obj(stream, rows(), options)
            else:
                _geojson(stream, rows())
        finish()
    except BaseException:
        # Also remove partial files on Ctrl+C in the command-line example.
        output.unlink(missing_ok=True)
        raise
    return count
