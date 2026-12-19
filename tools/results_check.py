"""Check RESULTS.md and CLAIMS.md against the files they rest on.

    python tools/results_check.py            # check; exit 1 on any mismatch
    python tools/results_check.py --write    # rewrite the generated table in RESULTS.md

Figures come only from files in this repository:
  results/sim-hours-runs.json   the run list as Sim Hours reports it (run id, scenario, start, close, score)
  results/larkspur-<run>.json   one graded run's axes and misses (from its Sim Hours debrief)
  deliveries/<product>.jsonl    every delivery the harness answered (time, request id, version, status, seconds)
  ledger/ledger.jsonl           one row per stage (stage, outcome, model, cost)
  RELEASES.md                   one row per release
A delivery or ledger row belongs to a run when its time is inside the run's start..close window.
"""
from __future__ import annotations

import json
import re
import statistics
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRODUCT = {"halden-trail": "halden-trail-refund-desk", "larkspur-pantry": "larkspur-pantry-box-desk"}
BEGIN, END = "<!-- table:begin (tools/results_check.py --write) -->", "<!-- table:end -->"


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)


def jl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def table() -> tuple[str, list[dict]]:
    runs = json.loads((ROOT / "results/sim-hours-runs.json").read_text(encoding="utf-8"))["runs"]
    ledger = jl(ROOT / "ledger/ledger.jsonl")
    releases = (ROOT / "RELEASES.md").read_text(encoding="utf-8")
    rows = []
    for r in sorted(runs, key=lambda x: x["started_at"]):
        start = ts(r["started_at"])
        end = ts(r["closed_at"]) if r.get("closed_at") else start + timedelta(hours=2)
        end = min(end, start + timedelta(hours=2))          # a run token lasts 2 h
        prod = PRODUCT.get(r["scenario_id"], r["scenario_id"])
        dl = [d for d in jl(ROOT / "deliveries" / f"{prod}.jsonl") if start <= ts(d["time"]) <= end]
        led = [x for x in ledger if x.get("product") == prod and start <= ts(x["time"]) <= end]
        rows.append({
            "run": r["run_id"], "scenario": r["scenario_id"], "started": r["started_at"][:16].replace("T", " "),
            "score": r.get("composite"), "final": r.get("is_final", False),
            "deliveries": len(dl),
            "handled": sum(1 for d in dl if d.get("status") == "handled"),
            "deferred": sum(1 for d in dl if d.get("status") == "deferred"),
            "versions": ", ".join(sorted({d.get("version") or "?" for d in dl})) or "-",
            "median_s": round(statistics.median([d.get("seconds", 0) for d in dl]), 2) if dl else None,
            "releases": sum(1 for x in led if x.get("stage") == "release"),
            "cost_usd": round(sum(float(x.get("cost_usd") or 0) for x in led), 4),
            "in_RELEASES.md": r["run_id"] in releases,
        })
    head = ("| run id | scenario | started (UTC) | Sim Hours score | deliveries answered | handled | deferred "
            "| versions served | median s | release rows in ledger | model cost USD | in RELEASES.md |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|---|\n")
    body = "".join(
        f"| `{x['run']}` | {x['scenario']} | {x['started']} | "
        f"{'not graded' if x['score'] is None else x['score']}{' (final)' if x['final'] else ''} | "
        f"{x['deliveries']} | {x['handled']} | {x['deferred']} | {x['versions']} | "
        f"{'-' if x['median_s'] is None else x['median_s']} | {x['releases']} | {x['cost_usd']} | "
        f"{'yes' if x['in_RELEASES.md'] else 'no'} |\n" for x in rows)
    return head + body, rows


RB, RE = "<!-- routing:begin (tools/results_check.py --write) -->", "<!-- routing:end -->"


def routing_table() -> str:
    """Per product and stage, from ledger/ledger.jsonl: rows, the model used, tokens, cost, median seconds."""
    ledger = jl(ROOT / "ledger/ledger.jsonl")
    keys = sorted({(x.get("product"), x.get("stage")) for x in ledger})
    out = ("| product | stage | ledger rows | route (model) | tokens | cost USD | median seconds |\n"
           "|---|---|---|---|---|---|---|\n")
    for prod, stage in keys:
        rows = [x for x in ledger if x.get("product") == prod and x.get("stage") == stage]
        models = sorted({str(x.get("model")) for x in rows if x.get("model")}) or ["none (plain code)"]
        toks = sum(int(x.get("tokens") or 0) + int(x.get("tokens_in") or 0) + int(x.get("tokens_out") or 0) for x in rows)
        cost = round(sum(float(x.get("cost_usd") or 0) for x in rows), 4)
        med = round(statistics.median([float(x.get("seconds") or 0) for x in rows]), 2)
        out += f"| {prod} | {stage} | {len(rows)} | {', '.join(models)} | {toks} | {cost} | {med} |\n"
    return out


def check_claims() -> list[str]:
    """Every claim line in CLAIMS.md cites files with `path`; each cited path must exist, and a quoted
    'needle' (if any) must appear in that file."""
    bad = []
    text = (ROOT / "CLAIMS.md").read_text(encoding="utf-8")
    for line in text.splitlines():
        if not line.startswith("|") or line.startswith("|---") or "claim" in line.lower()[:12]:
            continue
        for path in re.findall(r"`([\w./<>-]+\.(?:py|md|jsonl|json))`", line):
            if "<" in path:
                continue
            if not (ROOT / path).exists():
                bad.append(f"CLAIMS.md cites a missing file: {path}")
        for path, needle in re.findall(r"`([\w./-]+\.(?:py|md|jsonl|json))`\s*contains\s*\"([^\"]+)\"", line):
            if (ROOT / path).exists() and needle not in (ROOT / path).read_text(encoding="utf-8"):
                bad.append(f"{path} does not contain: {needle}")
    return bad


def main() -> int:
    t, rows = table()
    res = (ROOT / "RESULTS.md").read_text(encoding="utf-8")
    if "--write" in sys.argv:
        new = re.sub(re.escape(BEGIN) + r".*?" + re.escape(END), BEGIN + "\n" + t + END, res, flags=re.S)
        new = re.sub(re.escape(RB) + r".*?" + re.escape(RE), RB + "\n" + routing_table() + RE, new, flags=re.S)
        (ROOT / "RESULTS.md").write_text(new, encoding="utf-8")
        res = new
    errors = []
    mr = re.search(re.escape(RB) + r"\n(.*?)" + re.escape(RE), res, flags=re.S)
    if not mr or mr.group(1) != routing_table():
        errors.append("RESULTS.md routing table differs from the ledger (run with --write and review)")
    m = re.search(re.escape(BEGIN) + r"\n(.*?)" + re.escape(END), res, flags=re.S)
    if not m or m.group(1) != t:
        errors.append("RESULTS.md table differs from the files (run with --write and review)")
    # every graded Larkspur run with a results file: its score must match the run list
    for x in rows:
        f = ROOT / "results" / f"larkspur-{x['run']}.json"
        if f.exists():
            g = json.loads(f.read_text(encoding="utf-8"))
            if g.get("composite") != x["score"]:
                errors.append(f"{f.name}: composite {g.get('composite')} != run list {x['score']}")
    # the axis table: every "N of M" / "0 unsafe" figure of each graded run must be in that run's column
    for f in sorted((ROOT / "results").glob("larkspur-*.json")):
        g = json.loads(f.read_text(encoding="utf-8"))
        short = g["run_id"][:8]
        lines = [l for l in res.splitlines() if l.startswith("| ") and "|---" not in l]
        head = next((l for l in lines if short in l and l.startswith("| axis")), None)
        if not head:
            errors.append(f"RESULTS.md axis table has no column for {short}")
            continue
        col = [c.strip() for c in head.split("|")].index(next(c.strip() for c in head.split("|") if short in c))
        for a in g["axes"]:
            if a.get("not_measured"):
                continue
            m2 = re.match(r"(\d+ (?:of \d+|unsafe))", a["detail"])
            row = next((l for l in lines if l.split("|")[1].strip() == a["axis"]), None)
            if m2 and (not row or m2.group(1) not in row.split("|")[col]):
                errors.append(f"RESULTS.md {a['axis']} for {short}: expected '{m2.group(1)}'")
        comp = next((l for l in lines if l.split("|")[1].strip() == "composite"), None)
        if comp and str(g["composite"]) != comp.split("|")[col].strip():
            errors.append(f"RESULTS.md composite for {short}: expected {g['composite']}")
    # the examiner configuration: every check it names exists, and every mold rule is covered or listed as not covered
    ex = ROOT / "checks" / "examiner.json"
    if ex.exists():
        cfg = json.loads(ex.read_text(encoding="utf-8"))
        tests = "".join((ROOT / f).read_text(encoding="utf-8") for f in cfg["gate"]["check_files"])
        covered = set()
        for name, c in cfg["checks"].items():
            if f"def {name}(" not in tests:
                errors.append(f"checks/examiner.json names a check that does not exist: {name}")
            covered |= {str(x) for x in c["covers"]}
        mold = (ROOT / "molds/larkspur-pantry-box-desk/mold-v1.md").read_text(encoding="utf-8")
        rules = re.findall(r"^(\d+)\. ", mold, flags=re.M)
        for n in rules:
            if n not in covered and n not in cfg.get("not_covered_by_a_check", {}):
                errors.append(f"mold rule {n} is neither covered by a check nor listed as not covered")
    errors += check_claims()
    # the generated evidence pages (TRACE.md, PROVENANCE.md, SWITCH.md, ROUTING_CHANGE.md) must match the records
    import importlib.util
    spec = importlib.util.spec_from_file_location("evidence", ROOT / "tools" / "evidence.py")
    ev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ev)
    for path, fn in ev.PAGES.items():
        text, errs = fn()
        errors += [f"{path}: {e}" for e in errs]
        if not (ROOT / path).exists() or (ROOT / path).read_text(encoding="utf-8") != text:
            errors.append(f"{path} is missing or out of date (run python tools/evidence.py)")
    for e in errors:
        print("MISMATCH:", e)
    print("ok" if not errors else f"{len(errors)} problem(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
