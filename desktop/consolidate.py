"""Offline workspace for comparing priority rules before exporting a derived track."""
from functools import partial
from hashlib import sha256
import json

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog,
                               QFormLayout, QHBoxLayout, QHeaderView, QLabel, QListWidget,
                               QListWidgetItem, QPushButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from beenthere.consolidation import Rules, consolidate
from beenthere.exports import Options
from beenthere.index import HistoryIndex
from beenthere.operation import Cancelled, checkpoint
from beenthere.resample import export, output_count
from .basemap import project
from .export import choose_track, destination
from .map import Map, color
from .overview import DETAIL_LIMIT, Projection, Scene
from .review import confirm
from .timeline import format_utc

PAGE = 100


def text(value="", style=""):
    widget = QLabel(value, objectName=style)
    widget.setTextFormat(Qt.PlainText)
    return widget


def number(low, high, value, suffix):
    field = QSpinBox(minimum=low, maximum=high, value=value)
    field.setSuffix(suffix)
    field.setKeyboardTracking(False)
    return field


def action(caption, callback, style=""):
    widget = QPushButton(caption, objectName=style)
    widget.clicked.connect(lambda: callback())
    return widget


def prepare(index, path, start, end, accuracy, rules):
    if index is None:
        index = HistoryIndex(path)
    result = consolidate(index, start, end, accuracy, rules)
    projection = Projection(result.selection)
    groups = {"All activities": result.activities, "Trips": [], "Stops": [], "Clusters": [], "Points": [],
              "Overlaps": range(len(result.skipped))}
    for i, activity in enumerate(result.activities):
        if i % 10000 == 0:
            checkpoint()
        groups[activity.kind + "s"].append(activity)
    full = Scene(projection, 0, len(result.selection.rows)) if len(result.selection.rows) > DETAIL_LIMIT else None
    return result, projection, groups, full


class ConsolidateDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Consolidate history")
        self.resize(1240, 810)
        self.path, self.start, self.end, ids = window.filters()
        self.accuracy = window.accuracy.value()
        self.sources = {s["id"]: s for s in window.sources if s["id"] in ids}
        self.index = window.cache.index if window.cache else None
        self.job = self.operation = self.map_job = None
        self.closed = False
        self.result = self.projection = None
        self.page = self.offset = 0
        self.interval = None
        window.results.progress.connect(self.progress)
        window.results.done.connect(self.finished_job)
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        top = QHBoxLayout()
        top.addWidget(text("Consolidate history", "heading"))
        top.addStretch()
        accuracy = f"≤ {self.accuracy:,} m or unknown" if self.accuracy else "Any accuracy"
        top.addWidget(text(f"{format_utc(self.start, 'yyyy-MM-dd HH:mm')} – "
                           f"{format_utc(self.end, 'yyyy-MM-dd HH:mm')} UTC  ·  {accuracy}"))
        root.addLayout(top)
        body = QHBoxLayout()
        root.addLayout(body, 1)
        self.build_settings(body)
        self.build_preview(body)
        status = QHBoxLayout()
        self.message = text("Preview only. Original observations and the saved trail remain unchanged.")
        self.message.setWordWrap(True)
        status.addWidget(self.message, 1)
        self.close_button = action("Close", self.reject)
        status.addWidget(self.close_button)
        root.addLayout(status)
        self.preview()

    def build_settings(self, body):
        self.panel = QWidget()
        self.panel.setFixedWidth(318)
        layout = QVBoxLayout(self.panel)
        layout.setContentsMargins(0, 0, 8, 0)
        body.addWidget(self.panel)
        priority = QHBoxLayout()
        priority.addWidget(text("Source priority", "heading"), 1)
        priority.addWidget(action("↑", lambda: self.move_source(-1)))
        priority.addWidget(action("↓", lambda: self.move_source(1)))
        layout.addLayout(priority)
        layout.addWidget(text("Highest first  ·  Drag to reorder", "meta"))
        self.order = QListWidget()
        self.order.setDragDropMode(QAbstractItemView.InternalMove)
        self.order.setMinimumHeight(90)
        layout.addWidget(self.order, 1)
        self.load_order()
        self.order.model().rowsMoved.connect(self.dirty)
        criteria = QFormLayout()
        self.tolerance = number(0, 86400, 30, " s")
        self.tolerance.setToolTip("Lower-priority fixes within this time of a retained fix are set aside.")
        gap = self.window.saved_gap
        self.gap = number(1, gap, min(gap, 30), " min")
        self.gap.setToolTip(f"Cannot exceed the database drawing limit of {gap} min.")
        self.radius = number(1, 100000, 100, " m")
        self.dwell = number(1, 1440, 10, " min")
        for caption, field in [("Match within", self.tolerance), ("Max gap", self.gap),
                               ("Stop radius", self.radius), ("Min stop", self.dwell)]:
            criteria.addRow(caption, field)
            field.valueChanged.connect(self.dirty)
        layout.addLayout(criteria)
        self.build = action("Build preview", self.preview, "primary")
        layout.addWidget(self.build)
        layout.addSpacing(8)
        layout.addWidget(text("Export preview", "heading"))
        self.output = QWidget()
        form = QFormLayout(self.output)
        form.setContentsMargins(0, 0, 0, 0)
        self.kind = QComboBox()
        self.kind.addItems(["Trail", "Activities", "Overlaps"])
        self.step = number(0, 86400, 0, " s")
        self.step.setSpecialValueText("Original fixes")
        self.bridge = number(1, 86400, 300, " s")
        self.bridge.setToolTip("Never interpolate across a longer interval or a segment boundary.")
        form.addRow("Content", self.kind)
        form.addRow("Sample every", self.step)
        form.addRow("Max interpolation", self.bridge)
        self.kind.currentIndexChanged.connect(self.export_mode)
        self.step.valueChanged.connect(self.export_mode)
        self.hint = text("", "meta")
        self.hint.setWordWrap(True)
        form.addRow(self.hint)
        form.addRow(action("Export…", self.choose_output))
        self.export_mode()
        layout.addWidget(self.output)

    def build_preview(self, body):
        self.panel_right = QWidget()
        layout = QVBoxLayout(self.panel_right)
        layout.setContentsMargins(0, 0, 0, 0)
        body.addWidget(self.panel_right, 1)
        self.stats = text("", "count")
        layout.addWidget(self.stats)
        self.map = Map()
        self.map.world = self.window.map.world
        self.map.lines = self.window.map.lines
        self.map.viewport_changed.connect(self.viewport)
        self.map.rank_selected.connect(self.inspect_rank)
        self.map.inspected.connect(self.inspect)
        layout.addWidget(self.map, 3)
        self.info = text("Click a point to inspect it.")
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        row = QHBoxLayout()
        self.category = QComboBox()
        self.category.addItems(["All activities", "Trips", "Stops", "Clusters", "Points", "Overlaps"])
        self.category.currentIndexChanged.connect(self.change_category)
        row.addWidget(self.category)
        self.prev = action("‹", lambda: self.fill(self.page - 1))
        self.next = action("›", lambda: self.fill(self.page + 1))
        self.pager = text()
        row.addWidget(self.prev)
        row.addWidget(self.pager)
        row.addWidget(self.next)
        row.addStretch()
        row.addWidget(action("Full preview", self.overview))
        self.open_range = action("View original interval", self.open_original)
        row.addWidget(self.open_range)
        layout.addLayout(row)
        self.table = QTableWidget()
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.currentCellChanged.connect(self.show_row)
        layout.addWidget(self.table, 2)

    def load_order(self):
        fingerprints = "".join(sorted(s["sha256"] for s in self.sources.values()))
        self.order_key = "priority/" + sha256(fingerprints.encode("ascii")).hexdigest()
        priority = []
        if self.window.settings is not None:
            try:
                saved = json.loads(self.window.settings.value(self.order_key, "[]"))
                if isinstance(saved, list):
                    priority = saved
            except (TypeError, ValueError):
                pass
        for sid, source in sorted(self.sources.items(), key=lambda pair:
                priority.index(pair[1]["sha256"]) if pair[1]["sha256"] in priority else len(priority)):
            item = QListWidgetItem(source["name"], self.order)
            item.setData(Qt.UserRole, sid)
            item.setForeground(QColor(color(sid)))
            item.setToolTip(source["name"])
        self.order.setCurrentRow(0)

    def priority(self):
        return tuple(self.order.item(i).data(Qt.UserRole) for i in range(self.order.count()))

    def move_source(self, step):
        i = self.order.currentRow()
        if 0 <= i + step < self.order.count():
            self.order.insertItem(i + step, self.order.takeItem(i))
            self.order.setCurrentRow(i + step)
            self.dirty()

    def dirty(self):
        self.output.setEnabled(False)
        self.panel_right.setEnabled(False)
        self.message.setText("Settings changed. Build the preview again to update the results.")

    def work(self, fn, callback, message):
        self.panel.setEnabled(False)
        self.panel_right.setEnabled(False)
        self.close_button.setText("Cancel  ·  Esc")
        self.message.setText(message)
        self.operation = self.window.run(fn, callback)
        self.job = self.window.serial

    def progress(self, key, message):
        if self.job == key and not self.operation.cancelled.is_set():
            self.message.setText(message)

    def finished_job(self, key, result, error):
        if self.job != key:
            return
        self.job = self.operation = None
        self.close_button.setText("Close")
        self.panel.setEnabled(True)
        self.panel_right.setEnabled(self.result is not None)
        if error is not None:
            self.message.setText("Cancelled." if error is Cancelled else str(error))

    def reject(self):
        if self.operation:
            if self.operation.cancel():
                self.message.setText("Cancelling…")
            return
        super().reject()

    def done(self, code):
        self.closed = True
        self.map.redraw.stop()
        if self.map_job:
            self.map_job.cancel()
        super().done(code)

    def preview(self):
        rules = Rules(self.priority(), self.tolerance.value(), self.gap.value(),
                      self.radius.value(), self.dwell.value())
        self.result = None
        self.output.setEnabled(False)
        self.work(partial(prepare, self.index, self.path, self.start, self.end, self.accuracy, rules),
                  self.loaded, "Building preview…")

    def loaded(self, data):
        self.result, self.projection, self.groups, self.full = data
        self.index = self.result.selection.index
        r = self.result
        kept = len(r.selection.rows)
        self.stats.setText(f"{r.candidates:,} eligible  ·  {kept:,} kept  ·  "
                           f"{len(r.skipped):,} overlaps  ·  {r.duplicates:,} repeats")
        self.message.setText(f"{len(self.groups['Trips']):,} trips  ·  {len(self.groups['Stops']):,} stops"
                             f"  ·  {len(self.groups['Clusters']):,} clusters"
                             f"  ·  {len(self.groups['Points']):,} isolated points  ·  "
                             "Preview only. No database changes.")
        self.output.setEnabled(bool(kept))
        if self.window.settings is not None:
            self.window.settings.setValue(self.order_key, json.dumps(
                [self.sources[sid]["sha256"] for sid in self.priority()]))
        for i, sid in enumerate(self.priority()):
            source = self.sources[sid]
            self.order.item(i).setText(f"{self.result.kept_by_source.get(sid, 0):,}   {source['name']}")
        self.fill(0)
        self.overview()

    def change_category(self):
        if self.result:
            self.fill(0)
            self.overview()

    def fill(self, page):
        category = self.category.currentText()
        items = self.groups[category]
        self.page = page
        self.items = items[page * PAGE:(page + 1) * PAGE]
        self.prev.setEnabled(page > 0)
        self.next.setEnabled((page+1)*PAGE < len(items))
        self.pager.setText(f"{page+1} / {max(1, (len(items)+PAGE-1)//PAGE)}  ·  {len(items):,}")
        self.table.setRowCount(0)
        self.table.setColumnCount(5)
        if category == "Overlaps":
            headers = ["Preferred UTC", "Kept", "Set aside", "Time apart", "Distance"]
        else:
            headers = ["Type", "Start UTC", "Duration", "Fixes", "Path length"]
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setRowCount(len(self.items))
        self.table.setVerticalHeaderLabels([str(page*PAGE+i+1) for i in range(len(self.items))])
        for i, item in enumerate(self.items):
            for j, value in enumerate(self.values(item)):
                self.table.setItem(i, j, QTableWidgetItem(value))

    def values(self, item):
        r = self.result
        if isinstance(item, int):
            a, b = r.winners[item], r.skipped[item]
            data = self.index.data
            delta = abs(data["time"][a]-data["time"][b])/1000
            return (format_utc(int(data["time"][a])), self.sources[data["source"][a]]["name"],
                    self.sources[data["source"][b]]["name"], f"{delta:g} s",
                    f"{r.separation_m[item]:,.1f} m")
        times = r.selection.times
        start = int(times[item.first])
        duration = (int(times[item.last]) - start) // 1000
        return (item.kind, format_utc(start, "yyyy-MM-dd HH:mm:ss"),
                f"{duration//3600}:{duration//60%60:02}:{duration%60:02}",
                f"{item.last-item.first+1:,}", f"{item.distance_m/1000:,.2f} km")

    def show_row(self, row, *_):
        if row < 0 or not self.result:
            return
        item = self.items[row]
        if isinstance(item, int):
            data = self.index.data
            pair = []
            for key, i in [("Kept", self.result.winners[item]), ("Set aside", self.result.skipped[item])]:
                pair.append(dict(xy=project(data["lat"][i], data["lon"][i]), source_id=int(data["source"][i]),
                                 segment_id=key, conflict=False, timestamp_ms=int(data["time"][i]), role=key))
            # These are competing observations, not successive track points.
            self.map.gap_mode = "Break"
            self.map.set_rows(pair)
            self.info.setText(f"Kept {format_utc(pair[0]['timestamp_ms'])}  ·  "
                              f"Set aside {format_utc(pair[1]['timestamp_ms'])} UTC")
            self.interval = sorted(p["timestamp_ms"] for p in pair)
        else:
            self.focus(item.first, item.last + 1)
            times = self.result.selection.times
            self.interval = int(times[item.first]), int(times[item.last])
        self.open_range.setEnabled(True)

    def overview(self):
        self.table.setCurrentCell(-1, -1)
        self.interval = None
        self.open_range.setEnabled(False)
        self.focus(0, len(self.result.selection.rows), self.full)

    def focus(self, first, last, scene=None):
        self.offset = first
        self.map.gap_mode = self.window.map.gap_mode
        self.info.setText("Recorded positions  ·  Select a row below to focus the map.")
        if last - first > DETAIL_LIMIT:
            if scene is None:
                scene = Scene(self.projection, first, last)
            self.map.set_rows([], scene=scene)
        else:
            self.map.set_rows([self.point(i) for i in range(first, last)])

    def point(self, i):
        p = self.projection
        s = p.selection
        return dict(xy=(float(p.x[i]), float(p.y[i])), timestamp_ms=int(s.times[i]),
                    source_id=int(p.source[i]), segment_id=int(s.segments[i]), conflict=bool(s.conflicts[i]))

    def viewport(self):
        scene = self.map.scene
        if not scene:
            return
        bounds = self.map.viewport()
        if self.map_job:
            self.map_job.cancel()

        def apply(marks):
            if not self.closed and self.map.scene is scene and bounds == self.map.viewport():
                self.map.marks = marks
                self.map.update()

        self.map_job = self.window.run(partial(scene.viewport, *bounds), apply)

    def inspect_rank(self, ranks):
        self.inspect([self.point(self.offset + ranks[0])])

    def inspect(self, hits):
        if hits:
            point = hits[0]
            self.map.highlight(point)
            name = self.sources[point["source_id"]]["name"]
            self.info.setText(f"{point.get('role', 'Recorded')}  ·  {format_utc(point['timestamp_ms'])} UTC"
                              f"  ·  {name}" + ("  ·  Conflict" if point["conflict"] else ""))

    def open_original(self):
        if self.interval:
            self.accept()
            self.window.select_range(*self.interval)

    def export_mode(self):
        track = self.kind.currentText() == "Trail"
        self.step.setEnabled(track)
        self.bridge.setEnabled(track and self.step.value() > 0)
        if track:
            self.hint.setText("Estimated positions are labeled. Endpoints are retained."
                              if self.step.value() else "Trail CSV, timed XYZ, OBJ or GeoJSON.")
        else:
            self.hint.setText("CSV report for the full preview interval.")

    def choose_output(self):
        kind, step, bridge = self.kind.currentText(), self.step.value(), self.bridge.value()
        if kind == "Trail":
            sampling = f"Every {step} s" if step else "Original fixes"
            name, options = choose_track(self, self.start, self.end, f"Consolidated trail  ·  {sampling}")
        else:
            name, options = destination(self, "csv"), Options()
        if not name:
            return

        def write_csv(count=None):
            if count is not None and not confirm(
                    self, "Resampled trail", f"Export {count:,} points including labeled estimates? "
                    "This leaves the original trail unchanged."):
                self.message.setText("Export cancelled.")
                return
            unit = "points" if kind == "Trail" else "rows"
            export_kind = "Track" if kind == "Trail" else kind
            self.work(partial(export, self.result, name, export_kind, step, bridge, options),
                      lambda n: self.message.setText(f"Exported {n:,} {unit} to {name}"), "Exporting…")

        if kind == "Trail" and step:
            self.work(partial(output_count, self.result.selection, step, bridge), write_csv, "Counting rows…")
        else:
            write_csv()
