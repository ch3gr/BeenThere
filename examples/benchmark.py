"""Measure large desktop views, using read-only queries or a temporary synthetic CSV."""
import argparse
from datetime import datetime, timedelta
from math import sin
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from desktop.overview import MapCache
from desktop.window import load_page
from location_history import store


def measure(label, function, *args):
    start = perf_counter()
    result = function(*args)
    print(f"{label:32} {perf_counter() - start:8.3f} s", flush=True)
    return result


def generate(folder, count):
    source = folder / "generated.csv"
    epoch = datetime(2020, 1, 1)
    with source.open("w", newline="", encoding="ascii") as stream:
        stream.write("Date,Time,Latitude,Longitude,Accuracy(m)\n")
        for i in range(count):
            t = epoch + timedelta(minutes=i)
            lat = 20 + i // 100000 * 2 + sin(i / 1100) * .05
            lon = 10 + sin(i / 800) * .1
            stream.write(f"{t.month}/{t.day}/{t.year%100},{t.hour:02}:{t.minute:02}:00,"
                         f"{lat:.6f},{lon:.6f},{10+i%200}\n")
    path = folder / "benchmark.sqlite"
    store.create(path)
    measure("Synthetic CSV import", store.import_files, path, [source], "UTC")
    return path


def benchmark(path):
    sources, _ = store.summary(path)
    if not sources:
        print("No sources to benchmark.")
        return
    start = min(s["first_ms"] for s in sources)
    end = max(s["last_ms"] for s in sources)
    ids = [s["id"] for s in sources]
    cache = MapCache(path)
    _, _, buckets, scene = measure("First indexed view", load_page, path, start, end, ids, 0, 0, cache)
    count = sum(b.count for b in buckets)
    print(f"{count:,} distinct points")
    if scene:
        marks = measure("World viewport", scene.viewport, 0, 0, 1024, 1024, 1024)
        assert sum(m.count for m in marks) == count
        print(f"{len(marks):,} marks")
    page = max(0, min(59, (count - 1) // store.PAGE_SIZE))
    measure(f"Playback page {page+1}", load_page, path, start, end, ids, page, 0, cache)
    measure("Last 24 hours, 1000 m filter", load_page, path, end-86_400_000, end, ids, 0, 1000, cache)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    args = parser.add_mutually_exclusive_group(required=True)
    args.add_argument("--database", type=Path, help="Existing database to measure read-only")
    args.add_argument("--synthetic", type=int, help="Generate this many records in a temporary directory")
    options = parser.parse_args()
    if options.database:
        benchmark(options.database)
    elif not 1 <= options.synthetic <= 10_000_000:
        parser.error("Use a synthetic count between 1 and 10,000,000")
    else:
        with TemporaryDirectory() as temp:
            benchmark(generate(Path(temp), options.synthetic))
