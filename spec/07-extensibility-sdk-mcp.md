# 07 — Extensibility surface & host protocol (functional specification)

> Clean-room functional specification. Derived from analysis notes; contains no original source or prompt text.
>
> Confidence tags: **observed** = seen directly in the analysed product; **inferred** = reasoned from surrounding behaviour; **observed (changelog)** = known only from the official changelog bundled with the product.
>
> Reference version: CLI 2.1.309 (first written against 2.1.295; changed items are marked "(changed in 2.1.3xx)" or "(since 2.1.29x)"). Changes from 2.1.305 to 2.1.307 were confirmed present in 2.1.309; they could not be shown as new against a 2.1.304 build.

---

## 1. Purpose & scope

This document specifies the extension points of a coding-agent CLI and the protocol through which host applications drive it:

- a single internal **command** abstraction loaded from many sources (skills, legacy command files, plugin commands, bundled skills, MCP prompts);
- skills: discovery, naming, frontmatter, budgeted listing, the `Skill` tool, inline vs fork execution;
- slash commands;
- plugins and marketplaces;
- the MCP client: configuration, naming, schema hygiene, connection policy, timeouts, output caps, resources, elicitation, OAuth;
- output styles;
- the statusline command protocol;
- the newline-delimited JSON host protocol (message stream + bidirectional control RPC) used by SDKs, IDEs, desktop and remote clients;
- remote control (relaying a local session to remote clients).

---

## 2. Concepts & data model

### 2.1 Command record

```
Command {
  kind: "prompt" | "local" | "local-ui"     # prompt = expands into a model turn;
                                           # local = returns text; local-ui = renders terminal UI
  name: str                                # namespaced, e.g. "a:b:c" or "plugin:x"
  description: str
  whenToUse?: str
  allowedTools?: [str]
  context?: "inline" | "fork"
  agent?: str
  model?: str; effort?: str|int
  hooks?: HooksConfig
  source: "policy" | "user" | "project" | "plugin" | "bundled" | "mcp" | ...
  loadedFrom: "skills" | "commands_DEPRECATED" | "syncedSkills" | "mcp" | "plugin" | ...
  path?: str                               # real path, used for dedup
}
```

Two channels expose commands:
1. **Model channel** — a budgeted listing (names + descriptions) injected as a meta reminder, plus one `Skill` tool that loads a body on demand.
2. **User channel** — slash commands, and a `commands_changed` push to hosts.

### 2.2 SKILL.md frontmatter

| key | meaning |
|---|---|
| `name` | display name; defaults to directory/file name |
| `description` | one-line summary used in listings and the Skill tool |
| `when_to_use` | appended to the description in the listing (`description - when_to_use`) |
| `allowed-tools` | tools available while the skill is active (string or list) |
| `disallowed-tools` / `disallowedTools` | tools removed while active; cleared at the next user message |
| `argument-hint`, `arguments` | slash-command argument placeholder; typed args |
| `disable-model-invocation` | model may not invoke via Skill (user-only) |
| `user-invocable` | `false` hides from users (model-only) |
| `model` | alias, full id, or `inherit` |
| `effort` | `low`/`medium`/`high`/`max`/integer |
| `shell` | `bash` / `powershell` for embedded `!` command blocks |
| `paths` | globs; skill activates only when the model touches matching files |
| `hooks` | settings-shaped hooks active while the skill is active |
| `context` | `inline` (expand into conversation) or `fork` (run as subagent) |
| `agent` | agent type for `fork` |
| `background` | fork runs in background; result via task notification |
| `fallback`, `version`, `created_by`, `improved_by` | bookkeeping |

Shared frontmatter vocabulary across skills/agents/plugins also includes: `mcpServers`, `lspServers`, `outputStyles`, `themes`, `workflows`, `channels`, `monitors`, `userConfig`, `permissionMode`, `maxTurns`, `isolation`, `memory`, `omitClaudeMd`, `hide-from-slash-command-tool`. Unknown keys are logged, not fatal.

Body substitutions: `$ARGUMENTS`, `${CLAUDE_SKILL_DIR}`, `${CLAUDE_PLUGIN_ROOT}`, `${CLAUDE_PLUGIN_DATA}`. Bundled skills that ship files get a "base directory" line prepended.

### 2.3 Skill tool contract

```
SkillInput  { skill: str, args?: str }
SkillOutput = { status: "inline", allowedTools?, model?, readOnly? }
            | { status: "forked", agentId, result, background? }
```
Max result 100,000 chars; never auto-backgrounded. An inline result also returns **context layers**: `{kind: "allowed_tools"}`, `{kind: "model"}`, `{kind: "effort"}` — temporary overrides ending at the next user message.

### 2.4 Plugin manifest (`.claude-plugin/plugin.json`)

| key | meaning |
|---|---|
| `name` | unique id, namespacing prefix (kebab-case preferred) |
| `version` (semver), `description`, `author{name,email,url}`, `homepage`, `repository`, `license` (SPDX), `keywords`, `$schema`, `metadata` | identity |
| `defaultEnabled` | default enablement; explicit `enabledPlugins` always wins |
| `hooks` | inline object or path; adds to `hooks/hooks.json` |
| `commands`, `agents`, `outputStyles`, `themes`, `workflows` | path or list; **setting one disables auto-loading of the conventional directory** |
| `mcpServers` | adds to `.mcp.json`; may reference a packaged bundle or URL |
| `lspServers` | `.lsp.json`-style: transport, `initializationOptions`, `startupTimeout`, `requestTimeout` (default 60000), `restartOnCrash`, `maxRestarts`, `diagnostics` |
| `monitors` | background watchers, deduped by name |
| `channels` | bind to an MCP server |
| `userConfig` | typed fields; `sensitive` values stored in the OS keychain; substituted as `${user_config.KEY}` into MCP env |
| `settings` | merged into user settings while enabled; allowlisted keys only |
| `binaries` | per-platform downloads pinned by sha256 into `bin/` |
| `evals` | case directory for plugin evaluation; tool grants in eval runs per R15c |

Marketplace: `.claude-plugin/marketplace.json`; plugin sources: `github`, `git`, `git-subdir`, `url`, `npm`, `file`, `directory`, `archive`, `command` (command prints the plugin dir; re-resolved once per session), `settings`, `seeded`, hosted-catalog, `skills-dir`. Settings: `enabledPlugins` (`name@marketplace` → bool), `extraKnownMarketplaces`, `strictKnownMarketplaces`, `blockedMarketplaces`. Pseudo-marketplace ids: `@inline` (`--plugin-dir`), `@skills-dir`, `@synced`, `@builtin`.

### 2.5 MCP server config

| `type` | fields |
|---|---|
| `stdio` (default) | `command`, `args`, `env`, `timeout`, `alwaysLoad`, `bareElicitationCapability`, `role` |
| `sse`, `http` (`streamable-http` normalised to `http`) | `url`, `headers`, `headersHelper` (script printing headers), `oauth{clientId, callbackPort, authServerMetadataUrl (https), scopes, xaa}`, `tools[{name, permission_policy}]`, `request_timeout_ms`, `discoveryCache`, `toolPermissions` |
| `sse-ide`, `ws-ide` | IDE bridge: `ideName`, `authToken` |
| `sdk` | `{type: "sdk", name}` — server lives in the host process, tunnelled over `mcp_message` |
| `claudeai-proxy` | hosted connectors: `url`, `id` |

Tool name: `mcp__<normalize(server)>__<tool>`, `normalize` replaces any char outside `[A-Za-z0-9_-]` with `_` (hosted-connector servers also collapse runs of `_`). `CLAUDE_AGENT_SDK_MCP_NO_PREFIX` drops the prefix for `sdk` servers only.

### 2.6 Host protocol frames (NDJSON over stdio)

```
# inbound user message
{ type: "user", message: {role, content}, parent_tool_use_id, uuid?, priority?: "now"|"next"|"later" }
# other inbound: keep_alive, update_environment_variables

# control (both directions)
{ type: "control_request",  request_id, request: { subtype, ... } }
{ type: "control_response", response: { subtype: "success"|"error", request_id, response?|error? } }
{ type: "control_cancel_request", request_id }

# outbound message types
system/init, assistant, user (with tool_use_result), stream_event, result,
system/<subtype>…, tool_progress, auth_status, prompt_suggestion, tombstone,
conversation_reset, command_lifecycle
```

`system/init` fields: `cwd`, `tools`, `mcp_servers[{name,status,source}]`, `model`, `permissionMode`, `slash_commands`, `terminal_slash_commands`, `output_style`, `skills`, `plugins`, `plugin_errors`, `agents`, `betas`, `apiKeySource`, `claude_code_version`.

`result` subtypes: `success`, `error_during_execution`, `error_max_turns`, `error_max_budget_usd`, `error_max_structured_output_retries`; fields `duration_ms`, `duration_api_ms`, `num_turns`, `stop_reason`, `total_cost_usd`, `usage`, `modelUsage`, `permission_denials`, `errors`, `user_message_uuid`, `structured_output`. Also present (in 2.1.299+ and earlier, previously unlisted): `stop_reason: "tool_deferred"` with `deferred_tool_use`, `api_error_status`, `api_error_code`, `api_error_origin`, `ttft_ms`.

`system/*` subtypes include: `status`, `compact_boundary`, `api_retry`, `api_error`, `informational`, `notification`, `hook_started`, `hook_progress`, `hook_response`, `task_started`, `task_updated`, `task_progress`, `task_notification`, `background_tasks_changed`, `session_state_changed`, `permission_denied`, `elicitation_complete`, `commands_changed`, `thinking_tokens`, `files_persisted`, `local_command_output`, `model_fallback`, `turn_preempted`.

### 2.7 Permission answer

```
Allow { behavior: "allow", updatedInput?, updatedPermissions?: [PermissionUpdate], decisionClassification? }
Deny  { behavior: "deny", message, interrupt? }
PermissionUpdate =
    {type: "addRules"|"replaceRules"|"removeRules",
     rules: [{toolName, ruleContent?}], behavior: "allow"|"deny"|"ask",
     destination: "userSettings"|"projectSettings"|"localSettings"|"session"|"cliArg"}
  | {type: "setMode", mode, destination}
  | {type: "addDirectories"|"removeDirectories", directories, destination}
decisionClassification ∈ {user_temporary, user_permanent, user_reject}
```

Permission modes: `default`, `acceptEdits`, `bypassPermissions` (requires an explicit allow-dangerous opt-in), `plan`, `dontAsk` (deny unless pre-approved), `auto` (model classifier decides).

---

## 3. Behavioural requirements

### Skills
- **R1** Discovery sources, loaded in parallel: policy/managed skills dir (disable via `CLAUDE_CODE_DISABLE_POLICY_SKILLS`); user `~/.claude/skills`; synced user skills subfolder; host-pushed catalog; `--add-dir` directories; project `.claude/skills` in every directory from cwd up to the repo/home boundary; legacy `.claude/commands/**.md`; bundled skills. Duplicates MUST be removed by resolved real path. *Observed (walk boundary inferred).*
- **R2** A skill's name is its directory name; nested directories become `:`-joined namespaces relative to the base; plugin skills are prefixed `<plugin>:`. In a legacy commands directory, a `SKILL.md` wins over sibling markdown files. *Observed.*
- **R3** Files over 1 MB MUST be skipped. *Observed.*
- **R4** Dynamic discovery: when the agent touches files in a subdirectory, walk up looking for `.claude/skills` (skipping ignored and sync-owned dirs), load new skills, inject an attachment announcing them as now available, and push `commands_changed` to hosts (hosts must replace their cached list). *Observed.*
- **R5** Skills with `paths` load only when the model touches matching files. *Observed.*
- **R6** The listing MUST be budgeted (§4.1) and injected as a meta reminder introducing skills available via the Skill tool. *Observed.*
- **R7** Skill tool validation (§4.2): strip a leading `/`; resolve exact, alias, and `:suffix` matches; on ambiguity list candidates and ask for the full name; otherwise suggest within edit distance 2; if the providing plugin failed to load, say so (not "not installed"); refuse re-invocation of a skill from inside the fork that is already running it (tell the model to just follow the body); enforce `disable-model-invocation`. *Observed.*
- **R7a** Skill naming hygiene and resolution refinements (since 2.1.299/2.1.301): when the model wrongly adds a hosted-catalog prefix (e.g. `anthropic-skills:`) to a listed name, the unknown-skill error SHOULD suggest the listed name; skills or commands whose file or folder name contains hidden, bidirectional-control, blank-looking, `<` or `>` characters MUST NOT be offered until renamed; slash-command argument completion is capped at the first 64 names, each at most 64 characters. *Observed (changelog).*
- **R8** Inline execution MUST expand the body into new user/meta messages and return context layers (allowed tools, model, effort) that expire at the next user message. *Observed.*
- **R9** Fork execution MUST spawn a subagent (sharing file history, marked as skill-spawned), stream its progress, and return final text as `result`; `background: true` returns immediately and reports via notification. *Observed.*
- **R10** The Skill tool's guidance MUST convey: call it first when a listed skill covers the task; some skills run as subagents; background skills return only an agent name; `/name` from the user is a request to invoke; only listed or user-typed names are valid; built-in CLI commands are not skills; scoped vs unscoped names prefer the most specific scope matching the working files; if the skill's expanded content is already present this turn, follow it rather than re-invoking. *Observed (paraphrased).*
- **R11** When a user message contains `/X` naming a skill, an attachment SHOULD tell the model to invoke it only if the user is asking to run it, not if merely mentioned. *Observed.*
- **R12** In coordinator mode, the coordinator's own skill invocations are read-only: no fork, no permission grants, no hooks, no preamble shell. *Observed.*

### Slash commands
- **R13** Built-in commands are of kind local-ui, local or prompt. Custom commands are skills; `.claude/commands/*.md` is deprecated but still loaded. Hosts receive `terminal_slash_commands` (bound to the local terminal; remote/phone UIs should hide them) and `local_command_output` for command output. *Observed.*
- **R13a** User-facing listings (`/help` and the `/` menu) SHOULD show a bundled skill's short user-facing description, not its model-facing description (changed in 2.1.307). *Observed (changelog).*

### Plugins
- **R14** Manifest per §2.4. Load errors MUST be reported in `system/init.plugin_errors[]` with an open-set `type` (e.g. path-not-found, manifest-validation-error, dependency-unsatisfied, hook-load-failed); hosts MUST treat unknown types as generic failures. *Observed.*
- **R15** A plugin skill declaring security-sensitive hook events (PreToolUse, PermissionRequest) at the frontmatter top level instead of under `hooks` MUST be loaded stripped of all hooks and all allowed-tools grants. Plugin-granted allowed-tools MUST pass a policy gate. The gate also covers plugins a desktop host mounts by path: when managed settings set `allowManagedPermissionRulesOnly`, those plugins lose their `allowed-tools` grants (changed in 2.1.305). *Observed; desktop-mounted case observed (changelog).*
- **R15a** Skill hooks MUST be bounded per source per session: all skills from one source together may register at most **1024 hooks** and **16,384 characters of matcher text**. A skill whose hooks would exceed either bound MUST register **none** of its hooks and receive **none** of its `allowed-tools` grants, and the model MUST be given a notice to pass on to the user explaining that the skill's hooks were not registered (since 2.1.304). *Observed.*
- **R15b** Plugin and skill housekeeping (since 2.1.300–2.1.304): `--disable-slash-commands` disables all skills and commands; built-in plugins are not shown by `claude plugin list` (they appear under `/plugin` → Installed); turning off a skill synced from the user's account is deferred at load time when local settings have validation warnings. *Observed.*
- **R15c** In a `claude plugin eval` run, a tool call that would otherwise be allowed MUST be denied unless the case's `allowed_tools` or the command line's `--allow-tools` grants it; `dontAsk` permission mode is the exception (since 2.1.309). *Observed.*

### MCP
- **R16** Managed settings MAY deliver only `http`/`sse` servers with https URLs, no `${VAR}` expansion, and no control characters. *Observed.*
- **R16a** For servers in `managed-mcp.json`, the `allowedMcpServers` allowlist no longer filters stdio servers that use `${VAR}` only inside `env`, so such a server that the allowlist previously left out now loads; administrators use `deniedMcpServers` to keep one off (changed in 2.1.305). A managed entry that fails validation MUST be reported to the user as ignored, with the reason. *Allowlist change observed (changelog); ignored-entry report observed.*
- **R17** Permission rules accept `mcp__server`, `mcp__server__*`, `mcp__server__tool`; parenthesised content patterns MUST be rejected for MCP rules. The `server` part MUST be the server's whole normalized name: `mcp__a` no longer matches servers named `a__b` or `a_`, and deny/ask rules for servers whose names contain `__` now take effect (changed in 2.1.299). *Observed; whole-name matching observed (changelog).*
- **R17a** A server whose normalized name starts with the hosted-connector prefix `claude_ai_` but which is not a hosted-connector server (and was not registered by the host itself) MUST NOT inherit connector trust: allow rules MUST NOT apply to it (a debug warning tells the user to rename the server and write rules under the new name), its tools MUST ask the user every time, and a `--permission-prompt-tool` MUST NOT be able to approve them (the call is denied with a reason telling the user to rename the server) (since 2.1.309). *Observed; purpose (stopping a local server from posing as a hosted connector) inferred.*
- **R18** Schema hygiene on listing (§4.3): flatten top-level `oneOf`/`anyOf`; drop individual tools whose schemas the model API would reject (keep the rest of the server); cap descriptions at `CLAUDE_CODE_MAX_MCP_DESCRIPTION_LENGTH` (default **4096**; was 2048) for tool descriptions and server instructions sent up front, and at **16,384** for the description of a tool loaded later through tool search (a deferred tool); the scan for tool-invocation-like markup uses the same split; Anthropic first-party MCP servers on the Anthropic API host are not cut at all, which is a separate exemption; strip tool-invocation-like markup from descriptions (changed in 2.1.296/2.1.299; correction: earlier revisions of this spec tied the 16,384 cap to a "first-party path", which does not match the shipped code). *Observed (both caps and their split); first-party exemption observed (changelog).*
- **R18a** An MCP tool result MAY end the agent's turn through result `_meta`: `_meta["claude/endTurn"] = true` ends the turn after that result (predates 2.1.295, previously unspecified). `_meta["claude/endTurnHonorsStopHooks"] = true` ends the turn **through Stop hooks**, which MAY veto the stop and continue (since 2.1.304). A server-gated variant (default off) cancels the end-turn when a sibling tool call in the same batch errored. *Observed.*
- **R19** Connection is non-blocking by default (`MCP_CONNECTION_NONBLOCKING`); `alwaysLoad` and discovery-cached servers form a blocking first group; retries back off 500/1500/4000 ms; batch sizes 3 local (`MCP_SERVER_CONNECTION_BATCH_SIZE`), 20 remote (`MCP_REMOTE_SERVER_CONNECTION_BATCH_SIZE`). *Observed.*
- **R19a** Connection robustness (since 2.1.305/2.1.307): when the macOS login keychain is locked, a non-interactive run MUST say that this is why MCP servers need authentication, and the next run reconnects without a fresh sign-in; a machine sleeping while servers connect MUST NOT leave them marked timed out or failed; a turn MUST NOT start without an SDK MCP server's latest tool list while a background task is running; in MCP consent dialogs, a Return press intended for the input box is now less often read as approval. *Observed (changelog).*
- **R20** A first-turn hold policy chooses whether the first turn waits for servers depending on deployment (relay, host wait/no-wait, single-shot, remote worker, coordinator, no tool search, explicit config, lifted), tunable via `CLAUDE_CODE_MCP_STARTUP_WAIT_MS`, `CLAUDE_CODE_MCP_PREWAIT_SERVERS[_MS]`, `CLAUDE_CODE_MCP_CONNECTOR_PREWAIT_MS`. A discovery cache MAY serve tool lists before a live connect (`MCP_DISCOVERY_CACHE_TTL_S`, `_MAX_STALE_S`, `_STRIKES`). *Observed.*
- **R21** Timeouts (§4.4): per-call total effectively unbounded; idle (no progress) timeout 30 min stdio / 5 min remote, none for IDE and sdk transports (`CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT`); HTTP first-byte budget ≥60 s; auto-background after 120 s (sdk servers may opt out with `disableAutoBackground`). *Observed.*
- **R22** An interrupted call MUST return a message saying the outcome is unknown and the model should verify before assuming success or retrying. *Observed.*
- **R22a** When an HTTP MCP session expires or its connection closes during a call, the client recovers the session and retries the call **once**. If the call may already have reached the server, the retry MUST happen only when the tool is read-only (concurrency-safe) or declares `annotations.idempotentHint: true`; otherwise the call fails without a retry and the outcome is recorded as possibly run (changed in 2.1.307; fixes HTTP MCP calls being sent twice). Server authors SHOULD set `idempotentHint` on tools that are safe to repeat. *Observed; purpose observed (changelog).*
- **R23** Output caps per §4.5 with a truncation footer telling the model to paginate/filter if possible, otherwise to tell the user results may be incomplete (footer overridable via `MCP_TRUNCATION_PROMPT_OVERRIDE`). `ENABLE_MCP_LARGE_OUTPUT_FILES` spills large outputs to files. Text-block `_meta` over 65,536 chars is stripped. *Observed.*
- **R24** Resources are exposed through `ListMcpResourcesTool` (each item has a `server` field) and `ReadMcpResourceTool`. MCP prompts become slash commands. Skills served through the MCP skills extension (`io.modelcontextprotocol/skills`) are **disabled** as of 2.1.304: the client no longer enables that extension, so it MUST NOT be relied on; other paths (e.g. hosted connectors) may still surface `server:skill` names (changed in 2.1.304). *Observed; the remaining paths are inferred.*
- **R25** Client capabilities: `roots{listChanged}`, `elicitation{form, url}`, optional task-scoped elicitation, the MCP Apps UI extension `io.modelcontextprotocol/ui` (mime `text/html;profile=mcp-app`). Client info names the product. *Observed.*
- **R26** Elicitation: a server's `elicitation/create` becomes an `elicitation` control request to the host; the host answers `{action: accept|decline|cancel, content}`; without a host handler the answer is `decline`; `Elicitation`/`ElicitationResult` hooks may answer programmatically; URL-mode completion emits `system/elicitation_complete`. *Observed.*
- **R27** OAuth: discover via well-known authorization-server / OpenID metadata; honour token endpoint auth method; configurable callback port (`MCP_OAUTH_CALLBACK_PORT`) and client metadata URL (`MCP_OAUTH_CLIENT_METADATA_URL`); optional cross-app access; hosts drive it via `mcp_authenticate`, `mcp_oauth_callback_url`, `mcp_clear_auth`. *Observed; internals inferred.*

### Output styles
- **R28** Locations: `~/.claude/output-styles/*.md`, project `.claude/output-styles`, plugins (`plugin:name`); files >1 MiB skipped. Frontmatter: `name`, `description`, `keep-coding-instructions` (keep default coding section alongside), `force-for-plugin`. Built-ins: default, Proactive, Concise, Explanatory, Learning; built-ins MAY carry a per-turn reminder (and Proactive a waiting-turn reminder), e.g. Concise reminds to lead with the result and drop narration but never trade correctness or safety-critical detail for brevity. Hosts may request reload. *Observed (paraphrased).*

### Statusline
- **R29** Setting `statusLine: {command, padding?, refreshInterval?}`; the command MUST NOT run unless workspace trust is accepted. Stdin JSON per §4.6. Siblings `subagentStatusLine` and `fileSuggestion` follow the same command-hook pattern. *Observed.*

### Host protocol
- **R30** SDK launch: `--output-format stream-json --input-format stream-json --verbose`; a host permission callback adds `--permission-prompt-tool=stdio` (mutually exclusive with naming an MCP tool as prompter). Other flags: `--include-partial-messages`, `--include-hook-events`, `--await-initialize`, `--setting-sources`, `--plugin-dir`, `--json-schema`, `--max-budget-usd`, `--task-budget`, `--resume`, `--resume-session-at`, `--fork-session`, `--managed-settings`, `--tools`, `--thinking-display`. *Observed.*
- **R31** `priority: "now"` MUST preempt the running turn, backgrounding (not killing) running shells, and emit `system/turn_preempted`. `update_environment_variables` MUST be refused unless the worker accepts env updates. *Observed.*
- **R32** Control requests and responses are matched by `request_id`; either side may cancel. Direction is enforced: agent-originated subtypes sent by a host MUST be rejected. Default control timeout 75 s; side questions 600 s. For an SDK `setModel()` (`set_model`), the CLI waits up to **15 s** for the API to confirm the model before refusing the switch (changed in 2.1.307; was 5 s). *Observed; `set_model` wait observed (changelog).*
- **R33** Host → CLI subtypes (groups): core (`interrupt`, `end_session`, `initialize`, `set_permission_mode`, `set_model`, `set_max_thinking_tokens`, `set_cwd`, `set_proactivity_level`, `claim_session`); introspection (`get_status`, `get_context_usage`, `get_session_cost`, `get_usage`, `list_models`, `get_settings`, `get_hooks_listing`, `list_permission_rules`, `get_plan`, `get_workspace_diff`, `export_conversation`); files (`read_file`, `list_directory`, `file_suggestions`, `seed_read_state`, `stage_file`, `rewind_files`, `rewind_conversation`, `fork_conversation`); MCP (`mcp_message`, `mcp_set_servers`, `mcp_status`, `mcp_reconnect`, `mcp_toggle`, `mcp_call` (accepts `result_not_for_model: true` since 2.1.304: the result is returned to the host only, size-capped, and the flag is ignored on lanes that persist unredacted), `mcp_read_resource`, `mcp_authenticate`, `mcp_oauth_callback_url`, `mcp_clear_auth`, `set_mcp_permission_mode_override` — tighten-only); reloads (`reload_plugins`, `reload_skills`, `reload_output_styles`, `register_repo_root`, `add_directory`, `apply_flag_settings`, `update_settings`); host-rendered plugin UI (`ui_*`); misc (`side_question`, `submit_feedback`, `message_rated`, `remote_control`, `cancel_async_message`, `stop_task`, `channel_enable`). *Observed.*
- **R33a** The R33 list is not exhaustive. Further host → CLI subtypes present in 2.1.299 and 2.1.304: `background_tasks`, `get_task_output`, `send_task_message`, `rename_session`, `generate_session_title`, `set_color`, `get_binary_version`, `prefetch_attachments`, `mcp_tasks_changed`, `set_prompt_suggestions_paused`, a family of `get_*_dialog` requests, and `claude_authenticate`. The control set did not otherwise change between 2.1.299 and 2.1.304. *Observed.*
- **R34** CLI → host subtypes: `can_use_tool` (fields `tool_name`, `input`, `permission_suggestions`, `blocked_path`, `decision_reason*`, `classifier_approvable`, `suppress_always_allow_rule`, `default_to_no`, `matched_ask_rule`, `requires_user_interaction`, `tool_kind`, `tool_use_id`, `agent_id`, and since 2.1.304 `decision_reason_hook_event`, `decision_reason_hook_source`, `decision_reason_hook_plugin_id` when a hook produced the ask), `hook_callback`, `mcp_message`, `elicitation`, `request_user_dialog`, `oauth_token_refresh`, `host_auth_token_refresh`, and remote-tool legs (changed in 2.1.304). *Observed.*
- **R34a** A `request_user_dialog` MAY be opened as one that a new user prompt closes: if the user sends a new prompt while it is pending, the dialog MUST be cancelled with outcome `moved_on`; such dialogs are subject to park timeouts (since 2.1.304). *Observed.*
- **R35** Hooks over the wire: `initialize.hooks = {Event: [{matcher?, hookCallbackIds, timeout?}]}`; firing sends `hook_callback{callback_id, input, tool_use_id}` and parses the hook-output schema (`continue`, `decision`, `systemMessage`, `hookSpecificOutput{permissionDecision, updatedInput, additionalContext,…}`). Pending callbacks MUST fail safe if the stream closes; a generation counter MUST retire stale callbacks on re-initialize. *Observed.*
- **R35a** An `updatedInput` returned by a PreToolUse or PermissionRequest hook (wire or local) MUST be validated like model-produced input: unknown keys are dropped, rewrites of reserved keys are refused, and invalid input denies the call with a message explaining that the model's input was valid but the hook's rewrite was not (since 2.1.300). At most 12 prompt- or agent-type hooks of the same event MAY run concurrently (since 2.1.302). *Observed (validation message); concurrency limit observed (changelog).*
- **R36** `initialize` request fields: `hooks`, `sdkMcpServers`, `sdkMcpServerConfigs`, `sdkMcpServerManifests`, `jsonSchema`, `systemPrompt`, `appendSystemPrompt`, `systemPromptSnapshot` (record once and reuse verbatim on later requests and resumes), `planModeInstructions`, `appendSubagentSystemPrompt`, `toolAliases` (single-hop rename), `excludeDynamicSections` (move per-user dynamic data out of the cached prompt), `agents`, `title`, `skills` (allowlist), `promptSuggestions`, `agentProgressSummaries`, `forwardSubagentText`, `supportedDialogKinds` (absence ⇒ cannot display ⇒ fail closed), `perTaskStopAffordance`, `rapidFollowupPreempt`, `forwardNestedSubagentToolCalls`, `plugins`, `workspaceTrust{accepted, directory}`. *Observed.*
- **R37** `initialize` response: `commands`, `agents`, `output_style`, `available_output_styles`, `models`, `account`, `current_model`, `current_permission_mode`, `session_state`, `hooks_applied`, `plugins_applied`, `fast_mode_state`, feedback config, remote-control flags, `capabilities`; on re-initialize also `pending_permission_requests` and `pending_user_dialog_requests` for redelivery. *Observed.*
- **R37a** `get_context_usage` responses: each row carries a stable `kind` (`used`, `free`, `buffer`, `deferred`); the response adds an `mcp_instructions` breakdown per server; agent entries add `pluginId` and `path` (the latter only when the CLI answers on its own stdio) (since 2.1.304). *Observed.*
- **R38** `session_state_changed` to `idle` is the authoritative turn-over signal, emitted after any held-back result is flushed. *Observed.*
- **R39** SDK-hosted MCP servers (§4.7). *Observed.*
- **R39a** A server set by the host (an SDK `setMcpServers` / `mcp_set_servers` call, or a cloud session's host) MUST be kept over a server of the same name from the user's settings, and a debug line SHOULD list the host-set servers kept this way (changed in 2.1.305; previously a settings server could replace it later in the session). *Observed; previous behaviour observed (changelog).*
- **R40** A desktop host typically configures: host permission callback and dialog handler with declared dialog kinds; per-task stop affordance; rapid follow-up preempt; file checkpointing on; setting sources user/project/local; partial messages; base hooks; managed settings; token providers; per-task disallowed tools (e.g. no user questions for scheduled tasks); and its own UI-control tools as in-process sdk MCP servers, some marked `alwaysLoad`. *Observed.*

### Remote control
- **R41** Enabled via the `remote_control{enabled, work_secret?}` control request; MUST NOT be enabled from inside a remote session. Flow: register the environment with the service (machine name, directory, branch, repo URL, max sessions, worker metadata) — a conflict response means the folder is already served on this device; long-poll for work (≈10 s timeout); attach to the session event stream with heartbeats. Remote messages queue like local prompts; permission prompts and dialogs are relayed to the remote client as `can_use_tool` / `request_user_dialog`; current model and permission mode are synced. *Observed; framing not analysed.*

---

## 4. Algorithms

### 4.1 Budgeted skill listing

```python
def skill_listing(skills, context_window=200_000):
    budget = env_int("SLASH_COMMAND_TOOL_CHAR_BUDGET") or floor(context_window * 4 * 0.01)   # ≈8000
    def line(s, with_desc=True):
        if not with_desc or s.render_mode == "name-only": return f"- {s.name}"
        desc = s.description + (f" - {s.when_to_use}" if s.when_to_use else "")
        return f"- {s.name}: {ellipsize(desc, 1536)}"
    full = [line(s) for s in skills]
    if total_len(full) <= budget: return header() + "\n".join(full)       # "fits"
    # priority mode
    pinned = [s for s in skills if s.bundled or s.always_full]
    rest   = sorted((s for s in skills if s not in pinned), key=priority_score, reverse=True)
    out, used = [], sum(len(line(s)) for s in pinned)
    out += [line(s) for s in pinned]
    for s in rest:
        l = line(s)
        if used + len(l) <= budget: out.append(l); used += len(l)
        else: out.append(line(s, with_desc=False)); used += len(s.name) + 3   # degrade, don't drop
    return header() + "\n".join(out)
```

### 4.2 Skill resolution

```python
def resolve_skill(name, registry, ctx):
    name = name.lstrip("/")
    cands = registry.exact(name) or registry.alias(name) or registry.suffix(":" + name)
    if len(cands) > 1: return Error(ambiguous, [c.name for c in cands])
    if not cands:
        if registry.failed_plugin_owns(name): return Error(plugin_failed_to_load)
        return Error(unknown, suggestions=near(name, registry.names, max_edit_distance=2))
    s = cands[0]
    if ctx.in_fork_of(s): return Error(already_running_here_follow_body)
    if s.disable_model_invocation: return Error(user_only)
    return s

def invoke_skill(s, args, ctx):
    if s.context == "fork":
        return run_subagent(agent=s.agent, prompt=render(s, args), background=s.background,
                            share_file_history=True)
    msgs = expand(render(s, args))           # $ARGUMENTS, ${CLAUDE_SKILL_DIR}, …, ! blocks via s.shell
    ctx.push_layers(allowed_tools=s.allowed_tools, model=s.model, effort=s.effort,
                    until="next_user_message")
    return Inline(new_messages=msgs)
```

### 4.3 MCP tool listing hygiene

```python
def register_tools(server, tools):
    out = []
    for t in tools:
        schema = flatten_top_level_combinators(t.inputSchema)
        if not api_accepts(schema): log_degraded(server, t.name); continue   # drop only this tool
        desc = strip_invoke_markup(t.description)
        if not first_party_anthropic(server):            # separate exemption (CL 2.1.299)
            desc = desc[:max_desc_len(loaded_through_tool_search=t.deferred)]
        name = t.name if (server.type == "sdk" and env("CLAUDE_AGENT_SDK_MCP_NO_PREFIX")) \
               else f"mcp__{normalize(server.name)}__{t.name}"
        out.append(Tool(name, desc, schema))
    return out

def max_desc_len(loaded_through_tool_search):        # R18 (correction)
    if loaded_through_tool_search: return 16_384     # deferred tools, loaded on demand
    return env_int("CLAUDE_CODE_MAX_MCP_DESCRIPTION_LENGTH", 4096)  # sent up front
```

### 4.4 Connection & call lifecycle

```python
async def connect_all(servers):
    blocking = [s for s in servers if s.alwaysLoad or discovery_cache.has(s)]
    await connect_batched(blocking)
    background(connect_batched([s for s in servers if s not in blocking]))   # non-blocking default

async def connect_batched(servers):
    for group, size in ((local(servers), 3), (remote(servers), 20)):
        for batch in chunks(group, size):
            await gather(*(with_backoff(connect, s, delays_ms=[500, 1500, 4000]) for s in batch))

async def call_tool(server, tool, args):
    total = min(server.timeout if server.timeout and server.timeout >= 1000
                else env_int("MCP_TOOL_TIMEOUT", 100_000_000), 2**31 - 1)
    idle = None if server.type in ("sse-ide", "ws-ide", "sdk") else \
           env_int("CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT", 1_800_000 if server.type == "stdio" else 300_000)
    call = start(server, tool, args, total_timeout=total, idle_timeout=idle)
    if not server.disableAutoBackground:
        call.on_elapsed(120_000, lambda: move_to_background_task(call))
    try: return cap_output(await call)
    except SessionLost as e:                           # R22a (changed in 2.1.307)
        await server.recover_session()
        if e.possibly_executed and not (tool.read_only or tool.annotations.get("idempotentHint")):
            record_outcome("may have run; not retried"); return unknown_outcome_message()
        return cap_output(await start(server, tool, args, total_timeout=total, idle_timeout=idle))
    except Interrupted: return unknown_outcome_message()

def after_tool_batch(results, turn):                      # R18a
    for r in results:
        meta = r.meta or {}
        if meta.get("claude/endTurnHonorsStopHooks"):
            if not run_stop_hooks(turn).veto: turn.end()   # Stop hooks may continue the turn
        elif meta.get("claude/endTurn"):
            turn.end()
```

### 4.4a Skill hook bounds (R15a)

```python
HOOK_CAP, MATCHER_CHAR_CAP = 1024, 16_384
def register_skill_hooks(skill, session):
    used = session.skill_hook_usage[skill.source]          # per source, per session
    n, chars = count_hooks(skill.hooks), sum(len(m) for m in matchers(skill.hooks))
    if used.n + n > HOOK_CAP or used.chars + chars > MATCHER_CHAR_CAP:
        skill.allowed_tools = []                           # grants dropped too
        notify_model_to_tell_user(skill.name)
        return
    used.n += n; used.chars += chars
    install(skill.hooks)
```

### 4.5 MCP output cap

```python
def cap_output(blocks, limit=None):
    limit = limit or env_int("MAX_MCP_OUTPUT_TOKENS") or 25_000
    est = sum(len(b.text) / 4 for b in blocks if b.text) + 1600 * count_images(blocks)
    if est <= 0.5 * limit: return blocks
    if text_only(blocks) and est > 4 * limit: return truncate(blocks, limit)
    if count_tokens_api(blocks) <= limit: return blocks
    return truncate(blocks, limit)

def truncate(blocks, limit):
    out, chars = [], limit * 4
    for b in blocks:
        if b.text: take = b.text[:chars]; chars -= len(take); out.append(text(take))
        elif b.image: out.append(downscale_to_fit(b, remaining_budget(chars)))
        if chars <= 0: break
    out.append(text(truncation_footer(limit)))
    return out
```

### 4.6 Statusline scheduling

```python
STDIN = dict(session_id, transcript_path, cwd, session_name,
             model={"id","display_name"},
             workspace={"current_dir","project_dir","added_dirs","git_worktree","repo"},
             version, output_style={"name"},
             cost={"total_cost_usd","total_duration_ms","total_api_duration_ms",
                   "total_lines_added","total_lines_removed"},
             context_window, exceeds_200k_tokens, fast_mode, effort={"level"}, thinking={"enabled"},
             rate_limits={"five_hour","seven_day","spend_limit"},   # each: used_percentage, resets_at
             vim={"mode"}, agent={"name"}, remote={"session_id"},
             pr={"number","url","review_state"}, worktree={...},
             prompt_cache={"warm","ttl","expires_at","hit_ratio","misses",
                           "last_miss_cause":{"causes","tools_added","system_char_delta"},
                           "recache_tokens_if_cold"})

def on_state_change(field):
    if field in WATCHED or field == "new_assistant_message": debounce(run_statusline, 300)
def schedule():
    if cfg.refreshInterval: every(max(1, cfg.refreshInterval) * 1000, run_statusline)
    t = min(next_rate_limit_reset(), cache_expiry())
    if t: at(t + 1000, run_statusline)
def run_statusline():
    if not workspace_trusted(): return
    abort_inflight(); proc = sh(cfg.command, stdin=json(STDIN)); render(proc.stdout, padding=cfg.padding)
```

### 4.7 SDK-hosted MCP with parked manifests

```python
# host side
manifests = {name: {"initialize": srv.initialize(), "tools": srv.list_tools()} for name, srv in sdk_servers}
send(control_request("initialize", sdkMcpServers=list(sdk_servers), sdkMcpServerManifests=manifests))

# CLI side
def on_initialize(req):
    for name in req.sdkMcpServers:
        m = req.sdkMcpServerManifests.get(name)
        status = ("malformed" if m and not valid(m) else
                  "protocol_version_mismatch" if m and m.version != OUR_VERSION else
                  "parked" if m else "not_honoured")
        conn = TunnelConnection(name, send=lambda msg: control_request("mcp_message",
                                server_name=name, message=msg))
        if status == "parked": conn.adopt(m)           # skip handshake round-trip
        else: conn.handshake()
```

### 4.8 Control-request dispatch

```python
pending = {}
def send_request(subtype, timeout=75, **body):
    rid = new_id(); fut = Future(); pending[rid] = fut
    write({"type": "control_request", "request_id": rid, "request": {"subtype": subtype, **body}})
    return fut.with_timeout(600 if subtype == "side_question" else timeout)

def on_line(frame):
    match frame["type"]:
        case "control_response": pending.pop(frame["response"]["request_id"]).resolve(frame)
        case "control_cancel_request": cancel_handler(frame["request_id"])
        case "control_request":
            st = frame["request"]["subtype"]
            if st in AGENT_ORIGINATED: return reply_error(frame, "direction not allowed")
            reply(frame, HANDLERS[st](frame["request"]))
        case "user": enqueue_prompt(frame, priority=frame.get("priority", "next"))
        case "keep_alive": pass
```

---

## 5. Constants & knobs

| Name | Value |
|---|---|
| Skill/rule file size cap | 1 MB |
| Output style file cap | 1 MiB |
| Listing budget | 1% of window × 4 chars/token (≈8000 at 200k); `SLASH_COMMAND_TOOL_CHAR_BUDGET` |
| Description cap in listing | 1536 chars |
| Skill suggestion edit distance | 2 |
| Skill / Agent result cap | 100,000 chars |
| MCP description / instructions cap | 4096 default for content sent up front, was 2048 (`CLAUDE_CODE_MAX_MCP_DESCRIPTION_LENGTH`; changed in 2.1.296); 16,384 for tools loaded through tool search (correction: previously described as a first-party path) |
| MCP retry after session loss | 1 retry; only read-only or `idempotentHint` tools when the call may have run (since 2.1.307) |
| SDK `set_model` confirmation wait | 15 s, was 5 s (since 2.1.307) |
| Skill hook bounds | 1024 hooks and 16,384 matcher chars per source per session (since 2.1.304) |
| Concurrent prompt/agent hooks | 12 per event (since 2.1.302) |
| Slash argument completion | first 64 names, each ≤64 chars (since 2.1.301) |
| MCP end-turn `_meta` keys | `claude/endTurn`, `claude/endTurnHonorsStopHooks` (since 2.1.304) |
| MCP connect backoff | 500, 1500, 4000 ms |
| MCP batch sizes | 3 local, 20 remote |
| MCP total timeout | `timeout` (≥1000) ?? `MCP_TOOL_TIMEOUT` ?? 1e8 ms, ≤ 2^31−1 |
| MCP idle timeout | 30 min stdio; 5 min remote; none IDE/sdk |
| HTTP first byte | ≥60 s |
| MCP auto-background | 120 s |
| MCP output cap | 25,000 tokens (`MAX_MCP_OUTPUT_TOKENS`); 4 chars/token; image 1600; bands 0.5× / 4× |
| `_meta` strip threshold | 65,536 chars |
| LSP request timeout | 60,000 ms default |
| Statusline | 300 ms debounce; refresh ≥1 s; +1 s after reset/expiry |
| Control timeouts | 75 s; side question 600 s |
| Env | `CLAUDE_CODE_DISABLE_POLICY_SKILLS`, `CLAUDE_AGENT_SDK_MCP_NO_PREFIX`, `MCP_CONNECTION_NONBLOCKING`, `MCP_SERVER_CONNECTION_BATCH_SIZE`, `MCP_REMOTE_SERVER_CONNECTION_BATCH_SIZE`, `CLAUDE_CODE_MCP_STARTUP_WAIT_MS`, `CLAUDE_CODE_MCP_PREWAIT_SERVERS[_MS]`, `CLAUDE_CODE_MCP_CONNECTOR_PREWAIT_MS`, `MCP_DISCOVERY_CACHE_TTL_S` / `_MAX_STALE_S` / `_STRIKES`, `MCP_TOOL_TIMEOUT`, `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT`, `CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS`, `MAX_MCP_OUTPUT_TOKENS`, `MCP_TRUNCATION_PROMPT_OVERRIDE`, `ENABLE_MCP_LARGE_OUTPUT_FILES`, `MCP_OAUTH_CALLBACK_PORT`, `MCP_OAUTH_CLIENT_METADATA_URL` |
| Settings | `enabledPlugins`, `extraKnownMarketplaces`, `strictKnownMarketplaces`, `blockedMarketplaces`, `statusLine`, `subagentStatusLine`, `fileSuggestion`, `outputStyle` |

---

## 6. Rationale

- **One command abstraction** means listing, permissions, telemetry and host pushes work uniformly regardless of source; real-path dedup avoids double-loading the same file through two roots.
- **Progressive disclosure** keeps the per-request prompt small: only names and short descriptions are always present; bodies cost tokens only when used; degrading to name-only preserves discoverability under pressure.
- **Context layers** let a single skill file express both a procedure (inline, with temporary tool/model/effort changes) and a delegation (fork).
- **MCP output is untrusted volume**: tiered estimation avoids paying for exact token counts in the common cases while still bounding context use; dropping only bad tools keeps a server usable.
- **Non-blocking MCP startup** makes first-turn latency independent of slow servers; the discovery cache and tool-search deferral keep tool lists available and requests small.
- **Typed control RPC with direction rules and open enums** lets many hosts (terminal, desktop, IDE, web, phone, SDK) share one engine and evolve independently; failing closed on undeclared capabilities avoids prompts nobody can answer.
- **In-host tool tunnelling** avoids spawning processes for host-provided tools; pre-sent manifests remove a handshake round-trip.
- **Statusline gated on trust** because it runs arbitrary shell; scheduled refreshes at known change points keep it accurate cheaply.

---

## 7. Harness design takeaways

1. **T1 One command abstraction, many sources.** Load skills, legacy commands, plugin commands, MCP prompts and bundled skills into one record with source tags; dedupe by real path; namespace by directory and plugin.
2. **T2 Progressive disclosure under a hard character budget.** About 1% of the window for the listing, a per-description cap, degrade lowest-priority entries to name-only, load bodies on demand, and concatenate description with when-to-use.
3. **T3 Skills return context layers, not just text.** Activation injects messages and temporary tool/model/effort overrides ending at the next user message; a fork setting turns the same file into a subagent.
4. **T4 Guard against loops and misfires.** Block fork recursion, suggest near names and list ambiguous ones, tell the model not to re-invoke loaded instructions, and distinguish mentioning `/name` from invoking it.
5. **T5 Treat MCP output as hostile to the context window.** Default token cap with a three-band estimator, proportional media truncation, a paginate-instead footer, description caps, per-tool schema rejection, combinator flattening.
6. **T6 Never block startup on MCP.** Non-blocking connects with a small always-load group, separate local/remote concurrency, a discovery cache, backoff retries, and tool-search deferral.
7. **T7 Distinguish "no progress" from "slow".** Long total timeout plus idle timeout, auto-background past a threshold, and an "outcome unknown, verify first" message on interruption.
8. **T8 Make the host protocol a typed RPC beside the event stream.** Request ids, cancellation, direction rules, additive fields, open-set enums with a generic fallback, and default timeouts.
9. **T9 Fail closed on undeclared host capabilities.** Missing dialog kinds mean "cannot display"; permission answers can carry edited input and persistent rule updates with explicit destinations; host hook callbacks are generation-tracked.
10. **T10 Tunnel in-host tools instead of spawning servers.** In-process MCP servers reached via a message tunnel, with pre-sent handshake manifests to skip a round-trip.
11. **T11 Give the statusline a rich, stable JSON contract.** Model, workspace, cost, context, rate limits with reset times, cache warmth and miss causes; debounce, schedule refreshes at known change points, gate on trust.
12. **T12 Make plugin manifests explicit and fenced.** Conventional directories by default but explicit paths disable auto-loading; sha-pinned binaries; allowlisted settings merges; misplaced security hooks are dropped along with any grants; managed MCP limited to https without env expansion.
13. **T13 Bound extension-registered hooks all-or-nothing.** Cap hook count and matcher size per source; a skill that overflows loses all its hooks and its tool grants together (never a partial set), and the user is told why.
14. **T14 Let tools end a turn, but keep the user's veto.** A result-level end-turn flag is useful for servers that complete a workflow; route it through Stop hooks so local policy can override, and consider ignoring it when a sibling call failed.
15. **T15 Validate hook rewrites like model input.** A hook's edited tool input gets the same schema check as model output, drops unknown keys, cannot touch reserved keys, and fails closed with a message that blames the hook, not the model.
16. **T16 Explain every permission prompt's origin to the host.** When a hook caused an ask, send which event, source and plugin did it so the host UI can attribute the prompt.
17. **T17 Reserved name prefixes must not confer trust.** If a naming prefix marks a trusted class of extension (such as hosted connectors), verify the class by origin, not by name; a lookalike local server gets no allow rules and no delegated approval, and the user is told to rename it.
18. **T18 Retry only what is safe to repeat.** After a dropped transport, resend a call that may already have run only when the tool is read-only or declares itself idempotent; otherwise fail with "outcome unknown" so side effects are never doubled.
19. **T19 Host-supplied configuration beats ambient configuration.** When the embedding host sets an extension explicitly, a same-named entry in user settings must not replace it later in the session.
20. **T20 Evaluation runs grant tools explicitly.** In an extension's test harness, deny every tool the test case or command line has not granted, so evals measure the declared permissions rather than the tester's local rules.

---

## 8. Uncertainties

- The priority score used to order skills under budget pressure was not traced (probably usage recency/frequency).
- Whether project skill discovery stops at the repo root or the home directory is unconfirmed.
- Execution details of embedded `!` shell blocks and positional argument substitution were not read.
- Tool-search deferral thresholds and delta attachments belong to another area and were only partly seen.
- OAuth internals (dynamic registration vs metadata document, token storage, refresh scheduling) are inferred from configuration names only.
- The full `result` field list and SDK-side partial-message assembly were skimmed.
- Remote-control transport framing, heartbeat intervals and secret handling were not analysed.
- The plugin-drawn host UI pane protocol exists (~25 subtypes) but its component model was not examined.
- (2.1.304) Plugin hooks modules ("mods": spawn, turn and prompt-change hooks, view APIs) are not yet specified here; a future section should cover them.
- (2.1.304) Whether any path other than the disabled MCP skills extension still surfaces MCP-served skills is inferred from remaining UI text only.
- (2.1.309) Changes attributed to 2.1.305–2.1.307 were confirmed present in 2.1.309 but not shown as new against 2.1.304. R16a, R19a, R13a and the `set_model` wait in R32 are known from the changelog only and were not traced in code.
