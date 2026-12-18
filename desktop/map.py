from math import cos, floor, log2, log10, radians
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget, QPushButton, QLabel

from .basemap import Tiles, paint_land, paint_cities, project, unproject

COLORS = ("#1563dc", "#b22a85", "#df501d", "#008570", "#7848ce", "#925812")
GAP_COLOR = "#bb6200"


def gap_icon(mode):
    preview = QPixmap(32, 12)
    preview.fill(Qt.transparent)
    with QPainter(preview) as painter:
        if mode == "Highlight":
            painter.setPen(QPen(QColor(GAP_COLOR), 2, Qt.DashLine, Qt.FlatCap))
            painter.drawLine(1, 6, 31, 6)
        else:
            painter.setPen(QPen(QColor(COLORS[0]), 2))
            if mode == "Break":
                painter.drawLine(1, 6, 10, 6)
                painter.drawLine(22, 6, 31, 6)
            else:
                painter.drawLine(1, 6, 31, 6)
    return QIcon(preview)


def color(source):
    return COLORS[(source - 1) % len(COLORS)]


def nice_step(value):
    base = 10 ** floor(log10(value))
    return max(n * base for n in (1, 2, 5) if n * base <= value)


class Map(QWidget):
    inspected = Signal(list)
    viewport_changed = Signal()
    rank_selected = Signal(list)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(420, 290)
        self.setMouseTracking(True)
        self.setCursor(Qt.OpenHandCursor)
        self.center = QPointF(.5, .45)
        self.zoom = 2
        self.world = self.tiles = self.drag = self.selected = None
        self.rows = []
        self.scene = None
        self.marks = []
        self.redraw = QTimer(self, singleShot=True, interval=90)
        self.redraw.timeout.connect(self.viewport_changed)
        self.badges = []
        self.lines = True
        self.gap_mode = "Break"
        self.online = False
        self.setObjectName("map")
        self.fit_button = QPushButton("Fit visible", self)
        self.fit_button.clicked.connect(self.fit)
        self.plus = QPushButton("+", self)
        self.minus = QPushButton("−", self)
        for button, step in [(self.plus, 1), (self.minus, -1)]:
            button.setObjectName("zoom")
            button.setFixedSize(38, 38)
            button.clicked.connect(lambda _, s=step: self.zoom_at(s, self.middle))
        self.credit = QLabel(self)
        self.credit.setObjectName("credit")
        self.credit.setOpenExternalLinks(True)
        self.pause = QTimer(self, singleShot=True, interval=280)
        self.pause.timeout.connect(self.update)
        self.set_online(False)

    @property
    def middle(self):
        return QPointF(self.width() / 2, self.height() / 2)

    @property
    def scale(self):
        return 256 * 2 ** self.zoom

    def set_online(self, enabled):
        self.online = enabled
        if enabled and self.tiles is None:
            self.tiles = Tiles(self)
        if not enabled and self.tiles:
            self.tiles.stop()
        self.credit.setText('<a href="https://www.openstreetmap.org/copyright">'
                            '© OpenStreetMap contributors</a>' if enabled else "Natural Earth  ·  Offline")
        self.credit.adjustSize()
        self.layout_controls()
        self.update()

    def layout_controls(self):
        self.fit_button.move(16, 16)
        self.plus.move(self.width() - 54, 16)
        self.minus.move(self.width() - 54, 56)
        self.credit.move(self.width() - self.credit.width(), self.height() - self.credit.height())

    def resizeEvent(self, event):
        self.layout_controls()
        self.pause.start()
        if self.scene:
            self.redraw.start()

    def fit(self):
        if self.rows or self.scene:
            if self.scene:
                west, east, north, south = self.scene.bounds
            else:
                xs, ys = zip(*(r["xy"] for r in self.rows))
                west, east, north, south = min(xs), max(xs), min(ys), max(ys)
            self.center = QPointF((west + east) / 2, (north + south) / 2)
            limit = min((self.width() - 140) / max(east - west, 1e-10),
                        (self.height() - 140) / max(south - north, 1e-10))
            self.zoom = min(17, max(0, floor(log2(limit / 256))))
        if self.scene:
            self.redraw.start()
        self.pause.start()
        self.update()

    def set_rows(self, rows, fit=True, scene=None):
        self.redraw.stop()
        self.scene = scene
        self.marks = []
        self.badges.clear()
        self.rows = rows
        self.selected = None
        self.inspected.emit([])
        if fit:
            self.fit()
        else:
            if self.scene:
                self.redraw.start()
            self.update()

    def viewport(self):
        origin = self.center * self.scale - self.middle
        return origin.x(), origin.y(), self.scale, self.width(), self.height()

    def mark_position(self, mark):
        return (QPointF(mark.x, mark.y) - self.center) * self.scale + self.middle

    def pick_mark(self, pos):
        nearest = None
        best = float("inf")
        nearby = []
        for mark in self.marks:
            offset = self.mark_position(mark) - pos
            distance = QPointF.dotProduct(offset, offset)
            if mark.count == 1 and distance <= 100:
                nearby.append((distance, mark.rank))
            if distance < best and distance <= (21 if mark.count > 1 else 10)**2:
                nearest, best = mark, distance
        if nearest is None:
            self.selected = None
            self.inspected.emit([])
            self.update()
        elif nearest.count > 1 and self.zoom < 19:
            self.zoom = min(19, self.zoom + 2)
            self.move_center(QPointF(nearest.x, nearest.y))
        else:
            self.rank_selected.emit([rank for _, rank in sorted(nearby)] or [nearest.rank])

    def highlight(self, row):
        self.selected = row
        if not self.rect().adjusted(35, 35, -35, -35).contains(self.screen(row).toPoint()):
            self.move_center(QPointF(*row["xy"]))
        self.update()

    def screen(self, row):
        return (QPointF(*row["xy"]) - self.center) * self.scale + self.middle

    def zoom_at(self, delta, pos):
        old = self.scale
        self.zoom = max(0, min(19, self.zoom + delta))
        self.move_center(self.center + (pos - self.middle) * (1 / old - 1 / self.scale))

    def move_center(self, center):
        self.center = QPointF(max(0, min(1, center.x())), max(0, min(1, center.y())))
        if self.scene:
            self.redraw.start()
        self.pause.start()
        self.update()

    def wheelEvent(self, event):
        if event.angleDelta().y():
            self.zoom_at(1 if event.angleDelta().y() > 0 else -1, event.position())

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag = event.position(), self.center
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.drag:
            origin, center = self.drag
            self.move_center(center - (event.position() - origin) / self.scale)

    def mouseReleaseEvent(self, event):
        if self.drag and event.button() == Qt.LeftButton:
            origin, _ = self.drag
            self.drag = None
            self.setCursor(Qt.OpenHandCursor)
            self.pause.start()
            if (event.position() - origin).manhattanLength() < 5:
                if self.scene:
                    self.pick_mark(event.position())
                    return
                hits = []
                for pos, group in self.badges:
                    d = pos - event.position()
                    if QPointF.dotProduct(d, d) <= 17 ** 2:
                        self.selected = group[0]
                        self.inspected.emit(group)
                        self.update()
                        return
                for row in self.rows:
                    d = self.screen(row) - event.position()
                    dist = QPointF.dotProduct(d, d)
                    if dist <= 100:
                        hits.append((dist, row))
                hits.sort(key=lambda hit: hit[0])
                self.selected = hits[0][1] if hits else None
                self.inspected.emit([row for _, row in hits])
                self.update()

    def grid(self, p, left, top):
        scale = self.scale
        lat, lon = unproject(left / scale, top / scale)
        south, east = unproject((left + self.width()) / scale, (top + self.height()) / scale)
        for vertical, low, high, pixels in [(True, lon, east, self.width()),
                                             (False, south, lat, self.height())]:
            step = nice_step((high - low) * 210 / pixels)
            decimals = max(0, -floor(log10(step)))
            for n in range(floor(low / step) + 1, floor(high / step) + 1):
                value = n * step
                if abs(value) > (180 if vertical else 85):
                    continue
                suffix = ("E" if value >= 0 else "W") if vertical else ("N" if value >= 0 else "S")
                label = f"{abs(value):.{decimals}f}°{suffix}"
                p.setPen(QPen(QColor(48, 86, 100, 38), 1, Qt.DashLine))
                if vertical:
                    x = round(project(0, value)[0] * scale - left)
                    p.drawLine(x, 0, x, self.height())
                    point = QPointF(x + 5, 16)
                else:
                    y = round(project(value, 0)[1] * scale - top)
                    p.drawLine(0, y, self.width(), y)
                    point = QPointF(6, y - 5)
                p.setPen(QColor("#607e89"))
                p.drawText(point, label)

    def draw_tiles(self, p, left, top):
        count = 2 ** self.zoom
        keys = []
        for x in range(max(0, floor(left / 256)), min(count, floor((left + self.width()) / 256) + 1)):
            for y in range(max(0, floor(top / 256)), min(count, floor((top + self.height()) / 256) + 1)):
                key = self.zoom, x, y
                if key in self.tiles.images:
                    p.drawImage(round(x * 256 - left), round(y * 256 - top), self.tiles.images[key])
                else:
                    keys.append(key)
        if not self.pause.isActive() and not self.drag:
            self.tiles.request(keys)
        if time.monotonic() < self.tiles.failed_until:
            p.setPen(QColor("#803b19"))
            p.drawText(16, 76, "Tiles unavailable · showing offline map")

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            self.paint_map(p)
        finally:
            p.end()

    def paint_map(self, p):
        p.setRenderHint(QPainter.Antialiasing)
        origin = self.center * self.scale - self.middle
        left, top = origin.x(), origin.y()
        paint_land(p, self.world, self.scale, left, top, self.size())
        self.grid(p, left, top)
        paint_cities(p, self.world, self.scale, left, top, self.size())
        if self.online:
            self.draw_tiles(p, left, top)

        if self.scene:
            self.paint_overview(p)
        else:
            self.paint_rows(p)
        self.paint_foreground(p)

    def paint_link(self, p, start, end, ink, gap, chosen):
        if gap:
            if self.gap_mode == "Break":
                return
            if self.gap_mode == "Highlight":
                p.setPen(QPen(QColor(GAP_COLOR), 2.6, Qt.DashLine, Qt.FlatCap))
                p.drawLine(start, end)
                return
        if chosen and not gap:
            p.setPen(QPen(QColor("#ffffff"), 7))
            p.drawLine(start, end)
        p.setPen(QPen(ink, 4.5 if chosen and not gap else 2.2))
        p.drawLine(start, end)

    def paint_overview(self, p):
        previous = None
        active = self.selected["segment_id"] if self.selected else None
        for mark in self.marks:
            pos = self.mark_position(mark)
            ink = QColor(color(mark.source) if mark.source else "#203d50")
            if mark.count > 1:
                previous = None
                radius = 15 if mark.count < 100 else 19
                p.setPen(QPen(QColor("#c92547") if mark.conflict else Qt.white, 2))
                p.setBrush(ink)
                p.drawEllipse(pos, radius, radius)
                p.setPen(Qt.white)
                text = str(mark.count)
                if mark.count >= 1_000_000:
                    text = f"{mark.count / 1_000_000:.1f}M"
                elif mark.count >= 1000:
                    text = f"{mark.count // 1000}k"
                p.drawText(QRectF(pos.x() - 25, pos.y() - 15, 50, 30), Qt.AlignCenter, text)
                continue
            if active and active != mark.segment:
                ink.setAlpha(115)
            if self.lines and previous and previous.rank + 1 == mark.rank:
                self.paint_link(p, self.mark_position(previous), pos, ink,
                                previous.segment != mark.segment, active == mark.segment)
            p.setPen(QPen(QColor("#c92547") if mark.conflict else Qt.white, 1.4))
            p.setBrush(ink)
            p.drawEllipse(pos, 4.5, 4.5)
            previous = mark

    def paint_rows(self, p):
        previous = None
        visible = []
        bounds = QRectF(self.rect()).adjusted(-8, -8, 8, 8)
        active = self.selected["segment_id"] if self.selected else None
        for row in self.rows:
            pos = self.screen(row)
            ink = QColor(color(row["source_id"]))
            chosen = row["segment_id"] == active
            if active is not None and not chosen:
                ink.setAlpha(100)
            if self.lines and previous:
                self.paint_link(p, previous[1], pos, ink, previous[0] != row["segment_id"], chosen)
            previous = row["segment_id"], pos
            if bounds.contains(pos):
                visible.append((row, pos, ink))
        self.badges.clear()
        groups = {}
        for row, pos, ink in visible:
            if self.zoom <= 10:
                groups.setdefault((round(pos.x() / 24), round(pos.y() / 24)), []).append(row)
            p.setPen(QPen(QColor("#ffffff"), 1.3))
            p.setBrush(ink)
            p.drawEllipse(pos, 4.4, 4.4)
            if row["conflict"] or row is self.selected:
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor("#cd233d" if row["conflict"] else "#102f45"), 2))
                p.drawEllipse(pos, 8, 8)
        for group in groups.values():
            if len(group) < 2:
                continue
            center = sum((self.screen(row) for row in group), QPointF()) / len(group)
            self.badges.append((center, group))
            box = QRectF(center.x() - 15, center.y() - 15, 30, 30)
            p.setBrush(Qt.white)
            p.setPen(QPen(Qt.white, 6))
            p.drawEllipse(box)
            sources = sorted({row["source_id"] for row in group})
            arc = 5760 / len(sources)
            for i, sid in enumerate(sources):
                p.setPen(QPen(QColor(color(sid)), 4))
                p.drawArc(box, round(i * arc), round(arc))
            p.setPen(QColor("#163548"))
            p.drawText(box, Qt.AlignCenter, str(len(group)) if len(group) < 1000 else "1k+")

    def paint_foreground(self, p):
        if self.selected:
            pos = self.screen(self.selected)
            p.setBrush(QColor("#102f45"))
            p.setPen(QPen(QColor("#ffffff"), 2))
            p.drawEllipse(pos, 10, 10)
            p.setBrush(QColor("#42dbc0"))
            p.setPen(Qt.NoPen)
            p.drawEllipse(pos, 5, 5)
        if not self.rows and not self.scene:
            p.setPen(QColor("#344b5c"))
            p.drawText(self.rect(), Qt.AlignCenter, "No points in view")

        lat, _ = unproject(self.center.x(), self.center.y())
        meters_px = 40075016.69 * cos(radians(lat)) / self.scale
        length = nice_step(meters_px * 125)
        label = f"{length / 1000:g} km" if length >= 1000 else f"{length:g} m"
        bottom = self.height() - 15
        p.fillRect(10, bottom - 25, 143, 35, QColor(255, 255, 255, 215))
        p.setPen(QColor("#263f50"))
        p.drawText(18, bottom - 7, f"{label}    ·    z{self.zoom}")
        p.setPen(QPen(QColor("#263f50"), 2))
        p.drawLine(18, bottom, 18 + round(length / meters_px), bottom)
