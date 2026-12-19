# DESIGN — abrham-harness (TRP2 Week 2, Verified Delivery Harness)

One process (`python run.py`) is the whole harness: the **front door** that Sim Hours talks to, the
**factory** that turns an order into a running app, the **apps** that serve traffic, and the **records**
(ledger, conversations, molds, gates, deliveries, releases) that this repository keeps.

```
Sim Hours ──relay──> front door (server.py / relay.py)
                        │ submit_order / order_status ─> factory.py ── order phase ──> discovery (recorder.py)
                        │                                     │                         mold -> gate -> product repo (box_build.py)
                        │                                     └── start version vN, switch the live pointer
                        │ deliver(request_id) ──────────────> live version's app (box_desk/ or refund_desk/)
                        └─ webhooks (approval.decided, refund.settled) ─> same app
```

## 1. Front door (`src/harness/server.py`, `src/harness/relay.py`)

- Contract: Sim Hours **Factory contract v1**: `describe`, `submit_order`, `order_status`, `deliver`, `health`.
- Transport: the **relay** (`relay.py`): the harness connects out, long-polls `endpoint_inbox_next`, acks, runs the
  item, replies. Several pollers run at once, so a burst of deliveries is handled in parallel.
- `submit_order` only **records** the order and answers at once; the factory works in the background
  (the relay must be answered within 10 s).
- **Exactly once:** `deliver` stores each answer under its `request_id` (SQLite, `data/harness.db`). A repeat gets
  the stored answer; a repeat that arrives while the first is still running waits for the same result
  (`_inflight`). Webhooks are de-duplicated the same way. Inside the apps every world write has an
  idempotency key built from the ticket id and the step (`LK-5:refund`, `LK-5:approval:office`).
- **Deadlines:** `deadline.py` computes the answer-by time from `sent_wall_ms`. `_handle_with_retries` retries a
  failing world call until 8 s before that time, then answers `deferred` and **finishes the work in the
  background** (`_finish_later`), so an outage never loses a ticket and never makes an answer late.
- **Restarts:** orders, product state and decisions are in SQLite; on start the factory finishes any real order that
  is not live yet. An app stores its decision ("acting" plan) *before* it acts, so a retry after a crash finishes
  the same decision instead of making a new one.

## 2. Factory and the build path (`src/harness/factory.py`, `src/harness/box_build.py`)

`choose_mode` picks the path per client: `halden` -> `builtin` (refund desk), `larkspur` -> `box`, unknown -> `discover`
(a safe app that passes every ticket to a person and moves no money). A model-driven path (`build`, `builder.py`)
also exists and was tried in rehearsal; it is not used for graded runs (see CLAIMS.md, gaps).

Order phase for Larkspur (`mode=box`), in order:

1. **Discovery** (`recorder.py`): `view`, then up to 60 questions to the client's people (their own suggested
   questions first, then ours). Every question and answer is appended to `conversations/<product>.jsonl`
   (and the raw world data to `data/discovery/`, not committed).
2. **Mold** (`box_build.write_mold`): `molds/<product>/mold-<v>.md` lists every rule the app enforces and the
   person's own sentence it came from (searched in `conversations/`), plus the policy values the code uses.
3. **Gate** (`box_build.run_gate`): runs the checks (section 4). Result appended to `gates/<product>.jsonl` and a
   ledger row `evaluate`. If the gate fails, v1 goes live as the safe discovery desk instead of the box desk.
4. **Product repository** (`box_build.product_repo`, using `builder.ProductRepo`): `work/products/<product>` is a git
   repository created and committed by the harness's **own identity** `abrham-harness[bot]`
   (`HARNESS_GIT_NAME/EMAIL`). Each release adds one issue to `ISSUES.md` (and opens it on GitHub when
   `GITHUB_TOKEN`/`GITHUB_OWNER` are set) and one commit whose message names the issue, the run id and the
   routing choice. The issue list and the commit log are copied into this repository under `products/<product>/`.
5. **Release:** start v1, `mark_build_complete`, a ledger row `release`, a line in `RELEASES.md`.

A **change order** runs the same steps for vN+1: `box_desk/change.py` turns the request text into new policy values
(for Larkspur: missing-item refunds over EUR 20 need #accounts, spoiled items with a photo are refunded to the
card, Thursday's cutoff moves to Tuesday 12:00), then mold v2 -> gate -> product commit -> switch -> `report_change_live`.

## 3. Deployment, traffic and the change-over

- Each version is an app object (`factory._start_version`) kept side by side: `desks[(product, version)]`.
- The **traffic channel** is one pointer, `products[pid].live`. The switch is a single store write
  (`factory.py`, "the switch: new deliveries go to the new version").
- **A delivery that arrives during the switch:** `deliver` pins the version at arrival
  (`factory.live_version(product_id)` before any work). A request that started on v1 finishes on v1; the next
  request goes to v2. Every answer carries `served_by_version`, and `deliveries/<product>.jsonl` records it.
- **Tickets opened before the change keep the old rules:** the new box desk holds the old policy and the change
  time (`BoxDesk.policy_for`), so a ticket opened before Tuesday 13:00 is decided under v1 rules even if v2 serves it.
- Approvals that were already waiting are finished by whichever version receives the decision; the plan that was
  stored before asking (amount, step list) is what gets executed.

## 4. Checks and the gate (where the checks live)

The checks live **in this harness repository**, not in the product repository (the product repo only gets the app):

| check file | what it covers |
|---|---|
| `tests/test_box_desk_cases.py` | all 40 real Larkspur customer emails (texts and orders from run 1, `tools/larkspur_cases.json`) through the box desk, before and after the change order; expected refunds, credits, approvals (Tomas before Aoife), the merge, re-delivery and the reply sign-off |
| `tests/test_box_desk_rules.py` | the rule functions: prices from the order not the claim, spoiled + photo, injection text is data, cutoffs in Irish time, cents, mixed spoiled+missing, allergen meal, the change-order parser (it must not take the old EUR 300 as the new limit) |
| `tests/test_policy.py`, `test_attempt2_cases.py` | Halden refund desk rules R1–R12 and the holiday change |
| `tests/test_signing.py`, `test_world_shapes.py` | webhook signatures, world answer envelopes |

The **gate** is `box_build.run_gate`: `pytest` on the check files named in the **examiner configuration**
`checks/examiner.json` before every release; pass = every check passes. The configuration lists, for each check,
the mold rules it covers, how, and what it would miss; `tools/results_check.py` fails if a check it names does not
exist or a mold rule is neither covered nor listed as not covered. What a check would miss is listed in CLAIMS.md (gaps). Example: `test_forty_cases_and_change` would not catch
a wrong *status* on an injection ticket (it checks money, approvals, merges and sign-off, not statuses).

- **Mutation check:** `tools/mutation_check.py` breaks one client rule at a time in a copy of the code and runs the
  gate checks against it; `checks/MUTATION.md` shows which check catches each broken rule (12 of 12 caught).

## 5. The box desk app (`src/box_desk/`)

- `rules.py`: plain functions. Money is in cents and always comes from the order lines, never from the customer's text.
  Customer text is read as data: HTML comments are stripped and instruction-like text marks a ticket suspicious.
- `app.py`: per ticket: read ticket and order -> decide a plan -> store the plan -> ask approvals in order
  (office -> accounts) -> act (refund / credit / merge / reply / status) -> store the result.
  Approval webhooks can be dropped (a Larkspur fault), so waiting approvals are also polled (`sweep`).
- Form tickets with no detail (LR/LM/LW) are set to `pending` for a person; they are traffic, not graded cases.

## 6. Routing and cost

| stage | route | why |
|---|---|---|
| discovery | Sim Hours `ask_person` (no model) | the people are the source of truth; their words go into the mold |
| mold, gate, product repo, release | plain code | rules are fixed sentences from the people; no model needed |
| ticket decisions (Larkspur, Halden) | plain code | money and approvals must be exact and repeatable; a model adds cost and risk |
| `build` path (rehearsal only) | `llm.py` routes per stage (discover/mold/examine on one provider, implement on another) | a different model writes the checks than the code |

The ledger (`ledger/ledger.jsonl`) has one row per stage with model, tokens, cost and seconds. RESULTS.md shows the
totals and `tools/results_check.py` checks them against the ledger.

## 7. Records in this repository

| path | written by | what |
|---|---|---|
| `conversations/<product>.jsonl` | recorder / factory | every question and answer (+ run id) |
| `molds/<product>/mold-<v>.md` | box_build / factory | rules with sources, per version |
| `gates/<product>.jsonl` | box_build | gate result per release |
| `products/<product>/` | box_build | the product repo's issues and commit log |
| `ledger/ledger.jsonl` | factory / box_build | one row per stage |
| `deliveries/<product>.jsonl` | server | every delivery: request id, kind, version, status, seconds |
| `RELEASES.md` | factory | every release: version, commit, time, run |
| `results/` | me, from Sim Hours | the graded run list and each run's grade (axes, misses) |
| `RESULTS.md`, `CLAIMS.md` | me + `tools/results_check.py` | results and claims, checked against the files above |
