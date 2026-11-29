# ProCowork (Claude) in ArcGIS Pro

> **Disclaimer: experimental project, use at your own risk.** This is not an
> Esri product or solution and is not supported, endorsed, or reviewed by Esri in any way.
> The add-in runs by default in **YOLO mode**: generated code executes
> automatically on your open project, without an approval prompt. Code
> generated and run in this mode can be harmful to your project or your
> computer — up to and including data loss or corruption. Use it with caution,
> keep backups, and proceed entirely at your own risk.

A native ArcGIS Pro add-in that embeds **Claude as a dockable chat panel**. You type a
prompt; Claude **writes Python/ArcPy and runs it on your live, open project** — adding
fields, editing data, running geoprocessing, opening cursors, manipulating the map — and
streams the code and results back into the panel.

It runs the **Claude Code engine** headless behind a custom WPF panel, so it uses **your
Claude Code login (Pro/Max subscription, or an API key)** — no hard-coded key.

> ⚠️ **Auto-run.** By design, generated code executes immediately on your open project
> (no approval prompt). Tick **Show tool details** in the panel to see each call's code and
> results; they are hidden by default. Keep unsaved work backed up; see [Safety](#safety).

![ProCowork inside ArcGIS Pro: a prompt in the dock pane, Claude's answer with a summary table, and the Water_Main layer re-symbolized by material on the live map](docs/screenshot.png)

*One prompt, one turn: Claude reads the live layer, computes geodesic lengths by material, returns the table, and re-symbolizes the layer on the open map (Naperville water sample data).*

Full technical documentation (architecture, every Options setting, the bridge tool
reference, timeouts, troubleshooting) is in [`docs/index.html`](docs/index.html) — open it
in a browser from a local clone.

---

## How it works

Everything runs on your machine. The parts that touch the live project are **in-process**
inside ArcGIS Pro (the add-in's .NET code); the Claude engine is a local **child process**
that reaches into Pro over a loopback HTTP endpoint.

```
You type a prompt in the ProCowork dock pane   (WPF, in-process)
        │
        ▼
Claude Code engine   ── headless `claude`, your subscription / API key   (child process)
        │
        ├─ built-in tools (Bash / Read / Write / Edit) ───────────►  files on disk
        │
        └─ MCP tool call   (run_python_current, list_layers, …)
               │   JSON-RPC over HTTP POST http://127.0.0.1:<port>/mcp   (loopback)
               ▼
        BridgeService (C#)   ── persistent MCP server, owned by Module1, lives the whole
               │                 Pro session (in-process — same process as ArcGIS Pro)
               │
               ├─ read ops ───────►  AppStateOps   (.NET SDK on Pro's CIM thread; no arcpy,
               │                      no "CURRENT")  ·  list_layers, get_field_list,
               │                      describe_layer, feature_count, select_by_attribute,
               │                      zoom_to_layer, ping
               │
               └─ run_python_* / data writes ──►  ScriptRunner ──►  RunScript.pyt
                                      one fresh foreground geoprocessing tool per call;
                                      resolves arcpy.mp.ArcGISProject("CURRENT") best-effort
               │
               ▼
        LIVE project & map   ──  results stream back up the same path to the panel
```

The key constraint: `arcpy.mp.ArcGISProject("CURRENT")` only resolves **inside Pro's own
Python on the foreground thread**. The old design kept a long-lived Python daemon there,
which could go stale. This design flips it: a persistent **C# bridge** owns the session and,
per request, either answers instantly from the .NET SDK (reads) or stands up **one fresh
ArcPy geoprocessing tool** (`RunScript.pyt`) that resolves `CURRENT` and runs Claude's
code — so there's no daemon to outlive its host. The centerpiece tool is
**`run_python_current(code)`** (arbitrary ArcPy on the live map); curated tools
(`list_layers`, `add_field`, `search_cursor`, …) ride the same bridge.

The tools are selection-aware the way Pro is: `list_layers` reports each layer's
current selection and definition query, and the data tools take `selected_only` so
"calculate this for the selected parcels" touches the selected parcels — while a
data-source path always means the whole dataset. `run_geoprocessing` can add its
outputs to the map (including `memory\` intermediates), and `describe_layer` reports
the spatial reference's type and unit so distance/area math is done in the right units.

The bridge's loopback port is ephemeral (chosen at startup) and handed to the engine as an
HTTP MCP server URL in the generated `.mcp.<pid>.json` (one per Pro process). It starts **automatically** with the
add-in — there's no button to press and nothing to keep alive.

---

## Prerequisites

- **Windows** + **ArcGIS Pro 3.7 or 3.8** (earlier releases are not supported). One build
  serves both: it targets `net10.0-windows` and compiles against the 3.7 SDK.
- **ArcGIS Pro SDK for .NET** + **Visual Studio 2022 (or newer)** + the **.NET 10 SDK**.
- **Claude Code** installed and **logged in with your Pro/Max subscription**
  (`claude` then `/login`). No Anthropic API key required.
- A project with some layers for testing.

> Verified: built on Pro **3.7.0** (.NET **10.0.301** SDK, VS 18 MSBuild). On Pro
> **3.8.1** (.NET 10.0.402 SDK) the build is clean, its references to Pro's assemblies
> resolve, and the ArcPy write path passes headless; the panel has not yet been exercised
> inside the 3.8 UI.

---

## Build & install

1. Open `ArcGISClaude.sln` in Visual Studio (with the ArcGIS Pro SDK installed).
2. **Build** (Release, x64). The Esri build targets produce
   `src\ArcGISClaude\bin\x64\Release\ArcGISClaude.esriAddinX` and install it into
   `Documents\ArcGIS\AddIns\ArcGISPro\` (one copy, replacing the installed version), so the
   next Pro start picks it up. You can also double-click the `.esriAddinX` to install it.

Command-line build (note: must use **full-framework MSBuild**, not `dotnet build`):

```powershell
# dotnet build COMPILES but cannot run the Esri packaging task (it uses CodeTaskFactory,
# unsupported by the .NET-Core MSBuild), so it won't produce the .esriAddinX.
# Note: full MSBuild rejects dotnet-style -c; use -p:Configuration=.
$msb = "C:\Program Files\Microsoft Visual Studio\18\Community\MSBuild\Current\Bin\amd64\MSBuild.exe"
$env:PATH = "$env:ProgramFiles\dotnet;$env:PATH"   # SDK resolver needs dotnet on PATH
& $msb .\src\ArcGISClaude\ArcGISClaude.csproj -restore -t:Rebuild -p:Configuration=Release -p:Platform=x64
```

Before changing a tool, run the two automated checks (plain Python, no ArcPy). The first fails when
the tool catalog and its C# / Python handlers disagree; the second fails when the rule that
picks a data-source path (every row) or a live layer (the selection) changes.

```powershell
python tests\check_tool_catalogs.py
python tests\test_layer_or_path.py
```

---

## First run

1. Make sure you've logged into Claude Code with your subscription once (`claude`, then
   `/login`).
2. In ArcGIS Pro, open a project, then go to the **ProCowork** ribbon tab.
3. Click **Chat** to open the panel. Type a request and press **Enter**. The live-project
   bridge is already running — it starts automatically with the add-in, so there's no
   "Start Bridge" step.

The status bar shows the model and that it's using your subscription, and a thin strip
under it pulses while a request is being worked on. By default the engine
uses model `claude-opus-5-5`; pick a different one from the **Model** dropdown on
**Options ▸ ProCowork** (or leave it blank to use Claude Code's own default).

### Try it
- "List the layers in the current map."
- "Add a DOUBLE field POP_DEN to Parcels and set it to POP / AREASQMI."
- "Select parcels where POP_DEN > 5000 and zoom to them."
- "Give me the 5 highest POP_DEN parcels."
- "Set ZONE to 'R' for the parcels I have selected." — only the selection is touched.
- "Buffer Roads by 100 meters and add the result to the map."
- "Symbolize Parcels by POP_DEN with 5 graduated classes and label them by NAME."
- "Export the current layout to PDF in the project folder."

Changes appear live in the project. Tick **Show tool details** to see Claude's generated
ArcPy and its output inline.

---

## Authentication

Configure under **Options ▸ ProCowork**:

- **Claude subscription (Pro/Max login)** — *default, recommended.* Uses your stored
  Claude Code credentials. The add-in deliberately removes any `ANTHROPIC_API_KEY` from the
  engine's environment so it doesn't override your subscription.
- **OAuth token** — paste a token from `claude setup-token` (stored DPAPI-encrypted).
- **API key** — paste an `ANTHROPIC_API_KEY` (per-token billing; DPAPI-encrypted).

> Subscription-funded headless usage draws on the monthly **Agent SDK credit** (separate
> from interactive limits). Distributing this add-in for *other* users to run on *their*
> subscriptions isn't permitted by Anthropic's terms — use API keys / Console / Team auth
> for that.

---

## Safety

Generated code runs automatically and some edits are irreversible. The bundled `CLAUDE.md`
instructs Claude to use **edit sessions** (so a failure rolls back), **back up** layers
before destructive ops, and **state row counts** before deletes. The tools themselves add
three guards: `update_field` runs in an edit session (a failure part-way changes nothing,
and versioned enterprise data accepts the edit; feature services have no edit session, so
rows written before a failure stay written), a data tool asked for `selected_only` **refuses** when nothing is selected
(rather than quietly hitting every row), and `ping` reports `unsaved_edits` so Claude
asks you to save or discard Pro's own pending edits before ArcPy writes to the same
workspace. To reintroduce an approval step, change `PermissionMode` in `EngineSettings`
from `bypassPermissions` to `acceptEdits` (and add an allow-list) — the architecture
supports a future approval card without rework.

---

## Troubleshooting

- **"claude not found"** — install Claude Code and log in; or set the path on
  **Options ▸ ProCowork**.
- **Live tools say the bridge isn't responding** — the bridge starts automatically with the
  add-in, so this usually means Pro is still loading or the add-in didn't load. Confirm the
  **ProCowork** ribbon tab is present, then retry; disk/Bash analysis works regardless. Check
  `%USERPROFILE%\.arcgis_claude\bridge.log` if it persists.
- **It's billing my API account, not my subscription** — an `ANTHROPIC_API_KEY` is set
  somewhere with higher precedence. Use subscription mode (which strips it) and confirm via
  the status bar / **Options ▸ ProCowork ▸ Check**.
- **Edits don't appear** — reads and map/selection writes run on Pro's CIM thread and ArcPy
  runs on the foreground GP thread, so edits generally show up live; if a data write doesn't
  refresh, re-run the request or refresh the layer.
- **It changed every row, not my selection** — a data-source *path* always means the whole
  dataset; only the live *layer* carries your selection and definition query. Say "the
  selected …" and Claude uses `selected_only` (or the layer object); `list_layers` shows the
  selection count so it can tell. Ask for the layer explicitly if it picked the path.
- **The first request after Pro starts is slow** — Pro initialises its Python toolbox
  machinery on the first geoprocessing call, which can take a minute or more; later calls
  take milliseconds. The bridge's 290-second cap only takes effect once that first tool yields.
- **"No active map view"** — a layout or the Catalog view is active. Click a map tab, or
  tell Claude which map to use (`ping` lists them). Tools never guess another map: a
  same-named layer there could be different data.
- **The engine won't start: "not a valid model id"** — the **Model** box on
  **Options ▸ ProCowork** holds characters a model id can't contain. Pick one from the
  dropdown or clear it.

---

## Project layout

```
ArcGISClaude.sln
src/ArcGISClaude/
  Config.daml                 ribbon tab, dock pane, Chat button, options page
  Module1.cs                  paths, owns the BridgeService, workspace + .mcp.<pid>.json seeding, settings load
  Engine/                     ClaudeCodeProcess, StreamJsonReader, AuthResolver, ClaudeLocator, EngineSettings
  Bridge/                     BridgeService (loopback MCP-over-HTTP server), McpTools (tool catalog), AppStateOps (.NET read path), ScriptRunner (per-call ArcPy tool)
  UI/                         ChatDockPane (View/VM), item view models, templates
  Options/                    AuthOptionsPage (View/VM), AuthSettingsStore (DPAPI)
  Python/                     RunScript.pyt (per-call ArcPy executor)
  Workspace/CLAUDE.md         "Claude's own file" — the embedded assistant's instructions
                              (authoritative; re-seeded to the user workspace when it changes)
  Workspace/reference/        on-demand ArcPy recipe sheets it points at (mapping.md, data.md)
  Images/                     ribbon icons (placeholders — replace with real art)
tests/
  check_tool_catalogs.py      tool catalog vs C# / Python handlers (plain Python)
  test_layer_or_path.py       RunScript's path-vs-layer rule, with a stub arcpy
```

Runtime workspace (engine cwd): `%USERPROFILE%\Documents\ArcGIS\ClaudeWorkspace\` — holds
`CLAUDE.md` and `reference\*.md` (re-seeded from the shipped template whenever the template
changes; edit the repo copies, not these) and the generated `.mcp.<pid>.json`. The bridge's request/result handoff
uses geoprocessing string parameters rather than files; diagnostics are written to
`%USERPROFILE%\.arcgis_claude\bridge.log`.

---

## Status

MVP. Implemented: add-in shell, headless engine + native Markdown rendering (Markdig →
themed WPF: headings, lists, links, code blocks, and real tables — matching Pro's dark and
light themes), subscription auth, the persistent **C# execution bridge** (in-process MCP
server over loopback HTTP, .NET fast-path reads + a per-call ArcPy tool for writes — no
Python child processes at all), the `run_python_current` centerpiece plus selection-aware
curated tools, Pro-verified ArcPy guidance with on-demand recipe sheets (`Workspace/reference/`),
a work-in-progress pulse indicator, and the options page (auth + model dropdown). Not yet:
token-level streaming and the optional approval gate.
