"""Worker-backed source details and quality review dialogs."""
from functools import partial
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog,
                               QHBoxLayout, QHeaderView, QLabel,
                               QMessageBox, QPushButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from beenthere import APP_NAME, management
from .timeline import format_utc
from .timezone import ZoneDialog


def csv_zone(parent, names):
    if not any(Path(name).suffix.lower() == ".csv" for name in names):
        return None, True
    dialog = ZoneDialog(parent)
    ok = dialog.exec() == QDialog.Accepted
    zone = dialog.zone if ok else None
    dialog.deleteLater()
    return zone, ok


def confirm(parent, title, text):
    box = QMessageBox(QMessageBox.Question, title, "", QMessageBox.Yes | QMessageBox.No, parent)
    box.setTextFormat(Qt.PlainText)
    box.setText(text)
    box.setDefaultButton(QMessageBox.No)
    return box.exec() == QMessageBox.Yes


class ReportDialog(QDialog):
    def __init__(self, window, title):
        super().__init__(window)
        self.window = window
        self.setWindowTitle(title)
        self.resize(820, 490)
        self.page = self.request = 0
        self.operation = None
        self.entries = []
        layout = QVBoxLayout(self)
        self.tools = QHBoxLayout()
        layout.addLayout(self.tools)
        self.note = QLabel()
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        self.note.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.note)
        self.table = QTableWidget()
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table, 1)
        self.footer = QHBoxLayout()
        layout.addLayout(self.footer)
        self.previous = QPushButton("‹ Previous")
        self.next = QPushButton("Next ›")
        self.previous.clicked.connect(lambda: self.load(self.page - 1))
        self.next.clicked.connect(lambda: self.load(self.page + 1))
        self.footer.addWidget(self.previous)
        self.footer.addWidget(self.next)
        self.footer.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        self.footer.addWidget(close)

    def fetch(self, page, work):
        self.page = page
        self.request += 1
        request = self.request
        self.previous.setEnabled(False)
        self.next.setEnabled(False)
        self.table.setRowCount(0)
        self.entries = []
        self.note.setText("Loading…")

        def received(result):
            if request == self.request:
                self.show_result(result)

        if self.operation:
            self.operation.cancel()
        self.operation = self.window.run(work, received)

    def done(self, result):
        self.request += 1
        if self.operation:
            self.operation.cancel()
        super().done(result)

    def fill(self, entries, more, headers, cells):
        self.entries = entries
        self.previous.setEnabled(self.page > 0)
        self.next.setEnabled(more)
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setRowCount(len(entries))
        self.table.setVerticalHeaderLabels([str(self.page * management.REPORT_SIZE + i + 1)
                                            for i in range(len(entries))])
        for i, row in enumerate(entries):
            for j, value in enumerate(cells(row)):
                item = QTableWidgetItem(str(value))
                item.setToolTip("<pre>" + escape(str(value)) + "</pre>")
                self.table.setItem(i, j, item)
        if entries:
            self.table.selectRow(0)


class SourceDialog(ReportDialog):
    def __init__(self, window, source):
        super().__init__(window, "Source details")
        self.source = source
        title = QLabel(objectName="heading")
        title.setTextFormat(Qt.PlainText)
        title.setText(source["name"])
        self.tools.addWidget(title)
        self.tools.addStretch()
        replace = QPushButton("Replace…")
        replace.setVisible(source["format"] != "photos")
        remove = QPushButton("Remove…")
        self.tools.addWidget(replace)
        self.tools.addWidget(remove)
        replace.clicked.connect(lambda: self.edit(True))
        remove.clicked.connect(lambda: self.edit(False))
        self.load()

    def load(self, page=0):
        self.fetch(page, partial(management.source_details, self.window.path, self.source["id"], page))

    def show_result(self, result):
        source, stats, rows = result
        accuracy = (f"{stats['best']:g}–{stats['worst']:g} m" if stats["known"] else "unknown")
        last = f"{source['rejected']:,} rejected records"
        if source["rejected"] and not rows:
            last += " · Only totals were saved. Replace this legacy import to see individual records."
        self.note.setText(
            f"{format_utc(source['first_ms'])} – {format_utc(source['last_ms'])} UTC\n"
            f"{source['format'].upper()} importer v{source['importer_version']}  ·  {source['zone']}  ·  "
            f"{stats['tracks']} input tracks  ·  {stats['devices']} identified devices\n"
            f"{source['accepted']:,} accepted  ·  {source['duplicates']:,} duplicates  ·  "
            f"Reported accuracy {accuracy}  ·  {source['accepted'] - stats['known']:,} unknown\n"
            f"SHA-256  {source['sha256']}\nWarnings  {source['warnings'] or 'None'}\n\n{last}")
        self.fill(rows, source["rejected"] > (self.page + 1) * management.REPORT_SIZE and bool(rows),
                  ["Input record", "Reason", "Rejected fields"],
                  lambda r: (r["ordinal"], r["reason"], r["raw"]))
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)

    def edit(self, replace):
        name = zone = None
        if replace:
            name, _ = QFileDialog.getOpenFileName(self, "Corrected export", "",
                                                  "Location exports (*.kml *.json *.csv)")
            if not name:
                return
            zone, ok = csv_zone(self, [name])
            if not ok:
                return
        action = f"Replace with {Path(name).name}" if replace else "Remove from database"
        if confirm(self, action, f"{action}?\n\n{self.source['name']}\n"
                   f"This removes its {self.source['accepted']:,} observations and rejected records. "
                   "Other sources and original files are untouched. This cannot be undone."):
            self.accept()
            self.window.edit_source(self.source, name, zone)


class ReviewDialog(ReportDialog):
    def __init__(self, window):
        super().__init__(window, f"Review observations in {APP_NAME}")
        self.kind = QComboBox()
        self.kind.addItems(["Jumps", "Conflicts", "Overlaps", "Excluded"])
        self.tools.addWidget(self.kind)
        self.threshold = QSpinBox(minimum=1, maximum=100000, value=250)
        self.threshold.setSuffix(" km/h")
        self.threshold.setPrefix("Above ")
        self.tools.addWidget(self.threshold)
        self.tools.addStretch()
        self.action = QPushButton()
        self.footer.insertWidget(3, self.action)
        self.action.clicked.connect(self.choose)
        self.table.cellDoubleClicked.connect(lambda *_: self.choose())
        self.kind.currentIndexChanged.connect(lambda: self.load())
        self.threshold.editingFinished.connect(self.refresh_speed)
        self.load()

    def refresh_speed(self):
        if self.kind.currentText() == "Jumps" and self.speed != self.threshold.value():
            self.load()

    def load(self, page=0):
        kind = self.kind.currentText()
        self.threshold.setVisible(kind == "Jumps")
        self.action.setText("Restore point" if kind == "Excluded" else "Show on map")
        self.action.setEnabled(False)
        self.speed = self.threshold.value()
        self.fetch(page, partial(management.report, *self.window.filters(),
                                 self.window.accuracy.value(), kind, self.speed, page))

    def show_result(self, result):
        rows, more = result
        kind = self.kind.currentText()
        if kind == "Overlaps":
            note = "All sources with overlapping UTC date ranges. They may have different sampling times."
            headers = ["From UTC", "Until UTC", "Source A", "Source B"]
            def cells(r):
                return format_utc(r["first"]), format_utc(r["last"]), r["first_name"], r["second_name"]
        else:
            note = {"Excluded": "All manually excluded points. Restore a point to include its exact matches again.",
                    "Jumps": "Estimated speed between consecutive fixes in one segment. Current filters apply.",
                    "Conflicts": "Simultaneous positions that disagree. Current filters apply."}[kind]
            headers = ["Time UTC", "Latitude", "Longitude"]
            if kind != "Excluded":
                headers.append("Source")
            if kind == "Jumps":
                headers.append("Speed")
            def cells(r):
                fields = [format_utc(r["timestamp_ms"]), f"{r['latitude']:.7f}", f"{r['longitude']:.7f}"]
                if "source_name" in r:
                    fields.append(r["source_name"])
                if "speed" in r:
                    fields.append(f"{r['speed']:,.1f} km/h")
                return fields
        self.note.setText(note + ("" if rows else "\nNo matching records."))
        self.fill(rows, more, headers, cells)
        self.action.setEnabled(bool(rows))

    def choose(self):
        index = self.table.currentRow()
        if index < 0:
            return
        row = self.entries[index]
        self.accept()
        if self.kind.currentText() == "Excluded":
            self.window.exclude(row, False)
        else:
            self.window.show_issue(row)
