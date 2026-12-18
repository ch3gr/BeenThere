"""Disposable, read-only column index for interactive views of large histories."""
from dataclasses import dataclass
import json

import numpy as np

from .coverage import BUCKETS, Bucket
from .operation import checkpoint
from .store import connect, has_table, visible_sql


# SQLite retains metadata and provenance. Don't copy those large text fields
# into the index. Times and coordinates retain their original precision.
FIELDS = dict(time="i8", lat="f8", lon="f8", source="i8", accuracy="f8",
              track="i8", device="i4", eligible="?", observation="i8")


class HistoryIndex:
    def __init__(self, path):
        self.path = path
        with connect(path) as db:
            self.gap = db.execute("SELECT gap_minutes FROM settings").fetchone()[0] * 60000
            count = db.execute("SELECT count(*) FROM observations").fetchone()[0]
            eligible = "1"
            if has_table(db, "exclusions") and db.execute("SELECT 1 FROM exclusions LIMIT 1").fetchone():
                eligible = visible_sql(db)
            cursor = db.execute(f"""SELECT timestamp_ms,latitude,longitude,source_id,accuracy_m,
                track_no,device,{eligible},id FROM observations o
                ORDER BY timestamp_ms,latitude,longitude,id""")
            cursor.row_factory = None
            self.data = {name: np.empty(count, dtype=dtype) for name, dtype in FIELDS.items()}
            devices = {}
            offset = 0
            while rows := cursor.fetchmany(16384):
                checkpoint(f"Indexing history · {offset:,} / {count:,} observations")
                columns = list(zip(*rows))
                columns[6] = [devices.setdefault(v, len(devices)) for v in columns[6]]
                for array, values in zip(self.data.values(), columns):
                    array[offset:offset + len(rows)] = values
                offset += len(rows)
            if offset != count:
                raise ValueError("History changed during indexing. Reopen the database.")

    def select(self, ids, accuracy=0):
        """Apply the same chronological rules as store._derive in array operations."""
        d = self.data
        checkpoint()
        keep = np.isin(d["source"], ids)
        # A timestamp removed by quality/exclusion breaks the line. A hidden
        # source never participates. Count timestamp groups before quality cuts.
        chosen = np.flatnonzero(keep)
        times = d["time"][chosen]
        group = np.cumsum(np.r_[True, times[1:] != times[:-1]][:len(times)])
        qualified = d["eligible"][chosen]
        if accuracy:
            qualified &= ~(d["accuracy"][chosen] > accuracy)  # NaN means unknown
        chosen, group = chosen[qualified], group[qualified]
        checkpoint()
        duplicate = group[1:] == group[:-1]
        for key in ("lat", "lon"):
            values = d[key][chosen]
            duplicate &= values[1:] == values[:-1]
        reps = np.flatnonzero(np.r_[True, ~duplicate][:len(chosen)])
        members = {}
        # Only shared points need a separate contributor list.
        for i in np.flatnonzero(np.diff(np.r_[reps, len(chosen)]) > 1):
            checkpoint()
            stop = reps[i + 1] if i + 1 < len(reps) else len(chosen)
            members[int(i)] = np.unique(d["source"][chosen[reps[i]:stop]]).tolist()

        rows = chosen[reps]
        group = group[reps]
        times = d["time"][rows]
        same = group[1:] == group[:-1]
        conflicts = np.zeros(len(rows), dtype=bool)
        conflicts[:-1] |= same
        conflicts[1:] |= same
        breaks = np.ones(len(rows), dtype=bool)
        breaks[1:] = (conflicts[1:] | conflicts[:-1] | (np.diff(group) != 1)
                      | (np.diff(times) > self.gap) | (np.abs(np.diff(d["lon"][rows])) > 180))
        for key in ("source", "track", "device"):
            values = d[key][rows]
            breaks[1:] |= values[1:] != values[:-1]
        checkpoint()
        return Selection(self, (tuple(ids), accuracy), rows, times, conflicts,
                         np.cumsum(breaks), members)


@dataclass
class Selection:
    index: HistoryIndex
    filters: tuple
    rows: np.ndarray
    times: np.ndarray
    conflicts: np.ndarray
    segments: np.ndarray
    members: dict

    def interval(self, start, end):
        left, right = self.times.searchsorted([start, end + 1])
        return int(left), int(right)

    def coverage(self, start, end):
        if start > end:
            return []
        span = end - start + 1
        bins = min(BUCKETS, span)
        edges = [start + (i * span + bins - 1) // bins for i in range(bins + 1)]
        cuts = self.times.searchsorted(edges)
        sources = self.index.data["source"]
        result = []
        for i, (a, b) in enumerate(zip(cuts, cuts[1:])):
            if b > a:
                values = sources[self.rows[a:b]]
                source = int(values[0]) if np.all(values == values[0]) else None
                result.append(Bucket(i, int(self.times[a]), int(self.times[b-1]), int(b-a), source))
        return result

    def page(self, left, right, number, size):
        first = left + number * size
        last = min(first + size, right)
        if first >= last:
            return [], False
        ids = self.index.data["observation"][self.rows[first:last]].tolist()
        with connect(self.index.path) as db:
            # Join by primary key only for this page, even near the end of the history.
            records = db.execute("""SELECT o.timestamp_ms,o.latitude,o.longitude,o.altitude_m,
                o.accuracy_m,o.source_id,s.name AS source_name,o.device,o.provider,o.id AS observation_id
                FROM observations o JOIN sources s ON s.id=o.source_id
                WHERE o.id IN (SELECT value FROM json_each(?))""", (json.dumps(ids),))
            details = {r["observation_id"]: dict(r) for r in records}
        rows = []
        for i, key in enumerate(ids, first):
            if i % 1024 == 0:
                checkpoint()
            row = details[key]
            row["source_ids"] = json.dumps(self.members.get(i, [row["source_id"]]))
            row["conflict"] = int(self.conflicts[i])
            row["segment_id"] = int(self.segments[i])
            rows.append(row)
        return rows, last < right
