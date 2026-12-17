# Verification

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
