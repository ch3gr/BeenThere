# Verification

## Trail labels

The desktop uses Trail for map lines, exclusions and exports. The export API still accepts Track and SQLite still exposes the v1 track view. All 64 synthetic tests passed. A native launch on DISPLAY3 with temporary settings passed offline navigation, overlapping hits, source filters, UTC range and consolidated export checks. The local executable contains the updated map and export labels.

## BeenThere on Windows

All 64 tests passed in the working directory and in a temporary checkout of the staged changes. Built BeenThere.exe with the project virtual environment. Checked its Windows product name, file description and original filename. Launched a copy in a temporary directory with a synthetic v1 database created before the rename. The window title was BeenThere. The app opened the default database, saved the view beside the executable and exited normally. The standard-library reader returned all three records. SQLite integrity and foreign-key checks passed.

Launched main.py --screen DISPLAY3 from a disposable source copy. Native Qt tests on DISPLAY3 verified offline navigation, overlapping hits, source visibility and UTC ranges. The suite checks the title, header, database actions, import caption and OBJ header. File picker calls were mocked. No street tiles were requested. The App Usage footer text and SQLite application ID remain unchanged for compatibility.

## Relative photo paths

All 62 tests passed on Windows. Recreated a five-column photo CSV and matching hash-only index in a temporary directory. Verified that cancellation rolled back the schema change and preserved the CSV. The next update recovered paths for present files without opening their image data or replacing the history source. A subsequent unchanged scan skipped CSV generation.

Synthetic tests covered JPEG and HEIC paths, matching filenames in separate folders, Unicode, commas, missing files, renames and multiple photos with one GPS fix. The CSV kept distinct photo references while the history database held one observation for the shared fix. Checked the settings text, offline zoom and fit, overlapping points, source visibility and UTC filtering on DISPLAY3. The read-only query returned three expected GPS fixes. SQLite integrity and foreign-key checks passed. The personal archive and index were not migrated during testing.

## Gap display modes

All 60 tests passed on Windows. The Qt pixel test checks solid, absent and dashed amber connections in both map renderers, including the Track lines switch and nonconsecutive overview ranks. Tests also cover saved mode restoration and the consolidation preview.

Launched `main.py --screen DISPLAY3`. Inspected all three modes on the offline map with a separate five-point synthetic database containing a two-hour gap. Checked overlapping hits, zoom, fit, source visibility and UTC filtering on DISPLAY3. The read-only query returned five records. SQLite integrity and foreign-key checks passed.

## Phone Photos

On Windows with the project Python 3.12.11 environment, all 59 tests passed. Synthetic JPEG and HEIC files exercised GPS UTC and offset capture times, missing zones, optional measurements, unreadable files, backfills, changed files, renamed copies, retained missing files and zero metadata reads on repeat scans. Checks covered output protection, independent database copies, conflicts, exclusions, cancellation during scan and rebuild, and rollback on a simulated CSV replacement failure.

Launched `main.py --screen DISPLAY3` without a database. With a disposable database on DISPLAY3, inspected the rendered source card and settings and used Qt tests to check overlapping points, source visibility and UTC filtering offline. The suite also checked pan, zoom, fit, first-source setup, update and saved paths. The desktop automation helper could not connect, so the checks used Qt directly. The native Windows file pickers were not exercised.

The standard-library query with site packages disabled returned all three synthetic photo fixes. SQLite integrity and foreign-key checks passed. No personal archive or existing history database was used. Large archive performance and recovery from a crash between the separate file commits remain unverified.

## Creative exports

The 51-test suite passed on Windows. The synthetic checks cover the map and consolidated export paths, XYZ timing and scale, globe geometry, source and accuracy filtering, resampling with unknown altitude, segment breaks, singletons, multipart GeoJSON, cancellation and protection against overwrites.

On DISPLAY3, selected one source and a seven-day interval on the offline map. Verified the format dialog and exported 34 fixes to timed XYZ CSV, globe OBJ and GeoJSON using temporary files. Checked their timestamps, vertex and segment counts or feature sizes against the map. In a separate read-only run, compared all four formats over 31,000 points with the public SQLite query. The two CSVs and GeoJSON matched ordered timestamps and segment IDs, allowing for shared GeoJSON endpoints. Every OBJ index was present in order and each primitive stayed in one segment. The command-line XYZ export also matched 85 timestamps and segment IDs from the plain Python query.

No private exports were retained. Checks used Python readers and the desktop app. Importing the files in Houdini or TouchDesigner remains unverified.

## Consolidation

On DISPLAY3 the read-only preview covered 1,217,708 eligible fixes across three sources. The default 30-second tolerance retained all of them. A one-hour test window set aside one fix. The comparison map showed both positions and reversing priority changed the preferred source. Also checked trip selection and Esc cancellation in the modal preview. The wider window was a test of the controls. The data did not provide a dense overlapping trip for validating the matching policy.

The 45-test suite passed, including synthetic overlaps, simultaneous conflicts, exclusions, source order persistence, stationary clusters, stop and trip boundaries, interpolation and cancellation. The desktop export test confirmed a 10-row resampled CSV across two trips while only one trip was focused. Export checks used temporary synthetic data. Detected activities have not been compared against a manually labeled journey.

## Large histories

On Windows, tested a personal database with 1,217,708 distinct points using read-only queries. Checked all 100 timeline bins, the total segment and conflict counts, all 40,000 point records from playback pages 1 and 60, and a final 24-hour interval with a 1,000 m limit against the original SQLite queries. The map overview covered every point. Verified cluster zoom, panning to a detailed viewport and cross-page selection on DISPLAY3. Synthetic tests also cover filtered duplicates, exclusions, conflict flags, cache invalidation and nearby points across pages.

Single-run timings in this workspace are indicative. The new first view took 4.63 s including index construction, then 0.08 s for world grouping. The old first page and timeline queries together took 1.60 s and displayed only the first 20,000 points.

| Operation | Earlier implementation | Indexed desktop |
| --- | ---: | ---: |
| Page 60 | 4.76 s | 0.20 s |
| Last 24 hours with 1,000 m limit | 12.83 s | 0.17 s |
| Synthetic million-row CSV import, including segment rebuild | 68.6 s | 55.3 s |

Page and filter timings exclude the initial build. The new measurements include preparing the selected playback page and timeline. Import timings used separate new databases and the same generated CSV. Run the benchmark commands in README.md to measure the current version. Larger histories and lower-memory systems may have different performance.

## Interrupted SQLite writes

Reproduced SQLite error 776 (`SQLITE_READONLY_ROLLBACK`) on an interrupted transaction. Checked recovery on a copy before opening the original. The recovered database passed integrity and foreign-key checks and contained zero sources following the user's removals. Verified a subsequent read-only open. Synthetic tests interrupt a writer process after it spills dirty pages, check recovery after source removal and with committed observations present, and verify that an unrelated application database is left untouched.

## Import timezone and cancellation

Verified the Windows dialog on DISPLAY3 with Europe/Bucharest preselected. The installed catalog listed 598 named zones and 105 suggested fixed offsets. The prompt requires confirmation. Tested Esc after the status bar reached 5,000 records in the second file of a synthetic batch with a 100,000-row CSV. Neither file remained in the disposable database, and a subsequent import succeeded. The existing personal database was not used for cancellation tests.

Additional tests cover invalid and custom timezone choices, cancellation during SQLite execution, source replacement and CSV export, late cancellation after commit, playback and filter reload.

## Source management, quality and playback

Verified the offline Windows window on DISPLAY3 against the existing database using read-only queries. Playback moved the selected point and highlighted the KML segment. The 1,000 m limit reduced the count from 366 to 365, retaining observations without reported accuracy. Checked source details and all four review categories. The original samples do not test overlapping histories.

Synthetic databases cover replacement rollback, stale source protection, removal and reimport, rejected record details, exclusions and restoration across shared points, v1 compatibility, filtered CSV and public track behavior, jumps, overlaps and conflicts. Qt tests exercise playback, stepping across pages, scrubbing, review actions and private settings on reopen. Calendar tests include leap February, year jumps and periods hidden by accuracy. Large database performance remains unmeasured.

## Coverage timeline

Verified the offline Windows UI on DISPLAY3 with the existing database. The overview showed three populated bars with 7, 325 and 34 points. Clicking the middle bar focused all 325 KML points. The next recorded day skipped to 2026, Back returned to the KML interval and All time restored 366 points. The database schema stayed at v1.

The suite now has 11 synthetic tests. New coverage includes sparse days and wraparound, UTC midnight and millisecond boundaries, deduplication and conflicting positions, source toggles, multiple map pages, reverse dragging, wheel zoom, inspection markers and range history.

## First milestone

Windows, 2026-12-17. Python 3.12.11, PySide6 Essentials 6.12.1, SQLite 3.49.1.

| Local input | Accepted | Exact duplicates | Rejected | Distinct points |
| --- | ---: | ---: | ---: | ---: |
| KML | 328 | 3 | 0 | 325 |
| Google JSON | 7 | 0 | 0 | 7 |
| App Usage CSV, Europe/Athens | 34 | 0 | 0 | 34 |
| Total | 369 | 3 | 0 | 366 |

- Verified the copied handoff by SHA-256. Created an independent local database. Rendered the KML alone, then imported the remaining two files. Reimporting the three inputs added zero sources.
- Checked the actual offline Windows window on DISPLAY3, including the combined overview, a focused KML track, coincident-point inspection, zoom, source selection and a one-point time range. Count markers covered 332 and 34 observations. At the 30-minute threshold there were 15 segments and no simultaneous conflicts. The 3,180 m accuracy record remained in the data.
- SQLite integrity and foreign-key checks passed. The plain Python example with site packages disabled returned 366 rows. Compared a temporary CSV export against the query by timestamp, position and segment for every row.
- Eight synthetic tests cover parsing, timezone handling, DST, overlap and conflicts, rollback, renamed imports, device and track boundaries, gaps, export, database reopen after removing input fixtures, actual Qt wheel and drag events, fit, inspection, source toggles and stale requests.
- The user verified online street tiles on Windows. Automated checks stay offline. Real overlapping exports and million-point scale remain untested. No LookAtThis integration was attempted.
