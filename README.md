<div align="center">
  <picture>
    <img src="gcme-pid-digitization/web/icons/app.svg" alt="GCME PID Digitization" width="96">
  </picture>

  <h1>GCME PID Digitization</h1>

  <p>
    <strong>The human-in-the-loop gate after P&amp;ID digitization: reviewers clear the HOLD
    list over the drawing, a lead writes the decisions back, and every step is recorded.</strong>
  </p>

  <p>
    <img alt="Python" src="https://img.shields.io/badge/Python-3%20stdlib-3776AB">
    <img alt="JavaScript" src="https://img.shields.io/badge/JavaScript-ES%20modules-F7DF1E">
    <img alt="Build" src="https://img.shields.io/badge/build-none-brightgreen">
    <img alt="Languages" src="https://img.shields.io/badge/UI-EN%20%2F%20TH-blue">
  </p>
</div>

---

## Why GCME PID Digitization?

Digitization produces a model, a drawing and a list of doubtful items that a person has to
settle before anything is issued. **GCME PID Digitization** is that settlement step, built for a small
team on one office server:

- reviewers work the HOLD list over the 600 dpi drawing — accept, infer, reject or defer each
  hold, and edit fields, flag new holds, comment, assign and check objects along the way;
- a dashboard and an activity log show what is left and who did what;
- a lead verifies the gate, writes the decisions back to `model/`, `deliver/` and the DEXPI
  XML, runs QA, and can roll back byte-for-byte;
- test packages are built from pipe sections, exported as lists and printed as A3 reports.

The app is **server-authoritative**: every decision is an append-only event in the job's own
`review/events.jsonl`, folded the same way on the server and in the browser. Nothing lives only
in browser state, so two reviewers can work the same job live without overwriting each other.

## Highlights

- **Review over the drawing** — tiled 600/300 dpi sheets, pan/zoom, minimap, fly-to, markups
  (clouds, arrows, notes), symbol and line-path editing, off-page connectors followed across
  sheets, and a focus mode for one hold at a time.
- **A queue built for the sheet** — holds ordered across the drawing, category filters,
  sweep order, bulk defer/assign, presence ("Rita is on H004"), live cursors and SSE updates.
- **Decisions that survive a re-run** — holds carry a stable fingerprint, so a regenerated
  `hold_list.csv` re-maps decisions to the right holds instead of silently moving them.
- **Auditable write-back** — baseline copy, hold-count checks, XSD validation, a
  `hitl_review` audit block in `model.json`, and a byte-exact rollback.
- **AI digitization runs** — the server can run the bundled P&ID digitization skill itself
  (Anthropic / OpenRouter, keys kept in memory only) and land the result as a reviewable job.
- **No build step, no npm** — stdlib Python server plus native ES modules and CSS, served as
  plain files. Light/dark themes and English/Thai throughout.
- **Self-hosted on one PC** — run it on an office server and open it from the team's browsers;
  sessions, roles and the Host guard are built in.

## Views

One server, one port. Everything is served by `gcme-pid-digitization/server/app.py` on
`http://localhost:8765` (default).

| View                                                   | What it does                                                  |
| ------------------------------------------------------ | ------------------------------------------------------------- |
| [`web/js/views/jobs.js`](gcme-pid-digitization/web/js/views/jobs.js)         | Job cards, progress, search a tag anywhere, team pulse      |
| [`web/js/views/review.js`](gcme-pid-digitization/web/js/views/review.js)     | The HOLD queue over the drawing: decide, edit, flag, markup |
| [`web/js/views/dashboard.js`](gcme-pid-digitization/web/js/views/dashboard.js) | Burndown, holds-on-drawing map, replay of decisions       |
| [`web/js/views/results.js`](gcme-pid-digitization/web/js/views/results.js)   | Result sheets and exports (CSV / XLSX / ZIP)                |
| [`web/js/views/packages.js`](gcme-pid-digitization/web/js/views/packages.js) | Test packages from pipe sections                            |
| [`web/js/views/report.js`](gcme-pid-digitization/web/js/views/report.js)     | A3 package report with the marked-up drawing                |
| [`web/js/views/writeback.js`](gcme-pid-digitization/web/js/views/writeback.js) | Hand over: decide, gate, hand over, rollback              |
| [`web/js/views/ai.js`](gcme-pid-digitization/web/js/views/ai.js)             | AI settings, new digitization, live run log                 |
| [`web/js/views/admin.js`](gcme-pid-digitization/web/js/views/admin.js)       | Users, loaded folders, PDF rendering                        |

Roles nest: **reviewer** (decide, edit, flag, comment, assign, packages) < **lead** (verify,
write-back, rollback, AI runs) < **admin** (users, load folders by path, render PDFs).

## Server modules

| Module                                              | What it does                                                           |
| --------------------------------------------------- | ---------------------------------------------------------------------- |
| [`server/app.py`](gcme-pid-digitization/server/app.py)        | HTTP server: static `web/`, JSON API, `/files/`, SSE hub, presence     |
| [`server/jobs.py`](gcme-pid-digitization/server/jobs.py)      | Job discovery and the read side: `job_data()`, summary, diff, QA, PDFs |
| [`server/auth.py`](gcme-pid-digitization/server/auth.py)      | Users (scrypt), in-memory sessions, roles, login rate limit            |
| [`server/events.py`](gcme-pid-digitization/server/events.py)  | Append-only `review/events.jsonl`, `fold()`, conflict keys, state cache |
| [`server/apply.py`](gcme-pid-digitization/server/apply.py)    | Write-back and rollback; also a CLI                                     |
| [`server/render_pages.py`](gcme-pid-digitization/server/render_pages.py) | PDF → pages/tiles (600 dpi), tiles300, previews               |
| [`server/ai/`](gcme-pid-digitization/server/ai)               | AI digitization engine: providers, tools, agent loop, runs             |

## Architecture

```text
Browser (review / dashboard / packages / write-back, EN · TH, light · dark)
  │
  └── gcme-pid-digitization/server/app.py (:8765, stdlib Python)
        ├── web/                  static ES modules + CSS, served from disk
        ├── server/jobs.py        job folders → review payload
        ├── server/events.py      review/events.jsonl (append-only) + fold
        ├── server/apply.py       write-back to model/, deliver/, DEXPI XML
        └── server/ai/            digitization runs over the bundled skill
              │
              └── workspace/      one folder per job (model/, deliver/, review/, ai/)
```

A folder is a job when it (or its `deliver/` subfolder) contains
`*connectivity_model.json`. The default jobs root is `../workspace`, written into
`gcme-pid-digitization/config.json` on first start.

## Quick start

### Prerequisites

- **Python 3** — the server is stdlib only; no `pip install` needed to run it
- A modern browser
- Optional: **PyMuPDF** (PDF rendering / AI image crops), **Node** (fold-parity check in
  `selfcheck.py`), and whatever the job's own write-back scripts need (`lxml`, `openpyxl`)

### Run it

```bash
# from the repo root — restarts when a .py file under gcme-pid-digitization/ changes
./run.sh
# equivalent to:
python -X utf8 main.py                 # optional: [jobs_root] [port]
```

Then open `http://localhost:8765`.

Without the watcher (or from the app folder, as existing shortcuts do):

```bash
HITL_NO_RELOAD=1 python -X utf8 main.py
python -X utf8 gcme-pid-digitization/serve.py [jobs_root] [port]
```

**First start.** With no users yet, opening the page on the server PC offers to create the
first admin. Users can also be added from the CLI:

```bash
python -X utf8 gcme-pid-digitization/server/app.py adduser <user> <reviewer|lead|admin> [display name]
```

It prompts for the password, or reads `HITL_PASSWORD`.

### Office mode and HTTPS

In `gcme-pid-digitization/config.json`: set `"host": "0.0.0.0"` so the team can reach the server (its own
host names and IPs are allowed automatically; list others in `allowed_hosts`), and set
`tls_cert` / `tls_key` for HTTPS (cookies then get `Secure`).

`HITL_DATA=<folder>` moves `config.json`, `users.json` and `recent.json` out of the app folder —
the self-check and tests use this.

## Development

| Command                                | What it does                                              |
| -------------------------------------- | --------------------------------------------------------- |
| `./run.sh`                             | Run the server with the `.py` watcher                     |
| `python -X utf8 gcme-pid-digitization/selfcheck.py` | End-to-end check on temp copies (~1 min)               |
| `python gcme-pid-digitization/uicheck.py`        | i18n parity, `t()` keys defined, no inline handlers, JS parses |
| `python gcme-pid-digitization/test_keepalive.py` | Keep-alive regression check                               |

Conventions live in [`gcme-pid-digitization/AGENTS.md`](gcme-pid-digitization/AGENTS.md). In short: all coordinates
are sheet px at 600 dpi (only the viewer scales), every UI string goes through `t('key')` in
both `en.json` and `th.json`, no inline scripts or handlers (CSP `script-src 'self'`), and the
Python `fold()` and its JavaScript mirror must change together.

> **Never run write-back against the real job folders while testing** — point `HITL_DATA` and
> `jobs_roots` at scratch copies first.

## Project structure

```text
main.py                      Repo-root launcher with .py watcher (run.sh calls this)
run.sh                       python -X utf8 main.py

gcme-pid-digitization/                 The app
├── serve.py                 Shim → server/app.py (keeps old shortcuts working)
├── config.json              Host, port, jobs_roots, TLS (written on first start)
├── users.json               User accounts (scrypt hashes)
├── selfcheck.py             End-to-end check on temp copies
├── uicheck.py               i18n / inline-handler / JS-parse checks
├── server/                  stdlib Python server
│   ├── app.py               HTTP server, JSON API, SSE, presence
│   ├── jobs.py              Job discovery and payload, QA, diff
│   ├── auth.py              Users, sessions, roles
│   ├── events.py            Append-only event log and fold
│   ├── apply.py             Write-back and rollback
│   ├── render_pages.py      PDF → 600/300 dpi tiles and previews
│   └── ai/                  Digitization engine: providers, tools, agent, runs
├── web/                     Browser client (native ES modules, no build)
│   ├── index.html           Shell, sign-in, app bar, router
│   ├── manifest.webmanifest Installable-app manifest and icons
│   ├── css/                 Design tokens, base, components, views, print
│   ├── i18n/                en.json, th.json
│   └── js/
│       ├── main.js          Shell: sign-in, routing, palette, help
│       ├── store.js         App state, event fold mirror, SSE, presence
│       ├── viewer.js        Drawing: tiles, SVG overlay, fly-to, minimap
│       ├── lib/             rules.js, export.js, lineops.js
│       ├── ui/              Toast, modal, palette, shortcuts, virtual list
│       └── views/           jobs, review, dashboard, results, packages,
│                            report, writeback, ai, admin
├── skills/pid-digitization/ The digitization skill, vendored whole
└── uploads/                 Uploaded drawings for new AI jobs

workspace/                   Job folders (jobs_roots[0] by default; gitignored)
UX-LOOPS.md                  Record of the UI improvement rounds
```

## Event log, decisions and write-back

- Every action is a line in `<job>/review/events.jsonl`:
  `{seq, at, by, name, type, target, data}`. Types cover `decide`, `edit`, `flag`, `comment`,
  `assign`, `verify`, `markup.save`, `obj.add`/`geom`, `package.save`, `check`, and system
  events (`writeback`, `rollback`, `rebase`, …) the client cannot post.
- **Conflicts are explicit.** Each event has a conflict key (the same `key()` in `events.py`
  and `store.js`); post against a stale base and the server answers `409` with the conflicting
  events, and the UI asks whose value to keep. Posts are refused (`423`) while write-back or an
  AI run owns the job.
- **Decisions** (client `rules.js` = server `apply.py`):

  | Decision | In the app | On write-back |
  | --- | --- | --- |
  | accept | hold closed | hold row removed |
  | infer | hold closed, value stored as an edit | row removed; inferred `line_no` gets an `INFERRED (HITL …)` basis |
  | reject (comment required) | object REJECTED, on the Rework list | row kept with `[HITL REJECTED …]`, object forced HOLD |
  | defer (comment required) | still open (amber) | row kept with `[HITL DEFERRED …]` |
  | flag | new open hold | new hold row, object forced HOLD |

- **The gate** is open while any hold is open, passed-with-holds when only deferred holds
  remain, and passed when none do — exports are named `_DRAFT` or `_FINAL` to match.
- **Write-back** starts from a baseline copy of `deliver/`, `model/` and `dexpi/` taken on the
  first run, refuses if the model's holds and `hold_list.csv` disagree, runs the job's own
  scripts, and checks the DEXPI XSD result and the remaining hold count. **Rollback** restores
  the baseline byte-for-byte.
- **Re-run carry-over.** Hold ids follow `hold_list.csv` row order, so decisions are re-mapped
  by stable fingerprint (`rebase`) when a job is regenerated — holds that cannot be matched
  are reported as gone/new rather than silently moved.

## Documentation

| Document                                     | Contents                                            |
| -------------------------------------------- | --------------------------------------------------- |
| [`gcme-pid-digitization/AGENTS.md`](gcme-pid-digitization/AGENTS.md) | Agent guide: layout, API, event log, AI runs, limits |
| [`UX-LOOPS.md`](UX-LOOPS.md)                 | UI improvement rounds and what was checked each time |
| [`gcme-pid-digitization/config.json`](gcme-pid-digitization/config.json) | Host, port, `jobs_roots`, TLS, session length   |

## Tech stack

| Layer        | Tools                                                      |
| ------------ | ---------------------------------------------------------- |
| Server       | Python 3 stdlib (`http.server`, SSE), no framework         |
| Client       | Native ES modules + CSS, design tokens in `css/tokens.css` |
| Data         | Append-only JSONL event log per job, `state.json` fold cache |
| Documents    | CSV / XLSX / stored ZIP export in plain JS; DEXPI XML via the job's scripts |
| AI runs      | Bundled `pid-digitization` skill, Anthropic / OpenRouter adapters |

## License

Internal tool. All rights reserved. No open-source licence is granted by this repository.
