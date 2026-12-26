# Changelog

All notable changes to gtfs-mcp are documented here.

## [Unreleased] - 2026-12-26 (multi-city depot)

### Changed
- **Cities are read from their own database, not from memory.** The server used
  to load every feed into Python objects (about 9 GB for Vienna) and to keep a
  second copy as JSON rows in `gtfs_mcp.db`. Now `snapshots/<feed>.db` is the
  only store and is queried on demand. Vienna: refresh in 52 s instead of hours,
  135 MB of memory at most, about 30 ms per departures query, instant start.
- The default city has its own id (`vienna`); `default` still works. An older
  `default.db` is renamed, or ignored when `vienna.db` exists.
- `get_departures` covers the next 24 hours instead of ending at midnight, uses
  the clock of the city, and includes last evening's trips that run past
  midnight.
- A failed refresh is an error now and keeps the stored timetable. It used to
  report success with the old data.

### Added
- `list_feeds` and the Feeds page show how long a timetable is valid and whether
  it has ended. Ended ones are fetched again at startup.
- `add_feed` takes the path of a zip on this computer.
- Refresh while another program has the city's file open. On Windows the swap
  failed before, with only a line in the log.

### Fixed
- Presets: Salzburg and OeBB need a manual download and say so; Linz and Graz
  links do not work at present.

## [Unreleased] - 2026-10-17 (assfix + docs sync)

### Added (SPEC-gtfs-delegation Phase 1)
- **Normalized per-feed snapshots** — each parse writes
  `<data_dir>/snapshots/<feed_id>.db` (stops/routes/trips/stop_times/
  calendar/calendar_dates/shapes/feed_info, WAL, `_meta` schema pin v1,
  tmp + atomic replace). `list_feeds` reports `snapshot` presence;
  `remove_feed` deletes the snapshot too.
- **Shapes support end to end** — `shapes.txt` parsed (ordered, garbage
  tolerant), persisted through the depot blob store, served via
  `list_shapes` / `get_shape_points` tools and `GET /v1/shapes[/{id}]`.
  Tool count 14 → 16.
- **`GTFS_MCP_PUBLICTRANSPORT_ROOT`** - env-rooted export (sibling fallback);
  export refuses with guidance when unresolvable. No hardcoded paths.
  `GTFS_MCP_MYWIENERLINIEN_ROOT` still accepted as a deprecated alias.

### Fixed
- **MCPB manifest spec-clean** — removed `${PWD}` (NONSPEC, unexpanded by
  Claude Desktop) and the `run_server.py` sidecar entry; now
  `python -m gtfs_mcp` (stdio) with `${__dirname}/src`, all 14 tools listed,
  FastMCP 3.4 description. Mechanical audit reports no NONSPEC/SIDECAR.
- **Frontend API base Tauri-gated** — `web_sota/src/lib/api.ts` is same-origin
  by default (vite proxy) with the absolute `:10913` URL only under the Tauri
  gate; `vite.config.ts` now proxies `/v1` and `/skill` too (previously only
  `/api` `/health` `/mcp`, so Sources/Skills/Feeds calls got SPA `index.html`
  instead of JSON). Proved live through a scratch vite instance.
- **`docs/ONBOARDING.md` added** — zero-to-departures in five minutes (no
  wrappee install, no account; Vienna default feed + first three tool calls).
- **`start.ps1` backend `-WorkingDirectory`**, **`justfile` `fmt` recipe**,
  **`scripts/mcpb-pack.ps1` shim**, pwsh-7 exemption note on `mcpb/pack.ps1`.
- **Tracked `.bak` dross removed** (7 files).

### Docs
- `docs/TOOLS.md` listed 7 tools — now all 14, plus the missing REST rows
  (presets, jobs, depot stats, feed lifecycle, `/v1/routes`, chat-agent).
- `README.md` "7 MCP Tools" summary — now 14 (table already was).
- `llms-full.txt` regenerated date + full endpoint table.

### Deferred (open findings)
- H4 parent/MCP lifespan composition: both `router.lifespan_context` and
  `StarletteWithLifespan.lifespan(app)` hang the TestClient suite; reverted,
  retry only with live-uvicorn proof. Prompts/Prefab/output_schema/resource
  gaps, npm→bun migration, stdio probe, `skillbuild gtfs-mcp`.
- Release-time: README one-liner + `install.ps1`, `mcp-clients.nsh`, binary
  `.mcpb` pack.

## [0.1.2] - 2026-09-24 (assfix re-run)

Re-audit against a large uncommitted batch of new work (multi-city presets,
new webapp pages, LLM proxy changes) that had never been run through the
checklist — score dropped to 10/100 (RUNT) before this pass.

### Fixed
- **Ruff ignore-list footgun removed** — `S110`/`S112` (bare `except: pass`/
  `continue`) had been added to `[tool.ruff.lint] ignore` (each duplicated).
  Removed both; the 2 real `except: pass` blocks it uncovered in
  `api/llm.py` now log via `logger.exception(...)` instead of swallowing.
- **`T20` (print-statement ban) added to `select`** — was missing entirely.
- **`chat_once` redeclaration bug** — `api/llm.py` defined the same
  `@router.post("/chat")` handler twice, byte-for-byte identical; pyright
  flagged the shadowing. Removed the duplicate.
- **9 pyright errors fixed**: `api/llm.py` (redeclaration above + an
  `object`-not-awaitable false positive from `callable()` narrowing, fixed
  with an explicit `cast(Any, fn)`), `core/feed_manager.py` (`sum()` over a
  `Generator[str | int, ...]` — wrapped each term in `int(...)`),
  `core/gtfs_parser.py` (a possibly-`None` dict key passed to `setdefault`,
  and a possibly-`None` `time` passed to `datetime.combine` — both now
  checked before use).
- **`justfile` `build-native` recipe added** (`native/build.ps1`). The other
  four recipes the assessment flagged as missing (`mcpb-pack`,
  `cua-nsis-test`, `cua-webapp-test`, `e2e`) turned out to already exist via
  the imported `scripts/just/fleet.just` — re-verified with `just --list`.
- **Pre-commit hook installed** — `.pre-commit-config.yaml` existed but
  `.git/hooks/pre-commit` did not; every prior commit bypassed lint/format.
- **`docs/TROUBLESHOOTING.md` added** — was missing despite
  `CONFIGURATION.md`/`DEVELOPMENT.md` existing.
- **Stale tool docs synced** — README/`llms-full.txt`/`glama.json` said 7
  tools; the server has 14. Added `get_stop_routes`, `list_routes`,
  `list_presets`, `remove_feed`, `depot_stats`, `export_feed`, `web_search`.
- **Dialogic return shape** — failure-path returns in `services/gtfs_service.py`
  (27 sites), `api/llm.py` (5 sites), and `core/feed_manager.py` (3 sites)
  used `"error"` with no `"message"` key. Added `"message"` mirroring
  `"error"`'s content (kept `"error"` too — the webapp's `chat.tsx`/
  `feeds.tsx` read it directly) so both the dialogic standard and existing
  consumers are satisfied.

### Deferred (documented, not fixed this pass)
- `@mcp.resource()`/`@mcp.prompt()` — none exist yet.
- `prefab-ui` dependency declared but unused.
- No Zustand store (page-local `useState` instead); no `bun.lock` (npm used).
- Webapp font/contrast (`text-xs` ×51, `text-slate-400/500` ×13 files) and
  thin `data-testid` coverage on 3 pages (`Logging.tsx`, `help.tsx`,
  `tools.tsx`) — lower priority per the assessment, not reached this pass.
- Playwright e2e specs exist but don't run in CI.

### Gates (all pass)
ruff 0 · pyright 0 · pytest 20/20 (cov 48%) · tsc 0 · biome clean

## [0.1.1] - 2026-08-07 (assfix re-run)

### Fixed
- **Persistence round-trip test fixed** — `get_stop_times` filters from "now" by default; the
  test's static 08:00 fixture was dropped at runtime. Explicit deterministic window
  (`datetime(2026, 1, 5, 7, 0)` — a Monday within the fixture calendar) → 16/16 tests pass.
- **`POST /api/shutdown`** self-termination endpoint added (fleet standard).
- **Deleted dead `web_sota/backend`** — legacy duplicate (port 8000, CORS `*`) unreferenced by
  start.ps1/package.json; the real backend is `src/gtfs_mcp/main.py` on 10913.

### Verified fixed since 08-03 (no code change needed this pass)
- CORS: explicit origins + regex (config.py/main.py/transport), no `["*"]`
- `.env.example` bundling (native/build.ps1 + tauri.conf.json)
- MCPB 3-4-100 (system 3253 / user 4235 / examples 125), run_server.py + `__main__.py`
- `/api/capabilities`, `/api/skills`, `/api/v1/diagnostics`, `/api/v1/status`
- CUA config on 10913 with nav_routes; `useZoom()` + backend-status listener
- Pages: Tools, Skills, Help added (9 pages total); dashboard live fetches (no fake KPIs)
- llms-full.txt regenerated (08-03); @tauri-apps/api in deps; pre-commit + CI present

### Gates (all pass)
ruff 0 · pyright 0 · pytest 16/16 (cov 57%) · tsc 0 · biome clean

### Remaining (deferred, MEDIUM)
low-contrast `text-slate-400/500` ×42, `text-xs` ×31, no Prefab cards, no `@mcp.resource`,
no Zustand store, `@mcp.prompt` absent.

## [0.1.0] - 2026-08-04 (GTFS explainer)

### Added

- **Dashboard hero**: acronym expansion ("General Transit Feed Specification"),
  compact explainer of what GTFS is, and scale stats (10,000+ public feeds;
  Vienna: 4,624 stops, 326k trips, 6.1M departure times).
- **Help page "What is GTFS?" card**: full background - acronym, history
  timeline (2005 TriMet/Google Portland -> 2006 open spec -> 2010 renamed
  General -> 2022 MobilityData/ISO 17639), who publishes (Wiener Linien,
  MTA, TfL, BVG/VBB, RATP/IDFM, CTA, MBTA, TTC, SBB; consumers Google Maps,
  Apple Maps, Transit, Moovit, Citymapper), the scale of a single city feed,
  and the parsing gnarliness (times >24:00, station hierarchies, missing
  calendars, malformed rows).
- **README "What is GTFS?" section** (history table, adoption, scale,
  parsing notes) and a **Tech Stack table** (FastMCP 3.4, FastAPI, SQLite,
  React 19/Vite 7/Tailwind 3, Tauri 2/NSIS, ruff/pyright/pytest/Biome/
  Playwright).
- Playwright e2e assertion for the dashboard hero (13 tests).

## [0.1.0] - 2026-08-04 (incremental)

### Added

- **SQLite persistence for parsed feed data** (`data/gtfs_mcp.db`): every
  parsed row (stops, routes, trips, stop_times, calendar, calendar_dates,
  agencies, feed_info) is stored as JSON blobs with original order. Feeds are
  restored from the store on restart - no re-download. A different feed URL
  invalidates the cached copy.
- **Vienna is the default feed**: `GTFS_MCP_DEFAULT_FEED_URL` now defaults to
  the Wiener Linien GTFS zip; loaded at startup as feed id `default` unless a
  stored copy already exists.
- Persistence test suite: round-trip, URL invalidation, `load_all_from_db`
  (16 tests, 57% coverage).

## [0.1.0] - 2026-08-03

### Security

- `native/tauri.conf.json` + `native/build.ps1` now bundle `.env.example`,
  never `.env` (API key leak fix)
- CORS hardened everywhere: removed `allow_origins=["*"]` from
  `web_sota/backend/server.py` and `config.py`; fleet standard regex
  (Tailscale/LAN/CGNAT/tauri) applied in `main.py` and `transport.py`
- Added root `.env.example`

### Added

- `/api/capabilities`, `/api/status`, `/api/v1/health`, `/api/v1/diagnostics`
- LLM endpoints: `/api/llm/providers`, `/api/llm/discover`,
  `/api/llm/chat/stream` (NDJSON), `/api/llm/chat`
- Skills: `/api/skills`, `/skill/{name}` with `gtfs-transit-expert` skill
- Log ring buffer: `/api/logs`, `/api/logs/stats`, `/api/logs/export`,
  `DELETE /api/logs` (in-package, replaces unwired web_sota backend)
- MCP tools: `status()`, `shutdown()` (7 total)
- SOTA docstrings on all tools (Annotated+Field, Return Format, Examples,
  annotations, dialogic returns)
- `run_server.py` dual-transport entry + `gtfs-mcp-backend.spec` (PyInstaller)
- `__main__.py` (`python -m gtfs_mcp` now works)
- Session context injection: `.claude-plugin/`, `.cursorrules`/`.windsurfrules`
  session section, `copilot-instructions.md`, `.opencode/skills/`,
  `.agents/skills/`
- CI workflow (ruff, pyright, pytest, tsc, biome), `.pre-commit-config.yaml`,
  `.gitattributes`, `docs/CONFIGURATION.md`, `docs/DEVELOPMENT.md`,
  `docs/TOOLS.md`
- Dashboard rewritten: real health KPIs with exponential backoff, live logs,
  backend-status listener (Tauri event + HTTP polling), `data-testid`s

### Fixed

- `gtfs_parser.py`: `datetime.date | None` TypeError (pytest could not
  collect), `weekday` undefined in service calendar check
- `feed_discovery.py`: syntax errors (`for feed in data:""`, truncated return)
- `realtime.py`/`realtime_service.py`/`config_fixed.py`: deleted dead code
  (unmounted, broken imports, orphan duplicate)
- `db/models.py`: `schema="public"` and JSONB removed (SQLite compatibility)
- Default feed auto-add switched from fake `example.com` URL to
  `GTFS_MCP_DEFAULT_FEED_URL` (non-fatal on failure)
- `transport.py`: `run_http_async()` replaced with uvicorn.Server + CORS
- Ports: config 8000 -> 10913, backend.rs 10700 -> 10913, cua config 10700 ->
  10913, README/CSP updated
- Tests rewritten against the current API surface (13 tests, 47% coverage)

### Changed

- pyproject: ruff moved to dev deps, black/isort/mypy removed, pyright added,
  PEP 735 `[dependency-groups]`, pytest coverage config
- `start.ps1`: port zombie clearing, readiness polling, browser auto-open,
  HTTP transport mode
- `justfile`: `serve`/`dev`/`test`/`types`/`gates-green`/`certify`/`e2e`
  recipes; stub `sync-data` removed
- `llms.txt`/`llms-full.txt` regenerated (were another repo's GLAMA docs)
- MCPB 3-4-100 prompts rewritten (3064/4120 words, 125 examples)
- `mcpb-pack.ps1`: fresh src -> mcpb/src staging before pack

### Infrastructure

- D: drive was 100% full mid-run; fleet build junk (target/, dist/, stale
  .venv) cleaned after user approval (~138 GB freed)
