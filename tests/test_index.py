from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from desktop.overview import MapCache, Mark, merge_neighbors
from location_history import management, store
from location_history.coverage import coverage
from location_history.index import HistoryIndex


class IndexTests(unittest.TestCase):
    def test_adjacent_cell_badges_merge_without_losing_points(self):
        marks = [Mark(.10, .10, 0, 20, 1, False, 1),
                 Mark(.11, .11, 20, 5, 2, True, 2),
                 Mark(.70, .10, 25, 30, 2, False, 2)]
        result = merge_neighbors(marks, 1024)
        self.assertEqual([m.count for m in result], [25, 30])
        self.assertEqual(result[0].source, 0)
        self.assertTrue(result[0].conflict)

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "test.sqlite"
        store.create(self.db)

    def test_index_matches_streaming_and_public_view(self):
        a = self.root / "first.json"
        b = self.root / "second.json"
        def point(minute, lat, accuracy=None, device=1):
            return dict(timestamp=f"2020-02-01T10:{minute:02}:00Z", latitudeE7=lat * 10**7,
                        longitudeE7=10**7, deviceTag=device, accuracy=accuracy)

        a.write_text(json.dumps({"locations": [
            point(1, 21), point(1, 21), point(2, 22, 111), point(3, 21),
            point(5, 23), point(6, 25, 30, 2), point(7, 26, 40, 2),
            point(8, 24), point(50, 23), point(51, 22)]}))
        b.write_text(json.dumps({"locations": [
            point(2, 22, 20), point(3, 22), point(4, 25), point(50, 23)]}))
        store.import_files(self.db, [a, b])
        interval = 0, 4_000_000_000_000
        for exclude in [False, True]:
            if exclude:
                management.set_excluded(self.db, store.page(self.db, *interval)[0][1], True)
            index = HistoryIndex(self.db)
            for ids in [[], [1], [2], [1, 2]]:
                for limit in [0, 25]:
                    selected = index.select(ids, limit)
                    for start, end in [interval, (1580551320000, 1580551620000)]:
                        expected, _ = store.page(self.db, start, end, ids, 0, limit)
                        self.assertEqual(selected.coverage(start, end),
                                         coverage(self.db, start, end, ids, limit))
                        bounds = selected.interval(start, end)
                        self.assertEqual(bounds[1] - bounds[0], len(expected))
                        for page in range(len(expected) // 3 + 1):
                            rows, more = selected.page(*bounds, page, 3)
                            self.assertEqual(more, len(expected) > page * 3 + 3)
                            self.assertEqual(rows, [{k: r[k] for k in store.COLUMNS}
                                                    for r in expected[page * 3:page * 3 + 3]])

    def test_pan_zoom_and_timeline_counts(self):
        source = self.root / "many.csv"
        with source.open("w") as f:
            f.write("Date,Time,Latitude,Longitude,Accuracy(m)\n")
            for n in range(5000):
                lon = -45 if n < 3000 else 45
                f.write(f"1/1/24,00:00:00,{n / 1000},{lon},5\n")
        store.import_files(self.db, [source], "UTC")
        cache = MapCache(self.db)
        rows, _, buckets, scene = cache.load(0, 4_000_000_000_000, [1], 0, 0)
        self.assertEqual(len(rows), 5000)
        self.assertEqual(sum(b.count for b in buckets), 5000)
        marks = scene.viewport(0, 0, 1024, 1024, 1024)
        self.assertEqual(sum(m.count for m in marks), 5000)
        self.assertLess(len(marks), 50)
        west = scene.viewport(0, 0, 1024, 512, 1024)
        east = scene.viewport(512, 0, 1024, 512, 1024)
        self.assertEqual(sum(m.count for m in west), 3000)
        self.assertEqual(sum(m.count for m in east), 2000)
        self.assertTrue(all(m.rank >= 3000 for m in east))
        index = cache.index
        self.assertEqual(cache.load(0, 4_000_000_000_000, [1], 0, 2)[0], [])
        self.assertIs(cache.index, index)
