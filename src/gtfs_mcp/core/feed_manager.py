"""
GTFS Feed Manager.

Handles downloading, updating, and managing GTFS feed data.
"""

import asyncio
import logging
import os
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

import aiofiles
import aiohttp
from aiohttp import ClientError, ClientSession

from .gtfs_parser import GTFSFeed, GTFSValidationError
from .persistence import GTFSPersistence
from .presets import PRESETS
from .snapshot import build_snapshot, write_snapshot
from .snapshot_feed import SnapshotFeed

logger = logging.getLogger(__name__)


def resolve_publictransport_cities_root() -> Path | None:
    """Where `export_to_publictransport` writes (never a hardcoded path).

    Precedence: explicit GTFS_MCP_PUBLICtransport_ROOT env (fallback
    GTFS_MCP_MYWIENERLINIEN_ROOT, read fresh on every call so tests can
    monkeypatch) → Settings.publictransport_root (env value at import, else a
    `publictransport-mcp` sibling of the repo root carrying scripts/gtfs_data)
    → None (caller refuses with guidance).
    """
    explicit = (
        os.environ.get("GTFS_MCP_PUBLICtransport_ROOT", "").strip()
        or os.environ.get("GTFS_MCP_MYWIENERLINIEN_ROOT", "").strip()
    )
    if explicit:
        return Path(explicit).expanduser() / "scripts" / "gtfs_data" / "cities"
    from ..config import get_settings

    root = get_settings().publictransport_root
    if root is None:
        return None
    return Path(root) / "scripts" / "gtfs_data" / "cities"


def _local_file(url: str) -> Path | None:
    """The path when `url` names a zip on this computer, else None."""
    if url.lower().startswith("file:"):
        return Path(url2pathname(urlparse(url).path))
    if url.lower().startswith(("http://", "https://")):
        return None
    return Path(url)


class GTFSFeedManager:
    """Downloads GTFS feeds and keeps one snapshot file per city.

    ``<data_dir>/snapshots/<feed>.db`` is the depot: built from the download,
    queried on demand, found again at the next start. Nothing is held in memory,
    so many cities cost no more than one.
    """

    def __init__(self, data_dir: Path, cache_dir: Path | None = None, default_url: str | None = None):
        """Initialize with data and cache directories.

        `default_url` is the feed that ids of "default" mean.
        """
        self.data_dir = Path(data_dir).resolve()
        self.cache_dir = Path(cache_dir or self.data_dir / "cache").resolve()
        self.feeds: dict[str, SnapshotFeed] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self.default_url = default_url
        self.default_id = next((p["id"] for p in PRESETS if default_url and p["url"] == default_url), "default")

        # Create directories if they don't exist
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        # Read directly by publictransport-mcp (SPEC-gtfs-delegation Phase 1).
        self.snapshot_dir = (self.data_dir / "snapshots").resolve()
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)

        # Parse-job tracker: feed_id -> {status, stage, progress, message, updated_at}
        # Powers the "ongoing parsing" display on the Sources/Depot pages.
        self._jobs: dict[str, dict] = {}

    def _set_job(self, feed_id: str, status: str, stage: str, progress: float, message: str = "") -> None:
        """Record a parse-job state transition (UI polls this)."""
        self._jobs[feed_id] = {
            "feed_id": feed_id,
            "status": status,  # running | done | failed
            "stage": stage,  # queued | downloading | building | done | failed
            "progress": max(0.0, min(1.0, progress)),
            "message": message,
            "updated_at": datetime.utcnow().isoformat(),
        }

    def get_job(self, feed_id: str) -> dict | None:
        """Return the tracked job for a feed, or None if never started."""
        return self._jobs.get(feed_id)

    def list_jobs(self) -> list[dict]:
        """Return all tracked parse jobs (newest first)."""
        return sorted(self._jobs.values(), key=lambda j: j.get("updated_at", ""), reverse=True)

    def snapshot_path(self, feed_id: str) -> Path:
        """Contract path snapshot readers use: <data_dir>/snapshots/<safe_feed_id>.db."""
        return self.snapshot_dir / f"{self._safe_dir_name(feed_id)}.db"

    def discover(self) -> int:
        """Register every snapshot in the depot; takes no time worth noting."""
        for path in sorted(self.snapshot_dir.glob("*.db")):
            try:
                feed = SnapshotFeed(path)
                self.feeds[feed.feed_id] = feed
            except Exception as e:
                logger.warning("Unreadable snapshot %s: %s", path.name, e)
        self._merge_default()
        logger.info("Depot: %d feed(s): %s", len(self.feeds), ", ".join(self.feeds))
        return len(self.feeds)

    def _merge_default(self) -> None:
        """Older depots hold the default city as "default"; it has its own id now."""
        old = self.feeds.get("default")
        if old is None or self.default_id == "default" or old.url != self.default_url:
            return
        del self.feeds["default"]
        if self.default_id in self.feeds:
            logger.info("%s is not needed any more: %s holds the same feed", old.path, self.default_id)
            return
        files = self.data_dir / "default"
        try:
            write_id = self.snapshot_path(self.default_id)
            os.replace(old.path, write_id)
            if files.exists() and not (self.data_dir / self.default_id).exists():
                files.rename(self.data_dir / self.default_id)
            self.feeds[self.default_id] = SnapshotFeed(write_id)
        except OSError as e:
            logger.warning("Could not rename the default feed: %s", e)
            self.feeds["default"] = old

    async def migrate_old_store(self) -> int:
        """Write snapshots for feeds that only the old ``gtfs_mcp.db`` has."""
        path = self.data_dir / "gtfs_mcp.db"
        if not path.exists():
            return 0
        store = GTFSPersistence(path)
        moved = 0
        try:
            await store.init()
            for item in await store.list_snapshots():
                feed_id, url = item["feed_id"], item["url"]
                if self.get_feed(feed_id) is not None:
                    continue
                self._set_job(feed_id, "running", "building", 0.1, "Moving out of the old depot file")
                loaded = await store.load_feed(feed_id)
                if loaded is None:
                    continue
                dest = self.snapshot_path(feed_id)
                rows = loaded[0]
                await asyncio.to_thread(
                    lambda r=rows, d=dest, f=feed_id, u=url: write_snapshot(GTFSFeed.from_rows(r), f, u, d)
                )
                self.feeds[feed_id] = SnapshotFeed(dest)
                self._set_job(feed_id, "done", "done", 1.0, "Moved out of the old depot file")
                moved += 1
            self._merge_default()
            logger.info("%s is not used any more and can be deleted", path)
        except Exception as e:
            logger.warning("Old depot file %s could not be read: %s", path, e)
        finally:
            await store.close()
        return moved

    async def refresh_expired(self) -> list[str]:
        """Fetch a new timetable for every city whose last day is over."""
        done = []
        for feed_id, feed in list(self.feeds.items()):
            try:
                if feed.expired and feed.url.startswith(("http://", "https://")):
                    logger.info("%s ended on %s, fetching the current one", feed_id, feed.coverage[1])
                    await self.add_feed(feed_id, feed.url, force_update=True)
                    done.append(feed_id)
            except Exception as e:
                logger.warning("%s could not be refreshed: %s", feed_id, e)
        return done

    async def add_feed(
        self, feed_id: str, url: str, update_interval: int = 3600, force_update: bool = False
    ) -> SnapshotFeed:
        """Add a city or update it.

        A stored timetable from the same address is used as it is while it is
        still valid; `force_update` always downloads. When a download fails the
        stored timetable stays, and the call fails.

        Args:
            feed_id: Unique identifier for the feed
            url: Address of the GTFS zip, or a zip file on this computer
            update_interval: Accepted for older callers; not used
            force_update: Download even if the stored timetable is valid

        Returns:
            The feed, ready for queries
        """
        if feed_id == "default" and url == self.default_url:
            feed_id = self.default_id
        async with self._locks.setdefault(feed_id, asyncio.Lock()):
            stored = self.feeds.get(feed_id)
            if stored is not None and not force_update and stored.url == url and not stored.expired:
                self._set_job(feed_id, "done", "done", 1.0, "Already in the depot")
                return stored
            feed_dir = self.data_dir / self._safe_dir_name(feed_id)
            dest = self.snapshot_path(feed_id)

            def progress(share: float, text: str) -> None:
                self._set_job(feed_id, "running", "building", 0.3 + 0.7 * share, text)

            try:
                self._set_job(feed_id, "running", "downloading", 0.05, f"Downloading {url}")
                await self._download_feed(feed_id, url, feed_dir)
                await asyncio.to_thread(build_snapshot, feed_dir, feed_id, url, dest, progress)
                feed = SnapshotFeed(dest)
                first, last = feed.coverage
                n = feed.counts
            except Exception as e:
                logger.error("Feed %s failed: %s", feed_id, e)
                kept = " (the stored timetable was kept)" if stored is not None else ""
                self._set_job(feed_id, "failed", "failed", 1.0, f"{e!s}{kept}")
                raise GTFSValidationError(f"{e!s}{kept}") from e
            self.feeds[feed_id] = feed
            self._set_job(
                feed_id,
                "done",
                "done",
                1.0,
                f"{n['stops']} stops, {n['routes']} routes, {n['trips']} trips, valid {first} to {last}",
            )
            return feed

    def get_feed(self, feed_id: str) -> SnapshotFeed | None:
        """A feed by id, or None. "default" means the default city."""
        found = self.feeds.get(feed_id)
        if found is None and feed_id == "default":
            found = self.feeds.get(self.default_id)
        return found

    def list_feeds(self) -> list[dict[str, Any]]:
        """All feeds with their size and validity, the default city first."""
        result = []
        for feed_id, feed in sorted(self.feeds.items(), key=lambda f: (f[0] != self.default_id, f[0])):
            job = self._jobs.get(feed_id)
            row: dict[str, Any] = {"id": feed_id, "status": "loaded", "snapshot": True}
            try:
                first, last = feed.coverage
                row |= {k: feed.counts.get(k, 0) for k in ("stops", "routes", "trips", "stop_times")}
                row |= {
                    "url": feed.url,
                    "last_updated": feed.written_at,
                    "timezone": feed.timezone,
                    "valid_from": first.isoformat() if first else None,
                    "valid_until": last.isoformat() if last else None,
                    "expired": feed.expired,
                }
            except Exception as e:
                row |= {"status": "unreadable", "error": str(e)}
            row |= {
                "job_status": job.get("status") if job else None,
                "job_stage": job.get("stage") if job else None,
                "job_progress": job.get("progress") if job else None,
            }
            result.append(row)
        return result

    async def remove_feed(self, feed_id: str) -> bool:
        """Delete a feed: its snapshot and its GTFS files.

        Returns True if anything was removed, False if the id was unknown.
        """
        if feed_id not in self.feeds and feed_id == "default":
            feed_id = self.default_id
        found = self.feeds.pop(feed_id, None) is not None
        self._jobs.pop(feed_id, None)
        feed_dir = self.data_dir / self._safe_dir_name(feed_id)
        snap = self.snapshot_path(feed_id)
        if feed_dir.exists():
            try:
                await asyncio.to_thread(shutil.rmtree, feed_dir)
                found = True
            except Exception as e:
                logger.warning("Could not remove feed dir %s: %s", feed_dir, e)
        for path in (snap, Path(f"{snap}-wal"), Path(f"{snap}-shm")):
            if path.exists():
                try:
                    await asyncio.to_thread(path.unlink)
                    found = True
                except Exception as e:
                    logger.warning("Could not remove snapshot %s: %s", path, e)
        return found

    async def depot_stats(self) -> dict:
        """Aggregate depot stats for the dashboard/depot pages."""
        feeds = await asyncio.to_thread(self.list_feeds)
        return {
            "feed_count": len(feeds),
            "total_stops": sum(int(f.get("stops") or 0) for f in feeds),
            "total_trips": sum(int(f.get("trips") or 0) for f in feeds),
            "total_stop_times": sum(int(f.get("stop_times") or 0) for f in feeds),
            "feeds": feeds,
            "snapshots": [
                {"feed_id": f["id"], "url": f.get("url"), "fetched_at": f.get("last_updated")} for f in feeds
            ],
            "snapshot_ids": sorted(f["id"] for f in feeds),
            "jobs": self.list_jobs(),
        }

    @staticmethod
    def _safe_dir_name(feed_id: str) -> str:
        """Filesystem-safe per-city directory name for a feed id."""
        safe = "".join(c if (c.isalnum() or c in ("-", "_")) else "_" for c in feed_id).strip("_")
        return safe or "feed"

    @staticmethod
    def _refresh_city_index(cities_root: Path, feed_id: str, manifest: dict) -> None:
        """Maintain cities/index.json listing every exported per-city feed."""
        import json

        index_path = cities_root / "index.json"
        try:
            index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
        except Exception:
            index = {}
        index[feed_id] = {
            "exported_at": manifest["exported_at"],
            "path": manifest["dest"],
            "files": manifest["files"],
            "counts": manifest["counts"],
        }
        index_path.write_text(json.dumps(index, indent=2), encoding="utf-8")

    def export_to_publictransport(self, feed_id: str) -> dict:
        """Copy a parsed feed's CSV tables into a per-city dir in the publictransport-mcp tree.

        Each feed gets its own folder
        ``<publictransport-mcp>/scripts/gtfs_data/cities/<feed_id>/`` (+ manifest.json),
        so exporting Munich never clobbers Vienna's ``extracted/`` files.
        The publictransport-mcp root resolves via GTFS_MCP_PUBLICtransport_ROOT env
        (fallback GTFS_MCP_MYWIENERLINIEN_ROOT), else a `publictransport-mcp`
        sibling of this repo; when neither resolves the export refuses with
        guidance instead of writing nowhere.
        publictransport-mcp reads per-city data via its data-city helpers
        (Vienna default stays on ``extracted/``); ``cities/`` carries an
        index.json listing everything available for it.
        """
        feed = self.get_feed(feed_id)
        if feed is not None and feed_id not in self.feeds:
            feed_id = self.default_id
        if feed is None:
            return {
                "success": False,
                "message": f"Feed not found: {feed_id}",
                "error": f"Feed not found: {feed_id}",
            }
        safe_id = self._safe_dir_name(feed_id)
        src_dir = self.data_dir / safe_id
        if not src_dir.exists():
            return {
                "success": False,
                "message": f"Feed directory missing: {src_dir}",
                "error": f"Feed directory missing: {src_dir}",
            }
        cities_root = resolve_publictransport_cities_root()
        if cities_root is None:
            return {
                "success": False,
                "message": (
                    "publictransport-mcp checkout not found: set GTFS_MCP_PUBLICtransport_ROOT "
                    "to its repo root (or check out publictransport-mcp next to gtfs-mcp)"
                ),
                "error": "publictransport_root unresolved",
            }
        dest_root = cities_root / safe_id
        try:
            dest_root.mkdir(parents=True, exist_ok=True)
            import json

            copied: list[str] = []
            for item in sorted(src_dir.glob("*.txt")):
                shutil.copy2(item, dest_root / item.name)
                copied.append(item.name)
            manifest = {
                "feed_id": feed_id,
                "exported_at": datetime.utcnow().isoformat(),
                "source": "gtfs-mcp depot",
                "dest": str(dest_root),
                "files": copied,
                "counts": {k: feed.counts.get(k, 0) for k in ("stops", "routes", "trips", "stop_times")},
            }
            (dest_root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            self._refresh_city_index(cities_root, safe_id, manifest)
            return {
                "success": True,
                "message": f"Exported {len(copied)} file(s) to publictransport-mcp cities/{safe_id}",
                "dest": str(dest_root),
                "files": copied,
                "counts": manifest["counts"],
            }
        except Exception as e:
            logger.exception("export_to_publictransport failed for %s", feed_id)
            return {"success": False, "message": str(e), "error": str(e)}

    async def _download_feed(self, feed_id: str, url: str, target_dir: Path) -> None:
        """Download and extract a GTFS feed.

        Args:
            feed_id: The ID of the feed to download
            url: The URL to download the feed from
            target_dir: The directory to extract the feed to

        Raises:
            GTFSValidationError: If the downloaded feed is invalid
        """
        logger.info(f"Downloading GTFS feed from {url}")

        # Create a temporary directory for the download
        with tempfile.TemporaryDirectory(prefix="gtfs_") as temp_dir:
            temp_dir_path = Path(temp_dir)
            zip_path = temp_dir_path / "feed.zip"

            # Download the feed
            local = _local_file(url)
            if local is None:
                await self._download_file(url, zip_path)
            elif local.is_file():
                await asyncio.to_thread(shutil.copyfile, local, zip_path)
            else:
                raise GTFSValidationError(f"No such file: {local}")

            # Verify the download
            if not zip_path.exists() or zip_path.stat().st_size == 0:
                raise GTFSValidationError("Downloaded file is empty")

            # Extract the feed
            extract_path = temp_dir_path / "extracted"
            extract_path.mkdir()

            try:

                def _extract() -> None:
                    with zipfile.ZipFile(zip_path, "r") as zip_ref:
                        zip_ref.extractall(extract_path)

                # Unzipping ~800 MB of CSVs synchronously would starve the
                # event loop for minutes.
                await asyncio.to_thread(_extract)
            except (zipfile.BadZipFile, OSError) as e:
                raise GTFSValidationError(f"Invalid ZIP file: {e!s}") from e

            # Validate the extracted files
            required_files = ["stops.txt", "routes.txt", "trips.txt", "stop_times.txt"]
            for file in required_files:
                if not (extract_path / file).exists():
                    raise GTFSValidationError(f"Missing required file: {file}")

            # Clear the target directory (feed trees are large — off the loop)
            if target_dir.exists():
                await asyncio.to_thread(shutil.rmtree, target_dir)
            target_dir.mkdir(parents=True)

            # Move the extracted files to the target directory
            for item in extract_path.glob("*"):
                await asyncio.to_thread(shutil.move, str(item), str(target_dir / item.name))

        logger.info(f"Files of feed {feed_id} updated from {url}")

    async def _download_file(self, url: str, target_path: Path) -> None:
        """Download a file from a URL to the target path.

        Args:
            url: The URL to download from
            target_path: The local path to save the file to

        Raises:
            Exception: If the download fails
        """
        max_retries = 3
        timeout = aiohttp.ClientTimeout(total=300)  # 5 minutes

        for attempt in range(max_retries):
            try:
                async with ClientSession(timeout=timeout) as session:
                    async with session.get(url) as response:
                        if response.status != 200:
                            raise ClientError(f"HTTP {response.status}")

                        # Calculate content length for progress
                        total_size = int(response.headers.get("content-length", 0))
                        downloaded_size = 0

                        # Download in chunks
                        target_path.parent.mkdir(parents=True, exist_ok=True)
                        async with aiofiles.open(target_path, "wb") as f:
                            async for chunk in response.content.iter_chunked(8192):
                                await f.write(chunk)
                                downloaded_size += len(chunk)

                                # Log progress for large files
                                if total_size > 0:
                                    percent = (downloaded_size / total_size) * 100
                                    if percent % 10 < 1:  # Log every 10%
                                        logger.debug(f"Download progress: {percent:.1f}%")

                # Verify the download
                if target_path.stat().st_size == 0:
                    raise ClientError("Downloaded file is empty")

                return  # Success

            except (TimeoutError, ClientError) as e:
                if attempt == max_retries - 1:
                    raise GTFSValidationError(f"Failed to download {url} after {max_retries} attempts: {e!s}") from e

                # Exponential backoff
                wait_time = 2**attempt
                logger.warning(f"Attempt {attempt + 1} failed, retrying in {wait_time}s...")
                await asyncio.sleep(wait_time)

    async def close(self) -> None:
        """Nothing to release: databases are opened per query."""

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()
