"""UTC activity summaries for a selected interval, independent of map paging."""
from dataclasses import dataclass
import json

from .store import connect

DAY_MS = 86_400_000
BUCKETS = 100


@dataclass(frozen=True)
class Bucket:
    index: int
    first: int
    last: int
    count: int
    source: int | None  # None when several representative sources share a bin.


def coverage(path, start, end, ids):
    """Return at most BUCKETS populated bins. Match the track's exact deduplication."""
    if not ids or start > end:
        return []
    with connect(path) as db:
        if set(ids) == {s[0] for s in db.execute("SELECT id FROM sources")}:
            points = """SELECT timestamp_ms, source_id FROM track
                        WHERE timestamp_ms BETWEEN :start AND :end"""
        else:
            # Imports append whole sources in ID order, so the first selected
            # source is also the first contributor in observation order.
            points = """SELECT timestamp_ms, min(source_id) AS source_id
                        FROM observations
                        WHERE timestamp_ms BETWEEN :start AND :end
                        AND source_id IN (SELECT value FROM json_each(:ids))
                        GROUP BY timestamp_ms, latitude, longitude"""
        rows = db.execute(f"""
            WITH points AS ({points})
            SELECT (timestamp_ms - :start) * :bins / :span AS bin,
                   min(timestamp_ms), max(timestamp_ms), count(*),
                   CASE WHEN min(source_id) = max(source_id) THEN min(source_id) END
            FROM points GROUP BY bin ORDER BY bin
        """, dict(start=start, end=end, bins=min(BUCKETS, end - start + 1), span=end - start + 1,
                  ids=json.dumps(ids)))
        return [Bucket(*row) for row in rows]


def adjacent_day(path, start, end, ids, direction):
    """Skip empty UTC days, wrapping at either end of the selected sources."""
    if not ids:
        return None
    with connect(path) as db:
        if direction == 1:
            edge = (end // DAY_MS + 1) * DAY_MS
            statement = """SELECT min(timestamp_ms) FROM observations
                           WHERE source_id=? AND timestamp_ms>=?"""
            choose, bound = min, "first_ms"
        else:
            edge = start // DAY_MS * DAY_MS
            statement = """SELECT max(timestamp_ms) FROM observations
                           WHERE source_id=? AND timestamp_ms<?"""
            choose, bound = max, "last_ms"
        # One indexed seek per source, even across multi-year gaps.
        results = [db.execute(statement, (sid, edge)).fetchone()[0] for sid in ids]
        stamp = choose((t for t in results if t is not None), default=None)
        if stamp is None:
            rows = db.execute(f"""SELECT {bound} FROM sources
                                  WHERE id IN (SELECT value FROM json_each(?))""",
                              (json.dumps(ids),))
            stamp = choose((row[0] for row in rows), default=None)
        if stamp is None:
            return None
        midnight = stamp // DAY_MS * DAY_MS
        return midnight, midnight + DAY_MS - 1
