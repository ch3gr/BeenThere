from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from examples.query import query
from location_history import management, store
from location_history.coverage import adjacent_day, coverage, period_bounds

HEADER = '"Date","Time","Latitude","Longitude","Accuracy(m)"\n'
ALL = 0, 4_000_000_000_000


class ManagementTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "sample.sqlite"
        store.create(self.db)
        self.a = self.csv("a", "1/1/20,00:00:00,10,20,\n"
                         "1/1/20,00:01:00,11,21,400\n"
                         "1/1/20,00:02:00,10,20,5\n"
                         "1/1/20,00:03:00,91,20,5\n")
        self.b = self.csv("b", "1/1/20,00:01:00,11,21,4\n"
                         "1/1/20,00:02:00,11,21,5\n")
        store.import_files(self.db, [self.a], "UTC")

    def csv(self, name, rows):
        path = self.root / (name + ".csv")
        path.write_text(HEADER + rows, encoding="utf-8")
        return path

    def points(self, **options):
        return store.page(self.db, *ALL, **options)[0]

    def test_details_rejections_and_atomic_replace(self):
        source, stats, rejected = management.source_details(self.db, 1)
        self.assertEqual((stats["known"], stats["worst"]), (2, 400))
        self.assertEqual((rejected[0]["ordinal"], rejected[0]["reason"]), (4, "coordinate out of range"))
        self.assertIn('"91"', rejected[0]["raw"])
        invalid = self.csv("bad", "bad,row\n")
        with self.assertRaises(ValueError):
            management.edit_source(self.db, source, invalid, "UTC")
        self.assertEqual(len(self.points()), 3)
        self.assertEqual(management.source_details(self.db, 1)[2], rejected)
        management.edit_source(self.db, source, self.b, "UTC")
        self.assertEqual(len(self.points()), 2)
        self.assertEqual(management.source_details(self.db, 1)[2], [])
        with self.assertRaises(ValueError):
            management.edit_source(self.db, source)
        self.assertTrue(self.a.exists())

    def test_remove_preserves_other_sources_and_allows_reimport(self):
        store.import_files(self.db, [self.b], "UTC")
        first, second = store.summary(self.db)[0]
        self.assertEqual(second["duplicates"], 1)
        with self.assertRaises(ValueError):
            management.edit_source(self.db, first, self.b, "UTC")
        self.assertEqual(len(self.points()), 4)
        management.edit_source(self.db, first)
        self.assertEqual(store.summary(self.db)[0][0]["duplicates"], 0)
        self.assertEqual(len(self.points()), 2)
        self.assertEqual(store.import_files(self.db, [self.a], "UTC"), 1)
        self.assertEqual(len(self.points()), 4)
        with store.connect(self.db) as db:
            self.assertEqual(list(db.execute("PRAGMA foreign_key_check")), [])

    def test_exclude_shared_point_restore_and_export(self):
        store.import_files(self.db, [self.b], "UTC")
        shared = self.points()[1]
        management.set_excluded(self.db, shared, True)
        self.assertEqual(len(list(query(self.db, *ALL))), 3)
        self.assertEqual(len(self.points(ids=[2])), 1)
        self.assertEqual(sum(b.count for b in coverage(self.db, *ALL, [1])), 2)
        self.assertEqual(store.export_csv(self.db, self.root / "out.csv", *ALL), 3)
        rows, _ = management.report(self.db, *ALL, [], None, "Excluded")
        self.assertEqual(len(rows), 1)
        with store.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM observations").fetchone()[0], 5)
        management.set_excluded(self.db, rows[0], False)
        self.assertEqual(len(list(query(self.db, *ALL))), 4)
        self.assertEqual(len(self.points(ids=[2])), 2)

    def test_accuracy_selection_quality_and_segments(self):
        rows = self.points(max_accuracy=10)
        self.assertEqual(len(rows), 2)
        self.assertIsNone(rows[0]["accuracy_m"])
        self.assertNotEqual(rows[0]["segment_id"], rows[1]["segment_id"])
        self.assertEqual(store.export_csv(self.db, self.root / "out.csv", *ALL, [1], 10), 2)
        self.assertEqual(len(management.report(self.db, *ALL, [1], None, "Jumps")[0]), 2)
        self.assertEqual(len(management.report(self.db, *ALL, [1], 10, "Jumps")[0]), 0)
        self.assertEqual(len(list(query(self.db, *ALL))), 3)
        store.import_files(self.db, [self.b], "UTC")
        self.assertEqual(self.points(max_accuracy=10)[1]["source_id"], 2)
        self.assertEqual(sum(b.count for b in coverage(self.db, *ALL, [1, 2], 10)), 4)
        self.assertEqual(len(management.report(self.db, *ALL, [1, 2], None, "Conflicts")[0]), 2)
        self.assertEqual(len(management.report(self.db, *ALL, [1, 2], None, "Overlaps")[0]), 1)

    def test_calendar_skips_ineligible_periods(self):
        more = self.csv("later", "2/29/20,05:00:00,11,22,10\n"
                        "3/1/20,00:00:00,11,22,40\n1/1/23,00:00:00,11,22,5\n")
        store.import_files(self.db, [more], "UTC")
        t = [r["timestamp_ms"] for r in self.points(ids=[2])]
        first, last = period_bounds(t[0], "Month")
        self.assertEqual(last - first + 1, 29 * 86_400_000)
        for unit in ["Month", "Year"]:
            self.assertEqual(adjacent_day(self.db, first, last, [2], 1, unit, 10),
                             period_bounds(t[2], unit))
        self.assertEqual(adjacent_day(self.db, first, last, [2], 1, "Month"),
                         period_bounds(t[1], "Month"))
        self.assertIsNone(adjacent_day(self.db, first, last, [2], -1, "Month", 1))

    def test_legacy_read_does_not_change_schema(self):
        with store.connect(self.db, write=True) as db:
            db.execute("DROP TABLE exclusions")
            db.execute("DROP TABLE rejected_rows")
        self.assertEqual(len(self.points()), 3)
        self.assertEqual(management.source_details(self.db, 1)[2], [])
        self.assertEqual(len(self.points(max_accuracy=100)), 2)
        with store.connect(self.db) as db:
            self.assertFalse(store.has_table(db, "exclusions"))
        management.set_excluded(self.db, self.points()[1], True)
        rows = self.points()
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0]["segment_id"], rows[1]["segment_id"])
