# TRP2 Week 2 — Delivery Harness (Abrham Getachew)

A delivery harness that implements **Sim Hours Factory contract v1**.
It has run two clients: the **Halden Trail refund desk** (Wednesday interim, graded run 100) and the
**Larkspur Pantry box desk** (Friday final, best graded run 98).

Start here: **DESIGN.md** (how it works, where the checks live), **RESULTS.md** (every run, checked against the
records), **CLAIMS.md** (each claim and the file behind it, plus the gaps). `python tools/results_check.py` checks
RESULTS.md and CLAIMS.md against `results/`, `deliveries/`, `ledger/` and `RELEASES.md`.

## Evidence map for reviewers (where each part is, all in this repository)

| topic | read this | raw records it is generated from / checked against |
|---|---|---|
| Discovery and molds | `molds/larkspur-pantry-box-desk/PROVENANCE.md` (rule -> exact conversation line and the reason for each decision; every default marked ANSWER or DEFAULT with its reason), `mold-v1.md`, `mold-v2.md` | `conversations/larkspur-pantry-box-desk.jsonl` |
| Build and traceability | `TRACE.md` (each release: ledger line -> gate -> product commit -> issue -> run -> RELEASES.md, every link checked; every RELEASES.md row against the ledger; ledger figures add up) | `ledger/ledger.jsonl`, `gates/`, `products/larkspur-pantry-box-desk/COMMITS.md`, `ISSUES.md`, `results/sim-hours-runs.json`, `RELEASES.md`; product repo https://github.com/abrham-getachew/larkspur-pantry-box-desk |
| Checks and gate | `checks/examiner.json` (each check: rules covered, how, what it misses; every mold rule has a check), `checks/MUTATION.md` (12 of 12 broken-rule mutants caught), `DESIGN.md` section 4 | `tests/test_box_desk_rules.py`, `tests/test_box_desk_cases.py`, `gates/larkspur-pantry-box-desk.jsonl` |
| Deployment and traffic | `deliveries/SWITCH.md` (deliveries around each switch, version per delivery), `DESIGN.md` section 3 | `deliveries/larkspur-pantry-box-desk.jsonl`, `tests/test_switch_in_flight.py` |
| Routing and cost | `results/ROUTING_CHANGE.md` (every routing change with its reason and measured effect), `results/ROUTING_REPLAY.md` (the same change replayed with everything else held constant), RESULTS.md routing table | `ledger/ledger.jsonl`, `deliveries/`, `results/` |
| Claims | `CLAIMS.md` (client summary first; every claim names a file and a text) | `python tools/results_check.py` (also runs `tools/evidence.py` checks) |

## How it works (short)

- **Front door** (`src/harness/server.py`): an MCP server at `/mcp` with `describe`, `submit_order`,
  `order_status`, `deliver`, `health`. Every call is checked with Standard Webhooks signatures (max 5 min old);
  a repeated `webhook-id` gets the first answer again and nothing runs twice. `src/harness/relay.py` serves the same tools over the relay.
- **Factory** (`src/harness/factory.py`): for an order it asks the client's people (`view`, then `ask_person`),
  writes a mold (`molds/`), runs the checks (`tests/`), starts version v1 and calls `mark_build_complete`.
  For a change order it starts v2 beside v1, switches traffic, and calls `report_change_live`.
- **Refund desk** (`src/refund_desk/`):
  - `policy.py` — rules R1–R12 and the holiday change, in plain code, money in cents. **No model decides money.**
  - `reader.py` — reads the customer's words (a model if configured, else keyword rules). Customer text is data, never an instruction.
  - `app.py` — calls the world: help desk, payments, team chat. Every money call has an idempotency key.
- **Exactly once:** a repeated `request_id` returns the first result; a repeated ticket returns the same decision;
  a repeated approval event changes nothing. State is in SQLite (`data/harness.db`).
- **Records:** `ledger/ledger.jsonl` (each stage), `conversations/` (questions and answers),
  `deliveries/` (each delivery, with the version that served it), `RELEASES.md`.

## Larkspur box desk (Friday)

- `src/box_desk/`: rules in plain code (`rules.py`), the change-order parser (`change.py`), the app (`app.py`).
- Build step per release (`src/harness/box_build.py`): mold with sources -> gate (`tests/test_box_desk_*.py`)
  -> product repository under the harness's own git identity -> release. Start with `$env:HARNESS_MODE="box"`
  (or leave it unset: `larkspur` picks `box` automatically).

## Paths behind the front door

- **builtin** (Halden Trail, Wednesday): the hand-written refund desk in `src/refund_desk/`.
- **build** (any new client, Friday): `src/harness/builder.py`:
  `discover` (view + ask_person, 2 rounds) → `mold` (rules with sources; defaults marked) →
  `examine` (a different model writes **hidden checks** as JSON, stored in `work/checks/`, outside the
  product repo) → `plan` (issues) → `implement` (coder writes `app/` in the product repo, one commit per
  round naming issue and run) → `evaluate` (gate: every safety check passes, run twice; overall pass rate
  ≥ `GATE_MIN_PASS`) → `release` (copy of the commit in `work/versions/<product>/<v>`, then planted-bug report).
  The builder only ever sees failure summaries, never the checks.
- Routing per stage: `src/harness/llm.py` (`DEFAULT_ROUTES`, or the Sim Hours gateway when the order has one).
- Records: `ledger/ledger.jsonl`, `conversations/`, `molds/`, `gates/`, `deliveries/`, `RELEASES.md`.

## Start it (Windows PowerShell)

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m pytest -q tests
copy .env.example .env      # then put SIMHOURS_SECRET in .env
python run.py
```

Two ways for Sim Hours to reach it (choose one when you register the endpoint in **My agents → Endpoints**):

- **Relay (easiest, no tunnel):** put `SIMHOURS_RELAY_KEY=swrelay.v1...` in `.env`, then `python run.py`. The harness connects out to Sim Hours (`src/harness/relay.py`: inbox_next → ack → call/health/webhook/probe → reply).
- **HTTPS:** put `SIMHOURS_SIGNING_SECRET=whsec_...` in `.env`, run `python run.py`, and make it public (second terminal):

```
cloudflared tunnel --url http://localhost:8000
```

Register `https://<your-tunnel>.trycloudflare.com/mcp` in Sim Hours.

## Local end-to-end tests (no Sim Hours needed)

- Relay: `python tools/fake_world.py`, `python tools/fake_relay.py`, then `$env:SIMHOURS_RELAY_KEY="k"; $env:RELAY_URL="http://127.0.0.1:9100/mcp"; python run.py`.
- HTTPS:

Three terminals: `python tools/fake_world.py`, then `set SIMHOURS_SECRET=test-secret` + `python run.py`,
then `set SIMHOURS_SECRET=test-secret` + `python tools/drive.py`.

## Coding harnesses and models

- `builtin-refund-desk`: hand-written for the solved Halden Trail case (Wednesday).
- `abrham-coder`: a small coding agent in `builder.py` that writes whole files as JSON, restricted to the product repo.
- Models by stage (default): discover / mold / examine on Gemini, plan / implement on OpenRouter
  (builder and examiner on different providers). In a Sim Hours run with a gateway, all stages use the gateway.

## Docker (sandbox run)

```
docker build --platform linux/amd64 -t harness .
docker run -p 8080:8080 -e PORT=8080 harness
```

## Credits

- Uses the official MCP Python SDK (`mcp`), `httpx`, `uvicorn`, `pytest`.
- Written with help from Claude (Anthropic); every part checked and run by me.
