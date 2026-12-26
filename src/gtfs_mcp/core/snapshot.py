"""Normalized per-feed SQLite snapshots (SPEC-gtfs-delegation Phase 1).

Contract (publictransport-mcp reads this file directly, no MCP round-trip for bulk):
- location: ``<gtfs-mcp data_dir>/snapshots/<safe_feed_id>.db``
- ``journal_mode=WAL``; readers are lock-free while gtfs-mcp (sole writer) refreshes
- refreshed atomically: built as ``<name>.db.tmp``, then swapped in with
  ``os.replace``; when a reader has the file open (Windows refuses the swap, and
  a leftover WAL would belong to the old file) the new contents are copied into
  it in one transaction. Readers never see half a feed
- ``_meta`` table carries ``schema_version`` + feed identity + counts, so readers
  can pin or migrate instead of guessing
- bulk ``executemany`` inserts throughout: 6M+ stop_times rows stall per-row ORM
  (the feed module's own docs warn about this)
- column names are stock GTFS file names (``stop_name``, not ``name``), so the
  reader's existing GTFS queries run unchanged against the snapshot

Every row extractor below is defensive (``.get`` + safe numeric coercion):
real-world feeds omit optional columns and ship garbage in numeric ones.
"""

import csv
import json
import logging
import os
import sqlite3
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SNAPSHOT_SCHEMA_VERSION = 1

_DDL = """
CREATE TABLE agencies(
    agency_id TEXT PRIMARY KEY,
    agency_name TEXT
);
CREATE TABLE stops(
    stop_id TEXT PRIMARY KEY,
    stop_code TEXT,
    stop_name TEXT,
    stop_lat REAL,
    stop_lon REAL,
    zone_id TEXT,
    parent_station TEXT,
    location_type INTEGER,
    wheelchair_boarding INTEGER
);
CREATE TABLE routes(
    route_id TEXT PRIMARY KEY,
    agency_id TEXT,
    route_short_name TEXT,
    route_long_name TEXT,
    route_type INTEGER,
    route_color TEXT,
    route_text_color TEXT
);
CREATE TABLE trips(
    trip_id TEXT PRIMARY KEY,
    route_id TEXT,
    service_id TEXT,
    trip_headsign TEXT,
    direction_id INTEGER,
    shape_id TEXT
);
CREATE TABLE stop_times(
    trip_id TEXT,
    arrival_time TEXT,
    departure_time TEXT,
    stop_id TEXT,
    stop_sequence INTEGER
);
CREATE TABLE calendar(
    service_id TEXT PRIMARY KEY,
    monday INTEGER, tuesday INTEGER, wednesday INTEGER, thursday INTEGER,
    friday INTEGER, saturday INTEGER, sunday INTEGER,
    start_date TEXT, end_date TEXT
);
CREATE TABLE calendar_dates(
    service_id TEXT,
    date TEXT,
    exception_type INTEGER
);
CREATE TABLE shapes(
    shape_id TEXT,
    shape_pt_lat REAL,
    shape_pt_lon REAL,
    shape_pt_sequence INTEGER
);
CREATE TABLE feed_info(
    feed_publisher_name TEXT,
    feed_publisher_url TEXT,
    feed_lang TEXT,
    feed_start_date TEXT,
    feed_end_date TEXT
);
CREATE TABLE _meta(
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

# Created after the rows are in: many times faster than keeping them up to date.
_INDEXES = """
CREATE INDEX idx_stop_times_stop ON stop_times(stop_id);
CREATE INDEX idx_stop_times_trip ON stop_times(trip_id);
CREATE INDEX idx_trips_route ON trips(route_id);
CREATE INDEX idx_trips_shape ON trips(shape_id);
CREATE INDEX idx_calendar_dates_service ON calendar_dates(service_id);
CREATE INDEX idx_shapes_id ON shapes(shape_id, shape_pt_sequence);
"""


def _f(value: Any) -> float | None:
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


def _i(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        pass
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def _s(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if text != "" else None


_Convert = Callable[[Any], Any]

# File, table, required, columns in table order.
_FILES: tuple[tuple[str, str, bool, tuple[tuple[str, _Convert], ...]], ...] = (
    ("agency.txt", "agencies", False, (("agency_id", _s), ("agency_name", _s))),
    (
        "stops.txt",
        "stops",
        True,
        (
            ("stop_id", _s),
            ("stop_code", _s),
            ("stop_name", _s),
            ("stop_lat", _f),
            ("stop_lon", _f),
            ("zone_id", _s),
            ("parent_station", _s),
            ("location_type", _i),
            ("wheelchair_boarding", _i),
        ),
    ),
    (
        "routes.txt",
        "routes",
        True,
        (
            ("route_id", _s),
            ("agency_id", _s),
            ("route_short_name", _s),
            ("route_long_name", _s),
            ("route_type", _i),
            ("route_color", _s),
            ("route_text_color", _s),
        ),
    ),
    (
        "trips.txt",
        "trips",
        True,
        (
            ("trip_id", _s),
            ("route_id", _s),
            ("service_id", _s),
            ("trip_headsign", _s),
            ("direction_id", _i),
            ("shape_id", _s),
        ),
    ),
    (
        "stop_times.txt",
        "stop_times",
        True,
        (
            ("trip_id", _s),
            ("arrival_time", _s),
            ("departure_time", _s),
            ("stop_id", _s),
            ("stop_sequence", _i),
        ),
    ),
    (
        "calendar.txt",
        "calendar",
        False,
        (
            ("service_id", _s),
            *((d, _i) for d in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")),
            ("start_date", _s),
            ("end_date", _s),
        ),
    ),
    ("calendar_dates.txt", "calendar_dates", False, (("service_id", _s), ("date", _s), ("exception_type", _i))),
    (
        "shapes.txt",
        "shapes",
        False,
        (("shape_id", _s), ("shape_pt_lat", _f), ("shape_pt_lon", _f), ("shape_pt_sequence", _i)),
    ),
    (
        "feed_info.txt",
        "feed_info",
        False,
        tuple(
            (c, _s)
            for c in ("feed_publisher_name", "feed_publisher_url", "feed_lang", "feed_start_date", "feed_end_date")
        ),
    ),
)

Progress = Callable[[float, str], None]


def _drop(path: Path) -> None:
    """Delete a database file with its WAL companions."""
    for end in ("", "-wal", "-shm", "-journal"):
        Path(f"{path}{end}").unlink(missing_ok=True)


def _read(path: Path, columns: tuple[tuple[str, _Convert], ...], seen: Callable[[int], None]) -> Iterator[tuple]:
    """Rows of one GTFS file as tuples in table order; missing columns are None."""
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        reader = csv.reader(f)
        header = [h.strip() for h in next(reader, [])]
        where = [(header.index(c) if c in header else -1, convert) for c, convert in columns]
        for n, row in enumerate(reader, 1):
            if not row:
                continue
            size = len(row)
            yield tuple(convert(row[i]) if 0 <= i < size else None for i, convert in where)
            if n % 100_000 == 0:
                seen(n)


def _timezone(feed_dir: Path) -> str | None:
    path = feed_dir / "agency.txt"
    if not path.exists():
        return None
    return next((r[0] for r in _read(path, (("agency_timezone", _s),), lambda _n: None) if r[0]), None)


def _finish(con: sqlite3.Connection, meta: dict[str, str]) -> None:
    con.executescript(_INDEXES)
    con.executemany("INSERT INTO _meta VALUES (?,?)", list(meta.items()))
    con.commit()
    con.execute("PRAGMA journal_mode=WAL")


def _meta(feed_id: str, url: str, counts: dict[str, int], timezone: str | None) -> dict[str, str]:
    return {
        "schema_version": str(SNAPSHOT_SCHEMA_VERSION),
        "feed_id": feed_id,
        "source_url": url or "",
        "written_at": datetime.now(UTC).isoformat(),
        "counts": json.dumps(counts),
        "timezone": timezone or "",
    }


def _install(tmp: Path, dest: Path) -> None:
    """Put the finished `tmp` in place of `dest`, also while readers use it."""
    if dest.exists():
        # Fold the old WAL in: its frames must never be replayed over the new file.
        old = sqlite3.connect(dest, timeout=5)
        try:
            old.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.DatabaseError as e:
            logger.info("Checkpoint of %s skipped: %s", dest.name, e)
        finally:
            old.close()
    wal = Path(f"{dest}-wal")
    if not wal.exists() or wal.stat().st_size == 0:
        try:
            os.replace(tmp, dest)
            _drop(tmp)
            return
        except PermissionError:
            pass  # open elsewhere
    logger.info("%s is in use; copying the new contents into it", dest.name)
    new = sqlite3.connect(tmp)
    old = sqlite3.connect(dest, timeout=60)
    try:
        new.backup(old)
        old.execute("PRAGMA busy_timeout=2000")
        old.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        old.close()
        new.close()
    _drop(tmp)


def build_snapshot(feed_dir: Path, feed_id: str, source_url: str, dest: Path, progress: Progress | None = None) -> dict:
    """Build the snapshot straight from the GTFS files, one row at a time.

    Memory use stays small whatever the size of the city. `progress` gets a
    fraction (0..1) and a line of text. Runs synchronously; raises on failure,
    leaving the previous snapshot untouched.
    """
    feed_dir, dest = Path(feed_dir), Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    _drop(tmp)
    present = [f for f in _FILES if (feed_dir / f[0]).exists()]
    missing = [f[0] for f in _FILES if f[2] and f not in present]
    if missing:
        raise FileNotFoundError(f"Required GTFS file(s) missing: {', '.join(missing)}")
    total = sum((feed_dir / f[0]).stat().st_size for f in present) or 1
    done = 0
    counts: dict[str, int] = {}
    con = sqlite3.connect(tmp)
    try:
        con.execute("PRAGMA journal_mode=OFF")
        con.execute("PRAGMA synchronous=OFF")
        con.executescript(_DDL)
        for name, table, _required, columns in present:

            def seen(n: int, table: str = table, before: int = done) -> None:
                if progress is not None:
                    progress(min(0.9, 0.9 * before / total), f"Reading {table}: {n:,} rows")

            seen(0)
            marks = ",".join("?" * len(columns))
            con.executemany(
                f"INSERT OR REPLACE INTO {table} VALUES ({marks})",  # noqa: S608 - names from _FILES
                _read(feed_dir / name, columns, seen),
            )
            counts[table] = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
            done += (feed_dir / name).stat().st_size
        for _name, table, _required, _columns in _FILES:
            counts.setdefault(table, 0)
        counts["shape_ids"] = con.execute("SELECT COUNT(DISTINCT shape_id) FROM shapes").fetchone()[0]
        con.commit()
        if progress is not None:
            progress(0.9, "Indexing")
        _finish(con, _meta(feed_id, source_url, counts, _timezone(feed_dir)))
    except BaseException:
        con.close()
        _drop(tmp)
        raise
    con.close()
    _install(tmp, dest)
    logger.info("Snapshot %s: %s (schema v%s)", dest, counts, SNAPSHOT_SCHEMA_VERSION)
    return {"path": str(dest), "schema_version": SNAPSHOT_SCHEMA_VERSION, "counts": counts}


def write_snapshot(feed: Any, feed_id: str, source_url: str, dest: Path) -> dict:
    """Build the snapshot from a feed already in memory (old depots, tests).

    Runs synchronously (call via ``asyncio.to_thread`` from async code).
    Returns ``{path, schema_version, counts}``. Raises on failure after
    removing the temp file (the previous snapshot, if any, is untouched).
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    _drop(tmp)

    counts: dict[str, int] = {}
    con = sqlite3.connect(tmp)
    try:
        con.executescript(_DDL)

        agencies = [(_s(a.get("agency_id")), _s(a.get("agency_name"))) for a in feed.agencies]
        con.executemany("INSERT OR REPLACE INTO agencies VALUES (?,?)", agencies)
        counts["agencies"] = len(agencies)

        stops = [
            (
                _s(s.get("stop_id")),
                _s(s.get("stop_code")),
                _s(s.get("stop_name")),
                _f(s.get("stop_lat")),
                _f(s.get("stop_lon")),
                _s(s.get("zone_id")),
                _s(s.get("parent_station")),
                _i(s.get("location_type")),
                _i(s.get("wheelchair_boarding")),
            )
            for s in feed.stops
        ]
        con.executemany("INSERT OR REPLACE INTO stops VALUES (?,?,?,?,?,?,?,?,?)", stops)
        counts["stops"] = len(stops)

        routes = [
            (
                _s(r.get("route_id")),
                _s(r.get("agency_id")),
                _s(r.get("route_short_name")),
                _s(r.get("route_long_name")),
                _i(r.get("route_type")),
                _s(r.get("route_color")),
                _s(r.get("route_text_color")),
            )
            for r in feed.routes
        ]
        con.executemany("INSERT OR REPLACE INTO routes VALUES (?,?,?,?,?,?,?)", routes)
        counts["routes"] = len(routes)

        trips = [
            (
                _s(t.get("trip_id")),
                _s(t.get("route_id")),
                _s(t.get("service_id")),
                _s(t.get("trip_headsign")),
                _i(t.get("direction_id")),
                _s(t.get("shape_id")),
            )
            for t in feed.trips
        ]
        con.executemany("INSERT OR REPLACE INTO trips VALUES (?,?,?,?,?,?)", trips)
        counts["trips"] = len(trips)

        stop_times = [
            (
                _s(st.get("trip_id")),
                _s(st.get("arrival_time")),
                _s(st.get("departure_time")),
                _s(st.get("stop_id")),
                _i(st.get("stop_sequence")),
            )
            for st in feed.stop_times
        ]
        con.executemany("INSERT INTO stop_times VALUES (?,?,?,?,?)", stop_times)
        counts["stop_times"] = len(stop_times)

        cals = [
            (
                _s(c.get("service_id")),
                _i(c.get("monday")),
                _i(c.get("tuesday")),
                _i(c.get("wednesday")),
                _i(c.get("thursday")),
                _i(c.get("friday")),
                _i(c.get("saturday")),
                _i(c.get("sunday")),
                _s(c.get("start_date")),
                _s(c.get("end_date")),
            )
            for c in feed.calendar
        ]
        con.executemany("INSERT OR REPLACE INTO calendar VALUES (?,?,?,?,?,?,?,?,?,?)", cals)
        counts["calendar"] = len(cals)

        exceptions = [
            (_s(c.get("service_id")), _s(c.get("date")), _i(c.get("exception_type"))) for c in feed.calendar_dates
        ]
        con.executemany("INSERT INTO calendar_dates VALUES (?,?,?)", exceptions)
        counts["calendar_dates"] = len(exceptions)

        shapes = [
            (
                _s(p.get("shape_id")),
                _f(p.get("shape_pt_lat")),
                _f(p.get("shape_pt_lon")),
                _i(p.get("shape_pt_sequence")),
            )
            for p in feed.shapes
        ]
        con.executemany("INSERT INTO shapes VALUES (?,?,?,?)", shapes)
        counts["shapes"] = len(shapes)
        shape_ids = len({p[0] for p in shapes if p[0]})
        counts["shape_ids"] = shape_ids

        info = feed.feed_info or {}
        con.execute(
            "INSERT INTO feed_info VALUES (?,?,?,?,?)",
            (
                _s(info.get("feed_publisher_name")),
                _s(info.get("feed_publisher_url")),
                _s(info.get("feed_lang")),
                _s(info.get("feed_start_date")),
                _s(info.get("feed_end_date")),
            ),
        )

        zone = next((_s(a.get("agency_timezone")) for a in feed.agencies if _s(a.get("agency_timezone"))), None)
        _finish(con, _meta(feed_id, source_url, counts, zone))
    except Exception:
        con.close()
        _drop(tmp)
        raise
    con.close()
    _install(tmp, dest)
    logger.info("Snapshot %s: %s (schema v%s)", dest, counts, SNAPSHOT_SCHEMA_VERSION)
    return {"path": str(dest), "schema_version": SNAPSHOT_SCHEMA_VERSION, "counts": counts}
