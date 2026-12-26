"""The depot: one snapshot per city, queried on demand, refreshed while in use."""

import asyncio
import json
import sqlite3
import zipfile
from datetime import UTC, date, datetime

import pytest

from gtfs_mcp.core.feed_manager import GTFSFeedManager, GTFSValidationError
from gtfs_mcp.core.persistence import FeedRow, FeedSnapshot, GTFSPersistence
from gtfs_mcp.core.snapshot import build_snapshot
from gtfs_mcp.core.snapshot_feed import SnapshotFeed

VIENNA = "https://www.wienerlinien.at/ogd_realtime/doku/ogd/gtfs/gtfs.zip"


def _files(name: str = "Central", end: str = "20991231", zone: str = "Europe/Vienna") -> dict[str, str]:
    return {
        "agency.txt": f"agency_id,agency_name,agency_url,agency_timezone\n1,Test,http://example.com,{zone}\n",
        # Column order differs from the table on purpose; the BOM is common in the wild.
        "stops.txt": f"\ufeffstop_name,stop_id,stop_lat,stop_lon\n{name},S1,48.2,16.3\nAirport,S2,48.3,16.4\n",
        "routes.txt": "route_id,route_short_name,route_long_name,route_type\nR1,7,Ring,3\nR1b,7,Ring variant,3\nR2,N8,Night,3\n",
        "trips.txt": (
            "route_id,service_id,trip_id,trip_headsign\n"
            "R1,WD,T1,Airport\nR1b,WD,T1b,Airport\nR2,WD,NIGHT,Old Town\nR1,WE,TWE,Airport\n"
        ),
        "stop_times.txt": (
            "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
            "TWE,8:05:00,8:05:00,S1,1\n"
            "T1b,08:10:00,08:10:00,S1,1\n"
            "T1,08:00:00,08:00:00,S1,1\nT1,08:30:00,08:30:00,S2,2\n"
            "NIGHT,25:30:00,25:30:00,S1,1\n"
        ),
        "calendar.txt": (
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
            f"WD,1,1,1,1,1,0,0,20260101,{end}\nWE,0,0,0,0,0,1,1,20260101,{end}\n"
        ),
        # 5 January 2026 (a Monday) runs like a Sunday.
        "calendar_dates.txt": "service_id,date,exception_type\nWD,20260105,2\nWE,20260105,1\n",
    }


def _zip(path, **kw):
    with zipfile.ZipFile(path, "w") as z:
        for name, text in _files(**kw).items():
            z.writestr(name, text)
    return str(path)


def _feed(tmp_path, **kw) -> SnapshotFeed:
    d = tmp_path / "files"
    d.mkdir(exist_ok=True)
    for name, text in _files(**kw).items():
        (d / name).write_text(text, encoding="utf-8")
    build_snapshot(d, "town", "http://example.com/a.zip", tmp_path / "town.db")
    return SnapshotFeed(tmp_path / "town.db")


def _lines(deps):
    return [(d["trip_id"], d["departure_time"]) for d in deps]


def test_built_snapshot_describes_itself(tmp_path):
    seen = []
    feed = _feed(tmp_path)
    build_snapshot(tmp_path / "files", "town", "u", tmp_path / "b.db", lambda f, t: seen.append(f))
    assert seen == sorted(seen) and 0 <= seen[0] and seen[-1] <= 1
    assert feed.counts["stop_times"] == 5 and feed.counts["shapes"] == 0
    assert feed.coverage == (date(2026, 1, 1), date(2099, 12, 31))
    assert (feed.timezone, feed.expired) == ("Europe/Vienna", False)
    assert [s["stop_name"] for s in feed.stops] == ["Central", "Airport"]
    assert feed.stops[0]["stop_lat"] == 48.2 and feed.stops[0]["stop_code"] is None
    # Two route ids with the same name are one line.
    assert [r["route_short_name"] for r in feed.get_routes_for_stop("S1")] == ["7", "N8"]
    assert not list(tmp_path.glob("*.tmp*"))


def test_departures_follow_calendar_and_clock(tmp_path):
    feed = _feed(tmp_path)
    # Tuesday morning.
    deps = feed.get_stop_times("S1", start_time=datetime(2026, 1, 6, 7, 0), limit=9)
    assert _lines(deps) == [
        ("T1", datetime(2026, 1, 6, 8, 0)),
        ("T1b", datetime(2026, 1, 6, 8, 10)),
        ("NIGHT", datetime(2026, 1, 7, 1, 30)),
    ]
    assert deps[0]["trip_headsign"] == "Airport" and deps[0]["stop_sequence"] == 1
    # The exception day runs the weekend trip, "8:05:00" without a leading zero.
    assert _lines(feed.get_stop_times("S1", start_time=datetime(2026, 1, 5, 7, 0), limit=1)) == [
        ("TWE", datetime(2026, 1, 5, 8, 5))
    ]
    # After midnight, last evening's night bus is still to come.
    late = feed.get_stop_times("S1", start_time=datetime(2026, 1, 7, 0, 50), limit=1)
    assert _lines(late) == [("NIGHT", datetime(2026, 1, 7, 1, 30))]
    only = feed.get_stop_times("S1", start_time=datetime(2026, 1, 6, 7, 0), route_id="R1b")
    assert [d["trip_id"] for d in only] == ["T1b"]


def test_times_are_the_citys(tmp_path):
    feed = _feed(tmp_path, zone="Asia/Tokyo")
    ahead = feed.now() - datetime.now(UTC).replace(tzinfo=None)
    assert round(ahead.total_seconds() / 3600) == 9


def test_two_cities_side_by_side(tmp_path):
    async def run():
        m = GTFSFeedManager(tmp_path / "depot")
        await m.add_feed("a", _zip(tmp_path / "a.zip", name="Alpha"))
        await m.add_feed("b", _zip(tmp_path / "b.zip", name="Beta"))
        return m

    m = asyncio.run(run())
    names = {i: m.feeds[i].stops[0]["stop_name"] for i in ("a", "b")}
    assert names == {"a": "Alpha", "b": "Beta"}
    # A new start finds both without any download.
    again = GTFSFeedManager(tmp_path / "depot")
    assert again.discover() == 2
    assert [f["id"] for f in again.list_feeds()] == ["a", "b"]
    assert again.list_feeds()[0]["valid_until"] == "2099-12-31"


def test_refresh_while_a_reader_has_the_file_open(tmp_path):
    """publictransport-mcp keeps its connection open for days."""

    async def run():
        m = GTFSFeedManager(tmp_path / "depot")
        await m.add_feed("a", _zip(tmp_path / "a.zip", name="Before"))
        reader = sqlite3.connect(m.snapshot_path("a"))
        try:
            ask = "SELECT stop_name FROM stops WHERE stop_id='S1'"
            assert reader.execute(ask).fetchone() == ("Before",)
            await m.add_feed("a", _zip(tmp_path / "a.zip", name="After"), force_update=True)
            assert reader.execute(ask).fetchone() == ("After",)
        finally:
            reader.close()
        assert m.feeds["a"].stops[0]["stop_name"] == "After"
        assert not list(m.snapshot_dir.glob("*.tmp*"))

    asyncio.run(run())


def test_a_left_over_wal_is_not_mixed_in(tmp_path):
    """Frames of the old file must never be replayed over a new one."""
    feed = _feed(tmp_path, name="Old")
    pin = sqlite3.connect(feed.path)
    pin.execute("PRAGMA wal_autocheckpoint=0")
    pin.execute("UPDATE stops SET stop_code='x'")
    pin.commit()
    pin.execute("BEGIN")
    pin.execute("SELECT * FROM stops").fetchall()  # a reader in the middle of something
    assert feed.path.with_name("town.db-wal").stat().st_size > 0
    new = _feed(tmp_path, name="New")
    pin.close()
    assert new.stops[0]["stop_name"] == "New" and new.stops[0]["stop_code"] is None
    con = sqlite3.connect(new.path)
    assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    con.close()


def test_failed_refresh_keeps_the_city_and_says_so(tmp_path):
    async def run():
        m = GTFSFeedManager(tmp_path / "depot")
        await m.add_feed("a", _zip(tmp_path / "a.zip"))
        (tmp_path / "bad.zip").write_text("<html>moved</html>")
        with pytest.raises(GTFSValidationError, match="was kept"):
            await m.add_feed("a", str(tmp_path / "bad.zip"), force_update=True)
        with pytest.raises(GTFSValidationError, match="No such file"):
            await m.add_feed("c", str(tmp_path / "none.zip"))
        return m

    m = asyncio.run(run())
    job = m.get_job("a")
    assert job is not None and job["status"] == "failed"
    assert m.feeds["a"].counts["stops"] == 2
    assert "c" not in m.feeds


def test_ended_timetables_are_noticed(tmp_path, monkeypatch):
    async def run():
        m = GTFSFeedManager(tmp_path / "depot")
        await m.add_feed("old", _zip(tmp_path / "a.zip", end="20260301"))
        await m.add_feed("new", _zip(tmp_path / "b.zip"))
        for f in m.feeds.values():
            f.meta["source_url"] = "https://example.com/x.zip"
        asked = []

        async def fake(feed_id, url, **kw):
            asked.append((feed_id, url, kw))

        monkeypatch.setattr(m, "add_feed", fake)
        assert await m.refresh_expired() == ["old"]
        assert asked == [("old", "https://example.com/x.zip", {"force_update": True})]
        return m

    m = asyncio.run(run())
    assert {f["id"]: f["expired"] for f in m.list_feeds()} == {"old": True, "new": False}


def test_default_means_the_default_city(tmp_path):
    d = tmp_path / "files"
    d.mkdir()
    for name, text in _files().items():
        (d / name).write_text(text, encoding="utf-8")
    snaps = tmp_path / "depot" / "snapshots"
    build_snapshot(d, "default", VIENNA, snaps / "default.db")
    m = GTFSFeedManager(tmp_path / "depot", default_url=VIENNA)
    m.discover()
    assert list(m.feeds) == ["vienna"] and (snaps / "vienna.db").exists()
    assert m.get_feed("default") is m.get_feed("vienna") is not None
    assert m.get_feed("salzburg") is None


@pytest.mark.asyncio
async def test_old_store_moves_over(tmp_path):
    """A depot from before December 2026 has rows as JSON blobs only."""
    depot = tmp_path / "depot"
    depot.mkdir()
    store = GTFSPersistence(depot / "gtfs_mcp.db")
    await store.init()
    now = datetime(2026, 9, 1)
    tables = {
        "stops": [{"stop_id": "S1", "stop_name": "Central"}],
        "routes": [{"route_id": "R1", "route_short_name": "7"}],
        "trips": [{"trip_id": "T1", "route_id": "R1", "service_id": "WD"}],
        "stop_times": [{"trip_id": "T1", "stop_id": "S1", "departure_time": "08:00:00", "stop_sequence": 1}],
    }
    async with store._session_factory() as session:
        for table, rows in tables.items():
            for i, row in enumerate(rows):
                session.add(
                    FeedRow(
                        feed_id="town",
                        table_name=table,
                        row_key="k",
                        row_json=json.loads(json.dumps(row)),
                        ord=i,
                        fetched_at=now,
                    )
                )
        session.add(
            FeedSnapshot(feed_id="town", url="https://example.com/t.zip", fetched_at=now, row_count=4, tables={})
        )
        await session.commit()
    await store.close()
    m = GTFSFeedManager(depot)
    assert m.discover() == 0
    assert await m.migrate_old_store() == 1
    assert m.feeds["town"].stops[0]["stop_name"] == "Central"
    assert m.feeds["town"].url == "https://example.com/t.zip"
    assert await m.migrate_old_store() == 0
