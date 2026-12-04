# 00 — Desktop host: process architecture (functional specification)

> Clean-room functional specification. Derived from analysis notes; contains no original source or prompt text.
>
> Reference version: desktop app 4.29.0, bundling CLI 2.1.309 (first written against desktop 2.31226.1 / CLI 2.1.295; previously refreshed against desktop 3.1623.0 / CLI 2.1.304). Changed items are marked "(changed in desktop 3.x)" or "(changed by desktop 4.29.0)"; new items carry suffix IDs or are appended at the end of their section. The 4.29.0 tag means "absent from the 3.1623.0 spec, present in 4.29.0": the change may have landed anywhere in the later 3.x line, not necessarily in 4.0.

## 1. Purpose & scope

This document specifies the process architecture of a desktop application that hosts an agentic coding engine. It covers the window/view model, inter-process messaging rules, how the engine binary is installed and launched, session persistence, git worktree management, the embedded preview browser, the terminal, sandboxed helper processes, and runtime hardening. It does not cover the agent loop itself (see spec 01) or prompt assembly (see spec 02).

Out of scope: renderer UI layout, native add-on internals, the browser-extension messaging format and the task scheduler loop. None of these were analysed.

## 2. Concepts & data model

**Host app.** A desktop shell built on Electron. Its main window contains one embedded web view that loads the product's web front-end. A coding-session route inside that web app provides the coding UI.

**Multi-surface host (changed in desktop 3.x).** The host is no longer just "chat plus a coding tab". It now also owns:
- dedicated top-level windows for the product's visual-design surface (R15);
- a general-purpose browser pane that can open external sites as well as local dev servers (R8, R8a–R8f);
- a sandboxed renderer partition for agent-produced artifacts (R16);
- simulator tooling (R10a) and many more in-process MCP servers (below).

Computer use (specs 09 and 10) changed little in this release.

**Version line (changed by desktop 4.29.0).** 4.x is a version-line reset (the minor number is a build counter that restarted at the major bump). The observable deltas since 3.1623.0 are infrastructure: the utility-process model, the worktree pipeline (08 R8.1a, R8.5a), the simulator helper (R10, R10a) and packaging (R1b). No new user-facing Code-tab tools were found; the window set and the `ccd_*` tool roster are unchanged. The host runs on Electron 44.9.3 and requires macOS 13 or later. *Confidence: observed.*

**Engine.** A standalone command-line agent binary. The host never reimplements the agent loop. It launches the engine as a child process through the Agent SDK and talks to it over a bidirectional JSON stream (see 01 §R12).

**Engine install record** (directory layout, own naming):
```
<userData>/<engine-dir>/<engine-version>/<content-hash-prefix>/<binary>
   + a marker file recording that the hash was verified
```
Several versions can sit side by side. A separate variant directory holds an engine build for use inside a VM.

**Session record** (one JSON file per session):
```
<userData>/<sessions-dir>/<account-id>/<org-id>/local_<uuid>.json
{
  engine_session_id: str     # used to resume the engine conversation
  cwd: path
  worktree?: WorktreeRef
  title, created_at, ...     # UI metadata
}
```

**WorktreeRef**:
```
path:   <repo>/.claude/worktrees/<slug>-<6 hex chars>
branch: <prefix>/<slug>      # prefix comes from a setting, default "claude"
```
A JSON registry file in host storage lists all worktrees. A warm pool of pre-created worktrees may also be kept.

**Utility processes** (each a separate OS process):

| Role | Responsibility |
|---|---|
| pty host | spawn, write, resize, kill and scrollback for terminal PTYs |
| heavy work | git operations, headless terminal rendering, statistics |
| file index | fuzzy file search for @-mentions |
| transcript search | full-text search over past sessions |
| MCP runtime | hosts MCP servers directly |
| shell path | resolves the user's login-shell environment |
| stall sampler | profiles main-thread stalls |

*(changed by desktop 4.29.0)* The heavy-work role is now launched as about 20 separately named, single-purpose **services** from one worker bundle. Each service has its own RPC timeout and scheduling priority, and can optionally disclaim inherited OS privacy grants. Services cover git, terminal-screen rendering, worktree copy, worktree cleanup (deferred deletes, 08 R8.5a), storage scans, config reads, key conversion, transcript reads, diagnostics, file hashing, simulator accessibility and archive work. A crash or hang in one service does not take down the others. The other roles in the table are unchanged. *Confidence: observed.*

**Helpers**: a computer-use helper, a browser native-messaging host, an iOS-simulator sidecar, a permission fixer, a helper that disclaims inherited OS privacy permissions for child processes, and an optional Linux VM.

*(changed by desktop 4.29.0)* The iOS-simulator sidecar is now a background-only native app bundle (no Dock icon; requires macOS 15) that links the simulator, video-encoding and media frameworks and streams the simulator screen as video. It replaces the earlier plain stdio sidecar (R10). *Confidence: observed.*

**In-process MCP servers.** The host exposes its capabilities to the engine as SDK MCP servers. They cover the session, session management, pull requests, views and panes, host utilities, the sidebar, settings, windows, directories, connectors, the terminal, the preview browser, computer use, scheduled tasks and a connector registry.

*(changed in desktop 3.x)* The roster grew to about 29 server ids. The ones confirmed live in a stock coding session are:

| Server | Purpose | Spec |
|---|---|---|
| `ccd_session`, `ccd_session_mgmt`, `ccd_sidebar`, `ccd_view`, `ccd_window`, `ccd_host`, `ccd_pr`, `ccd_settings`, `ccd_connectors`, `ccd_directory` | host coding-session controls | 08 §2.6, §2.9, §3.12 |
| `Claude Browser` (old name `Claude Preview`, both map to one server) | browser pane | R8, R8f |
| `terminal` | read and drive the visible terminal panel | R9, R9a |
| `Claude Code iOS Simulator` | simulator control and build | R10a |
| `visualize` | inline widgets beside the reply | R18 |
| `computer-use` | computer use | 09, 10 |
| `scheduled-tasks`, `mcp-registry` | routines; connector discovery | n/a |

Other ids in the roster serve the non-coding (collaborative-workspace) surface, or are gated or not live in a stock build; they are not covered here.

## 3. Behavioural requirements

- **R1 Web front-end as GUI.** The main window MUST load the product web app into an embedded view and select the coding route when the sidebar is in coding mode. For third-party-inference deployments, a bundled copy of the front-end MUST be served from a custom app-scheme origin, with stubbed bootstrap endpoints. *Confidence: observed.*
- **R1a Design-route links (changed in desktop 3.x).** Links to the product's visual-design route MUST NOT open inside the main view. They open in a dedicated design window instead (R15). *Confidence: observed.*
- **R1b Single-archive front-end (changed by desktop 4.29.0).** In packaged builds the bundled front-end MUST be served from one archive file shipped beside the app archive. If that file is missing or is not a regular file, the host MUST serve nothing from it and log that a reinstall is needed. Smaller resources that used to sit loose in the app's resources folder (the browser shim, bundled skills, the artifact chart/table/diagram libraries) now live inside the app archive, and the simulator sandbox profile is embedded in the host's code. *Confidence: observed.*
- **R2 IPC origin validation.** Every privileged IPC handler MUST check that the sender is the top-level frame and that its origin is in an allowlist (the product domains plus the bundled app-scheme origin). Channel names SHOULD be generated per interface and method, and payloads MUST be validated against typed schemas. Preload scripts expose namespaced binding objects (settings, web, skills, simulator and so on). *Confidence: observed.*
  *(changed in desktop 3.x)* The allowlist now also admits the preview subdomains of the product domains. Development hosts and localhost are admitted only while a developer URL override is active. Preloads may carry a looser copy of the list for early checks, but the main-process check is the authoritative one. New binding namespaces cover design-window PDF export, the artifact renderer and computer use. *Confidence: observed.*
- **R3 Pinned engine.** The host MUST download a specific engine version, store it under a path keyed by version and content hash, and verify it before use. A developer-only env var (`CLAUDE_CODE_LOCAL_BINARY`) MAY override the binary. *Confidence: observed.*
- **R4 Engine spawn environment.** When launching the engine, the host MUST set:
  - `CLAUDE_CODE_ENTRYPOINT=claude-desktop`;
  - OAuth credentials, with `ANTHROPIC_API_KEY` set to empty;
  - non-blocking MCP connection (`MCP_CONNECTION_NONBLOCKING`);
  - micro-compaction disabled (`DISABLE_MICROCOMPACT=1`);
  - system CA use (`NODE_USE_SYSTEM_CA=1`);
  - opt-in to the ask-user-question tool.

  Per session, it MUST set `BROWSER` to the shim (R7) and pass a bridge descriptor `{socket, key}` in `CLAUDE_BROWSER_BRIDGE`. *Confidence: observed.*

  *(changed in desktop 3.x)*
  - The `BROWSER` / `CLAUDE_BROWSER_BRIDGE` pair is now **conditional**. It is under a staged rollout, and it MUST be skipped when the user already has `$BROWSER` set or when policy disables deep links. A live 3.1623.0 session had neither variable set. Treat the bridge as "when enabled". *(desktop 4.29.0: unchanged; a live session still had neither variable set.)*
  - Empty-valued variables are dropped before spawn, so `ANTHROPIC_API_KEY` is absent rather than set to empty.
  - The host now sets many more informational variables (app and SDK versions, session ids, messaging socket and so on). Those belong to the engine specs, not here.

  *Confidence: observed.*
- **R5 Resume and rewind.** To resume a session, the host passes the engine's session id. To rewind, it resumes at a chosen message and forks into a new session. *Confidence: observed.*
- **R6 Worktree creation.** Creation MUST run `git worktree add` with no checkout, no upstream tracking and a new branch. The checkout follows later as a deferred step so the UI does not wait. Paths and branches follow §2. *Confidence: observed.*
- **R6a Custom SSH worktree location (Desktop 18.35363.0).** For a supported POSIX SSH host, prefer its saved location override over the remote user setting. Resolve the location on the remote filesystem and place worktrees under a repository-specific directory. Fall back to the in-project layout if the external location is unavailable or invalid. *Confidence: observed in shipped code.*
- **R7 Browser shim.** `$BROWSER` MUST point to a small script, which may be a shell/Node polyglot. The script sends `{v:1, key, url}` over a unix socket with mode 0600 and receives either "shown in pane" or "declined". The host MUST accept only loopback URLs on ports owned by the session. *Confidence: observed.*
  *(changed in desktop 3.x)* When the bridge is enabled (R4):
  - The shim is copied into a per-user control directory (mode 0700) under a content-hash file name. The socket stays 0600. Before trusting the shim, the host MUST check its owner, mode, size and exact bytes, and stale socket directories are reaped.
  - The request line is length-capped, and the shim waits at most 3 s for a reply.
  - On "declined", the shim MUST open the URL in the user's normal OS browser itself. Non-loopback URLs are therefore never silently dropped; only loopback URLs on session-owned ports go to the pane.
  - An accepted URL reuses an existing pane tab that already shows it, or opens a new tab.

  *Confidence: observed.*
- **R8 Preview pane.** Each preview tab MUST be a separate embedded view with its own storage partition. Automation MUST go through the DevTools protocol:

  | Operation | DevTools domain used |
  |---|---|
  | page reading and element find | accessibility tree |
  | clicks and typing | input events |
  | script execution | runtime evaluation |
  | viewport resize | device-metrics emulation |

  For launch entries that start a dev server, the host supplies its port via `PORT`. Navigation to a new origin needs per-origin approval, and origins are classified (high-risk, financial, private network). *Confidence: observed.*

  *(changed in desktop 3.x)* The DevTools domains are unchanged. Storage partitions are no longer per tab; see R8b.
- **R8a External sites (changed in desktop 3.x).** The pane MAY open arbitrary http(s) URLs (docs, staging or deployed sites) without a dev server, through a URL-taking start call, navigation or new tabs. This is behind the browser-tools enable (on unless the organisation blocks it) and a staged rollout; it was live in the reference build. External tabs SHOULD run in a renderer with the JavaScript JIT disabled. *Confidence: observed.*
- **R8b Workspace-scoped, ephemeral storage (changed in desktop 3.x).** Pane storage partitions MUST be keyed by workspace or by session (plus one static partition), not by tab. By default they are in-memory and discarded. A user-visible storage setting offers a "shared", persisted mode so sign-ins survive; the app proactively offers to switch when a login is lost. *Confidence: observed.*
- **R8c Split origin approvals (changed in desktop 3.x).** Approval state MUST be split into: generally allowed origins; private-network origins approved for *reading* only; private-network origins *trusted* for interaction; each set with user pins; and approved cross-domain transitions. A private-network origin needs a separate approval for each level. *Confidence: observed.*
- **R8d Other content (changed in desktop 3.x).** The pane can also host published artifact pages from the product and local static HTML files. With the auto-open setting (default on), HTML files the agent edits MUST open in the pane automatically. *Confidence: observed.*
- **R8e Pane screenshot budget (changed in desktop 3.x).** Pane screenshots use a larger budget than computer use: a 2576 px long edge and 4784 tokens, with an absolute 2000 px cap. Computer-use screenshots keep their own 1568 budget (09 §4.1). *Confidence: observed.*
- **R8f Tool surface (changed in desktop 3.x).** The server is now called "Claude Browser" (the old "Claude Preview" name maps to the same server). Its tools follow the shape of the browser-extension toolset: `navigate`, `computer`, `find`, `form_input`, `read_page`, `get_page_text`, `javascript_tool`, `resize_window` (with a colour-scheme option), `read_console_messages`, `read_network_requests`, `browser_batch`, `tabs_context`, `tabs_create`, `tabs_select`, `tabs_close`, plus `preview_start`, `preview_stop`, `preview_list` and `preview_logs` for dev servers. The older click/fill/eval/snapshot/screenshot preview set remains only as a fallback path. *Confidence: observed.*
- **R8g Preview port reassignment (Desktop 18.35363.0).** The launch file accepts an optional boolean `autoPort`. When the host assigns a replacement port, pass it to the server, adjust supported port arguments, and retarget the preview address. Use an explicit `false` for a fixed-port server and `true` for a server that can accept a replacement port. With the field omitted, the local launcher can inspect the start command to decide whether it can reassign the port. *Confidence: observed in shipped code. Default conflict handling is also documented under [Port conflicts](https://code.claude.com/docs/en/desktop#port-conflicts).*
- **R8h Preview an existing server (Desktop 18.35363.0).** A `.claude/launch.json` entry can specify a `url` without a launch command. This opens the address in the preview without spawning a server. For local addresses, the URL specifies the origin, and any explicit `port` must match it. *Confidence: configuration observed in shipped code, opening behaviour documented by [Anthropic](https://code.claude.com/docs/en/desktop#open-the-preview-at-a-specific-url).*
- **R9 Terminal.** PTYs MUST live in the pty-host process. Shell-integration marks (OSC 133) MUST carry a per-session nonce so that program output cannot spoof them. Scrollback persisted to disk MUST be redacted. A tool that reads the terminal SHOULD render the screen with a headless terminal emulator in the heavy-work process. *Confidence: observed (rendering location inferred).* *(changed in desktop 3.x)* The nonce now also applies to PowerShell integration.
- **R9a Terminal write tools (changed in desktop 3.x).** Besides `read_terminal`, the terminal server exposes `run_in_terminal`, `open_terminal_tab`, `list_terminal_tabs` and `stop_terminal_tab`. These run commands in the user's visible terminal panel, so the user can watch and interact. They go through the normal permission and classifier path. *Confidence: observed.*
- **R10 iOS simulator sidecar.** The sidecar MUST communicate over stdio JSON-RPC and run under a deny-by-default sandbox profile: no network and no home-directory access. It may run only `xcrun`, `xcodebuild` and `plutil`. *Confidence: observed.* *(changed in desktop 3.x: clarification)* The profile denies direct network sockets and content reads under the home and volume roots. It does not narrow system-service lookups or device-driver access by name, so "no network" means "no direct sockets".

  *(changed by desktop 4.29.0)* The form changed and the policy held. The sidecar is now the native helper app (§2 Helpers), launched under the OS sandbox-exec facility with a deny-default profile embedded in the host's code rather than shipped as a resources file. The host-side command allowlist (`xcrun`, `xcodebuild`, `plutil`) is unchanged. The profile still allows writes only to simulator state, scratch space and the helper's own GPU-shader cache. Further detail now visible:
  - the global and simulator preference domains are readable through the preferences daemon;
  - file metadata (stat) under the home directory is allowed, so the helper can learn names and sizes but not contents;
  - the user's SSH control directories and the developer-tool lookup cache are explicitly denied;
  - process execution is allowed only from the helper's own bundle, the system binary directories, the active Xcode and the system developer directory;
  - signals may be sent only to itself.

  *Confidence: observed.*
- **R10a Simulator tool surface (changed in desktop 3.x).** A Settings toggle for iOS simulator access (default on; an organisation can force it off) enables a `Claude Code iOS Simulator` server with two tools:
  - `control`: attach the live panel, launch an app, screenshot, tap, swipe, single- and two-finger touch paths, text, hardware buttons, open URL, detach, plus the actions listed below. Input actions are auto-approved once the session has been granted.

  *(changed by desktop 4.29.0)* The live `control` actions are: `attach`, `launch`, `screenshot`, `tap`, `swipe`, `touch_path`, `touch2_path`, `text`, `button`, `press_key`, `set_appearance`, `appearance`, `set_keyboard`, `open_url`, `detach` and `rotate`.
  - `press_key` presses a key or edit command (return, delete, forward delete, arrows, home/end, page up/down, select-all, undo, redo) 1–20 times.
  - `set_appearance` / `appearance` set or report light or dark mode.
  - `set_keyboard` shows or hides the on-screen keyboard.
  - `rotate` rotates the device by 90° in either direction (iOS only).
  - `inspect` (element inspection) is no longer live: it is now behind a remote gate and is not covered. The earlier generic "device-pose actions" are, in the live surface, just `rotate`.

  Per-device consent is recorded in settings. A `simulatorStatusBar` setting (live / time / full, default live) exists; that it controls the simulator's status-bar override is *inferred*. *Confidence: observed (actions, setting); inferred (setting effect).*
  - `build`: builds the app; its status query is auto-approved.

  Hardening: screenshot PNG dimensions MUST be validated (≤8192 px), and `open_url` MUST refuse the `file`, `javascript`, `data`, `vbscript` and `blob` schemes. When the server is present, the auto-mode classifier receives simulator-specific allow and soft-deny rules. Other simulator tools seen in the bundle are gated and not covered. *Confidence: observed.*
- **R11 VM sandbox (optional).** A Linux VM MAY be run on the OS virtualization framework. It boots from a read-only helper disk containing a guest daemon plus a downloaded root filesystem of about 1.2 GB. Networking goes through a user-space network stack with an egress-inspecting proxy. *Confidence: observed.*
- **R12 Runtime hardening.** Electron fuses MUST be set as follows:
  - off: run-as-node, `NODE_OPTIONS`, inspector flags;
  - on: archive integrity, load-only-from-archive.

  A V8 compile cache MAY be kept. *Confidence: observed (fuse order inferred).*
- **R13 Managed configuration.** The host MUST read enterprise policy from the platform mechanisms: macOS managed preferences, Windows group policy, and `/etc/claude-desktop/managed-settings.json` on Linux. The documented key set has about 180 keys. *Confidence: observed.* *(changed in desktop 3.x)* Policy can now disable the coding surface outright (the user is told their organisation turned it off), disable deep links and disable connector sign-in. The key count was not re-counted for 3.x. *Confidence: observed (fields); inferred (count).*
- **R14 Updates and telemetry.** The host SHOULD auto-update from a JSON feed for each platform and architecture. Crash reporting MUST exclude default PII and MUST be disabled for regulated-health organisations. *Confidence: observed.* *(changed in desktop 3.x)* The feed is now also keyed by installer type (a Windows packaged-app variant exists) and an optional release channel. For regulated-health organisations, crash dumps are held back rather than uploaded.
- **R15 Design windows (changed in desktop 3.x).** Opening the visual-design route creates a separate top-level window. It MUST be sandboxed with context isolation. Up to 10 such windows may exist, each new one cascaded 28 px from the previous. Size and position persist, and closing with unsaved work asks for confirmation. The preload exposes only a PDF export of the current frame, checked by nonce and origin. Navigation is limited to the design, sign-in and magic-link paths on the product hosts; anything else MUST open in the OS browser. *Confidence: observed.*
- **R16 Sandboxed artifact rendering (changed in desktop 3.x).** Agent-produced artifacts in the collaborative-workspace surface render under a privileged custom scheme in their own persisted partition with a deny-all permission handler. Every network request MUST be cancelled except requests to the artifact scheme itself and to a fixed set of bundled chart, table and diagram libraries served from app resources. The artifact reaches the host only through a host-provided transport (a message port, with `fetch`/`WebSocket` polyfilled to same-origin only). MCP tool calls made through it are resolved by the host, which may refuse them. Product pages such as published artifacts can also open as browser-pane tabs (R8d). A coding-tab artifact pane is conditional and not covered. *Confidence: observed.*
- **R18 Inline widgets (changed in desktop 3.x).** A `visualize` server offers `read_me` (module-specific authoring guidance: diagram, mockup, interactive, data_viz, art, chart, elicitation) and `show_widget` (an SVG or HTML widget rendered beside the reply). Widgets get a bridge that can send a prompt back into the chat. Widget source is capped at about 200k characters. *Confidence: observed.*

## 4. Algorithms

```python
def launch_engine(session):
    binary = os.environ.get("CLAUDE_CODE_LOCAL_BINARY") or installed_engine(PINNED_VERSION)
    assert is_verified(binary)
    env = base_env() | {
        "CLAUDE_CODE_ENTRYPOINT": "claude-desktop",
        "ANTHROPIC_API_KEY": "",
        "MCP_CONNECTION_NONBLOCKING": "1",
        "DISABLE_MICROCOMPACT": "1",
        "NODE_USE_SYSTEM_CA": "1",
        **oauth_env(session.account),
    }
    # desktop 3.x: bridge is conditional
    if bridge_rollout_on() and deep_links_allowed() and "BROWSER" not in user_env():
        env["BROWSER"] = install_shim_copy()          # 0700 dir, content-hash name, verified
        env["CLAUDE_BROWSER_BRIDGE"] = json.dumps({"socket": session.bridge_sock, "key": session.bridge_key})
    env = {k: v for k, v in env.items() if v != ""}   # desktop 3.x: empty values dropped
    return sdk_query(binary, env, resume=session.engine_session_id, mcp_servers=host_mcp_servers(session))

def on_shim_request(msg, session):
    if msg.v != 1 or not constant_time_eq(msg.key, session.bridge_key):
        return "declined"
    u = urlparse(msg.url)
    if u.hostname not in LOOPBACK or u.port not in session.owned_ports:
        return "declined"
    open_in_preview_pane(session, msg.url, reuse_matching_tab=True)
    return "pane"

# shim side (desktop 3.x)
def shim_main(url):
    reply = send_line(bridge_socket(), {"v": 1, "key": key(), "url": url}, timeout=3)
    if reply != "pane":
        open_with_os_default_browser(url)            # declined or no answer: never drop the URL

def ipc_guard(event, handler, payload):
    frame = event.sender_frame
    if not frame.is_top_level or origin(frame.url) not in ORIGIN_ALLOWLIST:
        raise PermissionError
    return handler(validate(schema_for(handler), payload))

def create_worktree(repo, slug, prefix=setting("branch prefix") or "claude"):
    path = f"{repo}/.claude/worktrees/{slug}-{random_hex(6)}"
    branch = f"{prefix}/{slug}"
    git(repo, "worktree", "add", "--no-checkout", "--no-track", "-b", branch, path)
    registry.add(path, branch)
    schedule(lambda: git(path, "checkout"))   # deferred
    return path
```

## 5. Constants & knobs

| Name | Value / form | Notes |
|---|---|---|
| Worktree suffix | 6 hex chars | random per worktree |
| Default branch prefix | `claude` | user-configurable |
| Shim socket mode | 0600 | per session |
| Shim control directory | 0700, content-hash file name | changed in desktop 3.x |
| Shim reply timeout | 3 s | then falls back to the OS browser |
| Browser-pane screenshot budget | 2576 px edge, 4784 tokens, 2000 px hard cap | computer use keeps 1568 |
| Browser-pane storage | in-memory by default; opt-in shared persisted mode | per workspace or session |
| Design windows | ≤10, cascade 28 px | |
| Simulator screenshot max dimension | 8192 px | |
| Simulator `press_key` count | 1–20 | changed by desktop 4.29.0 |
| `simulatorStatusBar` | live / time / full, default live | changed by desktop 4.29.0; effect inferred |
| Heavy-work services | ~20 named services, one worker bundle | changed by desktop 4.29.0 |
| Electron | 44.9.3 | desktop 4.29.0 |
| Inline widget cap | ~200k chars | |
| Shim protocol version | 1 | `{v,key,url}` |
| Dev launch file | `.claude/launch.json` | servers receive `PORT` |
| Managed-config keys | ~183 | MDM / GPO / JSON file |
| VM rootfs | ~1.2 GB | downloaded |
| `CLAUDE_CODE_LOCAL_BINARY` | path | dev override for the engine |

## 6. Rationale

- Running the real engine and the real web app lets the product UI and the agent engine ship on independent schedules, and keeps behaviour identical across surfaces.
- Pinning by version and hash makes it trivial to tell which engine produced a session, and makes rollbacks reliable.
- Checking origin and frame defends against a compromised sub-frame that could otherwise call privileged channels by name.
- Utility processes isolate hangs and crashes from the UI thread. *(changed by desktop 4.29.0)* Splitting the heavy-work process into named services with their own timeouts extends the same idea one level down: a slow storage scan can no longer delay a git call.
- Per-tab storage partitions and session-scoped loopback ports stop previews from leaking cookies or reaching other local services. *(changed in desktop 3.x)* Partitions are now per workspace or session and ephemeral by default. That keeps the isolation between projects while letting tabs in one project share a login, and the opt-in shared mode trades isolation for convenience explicitly.
- Falling back to the OS browser for declined URLs means the bridge can only add a capability (showing a page in the pane); it can never make a URL disappear.
- Splitting private-network approval into read and trust levels lets the agent look at a router or intranet page without being allowed to act on it.

## 7. Harness design takeaways

- **T1 Thin host, real engine.** Keep the GUI a thin shell around the unmodified engine and the existing web front-end, so each ships on its own cadence.
- **T2 Pin and verify the engine.** Store the engine binary under a version-and-hash path, mark it verified, and allow a dev-only env override. Rollback and provenance become simple.
- **T3 Validate IPC by origin and frame.** Typed, generated channels plus a top-frame and origin-allowlist check on every handler keep untrusted frames away from privileged APIs.
- **T4 Isolate heavy or fragile work.** Put PTYs, git, indexing, search, MCP hosting and stall sampling in watched utility processes, so no single hang freezes the UI.
- **T5 Partition previews and scope localhost.** Give each preview its own storage partition. Route `$BROWSER` through a socket bridge that admits only loopback ports the session owns. *(changed in desktop 3.x)* Partition per workspace or session rather than per tab, keep it ephemeral unless the user opts in, and have the shim hand anything the pane declines to the user's normal browser.
- **T6 Deny-by-default sidecars.** Sandbox helpers with no network and no home access, and prevent child processes from inheriting the app's OS privacy grants.
- **T7 Lock the runtime.** Disable Node escape hatches with fuses, enforce archive integrity, and ship an enterprise policy layer with a documented key set that does not depend on trusting the user's environment.
- **T8 Verify what you hand to the engine.** When a host drops a helper script on disk for the engine to execute, give it a content-hash name in an owner-only directory and check owner, mode, size and bytes before trusting it.
- **T9 Sandbox generated content by network, not just by origin.** Render agent-made artifacts in a partition that cancels every request except its own scheme and a bundled library allowlist, and route tool calls through a host transport that can refuse them.
- **T10 Graduated trust for private networks.** Separate "may read" from "may act" approvals for private-network origins, and budget pane screenshots separately from computer-use screenshots.
- **T11 One worker bundle, many named services.** Ship heavy background work as a single bundle but launch it as separate, named single-purpose service processes, each with its own RPC timeout and priority. A slow or crashed job then stalls only its own service, and you avoid shipping and versioning many bundles. *(desktop 4.29.0)*

## 8. Uncertainties

- The main-window renderer was not examined.
- Compiled bytecode caches and native add-ons were not decoded.
- The browser native-messaging protocol and the scheduled-task loop were not located.
- The fuse bit ordering is assumed to follow the standard layout.
- *(desktop 3.x)* The bridge rollout state for any given user is unknown; it was off in the session examined.
- *(desktop 3.x)* Launch status of the coding-tab artifact pane is unknown.
- *(desktop 3.x)* Several additional windows, servers and simulator tools exist in the bundle behind gates or only in development builds; they are deliberately not covered.
- *(desktop 4.29.0)* No 3.x build between 3.1623.0 and 4.29.0 was examined, so items tagged "changed by desktop 4.29.0" may have shipped at any point in that range. Further gated surfaces in 4.29.0 (for example additional simulator actions and tools, and other host-side features whose launch status is unknown) are deliberately not covered.
