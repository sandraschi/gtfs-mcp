# CONFIGURATION

## Environment variables

| Var | Default | Purpose |
|-----|---------|---------|
| `GTFS_MCP_PORT` | 10913 | HTTP port for the backend |
| `GTFS_MCP_HOST` | 127.0.0.1 | Bind address |
| `GTFS_MCP_LOG_LEVEL` | INFO | DEBUG/INFO/WARNING/ERROR/CRITICAL |
| `GTFS_MCP_DEFAULT_FEED_URL` | Wiener Linien GTFS zip | Feed loaded at startup (Vienna by default, feed id `vienna`; `default` means the same) |
| `GTFS_MCP_DATA_DIR` | `data` | Downloaded GTFS files + `snapshots/` (one database per city) |
| `GTFS_MCP_UPDATE_INTERVAL` | 86400 | Not used at present: timetables are refreshed when they end or on request |
| `GTFS_MCP_DISCOVERY__TRANSITFEEDS_API_KEY` | - | TransitFeeds API key (feed discovery) |
| `GTFS_MCP_DISCOVERY__MTA_API_KEY` | - | MTA API key (feed discovery) |
| `GTFS_MCP_MAPBOX_ACCESS_TOKEN` | - | Optional Mapbox token |
| `GTFS_MCP_GOOGLE_MAPS_API_KEY` | - | Optional Google Maps key |
| `MCP_TRANSPORT` | stdio | stdio / http / sse |
| `MCP_HOST` | 127.0.0.1 | MCP HTTP bind address |
| `MCP_PORT` | 10913 | MCP HTTP port (run_server.py switches to HTTP when set) |
| `MCP_PATH` | /mcp | MCP HTTP path |

Copy `.env.example` to `.env` at the repo root to configure. The backend reads
`.env` from the current working directory.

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

## Ports

- Backend: 10913
- Frontend: 10912 (Vite dev; proxies `/api`, `/mcp`, `/health` to 10913)
- NSIS install: backend spawned by the Tauri wrapper on 10913 (see
  `native/src/backend.rs`)

Do not change these without updating `WEBAPP_PORTS.md`, `fleet-start.config.ps1`,
`cua-nsis-config.json`, `web_sota/src/lib/api.ts`, and `native/src/backend.rs`.

## CORS

The FastAPI app applies the fleet CORS standard: explicit origins for localhost
(10912/10913) and `tauri://localhost`, plus an unconditional regex covering
Tailscale `*.ts.net`, LAN (`192.168.x.x`, `10.x.x.x`), and Tailscale CGNAT
(`100.x.x.x`). Never replace with `allow_origins=["*"]`.

## LLM integration

The Chat page and Settings probe Ollama (`localhost:11434`) and LM Studio
(`localhost:1234`) via `GET /api/llm/providers`. Chat streams via
`POST /api/llm/chat/stream` (NDJSON). No LLM required - the webapp degrades
gracefully with a disabled chat.
