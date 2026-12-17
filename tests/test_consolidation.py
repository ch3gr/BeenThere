from pathlib import Path
from tempfile import TemporaryDirectory
import csv
import json
import unittest
from unittest.mock import patch

from location_history import management, resample, store
from location_history.consolidation import Rules, consolidate
from location_history.index import HistoryIndex
from location_history.operation import Cancelled, Operation

ALL = (0, 4_000_000_000_000)


def position(minute, lat, second=0, device=1, accuracy=10):
    return dict(timestamp=f"2020-03-01T10:{minute:02}:{second:02}Z",
                latitudeE7=round(lat*10**7), longitudeE7=100_000_000,
                altitude=minute*10, deviceTag=device, accuracy=accuracy)


class ConsolidationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "test.sqlite"
        store.create(self.path)

    def load(self, *files):
        paths = []
        for i, records in enumerate(files):
            path = self.root / f"{i}.json"
            path.write_text(json.dumps({"locations": records}))
            paths.append(path)
        store.import_files(self.path, paths)

    def preview(self, priority=(1,), accuracy=0, interval=ALL, **options):
        return consolidate(HistoryIndex(self.path), *interval, accuracy, Rules(priority, **options))

    def test_priority_near_matches_and_sparse_coverage(self):
        self.load([position(0, 4), position(1, 5), position(2, 6)],
                  [position(1, 9, 30), position(5, 10)])
        before = store.page(self.path, *ALL)
        result = self.preview((1, 2))
        self.assertEqual(len(result.selection.rows), 4)
        self.assertEqual(len(result.skipped), 1)
        self.assertEqual(result.kept_by_source, {1: 3, 2: 1})
        self.assertEqual(result.selection.segments.tolist(), [1, 1, 1, 2])
        self.assertEqual(result.winners.tolist(), [1])
        self.assertEqual(self.preview((2, 1)).kept_by_source, {1: 1, 2: 2})
        self.assertEqual(len(self.preview((2, 1), tolerance_s=0).skipped), 0)
        self.assertEqual(store.page(self.path, *ALL), before)

    def test_no_chain_suppression_or_same_source_thinning(self):
        self.load([position(0, 4)], [position(0, 5, 20)],
                  [position(0, 6, 40), position(0, 7, 45)])
        self.assertEqual(self.preview((1, 2, 3)).kept_by_source, {1: 1, 3: 2})

    def test_conflicts_and_contributors(self):
        self.load([position(0, 1), position(1, 2), position(1, 2), position(2, 3)],
                  [position(0, 1), position(1, 9)])
        result = self.preview((2, 1))
        self.assertEqual((result.candidates, result.duplicates, len(result.skipped)), (6, 1, 2))
        self.assertEqual(result.selection.members, {0: [1, 2]})
        self.assertEqual(result.selection.conflicts.tolist(), [False, True, False])
        self.assertEqual(result.selection.segments.tolist(), [1, 2, 3])
        self.assertEqual(result.separation_m[0], 0)
        self.assertGreater(result.separation_m[1], 100000)
        native = list(resample.track_rows(result.selection))
        self.assertEqual(native[0]["source_id"], 2)
        self.assertEqual(native[1]["latitude"], 9)
        self.assertEqual(len(list(resample.track_rows(result.selection, 1))), 3)

    def test_eligibility_empty_and_isolation(self):
        self.load([position(0, 1), position(1, 1, accuracy=200), position(2, 1),
                   position(3, 1), position(4, 1), position(5, 1, device=2), position(45, 1)])
        management.set_excluded(self.path, store.page(self.path, *ALL)[0][3], True)
        result = self.preview(accuracy=20)
        self.assertEqual(result.selection.segments.tolist(), [1, 2, 3, 4, 5])
        self.assertEqual([a.kind for a in result.activities], ["Point"]*5)
        empty = self.preview(interval=(0, 10))
        self.assertFalse(empty.activities)
        self.assertEqual(resample.output_count(empty.selection, 30, 120), 0)
        self.assertEqual(list(resample.track_rows(empty.selection, 30)), [])

    def test_anchored_stops_and_trip_endpoints(self):
        self.load([position(0, 1), position(5, 1.0001), position(10, 1),
                   position(12, 1.5), position(15, 2), position(19, 2),
                   position(25, 2.00001), position(58, 2)])
        activity = self.preview().activities
        self.assertEqual([(a.kind, a.first, a.last) for a in activity],
                         [("Stop", 0, 2), ("Trip", 2, 4), ("Stop", 4, 6), ("Point", 7, 7)])
        self.assertGreater(activity[1].distance_m, 100000)
        self.assertFalse(any(a.kind == "Stop" for a in self.preview(dwell_minutes=20).activities))

    def test_short_stationary_cluster_and_hidden_conflict(self):
        self.load([position(0, 1), position(1, 1), position(2, 1.1)],
                  [position(1, 3, 30), position(1, 4, 30)])
        result = self.preview((1, 2))
        self.assertEqual(len(result.skipped), 2)
        self.assertEqual(result.selection.segments.tolist(), [1, 1, 2])
        self.assertEqual([a.kind for a in result.activities], ["Cluster", "Point"])
        self.assertEqual(resample.output_count(result.selection, 30, 300), 4)

    def test_interpolation_boundaries_and_original_fixes(self):
        self.load([position(0, 1), position(2, 3), position(3, 4, 15),
                   position(14, 5), position(16, 6, device=2)])
        result = self.preview()
        rows = list(resample.track_rows(result.selection, 60, 180))
        self.assertEqual(len(rows), resample.output_count(result.selection, 60, 180))
        self.assertEqual([r["segment_id"] for r in rows], [1, 1, 1, 1, 1, 2, 3])
        self.assertEqual([r["sample_kind"] for r in rows[:5]],
                         ["observed", "interpolated", "observed", "interpolated", "observed"])
        self.assertEqual(rows[1]["latitude"], 2)
        self.assertEqual(rows[1]["altitude_m"], 10)
        self.assertEqual(rows[1]["left_observation_id"], rows[0]["observation_id"])
        self.assertEqual(rows[1]["right_observation_id"], rows[2]["observation_id"])
        self.assertIsNone(rows[1].get("accuracy_m"))
        self.assertEqual(len(list(resample.track_rows(result.selection, 600, 180))), 4)
        self.assertEqual(len(list(resample.track_rows(result.selection))), 5)

    def test_exports_and_cancel_cleanup(self):
        self.load([position(0, 1), position(2, 2)], [position(0, 1, 3)])
        result = self.preview((1, 2))
        for kind, count in [("Track", 3), ("Activities", 1), ("Overlaps", 1)]:
            dest = self.root / f"{kind}.csv"
            self.assertEqual(resample.export(result, dest, kind, 60), count)
            with dest.open(encoding="utf-8") as f:
                self.assertEqual(len(list(csv.DictReader(f))), count)
            with self.assertRaises(FileExistsError):
                resample.export(result, dest)
        dest = self.root / "incomplete.csv"
        op = Operation()
        with patch.object(resample.exports, "finish", side_effect=Cancelled), op.active():
            with self.assertRaises(Cancelled):
                resample.export(result, dest)
        self.assertFalse(dest.exists())
