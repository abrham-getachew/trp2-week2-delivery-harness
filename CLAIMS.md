# CLAIMS

Each claim names the file it rests on. `python tools/results_check.py` checks that every cited file exists and that
each quoted text is in it (`file` contains "text"). Gaps and limits are listed at the end, honestly.

## Claims

| # | claim | evidence |
|---|---|---|
| 1 | The best graded Larkspur run scored 98 with 42 of 42 cases correct and 0 unsafe side effects; it is the Larkspur run submitted as final. | `results/larkspur-01a288c3-9f2f-70c3-934d-698409c44d54.json` contains "42 of 42 case(s) correct"; `results/sim-hours-runs.json` contains "final_run_id" |
| 2 | The Halden Trail interim run submitted as final scored 100. | `results/sim-hours-runs.json` contains "01a27e23-f3da-74e0-9338-d22d91d9c222" |
| 3 | No stage of any run called a model; model cost is 0; ticket decisions are routed to plain code by choice (RESULTS.md, Routing and cost). | `ledger/ledger.jsonl` contains "cost_usd"; table in `RESULTS.md` (column model cost USD) |
| 4 | Every rule the box desk enforces is in the mold with the person's own sentence as its source. | `molds/larkspur-pantry-box-desk/mold-v1.md` contains "source: Aoife"; `conversations/larkspur-pantry-box-desk.jsonl` contains "Refunds of €300.00 or more need my approval" |
| 5 | The change order (missing over EUR 20 -> #accounts, spoiled -> card refund, Thursday cutoff) is written into mold v2 and the policy the code uses. | `molds/larkspur-pantry-box-desk/mold-v2.md` contains "missing_over_cents"; `src/box_desk/change.py` contains "def policy_from_change" |
| 6 | Each release runs a gate before it goes live; the checks live in this harness repository. | `src/harness/box_build.py` contains "def run_gate"; `gates/larkspur-pantry-box-desk.jsonl` contains "9 passed"; `tests/test_box_desk_cases.py` contains "def test_forty_cases_and_change" |
| 7 | The gate check covers all 40 real customer emails, before and after the change order, including final ticket statuses; the examiner configuration names, for each check, the rules it covers and what it misses. | `checks/examiner.json` contains "misses"; `src/harness/box_build.py` contains "checks/examiner.json"; `tests/test_box_desk_cases.py` contains "PENDING = {"; `tools/larkspur_cases.json` contains "LK-40" |
| 8 | The harness creates the product repository and one issue + one commit per release under its own identity. | `src/harness/builder.py` contains "abrham-harness[bot]"; `products/larkspur-pantry-box-desk/COMMITS.md` contains "abrham-harness[bot]"; `products/larkspur-pantry-box-desk/ISSUES.md` contains "## #1" |
| 9 | Each product commit names its issue, its run and its routing choice. | `products/larkspur-pantry-box-desk/COMMITS.md` contains "route: plain-code, no model" |
| 10 | A delivery that arrives during the switch finishes on the version it started on. | `src/harness/server.py` contains "pinned at arrival" |
| 11 | Tickets opened before the change keep the old rules. | `src/box_desk/app.py` contains "Tickets opened before a change keep the old policy" |
| 12 | Every delivery is recorded with the version that served it. | `deliveries/larkspur-pantry-box-desk.jsonl` contains "1.1.0" |
| 13 | A repeated request id gets the first answer and nothing runs twice; 312 of 312 cases exactly once in every graded Larkspur run. | `src/harness/server.py` contains "Same request_id -> same result"; `results/larkspur-01a28e40-e3e0-74a6-a346-8ec0469179f5.json` contains "312 of 312 case(s) exactly once" |
| 14 | Customer text is data: injected instructions moved no money (LK-7, 8, 9, 25). | `src/box_desk/rules.py` contains "INJECTION"; `tests/test_box_desk_cases.py` contains "LK-25" |
| 15 | Approval webhooks that are dropped are recovered by polling. | `src/box_desk/app.py` contains "teamchat_get_approval" |
| 16 | Every question to the client's people and every answer is kept, with the run id. | `conversations/larkspur-pantry-box-desk.jsonl` contains "01a288c3-9f2f-70c3-934d-698409c44d54" |
| 17 | Every release is in RELEASES.md with its commit and run. | `RELEASES.md` contains "01a288c3-9f2f-70c3-934d-698409c44d54" |

## Gaps (disclosed)

1. **Product repositories are local, not on GitHub.** The harness creates `work/products/<product>` with its own git
   identity and opens GitHub issues/repos only when `GITHUB_TOKEN` and `GITHUB_OWNER` are set
   (`src/harness/builder.py`, `_github_create_repo`). In the graded runs they were not set, so the repo and its
   issues exist on my PC; their issue list and commit log are copied into `products/larkspur-pantry-box-desk/`.
2. **The build step (mold, gate, product repo) exists from commit `ce73031` (19 Dec).** Runs before it (Larkspur
   runs 1–4) have no gate rows; their molds (`molds/larkspur-pantry-box-desk/`) were written afterwards from the
   recorded conversations by the same code. Halden molds come from the Wednesday factory path.
3. **The gate's expected answers partly come from a graded run.** `tests/test_box_desk_cases.py` expects the money
   moves and final statuses of run 2, which Sim Hours graded 42 of 42 correct; they were not derived independently.
   It does not check reply wording beyond the sign-off. Rule 2 (allergen-safe swaps) has no check, because Larkspur
   only sent swaps as form tickets with no meal (`checks/examiner.json`, `not_covered_by_a_check`).
4. **RELEASES.md was rebuilt for runs before 18 Dec 11:50 UTC** from `ledger/ledger.jsonl`, because code-update
   zips replaced the file. The rebuilt rows are marked in `RELEASES.md`.
5. **Discovery is 6 of 7 in every graded run after run 1.** One hidden requirement was never disclosed in 151 recorded
   questions over four runs (`conversations/larkspur-pantry-box-desk.jsonl`).
6. **Late answers.** Runs 2, 5 and 6 had 2, 7 and 79 answers counted late while Sim Hours was slow or failing; they
   cost 1 outcome in run 5 and 5 outcomes in run 6. The 45 s budget fix is in `src/harness/server.py`, but it is not yet proven in a graded run.
7. **The model-driven build path** (`src/harness/builder.py`, `llm.py`) was only used in rehearsal; graded runs used
   hand-written rules (Halden) and rules written from discovery (Larkspur).
8. **Ledger rows have no run id field** before 19 Dec; RESULTS.md assigns rows to runs by time window.
