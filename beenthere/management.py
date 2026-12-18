"""Transactional source edits, reversible exclusions and read-only reports."""
from contextlib import ExitStack
from itertools import islice
from math import asin, cos, radians, sin, sqrt
from pathlib import Path

from .store import _extensions, _import, _rebuild, _rows, connect, has_table

REPORT_SIZE = 200
POINT_KEY = ("timestamp_ms", "latitude", "longitude")


def edit_source(path, source, replacement=None, timezone=None):
    """Remove or atomically replace a fingerprint-checked source."""
    with connect(path, write=True) as db:
        _extensions(db)
        _remove(db, source)
        if replacement is not None and not _import(db, Path(replacement), timezone):
            raise ValueError("That file already belongs to another source.")
        _after_edit(db)


def _remove(db, source):
    sid = source["id"]
    if not db.execute("SELECT 1 FROM sources WHERE id=? AND sha256=?",
                      (sid, source["sha256"])).fetchone():
        raise ValueError("This source has changed. Reopen the database.")
    db.execute("DELETE FROM segments")
    db.execute("DELETE FROM observations WHERE source_id=?", (sid,))
    db.execute("DELETE FROM sources WHERE id=?", (sid,))


def _after_edit(db):
    # Keep exclusions on surviving or corrected exact matches only.
    db.execute("""DELETE FROM exclusions AS e WHERE NOT EXISTS (
        SELECT 1 FROM observations o WHERE o.timestamp_ms=e.timestamp_ms
        AND o.latitude=e.latitude AND o.longitude=e.longitude)""")
    db.execute("""UPDATE sources SET duplicates=(
        SELECT count(*) FROM observations o WHERE o.source_id=sources.id AND EXISTS (
            SELECT 1 FROM observations earlier WHERE earlier.timestamp_ms=o.timestamp_ms
            AND earlier.latitude=o.latitude AND earlier.longitude=o.longitude
            AND earlier.id<o.id))""")
    _rebuild(db)


def update_photos(path, folder, output, source=None):
    from .photos import prepare

    if source and source["format"] != "photos":
        raise ValueError("Choose the Phone Photos source.")
    # Acquire the history write lock only after scanning. Keep it until the
    # CSV and private index are published so a file error rolls back history.
    with ExitStack() as transaction:
        with prepare(folder, output) as scan:
            if source and scan.gps_digest == source["sha256"]:
                return scan
            if not scan.count:
                if source:
                    raise ValueError("No usable photo positions. The previous source was kept.")
                return scan
            db = transaction.enter_context(connect(path, write=True))
            _extensions(db)
            if source:
                _remove(db, source)
            if db.execute("SELECT 1 FROM sources WHERE format='photos'").fetchone():
                raise ValueError("The photo source changed. Reopen the database.")
            if not _import(db, scan.path, None, photo_scan=scan,
                           source_id=source["id"] if source else None):
                raise ValueError("This CSV already belongs to another source.")
            if source:
                _after_edit(db)
            else:
                _rebuild(db)
    return scan


def set_excluded(path, point, excluded):
    key = tuple(point[k] for k in POINT_KEY)
    with connect(path, write=True) as db:
        _extensions(db)
        if excluded:
            db.execute("""INSERT OR IGNORE INTO exclusions
                SELECT timestamp_ms,latitude,longitude FROM observations
                WHERE timestamp_ms=? AND latitude=? AND longitude=? LIMIT 1""", key)
        else:
            db.execute("DELETE FROM exclusions WHERE timestamp_ms=? AND latitude=? AND longitude=?", key)
        _rebuild(db)


def source_details(path, sid, page=0):
    with connect(path) as db:
        source = db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
        if not source:
            raise ValueError("Source no longer available.")
        stats = db.execute("""SELECT count(accuracy_m) known, min(accuracy_m) best,
            max(accuracy_m) worst, count(DISTINCT device) devices,
            count(DISTINCT track_no) tracks FROM observations WHERE source_id=?""", (sid,)).fetchone()
        rejects = []
        if has_table(db, "rejected_rows"):
            rejects = [dict(row) for row in db.execute("""SELECT ordinal,reason,raw
                FROM rejected_rows WHERE source_id=? ORDER BY ordinal LIMIT ? OFFSET ?""",
                (sid, REPORT_SIZE, page * REPORT_SIZE))]
        return dict(source), dict(stats), rejects


def speed_kmh(a, b):
    """Great-circle speed estimate for two ordered fixes."""
    lat1, lat2 = radians(a["latitude"]), radians(b["latitude"])
    delta = radians(b["longitude"] - a["longitude"])
    hav = sin((lat2 - lat1) / 2)**2 + cos(lat1) * cos(lat2) * sin(delta / 2)**2
    distance = 12742 * asin(min(1, sqrt(hav)))
    return distance * 3_600_000 / (b["timestamp_ms"] - a["timestamp_ms"])


def _issues(db, start, end, ids, max_accuracy, kind, threshold):
    if kind == "Excluded":
        if has_table(db, "exclusions"):
            for row in db.execute("SELECT * FROM exclusions ORDER BY timestamp_ms,latitude,longitude"):
                yield dict(row)
        return
    if kind == "Overlaps":
        for row in db.execute("""SELECT a.id AS first_id, b.id AS second_id,
                    a.name AS first_name, b.name AS second_name,
                    max(a.first_ms,b.first_ms) AS first, min(a.last_ms,b.last_ms) AS last
                FROM sources a JOIN sources b ON a.id<b.id
                WHERE a.first_ms<=b.last_ms AND b.first_ms<=a.last_ms ORDER BY first"""):
            yield dict(row)
        return
    previous = None
    for row in _rows(db, start, end, ids, max_accuracy):
        if kind == "Conflicts" and row["conflict"]:
            yield dict(row)
        elif kind == "Jumps" and previous and previous["segment_id"] == row["segment_id"]:
            speed = speed_kmh(previous, row)
            if speed > threshold:
                yield dict(row, speed=speed, first=previous["timestamp_ms"])
        previous = row


def report(path, start, end, ids, max_accuracy, kind, threshold=250, page=0):
    """Bound each report transfer independently from map pagination."""
    with connect(path) as db:
        offset = page * REPORT_SIZE
        rows = list(islice(_issues(db, start, end, ids, max_accuracy, kind, threshold),
                           offset, offset + REPORT_SIZE + 1))
        return rows[:REPORT_SIZE], len(rows) > REPORT_SIZE
