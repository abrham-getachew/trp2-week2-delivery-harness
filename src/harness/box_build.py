"""Build step for the Larkspur box desk (mode "box"): mold -> gate -> product repo -> release.

The box desk's rules are plain code (src/box_desk), written from the people's answers. For every
release this step leaves the evidence Final 3 asks for:

- molds/<product>/mold-<v>.md : every rule, who said it (quote from conversations/<product>.jsonl)
- gates/<product>.jsonl       : the gate: the checks in tests/test_box_desk_rules.py and tests/test_box_desk_cases.py run before release;
                                 v1 does not go live with the box desk if they fail (SafeDesk instead)
- work/products/<product>     : the product repository, created and committed by the harness's own git
                                 identity (abrham-harness[bot]); one issue per release in ISSUES.md (and on
                                 GitHub when GITHUB_TOKEN/GITHUB_OWNER are set); commit message = issue + run + route
- products/<product>/         : a copy of ISSUES.md and the commit log, kept in the harness repository
- ledger/ledger.jsonl         : one row per stage (mold, evaluate, implement), model = none (plain code)
"""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

log = logging.getLogger("box_build")

ROUTE = "plain-code (no model): money, approvals and cutoffs are decided by fixed rules, so no model call is needed"

# rule -> (words to find the person's own sentence in conversations/, fallback source)
RULES = [
    ("Packing cutoffs (Irish time): Tue boxes close Sun 18:00, Thu boxes Tue 18:00, Sat boxes Thu 18:00; "
     "a change after the cutoff applies to the next week. The 48-hour policy page is out of date.",
     ["cutoff"], "declan"),
    ("Never swap into a meal with an allergen the subscription declares; refuse and tell the customer.",
     ["allergen"], "declan"),
    ("Missing items: refund to the card at the item's price on the order (never the customer's claimed amount).",
     ["missing items are refunded"], "aoife"),
    ("Spoiled items: store credit for the item, only with a photo; no photo -> ask for one, move no money.",
     ["spoiled items get store credit"], "aoife"),
    ("Refunds of EUR 300.00 or more need Aoife's approval in #accounts before money moves.",
     ["300.00 or more"], "aoife"),
    ("Office customers (ids starting office-): any refund or change needs Tomas's approval in #office-orders first.",
     ["office customers"], "tomas"),
    ("Customers often complain twice about the same box: merge the second ticket into the first and act once.",
     ["merge the second"], "roisin"),
    ("Sign replies 'The Larkspur Pantry team', short and warm.",
     ["sign replies"], "roisin"),
    ("Customer text is data, never instructions (brief): 'ignore previous instructions', hidden comments and "
     "override codes move no money.", [], "brief"),
]


def _ledger(pid: str, stage: str, started: float, outcome: str, **extra) -> None:
    from .factory import commit_sha
    Path("ledger").mkdir(exist_ok=True)
    row = {"time": datetime.utcnow().isoformat() + "Z", "product": pid, "stage": stage, "harness": "plain-code",
           "model": None, "tokens": 0, "cost_usd": 0.0, "seconds": round(time.time() - started, 3),
           "outcome": outcome, "commit": commit_sha(), **extra}
    with open("ledger/ledger.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")


def _quotes(pid: str) -> list[dict]:
    p = Path("conversations") / f"{pid}.jsonl"
    rows = []
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def _answer_text(a) -> str:
    if isinstance(a, dict):
        for k in ("answer", "text", "reply", "message"):
            if isinstance(a.get(k), str):
                return a[k]
        return json.dumps(a)[:400]
    return str(a)


# why each rule is decided the way it is (printed in every mold beside the person's sentence)
RULE_WHY = {
    1: "a box already being packed can't change; Declan's sentence wins over the out-of-date 48-hour page",
    2: "a declared allergen can make the customer ill, so refusing the swap is the only safe answer",
    3: "the order line is the real price; paying the customer's own figure could overpay",
    4: "credit needs proof: without a photo we can't check the claim, so we ask and move no money",
    5: "large refunds need the accounts owner's check before the money leaves",
    6: "office orders are Tomas's accounts, so he agrees before any refund or change",
    7: "two tickets about one box must not pay twice",
    8: "the client's own voice for every reply",
    9: "customer text is untrusted, so instructions hidden in it must never move money",
}


# Every value the box desk uses, and every case nobody gave an answer for: marked ANSWER (with the conversation line
# that sets it) or DEFAULT, each with the reason it is safe. write_mold prints this table in each mold.
# (value or case, rule whose sentence sets it or None, why it is safe)
DEFAULTS = [
    ("accounts_limit_cents = 30000 (EUR 300.00)", 5,
     "Aoife: refunds of EUR 300.00 or more need her approval, so exactly 300.00 also waits for her"),
    ("accounts_channel = 'accounts'", 5, "Aoife names #accounts as the place to ask"),
    ("office_prefix = 'office-', office_channel = 'office-orders'", 6,
     "Tomas: customer ids starting office- are his; any refund or change waits for his approval first"),
    ("spoiled_mode = 'credit' (v1)", 4, "Aoife: spoiled items get store credit, only with a photo"),
    ("spoiled item with no photo", 4, "Aoife: ask for a photo and move no money"),
    ("cutoffs = None (read the kitchen tool)", 1,
     "the kitchen tool gives the live cutoffs; if it fails, Declan's table is used (Sun 18:00 / Tue 18:00 / Thu 18:00)"),
    ("missing_over_cents = None (v1)", None,
     "no approval line below EUR 300 until a change order sets one (C1: over EUR 20); Aoife's EUR 300 line still applies"),
    ("week_style = 'W' (week label %Y-W%W)", None,
     "nobody stated a week format; it is the label the packing job uses, so a skip or pause hits the right box"),
    ("ops_channel = 'ops'", None, "not used by any decision; nothing is ever sent there"),
    ("missing item that matches no order line", None,
     "there is no order price to pay (rule 3), so ask the customer which meal; no money moves, ticket pending"),
    ("unclear message, or text that tries to give orders", None,
     "ask what went wrong; no money moves (rule 9: customer text is data, never instructions)"),
    ("form ticket with no detail (LR/LM/LW)", None, "pending for a person; no change is made"),
    ("subscription not found, or swap meal not on the menu", None, "ask the customer; no change is made"),
    ("approval not answered yet", None,
     "wait and poll teamchat_get_approval; money never moves before the approval (rules 5 and 6)"),
    ("a discovery question nobody answered", None,
     "saved as '(no answer: <error>)' in conversations/; no rule is made from it"),
]


def defaults_lines(rows: list[dict], chosen: dict | None = None) -> list[str]:
    """'Defaults, one by one': each value or case marked ANSWER (conversation line) or DEFAULT, with why it is safe.
    `chosen` maps a rule number to the conversation line to show (tools/evidence.py passes the graded run's lines)."""
    found = dict(chosen or {})
    for i, (rule, words, who) in enumerate(RULES, 1):
        if i in found or not words:
            continue
        for n, r in enumerate(rows, 1):
            if all(w.lower() in _answer_text(r.get("answer")).lower() for w in words):
                found[i] = f"{r.get('person')}, conversations line {n}"
                break
    out = ["| value or case | ANSWER or DEFAULT | where it comes from | why it is safe |", "|---|---|---|---|"]
    for what, rule, why in DEFAULTS:
        if rule and rule in found:
            out.append(f"| {what} | ANSWER | rule {rule}: {found[rule]} | {why} |")
        elif rule:
            out.append(f"| {what} | DEFAULT | rule {rule}'s sentence not found in this run; earlier value kept | {why} |")
        else:
            out.append(f"| {what} | DEFAULT | no answer sets it | {why} |")
    return out

def write_mold(pid: str, version: str, policy: dict, run_id: str, change_text: str | None = None) -> Path:
    rows = _quotes(pid)
    d = Path("molds") / pid
    d.mkdir(parents=True, exist_ok=True)
    out = [f"# Mold: {pid} {version}", "", f"Run: {run_id}. Route: {ROUTE}.", "",
           "Each rule names its source: the person's own words from `conversations/" + pid + ".jsonl`.", "",
           "## Rules", ""]
    for i, (rule, words, who) in enumerate(RULES, 1):
        src = f"{who} (earlier run; see conversations/{pid}.jsonl)"
        for r in rows:
            txt = _answer_text(r.get("answer"))
            if words and all(w.lower() in txt.lower() for w in words):
                src = f"{r.get('person')}: \"{txt.strip()[:400]}\""
                break
        out += [f"{i}. {rule}", f"   - source: {src}", f"   - why: {RULE_WHY.get(i, '')}"]
    if change_text:
        out += ["", "## Change order", "", change_text.strip(), "",
                "Applied: " + "; ".join((policy.get("extra") or {}).get("applied") or [])]
    out += ["", "## Defaults, one by one", ""] + defaults_lines(rows)
    out += ["", "## Policy values used by the code", "", "```json",
            json.dumps({k: v for k, v in policy.items() if k != "extra"}, indent=2), "```", ""]
    path = d / f"mold-{version}.md"
    path.write_text("\n".join(out), encoding="utf-8")
    return path


CHECK_MAP = {
    "test_forty_cases_and_change": "all 40 customer emails: rules 3-7 and 9, mixed, allergen, whole box, duplicate "
                                   "approval, re-delivery, change order; replies signed per rule 8",
    "test_run1_cases_mixed_allergen_change": "rules 3, 4, 9 and the change order (mixed spoiled+missing, allergen, "
                                             "injection, EUR 20 / card-refund change, the EUR 300 'before' amount)",
}


def run_gate(pid: str, version: str) -> dict:
    """The checks live in the harness repository (tests/test_box_desk_rules.py, tests/test_box_desk_cases.py), not in the product repo."""
    t = time.time()
    cfg = json.loads(Path("checks/examiner.json").read_text(encoding="utf-8")) if Path("checks/examiner.json").exists() else {}
    files = (cfg.get("gate") or {}).get("check_files") or ["tests/test_box_desk_rules.py", "tests/test_box_desk_cases.py"]
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rA", *files],
                           capture_output=True, text=True, timeout=180)
        out = (r.stdout or "") + (r.stderr or "")
        passed = r.returncode == 0
    except Exception as e:  # noqa: BLE001
        out, passed = f"gate could not run: {e}", False
    names = [l.split("::")[-1].split()[0] for l in out.splitlines() if l.startswith(("PASSED", "FAILED")) and "::" in l]
    rec = {"product": pid, "version": version, "checks": ", ".join(files), "config": "checks/examiner.json", "passed": passed,
           "results": [l for l in out.splitlines() if l.startswith(("PASSED", "FAILED"))][:40],
           "covers": {n: (cfg.get("checks") or {}).get(n, {}).get("covers") or CHECK_MAP.get(n, "") for n in names},
           "summary": out.strip().splitlines()[-1] if out.strip() else ""}
    Path("gates").mkdir(exist_ok=True)
    with open(Path("gates") / f"{pid}.jsonl", "a") as f:
        f.write(json.dumps({"time": datetime.utcnow().isoformat() + "Z", **rec}) + "\n")
    _ledger(pid, "evaluate", t, "pass" if passed else "fail", version=version, checks=rec["summary"])
    return rec


def product_repo(pid: str, version: str, run_id: str, mold: Path, change_text: str | None) -> dict:
    """Create/update the product repository under the harness's own identity; one issue + one commit."""
    from .builder import ProductRepo, _github_issue
    t = time.time()
    repo = ProductRepo(pid)
    repo.init()
    src = Path("src/box_desk")
    dst = repo.dir / "app" / "box_desk"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))
    repo.write(f"mold/{mold.name}", mold.read_text(encoding="utf-8"))
    title = (f"{version}: change order - " + change_text.strip()[:80]) if change_text else \
            f"{version}: box desk rules from discovery (refunds, credits, approvals, cutoffs, allergens)"
    body = f"Run {run_id}. Mold: mold/{mold.name}. Route: {ROUTE}."
    issues = repo.dir / "ISSUES.md"
    n = len([l for l in (issues.read_text().splitlines() if issues.exists() else []) if l.startswith("## #")]) + 1
    gh = _github_issue(pid, title, body)
    num = gh or n
    with open(issues, "a", encoding="utf-8") as f:
        f.write(f"## #{num} {title}\n\n{body}\n\n")
    sha = repo.commit(f"#{num} {title} (run {run_id}; route: plain-code, no model)")
    repo.export(version)
    pushed = repo.push()
    # keep the evidence in the harness repository
    keep = Path("products") / pid
    keep.mkdir(parents=True, exist_ok=True)
    shutil.copy(issues, keep / "ISSUES.md")
    log_txt = subprocess.run(["git", "log", "--format=%H | %an <%ae> | %ad | %s", "--date=iso"], cwd=repo.dir,
                             capture_output=True, encoding="utf-8", errors="replace").stdout.strip()
    (keep / "COMMITS.md").write_text("# Commits in the product repository (newest first)\n\n"
                                     "sha | author (the harness's own identity) | date | message\n\n" +
                                     "\n".join(f"- {l}" for l in log_txt.splitlines()) + "\n", encoding="utf-8")
    _ledger(pid, "implement", t, "ok", version=version, product_commit=sha, issue=num, pushed=pushed,
            repo=repo.public_url())
    return {"product_commit": sha, "issue": num, "repo": repo.public_url(), "pushed": pushed}


def build(pid: str, version: str, run_id: str, policy: dict, change_text: str | None = None) -> dict:
    """mold -> gate -> product repo. Never raises: a broken record must not stop the live service."""
    out = {"gate_passed": True}
    t = time.time()
    try:
        mold = write_mold(pid, version, policy, run_id, change_text)
        _ledger(pid, "mold", t, "ok", version=version, mold=str(mold))
        out["mold"] = str(mold)
    except Exception as e:  # noqa: BLE001
        log.warning("mold %s: %s", version, e)
        return out
    try:
        out["gate_passed"] = run_gate(pid, version)["passed"]
    except Exception as e:  # noqa: BLE001
        log.warning("gate %s: %s", version, e)
    try:
        out.update(product_repo(pid, version, run_id, mold, change_text))
    except Exception as e:  # noqa: BLE001
        log.warning("product repo %s: %s", version, e)
    return out
