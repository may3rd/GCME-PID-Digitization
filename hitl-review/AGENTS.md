# HITL-Review: agent guide

HITL-Review is the human-in-the-loop gate after P&ID digitization, for a small team on one office server.

1. **Review.** Reviewers open the digitized results over the 600 dpi drawing and work through the HOLD list. For each hold they accept, infer, reject or defer; they can also edit fields, flag new holds, comment, and assign holds.
2. **Track.** A dashboard and an activity log show progress.
3. **Write back.** A lead writes the decisions back to `model/`, `deliver/` and the DEXPI XML, checks QA, and can roll back.
4. **Test packages.** Test packages are built from pipe sections, exported as lists, and printed as A3 reports with a marked-up drawing.

The stack has no build step and no npm:
- **Server:** stdlib Python.
- **Client:** native ES modules plus CSS.
- **Optional dependencies:** PyMuPDF is needed only to render PDFs. Write-back runs the job's own scripts, which need `lxml` and `openpyxl`.

## Run

```bash
python -X utf8 hitl-review/serve.py [jobs_root] [port]      # or double-click HITL-Review.bat in the plugin root
```

- **First start.** It writes `hitl-review/config.json` with defaults. With no users yet, opening the page **on the server PC** offers to create the first admin.
- **Adding users from the CLI:** `python -X utf8 hitl-review/server/app.py adduser <user> <reviewer|lead|admin> [display name]`. It prompts for the password, or reads `HITL_PASSWORD`.
- **Office mode.** Set `"host": "0.0.0.0"` in `config.json`. The server's own host names and IPs are allowed automatically; list others in `allowed_hosts`.
- **HTTPS.** Set `tls_cert` and `tls_key`; cookies then get `Secure`.
- **Data folder.** `HITL_DATA=<folder>` moves `config.json`, `users.json` and `recent.json` elsewhere. The self-check and tests use this.
- **Roles.** Each role includes the one before it:
  - `reviewer`: decide, edit, flag, comment, assign, packages
  - `lead`: verify, write-back, rollback
  - `admin`: users, load folders, render PDFs

## Layout

```
hitl-review/
  serve.py              shim -> server/app.py (keeps old shortcuts working)
  selfcheck.py          end-to-end check on temp copies (see "Checking a change")
  server/
    app.py              HTTP server: static web/, JSON API, /files/ images, SSE hub, presence, background tasks
    jobs.py             job discovery + read side: job_data() payload, summary(), diff(), qa(), pdfs()
    auth.py             users.json (scrypt), in-memory sessions (HttpOnly SameSite=Strict cookie), roles, login rate limit
    events.py           per-job append-only log review/events.jsonl, fold(), conflict keys, state.json cache
    apply.py            write-back + rollback (also a CLI)
    render_pages.py     PDF -> pages/tiles (600 dpi), pages/tiles300 (300 dpi), preview
    ai/                 AI digitization engine: providers, tools, agent loop, prompts, runs (see "AI runs")
  web/
    index.html  js/boot.js (theme/lang before paint)  css/{tokens,base,components,views,print}.css
    i18n/{en,th}.json
    js/main.js          shell: sign-in, app bar, hash router, shared workspace, palette, help, conflict dialog
    js/store.js         app state: confirmed + pending events, fold (mirror of events.py), emit, undo/redo, SSE, presence
    js/viewer.js        drawing: tiles by zoom level, SVG overlay, fly-to, inertia, pinch, minimap, hover card, composite()
    js/lib/rules.js     decision rules (objState, finalRow, gate), result sheets, test package contents
    js/lib/export.js    CSV, stored ZIP, XLSX (no libraries)
    js/ui/              toast, modal (dialog/ask/confirm), palette, shortcuts, virtual list
    js/views/           jobs, review, dashboard, results, packages, report, writeback, admin
```

## What counts as a job

A folder is a job when it, or its `deliver/` subfolder, contains `*connectivity_model.json`. Jobs come from the folders under each `jobs_roots` entry, plus folders an admin loads by path (kept in `recent.json`).

- **Full job** (`model/model.json` present): reviewable and writable. There are two write-back modes:
  - *single*: `model/holds.csv` + `dexpi/tools/export_*.py` + `model/build.py`. This mode is proven.
  - *multi*: holds inside `model.json["holds"]`. It runs the plugin's `skills/dexpi/tools/sheet_export.py`, then `model/build.py` or `build.py` if one exists. This mode is **untested on a full multi-sheet job**.
- **Flat delivered-results folder** (e.g. `0002_0003/`): review and export only.

`job_data()` reads the pre-review results: `review/baseline/deliver/` after a write-back, else `deliver/`. Hold numbers (`H001…`, by `hold_list.csv` row) and decisions therefore stay stable. The table below says where each part of the payload comes from.

| Need | From |
|---|---|
| Lists | every `*_list.csv` except `hold_list.csv`; nodes not in any list become "Other items"; signal edges become "Signals" |
| Holds | `hold_list.csv` rows; ref column `ref` or `id`; location from `x_px`/`y_px`, then the shape centre, then `location`; `<id>/<port>` refs map to the object |
| Geometry | `outline_px`, `bbox_px`, `path_native_px`, `path_px`, all in sheet px at 600 dpi |
| Sheets | `nodes[].sheet`, with tiles from `pages/tiles/<sheet>_r<R>c<C>_<x0>_<y0>.png`. Optional `pages/tiles300/` (x0/y0 still in 600 dpi px). Preview from `pages/<sheet>_*preview*.png`. Falls back to one `*<sheet>*600dpi*.png`. |
| Off-page links | offpage nodes on different sheets that refer to each other's sheet or carry the same line number |

## API (all JSON; POST needs `Content-Type: application/json`)

The server refuses any request whose `Host` is not allowed and any POST whose `Origin` is foreign. `/files/` needs a session.

| Route | Who | Does |
|---|---|---|
| `GET /api/me`, `POST /api/login`, `/logout`, `/setup`, `/me/password` | any | session (setup: first admin, local client only) |
| `GET /api/jobs` | reviewer | job cards (summary + progress) |
| `POST /api/open {path}`, `/jobs/forget {name}` | admin | add / remove folders by path |
| `GET/POST /api/admin/users` | admin | list, add / edit / delete users |
| `GET /api/job/<n>` | reviewer | payload + `events` + `seq` + `presence` + `busy` + `written` |
| `GET /api/job/<n>/events?since=` | reviewer | catch-up after a reconnect |
| `POST /api/job/<n>/events {events, force}` | reviewer (verify: lead) | append; **409** `{conflicts}` if someone else wrote the same key after your `base`; **423** while write-back runs |
| `POST /api/job/<n>/presence {target}` | reviewer | who is on which hold (60 s TTL) |
| `GET /api/job/<n>/stream` | reviewer | SSE: `event`, `presence`, `busy`, `wb.step`, `wb.line`, `wb.done`, `render.line`, `render.done` |
| `GET /api/job/<n>/diff`, `/qa` | reviewer | baseline vs current lists; DEXPI report tables |
| `POST /api/job/<n>/apply`, `/rollback` | lead | write-back in a background thread (progress on SSE); rollback |
| `GET /api/job/<n>/pdfs`, `POST /render {sheets}` | admin | PDFs inside the job; render pages |

## Event log (`<job>/review/events.jsonl`)

Each line is `{seq, at (UTC), by (user), name (display), type, target, data}`. The types are:

| Type | Notes |
|---|---|
| `decide` | `data`: `{d, note}` |
| `clear` | reopens a hold |
| `edit` | `data`: `{col, value}` or `{col, reset}` |
| `flag`, `unflag` | reviewer-raised holds |
| `comment` | no conflict check |
| `assign` | `data`: `{to}` |
| `verify`, `unverify` | lead only |
| `package.save` | `data`: `{name, lines, status, color, owner}` |
| `package.delete` | |
| `check`, `uncheck` | object id target, `data` `{}`; conflict key `k:<id>`. An `edit` on the object clears its check (inside `fold()`) |
| `markup.save`, `markup.delete` | reviewer markup on the drawing. `data`: `{kind: cloud\|arrow\|text, sheet, pts: [[x,y],[x,y]] (sheet px), text (≤ 500, required for text), ref, hold}`; conflict key `m:<id>`. The server validates `markup.save` (400 on bad data) |
| `writeback`, `rollback`, `gate.approve`, `import`, `rebase` | system events; the client cannot post them |

- **Conflict keys.** `key()` in `events.py` and in `store.js` are the same, as are the two `fold()`s. Change them together; `selfcheck.py` compares the two folds.
- **Checked marks.** Review metadata only: shown on the drawing, inspector, dashboard coverage and Results (`review_checked` column); never written back to `model/`. Keys: `M` marks / unmarks the selected object; the queue has a `Holds | Objects` switch. An object counts as covered when checked or all its holds are decided.
- **Markups.** Clouds, arrows and notes in sheet px (toolbar buttons on the drawing; `Esc` cancels, `Delete` removes the selected markup). Attached to the selected object / hold. Shown on the drawing (layer in the legend), in the inspector, in the package report drawing and in Results (`Markups` sheet); never written back to `model/`. `mkPath()` in `viewer.js` is the one geometry for screen and print.
- **Re-run carry-over (`rebase`).** Hold ids (`H001…`) follow row order, so a re-run with a different `hold_list.csv` would move every decision to the wrong hold. Each hold therefore carries a stable fingerprint `fp` (`jobs.fingerprint`: sha1 of ref + category + reason, lower-cased, without a leading `[HITL ..]`, with `(x,y)` pixel pairs and spacing normalised). On `GET /api/job/<n>` and before `apply`, `app.reconcile()` (under the job's `L.lock`, an RLock; skipped while a task is busy):
  1. `jobs.retire_baseline`: a `review/baseline/` whose `model/model.json` has no `hitl_review` block (regenerated outside the app) and whose `deliver/` differs from `baseline/deliver/` is renamed to `review/baseline-stale-<UTC>/` (`writeback.json` becomes `writeback.json.stale`). Nothing is deleted; after a rollback (deliver equals baseline) or a write-back (`hitl_review` present) nothing moves.
  2. `jobs.reconcile` compares the current list with the last snapshot (`data.holds` of the latest `rebase` event, else `review/holds.json`, written on the first open). Same list: nothing. First open of a job with a log but no snapshot only writes `review/holds.json`.
  3. Otherwise one `rebase` event is appended: `data` = `{map: {old: new} (non-identity), gone: [{id, ref, category, reason, d, note, comments}], added: [new ids], carried, holds: [[id, fp, ref, category, reason<=160]] (new snapshot), baseline}`. `fold()` re-maps `holds`, `assign`, `verified`, `comments` and markup `hold` (cleared when gone). Conflict key none.
  `jobs.match`: pass 1 same `fp` (n-th duplicate to n-th); pass 2 leftovers with the same ref + category, exactly one on each side ("reworded"). The UI shows a banner (counts, Show new, Details with the gone holds) and a `New` queue filter.
  Clients send `seen: <last seq>` with events; the server answers 409 `{rebase: true}` when `seen` is older than the last rebase (old clients without `seen` are not checked). SSE `rebase` makes other clients reload the job.
  **Cannot be matched** (gone + new; old decision stays in the event and the log): holds whose ref or category changed, holds reworded where the object has several leftover holds of that category. Edits, checks and object comments are keyed by object id: they carry over only if the id survives (Details counts the orphans; write-back reports `edits_not_in_model`). Reviewer flags `R…` are untouched. Package line ids that vanish drop out silently. Markups keep their sheet coordinates. A re-run from before this feature cannot be detected for a job that already has a log but no snapshot. Job cards on the home page use the old mapping until the job is opened.
- **Cached fold.** `review/state.json` is the cached fold with the shape `{holds, edits, newHolds, packages, comments, assign, verified, checked, markups, reviewer}`; `checked` is `{<objectId>: {by, at}}`; `markups` is a list of `{id, kind, sheet, pts, text, ref, hold, by, at}`. `apply.py` reads it.
- **Files.** `review/holds.json` (hold-list snapshot), `review/baseline-stale-*/` (retired baselines).
- **Migration.** A `state.json` without a log (from the old single-user app) is imported once as `by: "import"` events.
- **Undo.** Undo sends the inverse event computed from the state before the action.

## AI runs (`server/ai/`, in progress: see `PLAN-ai-digitization.md`)

The server can run the plugin's digitization workflow itself. Built so far: the engine, the run API and the screens (plan phases 1 to 3). Not built yet: update-from-review, server-folder scan, and the OpenAI / Gemini / OpenAI-compatible-URL adapters.

- `providers.py`: `chat(cfg, system, messages, tools)` over urllib. Messages use the Anthropic block shape for every provider. Two real adapters: Anthropic (API version `2026-10-21`, adaptive thinking, `output_config.effort` from the thinking mode, top-level `cache_control`) and OpenRouter (chat-completions shape: tool results become `tool` messages, an image from a tool follows as a user image, `reasoning.effort` from the thinking mode, each assistant turn replayed unchanged through an `openai_message` block so `reasoning_details` stay with their tool calls; only the system prompt is marked for caching). Changing provider clears the stored key. `mock` is a scripted provider, enabled only when `HITL_AI_MOCK=<script.json>` is set (self-check).
- `tools.py`: `list_dir`, `read_text`, `write_text`, `view_image` (crop + scale with PyMuPDF), `run_python`, `copy_template`, `set_phase`, `delegate`. Every path is resolved inside the job folder; `plugin:/` is the plugin folder, read-only; `input/` and `review/` cannot be written. **`run_python` is not a sandbox**: a script runs with the server's rights.
- `agent.py`: the loop. The lead can `delegate` to sub-agents (own conversation, shared job folder, shared turn / token counters). History is append-only (do not trim it: current Claude models tie thinking blocks to an unedited conversation). Stops: `cancelled`, `limit` (turns, tokens, context), `refused`.
- `prompts.py`: system prompt = runtime notes + `pid-digitization/agents/<role>.md` + the skills' `SKILL.md`. Plugin folder: `plugin_dir` in `config.json` (default `../pid-digitization`).
- `runs.py`: one run per job in a background thread; `<job>/ai/runs/<id>/run.json` + `log.jsonl`. The job is `busy: "ai"` while it runs (event posts get 423). A run still marked running after a restart is listed as `interrupted`.
- `claudecode.py`: the **Claude Code harness** (provider `claude_code`). Instead of the in-app loop, the run starts the `claude` CLI on the server PC in the job folder (`-p … --output-format stream-json`), with the plugin loaded by `--plugin-dir`, so Claude Code's own tools, sub-agents (Task) and skills run the plugin as written. The lead's role text and runtime notes go in `--append-system-prompt`. The stream is mapped onto the run log (`say`, `tool`, `result`, `usage` deduped per API message id, cache reads counted; phase = active sub-agent). Limits: turns and tokens are enforced by killing the process; an optional dollar budget goes to `--max-budget-usd`; cost lands in `usage.usd`. Cancel, a limit, or server exit kills the whole process group (`taskkill /T` on Windows); a run left `running` by a restart has its recorded `pid` stopped if it is still a claude process (POSIX only).
  - **Auth.** The key is optional. With a key: `--bare` and `ANTHROPIC_API_KEY` in the child env only (no CLAUDE.md, hooks, plugins, memory or keychain). Without: the Claude Code login on the server PC pays for every lead's runs; `--setting-sources ""` keeps the server user's settings, hooks and enabled plugins out. Always `--strict-mcp-config` (no MCP) and `--no-session-persistence`. An inherited `ANTHROPIC_API_KEY` is never passed on.
  - **Permissions** (`--settings`, mode `dontAsk`): Read, Glob, Grep, Write, Edit, Bash, Task/Agent, Skill, TodoWrite allowed; Write/Edit denied on `review/`, `input/` and the plugin folder; WebFetch/WebSearch denied. **Bash is not sandboxed** (the plugin's scripts need it): same trust level as `run_python`.
  - **Test** for this provider runs `claude --version` only (no model call). `HITL_CLAUDE_BIN` points at another binary; the self-check uses `fake_claude.py`, which replays a stream-json run.
- **API key.** Per user, in server memory only (`AI` in `app.py`, keyed by session token; dropped at sign-out). Never in `users.json`, run records, logs or API replies; log text is scrubbed of it. A run keeps its own copy until it ends.

| Route | Who | Does |
|---|---|---|
| `GET/POST /api/ai/settings` | lead | provider, model, thinking, `hasKey`; POST may carry `key` (`""` clears) |
| `GET /api/ai/models`, `POST /api/ai/test` | lead | the provider's model list; a one-line test call |
| `POST /api/ai/new {name}`, `POST /api/ai/new/<name>/file?name=` (octet-stream) | lead | make an empty job folder (`input/`, `ai/`) in the first jobs root; upload a drawing (PDF/PNG/JPG/TIFF, ≤ 300 MB) into its `input/` |
| `POST /api/job/<n>/ai/start {limits: {max_turns, max_tokens}}` | lead | start a digitization run on a job or a pending job; input PDFs are rendered to `pages/` first (sheet ids `01`, `02` … per page) |
| `GET /api/job/<n>/ai/runs`, `/ai/runs/<id>?tail=`, `POST /api/job/<n>/ai/cancel` | lead | run list, detail with log tail, cancel |

- **Pending jobs.** A folder with `ai/` and `input/` but no results yet (`jobs.pending()`). `GET /api/jobs` lists it with `pending: true`, and every card carries `ai` (latest run: id, status, phase). `job_dir()` resolves pending names, so the run and stream routes work; the review payload does not.
- **Screens** (`web/js/views/ai.js`): AI settings dialog (user menu), New digitization dialog (jobs page), run page `#/run/<job>` with the live log. Lead and admin only.

SSE adds `ai.phase`, `ai.line`, `ai.usage`, `ai.done`. The self-check runs the engine and the routes with the scripted provider; **no real provider call has been made yet**.

## Decision semantics (client `rules.js` = server `apply.py`)

| Decision | App | Write-back |
|---|---|---|
| accept | hold closed | hold row removed |
| infer | hold closed, value stored as an edit | row removed; an inferred `line_no` gets basis `INFERRED (HITL <by> <date>: <note>)` |
| reject (comment required) | object REJECTED, Rework list | row kept with prefix `[HITL REJECTED …]`, object forced HOLD |
| defer (comment required) | still open (amber) | row kept with prefix `[HITL DEFERRED …]` |
| flag | new open hold | new hold row, object forced HOLD |

- **Object status.** An object goes HOLD → OK only when none of its holds remain.
- **Unnumbered lines.** A line accepted with `line_no = HOLD` gets an empty number and the basis "not drawn (confirmed in HITL review)".
- **Gate.** The gate is **open** while any hold is open, **passed with holds** when only deferred holds remain, and **passed** when none remain. Exports are named `_DRAFT` or `_FINAL` to match.
- **Read-only columns:** `NOEDIT` in `rules.js` and `DERIVED` in `apply.py`. An item's `line_no` comes from its line.

## Write-back and rollback (`server/apply.py`)

1. **Baseline.** The first run copies `deliver/`, `model/` and `dexpi/` (no `tools/`, no PNGs) to `review/baseline/`. Every run then starts from that baseline.
2. **Hold check.** The run refuses if the model's holds and `hold_list.csv` list different refs.
3. **Model files.** It writes `model/model.json` (with a `hitl_review` audit block), `holds.csv` and `edges.csv`.
4. **Job scripts.** It runs the job's scripts and streams their output to the app.
5. **Final checks.**
   - The XSD result is read from `dexpi/export_report*.md`.
   - `deliver/hold_list.csv` must have exactly the remaining hold count.
   - The result goes to `review/writeback.json` and to a `writeback` event.
6. **Rollback.** Rollback copies the baseline back. It is byte-exact; the self-check verifies this with md5.

`symbols/`, `lines/`, overlays and `check/` are never touched or regenerated.

## UI conventions

- **Design tokens.** Spacing, type, colour, radius and motion come only from `css/tokens.css`:
  - spacing: 4 px base
  - type scale: 12–32 px
  - Thai line height: 1.7
  - motion: 120 / 200 / 320 ms
- **Themes and motion.** Light and dark themes; motion turns off under `prefers-reduced-motion` or the user menu toggle.
- **No inline scripts or handlers.** The CSP is `script-src 'self'`. Use `delegate(root, {act: fn})` with `data-act` / `data-arg`.
- **Strings.** Every UI string goes through `t('key')`, defined in **both** `en.json` and `th.json`. Tags, line numbers, units and data values are never translated. Export column values stay English (`LBL` in `rules.js`).
- **Workspace views.** Views that use the drawing (`review`, `packages`) set `workspace: true`. They share one `Viewer`, and `main.js` swaps fresh `#rail` / `#insp` nodes on every mount.
- **Coordinates.** Everything is in sheet px at 600 dpi. Only the viewer scales.

## Checking a change

```bash
python -X utf8 hitl-review/selfcheck.py            # temp copies of every job next to hitl-review/; ~1 min
python hitl-review/uicheck.py                       # i18n parity, t() keys defined, no inline handlers, JS parses; exit 0/1
```

The self-check covers:
- auth, roles and the Host guard
- payload sanity (every hold located, shapes on every sheet)
- events, SSE, 409 conflicts and presence
- fold parity (needs Node), also over a synthetic event list (`SYNTH`) that every new event type extends
- checked marks (edit clears a check)
- markups (server validation, delete)
- re-run carry-over: `fingerprint` / `match` unit checks, rebase on a mutated hold list (temp copies only), no second rebase, stale `seen` gets 409, stale baseline retired
- write-back: ok, XSD valid, hold count
- byte-exact rollback

For UI changes, also run the server with `HITL_DATA` pointing at a scratch folder whose `config.json` lists scratch copies of the jobs. Then check in a browser:
- markup: draw a cloud, arrow and note with a hold selected; `Delete`, `Ctrl+Z`; legend toggle; package report drawing
- keyboard review: `J`, `A`, `M`, `Ctrl+Z`; hold `H` to peek at the drawing without overlays, `O` toggles them
- bulk defer
- sheet switch
- TH/EN and dark mode
- package report print preview

**Never run write-back against the real job folders while testing.**

## Known limits

- Multi-sheet write-back (`sheet_export.py` route) has not been run on a full multi-sheet job.
- Hold decisions are keyed by `hold_list.csv` row number and re-mapped by fingerprint when the list changes (see `rebase`). A re-run that happened before the snapshot existed (log without `review/holds.json`) cannot be detected: start a new review (move `review/` away). Holds whose ref, category or wording changed are treated as gone + new.
- Sessions live in memory: restarting the server signs everyone out.
- On conflicting field edits within one key, the user chooses "keep theirs" or "use mine". There is no field-level merge.
- Fonts are the system stack (Segoe UI / Leelawadee UI). Vendor IBM Plex Sans + Plex Sans Thai into `web/fonts` if every PC must look identical.
