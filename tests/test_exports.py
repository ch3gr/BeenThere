import csv
import json
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from beenthere import exports, resample, store
from beenthere.consolidation import Rules, consolidate
from beenthere.index import HistoryIndex
from beenthere.operation import Cancelled, Operation

ALL = (0, 4_000_000_000_000)


class ExportTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "test.sqlite"
        store.create(self.path)
        file = self.root / "sample.csv"
        file.write_text("Date,Time,Latitude,Longitude,Accuracy(m)\n"
                        "1/1/24,10:00:00,0,0,7\n"
                        "1/1/24,10:01:00,0,1,6\n"
                        "1/1/24,10:02:00,1,1,5\n"
                        "1/1/24,11:00:00,1,2,4\n")
        store.import_files(self.path, [file], "UTC")

    def test_timing_axes_and_units(self):
        path = self.root / "timed.csv"
        self.assertEqual(store.export_track(self.path, path, *ALL, options=exports.Options("xyz")), 4)
        with path.open() as stream:
            rows = list(csv.DictReader(stream))
        degrees = exports.RADIUS_M * pi / 180
        self.assertAlmostEqual(float(rows[1]["x"]), degrees)
        self.assertAlmostEqual(float(rows[2]["z"]), -degrees)
        self.assertEqual([float(r["segment_s"]) for r in rows], [0, 60, 120, 0])
        self.assertEqual(float(rows[3]["elapsed_s"]), 3600)
        self.assertEqual(rows[1]["altitude_m"], "")
        self.assertEqual(float(rows[1]["y"]), 0)
        self.assertTrue(all(r["sample_kind"] == "observed" for r in rows))
        path = self.root / "globe.obj"
        store.export_track(self.path, path, *ALL, options=exports.Options("obj", "globe", 1000))
        lines = path.read_text().splitlines()
        self.assertTrue(lines[0].startswith("# BeenThere | "))
        self.assertEqual([s for s in lines if s.startswith(("l ", "p "))], ["l 1 2 3", "p 4"])
        self.assertEqual(list(map(float, lines[2].split()[1:])), [0, 0, 6371])

    def test_geojson_segments_and_filters(self):
        path = self.root / "map.geojson"
        # Exclude the first two fixes by reported accuracy.
        store.export_track(self.path, path, *ALL, [1], 5, exports.Options("geojson"))
        features = json.loads(path.read_text())["features"]
        self.assertEqual([f["geometry"]["type"] for f in features], ["Point", "Point"])
        self.assertEqual(features[1]["geometry"]["coordinates"], [2, 1])
        self.assertEqual(features[0]["properties"]["accuracy_m"], [5])
        self.assertEqual(features[0]["properties"]["altitude_m"], [None])
        empty = self.root / "empty.geojson"
        store.export_track(self.path, empty, 0, 1, options=exports.Options("geojson"))
        self.assertEqual(json.loads(empty.read_text())["features"], [])

    def test_large_geojson_continuity(self):
        def records():
            for i in range(8200):
                yield dict(latitude=0, longitude=i/1000, timestamp_ms=i, source_id=1,
                           segment_id=7 if i < 8193 else 8, altitude_m=None)
        path = self.root / "many.geojson"
        self.assertEqual(exports.write(path, records(), (), exports.Options("geojson")), 8200)
        parts = json.loads(path.read_text())["features"]
        self.assertEqual([f["properties"]["part"] for f in parts], [0, 1, 2, 0])
        self.assertEqual([len(f["geometry"]["coordinates"]) for f in parts], [4096, 4097, 2, 7])
        self.assertEqual(parts[1]["geometry"]["coordinates"][-1], parts[2]["geometry"]["coordinates"][0])
        self.assertEqual(parts[3]["properties"]["timestamp_ms"][0], 8193)

    def test_resampled_geometry_and_labels(self):
        result = consolidate(HistoryIndex(self.path), *ALL, 0, Rules((1,)))
        for fmt in ("obj", "geojson"):
            path = self.root / ("preview" + exports.EXTENSIONS[fmt])
            self.assertEqual(resample.export(result, path, "Track", 30, 180, exports.Options(fmt)), 6)
        obj = (self.root / "preview.obj").read_text()
        self.assertEqual(obj.count("# interpolated"), 2)
        self.assertIn("l 1 2 3 4 5\n", obj)
        self.assertIn("p 6\n", obj)
        features = json.loads((self.root / "preview.geojson").read_text())["features"]
        self.assertEqual(features[0]["geometry"]["coordinates"][1], [0.5, 0])
        props = features[0]["properties"]
        self.assertEqual(props["sample_kind"][1], "interpolated")
        self.assertEqual(props["left_observation_id"][1], props["observation_id"][0])
        self.assertEqual(props["right_observation_id"][1], props["observation_id"][2])
        self.assertIsNone(props["accuracy_m"][1])

    def test_cancel_and_existing_file(self):
        for fmt, suffix in exports.EXTENSIONS.items():
            dest = self.root / (fmt + suffix)
            op = Operation()
            def records():
                yield dict(segment_id=1, source_id=1, latitude=0, longitude=0,
                           altitude_m=None, timestamp_ms=0)
                op.cancel()
            with self.assertRaises(Cancelled), op.active():
                exports.write(dest, records(), store.COLUMNS, exports.Options(fmt))
            self.assertFalse(dest.exists())
            dest.write_text("original")
            with self.assertRaises(FileExistsError):
                store.export_track(self.path, dest, *ALL, options=exports.Options(fmt))
            self.assertEqual(dest.read_text(), "original")
