"""Worker-side projection and viewport aggregation for large filtered histories."""
from dataclasses import dataclass
from math import floor

import numpy as np

from location_history import store
from location_history.index import HistoryIndex
from location_history.operation import checkpoint

DETAIL_LIMIT = 2500


class MapCache:
    """One raw index and one most recent projection per open database."""
    def __init__(self, path):
        self.path = path
        self.index = self.projected = None

    def load(self, start, end, ids, page, accuracy):
        index = self.index
        if index is None:
            index = HistoryIndex(self.path)
            checkpoint()
            self.index = index
        projected = self.projected
        if projected is None or projected.selection.filters != (tuple(ids), accuracy):
            projected = Projection(index.select(ids, accuracy))
            checkpoint()
            self.projected = projected
        selected = projected.selection
        left, right = selected.interval(start, end)
        rows, more = selected.page(left, right, page, store.PAGE_SIZE)
        scene = Scene(projected, left, right) if right - left > DETAIL_LIMIT else None
        return rows, more, selected.coverage(start, end), scene


class Projection:
    def __init__(self, selection):
        self.selection = selection
        data = selection.index.data
        # Keep the extreme WGS84 edges inside half-open viewport bounds.
        upper = np.nextafter(1.0, 0.0)
        self.x = np.minimum((data["lon"][selection.rows] + 180) / 360, upper)
        lat = np.clip(data["lat"][selection.rows], -85.05112878, 85.05112878)
        self.y = np.clip((1 - np.arcsinh(np.tan(np.radians(lat))) / np.pi) / 2, 0, upper)
        self.source = data["source"][selection.rows]


@dataclass(frozen=True, slots=True)
class Mark:
    x: float
    y: float
    rank: int
    count: int
    source: int
    conflict: bool
    segment: int


def merge_neighbors(marks, scale):
    """Unite circles colliding across cell boundaries, keeping the densest anchor."""
    spacing = 42 / scale
    occupied = {}
    result = []
    for mark in sorted(marks, key=lambda m: -m.count):
        x, y = floor(mark.x / spacing), floor(mark.y / spacing)
        neighbors = (i for a in range(x-1, x+2) for b in range(y-1, y+2)
                     for i in occupied.get((a, b), ()))
        hit = next((i for i in neighbors
                    if (result[i].x-mark.x)**2 + (result[i].y-mark.y)**2 < spacing**2), None)
        if hit is None:
            occupied.setdefault((x, y), []).append(len(result))
            result.append(mark)
        else:
            anchor = result[hit]
            result[hit] = Mark(anchor.x, anchor.y, anchor.rank, anchor.count + mark.count,
                               anchor.source if anchor.source == mark.source else 0,
                               anchor.conflict or mark.conflict, anchor.segment)
    return sorted(result, key=lambda m: m.rank)


class Scene:
    """Geometry covering all matching pages, not just playback's current page."""
    def __init__(self, projection, left, right):
        self.x = projection.x[left:right]
        self.y = projection.y[left:right]
        self.sources = projection.source[left:right]
        self.segments = projection.selection.segments[left:right]
        self.conflicts = projection.selection.conflicts[left:right]
        self.bounds = (float(self.x.min()), float(self.x.max()),
                       float(self.y.min()), float(self.y.max()))
        self.segment_count = int(self.segments[-1] - self.segments[0] + 1)
        self.conflict_count = int(self.conflicts.sum())

    def viewport(self, left, top, scale, width, height):
        """Positions in world coordinates. Ranks are relative to the selected interval."""
        checkpoint()
        mask = ((self.x >= left / scale) & (self.x < (left + width) / scale) &
                (self.y >= top / scale) & (self.y < (top + height) / scale))
        ranks = np.flatnonzero(mask)
        n = len(ranks)
        checkpoint()
        if n <= DETAIL_LIMIT:
            return [Mark(float(self.x[i]), float(self.y[i]), int(i), 1, int(self.sources[i]),
                         bool(self.conflicts[i]), int(self.segments[i])) for i in ranks]

        # Increase cell size on large monitors to keep the Qt overlay bounded.
        side = max(34 if n < 15000 else 48, int(np.ceil(np.sqrt(width * height / 1200))))
        x, y = self.x[ranks], self.y[ranks]
        columns = (width + side - 1) // side
        cells = ((x * scale - left) / side).astype(np.int64)
        cells += ((y * scale - top) / side).astype(np.int64) * columns
        counts = np.bincount(cells)
        used = np.flatnonzero(counts)
        first = np.full(len(counts), len(self.x), dtype=np.int64)
        np.minimum.at(first, cells, ranks)
        sx, sy = np.bincount(cells, x), np.bincount(cells, y)
        checkpoint()
        mixed = np.bincount(cells, self.sources[ranks] != self.sources[first[cells]])
        conflicts = np.bincount(cells, self.conflicts[ranks])
        marks = []
        for cell in used:
            i = first[cell]
            size = int(counts[cell])
            marks.append(Mark(float(sx[cell] / size), float(sy[cell] / size), int(i), size,
                              0 if mixed[cell] else int(self.sources[i]), bool(conflicts[cell]),
                              int(self.segments[i])))
        return merge_neighbors(marks, scale)
