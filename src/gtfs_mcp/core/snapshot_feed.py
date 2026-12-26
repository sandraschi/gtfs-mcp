"""A city's timetable, read on demand from its snapshot file.

Answers the same questions as ``GTFSFeed`` (which holds everything in memory
and needed several GB for Vienna) with indexed SQLite queries. Connections are
opened per call and closed again, so an idle server never blocks a refresh.
"""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from functools import cached_property
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_COUNTED = ("agencies", "stops", "routes", "trips", "stop_times", "calendar", "calendar_dates", "shapes")


def _seconds(text: str | None) -> int | None:
    """Seconds of the service day; GTFS hours may pass 24 (25:30:00)."""
    try:
        parts = [int(p) for p in str(text or "").split(":")]
    except ValueError:
        return None
    if len(parts) < 2:
        return None
    return parts[0] * 3600 + parts[1] * 60 + (parts[2] if len(parts) > 2 else 0)


def _date(text: str | None) -> date | None:
    try:
        return datetime.strptime(str(text or ""), "%Y%m%d").date()
    except ValueError:
        return None


class SnapshotFeed:
    """Read-only view of ``<data_dir>/snapshots/<feed>.db``.

    One instance describes one build of the file; a refresh makes a new one.
    """

    loaded = True

    def __init__(self, path: Path):
        self.path = Path(path)

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        if not self.path.is_file():
            raise FileNotFoundError(f"Snapshot missing: {self.path}")
        con = sqlite3.connect(self.path, timeout=30)
        try:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA query_only=ON")
            yield con
        finally:
            con.close()

    def _rows(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self._open() as con:
            return [dict(r) for r in con.execute(sql, params)]

    def load(self, *_: Any) -> None:
        """Nothing to load; kept for callers written for GTFSFeed."""

    # --- about the feed ----------------------------------------------------

    @cached_property
    def meta(self) -> dict[str, str]:
        return {r["key"]: r["value"] for r in self._rows("SELECT key, value FROM _meta")}

    @property
    def feed_id(self) -> str:
        return self.meta.get("feed_id") or self.path.stem

    @property
    def url(self) -> str:
        return self.meta.get("source_url") or ""

    @property
    def written_at(self) -> str | None:
        return self.meta.get("written_at")

    @property
    def timezone(self) -> str | None:
        return self.meta.get("timezone") or None

    @cached_property
    def counts(self) -> dict[str, int]:
        """Rows per table (snapshots written before 2026-12-26 are counted once)."""
        stored = self.meta.get("counts")
        if stored:
            return json.loads(stored)
        with self._open() as con:
            return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in _COUNTED}  # noqa: S608

    @cached_property
    def coverage(self) -> tuple[date | None, date | None]:
        """First and last day the timetable is valid for."""
        row = self._rows(
            "SELECT MIN(a) AS a, MAX(b) AS b FROM ("
            "SELECT MIN(start_date) AS a, MAX(end_date) AS b FROM calendar "
            "UNION ALL SELECT MIN(date), MAX(date) FROM calendar_dates WHERE exception_type = 1)"
        )[0]
        return _date(row["a"]), _date(row["b"])

    def now(self) -> datetime:
        """Clock time in the feed's city (no tzinfo, like all times here)."""
        if self.timezone:
            try:
                return datetime.now(ZoneInfo(self.timezone)).replace(tzinfo=None)
            except Exception:  # unknown zone or no zone data: the computer's clock
                return datetime.now()
        return datetime.now()

    @property
    def expired(self) -> bool:
        last = self.coverage[1]
        return last is not None and last < self.now().date()

    # --- stops and lines ---------------------------------------------------

    @property
    def stops(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM stops ORDER BY rowid")

    @property
    def routes(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM routes ORDER BY rowid")

    def get_routes_for_stop(self, stop_id: str) -> list[dict[str, Any]]:
        """Distinct lines at a stop.

        Bucketed by (type, display name): Wiener Linien mints one route_id per
        timetable variant, so raw ids would list U1 nine times.
        """
        rows = self._rows(
            "SELECT r.route_id, r.route_short_name, r.route_long_name, r.route_type FROM routes r "
            "WHERE r.route_id IN (SELECT t.route_id FROM stop_times s JOIN trips t ON t.trip_id = s.trip_id "
            "WHERE s.stop_id = ?) ORDER BY r.rowid",
            (stop_id,),
        )
        found: dict[tuple, dict[str, Any]] = {}
        for r in rows:
            found.setdefault((r["route_type"], r["route_short_name"] or r["route_id"]), r)
        return sorted(found.values(), key=lambda r: str(r["route_short_name"] or r["route_id"] or ""))

    # --- shapes ------------------------------------------------------------

    def list_shapes(self) -> list[dict[str, Any]]:
        return self._rows("SELECT shape_id, COUNT(*) AS point_count FROM shapes GROUP BY shape_id ORDER BY shape_id")

    def get_shape_points(self, shape_id: str) -> list[dict[str, Any]]:
        """Points in order; those without a usable sequence come last."""
        return self._rows(
            "SELECT * FROM shapes WHERE shape_id = ? ORDER BY shape_pt_sequence IS NULL, shape_pt_sequence, rowid",
            (shape_id,),
        )

    # --- departures --------------------------------------------------------

    @staticmethod
    def _active_services(con: sqlite3.Connection, day: date) -> set[str]:
        """Services running on `day`; calendar_dates beats the weekly pattern."""
        key = day.strftime("%Y%m%d")
        active = {
            r[0]
            for r in con.execute(
                f"SELECT service_id FROM calendar WHERE start_date <= ? AND end_date >= ? "  # noqa: S608
                f"AND {_DAYS[day.weekday()]} = 1",
                (key, key),
            )
        }
        for sid, kind in con.execute("SELECT service_id, exception_type FROM calendar_dates WHERE date = ?", (key,)):
            if kind == 1:
                active.add(sid)
            else:
                active.discard(sid)
        return active

    def get_stop_times(
        self,
        stop_id: str,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        route_id: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Departures at a stop from `start_time` (default: now in the city).

        The window defaults to 24 hours and includes trips of the evening
        before that run past midnight.
        """
        start = start_time or self.now()
        end = end_time or start + timedelta(hours=24)
        sql = (
            "SELECT s.trip_id, s.stop_id, s.stop_sequence, COALESCE(s.departure_time, s.arrival_time) AS clock, "
            "t.route_id, t.service_id, t.trip_headsign, r.route_short_name, r.route_long_name "
            "FROM stop_times s JOIN trips t ON t.trip_id = s.trip_id LEFT JOIN routes r ON r.route_id = t.route_id "
            "WHERE s.stop_id = ?"
        )
        params: tuple = (stop_id,)
        if route_id:
            sql += " AND t.route_id = ?"
            params += (route_id,)
        with self._open() as con:
            days: list[tuple[datetime, set[str]]] = []
            day = start.date() - timedelta(days=1)
            while day <= end.date():
                days.append((datetime.combine(day, datetime.min.time()), self._active_services(con, day)))
                day += timedelta(days=1)
            running = set().union(*(active for _, active in days))
            found: list[tuple[datetime, sqlite3.Row]] = []
            for row in con.execute(sql, params):
                if row["service_id"] not in running:
                    continue
                seconds = _seconds(row["clock"])
                if seconds is None:
                    continue
                for midnight, active in days:
                    at = midnight + timedelta(seconds=seconds)
                    if row["service_id"] in active and start <= at <= end:
                        found.append((at, row))
        found.sort(key=lambda f: f[0])
        return [
            {
                "trip_id": r["trip_id"],
                "route_id": r["route_id"],
                "route_short_name": r["route_short_name"] or "",
                "route_long_name": r["route_long_name"] or "",
                "trip_headsign": r["trip_headsign"] or "",
                "departure_time": at,
                "stop_sequence": int(r["stop_sequence"] or 0),
                "stop_id": r["stop_id"],
            }
            for at, r in found[:limit]
        ]
