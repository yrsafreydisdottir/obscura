# Obscura Agent Harness

Agent-native session harness for the fleet's Obscura (fork
`yrsafreydisdottir/obscura` of `h4ckf0r0day/obscura`, Apache-2.0).
Binary under test: `~/agent-browsers/obscura/obscura` (v0.2.7).
Fleet profile: `~/agent-browsers/profiles/yrsa-obscura` (an Obscura
`--storage-dir`: `cookies.json` + `localStorage/<origin>-<fnv1a64>.json`).

## Drive commands

```bash
cd src/agent-harness          # this directory, inside the fork clone
python3 harness.py health          # signed-in verdicts from real page content (JSON)
python3 harness.py persist-cycle   # cookie + localStorage survive across two processes
python3 harness.py export-state    # profile -> state/obscura-state.json
python3 harness.py import-state    # state file -> FRESH storage dir, proven live
python3 harness.py snapshot        # tar the fleet profile -> snapshots/
python3 harness.py restore         # restore latest snapshot atomically, proven live
```

`persist-cycle` and `import-state`/`restore` proofs use `test_server.py`,
a one-file stdlib HTTP server bound to 127.0.0.1:18741 with two routes:
`/set?v=<value>` (Set-Cookie `abf_test` + inline script sets localStorage
`abf_test`) and `/check` (sets nothing; echoes the Cookie header received
and the localStorage value). The harness starts it as a plain background
process and kills it afterwards. No credentials are handled anywhere.

## Design notes

- **CLI flag placement matters** (`docs/CLI-reference.md`): `--storage-dir`
  is declared on the `fetch`/`serve` subcommands; the top-level copy is
  read only by `mcp`. The harness always passes it after `fetch`. Passing
  it before `fetch` silently runs with an ephemeral jar (verified live:
  nothing written to disk, cookie not resent).
- Every browser launch is load-gated (load1 < 25 and MemAvailable > 8 GiB,
  re-check every 60 s, max ~10 min).
- Reports carry cookie NAMES and localStorage KEYS only, never values
  (the `abf_test` proof marker is the harness's own test value).
- `state/` and `snapshots/` hold live session material; they are
  git-ignored. Treat them like a credential store (upstream doc:
  `docs/Persist-cookies-and-storage.md`).

## Proven results (2026-11-29, purplelongship)

- `persist-cycle` x2: **PERSIST_OK** both runs — cookie `abf_test` written
  to `cookies.json`, localStorage `abf_test` written under
  `localStorage/http___127.0.0.1_18741-<digest>.json`, and a second,
  separate `obscura fetch` process both sent the cookie back and read
  the localStorage value back.
- `export-state` / `import-state`: **IMPORT_OK** — state exported from the
  fleet profile, written into a fresh temp storage dir (localStorage
  filename reconstructed as `<sanitized-origin>-<FNV-1a-64(origin)>.json`,
  digest verified against a live file), and the fresh dir presented the
  exported cookie to the test server and read the localStorage marker.
- `snapshot` / `restore`: **RESTORE_OK** — fleet profile tarred, the live
  profile's marker then deliberately wiped (`cookies.json` -> `[]`,
  `localStorage/` removed), snapshot restored by staged extract + atomic
  rename swap, and the restored profile presented the `abf_test` cookie
  and localStorage marker again.
- `health`: Facebook — login form rendered ("Email or mobile number /
  Password / Log in"), verdict **signed_out**. Google
  `myaccount.google.com` — the signed-out "Sign in to your Google
  Account" landing page, no identity shown, verdict **signed_out**.
  This profile holds no live session, matching its starting state
  (`cookies.json` was `[]`).

## Agent-native auth ways (Amendment 2)

| Way | Status |
|---|---|
| (i) Session import/export (storage-state file) | **Supported now** — `export-state`/`import-state` over Obscura's own stable `cookies.json` + `localStorage/*.json` formats; proven live into a fresh dir. Also native upstream: MCP tools `browser_storage_state` / `browser_set_storage_state` and `fetch --dump cookies`. |
| (ii) Whole-profile snapshots | **Supported now** — `snapshot`/`restore` (tar + atomic swap), proven live. |
| (iii) Token roads (API tokens / OAuth grant storage + refresh) | **Not supported** — Obscura has no token store or OAuth flow support. Closing mod: a `tokens.json` in the storage dir + harness commands to store/refresh service tokens and inject them as headers/cookies per request. |
| (iv) Vault-backed injection (Kista) | **Not supported — named gap.** No Kista seed road exists for Obscura yet. Closing mod: harness `inject` command that pulls session cookies from the Kista vault on Mimir and writes them into the profile `cookies.json` in Obscura's stable format (format already proven by `import-state`). No credential handling is built until that road exists. |
| Form login | Last resort only; **not exercised** in this slice (no credentials). Would need the CDP `serve` mode driven interactively — see limits. |

## Honest strengths / limits

Strengths:
- Real JS engine: inline scripts run under `fetch` (localStorage set/read
  proven), cookies include HttpOnly via `--dump cookies`.
- Storage format is documented, stable, plain JSON on disk — ideal for
  agent-native state handling without a live browser.
- CDP server mode exists (`obscura serve`, default port 9222) and MCP
  mode exists, both sharing the same `--storage-dir`.

Limits:
- `fetch` is a one-shot render: it can *show* a login form or a signed-in
  landing page but cannot type, click, follow interactive flows, or pass
  checkpoints/CAPTCHAs. It is a fetch/scrape engine and a session-state
  carrier, **not** an interactive login home — logins land here as
  imported state (way i/iv), not as form fills.
- `sessionStorage` and IndexedDB are not persisted by `--storage-dir`
  (upstream design).
- Health verdicts are limited to what the fetched page renders; a site
  that walls the fetch engine (bot checks, JS challenges) will show that
  wall, not the account state behind it.
