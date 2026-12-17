"""UTC activity summaries for a selected interval, independent of map paging."""
from dataclasses import dataclass
from datetime import datetime, timedelta
import json

from .store import connect, visible_sql

DAY_MS = 86_400_000
BUCKETS = 100


@dataclass(frozen=True)
class Bucket:
    index: int
    first: int
    last: int
    count: int
    source: int | None  # None when several representative sources share a bin.


def coverage(path, start, end, ids, max_accuracy=None):
    """Return at most BUCKETS populated bins. Match the track's exact deduplication."""
    if not ids or start > end:
        return []
    with connect(path) as db:
        if not max_accuracy and set(ids) == {s[0] for s in db.execute("SELECT id FROM sources")}:
            points = """SELECT timestamp_ms, source_id FROM track
                        WHERE timestamp_ms BETWEEN :start AND :end"""
        else:
            # Imports append whole sources in ID order, so the first selected
            # source is also the first contributor in observation order.
            points = f"""SELECT timestamp_ms, min(source_id) AS source_id
                        FROM observations o
                        WHERE {visible_sql(db, max_accuracy)} AND timestamp_ms BETWEEN :start AND :end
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


def period_bounds(timestamp, unit):
    if unit == "Day":
        first = timestamp // DAY_MS * DAY_MS
        return first, first + DAY_MS - 1
    epoch = datetime(1970, 1, 1)
    date = epoch + timedelta(milliseconds=timestamp)
    if unit == "Month":
        base = datetime(date.year, date.month, 1)
        following = datetime(date.year + date.month // 12, date.month % 12 + 1, 1)
    elif unit == "Year":
        base, following = datetime(date.year, 1, 1), datetime(date.year + 1, 1, 1)
    else:
        raise ValueError("Unknown calendar unit")
    return (base - epoch).days * DAY_MS, (following - epoch).days * DAY_MS - 1


def adjacent_day(path, start, end, ids, direction, unit="Day", max_accuracy=None):
    """Skip empty UTC periods, wrapping at either end of the selected sources."""
    if not ids:
        return None
    with connect(path) as db:
        forward = direction == 1
        edge = period_bounds(end, unit)[1] if forward else period_bounds(start, unit)[0]
        order, op, choose = ("ASC", ">", min) if forward else ("DESC", "<", max)
        eligible = visible_sql(db, max_accuracy)

        def find(wrap):
            bound = "" if wrap else f"AND timestamp_ms {op} ?"
            statement = f"""SELECT timestamp_ms FROM observations o WHERE source_id=?
                            {bound} AND {eligible} ORDER BY timestamp_ms {order} LIMIT 1"""
            results = (db.execute(statement, (sid,) if wrap else (sid, edge)).fetchone()
                       for sid in ids)
            return choose((r[0] for r in results if r), default=None)

        stamp = find(False)
        if stamp is None:
            stamp = find(True)
        return None if stamp is None else period_bounds(stamp, unit)
