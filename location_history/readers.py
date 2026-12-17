"""Yield a Sample or a rejection reason for each input observation."""
import csv
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from itertools import zip_longest
import json
import math
import re
from typing import NamedTuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from defusedxml.ElementTree import iterparse
import ijson

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MILLISECOND = timedelta(milliseconds=1)


class Sample(NamedTuple):
    timestamp_ms: int
    latitude: float
    longitude: float
    altitude_m: float | None
    accuracy_m: float | None
    original_time: str
    track_no: int
    device: str | None
    provider: str | None
    metadata: str


def parse_zone(name):
    if not name:
        raise ValueError("Choose a CSV timezone or fixed offset before importing.")
    if match := re.fullmatch(r"([+-])(\d\d):([0-5]\d)", name):
        delta = timedelta(hours=int(match[2]), minutes=int(match[3]))
        return timezone(delta if match[1] == "+" else -delta)
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("Use an IANA timezone such as Europe/Athens or an offset like +02:00.") from None


def local_utc(local, zone):
    candidates = set()
    for fold in (0, 1):
        instant = local.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if instant.astimezone(zone).replace(tzinfo=None) == local:
            candidates.add(instant)
    if not candidates:
        raise ValueError("nonexistent local time (DST)")
    if len(candidates) > 1:
        raise ValueError("ambiguous local time (DST)")
    return candidates.pop()


def number(value):
    if isinstance(value, bool):
        raise ValueError("invalid number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("non-finite number")
    return result


def sample(original, lat, lon, alt=None, accuracy=None, *, instant=None, track=1,
           device=None, provider=None, metadata=None):
    if instant is None:
        instant = datetime.fromisoformat(original)
    if instant.tzinfo is None:
        raise ValueError("missing timezone")
    lat, lon = number(lat), number(lon)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("coordinate out of range")
    height = None if alt in (None, "") else number(alt)
    radius = None if accuracy in (None, "") else number(accuracy)
    if radius is not None and radius < 0:
        raise ValueError("negative accuracy")
    return Sample((instant - EPOCH) // MILLISECOND, lat, lon, height, radius,
                  original, track, None if device is None else str(device),
                  None if provider is None else str(provider), json.dumps(metadata, default=str))


@dataclass(frozen=True)
class Rejection:
    reason: str
    raw: str


def checked(convert, *args):
    try:
        return convert(*args)
    except (ValueError, KeyError, TypeError, OverflowError, AttributeError) as error:
        # Keep messages bounded and avoid echoing arbitrary fields in the UI.
        reason = str(error)
        if reason not in {"missing timezone", "ambiguous local time (DST)",
                      "nonexistent local time (DST)", "negative accuracy",
                      "coordinate out of range", "unpaired track element"}:
            reason = "invalid or missing field"
        record = args[:2] if convert is kml_pair else args[0]
        return Rejection(reason, json.dumps(record, ensure_ascii=False, default=str))


def kml_pair(when, coord, track):
    if when is None or coord is None:
        raise ValueError("unpaired track element")
    lon, lat, *alt = coord.split()
    if len(alt) > 1:
        raise ValueError
    return sample(when.strip(), lat, lon, *alt, track=track, metadata=coord)


def kml(stream, _zone):
    tracks = 0
    for _, node in iterparse(stream):
        if node.tag.rsplit("}", 1)[-1] == "Track":
            tracks += 1
            times = (e.text for e in node.findall("{*}when"))
            coords = (e.text for e in node.findall("{*}coord"))
            for when, coord in zip_longest(times, coords):
                yield checked(kml_pair, when, coord, tracks)
            node.clear()


def google_row(row):
    return sample(row["timestamp"], number(row["latitudeE7"]) / 10_000_000,
                  number(row["longitudeE7"]) / 10_000_000,
                  row.get("altitude"), row.get("accuracy"), device=row.get("deviceTag"),
                  provider=row.get("source"), metadata=row)


def google(stream, _zone):
    if stream.read(3) != b"\xef\xbb\xbf":
        stream.seek(0)
    for row in ijson.items(stream, "locations.item"):
        yield checked(google_row, row)


def app_row(row, zone):
    date, time, lat, lon, accuracy = row
    original = f"{date} {time}"
    local = datetime.strptime(original, "%m/%d/%y %H:%M:%S")
    return sample(original, lat, lon, accuracy=accuracy,
                  instant=local_utc(local, zone), metadata=row)


def app_usage(stream, zone):
    rows = csv.reader(stream, strict=True)
    if next(rows, []) != ["Date", "Time", "Latitude", "Longitude", "Accuracy(m)"]:
        raise ValueError("Expected an App Usage location history CSV header.")
    for row in rows:
        if not any(field.strip() for field in row):
            continue
        if len(row) == 1 and row[0].startswith(("Location history,", "Created by App Usage")):
            continue
        yield checked(app_row, row, zone)


READERS = {".kml": kml, ".json": google, ".csv": app_usage}
