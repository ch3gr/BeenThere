# Location History | Start here

Build a standalone Windows desktop utility in this new workspace. Use Python and PySide6. The first useful result is a map where I can see and inspect the actual points from my different location history exports. I want to consolidate years of personal data incrementally and reuse the result in LookAtThis (LAT), Houdini, TouchDesigner and Python scripts.

This document is the handoff from a design discussion. No implementation exists yet. The working name is Location History. Keep this project independent of LAT. Do not edit the LAT repository, open its media catalog or build a LAT integration during this milestone.

## First milestone

Deliver a small working application, including a real interactive map. Start with one KML file drawn end to end, then complete the other two importers, persistence and checks below. Keep the interface simple.

1. Inspect the new workspace, local instructions, installed Python versions and available packages. Prefer a project-local virtual environment, record dependencies and document PowerShell setup and launch commands. No system installations without approval.
2. Keep import, storage and track queries in a Python package named `location_history` that works without Qt. Use Python's SQLite support. Run file parsing, hashing, SQL and expensive track preparation off the GUI thread. Use a connection per worker and discard stale view requests.
3. Support New and Open for a user-chosen local SQLite file, and Import for one or more files. Show each source's date range, observation count, timezone interpretation, duplicates, rejected rows and warnings. Let me toggle sources. Reopening the database must work with the original files unavailable.
4. Make the map the main view. Show every valid positioned sample in the small test files, with distinct source colours, a legend, pan, wheel zoom, Fit visible and clickable points. Show time, source, reported accuracy when known and coordinates on inspection. Include a time-range filter and an optional track line. Keep isolated points visible. Never join separate years with a straight line.
5. Provide a simple read-only Python query example and CSV export for a chosen interval. Include segment IDs so other tools can draw separate curves.

### Map approach

A reasonable starting point is PySide6 with Qt WebEngine and locally packaged Leaflet, using local assets and an attributed, policy-compliant basemap. Check availability first. Keep renderer details out of the processing package. Another Python-compatible renderer is fine if it makes the first working map simpler.

Keep observations local. No uploads, telemetry, reverse geocoding or remote JavaScript. Explain that online tile requests reveal the viewed area to the provider. Offer an offline background with a coordinate grid so points, tracks and inspection still work without internet. Avoid bulk tile downloads. Verify the map visually on Windows, on DISPLAY3 when available.

## Real samples

Read these files locally as private, read-only inputs. The original directory is

```text
D:\myStuff\ch3\dev\cpp\lookAtThis\_ignore\locationHistory
```

If inaccessible from the new workspace, support a user-selected sample folder and keep developing with synthetic fixtures. Never commit the exports, generated databases, personal coordinates, screenshots of real tracks or local settings. Keep the original path out of application defaults. Use synthetic data for automated tests.

| File | Findings from inspection |
| --- | --- |
| `test.kml` | 328 Google gx:Track time/coordinate pairs on 2017-03-25 UTC, newest first. Pair each track's when and gx:coord elements by index. Coordinates are longitude, latitude, altitude. Three exact repeated pairs leave 325 distinct observations. Median interval 80 s. |
| `test_2023.json` | 7 Google locations on 2015-05-18 UTC. Use each location's own timestamp, including milliseconds. Ignore nested activity timestamps for positioning. Divide latitudeE7 and longitudeE7 by 10,000,000. Preserve source, deviceTag and accuracy. One GPS observation reports 3,180 m accuracy. |
| `appUsage_samsung_2025_2026_1.csv` | 34 App Usage (PRO) rows, Dec 10–16 2026, newest first. Quoted Date, Time, Latitude, Longitude, Accuracy(m). M/D/YY and HH:mm:ss, no timezone. Skip blank and descriptive footer rows. Median interval 15m 48s, largest gap over three days. |

The CSV is App Usage (PRO). A separate ActivityWatch adapter needs an actual export sample. The three files cover different years and cannot validate real overlaps. Use timestamps in the data, never filenames.

## Data rules

- Preserve observations and their origins independently of the derived track. Retain source file fingerprint, importer version, original time, timezone decision, device/provider and optional fields. Keep originals unchanged.
- Use UTC Unix milliseconds and WGS84 decimal degrees with clearly named latitude and longitude columns. Unknown accuracy stays unknown. For unzoned CSV data require an explicit timezone or fixed offset before assigning UTC. Handle ambiguous or nonexistent daylight-saving times visibly. Never silently assume the workstation zone.
- Sort chronologically. Make repeated imports safe, including renamed copies and partially overlapping exports. Keep links to all contributing sources. Collapse exact matches in the derived track. Preserve conflicting simultaneous positions and flag them instead of averaging. Avoid switching between unrelated devices. Use transactions so failed imports leave no partial data.
- Start with conservative, configurable connection gaps and respect track boundaries. Preserve native sampling density. Do not interpolate new observations into the stored data. A later photo-matching gap limit must be independent of the drawing limit.
- Document a small versioned SQLite interface, including a public `track` view with `timestamp_ms`, `latitude`, `longitude`, `altitude_m`, `accuracy_m`, `segment_id` and source identity. Index underlying timestamps. Allow read-only consumers to query a range without installing this app. Keep internal tables free to evolve.
- Design for eventual multi-million-point histories. Stream large inputs where practical and bound transfers to the renderer. Preserve full resolution for inspection and time matching. Defer elaborate caching until measured.

## How to verify

- Test all three formats with small synthetic fixtures. Cover coordinate order, timezones, duplicates, conflicts, gaps, bad records and repeat imports.
- With all three samples and an explicit CSV timezone, expect 369 input observations and 366 distinct time/position pairs before any quality filtering. Verify these separately from visible marker counts because stationary observations can coincide.
- Check map navigation, point inspection, source toggles, time filtering, gaps, offline display and database reopen. Verify CSV export and a read-only query from plain Python.
- Leave a README, reproducible launch and test commands, and a short report of what actually ran and any limits. Do not claim visual verification if it was unavailable.

## Later work, outside the first milestone

Explore a zoomable coverage timeline, source priorities, manual exclusions, overlap resolution using real trips, resampling, and creative exports. LAT can later read the public SQLite interface as an optional layer in Map and Set Location. It should show all history or a padded window around the selected media or Current Results, including photos without GPS. Use effective capture times and explicit timezone assumptions. Interpolate only between trustworthy bracketing samples within one continuous segment, never across gaps or beyond the track. Estimates remain suggestions until explicitly accepted.
