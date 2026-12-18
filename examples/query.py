"""Read the public BeenThere v1 track view with only the Python standard library."""
import argparse
from datetime import datetime, UTC, timedelta
from pathlib import Path
import sqlite3


def milliseconds(text):
    date = datetime.fromisoformat(text)
    if date.tzinfo is None:
        raise argparse.ArgumentTypeError("Use a UTC Z suffix or numeric offset")
    return (date - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(milliseconds=1)


def query(path, start, end):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        if db.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("Expected schema v1")
        yield from db.execute("""
            SELECT timestamp_ms, latitude, longitude, altitude_m, accuracy_m,
                   segment_id, source_id, source_name, conflict
            FROM track WHERE timestamp_ms BETWEEN ? AND ?
            ORDER BY timestamp_ms, latitude, longitude
        """, (start, end))
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("start", type=milliseconds)
    parser.add_argument("end", type=milliseconds)
    parser.add_argument("--count", action="store_true", help="Only print the row count")
    args = parser.parse_args()
    rows = query(args.database, args.start, args.end)
    if args.count:
        print(sum(1 for _ in rows))
    else:
        for record in rows:
            print(record)
