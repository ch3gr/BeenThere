import csv
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from examples.query import milliseconds, query
from location_history import store
from location_history.coverage import BUCKETS, DAY_MS, adjacent_day, coverage


HEADER = '"Date","Time","Latitude","Longitude","Accuracy(m)"\n'
ALL = 0, 4_000_000_000_000


def location(stamp="2021-06-05T05:04:03.123Z", lat=11, device=42):
    return dict(timestamp=stamp, latitudeE7=lat * 10**7, longitudeE7=-22 * 10**7,
                accuracy=3180, source="GPS", deviceTag=device,
                activity=[{"timestamp": "2012-01-01T00:00:00Z"}])


class HistoryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "some # history.sqlite"
        store.create(self.db)

    def file(self, name, content):
        path = self.root / name
        path.write_text(content, encoding="utf-8")
        return path

    def google(self, name, *rows):
        return self.file(name, json.dumps({"locations": rows}))

    def interrupt_writer(self):
        # A tiny page cache forces dirty pages to disk before the writer exits.
        # Use a separate process so SQLite cannot do a normal rollback on close.
        subprocess.run([sys.executable, "-c", """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute('PRAGMA journal_mode=DELETE')
db.execute('PRAGMA cache_size=2')
db.execute('BEGIN IMMEDIATE')
db.execute('UPDATE settings SET gap_minutes=999')
db.execute('CREATE TABLE unfinished(data BLOB)')
db.execute('INSERT INTO unfinished VALUES(zeroblob(1048576))')
os._exit(0)
""", str(self.db)], check=True, timeout=15)
        with self.assertRaises(sqlite3.OperationalError) as caught:
            store.summary(self.db)
        self.assertEqual(caught.exception.sqlite_errorcode, sqlite3.SQLITE_READONLY_ROLLBACK)

    def test_open_recovers_interrupted_write_after_removal(self):
        from location_history.management import edit_source
        store.import_files(self.db, [self.google("old.json", location())])
        edit_source(self.db, store.summary(self.db)[0][0])
        self.interrupt_writer()
        self.assertEqual(store.open_database(self.db), ([], store.DEFAULT_GAP))
        with store.connect(self.db) as db:
            self.assertFalse(store.has_table(db, "unfinished"))
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(store.import_files(self.db, [self.google("new.json", location())]), 1)

    def test_open_recovery_preserves_committed_history(self):
        store.import_files(self.db, [self.google("keep.json", location())])
        before = store.summary(self.db)
        self.interrupt_writer()
        self.assertEqual(store.open_database(self.db), before)
        self.assertEqual(len(list(query(self.db, *ALL))), 1)

    def test_open_does_not_recover_other_applications(self):
        with store.connect(self.db, write=True) as db:
            db.execute("PRAGMA application_id=42")
        self.interrupt_writer()
        with self.assertRaises(ValueError):
            store.open_database(self.db)
        self.assertTrue(Path(str(self.db) + "-journal").exists())

    def test_kml_order_duplicates_and_boundaries(self):
        path = self.file("a.kml", """
        <kml xmlns="urn:kml" xmlns:gx="urn:gx">
          <gx:Track>
            <when>2024-01-01T05:02:00Z</when>
            <when>2024-01-01T05:01:00Z</when>
            <when>2024-01-01T05:01:00Z</when>
            <when>2024-01-01T05:03:00Z</when>
            <gx:coord>105 14 2</gx:coord>
            <gx:coord>104 13 0</gx:coord>
            <gx:coord>104 13 0</gx:coord>
          </gx:Track>
          <gx:Track>
            <when>2024-01-01T05:04:00+00:00</when>
            <gx:coord>106 15</gx:coord>
          </gx:Track>
        </kml>""")
        store.import_files(self.db, [path])
        source = store.summary(self.db)[0][0]
        self.assertEqual((source["accepted"], source["duplicates"], source["rejected"]), (4, 1, 1))
        rows, _ = store.page(self.db, *ALL)
        self.assertEqual([(r["latitude"], r["longitude"], r["altitude_m"]) for r in rows],
                         [(13, 104, 0), (14, 105, 2), (15, 106, None)])
        self.assertEqual([r["segment_id"] for r in rows], [1, 1, 2])
        self.assertIsNone(rows[0]["accuracy_m"])

    def test_google_metadata_rename_and_reopen(self):
        path = self.google("misleading_2026.json", location(), location(lat=120), None)
        self.assertEqual(store.import_files(self.db, [path]), 1)
        path = path.rename(self.root / "copy.json")
        self.assertEqual(store.import_files(self.db, [path]), 0)
        path.unlink()
        source = store.summary(self.db)[0][0]
        self.assertEqual(source["rejected"], 2)
        self.assertIn("1 km", source["warnings"])
        rows, _ = store.page(self.db, *ALL)
        row, = rows
        self.assertEqual((row["timestamp_ms"], row["latitude"], row["longitude"]),
                         (milliseconds(location()["timestamp"]), 11, -22))
        self.assertEqual((row["provider"], row["device"], row["accuracy_m"]), ("GPS", "42", 3180))
        self.assertEqual(len(list(query(self.db, *ALL))), 1)

    def test_timezone_dst_bad_rows_and_footer(self):
        path = self.file("a.csv", HEADER +
            '"6/1/25","12:00:00","0","0",""\n'
            '3/30/25,03:15:00,10,20,5\n10/26/25,03:15:00,10,20,5\n'
            '3/01/25,12:00:00,nan,10,5\nbroken\n""\n'
            '"Location history, range"\n"Created by App Usage (PRO)"\n')
        with self.assertRaises(ValueError):
            store.import_files(self.db, [path])
        store.import_files(self.db, [path], "Europe/Athens")
        source = store.summary(self.db)[0][0]
        self.assertEqual((source["accepted"], source["rejected"]), (1, 4))
        self.assertIn("ambiguous", source["warnings"])
        self.assertIn("nonexistent", source["warnings"])
        self.assertEqual(source["first_ms"], milliseconds("2025-06-01T09:00:00Z"))
        with self.assertRaises(ValueError):
            store.import_files(self.db, [path], "+02:00")

    def test_overlapping_files_and_conflicts(self):
        a = self.google("a.json", location(), location("2021-06-05T05:05:00Z"))
        b = self.google("b.json", location(), location("2021-06-05T05:05:00Z", lat=12),
                        location("2021-06-05T05:06:00Z"))
        store.import_files(self.db, [a, b])
        rows, _ = store.page(self.db, *ALL)
        self.assertEqual(len(rows), 4)
        self.assertEqual(json.loads(rows[0]["source_ids"]), [1, 2])
        self.assertEqual([r["conflict"] for r in rows], [0, 1, 1, 0])
        self.assertEqual(len({r["segment_id"] for r in rows}), 4)
        visible, _ = store.page(self.db, *ALL, [2])
        self.assertEqual(len(visible), 3)
        self.assertTrue(all(r["source_id"] == 2 and not r["conflict"] for r in visible))
        self.assertEqual(store.page(self.db, *ALL, [])[0], [])
        self.assertEqual(sum(b.count for b in coverage(self.db, *ALL, [1, 2])), 4)
        self.assertEqual(sum(b.count for b in coverage(self.db, *ALL, [2])), 3)
        self.assertIsNone(coverage(self.db, *ALL, [1, 2])[0].source)
        self.assertEqual(coverage(self.db, *ALL, []), [])

    def test_coverage_boundaries_and_active_days(self):
        a = self.google("first.json", location("1969-12-31T23:59:59.999Z"),
                        location("1970-01-01T00:00:00Z"),
                        location("1970-01-01T00:00:00Z"),
                        location("1970-01-01T00:00:00.001Z"))
        b = self.google("second.json", location("2020-03-01T00:00:00Z"))
        store.import_files(self.db, [a, b])
        bins = coverage(self.db, -1, 1, [1, 2])
        self.assertEqual([(b.index, b.first, b.last, b.count) for b in bins],
                         [(0, -1, -1, 1), (1, 0, 0, 1), (2, 1, 1, 1)])
        self.assertEqual(coverage(self.db, 0, 0, [1])[0].count, 1)
        self.assertEqual(coverage(self.db, 2, 3, [1, 2]), [])
        later = milliseconds("2020-03-01T00:00:00Z")
        self.assertEqual(coverage(self.db, -1, later, [1, 2])[-1].index, BUCKETS - 1)
        self.assertEqual(adjacent_day(self.db, 0, 1, [1, 2], 1), (later, later + DAY_MS - 1))
        self.assertEqual(adjacent_day(self.db, 0, 1, [1], 1), (-DAY_MS, -1))
        self.assertEqual(adjacent_day(self.db, -1, -1, [1], -1), (0, DAY_MS - 1))
        self.assertIsNone(adjacent_day(self.db, 0, 1, [], 1))

    def test_gap_and_filtered_export(self):
        path = self.file("b.csv", HEADER + "1/1/20,00:00:00,10,20,8\n"
                         "1/1/20,00:31:00,11,21,9\n1/1/21,00:32:00,12,22,10\n")
        store.import_files(self.db, [path], "-05:30")
        rows, _ = store.page(self.db, *ALL)
        start = milliseconds("2020-01-01T05:30:00Z")
        self.assertEqual(rows[0]["timestamp_ms"], start)
        self.assertEqual([r["segment_id"] for r in rows], [1, 2, 3])
        store.set_gap(self.db, 31)
        rows, _ = store.page(self.db, *ALL)
        self.assertEqual([r["segment_id"] for r in rows], [1, 1, 2])
        dest = self.root / "export.csv"
        self.assertEqual(store.export_csv(self.db, dest, start, rows[1]["timestamp_ms"]), 2)
        with dest.open(encoding="utf-8") as f:
            exported = list(csv.DictReader(f))
        self.assertEqual([r["segment_id"] for r in exported], ["1", "1"])
        with self.assertRaises(FileExistsError):
            store.export_csv(self.db, path, *ALL)

    def test_rollback_and_device_boundary(self):
        a = self.google("a.json", location(), location("2021-06-05T05:05:00Z", device=9))
        b = self.file("bad.csv", HEADER + "1/1/20,12:00:00,101,20,1\n")
        with self.assertRaises(ValueError):
            store.import_files(self.db, [a, b], "UTC")
        self.assertEqual(store.summary(self.db)[0], [])
        store.import_files(self.db, [a])
        rows, _ = store.page(self.db, *ALL)
        self.assertNotEqual(rows[0]["segment_id"], rows[1]["segment_id"])
        with self.assertRaises(FileExistsError):
            store.create(self.db)
