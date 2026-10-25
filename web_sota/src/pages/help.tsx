import {
  Cpu,
  Database,
  Globe,
  HelpCircle,
  Network,
  Server,
  Terminal,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

const SECTIONS: Array<{
  icon: typeof Server;
  title: string;
  lines: string[];
}> = [
  {
    icon: Server,
    title: "Architecture",
    lines: [
      "FastMCP 3.4 server for GTFS transit schedule data.",
      "FastAPI backend: REST endpoints + MCP streamable HTTP at /mcp.",
      "7 MCP tools: add_feed, list_feeds, find_stops, get_departures, get_stop_info, status, shutdown.",
      "React webapp (Vite) talks to the backend over HTTP; MCP clients talk to /mcp.",
      "Optional Tauri desktop wrapper embeds the frozen backend.",
    ],
  },
  {
    icon: Network,
    title: "Ports",
    lines: [
      "Backend: 127.0.0.1:10913 (REST + /mcp + /health).",
      "Frontend: 127.0.0.1:10912 (Vite dev server, proxies /api, /mcp, /health).",
      "Registered in mcp-central-docs/operations/WEBAPP_PORTS.md.",
    ],
  },
  {
    icon: Cpu,
    title: "Environment",
    lines: [
      "Copy .env.example to .env at the repo root.",
      "GTFS_MCP_PORT / GTFS_MCP_HOST - backend binding (default 10913 / 127.0.0.1).",
      "GTFS_MCP_DEFAULT_FEED_URL - optional feed loaded at startup.",
      "GTFS_MCP_DISCOVERY__TRANSITFEEDS_API_KEY - feed discovery key.",
      "MCP_TRANSPORT=http with MCP_PORT=10913 - HTTP mode via python -m gtfs_mcp.",
    ],
  },
  {
    icon: Terminal,
    title: "Troubleshooting",
    lines: [
      "Webapp Offline: backend not running on 10913 - start with `uv run -m gtfs_mcp --http --port 10913`.",
      "add_feed fails: URL must serve a real GTFS zip; check with a browser.",
      "Empty departures: stop may have no stop_times or the feed lacks calendar data.",
      "Chat disabled: start Ollama (11434) or LM Studio (1234) and reload.",
      "Logs: /api/logs ring buffer or the Logging page.",
    ],
  },
  {
    icon: Globe,
    title: "Sources & presets",
    lines: [
      "Sources page: 20 curated city feeds (Vienna verified, Munich, Berlin, Hamburg, Paris, London, NYC, Boston...).",
      "Verified badge = known-good URL. Community badge = best effort, check the notes field.",
      "KeyRound badge (Tokyo, Singapore) needs a free API key first.",
      "One click POSTs /v1/feeds/from-preset; parsing progress appears on the Feeds depot page.",
      "Backend list: GET /v1/presets. MCP: list_presets tool.",
    ],
  },
  {
    icon: Database,
    title: "Depot & parsing lifecycle",
    lines: [
      "Feeds page = the depot: SQLite (data/gtfs_mcp.db) + data/<feed_id>/*.txt + in-memory index.",
      "Stages: queued -> downloading -> extracting -> parsing -> persisting -> done (or failed). Poll GET /v1/jobs.",
      "Per-feed: counts (stops/routes/trips), progress bar, refresh (force re-download), delete (memory+SQLite+dir).",
      "MCP: depot_stats, remove_feed. REST: GET /v1/depot/stats, DELETE /v1/feeds/{id}, POST /v1/feeds/{id}/refresh.",
    ],
  },
  {
    icon: Database,
    title: "Export to publictransport-mcp",
    lines: [
      "Trash/download icons on each depot row: export copies *.txt into a per-city folder publictransport-mcp/scripts/gtfs_data/cities/<feed_id>/ + manifest.json (plus cities/index.json). Never touches the shared extracted/ Vienna files.",
      "publictransport-mcp's live reader still points at extracted/ (Vienna) - per-city data switching over there is a separate change; cities/index.json lists what is ready for it.",
      "REST: POST /v1/feeds/{id}/export {target: publictransport-mcp}. MCP: export_feed(feed_id).",
      "Counts travel in the manifest so the city app knows what it got.",
    ],
  },
  {
    icon: Globe,
    title: "Related Projects",
    lines: [
      "publictransport-mcp (Transit Hub) - city app consuming the same Wiener Linien GTFS feed: live map with schedule-interpolated pseudo-vehicle tracking, PostGIS backend, ports 3079/5433.",
      "gtfs-mcp is the general-purpose schedule server; publictransport-mcp is the transit consumer. Separate repos for historic reasons.",
      "https://github.com/sandraschi/publictransport-mcp",
    ],
  },
  {
    icon: Globe,
    title: "Resources",
    lines: [
      "docs/CONFIGURATION.md - environment reference.",
      "docs/DEVELOPMENT.md - build, test, release.",
      "docs/TOOLS.md - full tool + endpoint tables.",
      "llms-full.txt - machine-readable server reference.",
      "mcp-central-docs/ - fleet standards and patterns.",
    ],
  },
];

export function Help() {
  return (
    <div data-testid="help-page" className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold tracking-tight text-white">Help</h2>
        <p className="text-sm text-slate-300">
          What GTFS is, how this server works, and how to fix common issues.
        </p>
      </div>

      <Card
        data-testid="what-is-gtfs"
        className="border-slate-800 bg-slate-950/50"
      >
        <CardHeader className="pb-2">
          <CardTitle className="flex items-center gap-2 text-sm text-slate-200">
            <Globe className="h-4 w-4 text-blue-400" /> What is GTFS?
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4 text-sm leading-relaxed text-slate-300">
          <p>
            <strong className="text-slate-100">GTFS</strong> stands for{" "}
            <strong className="text-slate-100">
              General Transit Feed Specification
            </strong>{" "}
            - the open standard that transit agencies use to publish their
            schedules as data. A GTFS "feed" is a zip archive of CSV files:
            stops, routes, trips, stop times, and the calendar that says which
            trips run on which days. If you can look up a departure time in an
            app, a GTFS feed is very likely behind it.
          </p>

          <div>
            <p className="mb-1.5 font-medium text-slate-100">History</p>
            <ul className="space-y-1 list-disc pl-5">
              <li>
                <strong className="text-slate-100">2005</strong> - Google and
                TriMet (Portland's transit agency) design the format to power
                Google Maps Transit; the first city to launch is Portland.
              </li>
              <li>
                <strong className="text-slate-100">2006</strong> - The
                specification is published openly (then known as the "Google
                Transit Feed Specification").
              </li>
              <li>
                <strong className="text-slate-100">2010</strong> - Renamed
                "General Transit Feed Specification" and handed to the transit
                community as an open standard.
              </li>
              <li>
                <strong className="text-slate-100">2022</strong> - Stewardship
                sits with{" "}
                <strong className="text-slate-100">MobilityData</strong>{" "}
                (gtfs.org); GTFS becomes ISO 17639:2022.
              </li>
            </ul>
          </div>

          <div>
            <p className="mb-1.5 font-medium text-slate-100">
              Who publishes it?
            </p>
            <p>
              Thousands of agencies and metros worldwide -{" "}
              <strong className="text-slate-100">Wiener Linien</strong>{" "}
              (Vienna), MTA (New York), TfL (London), BVG/VBB (Berlin),
              RATP/IDFM (Paris), CTA (Chicago), MBTA (Boston), TTC (Toronto),
              SBB (Switzerland), and many more. The MobilityData catalog tracks
              10,000+ public feeds. Google Maps, Apple Maps, Transit, Moovit,
              Citymapper, and OpenTripPlanner all consume them.
            </p>
          </div>

          <div>
            <p className="mb-1.5 font-medium text-slate-100">The scale</p>
            <p>
              A single city feed is a small database: the Vienna (Wiener Linien)
              feed this server uses contains{" "}
              <strong className="text-slate-100">4,624 stops</strong>,{" "}
              <strong className="text-slate-100">681 routes</strong>,{" "}
              <strong className="text-slate-100">326,812 trips</strong>, and{" "}
              <strong className="text-slate-100">6.1 million stop times</strong>{" "}
              (scheduled departure/arrival events). Feeds routinely ship as
              50-300 MB zips.
            </p>
          </div>

          <div>
            <p className="mb-1.5 font-medium text-slate-100">
              Why parsing is gnarly
            </p>
            <ul className="space-y-1 list-disc pl-5">
              <li>
                CSV tables whose column order and presence vary by agency -
                optional files get omitted.
              </li>
              <li>
                Departure times past midnight are written as{" "}
                <code className="text-blue-400">24:15:00</code> (meaning 00:15
                the next day) - a trip that starts before midnight.
              </li>
              <li>
                Station hierarchies: platforms, entrances, and parent stations
                are separate stop records linked by ids.
              </li>
              <li>
                Some feeds ship only calendar_dates.txt exceptions with no
                regular calendar at all.
              </li>
              <li>
                Malformed rows, BOM markers, duplicate stop names, and
                agency-specific extra columns are common.
              </li>
            </ul>
            <p className="mt-1.5">
              This server exists to absorb all that variety so you can just ask
              for departures.
            </p>
          </div>
        </CardContent>
      </Card>

      <div className="grid gap-4 md:grid-cols-2">
        {SECTIONS.map((s) => (
          <Card key={s.title} className="border-slate-800 bg-slate-950/50">
            <CardHeader className="pb-2">
              <CardTitle className="flex items-center gap-2 text-sm text-slate-200">
                <s.icon className="h-4 w-4 text-blue-400" />
                {s.title}
              </CardTitle>
            </CardHeader>
            <CardContent>
              <ul className="space-y-1.5">
                {s.lines.map((line) => (
                  <li
                    key={line}
                    className="text-sm leading-relaxed text-slate-300"
                  >
                    {line}
                  </li>
                ))}
              </ul>
            </CardContent>
          </Card>
        ))}
      </div>

      <Card className="border-slate-800 bg-slate-950/50">
        <CardHeader className="pb-2">
          <CardTitle className="flex items-center gap-2 text-sm text-slate-200">
            <HelpCircle className="h-4 w-4 text-blue-400" />
            Quick Start
          </CardTitle>
        </CardHeader>
        <CardContent>
          <ol className="list-decimal space-y-1.5 pl-5 text-sm text-slate-300">
            <li>
              Pick a city on the <strong>Sources</strong> page (Vienna works out
              of the box) or add a feed URL on the <strong>Feeds</strong> depot
              page.
            </li>
            <li>
              Watch parsing progress on the depot, then search for a station on
              the <strong>Stops</strong> page and read its departures.
            </li>
            <li>
              Optionally export the Vienna feed to{" "}
              <strong>publictransport-mcp</strong> (download icon per depot row) for
              the live city map.
            </li>
            <li>
              Ask natural-language questions on the <strong>Chat</strong> page
              (requires a local LLM).
            </li>
            <li>
              Inspect the live tool surface on <strong>Tools</strong> and the
              skill docs on <strong>Skills</strong>.
            </li>
          </ol>
        </CardContent>
      </Card>
    </div>
  );
}
