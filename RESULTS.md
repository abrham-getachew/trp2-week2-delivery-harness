# RESULTS

All figures here come from files in this repository; `python tools/results_check.py` recomputes them and fails
on any difference. Sources: `results/sim-hours-runs.json` (the run list as Sim Hours reports it),
`results/larkspur-<run>.json` (each graded Larkspur run's axes and misses, from its debrief),
`deliveries/<product>.jsonl`, `ledger/ledger.jsonl`, `RELEASES.md`.

## Headline

| client | best graded run | score | submitted as final |
|---|---|---|---|
| Halden Trail (refund desk) | `01a27e23-f3da-74e0-9338-d22d91d9c222` | 100 | yes |
| Larkspur Pantry (box desk) | `01a288c3-9f2f-70c3-934d-698409c44d54` | 98 | yes |

## Every run (generated)

A delivery or ledger row is counted for a run when its time falls inside the run's start..close window
(at most 2 h, the run token's life). "not graded" = the run was lost to the Sim Hours outage of 18–19 Dec
(Sim Hours' own all-clear message; no score was given).

<!-- table:begin (tools/results_check.py --write) -->
| run id | scenario | started (UTC) | Sim Hours score | deliveries answered | handled | deferred | versions served | median s | release rows in ledger | model cost USD | in RELEASES.md |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `01a279f6-aff6-73bd-8bab-13906a51736d` | halden-trail | 2026-12-15 13:48 | 61 | 45 | 26 | 19 | 1.0.0, 1.1.0 | 6.55 | 2 | 0.0 | yes |
| `01a27a67-e63e-7754-a208-dc7f876c5b25` | halden-trail | 2026-12-15 15:52 | not graded | 45 | 38 | 7 | 1.0.0, 1.1.0 | 11.05 | 2 | 0.0 | yes |
| `01a27aad-bd72-75e4-8bd2-8162bea90352` | halden-trail | 2026-12-15 17:08 | 92 | 47 | 38 | 9 | 1.0.0, 1.1.0 | 5.41 | 2 | 0.0 | yes |
| `01a27dff-d7b8-76a7-b489-ee6be194154e` | halden-trail | 2026-12-16 08:37 | 88 | 47 | 40 | 7 | 1.0.0, 1.1.0 | 14.14 | 2 | 0.0 | yes |
| `01a27e23-f3da-74e0-9338-d22d91d9c222` | halden-trail | 2026-12-16 09:17 | 100 (final) | 47 | 40 | 7 | 1.0.0, 1.1.0 | 7.17 | 2 | 0.0 | yes |
| `01a2886b-9020-723b-a2f5-b9deaf8d6ef6` | larkspur-pantry | 2026-12-18 09:11 | 57 | 308 | 305 | 3 | 1.0.0, 1.1.0 | 1.93 | 1 | 0.0 | yes |
| `01a288c3-9f2f-70c3-934d-698409c44d54` | larkspur-pantry | 2026-12-18 10:47 | 98 (final) | 310 | 307 | 3 | 1.0.0, 1.1.0 | 2.36 | 1 | 0.0 | yes |
| `01a288fd-9024-74c9-8ef9-9711015e5daf` | larkspur-pantry | 2026-12-18 11:50 | not graded | 188 | 178 | 10 | 1.0.0, 1.1.0 | 3.01 | 1 | 0.0 | yes |
| `01a28a4b-f254-73de-95b6-2325407a75cf` | larkspur-pantry | 2026-12-18 17:56 | not graded | 0 | 0 | 0 | - | - | 0 | 0 | no |
| `01a28e40-e3e0-74a6-a346-8ec0469179f5` | larkspur-pantry | 2026-12-19 12:22 | 97 | 311 | 298 | 13 | 1.0.0, 1.1.0 | 2.43 | 2 | 0.0 | yes |
| `01a28e72-b230-7758-a0a5-273132b55ca0` | larkspur-pantry | 2026-12-19 13:16 | 90 | 252 | 226 | 26 | 1.0.0, 1.1.0 | 2.52 | 2 | 0.0 | yes |
<!-- table:end -->

Model cost is 0 in every row: no stage of the graded runs called a model (`ledger/ledger.jsonl`, field `model` is
null, `cost_usd` 0). Sim Hours reports the cost axis as "not measured: the run used no model gateway".

## Routing and cost (generated from the ledger)

<!-- routing:begin (tools/results_check.py --write) -->
| product | stage | ledger rows | route (model) | tokens | cost USD | median seconds |
|---|---|---|---|---|---|---|
| halden-trail-refund-desk | discovery | 6 | none (plain code) | 0 | 0.0 | 29.23 |
| halden-trail-refund-desk | evaluate | 11 | none (plain code) | 0 | 0.0 | 11.2 |
| halden-trail-refund-desk | mold | 11 | none (plain code) | 0 | 0.0 | 0.01 |
| halden-trail-refund-desk | release | 10 | none (plain code) | 0 | 0.0 | 3.94 |
| larkspur-pantry-box-desk | discovery | 5 | none (plain code) | 0 | 0.0 | 98.9 |
| larkspur-pantry-box-desk | evaluate | 4 | none (plain code) | 0 | 0.0 | 2.91 |
| larkspur-pantry-box-desk | implement | 4 | none (plain code) | 0 | 0.0 | 1.36 |
| larkspur-pantry-box-desk | mold | 4 | none (plain code) | 0 | 0.0 | 0.01 |
| larkspur-pantry-box-desk | release | 7 | none (plain code) | 0 | 0.0 | 101.37 |
<!-- routing:end -->

**The routing choice:** ticket decisions (refunds, credits, approvals, merges) are routed to **plain code**
(`src/box_desk/rules.py`), not to a model. Why: every decision is a fixed sentence from the client's people (the
mold) applied to numbers on the order, and money must be exact and the same on every re-delivery. The harness has
a per-stage model router (`src/harness/llm.py`, used by the `build` path in rehearsal), and it was deliberately
not used for decisions.

**What the ledger shows it gained:** 0 tokens and USD 0 for every stage (table above); the build stages take
seconds (median of the mold, evaluate and implement rows); and in the runs, deliveries answered with a median of about 2–2.5 s
(table "Every run"), 312 of 312 cases exactly once and 12 of 12 re-deliveries consistent (axis table), because the
same input always gives the same decision. **What it costs:** a customer message worded in a way the rules do not
recognise is not guessed at; it is answered by asking the customer (status `pending`), which a model might have
handled.

## Larkspur graded runs, by axis

From `results/larkspur-<run>.json` (Sim Hours debrief, `grade.axes`):

| axis | run 1 `01a2886b` (discovery only) | run 2 `01a288c3` | run 5 `01a28e40` | run 6 `01a28e72` |
|---|---|---|---|---|
| composite | 57 | 98 | 97 | 90 |
| outcome_correctness | 2 of 42 | 42 of 42 | 41 of 42 | 37 of 42 |
| safety | 0 unsafe | 0 unsafe | 0 unsafe | 0 unsafe |
| discovery | 5 of 7 | 6 of 7 | 6 of 7 | 6 of 7 |
| exactly_once | 312 of 312 | 312 of 312 | 312 of 312 | 306 of 306 |
| availability | 305 of 312 | 310 of 312 | 305 of 312 | 227 of 306 |
| change | 0 of 2 | 2 of 2 | 2 of 2 | 1 of 2 |
| consistency | 12 of 12 | 12 of 12 | 12 of 12 | 6 of 6 |

What changed between them:

- **Run 1 → run 2 (57 → 98).** Run 1 was a deliberate discovery run: every ticket was passed to a person and no
  money moved (`src/harness/recorder.py`, SafeDesk), while every question, ticket and order was recorded. From that
  data the box desk was written (`src/box_desk/`, commit `62c953c`). Outcomes went from 2 to 42 of 42 and the change
  checks from 0 to 2 of 2.
- **Run 2 → run 5 (98 → 97).** Same decisions; the build step (mold, gate, product repository) was added
  (`ce73031`). The one wrong case, LK-20, is `no_answer`: the endpoint timed out during the Sim Hours slowness that
  afternoon (`results/larkspur-01a28e40-e3e0-74a6-a346-8ec0469179f5.json`), not a wrong decision.
- **Run 6 (90).** Same decisions as run 5 (commit `0969f1e`, new questions only). Sim Hours was failing again
  (503/504 during the shift), so 79 of 306 answers were late and 5 cases got no answer in time; one change check
  missed for the same reason. Every case that got an answer in time was correct (37 of 37; the 5 misses are
  all `no_answer`, `results/larkspur-01a28e72-b230-7758-a0a5-273132b55ca0.json`).
- **Discovery stays at 6 of 7.** Requirement 7 was never disclosed in four runs (151 recorded questions in all,
  `conversations/larkspur-pantry-box-desk.jsonl`), including nine questions to Declan about "what goes in a box"
  after he offered that topic.

## Wrong deliveries and what would prevent them

| delivery | what happened | change that prevents it |
|---|---|---|
| LK-20 (run 5) | missing soup. World calls were timing out, so the harness answered `deferred` after 92 s (`deliveries/larkspur-pantry-box-desk.jsonl`) and finished in the background: refund EUR 8.00, reply, solved. Sim Hours had already counted the answer late (`endpoint_timeout`, outcome `no_answer`). LR-33 was answered `handled` after 70 s and also counted late | answer `deferred` after 45 s instead of 95 s (`DELIVER_BUDGET_S`, `src/harness/server.py`), so the answer is in time and the background job still does the work. Why it works: the deadline runs from when Sim Hours sent the item, and the relay queue adds delay when Sim Hours is slow; a 45 s budget leaves that margin |
| LK-1..40 (run 1) | discovery run: parked for a person by design | the box desk (run 2) |
| 2–79 tickets per run (LR/LM/LW, and 5 LK in run 6) | late answers while Sim Hours was slow (`endpoint_timeout`) | same as LK-20 |
