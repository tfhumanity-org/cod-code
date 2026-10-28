# 05 — Tools and long-running work

> Behaviour described here is as of Claude Code CLI **2.1.309** (desktop app 4.29.0) and may change in later builds.
> Citations point into `spec/`: `[03 R17]` = requirement R17 of `spec/03-*.md`; `[03#T3]` = takeaway T3; `[03 §4.2]` = section 4.2; `[Δ38]` = item 38 of `spec/CHANGES-2.1.236-to-2.1.295.md`. "(inferred)" marks advice that follows from the spec but is not stated in it. Changes since 2.1.295 are cited by the spec requirement that describes them; the overviews are `spec/CHANGES-2.1.295-to-2.1.304.md` and `spec/CHANGES-2.1.304-to-2.1.309.md`.

> **TL;DR**
> - **Ask for independent reads and searches together.** Read-only calls run in parallel, up to 10 at once. Anything that writes runs serially, in order [03 R9–R14] [01 R10].
> - **Edit only works on a file the agent has fully read.** The harness checks content hashes, so formatters rarely break edits. When they do, the fix is "Read, then retry" [03 R17–R22].
> - **Every Bash call is a fresh shell.** The working directory carries over between calls; exported variables do not [03 R38–R39].
> - **Never sleep-poll.** Commands that time out move to the background instead of dying. Use background runs, Monitor, or desktop PR tools for waiting. The launch result now tells the agent outright not to poll the output file [03 R40–R42] [06 R43, R46].
> - **A failed search is now an error, not "no matches"** [03 R36a]. Believe an empty result.
> - **MCP tools load lazily via ToolSearch**, so ten servers cost little prompt space. Their outputs are capped at about 25k tokens [03 R54–R56] [07 §4.5].

---

## 1. How a batch of tool calls runs

Tools start **while the model is still streaming**. A call is queued as soon as its block is complete [01 R9] [03 R10]. Concurrency is decided **per call from its parsed input** [03 R9]:

- Read, Grep, Glob, ToolSearch and similar read-only tools are concurrency-safe.
- **Bash is concurrency-safe exactly when its command is provably read-only** (`git status`, `ls`, `cat`…). Anything else is serial [03 R43] [03#T1].
- An unsafe call blocks everything queued after it. Results always come back in the original order [03 R11].
- Parallelism is capped at 10 (`CLAUDE_CODE_MAX_TOOL_USE_CONCURRENCY`) [01 R10].
- **A tool call that can't be parsed at all is retried twice** (since 2.1.307; it used to be once), with a nudge to emit the call again. The third unparseable call in a row ends the turn [03 R2a] [01 R30]. If a turn ends that way, rephrase or split the request rather than repeating it (inferred).

**What to do:**
- Phrase requests so independent lookups can happen together, e.g. "read the handler, its test and the router, then propose the change". Interleaving a write between reads serialises everything after it.
- Keep read-only checks as separate, simple commands. `git status && npm test` is one serial call; `git status` alone can run in parallel with three Reads (inferred from [03 R43]).

## 2. Read, edit and staleness

### Read-before-edit
Edit and Write on an **existing** file fail unless the agent has a **non-partial** read of it on record [03 R17]. New files are exempt.
- A **partial** read means an explicit `offset`/`limit` range, or an auto-paginated read of a big file [03 §2.3, R49].
- The ledger is cleared on compaction [05 R21], so the first edit after a compaction may need a fresh Read.

### Staleness without the retry loop
If the file's mtime moved since the read:
- **Same content hash** (touched, or a formatter wrote identical bytes): the edit proceeds [03 R18].
- **Content really changed but `old_string` still matches exactly once, and the path is auto-allowed:** the edit applies and the agent is warned that the file contains changes it hasn't seen [03 R19].
- **Otherwise:** the edit fails with a message suggesting a formatter may have rewritten the file, and telling the agent to Read again [03 R19].

After a shell command that looks like a formatter or fixer (`prettier`, `black`, `ruff format`, `cargo fmt`, `--fix`, `--write`, `--in-place`…), the harness re-checks every previously-read file. It tells the agent which ones changed, naming up to 5 [03 R22]. Separately, the agent gets a diff snippet for files it read in full that changed on disk, with wording that treats the change as intentional [02 R32].

**Practical upshot:** running a formatter mid-task is fine. A stale-edit failure costs one Read. Don't disable your formatter to "help" the agent.

### Edit matching quirks [03 §4.3]
The matcher is lenient, and then restores the file's own style:
- **Curly quotes and straight quotes match each other**, and the replacement is re-curled if the file uses curly quotes.
- **Unicode escape sequences** (`é` vs `é`) match either way, and the replacement is re-escaped in the file's style.
- **Trailing whitespace is stripped** from `new_string` lines in non-Markdown files [03 R28]. If your format depends on trailing spaces outside `.md`, use a different approach.
- **Deleting a line** (empty `new_string`) also removes the trailing newline [03 R30].
- **Multiple matches fail** unless `replace_all` is set. The error states the count [03 R31], and the fix is more surrounding context.
- **Encoding, BOM and line endings are preserved** [03 R33]. `.ipynb` must go through NotebookEdit.
- **Legacy encodings are refused, not rewritten** (since 2.1.299). Edit and NotebookEdit refuse files that aren't valid UTF-8 or UTF-16LE (Windows-1252, Shift-JIS, GBK and so on). Write won't silently convert such files, or UTF-16BE files, to another encoding [03 R33]. If you have legacy-encoded sources, convert them in a deliberate commit, or tell the agent to use a tool such as `iconv` (inferred).
- **A subagent cannot write `REPORT*.md`, `SUMMARY*.md`, `FINDINGS*.md` or `ANALYSIS*.md`.** It is told to return the text instead [03 R34].

### Read limits
- Default **2,000 lines**, a 256 KiB cap and **25,000 tokens** (`CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS`) [03 R48].
- A whole-file read over the cap auto-paginates, with a banner giving the next offset. An explicit range over the cap is an error [03 R49].
- **`allow_large: true`** returns a text file (or range) over those caps in one call, bounded only by what still fits in context. The guidance reserves it for when the whole file is genuinely needed [03 R49a] [03#T14]. It's the escape hatch for "Edit needs a full read" on a big file, but every token lands in your context, so don't make it a habit (inferred).
- Images are downscaled to ≤2000×2000 and cost roughly one token per 28×28-pixel tile [03 R51]. Image sources over 128 MB are refused before decoding [03 R51a].
- PDFs: at most 20 pages per call, and `pages` is required above 10 [03 R52]. Optional caps on rendered pages per message and per turn exist (`CLAUDE_CODE_FILE_READ_MAX_PDF_PAGES_PER_MESSAGE`, `CLAUDE_CODE_FILE_READ_MAX_PDF_PAGES_PER_TURN`, the latter defaulting to 300 once a per-message cap is set). They apply only when a request-size guard is active, and how that guard switches on wasn't traced [03 R52a].
- `.xlsm`, `.parquet`, `.epub` and `.heic` are now refused as binary instead of coming back as garbled text [03 R50].
- Re-reading an unchanged file with the same range returns a short "unchanged" stub [03 R21]. After a successful Edit or Write the agent is told not to re-read the file to check it [03 R20].

## 3. Big outputs spill to files

The harness spills rather than truncates [03#T7]:
- **Shell output** is cut to its head at 30k chars by default (`BASH_MAX_OUTPUT_LENGTH`, up to 150k) with an "N lines truncated" marker [03 R26].
- **Any tool result over its budget** is saved to `<project-state>/<session>/tool-results/<tool_use_id>.txt|json`. The budget is 50k chars by default and 128k for Bash. The agent gets a `<persisted-output>` block holding the size, the path and a ~2 KB preview [03 R23–R24].
- **More than 200k chars across one batch:** the largest results are spilled first [03 R25].
- **Grep** returns 250 matches by default (`head_limit`, 0 = unlimited) and truncates lines at 500 columns. **Glob** returns ≤100 paths, newest first [03 R35–R36].
- **A crashed search is an error.** Since 2.1.301, if the search program dies before producing a result, Grep and Glob report that the search failed instead of returning an empty "no matches" [03 R36a] [03#T13]. An empty result now really means empty.

**What to do:**
- Let the agent page a spilled file with Grep or ranged Reads instead of re-running the command.
- Ask for quiet modes up front: `-q`, `--reporter=dot`, `| tail`. The preview is only the first ~2 KB, so a 40k-char log whose failure is at the bottom needs an extra read (inferred from [03 R24]).

## 4. Bash: a fresh shell every call

There is **no persistent shell process**. Each command runs in a new shell that sources a snapshot taken at session start. The snapshot holds your functions, aliases, shell options and PATH [03 R38] [03 §4.5].

| Persists between calls | Does not persist |
|---|---|
| working directory (validated; reset if it leaves allowed dirs) [03 R39] | `export FOO=…`, shell variables, `source venv/bin/activate` |
| functions/aliases/PATH from the session-start snapshot | anything you add to your rc files mid-session (inferred: snapshot taken once) |
| files on disk | background jobs started with `&` inside a call (inferred) |

**What to do:**
- **Chain the setup in the same call:** `source .venv/bin/activate && pytest -q`. Better, put it in a script (chapter 07).
- **For environment that must persist**, a SessionStart (or CwdChanged/FileChanged) hook can write exports to the file named by `CLAUDE_ENV_FILE`. Those exports carry into later shell calls [04 R38].
- **Subagents are told the cwd resets between calls** and to use absolute paths [06 R14]. Brief them with absolute paths too.
- **Compound `cd` + git forces a permission prompt.** This covers more than one `cd`, `cd` followed by git, and creating git-internal dirs then running git [04 R14]. Prefer running from the repo root, or `git -C <dir>` (inferred), to avoid needless prompts.
- **Deleting a path that is only known at run time needs a human.** That covers `rm -rf "$DIR"` with a possibly-empty variable, or a path taken from a command's output [Δ28] [04 R16]. Write literal paths in scripts the agent runs.
- **Commands with control characters are rejected** [03 R44].
- **`sed -i` is just a shell command now.** Through 2.1.308 an in-place `sed` edit was previewed as a diff and applied with a base-hash check; since 2.1.309 it runs as an ordinary command under the normal shell safety rules, and like any shell write it isn't tracked by the read ledger [03 R45]. If you want reviewable edits, ask for Edit rather than `sed -i` (inferred).
- **A full disk is diagnosed, not hidden.** When a command fails because the volume holding the harness's temp directory is out of space, over quota or out of inodes, the result says so, warns that the command may not have run or its output was lost, and suggests pointing `CLAUDE_CODE_TMPDIR` at another volume. The agent is told to ask you before deleting anything to free space [03 R41b] [03#T16]. If your home volume is tight, set `CLAUDE_CODE_TMPDIR` up front (inferred).
- The `description` field on Bash exists for *you*, the approver. It should state intent, not echo the command [03 R47].
- On native builds, `find`, `grep` and `rg` may be shadowed by bundled fast equivalents, and the Glob/Grep tools are dropped in favour of them [03 R37]. If an exotic GNU flag behaves oddly, that's why.

## 5. Timeouts, background work and waiting properly

**Timeouts.**
- Default 120 s; maximum 600 s (`BASH_DEFAULT_TIMEOUT_MS`, `BASH_MAX_TIMEOUT_MS`) [03 R40].
- When the **main agent's** command times out it is **moved to the background, not killed**. The result gives a task id and output file [03 R40].
- A subagent's command is killed on timeout instead [03 §4.5]. Tell subagents to background long builds explicitly.

**Background runs.**
- `run_in_background` streams output to a task file, and the agent is notified on completion [03 R41] [06 R43].
- **In interactive sessions the agent is told not to poll the output file or sleep while waiting.** It should read the file only when you ask, or when it needs an early signal such as a "ready" line or a port number [03 R41] [06 R43] [03#T15]. "Start the server in the background and tell me when it's listening" is the right shape (inferred).
- You can background a running command with a keystroke [03 R41].
- Background shells live for 10 minutes by default [06 R43].
- **On exit, background commands get 1.5 s.** Anything still running 1.5 s after the stop request is force-killed [03 R41a] [06 R43a]. Don't rely on a background process to outlive the session; use a real service manager (inferred).
- In remote sessions with a background deadline, a `run_in_background` command keeps running after the reply until it finishes or times out, but processes detached with `nohup` or `&` are stopped a few minutes after the reply [03 R41a]. Use `run_in_background`, not `&`.
- After you press Stop, plugin-originated commands that would otherwise move to the background end instead [06 R43b].
- As of this build, checking on background work doesn't block: a status check replaced the old blocking wait [Δ39].

**Never sleep-poll.**
- A foreground command starting with `sleep N` where N ≥ 25 is **rejected**, with a pointer to background execution or Monitor. Chaining shorter sleeps is explicitly forbidden [03 R42].
- **Monitor** turns each stdout line (or websocket frame) of a command into a notification [06 R46]:
  - timeout 5 min by default, 1 h max, re-armable;
  - lines batched every 200 ms;
  - rate-limited by a token bucket, and **killed after 30 s of suppressed output** [06 §4.6].
- Point Monitor at a *narrow* source, e.g. `tail -f log | grep --line-buffered ERROR`, not the raw firehose. No output does not mean success [03 R63].

**Slow MCP and web calls detach themselves.**
- MCP calls running past 120 s become background tasks that notify on completion [06 R44] [07 R21].
- WebFetch and WebSearch may be detached when you send a new message, so you're never stuck waiting on them [Δ38] [03 §2.2].

**All of these end in the same notification queue** [06 R43–R48]. You can keep chatting while they run. Background results go to the agent that started the work [Δ48].

## 6. Dev servers and the browser pane (desktop)

- **Declare your dev servers in `.claude/launch.json`.** The desktop app starts them with a `PORT` environment variable [00 R8] [00 §5]. Make your server honour `$PORT` and you get parallel sessions on non-colliding ports for free (inferred).
- **The browser pane** (the server is now called "Claude Browser"; "Claude Preview" is the old name) is an embedded browser automated through DevTools: accessibility-tree reads, input events, script evaluation, viewport emulation [00 R8] [00 R8f]. Its tools mirror the browser-extension set (`navigate`, `computer`, `find`, `form_input`, `read_page`, `get_page_text`, tabs, console and network reads, `browser_batch`), plus `preview_start`/`preview_stop`/`preview_list`/`preview_logs` for dev servers [00 R8f].
  - **It isn't only for localhost any more.** It can open docs, staging or deployed sites without a dev server, unless your organisation blocks browser tools. It's a staged rollout, live in the reference build [00 R8a].
  - **Storage is per workspace or session, not per tab**, and **ephemeral by default**: sign-ins vanish when the session ends. A Settings option switches to a shared, persisted mode so logins survive, and the app offers it when a login is lost [00 R8b]. Shared mode trades isolation for convenience [00 §6].
  - **Origin approvals are graded.** New origins need approval. Private-network origins (a router, an intranet page) need one approval to be *read* and a separate one to be *trusted* for interaction [00 R8c] [00#T10].
  - **HTML files the agent edits open in the pane automatically** (an auto-open setting, on by default). The pane can also show published artifact pages and local static HTML [00 R8d].
- **`$BROWSER` is conditional now.** The bridge is under a staged rollout and is skipped when you already have `$BROWSER` set or policy disables deep links; a live 3.1623.0 session had neither variable set [00 R4]. When it is on, the shim sends **loopback URLs on ports the session owns** to the pane. Anything it declines, or doesn't hear back about within 3 s, opens in your normal OS browser, so URLs are never silently dropped [00 R7]. `open http://localhost:3000` from a test script lands in the pane when the bridge is active; other hosts go to your browser.
- **Prefer real tools over pixels.** The guidance ranks dedicated MCP tools and CLIs above browser DOM tools, and browser DOM tools above clicking on screenshots [09#T13]. Pane screenshots have a bigger budget than computer use: up to 2,576 px on the long edge and about 4,784 tokens each, against ~1,568 for computer use [00 R8e] [09 §4.1]. Prefer `read_page`/`get_page_text` when text will do (inferred). If your app has a CLI or an API for the thing you're checking, document it (chapter 07).

## 7. ToolSearch, deferred tools and MCP

**Deferred tools.**
- MCP tools, and several rarely-used built-ins, are **deferred**: announced by name only, with the schema loaded on demand through ToolSearch [03 R54–R55].
- ToolSearch supports exact `select:A,B` (up to 64 names), keyword search and `+required` terms [03 R56] [03 §4.7].
- **Calling a deferred tool without loading it** gives a validation error telling the agent to load the schema first [03 R4]. One wasted round trip, not a failure.

**Why many MCP servers are fine.**
- Deferred schemas don't sit in the prompt [03 §6].
- Server connection is non-blocking by default; startup doesn't wait on slow servers when tool search is available [07 R19] [Δ50].
- A server whose tool has a schema the API rejects loses only that tool [07 R18].
- **A bad schema no longer poisons the conversation.** If a request fails with a 400 that names one MCP tool's input schema, that tool is sent with a bare schema for the rest of the conversation and the request is retried (at most 8 tools per conversation). The model can still call it but can't see its parameters, and you're told to fix the server and start a new conversation [01 R25a] [01#T13]. Before 2.1.300, every later turn failed with the same 400. When you see that notice, fix the schema; don't keep working around it (inferred).
- Reloading a tool through ToolSearch no longer changes the cached prefix [01 R45a].
- What does cost you: servers marked to always load, which go in the prefix and connect blocking [07 §4.4], and **MCP instructions**, which are re-injected after compaction [05 §4.5].

**MCP limits to know.**
- Output is capped at **25,000 tokens** (`MAX_MCP_OUTPUT_TOKENS`), with a footer telling the agent to paginate or filter [07 R23] [07 §4.5]. `ENABLE_MCP_LARGE_OUTPUT_FILES` spills large outputs to files instead.
- Tool descriptions, and server instructions sent up front, are capped at **4,096 chars** by default (it was 2,048) via `CLAUDE_CODE_MAX_MCP_DESCRIPTION_LENGTH`. Tools loaded later through tool search get **16,384** [07 R18]. (Earlier revisions of this guide tied 16,384 to a "first-party path"; that was wrong.) Anthropic's own first-party servers aren't cut at all, which is a separate exemption [07 R18]. If you write an MCP server, put the key "when to use" text in the first couple of sentences (inferred).
- A server tool can end the agent's turn through result metadata. The blockable form still runs your Stop hooks, which can keep the turn going [07 R18a] [01 R7a].
- Idle timeout is 30 min for stdio servers and 5 min for remote ones. An interrupted call reports **"outcome unknown, verify before retrying"** [07 R21–R22]. Treat it that way yourself.
- **Mark idempotent tools.** When an HTTP MCP session expires or its connection drops mid-call, the client recovers the session and retries once, but if the call may already have reached the server it retries only read-only tools or tools that declare `annotations.idempotentHint: true`. Anything else fails as "may have run" (since 2.1.307; this fixed calls being sent twice) [07 R22a] [07#T18]. If you write an MCP server, set `idempotentHint` on every tool that's safe to repeat, and leave it off tools with side effects.

## 8. Networks, gateways and unattended runs

- **Request bodies are gzip-compressed by default** on the first-party API (bodies of 4,096 chars or more). Compression is skipped behind an HTTP proxy, a unix socket, mTLS or a custom CA, and it switches itself off for the process if the server rejects a compressed body. `CLAUDE_CODE_GZIP_REQUEST_BODIES=0` disables it, `=1` forces it, and `CLAUDE_CODE_GZIP_REQUEST_BODY_LEVEL` (1–9) sets the level [01 R58a]. If a corporate middlebox mangles requests, try `=0` first (inferred).
- **Idle stream timeouts.** First-party traffic aborts a silent byte stream after 180 s. Behind a custom `ANTHROPIC_BASE_URL` or a third-party provider the limit is at least 300 s, since 2.1.299. `CLAUDE_BYTE_STREAM_IDLE_TIMEOUT_MS` overrides both, clamped to 10 s – 30 min [01 R13]. Raise it for a slow gateway rather than disabling the watchdog (inferred). The separate first-byte timeout (`CLAUDE_STREAM_FIRST_BYTE_TIMEOUT_MS`, 10 s – 30 min) now applies on every transport, including sessions routed through the Claude apps gateway, where it used to be ignored [01 R13].
- **Gateways that refuse tool search.** If the endpoint or a gateway refuses the tool-search capability (an HTTP 400 or 422 from whatever sits behind your `ANTHROPIC_BASE_URL`), tool search is latched off for the rest of the process and the request is retried without it, instead of every request failing as before 2.1.305. Once a conversation has run without ToolSearch it stays off until compaction or `/clear`; `ENABLE_TOOL_SEARCH=true` overrides that [01 R25] [01#T18]. If MCP-heavy sessions suddenly cost more prompt space behind a gateway, this is the likely cause (inferred).
- **Unattended retry mode and usage limits.** In persistent retry mode (`CLAUDE_CODE_RETRY_WATCHDOG`), `CLAUDE_CODE_RETRY_WATCHDOG_MAX_USAGE_LIMIT_WAIT_MS` caps the total time spent sleeping on hard usage limits; unset means unlimited. If the reset is further away than what's left of the budget, the request fails at once, unless overage is allowed, in which case it waits a short while and retries [01 R18a] [01#T14]. `CLAUDE_CODE_RETRY_WATCHDOG_MAX_WAIT_MS` bounds the total wait overall, and every single wait is capped at 6 h [01 R18]. Set both for overnight jobs so a usage limit can't park a run for a day (inferred).
- **Wake early when a usage limit lifts.** `CLAUDE_CODE_RETRY_WATCHDOG_USAGE_LIMIT_RECHECK_MS` (1 min – 3 h; unset = off) makes a long usage-limit sleep send a small probe on a backed-off schedule and resume as soon as the limit is lifted, rather than sleeping to the advertised reset. Ambiguous answers count as "still limited", and probes are sent only for first-party traffic with a subscriber login [01 R18b] [01#T17]. Time slept still counts against the usage-limit budget above.

## Gotchas

- **"File has not been read" after a compaction** is normal. The ledger was cleared [05 R21].
- **A ranged Read doesn't count as a read for editing** [03 §4.2]. The agent may need a full Read of a file before editing it, which is painful for huge files (see chapter 07).
- **`export` in one Bash call is gone in the next** [03 R39]. Use one chained command, a script, or `CLAUDE_ENV_FILE`.
- **Timeouts behave differently for subagents:** the main agent's command goes to the background, a subagent's is killed [03 §4.5].
- **Monitor kills noisy sources** after 30 s of rate-limited output [06 §4.6].
- **`sleep 30 && check` is rejected outright** [03 R42], and so are chained shorter sleeps.
- **Trailing whitespace in `new_string` disappears** outside Markdown files [03 R28].
- **Shell edits aren't checkpointed** [05 R47]. Since 2.1.309 `sed -i` is no longer previewed as a diff either; it's an ordinary shell write [03 R45], and rewind won't undo it.
- **Desktop PR work: never ask the agent to poll CI.** The host polls, and the agent is told not to schedule or poll CI itself [08 §3.1].
- **Legacy-encoded files can't be edited** [03 R33]. Convert them first.
- **Background processes die 1.5 s after the session exits** [03 R41a].
- **Browser-pane logins don't persist by default** [00 R8b]. Switch the pane's storage to shared if you're tired of signing in.
- **`$BROWSER` may not be set at all** in a desktop session [00 R4]. Don't build a workflow that assumes `open http://localhost:…` always lands in the pane.
