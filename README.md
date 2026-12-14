# TRP2 Week 2 — Delivery Harness (Abrham Getachew)

A delivery harness that implements **Sim Hours Factory contract v1**.
Week 2 interim: it runs the **Halden Trail refund desk**.

## How it works (short)

- **Front door** (`src/harness/server.py`): an MCP server at `/mcp` with `describe`, `submit_order`,
  `order_status`, `deliver`. Every call is checked: Bearer secret + `X-SimHours-Signature` HMAC (max 5 min old).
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

## Start it (Windows PowerShell)

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m pytest -q tests
copy .env.example .env      # then put SIMHOURS_SECRET in .env
python run.py
```

Make it public over https (second terminal):

```
cloudflared tunnel --url http://localhost:8000
```

Register `https://<your-tunnel>.trycloudflare.com/mcp` in Sim Hours.

## Local end-to-end test (no Sim Hours needed)

Three terminals: `python tools/fake_world.py`, then `set SIMHOURS_SECRET=test-secret` + `python run.py`,
then `set SIMHOURS_SECRET=test-secret` + `python tools/drive.py`.

## Coding harnesses and models

- `plain-code`: the refund desk is hand-written for the solved Halden Trail case (Wednesday).
- Model: optional, only to read customer messages (`READER_MODEL`).

## Credits

- Uses the official MCP Python SDK (`mcp`), `httpx`, `uvicorn`, `pytest`.
- Written with help from Claude (Anthropic); every part checked and run by me.
