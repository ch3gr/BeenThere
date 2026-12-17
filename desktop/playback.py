"""Discrete playback. Every marker corresponds to an imported observation."""
from bisect import bisect_left

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QSlider, QWidget


class Playback(QWidget):
    seek = Signal(object)
    turn_page = Signal(int, bool)

    def __init__(self):
        super().__init__(objectName="tools")
        self.rows = []
        self.index = -1
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.advance(1))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 5, 16, 6)
        self.play = QPushButton("Play", objectName="primary")
        self.play.setFixedWidth(74)
        self.play.clicked.connect(self.toggle)
        layout.addWidget(self.play)
        self.prev = QPushButton("‹")
        self.prev.setToolTip("Previous observation")
        self.prev.clicked.connect(lambda: self.manual(-1))
        layout.addWidget(self.prev)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setAccessibleName("Scrub observations on this page")
        self.slider.setToolTip("Drag to inspect recorded observations in chronological order")
        self.slider.sliderPressed.connect(self.stop)
        self.slider.valueChanged.connect(self.scrub)
        self.slider.sliderReleased.connect(lambda: self.scrub(self.slider.value()))
        layout.addWidget(self.slider, 1)
        self.next = QPushButton("›")
        self.next.setToolTip("Next observation")
        self.next.clicked.connect(lambda: self.manual(1))
        layout.addWidget(self.next)
        self.counter = QLabel()
        layout.addWidget(self.counter)
        self.speed = QComboBox()
        for rate in (1, 2, 5, 10, 20):
            self.speed.addItem(f"{rate} pts/s", rate)
        self.speed.setCurrentIndex(1)
        self.speed.currentIndexChanged.connect(self.update_rate)
        self.update_rate()
        layout.addWidget(self.speed)
        self.hide()

    def update_rate(self):
        self.timer.setInterval(round(1000 / self.speed.currentData()))

    def load(self, rows, page, more):
        self.stop()
        self.rows, self.page, self.more = rows, page, more
        self.setVisible(bool(rows))
        self.index = -1
        with QSignalBlocker(self.slider):
            self.slider.setRange(0, max(0, len(rows) - 1))
            self.slider.setValue(0)
        self.counter.setText(f"– / {len(rows):,}")
        self.play.setEnabled(len(rows) > 1 or more or page > 0)

    def sync(self, index):
        self.index = index
        with QSignalBlocker(self.slider):
            self.slider.setValue(max(0, index))
        pos = f"{index+1:,}" if index >= 0 else "–"
        self.counter.setText(f"{pos} / {len(self.rows):,}")

    def scrub(self, index):
        if 0 <= index < len(self.rows) and index != self.index:
            self.sync(index)
            self.seek.emit(self.rows[index])

    def scrub_time(self, stamp):
        if not self.rows or not self.isEnabled():
            return
        self.stop()
        i = bisect_left(self.rows, stamp, key=lambda row: row["timestamp_ms"])
        if i and (i == len(self.rows) or
                  stamp - self.rows[i-1]["timestamp_ms"] <= self.rows[i]["timestamp_ms"] - stamp):
            i -= 1
        self.scrub(i)

    def manual(self, step):
        self.stop()
        self.advance(step)

    def advance(self, step):
        target = self.index + step if self.index >= 0 else (0 if step > 0 else len(self.rows) - 1)
        if 0 <= target < len(self.rows):
            self.scrub(target)
        elif (step > 0 and self.more) or (step < 0 and self.page):
            playing = self.timer.isActive()
            self.stop()
            self.turn_page.emit(step, playing)
        else:
            self.stop()

    def toggle(self):
        if self.timer.isActive():
            self.stop()
        else:
            if self.index == len(self.rows) - 1 and not self.more and self.page:
                self.turn_page.emit(-self.page, True)
                return
            if self.index < 0 or (self.index == len(self.rows) - 1 and not self.more):
                self.scrub(0)
            self.start()

    def start(self):
        self.play.setText("Pause")
        self.timer.start()

    def stop(self):
        self.timer.stop()
        self.play.setText("Play")
