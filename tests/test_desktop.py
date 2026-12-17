"""Exercise the actual Qt window with private-data-free, local fixtures."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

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

    def test_timeline_focus_back_days_and_selection(self):
        w = self.window
        chart = w.timeline
        original = w.filters()[1:3]
        self.assertEqual([b.count for b in chart.buckets], [3, 3])
        pos = QPoint(round(chart.bar_x(chart.buckets[0])), 38)
        QTest.mouseClick(chart, Qt.LeftButton, pos=pos)
        self.settle()
        self.assertEqual(len(w.map.rows), 3)
        self.assertEqual(w.filters()[1:3], (w.sources[0]["first_ms"], w.sources[0]["last_ms"]))
        w.browse_day(1)
        self.settle()
        self.assertEqual({r["source_id"] for r in w.map.rows}, {2})
        w.undo.click()
        self.settle()
        self.assertEqual({r["source_id"] for r in w.map.rows}, {1})
        mid, left = QPoint(chart.width() // 2, 25), QPoint(16, 25)
        QTest.mousePress(chart, Qt.LeftButton, pos=mid)
        QTest.mouseMove(chart, left)
        QTest.mouseRelease(chart, Qt.LeftButton, pos=left)
        self.settle()
        self.assertEqual(len(w.map.rows), 2)
        w.inspect([w.map.rows[0]])
        self.assertEqual(chart.marker, w.sources[0]["first_ms"])
        QTest.mouseClick(chart, Qt.RightButton, pos=mid)
        self.settle()
        self.assertEqual(w.filters()[1:3], original)
        self.assertIsNone(chart.marker)
        wheel = QWheelEvent(QPointF(pos), QPointF(chart.mapToGlobal(pos)), QPoint(), QPoint(0, 120),
                            Qt.NoButton, Qt.NoModifier, Qt.ScrollPhase.ScrollUpdate, False)
        self.app.sendEvent(chart, wheel)
        self.settle()
        self.assertEqual(len(w.map.rows), 3)
        self.assertLess(chart.span, original[1] - original[0])

    def test_timeline_spans_pages_and_respects_sources(self):
        w = self.window
        with patch.object(store, "PAGE_SIZE", 2):
            w.refresh()
            self.settle()
            self.assertEqual(len(w.map.rows), 2)
            self.assertEqual(sum(b.count for b in w.timeline.buckets), 6)
            w.forward.click()
            self.settle()
            self.assertEqual(sum(b.count for b in w.timeline.buckets), 6)
            w.focus_source(1)
            self.settle()
            self.assertEqual([b.count for b in w.timeline.buckets], [3])
            w.checks[1].click()
            self.settle()
            self.assertEqual(w.timeline.buckets, [])
