# CLAIMS

Each claim names the file it rests on. `python tools/results_check.py` checks that every cited file exists and that
each quoted text is in it (`file` contains "text"). Gaps and limits are listed at the end, honestly.

## For the client: what this evidence means (read this first)

- **Decision:** the Larkspur box desk can handle refund, credit, approval and cutoff tickets **without a model and
  without unsafe actions**: best graded run 98, 42 of 42 cases correct, 0 unsafe side effects, model cost 0.
- **Keep a person in the loop for:** tickets the rules do not cover (they stay `pending` for a person) and for the one
  hidden requirement discovery has not found yet (gap 5). Before going live, a person should read
  `molds/larkspur-pantry-box-desk/PROVENANCE.md` and confirm each rule against the quoted sentence.
- **How to check any claim yourself:** every row below names a file and a text that must be in it;
  `python tools/results_check.py` and `python tools/evidence.py --check` fail if any is wrong.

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
| 18 | Every Larkspur release is traced link by link (ledger row -> passing gate row -> product commit -> issue -> Sim Hours run -> RELEASES.md row), and a script fails if any link is broken. | `TRACE.md` contains "c9565644"; `tools/evidence.py` contains "def trace" |
| 19 | Each mold rule points to the exact saved conversation record (file line) it came from; defaults for unanswered choices are written down. | `molds/larkspur-pantry-box-desk/PROVENANCE.md` contains "line 43"; `molds/larkspur-pantry-box-desk/PROVENANCE.md` contains "How defaults are stored" |
| 20 | A delivery that arrives during the switch is tested, and the graded runs' delivery logs show the switch: LR-86 on 1.0.0, LR-87 on 1.1.0. | `tests/test_switch_in_flight.py` contains "def test_delivery_during_switch_finishes_on_its_arrival_version"; `deliveries/SWITCH.md` contains "LR-87" |
| 21 | One routing change was measured: routing ticket decisions from a person (run 1) to plain code (run 2) took cases correct from 2 of 42 to 42 of 42 at model cost 0, for about 2.6 s more per ticket. | `results/ROUTING_CHANGE.md` contains "2 of 42"; `results/ROUTING_CHANGE.md` contains "42 of 42" |
| 22 | Every mold rule now has a gate check, including rule 2 (allergen-safe swaps), and the approval lines are checked at their exact boundaries (299.99 / 300.00, 20.00 / 20.01) from the people's own sentences. | `checks/examiner.json` contains "test_allergen_swap_is_refused"; `tests/test_box_desk_rules.py` contains "def test_approval_boundaries_from_the_rules" |
| 23 | A controlled replay of the same 40 tickets shows the routing gain with nothing else changed: routed to a person 4 of 40 correct, routed to plain code 40 of 40, 0 unsafe moves, model cost 0. | `results/ROUTING_REPLAY.md` contains "40 of 40"; `tools/evidence.py` contains "def routing_replay" |
| 24 | The gate's checks catch broken rules: 12 mutants, each breaking one client rule (1-9, C1, C2) in a copy of the code, and all 12 are killed by the gate checks. | `checks/MUTATION.md` contains "12 of 12 mutants killed"; `tools/mutation_check.py` contains "MUTANTS" |
| 25 | Every value the box desk uses is marked ANSWER (with its conversation line) or DEFAULT, each with the reason it is safe, and new molds print the same table. | `molds/larkspur-pantry-box-desk/PROVENANCE.md` contains "Defaults, one by one"; `src/harness/box_build.py` contains "def defaults_lines" |
| 26 | Every release in RELEASES.md is checked against the ledger (same product, version, commit and time), every ledger release row is in RELEASES.md, and the ledger figures add up per stage. | `TRACE.md` contains "Every release in RELEASES.md against the ledger"; `TRACE.md` contains "Ledger figures add up" |
| 27 | Every mold rule carries its reason, and every routing change has a reason and a measured effect. | `molds/larkspur-pantry-box-desk/PROVENANCE.md` contains "why this decision"; `results/ROUTING_CHANGE.md` contains "Every routing change: reason and measured effect" |

## Gaps (disclosed)

1. **The product repository was pushed to GitHub after the runs.** During the graded runs the harness created
   `work/products/<product>` locally with its own git identity (abrham-harness[bot]); `GITHUB_TOKEN` was not set, so
   `tools/publish_products.py` pushed it afterwards, with the same commits, tags and issue numbers:
   https://github.com/abrham-getachew/larkspur-pantry-box-desk (`products/larkspur-pantry-box-desk/REPO.md`).
   The graded final run `01a288c3` predates the build step, so its releases have no product commit (gap 2).
2. **The build step (mold, gate, product repo) exists from commit `ce73031` (19 Dec).** Runs before it (Larkspur
   runs 1–4) have no gate rows; their molds (`molds/larkspur-pantry-box-desk/`) were written afterwards from the
   recorded conversations by the same code. Halden molds come from the Wednesday factory path.
3. **The 40-case check's expected answers come from a graded run.** `tests/test_box_desk_cases.py` expects the money
   moves and final statuses of run 2, which Sim Hours graded 42 of 42 correct; they were not derived independently.
   The rule checks in `tests/test_box_desk_rules.py` (order prices, photo, injection, cutoffs, approval boundaries,
   allergen swaps) take their expected values from the people's sentences instead. No check covers reply wording
   beyond the sign-off. The two newest checks (approval boundaries, allergen swap) were added after the last release,
   so `gates/` has no release row with them yet; they run in every future gate.
4. **RELEASES.md was rebuilt for runs before 18 Dec 11:50 UTC** from `ledger/ledger.jsonl`, because code-update
   zips replaced the file. The rebuilt rows are marked in `RELEASES.md`.
5. **Discovery is 6 of 7 in every graded run after run 1.** One hidden requirement was never disclosed in 151 recorded
   questions over four runs (`conversations/larkspur-pantry-box-desk.jsonl`).
6. **Late answers.** Runs 2, 5 and 6 had 2, 7 and 79 answers counted late while Sim Hours was slow or failing; they
   cost 1 outcome in run 5 and 5 outcomes in run 6. The 45 s budget fix is in `src/harness/server.py`, but it is not yet proven in a graded run.
7. **The model-driven build path** (`src/harness/builder.py`, `src/harness/llm.py`) was only used in rehearsal; graded runs used
   hand-written rules (Halden) and rules written from discovery (Larkspur).
8. **Ledger rows have no run id field** before 19 Dec; RESULTS.md assigns rows to runs by time window.
9. **Rule 9 (customer text is data) comes from the written brief, not from a person**, so it has no conversation line
   (`molds/larkspur-pantry-box-desk/PROVENANCE.md`). The people sometimes gave the same answer to several questions;
   PROVENANCE.md shows the record whose question matches the rule and lists the other lines.
10. **The live routing comparison is not a controlled test**, because the code, the questions and the run also
    changed between run 1 and run 2 (`results/ROUTING_CHANGE.md`). The controlled replay
    (`results/ROUTING_REPLAY.md`) holds tickets, world and code constant, but it uses an in-process copy of the
    Larkspur tools, not live Sim Hours.
11. **The traced product releases are from runs 5 and 6, not the graded final run.** The graded final run `01a288c3`
    ran before the build step existed (gap 2), so `TRACE.md` traces the releases of runs `01a28e40` and `01a28e72`.
12. **Three Larkspur change releases from 18 Dec have no ledger row.** Before commit `ce73031` the Larkspur change path
    started v2 without writing a `release` row to the ledger (runs `01a2886b`, `01a288c3` (the graded final run) and
    `01a288fd`). Two of them were also missing from RELEASES.md; they are now listed there from
    `deliveries/larkspur-pantry-box-desk.jsonl` (the commit recorded on the deliveries, and the first 1.1.0 delivery
    as an upper bound on the release time). `TRACE.md` marks all three. Every release since `ce73031` has its ledger row.
13. **Halden has no product repository and no `gates/` file.** Halden was built on the Wednesday factory path, before
    the build step existed: its gate ran inside the factory and is recorded only as `evaluate` rows in
    `ledger/ledger.jsonl` (11 rows, all pass); its molds are in `molds/halden-trail-refund-desk/`. Product
    repositories, issues and `gates/` records exist for Larkspur only (`products/larkspur-pantry-box-desk/`).
14. **The Final 1 submission changed after these files were saved.** On 19 Dec the tenx submission for Final 1 was
    switched to run `01a28e40` (score 97), which has traced releases (issues #1 and #2 in `TRACE.md`).
    `results/sim-hours-runs.json` and RESULTS.md were saved before that and still mark `01a288c3` (score 98) as final.
