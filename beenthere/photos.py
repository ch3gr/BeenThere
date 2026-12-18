"""Incremental photo scan with a path-aware CSV and a GPS-only history feed."""
from contextlib import closing, contextmanager
import csv
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
import struct
from tempfile import TemporaryDirectory

from PIL import Image
from PIL.ExifTags import Base, GPS, IFD
from pillow_heif import register_heif_opener

from . import APP_NAME
from .operation import checkpoint, current, finish
from .readers import number, sample

GPS_COLUMNS = ("timestamp_utc", "latitude", "longitude", "altitude_m", "accuracy_m")
COLUMNS = (*GPS_COLUMNS, "relative_path")
EXTENSIONS = {".jpg", ".jpeg", ".heic", ".heif"}


def _coordinate(dms, ref, positive, negative):
    degrees, minutes, seconds = map(number, dms)
    if ref not in (positive, negative) or degrees < 0 or not (0 <= minutes < 60 and 0 <= seconds < 60):
        raise ValueError("Invalid GPS coordinate")
    value = degrees + minutes / 60 + seconds / 3600
    return value if ref == positive else -value


def _instant(gps, exif):
    try:
        date = datetime.strptime(gps[GPS.GPSDateStamp], "%Y:%m:%d")
        h, m, s = map(number, gps[GPS.GPSTimeStamp])
        if h.is_integer() and m.is_integer() and 0 <= s < 60:
            return date.replace(hour=int(h), minute=int(m), tzinfo=UTC) + timedelta(seconds=s)
    except (KeyError, ValueError, TypeError, OverflowError):
        pass
    try:
        capture = exif[Base.DateTimeOriginal]
        offset = exif[Base.OffsetTimeOriginal]
        local = datetime.strptime(capture + offset, "%Y:%m:%d %H:%M:%S%z")
        digits = str(exif.get(Base.SubsecTimeOriginal, "")).strip()
        if digits.isdecimal():
            local = local.replace(microsecond=int(digits[:6].ljust(6, "0")))
        return local.astimezone(UTC)
    except (KeyError, ValueError, TypeError, OverflowError):
        return None


def _measurement(value):
    try:
        result = number(value)
        return result if result >= 0 else None
    except (ValueError, TypeError, ArithmeticError):
        return None


def read_fix(path):
    with Image.open(path, formats=("JPEG", "HEIF")) as image:
        tags = image.getexif()
        gps = tags.get_ifd(IFD.GPSInfo)
        if (GPS.GPSLatitude not in gps or GPS.GPSLongitude not in gps
                or gps.get(GPS.GPSStatus) == "V"):
            return "no_gps", None
        lat = _coordinate(gps[GPS.GPSLatitude], gps[GPS.GPSLatitudeRef], "N", "S")
        lon = _coordinate(gps[GPS.GPSLongitude], gps[GPS.GPSLongitudeRef], "E", "W")
        instant = _instant(gps, tags.get_ifd(IFD.Exif))
        if instant is None:
            return "no_time", None
        alt = _measurement(gps.get(GPS.GPSAltitude))
        if alt is not None and gps.get(GPS.GPSAltitudeRef) in (1, b"\x01"):
            alt = -alt
        timestamp = instant.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        fix = sample(timestamp, lat, lon, alt, _measurement(gps.get(GPS.GPSHPositioningError)))
        return "ok", (timestamp, *fix[1:5])


@dataclass
class Scan:
    path: Path
    digest: str = ""
    gps_digest: str = ""
    count: int = 0
    checked: int = 0
    read: int = 0
    no_gps: int = 0
    no_time: int = 0
    errors: int = 0


def _files(folder):
    with os.scandir(folder) as entries:
        for entry in entries:
            checkpoint()
            if entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                yield from _files(entry.path)
            elif entry.is_file(follow_symlinks=False) and Path(entry.name).suffix.lower() in EXTENSIONS:
                yield entry


def _scan(db, folder, report):
    register_heif_opener()
    db.execute("CREATE TEMP TABLE seen(key BLOB PRIMARY KEY) WITHOUT ROWID")
    changed = False
    for entry in _files(folder):
        report.checked += 1
        if report.checked % 100 == 1:
            checkpoint(f"Checking photos · {report.checked:,} found · {report.read:,} new or changed")
        key = sha256(os.fsencode(os.path.normcase(entry.path))).digest()
        db.execute("INSERT OR IGNORE INTO seen VALUES(?)", (key,))
        try:
            stat = entry.stat()
            identity = (key, stat.st_size, stat.st_mtime_ns)
            cached = db.execute("SELECT status,relative_path FROM files WHERE key=? AND size=? AND modified=?",
                                identity).fetchone()
            if cached:
                status, old_path = cached
                if status == "ok":
                    relative = Path(entry.path).relative_to(folder).as_posix()
                    if relative != old_path:
                        db.execute("UPDATE files SET relative_path=? WHERE key=?", (relative, key))
                        changed = True
            else:
                report.read += 1
                status, fix = read_fix(entry.path)
                relative = Path(entry.path).relative_to(folder).as_posix() if fix else None
                db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (*identity, status, *(fix or (None,) * 5), relative))
                changed = True
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError, SyntaxError,
                IndexError, struct.error, Image.DecompressionBombError):
            # Retry unreadable files next time. Keep any earlier successful fix.
            report.errors += 1
            continue
        report.no_gps += status == "no_gps"
        report.no_time += status == "no_time"
    # Keep historical fixes, but never point a consumer at a missing file.
    missing = db.execute("""UPDATE files SET relative_path=NULL WHERE relative_path IS NOT NULL
                            AND key NOT IN (SELECT key FROM seen)""").rowcount
    return changed or missing > 0


class _GPSDigest:
    """Hash the original five-column CSV, independent of photo names and copies."""
    def __init__(self):
        self.hash = sha256()

    def write(self, text):
        self.hash.update(text.encode("utf-8"))


def _write_csv(db, stream, report):
    writer = csv.writer(stream)
    writer.writerow(COLUMNS)
    gps = _GPSDigest()
    canonical = csv.writer(gps)
    canonical.writerow(GPS_COLUMNS)
    report.count = 0
    previous = None
    # Sort missing paths last so a renamed photo leaves no extra blank row.
    for row in db.execute("""SELECT utc,lat,lon,alt,accuracy,relative_path FROM files
                            WHERE status='ok' ORDER BY 1,2,3,4,5,relative_path IS NULL,6"""):
        checkpoint()
        fix = row[:5]
        if fix != previous:
            canonical.writerow(fix)
            report.count += 1
            previous = fix
        elif row[5] is None:
            continue
        writer.writerow(row)
    report.gps_digest = gps.hash.hexdigest()


def _digest(path):
    digest = sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            checkpoint()
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def prepare(folder, output):
    """Stage an update for a consumer. Publish only after it accepts the CSV."""
    folder, output = Path(folder).resolve(strict=True), Path(output).absolute()
    if not folder.is_dir() or output.suffix.lower() != ".csv" or output.is_symlink():
        raise ValueError("Choose a photo folder and a CSV output file.")
    index = output.with_name(output.stem + "_index.sqlite")
    root = sha256(os.fsencode(os.path.normcase(folder))).digest()
    report = Scan(output)
    if index.is_symlink() or (output.exists() and not index.exists()):
        raise ValueError("Choose a new CSV name. Existing files are protected.")
    with closing(sqlite3.connect(index)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM sqlite_master").fetchone():
            db.execute("PRAGMA application_id=0x50484F54")
            db.execute("CREATE TABLE archive(root BLOB, digest TEXT, count INTEGER, gps_digest TEXT)")
            db.execute("INSERT INTO archive VALUES(?, '', 0, NULL)", (root,))
            db.execute("""CREATE TABLE files(key BLOB PRIMARY KEY, size INTEGER, modified INTEGER,
                       status TEXT, utc TEXT, lat REAL, lon REAL, alt REAL, accuracy REAL,
                       relative_path TEXT) WITHOUT ROWID""")
        if db.execute("PRAGMA application_id").fetchone()[0] != 0x50484F54:
            raise ValueError("The scan index name is already in use. Choose a new CSV name.")
        owner, report.digest, report.count = db.execute("SELECT root,digest,count FROM archive").fetchone()
        if owner != root:
            raise ValueError("This CSV belongs to another folder. Choose a new CSV name.")
        if output.exists() and _digest(output) != report.digest:
            raise ValueError(f"The CSV was edited outside {APP_NAME}. Choose a new CSV name.")
        if operation := current():
            db.set_progress_handler(operation.cancelled.is_set, 1000)
        # Backfill paths by matching the original hashed keys during enumeration.
        # The schema change is in the same transaction as the scan.
        if not any(row[1] == "relative_path" for row in db.execute("PRAGMA table_info(files)")):
            db.execute("ALTER TABLE files ADD COLUMN relative_path TEXT")
            db.execute("ALTER TABLE archive ADD COLUMN gps_digest TEXT")
        report.gps_digest, = db.execute("SELECT gps_digest FROM archive").fetchone()
        changed = _scan(db, folder, report)
        if not changed and report.gps_digest and output.exists():
            yield report
            return
        checkpoint("Preparing photo GPS data…")
        with TemporaryDirectory(dir=output.parent) as stage:
            report.path = Path(stage) / output.name
            with report.path.open("w", encoding="utf-8", newline="") as stream:
                _write_csv(db, stream, report)
            digest = _digest(report.path)
            previous = report.digest
            report.digest = digest
            db.execute("UPDATE archive SET digest=?, count=?, gps_digest=?",
                       (digest, report.count, report.gps_digest))
            db.set_progress_handler(None, 0)
            yield report
            checkpoint("Saving photo GPS data…")
            if output.exists() and _digest(output) != previous:
                raise ValueError("The output CSV changed during the scan. Update cancelled.")
            finish()
            if digest != previous or not output.exists():
                report.path.replace(output)
            report.path = output


def fixes(stream, _zone):
    rows = csv.reader(stream, strict=True)
    if tuple(next(rows, [])) != COLUMNS:
        raise ValueError("Invalid photo GPS header.")
    previous = None
    track = 0
    for row in rows:
        checkpoint()
        if len(row) != len(COLUMNS):
            raise ValueError("Invalid photo GPS row.")
        fix = row[:5]
        if fix != previous:
            track += 1
            yield sample(*fix, track=track)
            previous = fix
