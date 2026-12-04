# 08 — GUI host layer for a coding agent (functional specification)

> Clean-room functional specification. Derived from analysis notes; contains no original source or prompt text.
>
> Reference version: desktop app 4.29.0, bundling CLI 2.1.309 (first written against desktop 2.31226.1 / CLI 2.1.295; previously refreshed against desktop 3.1623.0 / CLI 2.1.304). Changed items are marked "(changed in desktop 3.x)", "(changed by desktop 4.29.0)" or "(changed in 2.1.30x)"; new items carry suffix IDs or are appended at the end of their section. "Changed by desktop 4.29.0" means absent from the 3.1623.0 spec and present in 4.29.0; the change may have landed anywhere in the later 3.x line.

---

## 1. Purpose & scope

This document specifies a **GUI host** that turns an unmodified command-line coding agent ("the engine") into a desktop coding-session product. The host:

- launches the engine through its SDK (a streaming query API over stdio) rather than reimplementing the agent loop;
- answers every permission request through its own approval UI;
- injects lifecycle hooks that run in the host process;
- exposes its own in-process MCP servers so that GUI features (task list, next-step box, panes, side sessions, PR monitoring) are tools the model calls;
- holds long-lived state (rewind points, worktree leases, CI notification history, child-session notes, warm processes) outside the model's context.

Out of scope: the engine's own loop, compaction and tool internals (files 01–07), and computer use (files 09–10).

---

## 2. Concepts & data model

### 2.1 Architecture

```
  GUI (renderer)                          Host core (main process)                         Engine process
  ──────────────                          ────────────────────────                         ──────────────
  composer + @-mentions ── file index ──► session manager
  approval cards ◄──────────────────────── permission broker ◄── canUseTool callback ◄──── permission ask
  task list / next-step ◄── turn server (update_plan, wrap_up) ◄──────── MCP call ◄─────── model
  panes / split view   ◄── view & window servers
  sidebar sessions     ◄── session server (start_session, spawn_task, …)
                            in-process hooks (pre/post tool, stop, session start,
                            prompt submit, tool batch, worktree create/remove)
  background engines:  CI auto-fix poller · worktree pool · spare-process pre-warm ·
                       title generator · transcript search · usage statistics · asides
```

Three governing ideas (Confidence: observed):
1. **Control by configuration, not by patching.** Every GUI behaviour is one of: an MCP tool the model calls, a hook the host answers, or a context note injected into the conversation.
2. **System prompt = ordered conditional fragments, frozen per session** for prompt-cache stability.
3. **Host is the source of truth.** The model is woken by host-written messages wrapped in envelopes that state their author and authority.

### 2.2 Session start options (record passed to the SDK query)

| Field | Rule |
|---|---|
| `cwd` | session folder, or its worktree path when one exists |
| `model`, `effort` | model id or "default"; effort clamped to what the model supports, and the clamped value written back to the session |
| `thinking` | adaptive when the model supports it |
| `managedSettings` | organisation policy for the spawn target |
| `settings` | session settings + fast-mode flag + auto-mode classifier rules for host tools (§3.4) + lazy-worktree base ref ("head") + denied MCP servers |
| `canUseTool` | the broker callback (§3.3) |
| dialog support | a dialog callback plus the list of dialog kinds the GUI can render |
| surface capabilities | declare "per-task stop" and "rapid follow-up preempts current turn" |
| `enableFileCheckpointing` | true (required for file rewind) |
| `permissionMode` | requested mode, but bypass is downgraded to accept-edits when not permitted or when running as the superuser |
| `settingSources` | user, project, local; user only for launcher-marked worktrees |
| `includePartialMessages` | true (streaming deltas) |
| extra CLI args | thinking display (summarised/omitted); echo user messages back so the GUI can reconcile message UUIDs; project-config root |
| `hooks` | base hooks + session-start note hook + resume-cost hook + activity hooks + turn-server hooks + preview hooks |
| ask-user-question preview | HTML preview format when enabled |
| prompt suggestions | on unless unattended, the task-list box is mounted, or user disabled |
| auth | token provider callbacks so tokens rotate without respawning |
| `additionalDirectories` | folder worktrees and managed dirs |
| `disallowedTools` | scheduled runs lose the ask-user tool; when the host's PR monitor is present the engine's own PR-subscribe tool is removed; unattended runs lose `move_to_cloud` and onboarding/suggestion tools |
| `resume`, `resumeSessionAt`, `forkSession` | used by rewind (§4.3) |
| `systemPrompt` | engine preset + host append (+ snapshot), or fully custom for seeded spawns |

Confidence: observed.

### 2.3 Environment for the engine

Base env is memoised per environment scope; per-session additions follow. Required behaviours (flag names are the implementer's): disable engine micro-compaction; use the system CA store and the login-shell PATH; flush the transcript eagerly; pass the host session id; optionally reap background shells under memory pressure, disable classifier summaries, enable findings reporting, set a preview-classifier floor; disable interactive-only features for unattended runs. Confidence: observed.

### 2.4 Permission request record (host → GUI)

```
PermissionRequest {
  requestId, sessionId, toolName, input (canonicalised), suggestions[],
  decisionReason, description, blockedPath?, engineToolUseId,
  defaultToNo: bool,            # primary button is "No"
  onlyOnCard: bool,             # approvals from notifications/other surfaces ignored
  noAllowOnNotification: bool,
  suppressAlwaysAllowRule: bool,
  scheduledRunApprovalDays?: int
}
Decision = "deny" | "once" | "always" | "scheduled"
```

*(changed in desktop 3.x)* The record is now a superset. Additional information carried (field names are the implementer's): the requesting subagent's id; whether the ask arrived outside a running turn; whether consent was already stamped on the input; an app-supplied reason; a marker for connector asks; the context-window token count at ask time; and the request timestamp. `suggestions` MUST be suppressed when `defaultToNo` or `suppressAlwaysAllowRule` is set, and `scheduledRunApprovalDays` is sent only when suggestions remain. Confidence: observed.

### 2.5 Turn-server tool schemas (user-visible MCP tools)

`update_plan` — exactly one of three shapes:
- `{items: [{content (≤7 words), status, session?}] (1–12), scope: "first_task"|"continuation"|"new_task"}`
- `{advance: true}` — mark current done, start next
- `{done: [n…], start: m}`

`wrap_up`:
- `recap` (soft ≤300 chars, about 40 words; hard cap 1200), `ask` (≤100; changed in desktop 3.x, was ≤180), `blocked` (bool),
- `actions` (≤2): either `{action: <app action>}` or `{label (≤24 chars, ≤4 words), message (≤300)}`.
- App action enum: `commit, create_pr, merge, fix_ci, address_comments, resolve_conflicts, verify, archive`.
- Legacy field names are accepted with a migration warning.
- *(changed in desktop 3.x)* When the session's PR has auto-fix enabled, the action buttons MUST NOT offer to watch the PR, fix CI, resolve conflicts or address comments. Tag-like markup that leaks into the recap or ask text is stripped.

Both tools are always loaded (not deferred), annotated read-only, and enabled only for host coding sessions with the task-list box on. Confidence: observed.

*(changed in desktop 3.x)* The whole turn server is still behind a non-default remote gate. When off, its tools tell the model to write the content as plain text instead. It was not present in the reference session, so §2.5 and §3.7 describe shipped-but-gated behaviour. Confidence: observed (code); launch status not confirmed.

### 2.6 Session-lifecycle tools (user-visible MCP tools, `ccd_session` family)

`spawn_task`, `dismiss_task`, `mark_chapter`, `start_session`, `hand_off_to_session`, `list_start_targets`, `move_to_cloud`, `read_widget_context`.
- `spawn_task`: only a suggestion chip; its prompt must be self-contained.
- `start_session`: `initiation ∈ {offer, user_asked, own_initiative}`, `context ∈ {fork, fresh}`; `fresh` requires a `background` string of ≥80 chars. Unaccepted proposals expire after one week.

Other host tool families exposed to the model: view/pane (`ccd_view`), window/split (`ccd_window`), PR (`ccd_pr`), host utilities (`ccd_host`, including `sync_with_base_branch`), settings (`ccd_settings`), sidebar, connectors, directory.

*(changed in desktop 3.x)* `start_session`, `hand_off_to_session` and `list_start_targets` are behind the same gate as the turn server and were not live in the reference session; treat them, and the wake-ups that depend on them (§3.9), as gated. The ungated, live members of this family are `spawn_task`, `dismiss_task`, `mark_chapter`, `move_to_cloud` and `read_widget_context`. The full roster of the other families is in §2.9. Confidence: observed.

### 2.7 Worktree pool record

```
PooledWorktree { path, repoGroup, branch, leasedTo?: sessionId, pinned: bool,
                 parkedAt, fingerprint: {indexMtime, indexCtime, indexSize, headContents} }
```
Persisted to a JSON store with owner-only permissions (0600). A corrupt store is moved aside and the pool starts empty.

### 2.8 CI watcher state (per PR)

```
PrWatch { prRef, sessionId, headSha, deliveredKeys: set("<headSha>:<checkName>"),
          deliveredComments: set("r<id>" | "i<id>"), failureCount, conflictReminders,
          lastConflictReminderAt, episode?: {startedHead, openedAt} }
```
Delivered sets are persisted so restarts never re-notify.

### 2.9 Host tool roster (changed in desktop 3.x)

Every tool below was present in the bundle and live in the reference session. Confidence: observed. *(desktop 4.29.0: re-verified; the roster and per-server counts are unchanged.)*

| Server | Tools | Notes |
|---|---|---|
| `ccd_session_mgmt` (20) | listing and reading: `list_sessions`, `get_session`, `search_session_transcripts`, `list_events`; lifecycle: `archive_session`, `unarchive_session`, `delete_session`, `send_message`, `stop_session`, `clear_session`, `detach_session`; per-session settings: `set_session_title`, `set_session_model`, `set_session_effort`, `set_session_fast_mode`, `set_session_output_style`, `set_session_permission_mode`, `set_remote_control`; other: `get_usage`, `export_transcript` | `get_usage` reports plan limits (5-hour, weekly, per-model, extra usage) and per-session context fill. `export_transcript` writes a zip to the Downloads folder. Delete and permission-mode changes always need a card. |
| `ccd_sidebar` (13) | `list_groups`, `create_group`, `rename_group`, `delete_group`, `move_sessions`, `set_pinned`, `set_unread`, `mark_completed`, `set_view`, `list_sections`, `create_section`, `rename_section`, `delete_section` | `move_sessions` takes ≤100 ids. `set_view` sets sidebar grouping and filter. Built-in sections: Pinned, Routines, Sessions. |
| `ccd_view` (4) | `show_pane`, `close_pane`, `get_layout`, `set_transcript_view` | Pane kinds: diff (with a scope), file (path and line), terminal, pr, tasks, plan, preview. Transcript view: normal, thinking or verbose, for this session or side sessions it started. |
| `ccd_window` (4) | `open_session_in`, `close_split`, `set_sidebar_collapsed`, `get_window_layout` | split view |
| `ccd_host` (7) | `sync_with_base_branch`, `get_storage_usage`, `clean_up_worktrees`, `discard_kept_worktree`, `open_in_editor`, `reveal_path`, `request_keep_awake` | see R12.4, R12.5 |
| `ccd_pr` (5) | `get_status`, `set_monitor`, `set_auto_merge`, `bind_pr`, `unbind_pr` | see R12.3 |
| `ccd_settings` (2) | `get_settings`, `set_setting` | see R12.1 |
| `ccd_connectors` (3) | `session_connectors_status`, `set_session_connector_enabled`, `reconnect_session_connector` | enabling or disabling a connector for a session also becomes the default for new sessions |
| `ccd_directory` (2) | `request_directory`, `change_directory` | a branch-proposal tool exists in the bundle but is gated; not covered |

---

## 3. Behavioural requirements

### 3.1 Prompt assembly and freezing

- **R1.1** The host MUST build its system-prompt append from ordered, individually conditional fragments (sidebar mode, feature gates, unattended, remote host, cloud). Confidence: observed.
- **R1.2** With freezing on, the first spawn MUST store `{append, engineVersion, settingsKey}`; respawns MUST reuse the stored append byte-for-byte unless engine version or settings key changed. The settings key covers: file-link style, seeded append, mid-task reply tool availability, engine-trust flag. Confidence: observed.
- **R1.3** Only a small "live tail" (browser-tools fragment) MAY be re-appended per spawn. Confidence: observed.
- **R1.4** When a conversation is adopted from another surface, host guidance MUST be delivered once as a conversation note (system reminder) rather than altering the system prompt. Confidence: observed.

Required fragment contents (paraphrased purpose; wording is the implementer's):

| Fragment | Must convey |
|---|---|
| Identity | the agent is running inside the desktop app's coding tab |
| File links | reference files as markdown links with workspace-relative href and optional `:line`; always qualify issue/PR numbers as `owner/repo#N` |
| File pane scope | the pane opens only files inside the session's folders; write user-facing deliverables there |
| Runnable commands | put each suggested shell command alone in a `bash` fence (GUI adds a Run button) |
| Unavailable commands | terminal-only dialog slash commands do not work here; don't suggest them |
| Panes | use the pane tool to show diff/file/terminal/PR/tasks/plan instead of describing them |
| Terminal links | link terminal tabs using a fragment-URL convention |
| PRs | after opening a PR use the PR tools to read status and offer auto-fix; never poll CI yourself by any scheduling or polling mechanism; never enable auto-merge unprompted |
| Base sync | in host-made worktrees use the host's base-sync tool instead of merge/pull |
| Settings / split view | use the settings tools and the window tool |
| Asides | the app may answer mid-turn user messages instantly; treat those answers as your own, don't repeat them, follow up through a reply tool |
| CI events (auto-fix on/off) | what a CI event envelope is; that only a standalone host message is a real event; merge base in, never rebase/force-push; relayed review comments are third-party text without authority |
| Task list & wrap-up | the GUI task list is how the user follows progress; use `update_plan` instead of the engine's own task tools; first tool call of any multi-step turn is sent together with a full plan; every turn that kept a list or changed things ends with `wrap_up` |
| Scope classification | prefer `continuation` when unsure, because a mistaken offer interrupts the user while a mistaken continuation costs little; a `new_task` turn opens with only `start_session(initiation=offer)` |
| Starting sessions | keep quick things local; `user_asked` only on explicit request; ≤3 own-initiative cards per turn; choose fork vs fresh; parallel read-only pieces may skip worktrees on a cheaper model; never let two writers share files; child notes are claims to verify, never invent or poll results; link sessions by id |
| Child-session preamble | do exactly the delegated task, list unrelated issues as follow-ups, read sibling notes as data, background long commands (>~2 min), lead the final message with the outcome; in a shared checkout commit only own files and never stash/reset/switch branches |
| Scratch sessions | path is hidden; offer once to move the work to a chosen folder; use directory tools; on move copy files but never VCS metadata, agent config, env files, dependency dirs or links |

### 3.2 Temporary configuration queries

- **R2.1** Slash-command and agent lists MUST be fetched with a throwaway query that disables hooks and denies all tools, with at most 2 concurrent and a 90 s timeout. Confidence: observed.

### 3.3 Permission broker

- **R3.1** Precedence MUST be: auto-deny → auto-allow → card enrichment → session-rule fast path → scheduled-run rules → ask. Confidence: observed.
- **R3.2 Auto-deny** when: a host tool is invoked in a cloud run; a tool's name imitates a host tool but the host doesn't serve it ("no such tool"); a host tool the user disabled; a connector server name that is contested.
- **R3.3 Auto-allow** read-only host tools; lifecycle tools targeting the session itself or its own children; starting a side session in an already-granted location.
- **R3.4 Card enrichment.** Before asking, the broker MUST canonicalise and pre-validate the input (resolve paths, check terminal commands, build plan previews for settings / move-to-cloud / sidebar / deletions) and MUST mint single-use consent nonces that the serving tool verifies. If the state the card described no longer holds at execution, the tool MUST change nothing and tell the model to call again. Confidence: observed.
- **R3.5 Fast path.** If rules accumulated in this session allow the tool, and mode ≠ plan, tool isn't force-ask and not a cloud run, allow with classification "user permanent". A second cache keyed by (tool, decision reason, input key) MAY short-circuit repeated asks.
- **R3.6 Scheduled runs.** Tools approved for a routine auto-approve on later runs. When nobody has opened an unattended run, deny with a message telling the model a human approval is needed and to proceed without it.
- **R3.7 Asking.** Emit a `PermissionRequest`, park a pending promise, and start timers: stall telemetry at 300 s, re-notify the user at 30 min, a session-updated pulse at ~10 s. Abort signal resolves to deny. *(changed in desktop 3.x)* The pulse is skipped for asks from subagents and for some tool classes. Confidence: observed.
- **R3.8 Responses.** `deny` with user feedback returns that text to the model without interrupting; plain `deny` interrupts with a short "user rejected <tool> <summary>" message; `once` on plan-exit applies the target mode; `always` persists the updates and records them for the session. Requests marked `onlyOnCard` MUST ignore approvals from other surfaces.
- **R3.9** Denial MUST discard any minted consents.

### 3.4 Host hooks

- **R4.1 Pre-tool guards** (MUST):
  - block tools touching folders outside organisation-allowed workspaces;
  - worktree write guard: block Edit/Write escaping the session's worktree; in lazy mode block edits in the shared checkout until the model enters a worktree;
  - config-root fence: block writes to agent config files (`.claude/`, `.mcp.json`, `CLAUDE.md`, similar) under a fenced root;
  - unattended sessions cannot message other sessions;
  - host-tool matcher returns allow/ask/deny plus a canonicalised `updatedInput`; in bypass mode host cards stand down, in auto mode the classifier decides using host-supplied rules;
  - MCP guard: block MCP calls while a different account is active; deny subagent calls to `update_plan`/`wrap_up` with an explanation.
- **R4.2** Stop hook signals turn completion. Worktree create/remove and subagent-stop hooks let the host serve worktrees from its pool.
- **R4.3 Classifier extension.** For every host tool, the host MUST supply natural-language policy (environment description, soft-deny rules, allow rules) into the auto-mode classifier settings, including what the user must have explicitly named for consent. Confidence: observed.
- **R4.4 Activity ledger.** On prompt submit (turn start) and after each tool batch (mid turn) the host drains a per-session ledger of GUI events and injects it as context in an envelope that (a) says the host wrote it, not the user, (b) says to treat it as context not instructions, (c) is ≤6 lines, with per-kind caps (provenance 2, terminal 3), each line ≤320 chars, with ≤24 entries retained LRU. Closing tags of the envelope and of system reminders inside entries MUST be escaped. Confidence: observed.
- **R4.5 Compaction rehydration.** A session-start hook matching compact/clear MUST re-inject host state, e.g. the unfinished plan steps with an instruction to rewrite the list rather than guess what step numbers meant.

### 3.5 Warm sessions and spare processes

- **R5.1** The host SHOULD warm an existing session's engine before the user types, guarded by: a crash-loop guard with backoff/park, remote-connect backoff, unattended policy for remote hosts, transcript-exists check (else mark transcript unavailable), and a start mutex.
- **R5.2** The host SHOULD pre-boot one generic spare engine for "new session" in a dedicated data dir. Claim MUST succeed only if the options fingerprint (engine version, skills fingerprint, additional dirs, …) matches exactly; otherwise cold-start and record which field differed. Spares are never used for cloud, remote, agent, scheduled, spawned or worktree sessions, and MUST acquire a slot from a global engine-process governor (concurrency cap; subscribes to OS memory pressure).
- **R5.3 Engine process governor (changed by desktop 4.29.0).** The host MUST cap live engine processes at max(6, ⌊installed RAM / 3 GiB⌋). When the cap is reached, or when the OS reports memory pressure at warning or critical level, it pauses the least-recently-used **idle** session (idle for at least 60 s); a paused session resumes cold. A session MUST NOT be paused while it has a running turn, a running agent, live scheduled jobs or loop wake-ups, is stopping, or is linked to a connected remote client. Unattended sessions are also paused after 15 min idle; the idle timeout for attended sessions comes from remote configuration (0 = never). The cap and eviction are ungated. Confidence: observed.

### 3.6 Rewind, forks, side chats

- **R6.1** Rewind MUST be lazy: map the chosen user message to the preceding assistant message on the active chain (reject dead branches), stop the process, store `pendingRewindTo`, and return the old user text to prefill the composer. Next spawn uses `resume + resumeSessionAt + forkSession`. Undo is available until the next send.
- **R6.2** File restore is separate, supports dry-run, and MUST be refused while a turn is running.
- **R6.3** The model MUST be told what happened to files via one of five notices: conversation rewound but files untouched (check git status/diff); files restored to the same point; files restored to a different point; files restored without conversation rewind; rewind undone.
- **R6.4 Side chats** MUST be ephemeral forks (`resume + forkSession`, not persisted, only Read/Grep/Glob, no setting sources, permission callback that always denies) reusing the parent's frozen append. Their preamble states it's a side fork that does not affect the main transcript (variants: no tools / read-only / tools listed but only read tools run).
- **R6.5 Recap** uses the same fork machinery with an instruction for a very short (≈40 words, 1–2 sentences, no markdown) "welcome back" summary: goal, current task, next action. Token-cap windows are checked before every helper fork.
- **R6.6 User forks** add a prompt section saying the session was forked; a lightweight "by the way" fork reports nothing back automatically but may message the origin session.

### 3.7 Turn server

- **R7.1** `update_plan` with `items` but no `scope` MUST fail with a teaching error telling the model to resend the same items with scope. Each successful result MUST list the app actions currently available.
- **R7.2** `wrap_up` MUST refuse unavailable app actions with an explanation; MUST drop custom labels/messages that contain `@`, start with `/` or `!`, or contain invisible Unicode (a button click must not trigger mentions or commands). Its result MUST tell the model the closing message should add only what the recap lacks, ≈120 words max. The recap's first sentence becomes the sidebar status line. *(changed in desktop 3.x)* `ask` is capped at 100 chars; PR-babysitting actions are withheld while auto-fix is on; leaked tag-like markup is stripped (§2.5).
- **R7.3 (changed in desktop 3.x)** The turn server (R7.1–R7.2) is gated off by default; when off, its tools answer that they are unavailable and the model should write the content as text. Confidence: observed.

### 3.8 Worktrees

- **R8.1 Lazy worktree.** Session starts in the user's checkout; the prompt says edits require entering a worktree first and that this is enforced. On the engine's worktree-create hook the host provides a tree: prepared → pooled → freshly created. After a process restart the model is told it had moved into a given worktree earlier.
- **R8.1a Two-stage checkout (changed by desktop 4.29.0).** The deferred checkout after `git worktree add --no-checkout` (00 R6) MUST run in two stages. Stage 1 checks out only HEAD's top-level bootstrap entries and verifies the tree is at the expected commit; a mismatch MUST fail worktree creation with a reason. Stage 2 is a queued full checkout that excludes `.claude/` (the overlay, R8.3, handles that). On real repositories stage 1 took about 60 ms and stage 2 about 300 ms. Confidence: observed.
- **R8.1b Dependency seeding (changed by desktop 4.29.0).** After the checkout is ready, the host SHOULD seed `node_modules` from the source checkout into the new worktree, including per-workspace `node_modules` folders and Yarn's install-state file. It MUST do so only when every lockfile present (yarn, npm, shrinkwrap, pnpm, bun) is byte-identical between the source checkout and the worktree's HEAD, the destination does not exist, and the destination is gitignored. Copying uses OS copy-on-write cloning, staged in an app-data folder. The outcome is recorded as seeded or as skipped with a reason (no lockfile, lockfile mismatch, not ignored, no native cloning, destination exists). Behind a kill switch that is on by default. Confidence: observed.
- **R8.1c LFS hydration (changed by desktop 4.29.0).** New worktrees of Git LFS repositories SHOULD restore LFS objects from the local LFS store. Every restored file MUST be re-hashed against its pointer, and any mismatch MUST be put back to the pointer. Hydration is skipped when there is no local store, and a tree whose hydration did not complete is not used. Behind a kill switch that is on by default. Confidence: observed.
- **R8.2 Pool.** Worktrees of archived sessions are parked with a fingerprint and re-leased to new sessions of the same repo only if the fingerprint still matches. Reap beyond a per-repo-group maximum or after a configured age. Eligible for reaping only if unleased (or session archived), not pinned, not running, not remote, older than 5 min. ≤2 concurrent destructive ops, 1 h slot watchdog, sweep every 30 min. *(changed in desktop 3.x)* Defaults are now known: at most 3 warm worktrees per repo group, reaped after 24 h. The pool itself is still behind a default-off gate, so its launch status is unconfirmed. Confidence: observed (defaults); gated.
- **R8.3** New trees MUST receive overlays listed in `.worktreeinclude` plus `CLAUDE.md`, `.mcp.json`, `.claude/settings*.json`. *(changed in desktop 3.x)* The overlay now copies:
  - all untracked contents of `.claude/` except its `worktrees/` subfolder (broadened from settings files only);
  - the gitignored root files `CLAUDE.md`, `CLAUDE.local.md` (new) and `.mcp.json`, when `.worktreeinclude` patterns match them.

  `.worktreeinclude` is capped at 256 patterns, each ≤1024 bytes and ≤32 path segments; excess patterns MUST be dropped with a log entry. When a worktree is relocated, `.claude/` and `.worktreeinclude` files are copied fresh. Confidence: observed (caps); inferred (exact matching rules for the root files).

  *(changed by desktop 4.29.0)* The overlay copier MUST skip a fixed set of heavy cache directories: `.next`, `.nuxt`, `.turbo`, `.cache`, `.yarn`, `.pnpm-store`, `.venv`, `.tox`, `.gradle`, `.terraform`, `.dart_tool`, `.parcel-cache`, `.svelte-kit`, `.angular`. It also has per-file and total size caps of roughly 1 MB and 4 MB. Confidence: observed (skip list); inferred (exact cap semantics).

- **R8.3a Overlay candidates reconfirmed (Desktop 18.35363.0).** The host has an overlay path that considers `CLAUDE.local.md` alongside `CLAUDE.md` and `.mcp.json` and discovers Git-ignored project configuration under `.claude/`. Eligibility checks and copy budgets apply. *Confidence: observed in shipped code.*
- **R8.4** Base sync runs on the host, outside the agent sandbox, so protected paths can be merged.
- **R8.5 Archive keeps dirty worktrees (changed in desktop 3.x).** Archiving a session removes its worktree by default. If the worktree has uncommitted changes it MUST be kept instead; kept worktrees appear in storage usage and can be deleted with `discard_kept_worktree`. Unarchiving re-acquires a worktree. Confidence: observed.
- **R8.5a Tombstoned removal (changed by desktop 4.29.0).** Removing a worktree MUST first rename its directory to a hidden tombstone sibling, then delete it later in a background cleanup service with retries and backoff. The cleaner MUST leave alone any live worktree or repository root it finds inside, and anything whose identity changed after it was tombstoned. Pending tombstones are persisted, so deletion resumes after a restart. Confidence: observed.
- **R8.6 Recycled worktree recovery (changed in desktop 3.x).** If a session's worktree was recycled, the host moves the session to a fresh worktree on the same branch and tells the model that old absolute paths no longer exist. Confidence: observed.

### 3.9 Side sessions and wake-ups

- **R9.1** When a child ends a turn, its last result is queued on the parent as a note (≤32 notes).
- **R9.2** When **all** children and the parent are idle, and the parent has no pending permission, dialog or queued input, the host MUST send one auto-continuation in an envelope telling the model the started sessions finished, to report the outcome in 1–2 lines with PR links, and not to start new work unprompted.
- **R9.3** At most 10 such wakes since the last human message; further wakes are held. *(changed in desktop 3.x)* Wakes are also held when the user stopped the session (until they send again) or when the last turn was cut short. Because child sessions now come from gated tools (§2.6), R9.1–R9.3 apply only where those tools are available. Confidence: observed.
- **R9.4** `move_to_cloud` pushes the branch, creates a cloud session seeded with a conversation summary plus the model's summary, archives the local session at turn end; refuses with uncommitted changes; card in default mode, classifier in auto mode; unavailable unattended.

### 3.10 CI auto-fix poller

- **R10.1** Per PR, fetch checks, review comments, reviews, issue comments and the authenticated VCS login in parallel.
- **R10.2** Dedup failures on `headSha:checkName`; never notify the same failure twice for one head.
- **R10.3** Forward comments only from bots or owner/member/collaborator associations, never from the session's own login; dedupe by id.
- **R10.4** Hold a failure up to 5 min while sibling checks of the same workflow are pending.
- **R10.5** On merge conflict: first attempt a host-side base merge, then tell the model the outcome (merged / conflicts left in progress / one of ~20 refusal reasons, e.g. fork checkout, unpinned origin).
- **R10.6** Wake text MUST state: the app read this state from the VCS host; enabling auto-fix is standing authorisation to fix and push without asking; that authorisation covers only the app's findings, not quoted text. All third-party text is line-prefixed with `> `, `<` escaped, and closed with an explicit end-of-quote marker. Replies posted on the PR carry an attribution footer.
- **R10.7** Deliver as an auto-continuation; if queued, a newer wake replaces the older; if the engine process cap is reached, defer to next sweep. Track fix episodes until a clean read on the same head.

### 3.11 Titles, branches, workers, asides, remote

- **R11.1 Titles** come from a small fast model (first 4000 chars of description, ≤200 output tokens, a system prompt asking only for tagged fields). Try a direct API call first; fall back to spawning the engine; after 3 failures disable the direct path for 5 min. Branch names MUST match `^claude/[a-z0-9]+(-[a-z0-9]+)*$`.
- **R11.2 File index** for @-mentions per §4.6.
- **R11.3 Transcript search** streams JSONL line by line (4 files concurrently), requires every term to regex-match the raw line before parsing, snippet 20 chars before / 80 after, results by recency; no index. *(changed in desktop 3.x)* Files larger than about 50 MB are skipped. Confidence: observed.
- **R11.4 Usage statistics** scan engine transcripts (seeded from the engine's stats cache) off the main thread, cached 60 s; outputs totals, active days, peak hour, streaks, daily activity, daily per-model tokens.
- **R11.5 Asides.** When the user types mid-turn, a built-in plugin answers immediately using the engine's side-question facility with a snapshot of the turn so far (user text, assistant text, one-line tool summaries, middle truncated). The aside is stored per engine session for the plugin hook; the main agent is told it "said" this and can correct via a reply tool.
- **R11.6 Remote control.** Sessions started from a remote client never run in bypass mode; a session currently serving a client cannot be cleared or rewound. Error categories: sign-in, update, retry, org policy, needs subscription, network, process stopped.

### 3.12 Host controls: settings, PRs, storage, keep-awake, archive (changed in desktop 3.x)

All requirements in this section are new in desktop 3.x.

- **R12.1 Settings from chat.** `set_setting` MUST change exactly one key per call, behind a card that previews current → new value and a consent nonce (R3.4), and MUST be refused in unattended runs. Settings that govern safety MUST NOT be settable this way; that covers the permission mode, the sandbox, computer use, browser tooling and the lists of allowed sites and trusted hosts. Settable preferences include: auto-archive on PR close (`auto_archive_on_pr_close`, default off), auto-archive after N inactive days (`auto_archive_inactive_days`, default 0 = off), branch prefix (default `claude`), notifications, keep-awake while working (`keep_awake_while_working`, default on), keep-awake on battery (`keep_awake_on_battery`, default on), prompt suggestions (default on), the Remote Control default (unset by default) and the default output style. Confidence: observed.
- **R12.2 Auto-archive (opt-in).** When enabled by R12.1, the host archives a session when its PR merges or closes, or after the configured number of inactive days. Archive MUST be held, and re-checked each sweep, while any of these holds: a turn is running; the session is pinned; live background work would be lost (a hold caused only by background tasks is released after a grace period); side sessions are still live; the session is on screen; its last turn was waiting on the user less than a day ago; or the user restored it from the archive. Confidence: observed.
- **R12.3 PR controls.**
  - `get_status` serves PR state from the app's cache; its description steers the model to call it after creating a PR instead of polling CI checks itself.
  - `set_monitor` toggles auto-fix (which also covers addressing review comments) and auto-archive on close.
  - `set_auto_merge` works only for github.com, takes a merge method (squash by default, merge or rebase) that is ignored under a merge queue, and is carded. Disabling it also leaves the merge queue.
  - `bind_pr` attaches a PR the PR bar missed (fork, enterprise host, opened elsewhere); `unbind_pr` reverses it or restores a dismissed PR.

  Confidence: observed.
- **R12.4 Storage and worktree cleanup.** `get_storage_usage` mirrors the Settings storage page: worktrees (in use / idle / kept), history, records, scratch, installed engine versions, caches and free disk; results are cached for 1 min. `clean_up_worktrees` removes worktrees of sessions inactive for 30, 60 or 90 days after one card; any form that discards uncommitted changes or deletes sessions MUST always be carded. `discard_kept_worktree` (R8.5) is carded in every mode. `open_in_editor` uses the preferred-editor setting; `reveal_path` shows a path in the OS file manager. Confidence: observed.
- **R12.5 Keep-awake.** Each running turn keeps the machine awake by default (subject to the battery setting). `request_keep_awake` extends this until turn end or until the session is idle, e.g. for waits on CI or builds; in default permission mode one approval per session covers later requests. Confidence: observed.
- **R12.6 Session management guards.** Session deletion and permission-mode changes made through tools MUST always raise a card, even where other tools would be auto-allowed (treated like force-ask). Confidence: observed.
- **R12.7 CI monitor additions.** The poller (§3.10) is now merge-queue aware (a "queued" state; the queue's method overrides the requested merge method). PRs inherited by forked sessions MUST NOT be auto-fixed. Auto-fix covers GitHub only. The wake text forbids handing the work to a PR-babysitting skill. Auto-merge and auto-archive switches appear in the PR popover. Confidence: observed.
- **R12.8 Desktop-stopped background commands (changed in 2.1.305–2.1.307).** When the desktop app stops a background command itself (for example while archiving an idle session), the model MUST NOT be told that the user stopped it; the notice instead names the command's output file. Confidence: observed (changelog).
- **R12.9 Mounted plugins under managed-only rules (changed in 2.1.305–2.1.307).** Plugins that the desktop app mounts by path MUST NOT keep their `allowed-tools` grants when managed settings set `allowManagedPermissionRulesOnly`. Confidence: observed (changelog).
- **R12.10 Model switch wait (changed in 2.1.305–2.1.307).** The SDK's model-change call waits up to 15 s for confirmation, so desktop model switches no longer fail when confirmation is slow. Confidence: observed (changelog).

---

## 4. Algorithms

### 4.1 Prompt-append freezing

```python
def system_prompt_append(session, settings, engine_version):
    key = settings_key(settings)            # file links, seeded append, reply tool, trust
    frozen = session.frozen_append
    if frozen and frozen.version == engine_version and frozen.key == key:
        base = frozen.text
    else:
        base = "\n\n".join(f.render() for f in FRAGMENTS if f.enabled(session, settings))
        session.frozen_append = Frozen(base, engine_version, key)
        log("rebuilt", reason="version_changed" if frozen and frozen.version != engine_version
                          else "settings_changed" if frozen else "first")
    return base + live_tail(session)        # only volatile fragment
```

### 4.2 Permission broker with consent nonce

```python
def can_use_tool(session, tool, raw_input, ctx):
    if v := auto_deny(session, tool):          return deny(v)
    if auto_allow(session, tool, raw_input):   return allow(raw_input)
    shown_input, preview = canonicalise_and_validate(tool, raw_input)   # may reject early
    if session.rules.allow(tool, shown_input) and session.mode != "plan" \
       and not force_ask(tool) and not session.is_cloud:
        return allow(shown_input, classification="user_permanent")
    if session.is_scheduled:
        if routine_preapproved(session, tool): return allow(shown_input)
        if not session.opened_by_human:        return deny(needs_human_msg(tool))
    req = PermissionRequest(new_id(), tool, shown_input, preview, ...)
    gui.emit(req)
    decision = await wait_with_timers(req, stall=300, renotify=1800, pulse=10.25,
                                      abort=ctx.signal)
    match decision.kind:
        case "deny":
            drop_consents(req)
            return deny(decision.feedback, interrupt=decision.feedback is None)
        case "once" | "always" | "scheduled":
            if decision.surface != "card" and req.onlyOnCard: return await_again(req)
            nonce = mint_nonce(tool, digest(shown_input))       # single use
            if decision.kind == "always": persist_rules(session, decision.updates)
            return allow({**shown_input, "_consent": nonce})

# inside the host tool server
def serve(tool, args):
    if not consume_nonce(args.pop("_consent"), tool, digest(args)):
        return error("approval no longer matches; nothing changed; call again")
    if not preconditions_still_hold(tool, args):
        return error("state shown on the card changed; nothing changed; call again")
    return execute(tool, args)
```

### 4.3 Lazy rewind

```python
def rewind(session, user_msg_uuid):
    chain = active_chain(session.transcript)
    if user_msg_uuid not in chain: raise Rejected("dead branch")
    target = chain.prev_assistant(user_msg_uuid)
    stop_engine(session)
    session.undo = session.pending_rewind; session.pending_rewind = target
    return {"prefill": text_of(user_msg_uuid)}

def spawn_options(session):
    opts = base_options(session)
    if session.pending_rewind:
        opts |= dict(resume=session.engine_id, resumeSessionAt=session.pending_rewind,
                     forkSession=True)
    return opts

def on_send(session):                       # undo window ends here
    session.undo = None
    note = file_notice(session.rewind_state)   # one of five notices
    if note: inject_note(session, note)
```

### 4.4 Spare pre-warm with fingerprint

```python
def prewarm():
    if failures_in_last(600) >= 3 or not governor.try_slot(): return
    opts = generic_new_session_options()
    spare = Spare(engine=boot(opts, timeout=30), key=fingerprint(opts), born=now())

def claim(requested_opts, session_kind):
    if session_kind in {"cloud","remote","agent","scheduled","spawned","worktree"} \
       or not spare or now() - spare.born > 600:
        return cold_start(requested_opts)
    diff = first_diff(spare.key, fingerprint(requested_opts))
    if diff: log("spare_miss", field=diff); return cold_start(requested_opts)
    return spare.take(timeout=30)
```

### 4.5 CI auto-fix poller

```python
def sweep_loop():
    sleep(15)
    while True:
        prs = due_prs()                                   # backoff & closed-PR cadence
        parallel_map(check_pr, prs, limit=5)
        sleep(300 if window_unfocused_or_idle() else 60)

def check_pr(w):
    checks, rcomments, reviews, icomments, me = gather(...)  # parallel
    if mergeability(w) == "UNKNOWN": sleep(10); re-read
    findings = []
    for c in failed(checks):
        k = f"{w.head}:{c.name[:120]}"
        if k in w.delivered: continue
        if siblings_pending(c) and age(c) < 300: continue  # hold
        findings.append(c); w.delivered.add(k)
    for cm in (rcomments + reviews + icomments)[:20]:
        cid = ("r" if cm.is_review else "i") + str(cm.id)
        if cid in w.delivered_comments or cm.author == me: continue
        if not (cm.is_bot or cm.association in {"OWNER","MEMBER","COLLABORATOR"}): continue
        findings.append(quote(cm.body[:1200])); w.delivered_comments.add(cid)
    if conflicted(w) and conflict_reminder_due(w):     # 30 min * 2^n, ≤3
        findings.append(explain(host_merge_base(w)))
    if findings:
        persist(w)
        deliver_wake(w.session, render_wake(w.prRef, findings))

def deliver_wake(session, msg):
    if engine_cap_reached(): defer_to_next_sweep(session, msg); return
    if session.queue.has_wake(): session.queue.replace_wake(msg)
    else: session.send(msg, origin="auto-continuation", initiator="ci_poller")

def quote(text):
    return "\n".join("> " + l.replace("<", "&lt;") for l in text.splitlines()) \
           + "\n(end of quoted text)"
```
Backoff on fetch failure per PR: skip `min(2**failures, 16)` ticks; closed PRs checked every 30 ticks.

### 4.6 @-mention file index and scorer

```python
def list_files(repo):
    try: return git_ls_files(repo, recurse_submodules=True, timeout=10, hard=15, buf=64<<20)
    except: return bfs(repo, depth=4, max_entries=2000, max_dirs=200, deadline=10,
                       skip={"node_modules",".git","dist","build",".venv","target","vendor"})

def score(query, path):
    if letter_mask(query) & ~letter_mask(path): return None   # 26-bit prefilter
    best = max(subseq_score(query, path), subseq_score(query, basename(path)))
    if best is None: return None
    best += max(0, 32 - len(path)/4)
    if "test" in path.lower(): best /= 1.05
    return best

def subseq_score(q, s):                      # greedy, case-insensitive
    total, last = 0, -1
    for ch in q:
        i = s.lower().find(ch, last + 1)
        if i < 0: return None
        total += 16
        if i == 0: total += 8
        elif s[i-1] in "/\\-_. ": total += 8
        elif s[i].isupper() and s[i-1].islower(): total += 6
        if i == last + 1: total += 4
        else: total -= 3 + (i - last - 1)
        last = i
    return total
```
Keep top-k by binary insertion; empty query returns cached top-level dirs; the listing carries a content hash so the GUI refetches only on change. Content search uses ripgrep JSON output, ≤6 matches per file, git-grep fallback, 200-char previews.


---

## 5. Constants & knobs

| Name | Value |
|---|---|
| Temp-query concurrency / timeout | 2 / 90 s |
| Permission stall telemetry / re-notify / pulse | 300 s / 30 min / ~10.25 s |
| Activity envelope | ≤6 lines; provenance ≤2, terminal ≤3; ≤320 chars/line; ≤24 retained |
| Spare TTL / boot timeout / claim timeout | 10 min / 30 s / 30 s |
| Spare failure budget | 3 per 10 min |
| `update_plan` items / words per item | 1–12 / ≤7 |
| `wrap_up` recap / hard cap / ask / actions / label / message | 300 / 1200 / 100 (was 180; changed in desktop 3.x) / 2 / 24 chars & 4 words / 300 |
| Closing-message guidance | ≈120 words |
| `start_session` fresh background | ≥80 chars; proposals expire 7 days |
| Own-initiative session cards per turn | ≤3 |
| Child notes queued | ≤32 |
| Autonomous wakes without human message | 10 |
| Worktree pool: min age / destructive concurrency / slot watchdog / sweep | 5 min / 2 / 1 h / 30 min |
| CI sweep / unfocused sweep / first sweep | 60 s / 300 s / 15 s |
| CI parallel PRs / backoff cap / closed-PR cadence | 5 / 16 ticks / 30 ticks |
| Mergeability settle | 10 s |
| Conflict reminders | 30 min × 2^n, ≤3 |
| Sibling-pending hold | ≤5 min |
| Comments per wake / body cap / check-name cap | 20 / 1200 / 120 chars |
| Title gen input / output / failure cooldown | 4000 chars / 200 tokens / 3 failures → 5 min |
| File index git timeout / hard / buffer / parallel repos | 10 s / 15 s / 64 MB / 4 |
| BFS fallback | depth 4, 2000 entries, 200 dirs, 10 s |
| Scorer weights | +16 char, +8 boundary, +6 camel, +4 consecutive, +8 start, −(3+gap), short bonus max(0,32−len/4), test ×1/1.05 |
| Content search | ≤6 matches/file, 200-char preview |
| Transcript search | 4 files concurrently; snippet 20 before / 80 after |
| Stats cache | 60 s |
| Pool limits (per-repo max, reap age) | configurable settings; defaults 3 worktrees / 24 h (changed in desktop 3.x; pool gated) |
| `.worktreeinclude` caps | 256 patterns; ≤1024 bytes and ≤32 segments each |
| Transcript search per-file cap | ~50 MB |
| `move_sessions` batch | ≤100 ids |
| Storage-usage cache | 1 min |
| Worktree cleanup inactivity choices | 30 / 60 / 90 days |
| Auto-archive defaults | on PR close: off; inactive days: 0 (off) |
| Keep-awake defaults | while working: on; on battery: on |
| Engine process cap | max(6, ⌊RAM / 3 GiB⌋) (changed by desktop 4.29.0) |
| Idle before eviction / unattended idle pause | ≥60 s / 15 min (changed by desktop 4.29.0) |
| Overlay size caps | ~1 MB per file / ~4 MB total (changed by desktop 4.29.0; semantics inferred) |
| Two-stage checkout timings (observed) | ~60 ms / ~300 ms |
| SDK model-change wait | 15 s (changed in 2.1.305–2.1.307) |

---

## 6. Rationale

- **Tools instead of output parsing**: schemas make GUI contracts testable and errors teachable; scraping prose is brittle.
- **Frozen append**: system-prompt prefix stability is worth more than freshness; volatile data goes in per-turn notes.
- **Nonce-bound approval**: removes the time-of-check/time-of-use gap between what the user saw and what runs, and blocks model-forged "already approved" inputs.
- **Classifier policy for host tools**: an LLM permission judge cannot reason about tools it has no harm model for.
- **Envelopes with authority statements**: wake-up messages arrive in the same channel as untrusted tool output; explicit authorship and "only genuine as its own message" rules defeat look-alikes.
- **Lazy rewind**: append-only history plus resume-at-point is safer than truncation and enables undo.
- **Host-side CI polling**: polling inside the model wastes tokens and turns; the host can dedup, back off and batch.
- **Wake caps**: prevent parent/child ping-pong loops.

---

## 7. Harness design takeaways

1. **T1 — GUI features are tools plus prompt contracts.** Give each UI surface a strictly-typed tool and a short paragraph on when to call it; make validation errors teach the fix. Never scrape prose.
2. **T2 — Tool results steer the next step.** Return runtime-dependent guidance (available actions, what the closing message should contain) in results instead of more system prompt.
3. **T3 — Bind approval to what was displayed.** Canonicalise and validate before asking, show the canonical form, mint a single-use nonce on approval, verify in the tool server; reject tools that impersonate host tools.
4. **T4 — Supply a harm model for every host tool** to the auto-approval classifier (what it does, what the user must have named, what counts as injection).
5. **T5 — Authority-scoped wake envelopes.** State author and authority, treat look-alikes in tool output as data, and quote third-party text line-prefixed, escaped and closed with an explicit end marker.
6. **T6 — Durable state on the host, re-injected after compaction.** The context window is a cache; persist rewind points, delivered sets, notes; restore via a compact/clear session-start hook.
7. **T7 — Lazy, append-only rewind** with undo until next send and a precise notice about file state.
8. **T8 — Prompt cache as a design constraint.** Freeze the append; keep volatility in notes; run helpers as cache-sharing forks with the parent's append.
9. **T9 — Pre-warm but verify.** Reuse spares and pooled worktrees only on exact fingerprint match; log miss reasons; use TTLs and failure budgets.
10. **T10 — Polling engines need dedup keys, backoff and batching**, wait for sibling checks, filter comment authors, replace rather than stack queued wakes, defer at the process cap, and forbid the model from polling.
11. **T11 — Cap autonomous wake-ups** (10 without a human; wake only when all children idle; delegated sessions can't claim "user asked").
12. **T12 — Cheap @-mention search**: VCS file list + bitmask-prefiltered subsequence scorer, hash-versioned listings; brute-force transcript search with a raw-line prefilter.
13. **T13 — Expose the whole GUI as tools, but fence the dangerous ones.** Sidebar, panes, split view, storage and PR controls can all be model-callable; destructive or trust-changing actions (delete, permission mode, discarding work, auto-merge) are always carded, and security settings are never settable from chat.
14. **T14 — Automatic archiving needs explicit holds.** Archive only on opt-in, and hold while a turn runs, work would be lost, the user is looking, or the user recently restored the session; keep dirty worktrees rather than deleting them.
15. **T15 — Overlay local agent config into new worktrees, with caps.** Copy untracked agent config and local memory files into fresh trees, and bound the include-pattern file so a bad pattern list cannot stall creation.
16. **T16 — Govern engine processes by memory, evict only idle work.** Cap live agent processes by installed RAM, react to OS memory pressure, and pause only least-recently-used idle sessions; never pause anything with a running turn, agent, scheduled job or connected remote client. *(desktop 4.29.0)*
17. **T17 — Make new worktrees ready, cheaply and safely.** Check out a verified bootstrap slice first, then the rest in the background; clone dependencies copy-on-write only when every lockfile matches; restore LFS objects from the local store and re-verify their hashes; delete old trees by tombstone-then-background-clean so removal never blocks and never touches a live tree. *(desktop 4.29.0)*

---

## 8. Uncertainties

- Approval-card rendering, the scheduled-run approval-days UI and notification approval rules are inferred from host fields only. Confidence: inferred.
- Full classifier policy prose for host tools (~45 KB) was only sampled; an implementer must author their own.
- How asides physically reach the engine mid-turn is partly inferred.
- Defaults for per-repo warm-worktree max and reap age are unknown. *(changed in desktop 3.x)* Now known (3 / 24 h); the pool's rollout state is still unknown.
- Exact engine behaviour for "rapid follow-up preempt" and "per-task stop" capabilities is inferred (follow-up preempts in-flight turn; stop per background task).
- Remote-control bridge transport and cloud hand-off packaging were only skimmed.
- Rollout state of gated features is unknown. In desktop 3.x the turn server, side-session tools, warm pool and spare pre-warm were all still gated and not live in the reference session. *(desktop 4.29.0)* All four are still gated, `propose_branch` is still absent from the live tool list, and other gated host features seen in 4.29.0 are not covered.
- *(desktop 4.29.0)* No 3.x build after 3.1623.0 was examined, so items tagged "changed by desktop 4.29.0" may have shipped anywhere between 3.1623.0 and 4.29.0.
