"""Synthetic EXIF, transactional refresh and private index tests."""
import csv
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image
from PIL.ExifTags import Base, IFD
from PIL.TiffImagePlugin import IFDRational as R
from pillow_heif import register_heif_opener

from location_history import management, photos, store
from location_history.operation import Cancelled, Operation


def photo(path, date="2022:03:04", minute=1, *, offset=None, longitude=30):
    tags = Image.Exif()
    gps = {1: "S", 2: (R(10), R(15), R(0)), 3: "W", 4: (R(longitude), R(0), R(0)),
           5: b"\x01", 6: R(42), 31: R(9, 2)}
    if date:
        gps.update({29: date, 7: (R(12), R(minute), R(55, 2))})
    capture = {Base.DateTimeOriginal: "2021:05:06 01:02:03", Base.SubsecTimeOriginal: "4567"}
    if offset:
        capture[Base.OffsetTimeOriginal] = offset
    tags[IFD.GPSInfo], tags[IFD.Exif] = gps, capture
    Image.new("RGB", (64, 64)).save(path, exif=tags.tobytes())


class PhotoTests(unittest.TestCase):
    def setUp(self):
        register_heif_opener()
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "archive"
        self.folder.mkdir()
        self.output = self.root / "photos.csv"
        self.db = self.root / "test.sqlite"
        store.create(self.db)

    def source(self):
        return next((s for s in store.summary(self.db)[0] if s["format"] == "photos"), None)

    def update(self):
        return management.update_photos(self.db, self.folder, self.output, self.source())

    def rows(self):
        with self.output.open(encoding="utf-8", newline="") as stream:
            return list(csv.reader(stream))

    def test_jpeg_and_heic_times_and_privacy(self):
        photo(self.folder / "secret.JPG", offset="-02:00")
        sub = self.folder / "older"
        sub.mkdir()
        photo(sub / "travel.heic", None, offset="+02:00")
        photo(sub / "ambiguous.jpeg", None)
        Image.new("RGB", (4, 4)).save(sub / "blank.jpg")
        (sub / "bad.jpg").write_bytes(b"bad")
        (sub / "ignore.txt").write_text("no")
        result = self.update()
        self.assertEqual((result.checked, result.count, result.no_gps, result.no_time, result.errors),
                         (5, 2, 1, 1, 1))
        rows = self.rows()
        self.assertEqual(rows[0], list(photos.COLUMNS))
        self.assertEqual(rows[1][0], "2021-05-05T23:02:03.456Z")
        self.assertEqual(rows[1][-1], "older/travel.heic")
        self.assertEqual(rows[2], ["2022-03-04T12:01:27.500Z", "-10.25", "-30.0", "-42.0", "4.5",
                                   "secret.JPG"])
        with store.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM track").fetchone()[0], 2)
            self.assertFalse(any("secret" in line or "travel" in line for line in db.iterdump()))
        self.assertEqual(self.update().read, 1)  # Retry the unreadable file only.

    def test_incremental_backfill_correction_and_retention(self):
        first = self.folder / "first.jpg"
        photo(first)
        self.update()
        sid = self.source()["id"]
        original = self.output.stat().st_mtime_ns
        with patch.object(photos, "read_fix", side_effect=AssertionError), \
                patch.object(management, "_rebuild", side_effect=AssertionError):
            self.assertEqual(self.update().read, 0)
        self.assertEqual(self.output.stat().st_mtime_ns, original)
        photo(self.folder / "old.jpg", "2010:01:01")
        photo(self.folder / "burst.jpg", minute=2)
        self.assertEqual(self.update().read, 2)
        self.assertTrue(self.rows()[1][0].startswith("2010"))
        with store.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT COUNT(DISTINCT segment_id) FROM track").fetchone()[0], 3)
        photo(first, minute=3, offset="+02:00")
        self.assertEqual(self.update().read, 1)
        self.assertEqual(self.source()["id"], sid)
        self.assertEqual(len(store.summary(self.db)[0]), 1)
        self.assertNotIn("2022-03-04T12:01:27", self.output.read_text())
        first.rename(self.folder / "moved.jpg")
        self.assertEqual(self.update().count, 3)
        self.assertEqual(self.rows()[-1][-1], "moved.jpg")
        (self.folder / "old.jpg").unlink()
        self.assertEqual(self.update().read, 0)
        self.assertEqual(self.rows()[1][-1], "")
        self.output.unlink()
        self.assertEqual(self.update().read, 0)
        self.assertEqual(len(self.rows()), 4)

    def test_one_row_per_photo_and_one_observation_per_fix(self):
        names = ["A, B/IMG_001.jpg", "Εικόνες/IMG_001.jpg"]
        for name in names:
            path = self.folder / name
            path.parent.mkdir()
            photo(path)
        self.assertEqual(self.update().count, 1)
        self.assertEqual([row[-1] for row in self.rows()[1:]], names)
        self.assertEqual(self.source()["accepted"], 1)
        with store.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 1)
            self.assertFalse(any("IMG_001" in line for line in db.iterdump()))
        before = store.summary(self.db)
        with patch.object(management, "_after_edit", side_effect=AssertionError):
            (self.folder / names[0]).unlink()
            self.assertEqual(self.update().read, 0)
            self.assertEqual([row[-1] for row in self.rows()[1:]], names[1:])
            photo(self.folder / "another.jpg")
            self.assertEqual(self.update().read, 1)
            self.assertEqual(len(self.rows()), 3)
        self.assertEqual(store.summary(self.db), before)

    def test_upgrade_hash_only_index_without_rereading_or_reimporting(self):
        photo(self.folder / "a.jpg")
        photo(self.folder / "b.jpg")
        photo(self.folder / "lost.jpg", minute=2)
        self.update()
        before = store.summary(self.db)
        (self.folder / "lost.jpg").unlink()
        rows = self.rows()
        # Recreate the previous release's five-column CSV and hashed-only index.
        with self.output.open("w", encoding="utf-8", newline="") as stream:
            csv.writer(stream).writerows([rows[0][:5], rows[1][:5], rows[3][:5]])
        legacy = self.output.read_bytes()
        digest = sha256(legacy).hexdigest()
        self.assertEqual(digest, self.source()["sha256"])
        index = self.root / "photos_index.sqlite"
        with closing(sqlite3.connect(index)) as db, db:
            db.execute("ALTER TABLE files DROP COLUMN relative_path")
            db.execute("ALTER TABLE archive DROP COLUMN gps_digest")
            db.execute("UPDATE archive SET digest=?", (digest,))

        op = Operation(lambda msg: op.cancel() if msg.startswith("Saving photo") else None)
        with self.assertRaises(Cancelled), op.active():
            self.update()
        self.assertEqual(self.output.read_bytes(), legacy)
        with closing(sqlite3.connect(index)) as db:
            self.assertNotIn("relative_path", [row[1] for row in db.execute("PRAGMA table_info(files)")])
        with patch.object(photos, "read_fix", side_effect=AssertionError), \
                patch.object(management, "_remove", side_effect=AssertionError):
            self.assertEqual(self.update().read, 0)
            self.assertEqual(self.rows()[0][-1], "relative_path")
            self.assertEqual([row[-1] for row in self.rows()[1:]], ["a.jpg", "b.jpg", ""])
            with patch.object(photos, "_write_csv", side_effect=AssertionError):
                self.assertEqual(self.update().read, 0)
        self.assertEqual(store.summary(self.db), before)

    def test_exclusion_overlap_and_conflict(self):
        photo(self.folder / "a.jpg")
        self.update()
        fixes = self.root / "other.json"
        fixes.write_text('{"locations":[{"timestamp":"2022-03-04T12:01:27.500Z",'
                         '"latitudeE7":-102500000,"longitudeE7":-300000000}]}')
        store.import_files(self.db, [fixes])
        photo(self.folder / "b.jpg", longitude=40)
        self.update()
        with store.connect(self.db) as db:
            rows = db.execute("SELECT * FROM track ORDER BY longitude DESC").fetchall()
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(r["conflict"] for r in rows))
            self.assertEqual(rows[0]["source_ids"], "[1, 2]")
        management.set_excluded(self.db, rows[0], True)
        photo(self.folder / "c.jpg", minute=7)
        self.update()
        with store.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM track").fetchone()[0], 2)
            self.assertFalse(db.execute("SELECT 1 FROM track WHERE longitude=-30 AND timestamp_ms=?",
                                        (rows[0]["timestamp_ms"],)).fetchone())

    def test_cancel_and_publication_failure_rollback(self):
        photo(self.folder / "a.jpg")
        self.update()
        before = store.summary(self.db), self.output.read_bytes()
        photo(self.folder / "b.jpg", minute=9)
        for stage in ("Checking photos", "Rebuilding track", "Saving photo"):
            operation = Operation(lambda msg: operation.cancel() if msg.startswith(stage) else None)
            with self.assertRaises(Cancelled), operation.active():
                self.update()
            self.assertEqual((store.summary(self.db), self.output.read_bytes()), before)
        with patch.object(Path, "replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            self.update()
        self.assertEqual((store.summary(self.db), self.output.read_bytes()), before)
        self.assertEqual(self.update().read, 1)
        self.assertEqual(self.source()["accepted"], 2)

    def test_protect_output_and_empty_scan(self):
        self.output.write_text("unrelated")
        with self.assertRaises(ValueError):
            self.update()
        self.assertEqual(self.output.read_text(), "unrelated")
        self.output.unlink()
        self.assertEqual(self.update().count, 0)
        self.assertIsNone(self.source())
        self.assertEqual(self.rows(), [list(photos.COLUMNS)])
        self.output.write_text("external edits")
        with self.assertRaises(ValueError):
            self.update()
        self.assertEqual(self.output.read_text(), "external edits")

    def test_index_ownership_and_independent_database(self):
        photo(self.folder / "a.jpg")
        self.update()
        second = self.root / "other.sqlite"
        store.create(second)
        with patch.object(photos, "read_fix", side_effect=AssertionError):
            scan = management.update_photos(second, self.folder, self.output)
        self.assertEqual(scan.read, 0)
        self.assertEqual(store.summary(second)[0][0]["accepted"], 1)
        with self.assertRaisesRegex(ValueError, "another folder"):
            management.update_photos(second, self.root, self.output)
        self.assertTrue((self.root / "photos_index.sqlite").is_file())
        store.create(self.root / "other_index.sqlite")
        with self.assertRaisesRegex(ValueError, "already in use"):
            management.update_photos(second, self.folder, self.root / "other.csv")
        self.assertEqual(store.summary(self.root / "other_index.sqlite")[0], [])

    def test_unknown_altitude_and_accuracy(self):
        tags = Image.Exif()
        tags[IFD.GPSInfo] = {1: "N", 2: (R(10), R(0), R(0)), 3: "E", 4: (R(20), R(0), R(0)),
                             7: (R(10), R(0), R(0)), 29: "2021:01:01"}
        Image.new("RGB", (8, 8)).save(self.folder / "plain.jpg", exif=tags.tobytes())
        self.update()
        self.assertEqual(self.rows()[1][3:5], ["", ""])
        with store.connect(self.db) as db:
            row = db.execute("SELECT * FROM track").fetchone()
            self.assertIsNone(row["accuracy_m"])
            self.assertIsNone(row["altitude_m"])
