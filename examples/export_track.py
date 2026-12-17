"""Export a filtered map track from a read-only database, without launching Qt."""
import argparse
from pathlib import Path
import sqlite3

from examples.query import milliseconds
from location_history import exports, store


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("output", type=Path, help="New file ending in .csv, .obj or .geojson")
    parser.add_argument("start", type=milliseconds, help="Inclusive ISO timestamp with offset")
    parser.add_argument("end", type=milliseconds, help="Inclusive ISO timestamp with offset")
    parser.add_argument("--format", choices=exports.EXTENSIONS, required=True)
    parser.add_argument("--layout", choices=["local", "globe"], default="local")
    parser.add_argument("--km", action="store_true", help="Use kilometres for XYZ or OBJ")
    parser.add_argument("--source", type=int, action="append", help="Source ID, repeat to select several")
    parser.add_argument("--accuracy", type=int, help="Maximum reported radius in metres")
    options = parser.parse_args(args)
    if options.end < options.start:
        parser.error("End must be at or after start.")
    if options.output.suffix.lower() != exports.EXTENSIONS[options.format]:
        parser.error("Filename extension must match the requested format.")
    if options.format not in ("xyz", "obj") and (options.km or options.layout != "local"):
        parser.error("Layout and units apply to XYZ and OBJ.")
    settings = exports.Options(options.format, options.layout, 1000 if options.km else 1)
    try:
        count = store.export_track(options.database, options.output, options.start, options.end,
                                   options.source, options.accuracy, settings)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.error(str(error))
    print(f"Exported {count:,} points.")


if __name__ == "__main__":
    main()
