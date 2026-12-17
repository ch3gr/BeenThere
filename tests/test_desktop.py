"""Exercise the actual Qt window with private-data-free, local fixtures."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from desktop.window import Window, utc
from location_history import store


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setStyleSheet((Path(__file__).resolve().parents[1] /
                               "desktop/style.qss").read_text(encoding="utf-8"))

    def settle(self):
        deadline = time.monotonic() + 10
        while self.window.jobs or self.window.debounce.isActive():
            self.app.processEvents()
            time.sleep(.01)
            self.assertLess(time.monotonic(), deadline)
        self.app.processEvents()

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        db = root / "test.sqlite"
        store.create(db)
        files = []
        for i in [1, 2]:
            source = root / f"{i}.csv"
            source.write_text("Date,Time,Latitude,Longitude,Accuracy(m)\n"
                              f"1/1/2{i},10:10:00,10,20,7\n"
                              f"1/1/2{i},10:11:00,10,20,6\n"
                              f"1/1/2{i},10:12:00,10.01,20.01,5\n")
            files.append(source)
        store.import_files(db, files, "UTC")
        for file in files:
            file.unlink()
        self.window = Window()
        self.addCleanup(self.window.close)
        self.window.show()
        self.window.open_path(db)
        self.settle()

    def test_map_navigation_and_inspection(self):
        w = self.window
        m = w.map
        self.assertIsNone(m.tiles)
        self.assertIsNotNone(m.world)
        self.assertEqual(len(m.rows), 6)
        position = m.screen(m.rows[0]).toPoint()
        QTest.mouseClick(m, Qt.LeftButton, pos=position)
        self.assertEqual(len(w.hits), 4)
        self.assertIn("Accuracy 7 m", w.detail.text())
        w.next.click()
        self.assertIn("Accuracy 6 m", w.detail.text())
        original = m.zoom, m.center
        anchor = QPointF(position)
        event = QWheelEvent(anchor, m.mapToGlobal(anchor), QPoint(), QPoint(0, 120),
                            Qt.NoButton, Qt.NoModifier, Qt.ScrollPhase.ScrollUpdate, False)
        self.app.sendEvent(m, event)
        self.assertEqual(m.zoom, original[0] + 1)
        self.assertLess((m.screen(m.rows[0]) - anchor).manhattanLength(), 2)
        center = m.center
        QTest.mousePress(m, Qt.LeftButton, pos=position)
        QTest.mouseMove(m, position + QPoint(40, 20))
        QTest.mouseRelease(m, Qt.LeftButton, pos=position + QPoint(40, 20))
        self.assertNotEqual(center, m.center)
        m.fit_button.click()
        self.assertEqual((m.zoom, m.center), original)
        w.lines.click()
        self.assertFalse(m.lines)

    def test_sources_filter_and_stale_results(self):
        w = self.window
        w.focus_source(1)
        w.focus_source(2)
        self.settle()
        self.assertEqual([r["source_id"] for r in w.map.rows], [2, 2, 2])
        w.end.setDateTime(utc(w.sources[1]["first_ms"]))
        self.settle()
        self.assertEqual(len(w.map.rows), 1)
        w.checks[2].click()
        self.settle()
        self.assertEqual(w.map.rows, [])
        w.reset_range()
        w.focus_source(None)
        self.settle()
        self.assertEqual(len(w.map.rows), 6)
