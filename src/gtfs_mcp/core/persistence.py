"""Reader for the old depot store ``<data_dir>/gtfs_mcp.db``.

Until December 2026 every parsed row was kept there as a JSON blob and loaded
into memory at each start. Feeds now live in one snapshot file per city
(``snapshot.py``); this module only moves feeds over that have no snapshot yet.
Nothing writes the old file any more, so it can be deleted afterwards.
"""

import asyncio
import logging
from datetime import datetime
from pathlib import Path

from sqlalchemy import JSON, DateTime, Integer, String, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

logger = logging.getLogger(__name__)

# Table -> primary-key column used for the row_key (ordering stability fallback)
_KEY_FOR: dict[str, str] = {
    "stops": "stop_id",
    "routes": "route_id",
    "trips": "trip_id",
    "stop_times": "stop_id",
    "calendar": "service_id",
    "calendar_dates": "service_id",
    "shapes": "shape_id",
    "agencies": "agency_id",
    "feed_info": "feed_publisher_name",
}


class _Base(DeclarativeBase):
    pass


class FeedRow(_Base):
    __tablename__ = "feed_rows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    feed_id: Mapped[str] = mapped_column(String(100), index=True)
    table_name: Mapped[str] = mapped_column(String(50))
    row_key: Mapped[str] = mapped_column(String(255))
    row_json: Mapped[dict] = mapped_column(JSON)
    ord: Mapped[int] = mapped_column(Integer, default=0)
    fetched_at: Mapped[datetime] = mapped_column(DateTime)


class FeedSnapshot(_Base):
    __tablename__ = "feed_snapshots"

    feed_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    url: Mapped[str] = mapped_column(String(512))
    fetched_at: Mapped[datetime] = mapped_column(DateTime)
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    tables: Mapped[dict] = mapped_column(JSON, default=dict)


class GTFSPersistence:
    """The old store, read-only in practice."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self._engine = create_async_engine(f"sqlite+aiosqlite:///{self.db_path}")
        self._session_factory = async_sessionmaker(self._engine, expire_on_commit=False)

    async def init(self) -> None:
        async with self._engine.begin() as conn:
            await conn.run_sync(_Base.metadata.create_all)

    async def load_feed(self, feed_id: str) -> tuple[dict[str, list[dict]], FeedSnapshot] | None:
        """Return (rows_by_table, snapshot) for a feed, or None if not stored.

        Reads table-by-table in 200k-row id pages with a loop yield between
        pages: the Vienna feed holds 8M+ rows and materializing them in one
        go would deafen the API for minutes. Scalar column
        selects skip ORM instantiation overhead. Id paging is a range scan
        (constant time per page); OFFSET paging degrades quadratically here.

        """
        async with self._session_factory() as session:
            snap = await session.get(FeedSnapshot, feed_id)
            if snap is None:
                return None
            rows: dict[str, list[dict]] = {}
            for table in _KEY_FOR:
                last_id = 0
                while True:
                    result = await session.execute(
                        select(FeedRow.row_json, FeedRow.id)
                        .where(
                            FeedRow.feed_id == feed_id,
                            FeedRow.table_name == table,
                            FeedRow.id > last_id,
                        )
                        .order_by(FeedRow.id)
                        .limit(200000)
                    )
                    batch = list(result.all())
                    if not batch:
                        break
                    rows.setdefault(table, []).extend(row_json for row_json, _ in batch)
                    last_id = batch[-1][1]
                    await asyncio.sleep(0)
            return rows, snap

    async def list_snapshots(self) -> list[dict]:
        """List stored feed snapshots (feed_id, url, fetched_at, counts)."""
        async with self._session_factory() as session:
            result = await session.execute(select(FeedSnapshot).order_by(FeedSnapshot.feed_id))
            return [
                {
                    "feed_id": s.feed_id,
                    "url": s.url,
                    "fetched_at": s.fetched_at.isoformat() if s.fetched_at else None,
                    "row_count": s.row_count,
                    "tables": s.tables,
                }
                for s in result.scalars()
            ]

    async def close(self) -> None:
        await self._engine.dispose()
