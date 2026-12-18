"""Web Mercator projection, local cartography and optional on-demand tiles."""
from collections import OrderedDict
import gzip
import json
from math import asinh, atan, degrees, pi, radians, sinh, tan
from pathlib import Path
import time

from PySide6.QtCore import QPointF, QRectF, QStandardPaths, QUrl, Qt
from PySide6.QtGui import QColor, QImage, QPainterPath, QPolygonF
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkDiskCache, QNetworkRequest

from beenthere import APP_NAME
from beenthere.operation import checkpoint


def project(lat, lon):
    lat = min(85.05112878, max(-85.05112878, lat))
    return (lon + 180) / 360, (1 - asinh(tan(radians(lat))) / pi) / 2


def unproject(x, y):
    return degrees(atan(sinh(pi * (1 - 2 * y)))), x * 360 - 180


def prepare(rows):
    for row in rows:
        checkpoint()
        row["xy"] = project(row["latitude"], row["longitude"])
    return rows


def load_world():
    def read(name):
        with gzip.open(Path(__file__).parent / "assets" / (name + ".gz")) as stream:
            return json.load(stream)

    land = []
    for polygon in read("land"):
        checkpoint()
        path = QPainterPath()
        for ring in polygon:
            path.addPolygon(QPolygonF([QPointF(*project(lat, lon)) for lon, lat in ring]))
        land.append((path.boundingRect(), path))
    cities = sorted(read("populated_places_simple"), key=lambda c: -c[1])
    return land, [(name, *project(lat, lon)) for name, _, lon, lat in cities]


def paint_land(p, world, scale, left, top, size):
    p.fillRect(0, 0, size.width(), size.height(), QColor("#c6e1ea"))
    if not world:
        return
    bounds = QRectF(left / scale, top / scale, size.width() / scale, size.height() / scale)
    p.save()
    p.translate(-left, -top)
    p.scale(scale, scale)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#f4f3e9"))
    for box, path in world[0]:
        if bounds.intersects(box):
            p.drawPath(path)
    p.restore()


def paint_cities(p, world, scale, left, top, size):
    if not world:
        return
    used = []
    p.setPen(QColor("#586976"))
    for name, x, y in world[1]:
        x, y = x * scale - left, y * scale - top
        if not (10 < x < size.width() - 30 and 45 < y < size.height() - 30):
            continue
        box = QRectF(x - 8, y - 16, p.fontMetrics().horizontalAdvance(name) + 22, 32)
        if any(box.intersects(b) for b in used):
            continue
        used.append(box)
        p.setBrush(QColor("#586976"))
        p.drawEllipse(QPointF(x, y), 2, 2)
        p.drawText(QPointF(x + 7, y + 4), name)


class Tiles:
    """Only request tiles intersecting a stationary, opted-in viewport."""
    def __init__(self, owner):
        self.owner = owner
        self.manager = QNetworkAccessManager(owner)
        cache = QNetworkDiskCache(self.manager)
        cache.setCacheDirectory(QStandardPaths.writableLocation(QStandardPaths.CacheLocation) + "/tiles")
        cache.setMaximumCacheSize(256 * 1024 * 1024)
        self.manager.setCache(cache)
        self.images = OrderedDict()
        self.pending = {}
        self.failed_until = 0

    def stop(self):
        for reply in list(self.pending.values()):
            reply.abort()

    def request(self, keys):
        if time.monotonic() < self.failed_until:
            return
        for key in keys:
            if len(self.pending) >= 4:
                break
            if key in self.images or key in self.pending:
                continue
            z, x, y = key
            url = QUrl(f"https://tile.openstreetmap.org/{z}/{x}/{y}.png")
            request = QNetworkRequest(url)
            request.setAttribute(QNetworkRequest.CacheLoadControlAttribute,
                                 QNetworkRequest.PreferCache)
            request.setRawHeader(b"User-Agent", f"{APP_NAME}-PySide-Desktop/1.0".encode("ascii"))
            request.setTransferTimeout(12000)
            reply = self.manager.get(request)
            self.pending[key] = reply
            reply.finished.connect(lambda k=key: self.finished(k))

    def finished(self, key):
        reply = self.pending.pop(key)
        if not reply.error().value:
            image = QImage.fromData(reply.readAll(), "PNG")
            if not image.isNull():
                self.images[key] = image
                while len(self.images) > 160:
                    self.images.popitem(last=False)
            else:
                self.failed_until = time.monotonic() + 60
        elif reply.error().name != "OperationCanceledError":
            self.failed_until = time.monotonic() + 60
        reply.deleteLater()
        self.owner.update()
