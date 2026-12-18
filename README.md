# BeenThere

A standalone Windows desktop app for inspecting personal KML, Google JSON, App Usage (PRO) CSV and GPS fixes from phone photos. Python and SQLite handle the history. PySide6 draws the map locally.

## Open the map

Double-click **BeenThere.exe** or use **BeenThere.cmd** to run the Python source. Each launcher opens `data\history.sqlite` when present and prefers DISPLAY3, with the primary display as fallback. On a fresh checkout, set up the environment first and use **New** to choose a new database file. **Open** selects an existing BeenThere database. Existing databases and preferences work without conversion. The SQLite v1 view remains `track`.

- Choose **Solo** on a source to see its trail up close. **Show all** restores every source. The date interval stays in effect until **Reset**.
- Drag to pan, scroll over a point to zoom, or use **+**, **−** and **Fit visible**. Small-scale count markers use colored arcs to show which sources are present. Zoom in for individual points.
- Click a point or count marker. Use **‹** and **›** in the bottom panel to inspect nearby or stationary observations. Time is UTC. Accuracy is the reported radius in meters. Red rings flag simultaneous conflicting positions.
- **From** and **Until** include both endpoints at millisecond precision. **Export…** writes the complete selected interval and checked sources to a new file, including all pages. Choose **Trail CSV** for the original columns.
- **Trail lines** toggles connections. With lines on, use **Gaps** to choose how the map and consolidation preview draw segment boundaries. **Break** is the default and leaves gaps empty. **Connect** joins consecutive fixes with solid lines. **Highlight** uses dashed amber lines across gaps. The choice is saved locally. These visual connections can span long periods, sources and isolated photo fixes. They do not change stored data, activity detection or exports.
- **Max gap → Apply** updates the database's segment IDs. The default is 30 minutes. Isolated observations remain visible.

## Update Phone Photos

1. Open or create a history database. In **Sources → Phone Photos → Settings**, choose the archive folder and a new CSV path. The default is next to the database. Choose **Save**, then **Update**. The app remembers these paths per database in the private preferences file.
2. The worker checks JPEG and HEIC/HEIF files in the folder and subfolders, skipping linked directories. Press **Esc** to cancel. The source card reports files checked, files read, GPS fixes, missing GPS, missing UTC times and errors.
3. Use **Update** again after adding photos. It checks paths, sizes and modification times, reading metadata only for new or changed files and retrying errors. Older backups added later are picked up. Deleted files retain their last fixes. A changed file with readable metadata replaces its previous result. Changes that preserve both file size and modification time require a fresh scan using a new CSV name.

The scanner prefers the EXIF GPS date and UTC time. It can also use the original capture time with an embedded UTC offset. It never uses the filename, file dates or computer timezone for the observation. Each fix is an isolated point. Photos stay untouched and the history database contains no photo paths, camera details or images.

The UTF-8 CSV contains `timestamp_utc,latitude,longitude,altitude_m,accuracy_m,relative_path` in chronological order. Timestamps end in Z. Unknown measurements are blank. Each geotagged photo with a usable time has its own row, including photos that share a fix. Join the chosen archive folder with `relative_path` (for example, `2024/06/IMG_1234.jpg`) to find the photo. A retained fix with no remaining file has one row with a blank path.

For an existing five-column CSV, choose **Phone Photos → Update** once. The scanner matches the index's hashed paths during folder enumeration and fills in relative paths without rereading unchanged photos. Files already missing at upgrade time cannot have their names recovered. Other tools can read the CSV independently. The normal CSV import is for App Usage.

Keep the CSV and its private index together. For example, `photos.csv` uses `photos_index.sqlite`. Both contain unencrypted GPS data and relative paths. The index also caches file statistics and scan results. The scanner refuses unrelated CSVs and external edits. Choose a new CSV name when changing folders. If a folder is unavailable, the previously imported source still works. **Details → Remove** leaves the CSV, index and photos alone.

The source count and SHA-256 fingerprint use distinct five-field GPS rows. Filename changes and extra copies update the CSV without rebuilding history. When GPS data changes, Update refreshes the single Phone Photos source and rebuilds track segments. As with replacement, observation IDs and the representative of an exact match may change. The CSV, index and history are separate files. If interrupted during final saving, retry Update. If the CSV and index no longer match, keep both and choose a new CSV name for a fresh scan.

## Explore the timeline

The map and **Coverage** strip show the entire UTC interval for the checked sources, across all playback pages. The total counts distinct time-position pairs. Each bar covers one of up to 100 equal intervals. Its height uses a logarithmic scale so sparse periods stay visible. A source color means one representative source contributed the points. Navy indicates a mix. Hover for the count and exact first and last times.

- Click a bar to fit its observations, drag horizontally in either direction to select an interval, or scroll over the timeline to zoom. The date fields, map and CSV export follow the selection.
- Select **Day**, **Month** or **Year** between the arrows. The arrows skip empty UTC periods and wrap around. From the full history, the right arrow opens the earliest recorded period.
- **Back** revisits earlier timeline selections. **All time** or a right-click on the strip restores the database date range. **Show all** restores hidden sources.
- Click a map point to mark its timestamp with a vertical line on the timeline.

## Large histories

- **Fit visible** fits the entire filtered interval. For large selections, click a count circle to zoom toward that group. The map recalculates groups after panning or zooming. Navy circles combine sources. Red outlines indicate conflicts. Abbreviated counts are approximate, while the point total above the map is exact.
- With up to 2,500 fixes in the viewport the detailed overlay draws individual points and uses **Gaps** for lines between consecutive observations. Denser areas show counts. The large-history overlay never joins count markers or skips over offscreen fixes to draw a line. Zoom in or narrow the time range to reveal tracks. At maximum zoom a dense cluster selects a representative observation.
- Click an individual point anywhere to load its playback page without resetting your zoom. The inspector arrows step between nearby points even across pages. Each playback page holds up to 20,000 observations. The timeline and CSV export cover all matching pages.
- The first large view builds an in-memory index on a worker. Progress appears in the status bar. The app reuses it until a database edit or reopen. Allow roughly 120 MB of index and projection arrays per million points, plus temporary working memory, page details and Qt. Close and reopen the database if another application edits it.
- Imports report file number, processed records, percentage of input bytes read and segment rebuilding progress. Buffered parsing can read ahead. Wait for the save to finish before closing the app.

## Playback and saved views

**Play** advances at 1, 2, 5, 10 or 20 recorded points per second. It skips waiting through gaps and never invents intermediate positions. The turquoise marker follows the active observation and its segment is highlighted. The map pans if the point moves out of view. Select **Solo** or a timeline bar to see a journey up close.

- Drag the playback slider to scrub by observation, or hold **Shift** and drag across the coverage strip to seek the nearest recorded timestamp on this page. The arrows flanking the slider step by one observation. Playback and stepping cross page boundaries automatically.
- When you close the app it remembers window geometry, line visibility, calendar unit and speed. For the last database with the same sources and timezones, it also restores the map center, zoom, source selection, UTC range, page and accuracy limit. The launcher prefers DISPLAY3. Street tiles always require opt-in.
- These private settings, including the viewed location and database path, are stored in the ignored `.local/preferences.ini`. Close the app and remove that file to reset preferences.

## Manage and review data

- Choose **Details** beside a source for the full import range, fingerprint, importer version, device and track counts, accuracy, warnings and rejected records. New imports store rejected fields, reason and input record number. Legacy imports only have aggregate warnings. Record numbers count parsed candidates from one, skipping headers, blanks and recognized footers.
- **Remove** deletes that source's database records after confirmation. **Replace** accepts a corrected export or a new interpretation of the same CSV. A failed replacement rolls back the transaction. A successful replacement is a new import and may change which source represents an exact match. Keep a database backup before removing or replacing a source. The input files are never modified.
- **Max accuracy** hides observations whose reported radius exceeds the meter limit. Unknown accuracy remains eligible. **Clear** restores all radii. This filter affects the map, playback, timeline, period navigation, issue queries and CSV export. It leaves the public SQLite view unchanged.
- Select a point and choose **Exclude** to hide that time and position across all exact matches, including from the public track. **Review → Excluded** restores it. Excluding a point retains the imported observations. Removing its last source also removes its exclusion unless a replacement still contains the exact match.
- **Review → Jumps** estimates great-circle speed between consecutive fixes within one segment. Adjust the default 250 km/h threshold to suit the journey. Flags are suggestions and do not alter the track. **Conflicts** shows distinct positions recorded at the same millisecond. Both reports respect the current filters.
- **Overlaps** compares source date spans across the database. A shared interval alone does not establish that both devices recorded the same trip. **Show on map** selects the two sources and the common time range, clearing the accuracy limit. **Excluded** is also database-wide so hidden points remain recoverable.

## Consolidate history

Choose sources and a UTC interval on the main map, then click **Consolidate**. The offline preview respects the accuracy filter and manual exclusions. It leaves the imported records, public SQLite track and main window export unchanged.

1. Put the most trusted source first by dragging or using the arrows. The initial order follows import order. The app remembers the last successfully previewed order locally for each set of source files.
2. Set **Match within** and click **Build preview**. Each lower-priority fix is set aside if a retained higher-priority fix is within the time window in either direction. The default is 30 seconds. Set it to zero for exact timestamps. Distance is reported for review and does not determine the winner. Repeated identical fixes in one source count separately as repeats.
3. Choose **Overlaps** in the table to inspect the nearest preferred fix and the alternative. Review large separations before exporting. A wide time window can hide genuine movement. Select an activity to focus its route, **Full preview** to zoom out or **View original interval** to return to the original observations on the main map.
4. Choose **Trail**, **Activities** or **Overlaps** under **Export preview**. Trails support all formats below. Activity and overlap reports use CSV. Each export covers the full preview interval across all table pages. Press **Esc** to stop a build or export.

The default stop requires at least three fixes within 100 m of the first over at least 10 minutes. A **Cluster** stays within the radius with too little evidence for a stop. A **Point** is isolated. Trips share endpoints with adjoining stops. These are estimates based on recorded positions. GPS noise can inflate path lengths and sparse recording can miss stops. The default maximum gap is 30 minutes, capped by the database drawing limit. Source, device and track changes, conflicts, fully excluded timestamps and longitude jumps over 180° also break the path.

Trail CSVs default to **Original fixes**. Set **Sample every** to a positive number of seconds to export regular samples. Each continuous run starts at its first fix and retains its last fix even between ticks. Intermediate off-grid fixes are omitted. Gaps over **Max interpolation** (default 300 seconds) start a new run. Estimates use linear interpolation between adjacent fixes within a segment and include both observation IDs. The `sample_kind` column distinguishes `observed` from `interpolated`. The app shows the expected row count before writing. Activity detection always uses recorded fixes.

## Export trails for other tools

Use **Export…** on the main map for recorded positions with the current source, date and accuracy filters. For priority rules or resampling, use **Consolidate → Trail → Export…**. Select a format and choose a new filename. The app writes locally and refuses to replace an existing file.

| Format | Use | Contents |
| --- | --- | --- |
| Trail CSV | Analysis and provenance | Original v1 columns. Consolidated trails add sample kind and interpolation references. |
| Timed XYZ CSV | Animated routes in Houdini, TouchDesigner or Python | Scene coordinates, timing, WGS84 positions, source and observation IDs, accuracy, sample kind, interpolation references and segment IDs. |
| Wavefront OBJ | Static curves | One open polyline per continuous segment. Single fixes use point primitives. Group names include segment and source IDs. A comment before each estimated vertex gives its time and bracketing IDs. Some importers skip isolated points or comments. |
| GeoJSON | Geographic tools | A FeatureCollection with longitude, latitude lines and isolated points. Each feature has a segment ID, source ID and zero-based part number. Times, altitudes, accuracy, conflicts, sample kinds and observation IDs are arrays in coordinate order. Long paths split every 4,096 fixes. Each subsequent part includes the previous endpoint for continuity. |

For animation, map `x`, `y`, `z` to position, group rows by `segment_id` and preserve file order. Drive playback with `elapsed_s` for the whole interval including gaps or `segment_s` for each curve starting at zero. For example, multiply seconds by 24 for frames at 24 fps. Never draw across different segment IDs. A resampled track may have a shorter last step.

- **Local plane** places the first fix at X = Z = 0. Positive X is east, Y is altitude and positive Z is south. The flat approximation scales longitude by the cosine of the first latitude. Use it for a local trip. Changing the first point changes the origin.
- **Globe** puts the Earth’s center at zero. Positive Y points north, positive Z toward Greenwich on the equator and positive X toward 90° east. Choose kilometres for world views. Both layouts use a spherical radius of 6,371 km. Geometry uses zero height for missing altitude. Missing measurements remain empty in CSV and null in GeoJSON.
- XYZ and OBJ use metres or kilometres per scene unit. The original `altitude_m` and `accuracy_m` stay in metres. The files are private location data even when they omit source names.

For a scriptable equivalent of the main map export, run from the project root. Supply ISO timestamps with a timezone and an unused output path. Repeat `--source ID` to select specific sources and use `--accuracy 100` to filter by reported radius. The database opens read-only and the example runs without Qt.

```powershell
.\.venv\Scripts\python.exe -m examples.export_track .\data\history.sqlite .\data\route.csv 2026-12-01T00:00:00Z 2026-12-16T23:59:59.999Z --format xyz
.\.venv\Scripts\python.exe -m examples.export_track .\data\history.sqlite .\data\globe.obj 2026-12-01T00:00:00Z 2026-12-16T23:59:59.999Z --format obj --layout globe --km
```

## Set up and run in PowerShell

Run from the repository root. This workspace already has a local `.venv`. The development machine had Python 3.13.14, 3.12.11 and 3.10.17 installed. The app was tested on 64-bit CPython 3.12.11. The pinned dependencies include Qt Essentials, NumPy for large views, a streaming JSON reader, a defensive XML reader and IANA timezone data.

```powershell
# Fresh checkout with uv and Python 3.12 already installed
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt

# Launch with an empty window, or supply an existing database
.\.venv\Scripts\python.exe main.py
.\.venv\Scripts\python.exe main.py .\data\history.sqlite --screen DISPLAY3

# Run the synthetic tests, including the offscreen Qt window
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Optional performance checks. The first is read-only. The second uses temporary files.
.\.venv\Scripts\python.exe -m examples.benchmark --database .\data\history.sqlite
.\.venv\Scripts\python.exe -m examples.benchmark --synthetic 1000000
```

If using a regular Python 3.12 installation with pip, replace the two uv commands with `python -m venv .venv` and `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`. Activation is optional. No Qt SDK, WebEngine, JavaScript, web server or separate application is required.

### Build BeenThere.exe on Windows

Run these commands from the project root after creating the virtual environment. Close any running copy of BeenThere.exe before rebuilding.

```powershell
uv pip install --python .venv\Scripts\python.exe -r requirements-build.txt
.\.venv\Scripts\python.exe -m PyInstaller --distpath . BeenThere.spec
```

The executable includes Python, Qt, timezones and the offline map. It can run on its own in a writable folder. It looks for `data\history.sqlite` and saves `.local\preferences.ini` beside the executable. Neither file is bundled. Rebuild after source changes to update the executable. Git ignores the generated binary.

For Python scripts that import the processing package directly, use `from beenthere import store` and the same module names as before. The standalone SQLite reader needs no changes.

## Import and privacy

**Import** accepts several files in one transaction. File contents are identified by SHA-256. A renamed copy is skipped. Overlapping but different files retain their own raw observations. A malformed file or a file with no valid observations rolls back the batch. For partially valid files, the source card summarizes rejected rows and warnings. Hover over the date for the exact UTC range or over a shortened filename for its full name.

| Input | Interpretation |
| --- | --- |
| KML | Pair `when` and `gx:coord` by index inside each track. Read longitude, latitude, optional altitude and explicit time offset. |
| Google JSON | Stream `locations`. Use the location's own ISO timestamp, E7 coordinates, source, device tag and optional accuracy and altitude. |
| App Usage CSV | Quoted Date, Time, Latitude, Longitude, Accuracy(m). Use M/D/YY and 24-hour time. Ignore descriptive footer rows. |

For CSV import and replacement, the searchable timezone menu preselects the computer's current timezone. Confirm it or choose the zone where the timestamps were recorded. Type a city name to search all installed IANA zones, select a fixed offset or type one such as `+02:00`. If Windows has no matching IANA name, the dialog offers the current fixed offset. Use a named zone for historical daylight-saving rules. Import files with different zones separately. Ambiguous and nonexistent times are rejected with a warning. Existing imports retain their timezone decisions.

### Stop an operation

Press **Esc** in the app or use **Cancel · Esc** in the status bar during an import, export, database edit or view query. The status shows the file being checked, record counts during large imports and track rebuilding. Cancellation rolls back the entire pending batch. Wait for the cancellation message before retrying. Cleanup of a large transaction may take time. A write that has entered its final commit can no longer be cancelled.

Esc also pauses playback, closes a report and cancels its query, or stops pending street tile requests by switching back to offline mode. If you cancel a map query, choose **Reload view** or change the filters. Cancelled exports remove the incomplete new file. The shortcut acts within this running version of the app.

By default the map uses a coordinate grid and bundled [Natural Earth](https://www.naturalearthdata.com/) land and populated places. These are generalized shapes and labels for orientation. The [public domain](https://www.naturalearthdata.com/about/terms-of-use/) assets under `desktop/assets` are gzipped polygon rings and city records derived from the [1:50m GeoJSON files](https://github.com/nvkelso/natural-earth-vector/tree/master/geojson). Street detail requires selecting **Street map** and confirming the prompt.

Online tiles are © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). Requests reveal the viewed area and IP address to the provider. The app requests visible tiles on demand and uses a local Qt HTTP disk cache under the application cache directory. See the [tile usage policy](https://operations.osmfoundation.org/policies/tiles/). There is no bulk download, remote script, observation upload, telemetry or reverse geocoding.

The SQLite file and exports are unencrypted. Store them privately. The database is self-contained after import. Back it up with the app closed. The original inputs are only read. Keep private files and settings in the ignored `data\` directory or outside the repository.

### Opening after an interruption

If the app or computer stopped during a write, keep the database and its `-journal` file together. Open the database in the desktop app with write access to the files and folder. SQLite uses the journal to undo unfinished work and preserve the last committed state. Never delete the journal manually. The read-only Python example cannot perform recovery. After reopening, you can retry the interrupted import.

## SQLite interface v1

The application ID is `0x4C484953` and `PRAGMA user_version` is 1. Read the public `track` view with a read-only URI. The example uses only the Python standard library. Omit `--count` to print the rows.

```powershell
python .\examples\query.py .\data\history.sqlite 2015-01-01T00:00:00Z 2027-01-01T00:00:00Z --count
```

| Column | Meaning |
| --- | --- |
| `timestamp_ms` | Indexed underlying UTC Unix milliseconds |
| `latitude`, `longitude` | WGS84 decimal degrees |
| `altitude_m`, `accuracy_m` | Nullable meters. Missing values remain NULL. |
| `segment_id` | Draw a separate curve for each ID, ordered by time. IDs can change after imports, gap changes or source filtering. |
| `source_id`, `source_name`, `observation_id` | Representative source and observation, chosen by first import and file order |
| `source_ids` | JSON array of all contributing source IDs |
| `conflict` | 1 for different positions at the same instant, otherwise 0 |
| `device`, `provider` | Optional device tag and provider from the representative observation |

The view collapses exact time, latitude and longitude matches. Raw metadata remains in the internal tables. Track segments break at source, device and native track changes, long gaps, longitude jumps over 180°, fully excluded timestamps and both sides of a conflict. No averaging or interpolation occurs. The filtered map and export choose representatives after applying the checked sources and accuracy limit. The public view includes every source and honors persistent manual exclusions. The extra internal rejection and exclusion tables are created transactionally on import or management edits. Existing v1 databases open without migration.

## Implementation and limits

- `beenthere/` contains the Qt-independent importers, SQLite access, source management, quality reports, segmentation, paging and CSV writer. `desktop/` contains the Qt thread pool, playback, review dialogs, window, map and tile client. Background tasks own their connections. Generation numbers discard old view results.
- JSON and CSV stream. KML holds one track's elements at a time. Full-resolution export streams every matching row. Imports, exclusions and gap changes rebuild segments. Filtered exports and reports may still scan earlier observations.
- The display uses Web Mercator with latitude clipped near ±85.05°. The desktop index keeps double precision coordinates and millisecond times. SQLite retains full metadata, and the standalone query example still requires only the Python standard library.
- [PROJECT_SPEC.md](PROJECT_SPEC.md) preserves the handoff. [Verification notes](VERIFICATION.md) describe the checks run so far.
