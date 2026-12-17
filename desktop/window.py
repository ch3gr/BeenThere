from functools import partial
from pathlib import Path
import json

from PySide6.QtCore import (QDateTime, QObject, QRunnable, Qt, QThreadPool, QTimer, QTimeZone,
                            Signal, Slot)
from PySide6.QtWidgets import (QCheckBox, QDateTimeEdit, QFileDialog, QFrame,
                               QHBoxLayout, QInputDialog, QLabel, QMainWindow,
                               QMessageBox, QPushButton, QScrollArea, QSpinBox,
                               QVBoxLayout, QWidget)

from location_history import store
from location_history.coverage import adjacent_day, coverage
from .basemap import load_world, prepare
from .map import Map, color
from .timeline import Timeline


def utc(t):
    return QDateTime.fromMSecsSinceEpoch(t, QTimeZone.utc())


def stamp(t):
    return utc(t).toString("yyyy-MM-dd HH:mm:ss.zzz")


def load_page(path, start, end, ids, index):
    rows, more = store.page(path, start, end, ids, index)
    return prepare(rows), more, coverage(path, start, end, ids)


def button(text, callback, name=""):
    widget = QPushButton(text, objectName=name)
    widget.clicked.connect(lambda: callback())
    widget.setCursor(Qt.PointingHandCursor)
    return widget


def label(text="", name=""):
    widget = QLabel(text, objectName=name)
    widget.setTextFormat(Qt.PlainText)
    return widget


def line(parent, spacing=8, margins=(0, 0, 0, 0)):
    layout = QHBoxLayout(parent)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return layout


class Results(QObject):
    done = Signal(int, object, object)


class Task(QRunnable):
    def __init__(self, signals, key, work):
        super().__init__()
        self.signals, self.key, self.work = signals, key, work

    def run(self):
        try:
            result = self.work()
        except Exception as error:
            self.signals.done.emit(self.key, None, str(error) or type(error).__name__)
        else:
            self.signals.done.emit(self.key, result, None)


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Location History")
        self.resize(1300, 880)
        self.path = None
        self.sources = []
        self.checks = {}
        self.jobs = {}
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.results = Results(self)
        self.results.done.connect(self.completed)
        self.serial = self.generation = self.index = 0
        self.busy = False
        self.debounce = QTimer(self, singleShot=True, interval=200)
        self.debounce.timeout.connect(self.refresh)
        main = QWidget()
        self.setCentralWidget(main)
        root = QVBoxLayout(main)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QFrame(objectName="header")
        top = line(header, 10, (21, 14, 18, 14))
        top.addWidget(label("Location History", "title"))
        self.filename = label("Create or open a database", "file")
        top.addWidget(self.filename, 1)
        self.new = button("New", lambda: self.choose(True))
        self.open = button("Open", lambda: self.choose(False))
        self.export = button("Export CSV", self.export_data)
        self.add = button("+  Import", self.import_data, "primary")
        for control in (self.new, self.open, self.export, self.add):
            top.addWidget(control)
        root.addWidget(header)
        body = line(None, 0)
        root.addLayout(body, 1)
        self.build_sidebar(body)
        right = QVBoxLayout()
        right.setSpacing(0)
        body.addLayout(right, 1)
        tools = QWidget(objectName="tools")
        bar = line(tools, 14, (16, 10, 16, 10))
        self.count = label("No database", "count")
        bar.addWidget(self.count, 1)
        self.back = button("‹ Page", lambda: self.refresh(self.index - 1))
        self.forward = button("Page ›", lambda: self.refresh(self.index + 1))
        for b in (self.back, self.forward):
            bar.addWidget(b)
            b.hide()
        self.lines = QCheckBox("Track lines")
        self.lines.setChecked(True)
        self.lines.toggled.connect(self.toggle_lines)
        bar.addWidget(self.lines)
        self.online = QCheckBox("Street map")
        self.online.setToolTip("Online tiles reveal the viewed area to OpenStreetMap")
        self.online.toggled.connect(self.toggle_tiles)
        bar.addWidget(self.online)
        right.addWidget(tools)
        self.map = Map()
        right.addWidget(self.map, 1)
        self.build_timeline(right)
        self.build_inspector(right)
        self.map.inspected.connect(self.inspect)
        self.message = label("Open a database or create one to import KML, JSON and App Usage CSV.", "status")
        self.message.setWordWrap(True)
        root.addWidget(self.message)
        self.enable_controls()
        self.run(load_world, self.show_world)

    def build_sidebar(self, body):
        self.sidebar = QWidget(objectName="sidebar")
        self.sidebar.setFixedWidth(350)
        body.addWidget(self.sidebar)
        stack = QVBoxLayout(self.sidebar)
        stack.setContentsMargins(16, 14, 14, 14)
        stack.setSpacing(9)
        heading = line(None)
        heading.addWidget(label("Sources", "heading"), 1)
        heading.addWidget(button("Show all", lambda: self.focus_source(None), "link"))
        stack.addLayout(heading)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        stack.addWidget(self.scroll, 1)
        interval = line(None)
        interval.addWidget(label("Time range  ·  UTC", "heading"), 1)
        interval.addWidget(button("Reset", self.reset_range, "link"))
        stack.addLayout(interval)
        self.start, self.end = QDateTimeEdit(), QDateTimeEdit()
        for title, edit in [("From", self.start), ("Until", self.end)]:
            row = line(None)
            row.addWidget(label(title))
            edit.setTimeZone(QTimeZone.utc())
            edit.setDisplayFormat("yyyy-MM-dd  HH:mm:ss.zzz")
            edit.setCalendarPopup(True)
            edit.setKeyboardTracking(False)
            edit.dateTimeChanged.connect(self.changed)
            row.addWidget(edit)
            stack.addLayout(row)
        gap = line(None)
        gap.addWidget(label("Max gap"), 1)
        self.gap = QSpinBox(minimum=1, maximum=1440)
        self.gap.setSuffix(" min")
        gap.addWidget(self.gap)
        gap.addWidget(button("Apply", self.change_gap))
        stack.addLayout(gap)

    def build_timeline(self, right):
        self.ranges = []
        self.navigation = QWidget(objectName="tools")
        bar = line(self.navigation, 8, (16, 5, 16, 0))
        self.total = label("Coverage  ·  UTC", "heading")
        bar.addWidget(self.total, 1)
        self.undo = button("Back", self.previous_range, "link")
        self.undo.setToolTip("Return to the previous timeline interval")
        bar.addWidget(self.undo)
        for caption, direction in [("‹ Day", -1), ("Day ›", 1)]:
            day = button(caption, partial(self.browse_day, direction))
            day.setToolTip("Skip to a recorded UTC day, wrapping at the ends")
            bar.addWidget(day)
        bar.addWidget(button("All time", self.reset_range))
        right.addWidget(self.navigation)
        self.timeline = Timeline()
        self.timeline.selected.connect(self.select_range)
        self.timeline.reset.connect(self.reset_range)
        right.addWidget(self.timeline)

    def select_range(self, start, end, remember=True):
        if not self.sources or self.busy:
            return
        _, old_start, old_end, _ = self.filters()
        start = max(start, min(s["first_ms"] for s in self.sources))
        end = min(end, max(s["last_ms"] for s in self.sources))
        if start > end or (start, end) == (old_start, old_end):
            return
        if remember and old_start <= old_end:
            self.ranges.append((old_start, old_end))
            self.ranges = self.ranges[-50:]
        self.undo.setEnabled(bool(self.ranges))
        self.start.setDateTime(utc(start))
        self.end.setDateTime(utc(end))

    def previous_range(self):
        if self.ranges:
            self.select_range(*self.ranges.pop(), remember=False)
            self.undo.setEnabled(bool(self.ranges))

    def browse_day(self, direction):
        args = self.filters()
        if args[3]:
            self.run(partial(adjacent_day, *args, direction),
                     lambda result: self.select_range(*result) if result else None,
                     generation=self.generation)

    def build_inspector(self, right):
        drawer = QFrame(objectName="drawer")
        layout = line(drawer, 8, (16, 10, 16, 10))
        self.detail = label("Click a point to inspect it.\nDrag to pan  ·  Scroll to zoom", "detail")
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail, 1)
        self.prev = button("‹", lambda: self.step(-1))
        self.next = button("›", lambda: self.step(1))
        self.position = label()
        for control in (self.prev, self.position, self.next):
            layout.addWidget(control)
        self.inspect([])
        right.addWidget(drawer)

    def run(self, work, callback, *, generation=None, lock=False):
        if lock:
            self.busy = True
            self.generation += 1
            self.debounce.stop()
            self.enable_controls()
        self.serial += 1
        self.jobs[self.serial] = callback, generation, lock
        self.pool.start(Task(self.results, self.serial, work))

    @Slot(int, object, object)
    def completed(self, key, result, error):
        callback, generation, lock = self.jobs.pop(key)
        if generation is not None and generation != self.generation:
            return
        if lock:
            self.busy = False
            self.enable_controls()
        if error:
            self.message.setText(error)
            QMessageBox.warning(self, "Location History", error)
            if lock and self.path:
                self.refresh()
        else:
            callback(result)

    def enable_controls(self):
        self.new.setEnabled(not self.busy)
        self.open.setEnabled(not self.busy)
        self.add.setEnabled(bool(self.path) and not self.busy)
        self.sidebar.setEnabled(bool(self.sources) and not self.busy)
        self.navigation.setVisible(bool(self.sources))
        self.timeline.setVisible(bool(self.sources))
        self.navigation.setEnabled(not self.busy)
        self.timeline.setEnabled(not self.busy)
        self.export.setEnabled(bool(self.sources) and not self.busy)
        self.back.setEnabled(not self.busy)
        self.forward.setEnabled(not self.busy)

    def show_world(self, world):
        self.map.world = world
        self.map.update()

    def choose(self, create):
        dialog = QFileDialog.getSaveFileName if create else QFileDialog.getOpenFileName
        name, _ = dialog(self, "New database" if create else "Open database", "",
                         "Location history (*.sqlite *.sqlite3 *.db);;All files (*)")
        if name:
            path = Path(name)
            if create and not path.suffix:
                path = path.with_suffix(".sqlite")
            self.open_path(path, create)

    def open_path(self, path, create=False):
        def work():
            if create:
                store.create(path)
            return store.summary(path)

        self.message.setText("Opening database…")
        self.run(work, partial(self.populate, path), lock=True)

    def populate(self, path, result):
        self.path = path
        self.filename.setText(self.filename.fontMetrics().elidedText(path.name, Qt.ElideMiddle, 220))
        self.filename.setToolTip(str(path))
        self.sources, gap = result
        self.gap.setValue(gap)
        panel = QWidget(objectName="panel")
        cards = QVBoxLayout(panel)
        cards.setContentsMargins(0, 0, 6, 0)
        cards.setSpacing(9)
        self.checks.clear()
        for s in self.sources:
            sid = s["id"]
            card = QFrame(objectName="card")
            card.setStyleSheet(f"QFrame#card {{border-left: 4px solid {color(sid)};}}")
            fields = QVBoxLayout(card)
            fields.setContentsMargins(10, 7, 9, 10)
            fields.setSpacing(3)
            row = line(None, 3)
            check = QCheckBox()
            check.setAccessibleName(s["name"])
            check.setChecked(True)
            check.toggled.connect(self.changed)
            self.checks[sid] = check
            row.addWidget(check)
            title = label(s["name"], "source")
            title.setToolTip(s["name"])
            title.setText(title.fontMetrics().elidedText(s["name"], Qt.ElideMiddle, 180))
            row.addWidget(title, 1)
            row.addWidget(button("Solo", partial(self.focus_source, sid), "link"))
            fields.addLayout(row)
            first, last = stamp(s["first_ms"]), stamp(s["last_ms"])
            dates = first[:10] if first[:10] == last[:10] else first[:10] + " – " + last[:10]
            date_label = label(dates + " UTC", "dates")
            date_label.setToolTip(f"{first} – {last} UTC")
            fields.addWidget(date_label)
            fields.addWidget(label(f"{s['accepted']:,} observations  ·  {s['zone']}", "meta"))
            fields.addWidget(label(f"{s['duplicates']:,} duplicates  ·  {s['rejected']:,} rejected", "meta"))
            if s["warnings"]:
                warning = label(s["warnings"], "warning")
                warning.setWordWrap(True)
                fields.addWidget(warning)
            cards.addWidget(card)
        cards.addStretch()
        self.scroll.setWidget(panel)
        self.enable_controls()
        self.reset_range()

    def reset_range(self):
        self.ranges.clear()
        self.undo.setEnabled(False)
        if self.sources:
            self.start.setDateTime(utc(min(s["first_ms"] for s in self.sources)))
            self.end.setDateTime(utc(max(s["last_ms"] for s in self.sources)))
        self.refresh()

    def focus_source(self, sid):
        for key, check in self.checks.items():
            check.setChecked(sid is None or sid == key)
        self.refresh()

    def filters(self):
        return (self.path, self.start.dateTime().toMSecsSinceEpoch(),
                self.end.dateTime().toMSecsSinceEpoch(),
                [sid for sid, check in self.checks.items() if check.isChecked()])

    def changed(self):
        self.generation += 1
        self.timeline.set_interval(*self.filters()[1:3])
        self.total.setText("Coverage  ·  UTC")
        self.export.setEnabled(False)
        self.debounce.start()

    def refresh(self, index=0):
        self.debounce.stop()
        self.generation += 1
        args = self.filters()
        self.index = max(0, index)
        self.timeline.set_interval(*args[1:3])
        self.export.setEnabled(False)
        self.count.setText("Loading…")
        if args[1] > args[2]:
            self.display(([], False, []))
            self.message.setText("The start must be at or before the end.")
            return
        self.run(partial(load_page, *args, self.index), self.display, generation=self.generation)

    def display(self, result):
        rows, more, buckets = result
        self.timeline.populate(buckets)
        self.total.setText(f"Coverage  ·  {sum(b.count for b in buckets):,} points  ·  UTC")
        self.export.setEnabled(bool(self.sources) and not self.busy)
        self.back.setVisible(self.index > 0)
        self.forward.setVisible(more)
        self.map.set_rows(rows)
        page = f"  ·  Page {self.index + 1}" if self.index or more else ""
        self.count.setText(f"{len(rows):,} points{page}")
        segments = len({r["segment_id"] for r in rows})
        conflicts = sum(row["conflict"] for row in rows)
        self.message.setText(f"{segments:,} segments  ·  {conflicts:,} conflicting points  ·  "
                             "Click a timeline bar, drag a range or scroll to zoom. Right-click to reset."
                             if self.sources else "Ready to import KML, Google JSON or App Usage CSV.")

    def import_data(self):
        names, _ = QFileDialog.getOpenFileNames(self, "Import location history", "",
                                               "Location exports (*.kml *.json *.csv)")
        if not names:
            return
        zone = None
        if any(Path(name).suffix.lower() == ".csv" for name in names):
            zone, ok = QInputDialog.getText(self, "App Usage timezone",
                "Timezone for the selected CSV files (e.g. Europe/Athens or +02:00)\n"
                "Ambiguous or nonexistent times will be rejected and reported.")
            if not ok:
                return
            zone = zone.strip()
        path = self.path

        def work():
            added = store.import_files(path, names, zone)
            return added, store.summary(path)

        def imported(result):
            added, summary = result
            self.populate(path, summary)
            if added < len(names):
                QMessageBox.information(self, "Import complete",
                    f"Added {added} sources. Skipped {len(names) - added} already imported files.")

        self.message.setText("Importing and checking observations…")
        self.run(work, imported, lock=True)

    def change_gap(self):
        self.message.setText("Updating segments…")
        self.run(partial(store.set_gap, self.path, self.gap.value()), lambda _: self.refresh(), lock=True)

    def export_data(self):
        path, start, end, ids = self.filters()
        if start > end or not ids:
            QMessageBox.warning(self, "Export", "Choose a valid time range and at least one source.")
            return
        output, _ = QFileDialog.getSaveFileName(self, "Export to a new file", "", "CSV (*.csv)")
        if output:
            if not Path(output).suffix:
                output += ".csv"
            self.message.setText("Exporting…")
            self.run(partial(store.export_csv, path, output, start, end, ids),
                     lambda n: self.message.setText(f"Exported {n:,} points to {output}"), lock=True)

    def toggle_lines(self, enabled):
        self.map.lines = enabled
        self.map.update()

    def toggle_tiles(self, enabled):
        if enabled and QMessageBox.question(self, "Online street map",
                "Tile requests reveal the viewed area and your IP address to OpenStreetMap. "
                "Location records stay local. Enable online tiles?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            self.online.setChecked(False)
            return
        self.map.set_online(enabled)

    def inspect(self, hits):
        self.hits, self.hit_index = hits, 0
        self.timeline.marker = None
        self.timeline.update()
        for widget in (self.prev, self.next, self.position):
            widget.setVisible(len(hits) > 1)
        if hits:
            self.step(0)
        else:
            self.detail.setText("Click a point to inspect it.\nDrag to pan  ·  Scroll to zoom")

    def step(self, delta):
        self.hit_index = (self.hit_index + delta) % len(self.hits)
        row = self.hits[self.hit_index]
        self.timeline.marker = row["timestamp_ms"]
        self.timeline.update()
        self.map.selected = row
        self.map.update()
        self.position.setText(f"{self.hit_index + 1} / {len(self.hits)}")
        names = ", ".join(s["name"] for s in self.sources if s["id"] in json.loads(row["source_ids"]))
        accuracy = "unknown" if row["accuracy_m"] is None else f"{row['accuracy_m']:g} m"
        conflict = "  ·  Conflicting position" if row["conflict"] else ""
        self.detail.setText(f"{stamp(row['timestamp_ms'])} UTC  ·  {names}{conflict}\n"
                            f"{row['latitude']:.7f}, {row['longitude']:.7f}  ·  Accuracy {accuracy}")

    def closeEvent(self, event):
        if self.busy:
            self.message.setText("Please wait for the database operation to finish before closing.")
            event.ignore()
        else:
            self.debounce.stop()
            self.pool.clear()
            self.pool.waitForDone()
            event.accept()
