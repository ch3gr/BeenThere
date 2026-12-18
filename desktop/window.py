from functools import partial
from hashlib import sha256
from pathlib import Path
import json

from PySide6.QtCore import (QDateTime, QObject, QPointF, QRunnable, QSize, Qt, QThreadPool, QTimer, QTimeZone,
                            Signal, Slot)
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateTimeEdit, QFileDialog, QFrame,
                               QHBoxLayout, QLabel, QMainWindow,
                               QMessageBox, QPushButton, QScrollArea, QSpinBox,
                               QVBoxLayout, QWidget)

from location_history import management, store
from location_history.operation import Cancelled, Operation
from location_history.coverage import adjacent_day, coverage
from .basemap import load_world, prepare
from .export import choose_track
from .map import Map, color, gap_icon
from .overview import DETAIL_LIMIT, MapCache
from .photos import PhotoSettings
from .playback import Playback
from .review import ReviewDialog, SourceDialog, confirm, csv_zone
from .timeline import Timeline


def utc(t):
    return QDateTime.fromMSecsSinceEpoch(t, QTimeZone.utc())


def stamp(t):
    return utc(t).toString("yyyy-MM-dd HH:mm:ss.zzz")


def load_page(path, start, end, ids, index, accuracy, cache=None):
    if cache is not None:
        rows, more, buckets, scene = cache.load(start, end, ids, index, accuracy)
    else:
        rows, more = store.page(path, start, end, ids, index, accuracy)
        buckets = coverage(path, start, end, ids, accuracy)
        scene = None
    for i, row in enumerate(rows):
        row["page_index"] = i
    return prepare(rows), more, buckets, scene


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
    progress = Signal(int, str)


class Task(QRunnable):
    def __init__(self, signals, key, work):
        super().__init__()
        self.signals, self.key, self.work = signals, key, work
        self.operation = Operation(lambda text: signals.progress.emit(key, text))

    def run(self):
        try:
            with self.operation.active():
                result = self.work()
                self.operation.finish()
        except Exception as error:
            if isinstance(error, Cancelled) or self.operation.cancelled.is_set():
                self.signals.done.emit(self.key, None, Cancelled)
            else:
                self.signals.done.emit(self.key, None, str(error) or type(error).__name__)
        else:
            self.signals.done.emit(self.key, result, None)


class Window(QMainWindow):
    def __init__(self, settings=None):
        super().__init__()
        self.settings = settings
        self.restore_view = None
        self.cache = self.viewport_job = None
        self.setWindowTitle("Location History")
        self.resize(1300, 880)
        self.path = None
        self.sources = []
        self.photo_paths = {}
        self.checks = {}
        self.jobs = {}
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.results = Results(self)
        self.results.done.connect(self.completed)
        self.results.progress.connect(self.progress)
        self.escape = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self.escape.activated.connect(self.cancel_active)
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
        self.review = button("Review", lambda: self.dialog(ReviewDialog))
        self.consolidate = button("Consolidate", self.consolidation_dialog)
        self.export = button("Export…", self.export_data)
        self.add = button("+  Import", self.import_data, "primary")
        for control in (self.new, self.open, self.review, self.consolidate, self.export, self.add):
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
        gaps = line(None, 6)
        gaps.addWidget(label("Gaps"))
        self.gap_mode = QComboBox()
        self.gap_mode.setAccessibleName("Gaps")
        self.gap_mode.setIconSize(QSize(32, 12))
        for mode in ("Connect", "Break", "Highlight"):
            self.gap_mode.addItem(gap_icon(mode), mode)
        self.gap_mode.setCurrentText("Break")
        self.gap_mode.setToolTip("Connect draws a solid line across segment breaks.\n"
                                 "Break leaves gaps empty.\n"
                                 "Highlight shows gaps as dashed amber lines.\n"
                                 "Display only. Stored segments and exports stay unchanged.")
        self.gap_mode.currentTextChanged.connect(self.change_gap_mode)
        gaps.addWidget(self.gap_mode)
        bar.addLayout(gaps)
        self.online = QCheckBox("Street map")
        self.online.setToolTip("Online tiles reveal the viewed area to OpenStreetMap")
        self.online.toggled.connect(self.toggle_tiles)
        bar.addWidget(self.online)
        right.addWidget(tools)
        self.map = Map()
        self.map.viewport_changed.connect(self.request_viewport)
        self.map.rank_selected.connect(self.inspect_rank)
        right.addWidget(self.map, 1)
        self.build_timeline(right)
        self.playback = Playback()
        self.timeline.scrubbed.connect(self.playback.scrub_time)
        self.playback.seek.connect(self.play_point)
        self.playback.turn_page.connect(self.play_page)
        right.addWidget(self.playback)
        self.build_inspector(right)
        self.map.inspected.connect(self.inspect)
        self.message = label("Open a database or create one to import KML, JSON and App Usage CSV.", "status")
        self.message.setWordWrap(True)
        status = line(None, 0)
        status.addWidget(self.message, 1)
        self.cancel_button = button("Cancel  ·  Esc", self.cancel_active)
        self.cancel_button.hide()
        status.addWidget(self.cancel_button)
        self.retry = button("Reload view", self.refresh)
        self.retry.hide()
        status.addWidget(self.retry)
        root.addLayout(status)
        if settings is not None:
            self.lines.setChecked(settings.value("lines", True, type=bool))
            self.gap_mode.setCurrentText(settings.value("gap_mode", "Break"))
            self.playback.speed.setCurrentIndex(settings.value("rate", 1, type=int))
            self.period.setCurrentText(settings.value("period", "Day"))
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
        self.show_all = button("Show all", lambda: self.focus_source(None), "link")
        heading.addWidget(self.show_all)
        stack.addLayout(heading)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        stack.addWidget(self.scroll, 1)
        self.filter_panel = QWidget()
        stack.addWidget(self.filter_panel)
        stack = QVBoxLayout(self.filter_panel)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(9)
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
        quality = line(None)
        quality.addWidget(label("Max accuracy"), 1)
        self.accuracy = QSpinBox(minimum=0, maximum=1000000)
        self.accuracy.setSpecialValueText("Any")
        self.accuracy.setSuffix(" m")
        self.accuracy.setKeyboardTracking(False)
        self.accuracy.setToolTip("Hide larger reported radii. Unknown accuracy stays visible.")
        self.accuracy.valueChanged.connect(self.changed)
        quality.addWidget(self.accuracy)
        quality.addWidget(button("Clear", lambda: self.accuracy.setValue(0), "link"))
        stack.addLayout(quality)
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
        self.period = QComboBox()
        self.period.addItems(["Day", "Month", "Year"])
        for caption, direction in [("‹", -1), ("›", 1)]:
            day = button(caption, partial(self.browse_day, direction))
            day.setToolTip("Skip to a recorded UTC period, wrapping at the ends")
            bar.addWidget(day)
            if direction < 0:
                bar.addWidget(self.period)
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
            self.run(partial(adjacent_day, *args, direction, self.period.currentText(),
                             self.accuracy.value()),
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
        self.omit = button("Exclude…", self.exclude_selected)
        layout.addWidget(self.omit)
        self.inspect([])
        right.addWidget(drawer)

    def run(self, work, callback, *, generation=None, lock=False):
        if lock:
            self.playback.stop()
            self.busy = True
            self.invalidate_view()
            self.debounce.stop()
            self.enable_controls()
        self.serial += 1
        task = Task(self.results, self.serial, work)
        self.jobs[self.serial] = callback, generation, lock, task.operation
        if lock or generation is not None:
            self.cancel_button.show()
            self.cancel_button.setEnabled(True)
        self.pool.start(task)
        return task.operation

    @Slot(int, str)
    def progress(self, key, text):
        job = self.jobs.get(key)
        if job and (job[2] or job[1] == self.generation) and not job[3].cancelled.is_set():
            self.message.setText(text)

    def invalidate_view(self):
        self.generation += 1
        if self.viewport_job:
            self.viewport_job.cancel()
        for _, generation, _, operation in self.jobs.values():
            if generation is not None:
                operation.cancel()

    def cancel_active(self):
        self.playback.stop()
        if self.viewport_job:
            self.viewport_job.cancel()
        if self.map.tiles and self.map.tiles.pending:
            self.online.setChecked(False)
        requested = False
        for _, generation, lock, operation in self.jobs.values():
            if lock or generation == self.generation:
                requested |= operation.cancel()
        if self.debounce.isActive():
            self.debounce.stop()
            self.cancelled_view()
        elif requested:
            self.cancel_button.setEnabled(False)
            self.message.setText("Cancelling… Please wait for cleanup.")

    def cancelled_view(self):
        # A previous page may belong to a different database or set of filters.
        self.restore_view = None
        self.display(([], False, [], None))
        self.export.setEnabled(False)
        self.count.setText("View cancelled")
        self.retry.show()
        self.message.setText("View cancelled. Reload or change filters to try again.")

    @Slot(int, object, object)
    def completed(self, key, result, error):
        callback, generation, lock, _ = self.jobs.pop(key)
        if not any(j[2] or j[1] is not None for j in self.jobs.values()):
            self.cancel_button.hide()
        if generation is not None and generation != self.generation:
            return
        if lock:
            self.busy = False
            self.enable_controls()
        if error is Cancelled:
            if not lock and generation is None:
                # The report dialog closed or switched to a different report.
                return
            if lock:
                if self.path:
                    self.gap.setValue(self.saved_gap)
                self.message.setText("Cancelled. No changes were saved.")
            else:
                self.message.setText("Cancelled.")
            if self.timeline.loading:
                self.cancelled_view()
            return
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
        self.review.setEnabled(bool(self.sources) and not self.busy)
        self.consolidate.setEnabled(bool(self.sources) and not self.busy)
        self.omit.setEnabled(not self.busy)
        self.playback.setEnabled(not self.busy)
        self.sidebar.setEnabled(bool(self.path) and not self.busy)
        self.show_all.setEnabled(bool(self.sources))
        self.filter_panel.setEnabled(bool(self.sources))
        self.retry.setEnabled(not self.busy)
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

    def reset_cache(self):
        size = sum(source["accepted"] for source in self.sources)
        self.cache = MapCache(self.path) if size > DETAIL_LIMIT else None

    def request_viewport(self):
        scene = self.map.scene
        if scene is None or self.timeline.loading or self.busy:
            return
        if self.viewport_job:
            self.viewport_job.cancel()
        bounds = self.map.viewport()

        def display_marks(marks):
            if self.map.scene is scene and bounds == self.map.viewport():
                self.map.marks = marks
                self.map.update()

        self.viewport_job = self.run(partial(scene.viewport, *bounds), display_marks)

    def inspect_rank(self, ranks, position=0):
        if self.busy or self.timeline.loading:
            return
        page, index = divmod(ranks[position], store.PAGE_SIZE)
        if page == self.index:
            self.inspect([self.map.rows[index]])
            if len(ranks) > 1:
                self.nearby = ranks, position
                self.position.setText(f"{position + 1} / {len(ranks)}")
                for widget in (self.prev, self.next, self.position):
                    widget.show()
        else:
            self.refresh(page, inspect_index=(ranks, position))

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
            return store.open_database(path)

        self.message.setText("Opening database…")
        self.run(work, partial(self.populate, path, restore=not create), lock=True)

    def populate(self, path, result, restore=False):
        self.path = path
        self.filename.setText(self.filename.fontMetrics().elidedText(path.name, Qt.ElideMiddle, 220))
        self.filename.setToolTip(str(path))
        self.sources, gap = result
        self.reset_cache()
        self.saved_gap = gap
        saved = self.saved_view() if restore else None
        self.restore_view = saved
        self.accuracy.setValue(saved["accuracy"] if saved else 0)
        self.gap.setValue(gap)
        panel = QWidget(objectName="panel")
        cards = QVBoxLayout(panel)
        cards.setContentsMargins(0, 0, 6, 0)
        cards.setSpacing(9)
        self.checks.clear()
        self.photo_source = None
        self.photo_key = "photos/" + sha256(str(path.resolve()).casefold().encode()).hexdigest()
        if self.settings is not None:
            self.photo_paths[self.photo_key] = (
                self.settings.value(self.photo_key + "/folder", ""),
                self.settings.value(self.photo_key + "/output", ""))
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
            check.setChecked(not saved or sid in saved["ids"])
            check.toggled.connect(self.changed)
            self.checks[sid] = check
            row.addWidget(check)
            title = label(s["name"], "source")
            title.setToolTip(s["name"])
            title.setText(title.fontMetrics().elidedText(s["name"], Qt.ElideMiddle, 145))
            row.addWidget(title, 1)
            row.addWidget(button("Details", partial(self.dialog, SourceDialog, s), "link"))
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
            if s["format"] == "photos":
                self.photo_source = s
                self.photo_controls(fields)
            cards.addWidget(card)
        if not self.photo_source:
            card = QFrame(objectName="card")
            fields = QVBoxLayout(card)
            fields.addWidget(label("Phone Photos", "source"))
            self.photo_controls(fields)
            cards.addWidget(card)
        cards.addStretch()
        self.scroll.setWidget(panel)
        self.enable_controls()
        if saved:
            self.ranges.clear()
            self.undo.setEnabled(False)
            self.start.setDateTime(utc(saved["start"]))
            self.end.setDateTime(utc(saved["end"]))
            self.refresh(saved["page"])
        else:
            self.reset_range()

    def photo_controls(self, fields):
        row = line(None)
        self.photo_settings = button("Settings…", self.configure_photos, "link")
        self.photo_update = button("Update", self.update_photos)
        row.addWidget(self.photo_settings)
        row.addStretch()
        row.addWidget(self.photo_update)
        fields.addLayout(row)
        self.photo_note = label("", "meta")
        self.photo_note.setWordWrap(True)
        fields.addWidget(self.photo_note)
        self.photo_status()

    def photo_status(self):
        folder, output = self.photo_paths.get(self.photo_key, ("", ""))
        self.photo_update.setEnabled(bool(folder and output))
        self.photo_update.setToolTip(f"{folder}\n{output}" if folder else "Choose a folder in Settings")
        self.photo_note.setText("Ready to scan for changes." if folder else "Choose a photo folder in Settings.")

    def configure_photos(self):
        self.playback.stop()
        default = ("", str(self.path.absolute().with_suffix(".photos.csv")))
        paths = self.photo_paths.get(self.photo_key)
        dialog = PhotoSettings(self, *(paths if paths and all(paths) else default))
        if dialog.exec():
            folder, output = dialog.paths()
            self.photo_paths[self.photo_key] = (folder, output)
            if self.settings is not None:
                self.settings.setValue(self.photo_key + "/folder", folder)
                self.settings.setValue(self.photo_key + "/output", output)
                self.settings.sync()
            self.photo_status()
        dialog.deleteLater()

    def update_photos(self):
        path, source = self.path, self.photo_source
        folder, output = self.photo_paths[self.photo_key]

        def work():
            scan = management.update_photos(path, folder, output, source)
            return scan, store.summary(path)

        def updated(result):
            scan, summary = result
            if summary[0] != self.sources:
                self.populate(path, summary)
            elif self.timeline.loading:
                self.refresh()
            else:
                self.message.setText("Photo scan complete. GPS observations unchanged.")
            self.photo_note.setText(
                f"{scan.checked:,} checked · {scan.read:,} read · {scan.count:,} fixes\n"
                f"{scan.no_gps:,} without GPS · {scan.no_time:,} without UTC · {scan.errors:,} errors")
            self.scroll.ensureWidgetVisible(self.photo_note)

        self.message.setText("Checking photos…")
        self.run(work, updated, lock=True)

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
        self.invalidate_view()
        self.playback.stop()
        self.playback.setEnabled(False)
        self.omit.setEnabled(False)
        self.timeline.set_interval(*self.filters()[1:3])
        self.total.setText("Coverage  ·  UTC")
        self.export.setEnabled(False)
        self.debounce.start()

    def refresh(self, index=0, *, playback=None, focus=None, inspect_index=None):
        self.retry.hide()
        self.message.setText("Loading map and timeline…")
        self.debounce.stop()
        self.playback.stop()
        self.playback.setEnabled(False)
        self.omit.setEnabled(False)
        self.invalidate_view()
        args = self.filters()
        self.index = max(0, index)
        self.timeline.set_interval(*args[1:3])
        self.export.setEnabled(False)
        self.count.setText("Loading…")
        if args[1] > args[2]:
            self.display(([], False, [], None))
            self.message.setText("The start must be at or before the end.")
            return
        self.run(partial(load_page, *args, self.index, self.accuracy.value(), self.cache),
                 partial(self.display, playback=playback, focus=focus, inspect_index=inspect_index),
                 generation=self.generation)

    def display(self, result, playback=None, focus=None, inspect_index=None):
        rows, more, buckets, scene = result
        if not rows and self.index and buckets:
            self.refresh()
            return
        self.timeline.populate(buckets)
        self.total.setText(f"Coverage  ·  {sum(b.count for b in buckets):,} points  ·  UTC")
        self.export.setEnabled(bool(self.sources) and not self.busy)
        self.back.setVisible(self.index > 0)
        self.forward.setVisible(more)
        self.playback.load(rows, self.index, more)
        self.playback.setEnabled(True)
        self.omit.setEnabled(True)
        fit = self.restore_view is None and inspect_index is None and not (playback and scene)
        self.map.set_rows(rows, fit=fit, scene=scene)
        if self.restore_view:
            self.map.zoom = self.restore_view["zoom"]
            self.map.move_center(QPointF(*self.restore_view["center"]))
            self.restore_view = None
        if scene:
            self.map.redraw.stop()
            self.request_viewport()
        if inspect_index is not None and rows:
            self.inspect_rank(*inspect_index)
        elif playback and rows:
            step, playing = playback
            self.playback.scrub(len(rows) - 1 if step < 0 and not playing else 0)
            if playing:
                self.playback.start()
        elif focus:
            for row in rows:
                if all(row[k] == focus[k] for k in management.POINT_KEY):
                    self.inspect([row])
                    break
        if scene:
            total = len(scene.x)
            pages = (total + store.PAGE_SIZE - 1) // store.PAGE_SIZE
            self.count.setText(f"{total:,} points  ·  Playback {self.index+1}/{pages}")
            self.message.setText(f"{scene.segment_count:,} segments  ·  {scene.conflict_count:,} conflicts"
                                 "  ·  Click a cluster to zoom or a point to inspect it. Playback uses pages.")
            return
        page = f"  ·  Page {self.index + 1}" if self.index or more else ""
        self.count.setText(f"{len(rows):,} points{page}")
        segments = len({r["segment_id"] for r in rows})
        conflicts = sum(row["conflict"] for row in rows)
        self.message.setText(f"{segments:,} segments  ·  {conflicts:,} conflicting points  ·  "
                             "Shift-drag to scrub this page. Drag a range or scroll to zoom. Right-click to reset."
                             if self.sources else "Import a location export or set up Phone Photos in Sources.")

    def import_data(self):
        names, _ = QFileDialog.getOpenFileNames(self, "Import location history", "",
                                               "Location exports (*.kml *.json *.csv)")
        if not names:
            return
        zone, ok = csv_zone(self, names)
        if not ok:
            return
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
        gap = self.gap.value()
        def applied(_):
            self.saved_gap = gap
            self.reset_cache()
            self.refresh()
        self.run(partial(store.set_gap, self.path, gap), applied, lock=True)

    def export_data(self):
        path, start, end, ids = self.filters()
        if start > end or not ids:
            QMessageBox.warning(self, "Export", "Choose a valid time range and at least one source.")
            return
        scope = f"Map selection  ·  {len(ids)} source" + ("s" if len(ids) != 1 else "")
        output, options = choose_track(self, start, end, scope)
        if output:
            self.message.setText("Exporting…")
            self.run(partial(store.export_track, path, output, start, end, ids, self.accuracy.value(), options),
                     lambda n: self.message.setText(f"Exported {n:,} points to {output}"), lock=True)

    def dialog(self, cls, *args):
        self.playback.stop()
        dialog = cls(self, *args)
        dialog.exec()
        dialog.deleteLater()

    def consolidation_dialog(self):
        from .consolidate import ConsolidateDialog
        _, start, end, ids = self.filters()
        if not ids or start > end:
            QMessageBox.warning(self, "Consolidate", "Choose sources and a valid UTC time range.")
            return
        self.dialog(ConsolidateDialog)

    def edit_source(self, source, replacement, zone):
        path = self.path

        def work():
            management.edit_source(path, source, replacement, zone)
            return store.summary(path)

        self.message.setText("Updating source and rebuilding segments…")
        self.run(work, partial(self.populate, path), lock=True)

    def exclude_selected(self):
        self.playback.stop()
        row = self.map.selected
        if row and confirm(self, "Exclude from track",
                           f"Exclude the position at {stamp(row['timestamp_ms'])} UTC and its "
                           "exact matches from the track and exports?\n\n"
                           "Original observations are retained. Restore it in Review → Excluded."):
            self.exclude(row, True)

    def exclude(self, row, excluded):
        self.message.setText("Updating exclusions…")
        def applied(_):
            self.reset_cache()
            self.refresh(self.index)

        self.run(partial(management.set_excluded, self.path, row, excluded),
                 applied, lock=True)

    def show_issue(self, row):
        if "last" in row:
            for sid, check in self.checks.items():
                check.setChecked(sid in (row["first_id"], row["second_id"]))
            self.accuracy.setValue(0)
            self.select_range(row["first"], row["last"])
            self.refresh()
        else:
            end = row["timestamp_ms"]
            self.select_range(row.get("first", end), end)
            self.refresh(focus=row)

    def play_point(self, row):
        self.inspect([row], playback=True)

    def play_page(self, step, playing):
        self.refresh(self.index + step, playback=(step, playing))

    def toggle_lines(self, enabled):
        self.gap_mode.setEnabled(enabled)
        self.map.lines = enabled
        self.map.update()

    def change_gap_mode(self, mode):
        self.map.gap_mode = mode
        self.map.update()

    def toggle_tiles(self, enabled):
        if enabled and QMessageBox.question(self, "Online street map",
                "Tile requests reveal the viewed area and your IP address to OpenStreetMap. "
                "Location records stay local. Enable online tiles?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            self.online.setChecked(False)
            return
        self.map.set_online(enabled)

    def inspect(self, hits, playback=False):
        self.nearby = None
        if not playback:
            self.playback.stop()
        self.omit.setVisible(bool(hits))
        self.hits, self.hit_index = hits, 0
        self.timeline.marker = None
        self.timeline.update()
        for widget in (self.prev, self.next, self.position):
            widget.setVisible(len(hits) > 1)
        if hits:
            self.step(0)
        else:
            self.playback.sync(-1)
            self.detail.setText("Click a point to inspect it.\nDrag to pan  ·  Scroll to zoom")

    def step(self, delta):
        if self.nearby:
            ranks, position = self.nearby
            self.inspect_rank(ranks, (position + delta) % len(ranks))
            return
        self.hit_index = (self.hit_index + delta) % len(self.hits)
        row = self.hits[self.hit_index]
        self.timeline.marker = row["timestamp_ms"]
        self.timeline.update()
        self.playback.sync(row["page_index"])
        self.map.highlight(row)
        self.position.setText(f"{self.hit_index + 1} / {len(self.hits)}")
        contributors = set(json.loads(row["source_ids"]))
        names = ", ".join(s["name"] for s in self.sources if s["id"] in contributors)
        accuracy = "unknown" if row["accuracy_m"] is None else f"{row['accuracy_m']:g} m"
        conflict = "  ·  Conflicting position" if row["conflict"] else ""
        self.detail.setText(f"{stamp(row['timestamp_ms'])} UTC  ·  {names}{conflict}\n"
                            f"{row['latitude']:.7f}, {row['longitude']:.7f}  ·  Accuracy {accuracy}"
                            f"  ·  Segment {row['segment_id']}")

    def saved_view(self):
        if self.settings is None or not self.sources:
            return None
        try:
            view = json.loads(self.settings.value("view", "{}"))
            if (view.get("path") == str(self.path.resolve()) and
                    view.get("sources") == self.source_keys() and
                    view["start"] <= view["end"]):
                return view
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
        return None

    def source_keys(self):
        return [[s["id"], s["sha256"], s["zone"]] for s in self.sources]

    def save_preferences(self):
        if self.settings is None:
            return
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("lines", self.lines.isChecked())
        self.settings.setValue("gap_mode", self.gap_mode.currentText())
        self.settings.setValue("period", self.period.currentText())
        self.settings.setValue("rate", self.playback.speed.currentIndex())
        if self.path and self.sources and self.export.isEnabled():
            path, start, end, ids = self.filters()
            center = self.map.center
            view = dict(path=str(path.resolve()), sources=self.source_keys(),
                        zoom=self.map.zoom, center=[center.x(), center.y()], ids=ids,
                        accuracy=self.accuracy.value(), start=start, end=end, page=self.index)
            self.settings.setValue("view", json.dumps(view))
        self.settings.sync()

    def closeEvent(self, event):
        if self.busy:
            self.message.setText("Press Esc to cancel the operation before closing.")
            event.ignore()
        else:
            self.playback.stop()
            self.save_preferences()
            self.debounce.stop()
            for _, _, _, operation in self.jobs.values():
                operation.cancel()
            self.pool.clear()
            self.pool.waitForDone()
            event.accept()
