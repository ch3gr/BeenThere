"""Interactive UTC coverage strip. The window owns the actual date filter."""
from math import log1p

from PySide6.QtCore import QDateTime, QPointF, QRectF, Qt, QTimeZone, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QToolTip, QWidget

from location_history.coverage import BUCKETS, DAY_MS
from .map import color


def format_utc(t, pattern="dd MMM yyyy  HH:mm:ss.zzz"):
    return QDateTime.fromMSecsSinceEpoch(t, QTimeZone.utc()).toString(pattern)


class Timeline(QWidget):
    # Python objects keep 64-bit Unix milliseconds intact across Qt signals.
    selected = Signal(object, object)
    scrubbed = Signal(object)
    reset = Signal()

    def __init__(self):
        super().__init__()
        self.setFixedHeight(86)
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.setAccessibleName("UTC coverage timeline")
        self.start = self.end = 0
        self.buckets = []
        self.anchor = self.hover = self.marker = None
        self.loading = False
        self.scrubbing = False

    def set_interval(self, start, end):
        self.start, self.end = start, end
        self.buckets = []
        self.loading = True
        self.marker = self.anchor = self.hover = None
        self.update()

    def populate(self, buckets):
        self.buckets = buckets
        self.loading = False
        self.update()

    @property
    def span(self):
        return max(1, self.end - self.start + 1)

    @property
    def extent(self):
        return max(1, self.width() - 32)

    def time_at(self, x):
        fraction = min(1, max(0, (x - 16) / self.extent))
        return self.start + round(fraction * (self.span - 1))

    def x_at(self, t):
        if self.span == 1:
            return self.width() / 2
        return 16 + (t - self.start) * self.extent / (self.span - 1)

    def bar_x(self, bucket):
        return 16 + (bucket.index + .5) * self.extent / min(BUCKETS, self.span)

    def nearest(self, x):
        nearest = min(self.buckets, key=lambda b: abs(self.bar_x(b) - x), default=None)
        if nearest and abs(self.bar_x(nearest) - x) <= max(5, self.extent / (2 * min(BUCKETS, self.span))):
            return nearest

    def dragged_interval(self, a, b):
        # Include the full pixels touched at both ends, even at odd widths.
        return self.time_at(min(a, b) - .5), self.time_at(max(a, b) + .5)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            self.paint_chart(p)
        finally:
            p.end()

    def paint_chart(self, p):
        p.fillRect(self.rect(), QColor("#ffffff"))
        p.fillRect(16, 5, self.extent, 52, QColor("#eef4f7"))
        if self.end < self.start:
            return
        font = p.font()
        font.setPointSize(9)
        p.setFont(font)
        ticks = max(2, self.extent // 155)
        if self.span > 730 * DAY_MS:
            pattern = "MMM yyyy"
        elif self.span >= 14 * DAY_MS:
            pattern = "dd MMM yyyy"
        elif self.span >= 600_000:
            pattern = "dd MMM  HH:mm"
        elif self.span >= 10_000:
            pattern = "HH:mm:ss"
        else:
            pattern = "HH:mm:ss.zzz"
        for i in range(ticks + 1):
            if self.span == 1 and i:
                break
            x = 16 + self.extent * i / ticks
            p.setPen(QColor("#d3e1e9"))
            p.drawLine(QPointF(x, 5), QPointF(x, 57))
            label = format_utc(self.time_at(x), pattern)
            width = p.fontMetrics().horizontalAdvance(label)
            p.setPen(QColor("#526c7c"))
            p.drawText(QPointF(min(max(16, x - width / 2), 16 + self.extent - width), 75), label)

        if not self.buckets:
            p.setPen(QColor("#526c7c"))
            p.drawText(QRectF(16, 5, self.extent, 52), Qt.AlignCenter,
                       "Loading…" if self.loading else "No points in this interval")
            return

        peak = max(b.count for b in self.buckets)
        width = max(3, min(18, self.extent / min(BUCKETS, self.span) - 1.5))
        for b in self.buckets:
            x = self.bar_x(b)
            height = 6 + 31 * log1p(b.count) / log1p(peak)
            ink = QColor(color(b.source) if b.source else "#203d50")
            p.fillRect(QRectF(x - width / 2, 57 - height, width, height), ink)
            if len(self.buckets) <= 8 and all(
                    abs(self.bar_x(other) - x) > 48 for other in self.buckets if other != b):
                p.setPen(ink)
                left = min(max(4, x - 24), self.width() - 52)
                p.drawText(QRectF(left, 40 - height, 48, 17), Qt.AlignCenter, f"{b.count:,}")

        if self.marker is not None and self.start <= self.marker <= self.end:
            x = self.x_at(self.marker)
            p.setPen(QPen(QColor("#122f44"), 2))
            p.drawLine(QPointF(x, 1), QPointF(x, 59))
        if self.hover is not None:
            if self.anchor is not None:
                p.fillRect(QRectF(min(self.anchor, self.hover), 5, abs(self.hover - self.anchor), 52),
                           QColor(14, 111, 209, 45))
            p.setPen(QPen(QColor("#0c786f"), 1))
            p.drawLine(QPointF(self.hover, 5), QPointF(self.hover, 57))

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            self.reset.emit()
        elif event.button() == Qt.LeftButton and event.modifiers() & Qt.ShiftModifier:
            self.scrubbing = True
            self.scrubbed.emit(self.time_at(event.position().x()))
        elif event.button() == Qt.LeftButton:
            self.anchor = self.hover = event.position().x()
            self.update()

    def mouseMoveEvent(self, event):
        self.hover = x = event.position().x()
        if self.scrubbing:
            self.scrubbed.emit(self.time_at(x))
            self.update()
            return
        if self.anchor is not None:
            a, b = self.dragged_interval(self.anchor, x)
            text = f"{format_utc(a)}  –  {format_utc(b)} UTC"
        elif bucket := self.nearest(x):
            text = (f"{bucket.count:,} points  ·  UTC\n{format_utc(bucket.first)}"
                    f"\n{format_utc(bucket.last)}\nClick to focus")
        else:
            text = format_utc(self.time_at(x)) + " UTC"
        QToolTip.showText(event.globalPosition().toPoint(), text, self)
        self.update()

    def leaveEvent(self, event):
        self.hover = None
        QToolTip.hideText()
        self.update()

    def mouseReleaseEvent(self, event):
        if self.scrubbing:
            self.scrubbing = False
            self.scrubbed.emit(self.time_at(event.position().x()))
            return
        if event.button() != Qt.LeftButton or self.anchor is None:
            return
        a, b = self.anchor, event.position().x()
        self.anchor = None
        QToolTip.hideText()
        self.update()
        if abs(b - a) >= 4:
            self.selected.emit(*self.dragged_interval(a, b))
        elif bucket := self.nearest(b):
            self.selected.emit(bucket.first, bucket.last)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if not delta or self.end < self.start:
            return
        x = event.position().x()
        pivot = self.time_at(x)
        if delta > 0:
            start = pivot - (pivot - self.start) // 2
            end = pivot + (self.end - pivot) // 2
            # At either edge the bar center can be days away from the actual
            # samples. Keep the entire hovered bin inside the zoomed interval.
            if bucket := self.nearest(x):
                start = min(start, bucket.first)
                end = max(end, bucket.last)
        else:
            padding = 30_000 if self.span == 1 else 1
            start = pivot - max(padding, 2 * (pivot - self.start))
            end = pivot + max(padding, 2 * (self.end - pivot))
        self.selected.emit(start, end)
        event.accept()
