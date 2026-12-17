from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Timer
import unittest
from unittest.mock import patch

from location_history import management, store
from location_history.operation import Cancelled, Operation


class CancellationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "test.sqlite"
        store.create(self.db)
        self.file = self.root / "original.csv"
        self.header = "Date,Time,Latitude,Longitude,Accuracy(m)\n"
        self.file.write_text(self.header + "1/1/22,03:01:00,10,20,7\n")
        store.import_files(self.db, [self.file], "UTC")

    def test_cancel_replacement_during_rebuild(self):
        replacement = self.root / "new.csv"
        replacement.write_text(self.header + "1/1/22,05:01:00,10,20,7\n")
        source = store.summary(self.db)[0][0]
        def progress(message):
            if "Rebuilding" in message:
                op.cancel()

        op = Operation(progress)
        with self.assertRaises(Cancelled), op.active():
            management.edit_source(self.db, source, replacement, "UTC")
        self.assertEqual(store.summary(self.db)[0], [source])
        self.assertEqual(store.page(self.db, 0, 4_000_000_000_000)[0][0]["source_name"], self.file.name)

    def test_cancel_export_only_removes_new_file(self):
        op = Operation()
        original = store._rows
        def rows(*args):
            yield from original(*args)
            op.cancel()

        output = self.root / "export.csv"
        with patch.object(store, "_rows", rows), self.assertRaises(Cancelled), op.active():
            store.export_csv(self.db, output, 0, 4_000_000_000_000)
        self.assertFalse(output.exists())
        output.write_text("unchanged")
        with self.assertRaises(FileExistsError):
            store.export_csv(self.db, output, 0, 4_000_000_000_000)
        self.assertEqual(output.read_text(), "unchanged")

    def test_cancel_sqlite_and_reuse_database(self):
        op = Operation()
        with self.assertRaises(Cancelled), op.active(), store.connect(self.db, write=True) as db:
            db.execute("UPDATE settings SET gap_minutes=10")
            timer = Timer(.03, op.cancel)
            timer.start()
            self.addCleanup(timer.cancel)
            db.execute("""WITH RECURSIVE n(i) AS (VALUES(0) UNION ALL
                        SELECT i+1 FROM n WHERE i<100000000) SELECT sum(i) FROM n""").fetchone()
        self.assertEqual(store.summary(self.db)[1], store.DEFAULT_GAP)
        with Operation().active():
            store.set_gap(self.db, 15)
        self.assertEqual(store.summary(self.db)[1], 15)

    def test_cancellation_after_commit_is_too_late(self):
        op = Operation()
        with op.active():
            store.set_gap(self.db, 12)
            self.assertFalse(op.cancel())
            self.assertEqual(store.summary(self.db)[1], 12)
