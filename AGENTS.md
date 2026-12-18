# Working on BeenThere

Read README.md and PROJECT_SPEC.md first. The handoff is an unchanged historical record. Keep implementation notes and checks in README.md and VERIFICATION.md.

## Finish every iteration

- Verify the work and commit your changes locally in Git on every iteration. Stage only the intended changes and leave unrelated user edits alone.
- Once the commit and final checks are complete, play one audible completion sound before reporting back. On Windows use `[System.Media.SoundPlayer]::new('C:\Windows\Media\Windows Notify.wav').PlaySync()` in the user's desktop session.

## Boundaries

- This repository is a standalone Python/PySide6 project. Do not edit LookAtThis, open its catalog, add runtime dependencies on its paths, or implement an integration without a new request.
- Treat original exports as private and read-only. Never commit personal observations, coordinates, database files, CSV exports, real screenshots, tile caches or local settings. Use ignored data/ for private runs. Check `git status --short --untracked-files=all` before staging.
- Keep the map usable offline. Online tiles require explicit opt-in and visible attribution. Never upload observations. Use synthetic fixtures for tests and avoid logging precise positions.
- Use the repository's .venv and pinned requirements. No system installations. In PowerShell, confirm the working directory before modifying files.

## Code map

- `beenthere/readers.py` normalizes supported records and handles explicit CSV timezones. The searchable `desktop/timezone.py` prompt preselects the system zone for confirmation. Never silently assign a timezone or infer dates from filenames.
- `beenthere/operation.py` scopes cancellation to each worker. Keep long operations interruptible, roll back pending writes, and close the cancellation window before committing. Esc must stop an active import without leaving partial data. Test with disposable databases.
- `beenthere/store.py` owns SQLite transactions, import fingerprints, source provenance, track segments, paging and export. Keep the processing package free of Qt. Maintain the v1 track view or supply an explicit migration and document interface changes.
- Preserve all valid observations, unknown accuracy, track boundaries and conflicting records. Never interpolate in storage. Any future matching threshold must be independent of drawing gaps.
- `desktop/window.py` runs I/O, SQL and track preparation on workers with separate connections. Discard stale requests. `desktop/map.py` draws the overlay and handles selection. `desktop/basemap.py` owns projection, Natural Earth assets and optional tile requests.
- `beenthere/coverage.py` computes deduplicated coverage across the full filtered interval and finds adjacent recorded days. `desktop/timeline.py` renders the bars and sends range selections to the same UTC controls as the map and export.
- `beenthere/management.py` owns atomic removal/replacement, manual exclusions and quality reports. Exclusions affect the public v1 track. The optional accuracy threshold is a view/export filter. Test edits on disposable databases, including rollback and exact matches across sources.
- `desktop/review.py` contains source and quality dialogs. `desktop/playback.py` steps through real observations and supports timestamp scrubbing. Never persist street tile consent. Keep `.local/preferences.ini` private because it contains the viewed location.
- `beenthere/index.py` indexes large histories in memory. Keep its filtering, exact deduplication, contributor order, conflict and segment rules aligned with `store._derive` and the public view. `desktop/overview.py` projects the filtered history and computes viewport markers on workers. Invalidate the cache on database changes. Playback pages must never truncate map or timeline coverage. Use `python -m examples.benchmark --synthetic 1000000` in the project venv for a disposable scale test.
- `desktop/consolidate.py` previews source priorities and activities over the whole selected interval. Keep `beenthere/consolidation.py` read-only and preserve the original conflict and exclusion boundaries. `beenthere/resample.py` streams optional regular samples only into exports. Keep estimates labeled and bracketed by observation IDs. Test priority reversal, gaps, cancellation and export counts on synthetic data.
- `desktop/export.py` is the format chooser shared by map and preview. `beenthere/exports.py` streams CSV, timed XYZ, OBJ and GeoJSON to new files. Preserve isolated points and segment breaks in every format. Keep the original CSV columns stable and test against `examples/query.py` across playback pages. `examples/export_track.py` is the Qt-free CLI. Never commit private geometry files.
- `main.py` is the entry point. The Windows launchers, BeenThere.cmd and BeenThere.exe, open the local database when present. Rebuild the executable after application changes as described in README.md. Keep the database user-selectable.

## Verification

Run `.\.venv\Scripts\python.exe -m unittest discover -s tests -v` from the project root. For UI changes launch `.\.venv\Scripts\python.exe main.py --screen DISPLAY3` and verify offline navigation, overlapping hits, source filters and UTC ranges. Use a disposable synthetic database for changes affecting writes. Check read-only consumers with examples/query.py. Document any unverified behavior.

The historical sample verification used Europe/Athens for App Usage. The three handoff samples give 369 valid observations and 366 distinct time-position pairs. The user has since removed sources. Never assume that the current database contains the samples or repopulate it without a request.

The desktop opens through `store.open_database`. Only a matching SQLite rollback error on a recognized application database warrants a recovery retry. Leave rollback journals to SQLite. Never delete one manually. Keep external queries read-only and use temporary databases for crash tests.
