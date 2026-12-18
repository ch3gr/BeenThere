"""Non-destructive consolidation over the current filtered UTC interval."""
from dataclasses import dataclass

import numpy as np

from .index import Selection
from .operation import checkpoint


@dataclass(frozen=True)
class Rules:
    priority: tuple[int, ...]       # Highest first
    tolerance_s: int = 30
    gap_minutes: int = 30
    radius_m: int = 100
    dwell_minutes: int = 10

    def __post_init__(self):
        if not self.priority or len(self.priority) != len(set(self.priority)):
            raise ValueError("Choose at least one source, with no repeats.")
        if self.tolerance_s < 0 or min(self.gap_minutes, self.radius_m, self.dwell_minutes) <= 0:
            raise ValueError("Check the overlap, gap and stop settings.")


@dataclass(frozen=True, slots=True)
class Activity:
    kind: str
    first: int  # Inclusive ranks into the consolidated selection
    last: int
    distance_m: float


@dataclass
class Result:
    selection: Selection
    activities: list[Activity]
    # Each entry links one skipped observation to its retained alternative.
    skipped: np.ndarray
    winners: np.ndarray
    separation_m: np.ndarray
    candidates: int
    duplicates: int
    kept_by_source: dict


def _resolve(data, rows, priority, tolerance_ms):
    """Match only against retained higher-ranked observations, never a skipped one."""
    times = data["time"][rows]
    sources = data["source"][rows]
    retained = np.empty(0, dtype=np.int64)
    winners = np.full(len(rows), -1, dtype=np.int64)
    for sid in priority:
        checkpoint()
        candidates = np.flatnonzero(sources == sid)
        if not len(candidates):
            continue
        if not len(retained):
            retained = candidates
            continue
        prior = times[retained]
        now = times[candidates]
        insert = prior.searchsorted(now)
        before = retained[np.maximum(insert - 1, 0)]
        after = retained[np.minimum(insert, len(retained) - 1)]
        nearest = np.where(np.abs(now - times[before]) <= np.abs(times[after] - now),
                           before, after)
        match = np.abs(now - times[nearest]) <= tolerance_ms
        winners[candidates[match]] = nearest[match]
        if not match.all():
            retained = np.sort(np.concatenate((retained, candidates[~match])))
    return retained, winners


def _distance(data, a, b):
    lat1, lat2 = np.radians(data["lat"][a]), np.radians(data["lat"][b])
    delta = np.radians(data["lon"][b] - data["lon"][a])
    h = np.sin((lat2 - lat1) / 2)**2 + np.cos(lat1) * np.cos(lat2) * np.sin(delta / 2)**2
    return 12_742_000 * np.arcsin(np.sqrt(np.clip(h, 0, 1)))


def _activities(selection, rules):
    """Detect anchored stays in linear time. Trips share endpoints with stops."""
    data, rows = selection.index.data, selection.rows
    times, segments = selection.times, selection.segments
    if not len(rows):
        return []
    lat, lon = np.radians(data["lat"][rows]), np.radians(data["lon"][rows])
    # Chord distance on a unit sphere avoids trig in the inner loop.
    x, y, z = np.cos(lat)*np.cos(lon), np.cos(lat)*np.sin(lon), np.sin(lat)
    limit = (2 * np.sin(rules.radius_m / 12_742_000))**2
    dwell = rules.dwell_minutes * 60000
    path_m = np.r_[0., np.cumsum(np.where(np.diff(segments) == 0,
                                          _distance(data, rows[:-1], rows[1:]), 0.))]
    activities = []

    def add(kind, a, b):
        activities.append(Activity(kind, a, b, float(path_m[b] - path_m[a])))

    trip = anchor = 0
    for i in range(1, len(rows) + 1):
        if i % 16384 == 0:
            checkpoint(f"Detecting trips and stops · {i:,} / {len(rows):,}")
        boundary = i == len(rows) or segments[i] != segments[i-1]
        if not boundary:
            dist = (x[i]-x[anchor])**2 + (y[i]-y[anchor])**2 + (z[i]-z[anchor])**2
            if dist <= limit:
                continue
        if i - anchor >= 3 and times[i-1] - times[anchor] >= dwell:
            if trip < anchor:
                add("Trip", trip, anchor)
            add("Stop", anchor, i-1)
            trip = i-1
        if boundary:
            if trip < i-1:
                # A short run inside one radius gives too little evidence of
                # either travel or a sustained stop.
                add("Cluster" if trip == anchor else "Trip", trip, i-1)
            elif i == 1 or segments[i-1] != segments[i-2]:
                add("Point", i-1, i-1)
            trip = i
        anchor = i
    return activities


def consolidate(index, start, end, accuracy, rules):
    """Build a preview without writing to observations, segments or the track view."""
    if start > end:
        raise ValueError("Choose a valid UTC interval.")
    checkpoint("Comparing selected sources…")
    d = index.data
    left, right = d["time"].searchsorted([start, end+1])
    raw = left + np.flatnonzero(np.isin(d["source"][left:right], rules.priority))
    eligible = d["eligible"][raw]
    if accuracy:
        eligible &= ~(d["accuracy"][raw] > accuracy)
    times = d["time"][raw]
    # Preserve a barrier at an entirely excluded timestamp. Lower-priority
    # near matches cannot by themselves split the preferred source's track.
    groups = np.cumsum(np.r_[True, times[1:] != times[:-1]][:len(times)])[eligible]
    raw = raw[eligible]
    barrier = np.cumsum(np.r_[False, np.diff(groups) > 1][:len(groups)])
    same = groups[1:] == groups[:-1]
    exact = same & (d["lat"][raw[1:]] == d["lat"][raw[:-1]]) & (
        d["lon"][raw[1:]] == d["lon"][raw[:-1]])
    # One candidate per source per exact fix, preserving the original file order.
    take = np.ones(len(raw), dtype=bool)
    take[1:] = ~(exact & (d["source"][raw[1:]] == d["source"][raw[:-1]]))
    rows = raw[take]
    barrier = barrier[take]
    positions = np.cumsum(np.r_[True, ~exact][:len(raw)])[take]
    checkpoint("Resolving overlaps…")
    keep, winners = _resolve(d, rows, rules.priority, rules.tolerance_s * 1000)
    # Conserve exact contributors even when multiple positions share one instant.
    members = {}
    shared = positions[1:] == positions[:-1]
    if shared.any():
        edges = np.r_[0, np.flatnonzero(~shared)+1, len(rows)]
        for n in np.flatnonzero(np.diff(edges) > 1):
            checkpoint()
            a, b = edges[n:n+2]
            k = int(keep.searchsorted(a))
            if k < len(keep) and keep[k] < b:
                members[k] = np.unique(d["source"][rows[a:b]]).tolist()
                winners[a:b] = keep[k]
                winners[keep[k]] = -1
    skipped = np.flatnonzero(winners >= 0)
    alternatives = rows[winners[skipped]]
    discarded = rows[skipped]
    distances = _distance(d, alternatives, discarded)

    # A conflict at an original instant remains marked, even if a lower
    # priority fix was set aside. Never draw or interpolate through it.
    first = np.r_[0, np.flatnonzero(np.diff(d["time"][rows]))+1]
    last = np.r_[first[1:], len(rows)] - 1
    if len(rows):
        ambiguous = positions[first] != positions[last]
        conflicts = np.repeat(ambiguous, last - first + 1)[keep]
        # A conflicting instant can be suppressed in its entirety by a
        # nearby preferred source. Still split the path across that instant.
        barrier += np.repeat(np.cumsum(ambiguous), last - first + 1)
    else:
        conflicts = np.zeros(0, dtype=bool)
    selected = rows[keep]
    times = d["time"][selected]
    breaks = np.ones(len(selected), dtype=bool)
    gap = min(index.gap, rules.gap_minutes * 60000)
    breaks[1:] = (conflicts[1:] | conflicts[:-1] | (np.diff(barrier[keep]) != 0)
                  | (np.diff(times) > gap) | (np.abs(np.diff(d["lon"][selected])) > 180))
    for key in ("source", "device", "track"):
        breaks[1:] |= np.diff(d[key][selected]) != 0
    selection = Selection(index, (rules.priority, accuracy), selected, times,
                          conflicts, np.cumsum(breaks), members)
    counts = dict(zip(*np.unique(d["source"][selected], return_counts=True)))
    checkpoint("Detecting trips and stops…")
    activities = _activities(selection, rules)
    return Result(selection, activities, discarded, alternatives, distances,
                  len(raw), len(raw)-len(rows), counts)
