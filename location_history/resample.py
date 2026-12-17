"""Streaming exports from an immutable consolidation result."""
import csv
from pathlib import Path

import numpy as np

from .operation import checkpoint, finish
from .store import COLUMNS

TRACK_FIELDS = (*COLUMNS, "sample_kind", "left_observation_id", "right_observation_id")
ACTIVITY_FIELDS = ("kind", "start_ms", "end_ms", "duration_s", "segment_id",
                   "source_id", "observations", "path_m", "start_latitude", "start_longitude",
                   "end_latitude", "end_longitude")
DECISION_FIELDS = ("kept_id", "kept_source", "kept_ms", "skipped_id",
                   "skipped_source", "skipped_ms", "separation_m")


def output_count(selection, interval_s, bridge_s):
    """Count regular ticks and retained endpoints without materializing estimates."""
    if not interval_s or not len(selection.rows):
        return len(selection.rows)
    if interval_s < 0 or bridge_s <= 0:
        raise ValueError("Check the resampling interval and gap.")
    boundary = (np.diff(selection.segments) != 0) | (np.diff(selection.times) > bridge_s * 1000)
    edges = np.r_[0, np.flatnonzero(boundary) + 1, len(selection.rows)]
    durations = selection.times[edges[1:] - 1] - selection.times[edges[:-1]]
    step = interval_s * 1000
    return len(durations) + int(((durations + step - 1) // step).sum())


def _observations(selection):
    for first in range(0, len(selection.rows), 10000):
        checkpoint(f"Reading observations · {first:,} / {len(selection.rows):,}")
        page, _ = selection.page(first, len(selection.rows), 0, 10000)
        yield from page


def _estimate(a, b, t, segment):
    fraction = (t - a["timestamp_ms"]) / (b["timestamp_ms"] - a["timestamp_ms"])
    row = dict(timestamp_ms=t, segment_id=segment, sample_kind="interpolated",
               left_observation_id=a["observation_id"], right_observation_id=b["observation_id"])
    for field in ("latitude", "longitude", "altitude_m"):
        if a[field] is not None and b[field] is not None:
            row[field] = a[field] + fraction * (b[field] - a[field])
    for field in ("source_id", "source_name", "device"):
        row[field] = a[field]
    return row


def track_rows(selection, interval_s=0, bridge_s=300):
    """Retain endpoints and interpolate only between eligible adjacent fixes."""
    if interval_s < 0 or bridge_s <= 0:
        raise ValueError("Check the resampling interval and gap.")
    step = interval_s * 1000
    if not step:
        for fix in _observations(selection):
            yield dict(fix, sample_kind="observed")
        return
    prev = emitted = None
    segment = 0
    for fix in _observations(selection):
        t = fix["timestamp_ms"]
        if (prev is None or prev["segment_id"] != fix["segment_id"]
                or t - prev["timestamp_ms"] > bridge_s * 1000):
            if prev is not None and emitted != prev["timestamp_ms"]:
                yield dict(prev, segment_id=segment, sample_kind="observed")
            segment += 1
            tick = t
        while tick < t:
            checkpoint()
            yield _estimate(prev, fix, tick, segment)
            emitted = tick
            tick += step
        if tick == t:
            yield dict(fix, segment_id=segment, sample_kind="observed")
            emitted = t
            tick += step
        prev = fix
    if prev is not None and emitted != prev["timestamp_ms"]:
        yield dict(prev, segment_id=segment, sample_kind="observed")


def activity_rows(result):
    sel = result.selection
    d = sel.index.data
    for event in result.activities:
        a, b = event.first, event.last
        first, last = sel.rows[a], sel.rows[b]
        yield dict(kind=event.kind, start_ms=sel.times[a], end_ms=sel.times[b],
                   duration_s=(sel.times[b] - sel.times[a]) / 1000,
                   segment_id=sel.segments[a], source_id=d["source"][first],
                   observations=b-a+1, path_m=round(event.distance_m, 2),
                   start_latitude=d["lat"][first], start_longitude=d["lon"][first],
                   end_latitude=d["lat"][last], end_longitude=d["lon"][last])


def decision_rows(result):
    d = result.selection.index.data
    for a, b, meters in zip(result.winners, result.skipped, result.separation_m):
        yield dict(kept_id=d["observation"][a], kept_source=d["source"][a],
                   kept_ms=d["time"][a], skipped_id=d["observation"][b],
                   skipped_source=d["source"][b], skipped_ms=d["time"][b],
                   separation_m=round(meters, 2))


def export(result, destination, kind="Track", interval_s=0, bridge_s=300):
    if kind == "Activities":
        fields, rows = ACTIVITY_FIELDS, activity_rows(result)
    elif kind == "Overlaps":
        fields, rows = DECISION_FIELDS, decision_rows(result)
    elif kind == "Track":
        fields, rows = TRACK_FIELDS, track_rows(result.selection, interval_s, bridge_s)
    else:
        raise ValueError("Unknown export type.")
    path = Path(destination)
    stream = path.open("x", encoding="utf-8", newline="")
    count = 0
    try:
        with stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                checkpoint(f"Exporting {kind} · {count:,} rows" if count % 25000 == 0 else None)
                writer.writerow(row)
                count += 1
        finish()
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return count
