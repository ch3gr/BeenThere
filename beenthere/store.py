"""SQLite v1. Open a fresh connection in each calling worker."""
from collections import Counter
from contextlib import closing, contextmanager
from hashlib import sha256
from io import BufferedReader, FileIO, TextIOWrapper
from itertools import groupby, islice
from pathlib import Path
import json
import sqlite3
from time import monotonic

from . import APP_NAME, exports
from .operation import checkpoint, current, finish
from .readers import READERS, Rejection, parse_zone

APP_ID = 0x4C484953
VERSION = 1
DEFAULT_GAP = 30  # minutes
PAGE_SIZE = 20000

SCHEMA = f"""
PRAGMA application_id={APP_ID};
PRAGMA user_version={VERSION};
CREATE TABLE settings(gap_minutes INTEGER NOT NULL);
INSERT INTO settings VALUES ({DEFAULT_GAP});
CREATE TABLE sources(
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, sha256 TEXT UNIQUE NOT NULL,
    format TEXT, importer_version INTEGER, zone TEXT,
    accepted INTEGER, duplicates INTEGER, rejected INTEGER, warnings TEXT,
    first_ms INTEGER, last_ms INTEGER
);
CREATE TABLE observations(
    id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources,
    ordinal INTEGER, timestamp_ms INTEGER NOT NULL, latitude REAL NOT NULL,
    longitude REAL NOT NULL, altitude_m REAL, accuracy_m REAL,
    original_time TEXT, track_no INTEGER, device TEXT, provider TEXT, metadata TEXT
);
CREATE INDEX chronological ON observations(timestamp_ms, latitude, longitude);
CREATE INDEX by_source ON observations(source_id, timestamp_ms);
CREATE TABLE segments(
    observation_id INTEGER PRIMARY KEY REFERENCES observations,
    segment_id INTEGER, conflict INTEGER, source_ids TEXT
);
CREATE VIEW track AS
SELECT o.timestamp_ms, o.latitude, o.longitude, o.altitude_m, o.accuracy_m,
       g.segment_id, o.source_id, s.name AS source_name, g.source_ids,
       g.conflict, o.device, o.provider, o.id AS observation_id
FROM observations o JOIN segments g ON g.observation_id=o.id
JOIN sources s ON s.id=o.source_id;
"""


def create(path):
    path = Path(path)
    path.touch(exist_ok=False)
    try:
        with connect(path, write=True, initialize=True) as db:
            db.executescript(SCHEMA)
    except Exception:
        path.unlink()
        raise


@contextmanager
def connect(path, *, write=False, initialize=False):
    checkpoint()
    uri = Path(path).resolve().as_uri() + ("?mode=rw" if write else "?mode=ro")
    operation = current()
    db = sqlite3.connect(uri, uri=True, timeout=0.15 if operation else 15)
    try:
        if operation:
            db.set_progress_handler(operation.cancelled.is_set, 1000)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if write:
            db.execute("PRAGMA cache_size=-65536")
        if not initialize:
            if (db.execute("PRAGMA application_id").fetchone()[0] != APP_ID or
                    db.execute("PRAGMA user_version").fetchone()[0] != VERSION):
                raise ValueError(f"Choose a {APP_NAME} v{VERSION} database.")
        with db:
            deadline = monotonic() + 15
            while True:
                checkpoint()
                try:
                    db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                    break
                except sqlite3.OperationalError as error:
                    if error.sqlite_errorcode != sqlite3.SQLITE_BUSY or monotonic() >= deadline:
                        raise
            try:
                yield db
                if write:
                    checkpoint("Saving changes…")
                    finish()
                else:
                    checkpoint()
            finally:
                # Never interrupt cleanup or the final commit/rollback.
                db.set_progress_handler(None, 0)
                if write and db.in_transaction:
                    db.execute("PRAGMA busy_timeout=15000")
    except sqlite3.OperationalError:
        checkpoint()
        raise
    finally:
        db.close()


def open_database(path):
    """Open from the desktop, allowing SQLite to undo an interrupted transaction."""
    try:
        return summary(path)
    except sqlite3.OperationalError as error:
        if error.sqlite_errorcode != sqlite3.SQLITE_READONLY_ROLLBACK:
            raise

    # SQLite cannot read even the schema until it replays a hot journal.
    # Check the on-disk application ID first to avoid recovering unrelated files.
    path = Path(path).resolve()
    with path.open("rb") as stream:
        header = stream.read(72)
    if (header[:16] != b"SQLite format 3\x00" or
            int.from_bytes(header[68:72], "big") != APP_ID or
            int.from_bytes(header[60:64], "big") != VERSION):
        raise ValueError(f"Choose a {APP_NAME} v{VERSION} database.")

    checkpoint("Recovering an interrupted database transaction…")
    try:
        # mode=rw allows SQLite's own rollback without creating a missing file.
        # query_only keeps application SQL read-only during this short retry.
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA application_id").fetchone()
    except sqlite3.OperationalError as error:
        raise sqlite3.OperationalError(
            "SQLite could not recover an interrupted write. Keep the database and "
            "its -journal file together. Close other users of the database and "
            f"check write access to both files and their folder. ({error})") from error
    return summary(path)


def summary(path):
    with connect(path) as db:
        return ([dict(row) for row in db.execute("SELECT * FROM sources ORDER BY id")],
                db.execute("SELECT gap_minutes FROM settings").fetchone()[0])


def _extensions(db):
    # Additive v1 metadata, created only in a write transaction. Never use
    # executescript here, as it would commit a pending replacement early.
    db.execute("""CREATE TABLE IF NOT EXISTS rejected_rows(
        source_id INTEGER REFERENCES sources ON DELETE CASCADE,
        ordinal INTEGER, reason TEXT, raw TEXT, PRIMARY KEY(source_id,ordinal))""")
    db.execute("""CREATE TABLE IF NOT EXISTS exclusions(
        timestamp_ms INTEGER, latitude REAL, longitude REAL,
        PRIMARY KEY(timestamp_ms,latitude,longitude)) WITHOUT ROWID""")


def has_table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                      (name,)).fetchone() is not None


def visible_sql(db, max_accuracy=None):
    """Eligibility before selecting the representative observation, alias o."""
    rules = []
    if has_table(db, "exclusions"):
        rules.append("""NOT EXISTS (SELECT 1 FROM exclusions e
            WHERE e.timestamp_ms=o.timestamp_ms AND e.latitude=o.latitude
            AND e.longitude=o.longitude)""")
    if max_accuracy:
        if not isinstance(max_accuracy, int) or max_accuracy < 0:
            raise ValueError("Accuracy limit must be positive meters.")
        rules.append(f"(o.accuracy_m IS NULL OR o.accuracy_m <= {int(max_accuracy)})")
    return " AND ".join(rules) or "1"


class _InputFile(FileIO):
    """Also check at buffer boundaries while a parser is waiting for its first row."""
    def readinto(self, buffer):
        checkpoint()
        return super().readinto(buffer)


def _input_stream(path, is_csv):
    stream = BufferedReader(_InputFile(path, "rb"))
    return TextIOWrapper(stream, encoding="utf-8-sig", newline="") if is_csv else stream


def _import(db, path, timezone, batch="", *, photo_scan=None, source_id=None):
    ext = path.suffix.lower()
    if ext not in READERS:
        raise ValueError(f"Unsupported file type: {ext}")
    is_csv = ext == ".csv"
    if photo_scan:
        from .photos import fixes
        reader, zone, decision = fixes, None, "UTC"
        name, kind = "Phone Photos", "photos"
    else:
        reader = READERS[ext]
        zone = parse_zone(timezone) if is_csv else None
        decision = timezone if is_csv else "Embedded offset"
        name, kind = path.name, ext[1:]
    size = path.stat().st_size
    title = f"{batch}{path.name}"
    checkpoint(f"Checking {title}…")
    fingerprint = sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            checkpoint()
            fingerprint.update(chunk)
    digest = fingerprint.hexdigest()
    if photo_scan:
        if digest != photo_scan.digest:
            raise ValueError("The photo CSV changed during import. Retry Update.")
        # Preserve the GPS-only source identity across path changes.
        digest = photo_scan.gps_digest
    found = db.execute("SELECT zone FROM sources WHERE sha256=?", (digest,)).fetchone()
    if found:
        if found[0] != decision:
            raise ValueError(f"{path.name} already imported with timezone {found[0]}.")
        return False

    sid = db.execute("""INSERT INTO sources(id,name,sha256,format,importer_version,zone)
                        VALUES (?,?,?,?,?,?)""", (source_id, name, digest, kind, 2, decision)).lastrowid
    warnings = Counter()
    accepted = duplicate = rejected = 0
    first = last = None
    checkpoint(f"Importing {title}…")
    with _input_stream(path, is_csv) as stream:
        binary = stream.buffer if is_csv else stream
        for index, row in enumerate(reader(stream, zone), 1):
            if index % 5000 == 0:
                percent = binary.tell() * 100 // max(1, size)
                checkpoint(f"Importing {title} · {index:,} records · {percent}% read")
            else:
                checkpoint()
            if isinstance(row, Rejection):
                db.execute("INSERT INTO rejected_rows VALUES(?,?,?,?)",
                           (sid, index, row.reason, row.raw))
                warnings[row.reason] += 1
                rejected += 1
                continue
            t = row.timestamp_ms
            first = min(first, t) if first is not None else t
            last = max(last, t) if last is not None else t
            if row.accuracy_m is not None and row.accuracy_m >= 1000:
                warnings["accuracy ≥ 1 km"] += 1
            if db.execute("""SELECT 1 FROM observations WHERE timestamp_ms=?
                            AND latitude=? AND longitude=? LIMIT 1""",
                          (t, row.latitude, row.longitude)).fetchone():
                duplicate += 1
            db.execute("INSERT INTO observations VALUES(NULL,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (sid, index, *row))
            accepted += 1
    notes = ", ".join(f"{n} × {reason}" for reason, n in warnings.items())
    if not accepted:
        raise ValueError(f"{path.name}: no valid observations. {notes}")
    db.execute("""UPDATE sources SET accepted=?,duplicates=?,rejected=?,warnings=?,
                  first_ms=?,last_ms=? WHERE id=?""",
               (accepted, duplicate, rejected, notes, first, last, sid))
    return True


def _derive(db, ids=None, max_accuracy=None):
    """Stream ordered rows, holding only a single timestamp's alternatives."""
    gap = db.execute("SELECT gap_minutes FROM settings").fetchone()[0] * 60_000
    query = f"""SELECT {visible_sql(db, max_accuracy)} AS eligible,
               o.id, timestamp_ms,latitude,longitude,altitude_m,accuracy_m,
               source_id,s.name AS source_name,track_no,device,provider
               FROM observations o JOIN sources s ON s.id=o.source_id"""
    if ids is not None:
        query += " WHERE source_id IN (SELECT value FROM json_each(?))"
    query += " ORDER BY timestamp_ms,latitude,longitude,o.id"
    rows = db.execute(query, () if ids is None else (json.dumps(ids),))
    previous = None
    segment = 0
    for t, simultaneous in groupby(rows, key=lambda row: row["timestamp_ms"]):
        checkpoint()
        positions = {}
        for row in simultaneous:
            if not row["eligible"]:
                continue
            key = row["latitude"], row["longitude"]
            _, contributors = positions.setdefault(key, (row, set()))
            contributors.add(row["source_id"])
        if not positions:
            previous = None
            continue
        conflict = len(positions) > 1
        for row, contributors in positions.values():
            identity = row["source_id"], row["track_no"], row["device"]
            if (conflict or previous is None or identity != previous[0]
                    or t - previous[1] > gap or abs(row["longitude"] - previous[2]) > 180):
                segment += 1
            previous = None if conflict else (identity, t, row["longitude"])
            sources = f"[{row['source_id']}]" if len(contributors) == 1 else json.dumps(sorted(contributors))
            yield row, segment, int(conflict), sources


def _rebuild(db):
    checkpoint("Rebuilding track segments…")
    db.execute("DELETE FROM segments")
    def segments():
        for i, (row, segment, conflict, ids) in enumerate(_derive(db), 1):
            if i % 25000 == 0:
                checkpoint(f"Rebuilding track segments · {i:,} points")
            yield row["id"], segment, conflict, ids
    db.executemany("INSERT INTO segments VALUES (?,?,?,?)", segments())


def import_files(path, files, timezone=None):
    with connect(path, write=True) as db:
        _extensions(db)
        files = list(files)
        added = sum(_import(db, Path(file), timezone, f"{i}/{len(files)} · ")
                    for i, file in enumerate(files, 1))
        if added:
            _rebuild(db)
        return added


def set_gap(path, minutes):
    if not isinstance(minutes, int) or not 1 <= minutes <= 1440:
        raise ValueError("Drawing gap must be between 1 and 1440 minutes.")
    with connect(path, write=True) as db:
        db.execute("UPDATE settings SET gap_minutes=?", (minutes,))
        _rebuild(db)


COLUMNS = ("timestamp_ms", "latitude", "longitude", "altitude_m", "accuracy_m",
           "segment_id", "source_id", "source_name", "source_ids", "conflict",
           "device", "provider", "observation_id")


def _rows(db, start, end, ids, max_accuracy=None):
    if not max_accuracy and (ids is None or set(ids) == {s[0] for s in db.execute("SELECT id FROM sources")}):
        yield from db.execute("""SELECT * FROM track WHERE timestamp_ms BETWEEN ? AND ?
                                 ORDER BY timestamp_ms,latitude,longitude""", (start, end))
    elif ids or ids is None:
        # Re-select representatives when the original contributor is hidden.
        for row, segment, conflict, contributors in _derive(db, ids, max_accuracy):
            if row["timestamp_ms"] > end:
                break
            if row["timestamp_ms"] >= start:
                yield dict(row, segment_id=segment, conflict=conflict,
                           source_ids=contributors, observation_id=row["id"])


def page(path, start, end, ids=None, index=0, max_accuracy=None):
    with connect(path) as db:
        offset = index * PAGE_SIZE
        rows = [dict(r) for r in islice(_rows(db, start, end, ids, max_accuracy), offset, offset + PAGE_SIZE + 1)]
        return rows[:PAGE_SIZE], len(rows) > PAGE_SIZE


def export_track(path, output, start, end, ids=None, max_accuracy=None, options=exports.Options()):
    with connect(path) as db:
        return exports.write(output, _rows(db, start, end, ids, max_accuracy), COLUMNS, options)


def export_csv(path, output, start, end, ids=None, max_accuracy=None):
    return export_track(path, output, start, end, ids, max_accuracy)
