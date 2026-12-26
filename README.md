# GTFS MCP Server

<p align="center">
  <a href="https://github.com/casey/just"><img src="https://img.shields.io/badge/just-ready_to_go-7c5cfc?style=flat-square&logo=just&logoColor=white" alt="Just"></a>
  <a href="https://github.com/astral-sh/ruff"><img src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json" alt="Ruff"></a>
  <a href="https://python.org"><img src="https://img.shields.io/badge/Python-3.12+-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python"></a>
  <a href="https://github.com/PrefectHQ/fastmcp"><img src="https://img.shields.io/badge/FastMCP-3.4-7c5cfc?style=flat-square" alt="FastMCP"></a>
</p>

> 📖 **[Installation Guide](INSTALL.md)** — quick start, manual setup, and troubleshooting

A FastMCP 3.4 server for downloading, parsing, and serving GTFS (General Transit
Feed Specification) data. Provides a standardized API for accessing transit data
from various agencies, handling the quirks of real-world GTFS feeds.

## What is GTFS?

**GTFS** = **General Transit Feed Specification** — the open standard that
transit agencies worldwide use to publish their schedules as data. A GTFS
"feed" is a zip archive of CSV tables: stops, routes, trips, stop times, and
the calendar that decides which trips run on which days. If you can look up a
departure time in any transit app, a GTFS feed is almost certainly behind it.

### History

| Year | Event |
|------|-------|
| 2005 | Google and **TriMet** (Portland) design the format to power Google Maps Transit; Portland is the first launch city |
| 2006 | Spec published openly (then "Google Transit Feed Specification") |
| 2010 | Renamed **General Transit Feed Specification**, handed to the transit community |
| 2022 | Stewardship with **MobilityData** (gtfs.org); ratified as **ISO 17639:2022** |

### Who publishes it

Thousands of agencies and metros: **Wiener Linien (Vienna)**, MTA (New York),
TfL (London), BVG/VBB (Berlin), RATP/IDFM (Paris), CTA (Chicago), MBTA
(Boston), TTC (Toronto), SBB (Switzerland), and many more. The MobilityData
catalog tracks **10,000+ public feeds**. Consumers include Google Maps, Apple
Maps, Transit, Moovit, Citymapper, and OpenTripPlanner.

### The scale

A single city feed is a small database. The Vienna feed this server uses
contains **4,624 stops, 681 routes, 326,812 trips, and 6.1 million stop
times**. Feeds routinely ship as 50-300 MB zips.

### Why parsing is gnarly

- CSV column order and presence vary per agency; optional tables get omitted
- Midnight-crossing trips use times like `24:15:00` (00:15 the next day)
- Station hierarchies: platforms, entrances and parent stations are separate
  stop records linked by ids
- Some feeds publish only `calendar_dates.txt` exceptions, no regular calendar
- Malformed rows, BOM markers, duplicate stop names and agency-specific extra
  columns are common

This server exists to absorb that variety — the parser normalizes, tolerates,
and indexes the data so you can just ask for departures.

## Features

- **GTFS Feed Management**: Download and update GTFS feeds from any URL
- **Robust Parser**: Handles malformed/missing data with grace
- **Multi-city depot**: every city is one SQLite file in `data/snapshots/`,
  queried on demand. Nothing is held in memory, so starting takes no time and
  many cities cost no more than one
- **Current timetables**: `list_feeds` shows how long each timetable is valid;
  one that has ended is fetched again at the next start
- **Vienna by default**: the Wiener Linien GTFS feed loads automatically as
  feed id `vienna` (`default` works too; override via `GTFS_MCP_DEFAULT_FEED_URL`)
- **16 MCP Tools**: add_feed, list_feeds, find_stops, get_departures, get_stop_info, get_stop_routes, list_routes, list_presets, list_shapes, get_shape_points, remove_feed, depot_stats, export_feed, web_search, status, shutdown
- **RESTful API**: `/v1/feeds`, `/v1/stops/*`, health, capabilities, logs
- **Local LLM Chat**: Ollama/LM Studio discovery + streaming chat proxy
- **Webapp**: React dashboard with live health KPIs (web_sota/, port 10912)

## Quick Start

```powershell
git clone https://github.com/sandraschi/gtfs-mcp
cd gtfs-mcp
just bootstrap     # uv sync + pre-commit
just dev           # HTTP mode on 127.0.0.1:10913
```

Or run the full stack with the webapp:

```powershell
.\start.ps1        # backend 10913 + frontend 10912 + auto-open browser
```

### Claude Desktop Integration

Add to your `claude_desktop_config.json`:

```json
"mcpServers": {
  "gtfs-mcp": {
    "command": "uv",
    "args": ["--directory", "D:/Dev/repos/gtfs-mcp", "run", "gtfs-mcp"]
  }
}
```

### Ports

| Port | Service |
|------|---------|
| 10913 | Backend (FastAPI + MCP at `/mcp`, health at `/health`) |
| 10912 | Frontend (Vite dev, proxies to 10913) |

## MCP Tools

| Tool | Description |
|------|-------------|
| `add_feed(feed_id, url, update_interval=3600, force_update=False)` | Add or update a GTFS feed |
| `list_feeds()` | List registered feeds |
| `find_stops(feed_id, query, limit=10)` | Search stops by name/code/id |
| `get_departures(feed_id, stop_id, route_id=None, limit=5)` | Upcoming departures for a stop |
| `get_stop_info(feed_id, stop_id)` | Details for one stop |
| `get_stop_routes(feed_id, stop_id)` | List the transit lines serving a stop |
| `list_routes(feed_id)` | List all transit lines of a feed (names, types, colors) |
| `list_presets()` | List curated GTFS feed presets (Vienna, Munich, London, ...) |
| `remove_feed(feed_id)` | Delete a feed from the depot (memory + SQLite + data dir) |
| `depot_stats()` | Aggregate depot stats: feed counts, totals, parse jobs |
| `export_feed(feed_id, target="publictransport-mcp")` | Export a depot feed to the publictransport-mcp city app |
| `web_search(query, max_results=8)` | Search the public web for non-schedule questions |
| `list_shapes(feed_id)` | Shape ids with point counts (map polyline discovery) |
| `get_shape_points(feed_id, shape_id)` | Ordered polyline points for one shape |
| `status()` | Server + feed status |
| `shutdown()` | Graceful shutdown |

## API Documentation

Once the server is running (HTTP mode):

- **Swagger UI**: `http://127.0.0.1:10913/docs`
- **ReDoc**: `http://127.0.0.1:10913/redoc`
- **MCP streamable HTTP**: `http://127.0.0.1:10913/mcp`
- **Health**: `http://127.0.0.1:10913/health`

## Example Queries

```bash
# Add a feed (Wiener Linien GTFS)
curl -X POST "http://127.0.0.1:10913/v1/feeds" \
  -H "Content-Type: application/json" \
  -d '{"id":"wien","url":"https://www.wienerlinien.at/ogd_realtime/doku/ogd/gtfs/gtfs.zip"}'

# Search stops
curl "http://127.0.0.1:10913/v1/stops/search?feed_id=wien&query=praterstern"

# Upcoming departures
curl "http://127.0.0.1:10913/v1/stops/1234/departures?feed_id=wien&limit=5"
```

## Environment Variables

| Var | Default | Purpose |
|-----|---------|---------|
| `GTFS_MCP_PORT` | 10913 | HTTP port |
| `GTFS_MCP_HOST` | 127.0.0.1 | Bind host |
| `GTFS_MCP_DEFAULT_FEED_URL` | Wiener Linien GTFS zip | Default feed loaded at startup (Vienna) |
| `GTFS_MCP_DATA_DIR` | `data` | Downloaded GTFS files + `snapshots/` (one database per city) |
| `GTFS_MCP_DISCOVERY__TRANSITFEEDS_API_KEY` | - | Feed discovery API key |
| `MCP_TRANSPORT` | stdio | stdio/http/sse transport mode |
| `MCP_PORT` | - | When set, run_server.py starts HTTP mode |

Copy `.env.example` to `.env` and adjust as needed.

## Persistence

Each city is one SQLite file, `<data_dir>/snapshots/<feed_id>.db`, built
straight from the downloaded GTFS files and queried on demand. Measured with
Vienna (3.3 million stop times) on 26 December 2026: 52 seconds for download
and build, 135 MB of memory at most, about 30 ms for the departures of a stop.

A refresh works while other programs (publictransport-mcp) have the file open:
if Windows refuses to swap it, the new contents are copied in as one
transaction. When a refresh fails, the stored timetable stays.

At startup the stored cities are there at once. In the background the server
then fetches the default city if it is missing, and every city whose timetable
has ended. A valid timetable is only downloaded again on request
(`force_update=True` or the refresh button).

Depots from before December 2026 kept everything in `<data_dir>/gtfs_mcp.db`.
Cities found only there are moved over at the first start; afterwards that file
is not used any more and can be deleted.

## Tech Stack

| Layer | Technology |
|-------|------------|
| MCP framework | FastMCP 3.4 (`fastmcp>=3.4.4,<4`), Prefab UI (`prefab-ui>=0.14.0`) |
| Backend | Python 3.12, FastAPI + uvicorn, SQLAlchemy async + aiosqlite, aiohttp |
| Storage | SQLite, one file per city (`data/snapshots/<feed>.db`) |
| Webapp | React 19, Vite 7, TypeScript 5.9, TailwindCSS 3.4, lucide-react, Radix UI, @tanstack/react-query, @tauri-apps/api |
| Desktop | Tauri 2 (Rust) + PyInstaller backend + NSIS installer |
| Tooling | uv, ruff, pyright, pytest (47% coverage), Biome, Playwright (13 e2e), just |

## Development

### Project Structure

```text
gtfs-mcp/
  src/gtfs_mcp/       # Main package (FastAPI app + MCP tools)
    api/              # REST endpoints (v1, llm proxy)
    core/             # GTFS parser + feed manager
    services/         # MCP tools, feed discovery, skills
  tests/              # pytest suite
  web_sota/           # React webapp (Vite, Tailwind)
  native/             # Tauri 2 wrapper (NSIS)
  scripts/            # CUA smoke tests, mcpb pack, fleet helpers
```

### Running Tests

```bash
just test            # pytest with coverage
just certify         # ruff + pyright + pytest + tsc + biome
```

## Related Projects

- **[publictransport-mcp](https://github.com/sandraschi/publictransport-mcp)** - Vienna
  Transit Hub. Consumer of the same Wiener Linien GTFS data: reads snapshots
  and per-city exports, live map with schedule-interpolated pseudo-vehicle
  tracking (Wiener Linien publishes no live vehicle positions). Separate repo
  for historic reasons; gtfs-mcp is the general-purpose schedule server and
  publictransport-mcp the city-specific app.

## License

MIT
