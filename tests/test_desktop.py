"""Exercise the actual Qt window with private-data-free, local fixtures."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from desktop.window import Window, utc
from desktop.map import GAP_COLOR, color
from desktop.overview import Mark
from desktop.consolidate import ConsolidateDialog
from desktop.export import ExportDialog
from beenthere.exports import Options
from desktop.review import ReviewDialog, SourceDialog
from desktop.timezone import ZoneDialog, system_zone
from zoneinfo import available_timezones
from beenthere import store


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setStyleSheet((Path(__file__).resolve().parents[1] /
                               "desktop/style.qss").read_text(encoding="utf-8"))

    def test_application_labels(self):
        self.assertEqual(self.window.windowTitle(), "BeenThere")
        self.assertEqual(self.window.lines.text(), "Trail lines")

    def test_branding_and_database_actions(self):
        w = self.window
        self.assertEqual(w.findChild(QLabel, "title").text(), "BeenThere")
        for button, method, action in [(w.new, "getSaveFileName", "New"),
                                       (w.open, "getOpenFileName", "Open")]:
            with patch("desktop.window.QFileDialog." + method, return_value=("", "")) as dialog:
                button.click()
            self.assertEqual(dialog.call_args.args[1], f"{action} BeenThere database")
            self.assertIn("BeenThere databases", dialog.call_args.args[3])
        with patch("desktop.window.QFileDialog.getOpenFileNames", return_value=([], "")) as dialog:
            w.add.click()
        self.assertEqual(dialog.call_args.args[1], "Import into BeenThere")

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

    def test_phone_photos_first_source_refresh_and_settings(self):
        from PIL import Image
        from PIL.ExifTags import IFD
        from PIL.TiffImagePlugin import IFDRational as R
        from desktop.photos import PhotoSettings

        w = self.window
        root = w.path.parent
        w.settings = QSettings(str(root / "test.ini"), QSettings.IniFormat)
        db = root / "empty.sqlite"
        w.open_path(db, create=True)
        self.settle()
        self.assertTrue(w.photo_settings.isEnabled())
        self.assertFalse(w.photo_update.isEnabled())
        output = root / "archive.csv"

        def configure(dialog):
            dialog.folder.setText(str(root))
            dialog.output.setText(str(output))
            return True

        with patch.object(PhotoSettings, "exec", configure):
            w.photo_settings.click()
        self.assertTrue(w.photo_update.isEnabled())
        for i in range(2):
            tags = Image.Exif()
            tags[IFD.GPSInfo] = {1: "N", 2: (R(10), R(0), R(0)), 3: "E", 4: (R(20), R(0), R(0)),
                                 7: (R(10), R(i), R(0)), 29: "2021:01:01"}
            Image.new("RGB", (8, 8)).save(root / f"{i}.jpg", exif=tags.tobytes())
            w.photo_update.click()
            self.settle()
            self.assertEqual(len(w.sources), 1)
            self.assertEqual(w.photo_source["name"], "Phone Photos")
            self.assertEqual(len(w.map.rows), i + 1)
        self.assertTrue(output.exists())
        w.checks[1].setChecked(False)
        self.settle()
        self.assertFalse(w.map.rows)
        w.open_path(root / "test.sqlite")
        self.settle()
        self.assertFalse(w.photo_update.isEnabled())
        w.photo_paths.clear()
        w.open_path(db)
        self.settle()
        w.photo_update.click()
        self.settle()
        self.assertIn("0 read", w.photo_note.text())

    def test_timezone_choices_and_validation(self):
        zone = ZoneDialog(self.window)
        zone.show()
        self.assertEqual(zone.combo.currentText(), system_zone())
        items = {zone.combo.itemText(i) for i in range(zone.combo.count())}
        self.assertTrue(available_timezones().issubset(items))
        self.assertIn("+05:45", items)
        zone.combo.setEditText("Invalid/Zone")
        zone.accept()
        self.assertTrue(zone.isVisible())
        zone.combo.setEditText("europe/athens")
        zone.accept()
        self.assertEqual(zone.zone, "Europe/Athens")
        zone = ZoneDialog(self.window)
        zone.combo.setEditText("-03:17")
        zone.accept()
        self.assertEqual(zone.zone, "-03:17")

    def test_escape_during_large_multi_file_import(self):
        w = self.window
        header = "Date,Time,Latitude,Longitude,Accuracy(m)\n"
        small = w.path.parent / "small.csv"
        small.write_text(header + "1/1/24,12:10:00,11,22,10\n")
        large = w.path.parent / "large.csv"
        large.write_text(header + "1/2/24,12:10:00,11,22,10\n" * 100_000)
        names = [str(small), str(large)]
        before = store.summary(w.path)
        with patch("desktop.window.QFileDialog.getOpenFileNames", return_value=(names, "")), \
                patch("desktop.window.csv_zone", return_value=("UTC", True)):
            w.import_data()
        deadline = time.monotonic() + 10
        while "records" not in w.message.text():
            self.app.processEvents()
            time.sleep(.005)
            self.assertLess(time.monotonic(), deadline, w.message.text())
        self.assertTrue(w.busy)
        self.assertTrue(w.cancel_button.isVisible())
        QTest.keyClick(w, Qt.Key_Escape)
        self.settle()
        self.assertIn("Cancelled", w.message.text())
        self.assertFalse(w.busy)
        self.assertTrue(w.add.isEnabled())
        self.assertEqual(store.summary(w.path), before)
        self.assertEqual(len(w.map.rows), 6)
        self.assertEqual(store.import_files(w.path, [small], "UTC"), 1)

    def test_escape_stops_playback_and_pending_filter(self):
        w = self.window
        w.playback.play.click()
        QTest.keyClick(w.playback.play, Qt.Key_Escape)
        self.assertFalse(w.playback.timer.isActive())
        w.accuracy.setValue(6)
        QTest.keyClick(w, Qt.Key_Escape)
        self.settle()
        self.assertTrue(w.retry.isVisible())
        w.retry.click()
        self.settle()
        self.assertEqual(len(w.map.rows), 4)

    def test_large_view_selects_across_pages_and_invalidates_after_edit(self):
        w = self.window
        with patch("desktop.window.DETAIL_LIMIT", 3), patch("desktop.overview.DETAIL_LIMIT", 3), \
                patch.object(store, "PAGE_SIZE", 2):
            w.open_path(w.path)
            self.settle()
            self.assertEqual(len(w.map.rows), 2)
            self.assertEqual(len(w.map.scene.x), 6)
            self.assertEqual(sum(m.count for m in w.map.marks), 6)
            before = w.map.center, w.map.zoom
            w.inspect_rank([4, 1])
            self.settle()
            self.assertEqual((w.index, w.playback.index), (2, 0))
            self.assertEqual((w.map.center, w.map.zoom), before)
            w.next.click()
            self.settle()
            self.assertEqual((w.index, w.playback.index), (0, 1))
            self.assertEqual(w.position.text(), "2 / 2")
            first_index = w.cache.index
            w.exclude(w.map.selected, True)
            self.settle()
            self.assertIsNot(w.cache.index, first_index)
            self.assertEqual(len(w.map.scene.x), 5)
            self.assertEqual(sum(b.count for b in w.timeline.buckets), 5)

    def test_map_export_formats_and_scope(self):
        w = self.window
        w.checks[2].setChecked(False)
        w.accuracy.setValue(6)
        self.settle()
        dialog = ExportDialog(w, *w.filters()[1:3], "Map selection")
        dialog.show()
        self.assertFalse(dialog.geometry_options.isVisible())
        dialog.format.setCurrentIndex(dialog.format.findData("obj"))
        self.assertTrue(dialog.geometry_options.isVisible())
        dialog.layout_mode.setCurrentIndex(1)
        dialog.units.setCurrentIndex(1)
        path = w.path.parent / "scene"
        with patch("desktop.export.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            dialog.choose()
        self.assertEqual(dialog.output, str(path) + ".obj")
        self.assertEqual(dialog.options(), Options("obj", "globe", 1000))
        with patch("desktop.window.choose_track", return_value=(dialog.output, dialog.options())):
            w.export_data()
            self.settle()
        lines = Path(dialog.output).read_text().splitlines()
        self.assertEqual(sum(line.startswith("v ") for line in lines), 2)
        self.assertIn("l 1 2", lines)
        self.assertIn("2 points", w.message.text())

    def test_consolidation_preview_and_export(self):
        w = self.window
        w.gap_mode.setCurrentText("Highlight")
        before = store.summary(w.path)
        w.settings = QSettings(str(w.path.parent / "private.ini"), QSettings.IniFormat)
        dialog = ConsolidateDialog(w)
        dialog.show()
        self.settle()
        self.assertEqual(len(dialog.result.selection.rows), 6)
        self.assertEqual(dialog.map.gap_mode, "Highlight")
        self.assertEqual(dialog.priority(), (1, 2))
        dialog.move_source(1)
        self.assertFalse(dialog.output.isEnabled())
        dialog.build.click()
        self.settle()
        self.assertEqual(dialog.result.selection.filters[0], (2, 1))
        self.assertTrue(dialog.output.isEnabled())
        dialog.category.setCurrentText("Trips")
        self.assertEqual(dialog.table.rowCount(), 2)
        dialog.table.selectRow(0)
        self.assertTrue(dialog.open_range.isEnabled())
        self.assertEqual(len(dialog.map.rows), 3)
        dialog.step.setValue(30)
        output = w.path.parent / "preview.csv"
        with patch("desktop.consolidate.choose_track", return_value=(str(output), Options("xyz"))), \
                patch("desktop.consolidate.confirm", return_value=True) as ask:
            dialog.choose_output()
            self.settle()
            self.assertIn("10 points", ask.call_args.args[2])
        data = output.read_text(encoding="utf-8")
        self.assertEqual(len(data.splitlines()), 11)
        self.assertIn("interpolated", data)
        dialog.open_range.click()
        self.settle()
        self.assertEqual(len(w.map.rows), 3)
        self.assertEqual(store.summary(w.path), before)
        reopened = ConsolidateDialog(w)
        self.settle()
        self.assertEqual(reopened.priority(), (2, 1))
        reopened.close()

    def test_escape_during_consolidation(self):
        from beenthere.operation import checkpoint

        def wait_for_cancel(*args):
            for _ in range(500):
                time.sleep(.005)
                checkpoint()
            raise AssertionError("Cancellation timed out")

        with patch("desktop.consolidate.prepare", wait_for_cancel), \
                patch("desktop.window.QMessageBox.warning") as warning:
            dialog = ConsolidateDialog(self.window)
            dialog.setModal(True)
            dialog.show()
            self.app.processEvents()
            QTest.keyClick(dialog, Qt.Key_Escape)
            self.settle()
            warning.assert_not_called()
        self.assertIn("Cancelled", dialog.message.text())
        self.assertFalse(dialog.output.isEnabled())
        dialog.build.click()
        self.settle()
        self.assertTrue(dialog.output.isEnabled())
        dialog.close()

    def test_gap_modes_render_only_segment_breaks(self):
        w = self.window
        m = w.map
        self.assertEqual(w.gap_mode.currentText(), "Break")
        before = store.summary(w.path), w.filters(), w.generation
        m.zoom = 12
        m.center = QPointF(.5, .5)
        m.rows = []
        for i, segment in enumerate((1, 1, 2)):
            xy = (.5 + (i - 1) * 120 / m.scale, .5)
            m.rows.append(dict(xy=xy, source_id=1, segment_id=segment, conflict=False))
            m.marks.append(Mark(*xy, i, 1, 1, False, segment))

        def pixels(paint):
            image = QImage(m.size(), QImage.Format_ARGB32)
            image.fill(Qt.transparent)
            with QPainter(image) as painter:
                paint(painter)
            x, y = int(m.middle.x()), int(m.middle.y())
            return [{image.pixelColor(x + offset + i, y).rgba() for i in range(15, 105)}
                    for offset in (-120, 0)]

        solid, dashed = QColor(color(1)).rgba(), QColor(GAP_COLOR).rgba()
        for paint in (m.paint_rows, m.paint_overview):
            for mode, gap in [("Break", {0}), ("Connect", {solid}), ("Highlight", {0, dashed})]:
                w.gap_mode.setCurrentText(mode)
                self.assertEqual(pixels(paint), [{solid}, gap], (paint, mode))
            w.lines.click()
            self.assertFalse(w.gap_mode.isEnabled())
            self.assertEqual(pixels(paint), [{0}, {0}])
            w.lines.click()
            self.assertTrue(w.gap_mode.isEnabled())
        # A missing viewport rank is not a gap between consecutive observations.
        m.marks[-1] = Mark(*m.rows[-1]["xy"], 4, 1, 1, False, 2)
        w.gap_mode.setCurrentText("Connect")
        self.assertEqual(pixels(m.paint_overview), [{solid}, {0}])
        self.assertEqual((store.summary(w.path), w.filters(), w.generation), before)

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

    def test_playback_scrub_and_page_transitions(self):
        w = self.window
        p = w.playback
        p.play.click()
        self.assertTrue(p.timer.isActive())
        self.assertIs(w.map.selected, w.map.rows[0])
        p.speed.setCurrentIndex(4)
        self.assertEqual(p.timer.interval(), 50)
        p.timer.timeout.emit()
        self.assertIs(w.map.selected, w.map.rows[1])
        p.play.click()
        self.assertFalse(p.timer.isActive())
        p.slider.setValue(3)
        self.assertEqual(w.timeline.marker, w.map.rows[3]["timestamp_ms"])
        chart = w.timeline
        QTest.mouseClick(chart, Qt.LeftButton, Qt.ShiftModifier, QPoint(chart.width() - 12, 25))
        self.assertIs(w.map.selected, w.map.rows[-1])
        self.assertEqual(len(w.map.rows), 6)
        with patch.object(store, "PAGE_SIZE", 2):
            w.refresh()
            self.settle()
            p.scrub(1)
            p.next.click()
            self.settle()
            self.assertEqual((w.index, p.index), (1, 0))
            p.prev.click()
            self.settle()
            self.assertEqual((w.index, p.index), (0, 1))
            p.play.click()
            p.timer.timeout.emit()
            self.settle()
            self.assertEqual(w.index, 1)
            self.assertTrue(p.timer.isActive())
            w.accuracy.setValue(6)
            self.assertFalse(p.timer.isActive())
            self.settle()
            self.assertEqual(sum(b.count for b in chart.buckets), 4)

    def test_review_exclusions_and_source_removal(self):
        w = self.window
        w.playback.next.click()
        with patch("desktop.window.confirm", return_value=True):
            w.omit.click()
        self.settle()
        self.assertEqual(len(w.map.rows), 5)
        review = ReviewDialog(w)
        review.show()
        review.kind.setCurrentText("Excluded")
        self.settle()
        self.assertEqual(len(review.entries), 1)
        review.action.click()
        self.settle()
        self.assertEqual(len(w.map.rows), 6)
        source = SourceDialog(w, w.sources[0])
        source.show()
        self.settle()
        self.assertIn("3 accepted", source.note.text())
        with patch("desktop.review.confirm", return_value=True):
            source.edit(False)
        self.settle()
        self.assertEqual(len(w.map.rows), 3)
        self.assertEqual(len(w.sources), 1)

    def test_review_focus_and_rejected_fields(self):
        w = self.window
        path = w.path
        f = path.parent / "overlap.csv"
        f.write_text("Date,Time,Latitude,Longitude,Accuracy(m)\n"
                     "1/1/21,10:10:00,11,22,10\n1/1/21,10:11:00,10,20,5\n"
                     "1/1/21,10:12:00,120,21,5\n")
        store.import_files(path, [f], "UTC")
        w.open_path(path)
        self.settle()
        details = SourceDialog(w, w.sources[-1])
        details.show()
        self.settle()
        self.assertEqual(details.table.item(0, 0).text(), "3")
        self.assertIn("120", details.table.item(0, 2).text())
        details.reject()
        review = ReviewDialog(w)
        review.show()
        review.kind.setCurrentText("Overlaps")
        self.settle()
        self.assertEqual(len(review.entries), 1)
        review.action.click()
        self.settle()
        self.assertEqual(w.filters()[3], [1, 3])
        review = ReviewDialog(w)
        review.show()
        review.kind.setCurrentText("Conflicts")
        self.settle()
        self.assertEqual(len(review.entries), 2)
        review.action.click()
        self.settle()
        self.assertEqual(len(w.map.rows), 2)
        self.assertTrue(w.map.selected["conflict"])

    def test_private_preferences_restore(self):
        w = self.window
        db = w.path
        settings = QSettings(str(db.parent / "prefs.ini"), QSettings.IniFormat)
        w.settings = settings
        w.focus_source(1)
        w.accuracy.setValue(6)
        w.period.setCurrentText("Year")
        w.playback.speed.setCurrentIndex(3)
        w.gap_mode.setCurrentText("Highlight")
        w.lines.setChecked(False)
        self.settle()
        w.map.zoom_at(1, QPointF(100, 100))
        expected = w.map.center, w.map.zoom
        w.close()
        self.window = Window(settings)
        self.addCleanup(self.window.close)
        w = self.window
        w.show()
        w.open_path(db)
        self.settle()
        self.assertEqual(expected, (w.map.center, w.map.zoom))
        self.assertEqual(w.filters()[3], [1])
        self.assertEqual(w.accuracy.value(), 6)
        self.assertEqual(len(w.map.rows), 2)
        self.assertEqual(w.period.currentText(), "Year")
        self.assertEqual(w.playback.speed.currentIndex(), 3)
        self.assertFalse(w.lines.isChecked())
        self.assertEqual(w.map.gap_mode, "Highlight")
        self.assertFalse(w.gap_mode.isEnabled())
        self.assertFalse(w.map.online)
