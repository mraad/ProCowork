# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

An ArcGIS Pro **add-in** ("ProCowork in ArcGIS Pro") that embeds the Claude Code engine as a dockable WPF chat panel. Claude writes Python/ArcPy and runs it on the user's live, open project. Windows + ArcGIS Pro only. See `README.md` for the user-facing overview; this file is the developer orientation.

## Build

The automated checks are plain Python, no ArcPy: `python tests/check_tool_catalogs.py` fails when the three tool lists below disagree, and `python tests/test_layer_or_path.py` pins RunScript's path-vs-layer rule (with a stub `arcpy`). This is a Windows/ArcGIS Pro SDK project — it does not build on macOS/Linux, and it does not run outside ArcGIS Pro.

- **Must use full-framework MSBuild, not `dotnet build`.** `dotnet build` compiles but cannot run the Esri `.esriAddinX` packaging task (it uses `CodeTaskFactory`, unsupported by .NET-Core MSBuild), so no add-in is produced. Always **Release, x64**.
- Requires: ArcGIS Pro SDK for .NET, Visual Studio 2022+, .NET 10 SDK, with `dotnet` on PATH (the SDK resolver needs it).
- Build in VS (Release|x64) — Esri targets produce `src\ArcGISClaude\bin\x64\Release\ArcGISClaude.esriAddinX`, auto-register it with Pro, and the `DeployAddinToProFolder` target copies it under `Documents\ArcGIS\AddIns\ArcGISPro\` (handles OneDrive/Parallels Documents redirection): into the `{add-in id}\` subfolder if `RegisterAddIn` installed there, else the folder itself, so only one copy exists. Building therefore replaces your installed add-in.
- Command line (note: full-framework MSBuild rejects `dotnet`-style `-c` — use
  `-p:Configuration=`; `-restore` picks up new PackageReferences):
  ```powershell
  & "C:\Program Files\Microsoft Visual Studio\18\Community\MSBuild\Current\Bin\amd64\MSBuild.exe" `
    .\src\ArcGISClaude\ArcGISClaude.csproj -restore -t:Rebuild -p:Configuration=Release -p:Platform=x64
  ```
- Quick sanity check for the Python toolbox (no ArcPy needed):
  ```bash
  python -c "import ast; ast.parse(open('RunScript.pyt').read()); print('parses OK')"
  ```

### Version bump
The add-in version lives in two places that must match: `<Version>` in `ArcGISClaude.csproj` (also what `BridgeService` reports as the MCP server version) and `version=` on `<AddInInfo>` in `Config.daml`. Bump both; `desktopVersion` is the *minimum* Pro, not part of the version bump.

### Supported Pro versions
Only **Pro 3.7 and 3.8** are supported, by one build (both .NET 10): `ArcGISClaude.csproj` compiles `net10.0-windows` against `Esri.ArcGISPro.Extensions30` `3.7.*`, the oldest supported release, and `Config.daml` declares `desktopVersion="3.7"`. Keep the SDK at 3.7 even on a 3.8 machine, or 3.7 is dropped. Pro 3.6 and earlier are not supported: don't add fallback targets or instructions for them.

### Dependency rule
All ArcGIS Pro assemblies and Newtonsoft.Json (pinned to `13.0.3`, the oldest a supported Pro ships) use `<ExcludeAssets>runtime</ExcludeAssets>` — Pro provides them at runtime; shipping our own copies causes assembly-load/binding conflicts. Keep this on any new PackageReference that Pro already supplies.

The flip side, for packages Pro does **not** ship (e.g. Markdig): the csproj sets `CopyLocalLockFileAssemblies=true` because .NET-SDK class libraries don't copy NuGet runtime assemblies to the output by default (they're resolved from the NuGet cache via `deps.json`) — but Pro loads the add-in from its deployed folder, where no such resolution exists. Without it the build "succeeds" and the add-in crashes at runtime. When adding such a package, verify its DLL lands inside the `.esriAddinX` (`Install/<name>.dll`).

## Architecture: two processes, one loopback bridge

The system spans two processes, both local:

1. **The add-in (in-process, inside ArcGIS Pro)** — WPF panel + the C# that touches the live project, including `BridgeService`, an MCP streamable-HTTP server the engine talks to directly.
2. **The Claude Code engine** — a headless `claude` child process, one per chat session.

Data flow of one live-project tool call:
`chat panel → engine (child) → HTTP POST /mcp → BridgeService (in-process) → AppStateOps (reads) or ScriptRunner→RunScript.pyt (writes) → live map → results stream back up`.

**Why the bridge exists (the core constraint):** `arcpy.mp.ArcGISProject("CURRENT")` only resolves inside Pro's own Python on the foreground GP thread. Rather than keep a long-lived Python daemon there (which goes stale), a persistent **C# bridge** owns the session and, per request, either answers instantly from the .NET SDK (reads) or stands up **one fresh ArcPy geoprocessing tool** (writes) — no daemon to outlive its host.

### Ownership & lifecycle (who owns what)
- `Module1` (the add-in Module, `autoLoad="true"`) owns **`BridgeService`** for the whole Pro session. It starts the bridge *first* (to learn the loopback port), then seeds the workspace + this process's `.mcp.<pid>.json`. The bridge is fully automatic — no UI to start/stop it.
- `ChatDockPaneViewModel` owns the **Claude engine** (`ClaudeCodeProcess`), one per chat session, and respawns it (`EnsureEngine`) if it dies. Detaches events + disposes the old one to avoid handle/subscription leaks.

### The bridge protocol (`Bridge/BridgeService.cs`)
- MCP **streamable HTTP** served in-process: stateless `POST /mcp` with a JSON-RPC 2.0 body, answered with a single `application/json` response (no SSE, no session id, no python child). Tool catalog lives in `Bridge/McpTools.cs` as one JSON literal.
- Loopback only, **ephemeral port** (OS-chosen at startup). Raw `TcpListener` + minimal hand-rolled HTTP/1.1, deliberately *not* `HttpListener` — HTTP.sys URL ACLs won't let a non-admin process bind the `127.0.0.1` literal, and `HttpListener` can't bind port 0.
- URL + Bearer token are written into the generated `.mcp.<pid>.json` (`"type": "http"`), one file per Pro process and rewritten each session (the port and token change). The engine runs with `--strict-mcp-config`, so a second Pro window's file (or a shared `.mcp.json` from an older build) can never point it at the wrong project; the file is deleted on shutdown.
- **Serial dispatch** — a `SemaphoreSlim(1,1)` gate around `tools/call` dispatch guarantees one tool call at a time, no GP re-entrancy. `initialize`/`tools/list`/`ping` answer outside the gate so they never block behind a long GP run.

### Read path vs write path (`DispatchAsync`)
- **Reads** (`list_layers`, `get_field_list`, `describe_layer`, `feature_count`, `select_by_attribute`, `zoom_to_layer`, `ping`) → `AppStateOps` on Pro's CIM thread via the .NET SDK. **No ArcPy, no `"CURRENT"`** — fast and works even with no project open.
- **Everything else** (`run_python_*`, `add_field`, `calc_field`, `update_field`, `search_cursor`, `run_geoprocessing`) → `ScriptRunner` runs `RunScript.pyt\RunScript` as a **fresh foreground GP tool per call** (`GPExecuteToolFlags.GPThread | RefreshProjectItems`: kept out of the user's GP history, but new datasets show in the Catalog pane). Request JSON is the tool's input `GPString`; result JSON is a derived `GPString` read from `IGPResult.ReturnValue`, so this path uses no file polling, watcher, or IPC spool. 290 s timeout (just under the 320 s per-request timeout in `.mcp.<pid>.json`) — note the GP framework only honours the cancel once the tool yields, so a hung first call can overrun it.
- **Path vs layer is a semantic split, not just robustness.** A data-source path (from `list_layers`' `source`) is the whole dataset and needs no `CURRENT`; a live layer object is the user's view — arcpy cursors and GP tools given it honour the layer's selection and definition query. The curated data ops default to the path and take `selected_only` to switch to the layer (`RunScript._target`, which refuses when nothing is selected). `list_layers`/`feature_count`/`describe_layer` report `selected` and `definition_query` so the engine can tell which the user means.
- Result shaping is for a language model: optional keys are omitted rather than emitted as null/false, `run_python_*` drops empty stdout/result/error, and tracebacks are trimmed to the generated code's frames (`RunScript._format_error`) — every character comes back into the engine's context.
- Three things must agree: `McpTools` (catalog + arg names), `AppStateOps.Handlers`, and RunScript's `OPS` (+ the arguments each handler reads). `tests/check_tool_catalogs.py` checks the names; the argument names are still checked by hand.
- Verified facts about the in-Pro Python that the workspace `CLAUDE.md` relies on (Pro 3.7): GP environments reset per call (each call is its own tool run); `m.addDataFromPath` fails on the `memory\` workspace (use `MakeFeatureLayer` + `m.addLayer` — `RunScript._add_dataset` does this for `add_to_map`); nested GP outputs are never auto-added to the map; `os.getcwd()` is the project home folder, not the workspace.

### Engine wiring (`Engine/`)
- `ClaudeCodeProcess` spawns `claude -p --output-format stream-json --input-format stream-json --verbose --mcp-config <path>` + `--permission-mode` + `--model`. stdin = user turns as stream-json; stdout = one JSON event per line. `StreamJsonReader` parses events; `ChatDockPaneViewModel.HandleEvent` maps `system/init`, `assistant`, `user` (tool results), `result` to view models.
- `AuthResolver.Apply` shapes the child env by `AuthMode`. **In Subscription mode it strips `ANTHROPIC_API_KEY`/`ANTHROPIC_AUTH_TOKEN`** so the subscription login isn't silently overridden into API billing. `EngineSettings` defaults: model `claude-opus-5-5` (the Options dropdown's `KnownModels` list lives in `AuthOptionsViewModel`; keep both current when model ids change), `PermissionMode = "bypassPermissions"` (auto-run, no approval prompt). To reintroduce an approval gate, change `PermissionMode` to `acceptEdits`/`default` — the design supports it without rework.
- Auth secrets are stored DPAPI-encrypted (`Options/AuthSettingsStore`).

### Rendering (`UI/`)
Engine emits Markdown → `MarkdownToHtml` (Markdig: pipe tables, autolinks, strikethrough — deliberately *not* `UseAdvancedExtensions()`, so it never emits tags the presenter can't render) → `HtmlPresenter` renders the HTML subset as themed native WPF (headings, lists incl. nested, tables with shaded header row, blockquote, hr, links, code). Two hard-won invariants:
- `MarkdownToHtml.Convert` first **unwraps ` ```markdown `/` ```md ` fences** — the engine sometimes wraps its answer (tables especially) in one, which would otherwise render as a raw-pipe code block. Real code fences pass through.
- `HtmlPresenter` must tolerate malformed HTML (the engine's Markdown is not always well-formed), and any tag Markdig can emit needs a parser case — if you add a Markdig extension, extend the presenter to match.

Tool-call cards (generated code + results) are toggled by `ShowToolOutputs`. A thin indeterminate `ProgressBar` under the status bar shows while `IsTurnActive` (pure XAML in `ChatDockPaneView.xaml`; both `IsIndeterminate` and `Visibility` are bound so the marquee storyboard doesn't run while hidden, and its `Foreground` is an Esri theme brush so it follows both themes).

## Filesystem locations (resolved in `Module1.AppPaths`)
- **Workspace** (engine cwd): `Documents\ArcGIS\ClaudeWorkspace\` — holds the seeded `CLAUDE.md` + `reference\*.md` and the generated `.mcp.<pid>.json`. Uses `MyDocuments` (not `%USERPROFILE%\Documents`) so redirected Documents (OneDrive/Parallels) resolves.
- **Bridge diagnostics**: `%USERPROFILE%\.arcgis_claude\bridge.log`.

## Two different CLAUDE.md files — don't confuse them
- **This file** (`/CLAUDE.md`) — guidance for developing this repo.
- **`src/ArcGISClaude/Workspace/CLAUDE.md`** — a **shipped runtime artifact**: the system-prompt-level instructions for the *embedded* Claude that drives the live map (how to use the `arcgis_bridge` tools, the path-vs-layer rule, ArcPy pitfalls, safety rules, output formatting). `Workspace/reference/mapping.md` and `data.md` are the on-demand recipe sheets it points at (arcpy.mp / symbology / layouts; cursors / editing / SQL / rasters) — kept out of the always-loaded file so they cost context only when needed. Every snippet in them was run in Pro 3.7; keep it that way when editing. Edit these to change the embedded assistant's behavior, not to document the build. The template folder is **authoritative**: `Module1.EnsureWorkspace` re-seeds any file that differs, so edits made directly under `Documents\ArcGIS\ClaudeWorkspace\` are overwritten on the next Pro start — customize here, in the repo.

## Conventions
- C# in `src/ArcGISClaude/`, grouped by concern: `Engine/`, `Bridge/`, `UI/`, `Options/`, `Python/`, `Workspace/`. `Nullable`/`ImplicitUsings` are **disabled**; explicit `using`s, `internal sealed` classes, doc-comments explaining *why*.
- DAML (`Config.daml`) declares the ribbon tab, `Chat` button, dock pane, and options page; its `className` attributes bind to the C# classes by name.
- `ponytail:` comments mark deliberate simplifications and name the upgrade path — respect them; don't "fix" them without cause.
