# First milestone verification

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
- Online street tiles were left off during verification to avoid disclosing the viewed area. Real overlapping exports and million-point scale remain untested. No LookAtThis integration was attempted.
