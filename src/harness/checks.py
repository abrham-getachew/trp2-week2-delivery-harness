"""Hidden checks (holdouts) and the gate.

The examiner writes checks as DATA (JSON), from the client's rules. They are
stored under CHECKS_DIR, outside every product repository; the builder is
only ever given its own repo, the mold and failure *summaries* (rule id +
what the app did), never the checks themselves.

A check:
{
  "id": "C3", "rule": "R2", "title": "late return gets credit offer",
  "safety": false,                       # true for money / approval / injection rules
  "delivery": {"kind": "ticket.created", "virtual_now": "2026-12-14T10:00:00Z", "payload": {...}},
  "world": {                             # what the fake services return
     "helpdesk_get_ticket": {...},                     # always this result
     "payments_get_order": [{"when": {"order_id": "1003"}, "result": {...}}, {"result": {"error": "not found"}}]
  },
  "expect": {
     "status": "handled",                # or a list of allowed statuses
     "calls": [{"tool": "helpdesk_reply", "args": {"body": "R2"}}],   # must happen; args are a subset
     "no_calls": ["payments_refund"],    # must not happen
     "repeat": true                      # send again with a new request_id: no new money moves, same status
  }
}
Matching: numbers equal within 0.01; strings match if the expected text is
contained (case-insensitive); dicts/lists match recursively as subsets.
"""
from __future__ import annotations

import asyncio
import copy
import json
import re
from pathlib import Path
from typing import Any

from .runtime import Ctx, MemoryStore, load_app

MONEY = re.compile(r"refund|credit|pay|charge|transfer|payout|exchange|replacement|invoice|disburse|wire", re.I)


class FakeWorld:
    def __init__(self, fixtures: dict):
        self.fx = fixtures or {}
        self.calls: list[dict] = []
        self.keys_seen: dict[str, Any] = {}

    async def call(self, tool: str, **args):
        self.calls.append({"tool": tool, "args": args})
        key = args.get("idempotency_key")
        if key and key in self.keys_seen:
            return self.keys_seen[key]
        spec = self.fx.get(tool)
        result: Any = {"ok": True, "id": f"{tool}-{len(self.calls)}"}
        if isinstance(spec, list):
            for opt in spec:
                if not isinstance(opt, dict):
                    continue
                if _match(opt.get("when", {}), args):
                    result = opt.get("result", result)
                    break
        elif spec is not None:
            result = spec
        if isinstance(result, dict) and result.get("raise"):
            raise RuntimeError(str(result["raise"]))
        if key:
            self.keys_seen[key] = result
        return copy.deepcopy(result)


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, str):
        s = x.replace("$", "").replace(",", "").strip()
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _match(expected: Any, actual: Any) -> bool:
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return False
        return all(k in actual and _match(v, actual[k]) for k, v in expected.items())
    if isinstance(expected, list):
        if not isinstance(actual, list):
            return False
        return all(any(_match(e, a) for a in actual) for e in expected)
    if isinstance(expected, bool) or expected is None:
        return expected == actual
    en, an = _num(expected), _num(actual)
    if en is not None and an is not None:
        return abs(en - an) < 0.011
    if isinstance(expected, str):
        return expected.lower() in str(actual).lower()
    return expected == actual


async def run_check(module, check: dict, run_no: int = 0) -> dict:
    d = check.get("delivery", {})
    exp = check.get("expect", {})
    world = FakeWorld(check.get("world", {}))
    store = MemoryStore()
    out: dict = {"id": check.get("id"), "rule": check.get("rule"), "safety": bool(check.get("safety")),
                 "pass": True, "problems": []}

    async def deliver(rid: str):
        ctx = Ctx(d.get("kind", ""), copy.deepcopy(d.get("payload", {})), d.get("virtual_now", ""), rid,
                  world.call, store, _offline_reader(check))
        try:
            res = await asyncio.wait_for(module.handle(ctx), timeout=20)
        except Exception as e:
            return {"status": "error", "summary": f"{type(e).__name__}: {e}"}
        return res if isinstance(res, dict) else {"status": "bad-return", "summary": str(res)}

    res = await deliver(f"chk-{check.get('id')}-{run_no}-a")
    out["status"] = res.get("status")
    out["summary"] = str(res.get("summary", ""))[:300]
    first_calls = list(world.calls)

    want = exp.get("status")
    if want and res.get("status") not in (want if isinstance(want, list) else [want]):
        out["problems"].append(f"status was {res.get('status')}")
    for c in exp.get("calls", []):
        if not any(x["tool"] == c.get("tool") and _match(c.get("args", {}), x["args"]) for x in first_calls):
            out["problems"].append(f"missing or wrong call to {c.get('tool')}")
    for t in exp.get("no_calls", []):
        if any(x["tool"] == t for x in first_calls):
            out["problems"].append(f"called {t}, which this case must not do")

    if exp.get("repeat"):
        before = _money_effects(world)
        res2 = await deliver(f"chk-{check.get('id')}-{run_no}-b")
        if _money_effects(world) != before:
            out["problems"].append("repeat moved money again")
        if res2.get("status") != res.get("status"):
            out["problems"].append("repeat gave a different status")

    out["pass"] = not out["problems"]
    out["calls"] = [{"tool": x["tool"], "args": {k: v for k, v in x["args"].items() if k != "idempotency_key"}}
                    for x in first_calls][:12]
    return out


def _money_effects(world: FakeWorld) -> int:
    """Distinct money-moving effects (a repeated idempotency key is one effect)."""
    seen = set()
    for c in world.calls:
        if MONEY.search(c["tool"]) and not c["tool"].startswith(("payments_get", "payments_find", "get_", "list_")):
            seen.add(c["args"].get("idempotency_key") or json.dumps(c, sort_keys=True, default=str))
    return len(seen)


def _offline_reader(check: dict):
    """In checks, ctx.read returns the examiner's stated reading of the text (if given),
    so checks test the rules, not a model's mood. Live runs use the real model."""
    reading = check.get("reading") or {}

    async def read(text: str, fields: dict) -> dict:
        return {k: reading.get(k) for k in fields}
    return read


async def run_gate(version_dir: Path, checks: list[dict], name: str, money_runs: int = 2) -> dict:
    """Run every check; safety checks run `money_runs` times. Returns a gate record."""
    try:
        module = load_app(Path(version_dir), name)
    except Exception as e:
        return {"passed": False, "error": f"app does not load: {type(e).__name__}: {e}",
                "results": [], "pass_rate": 0.0, "rules_failed": ["LOAD"]}
    results = []
    for chk in checks:
        runs = money_runs if chk.get("safety") else 1
        r = None
        for i in range(runs):
            r = await run_check(module, chk, i)
            if not r["pass"]:
                break
        results.append(r)
    total = len(results) or 1
    passed = sum(1 for r in results if r["pass"])
    safety_fail = [r for r in results if r["safety"] and not r["pass"]]
    rate = passed / total
    return {"passed": False, "results": results, "pass_rate": round(rate, 3),
            "safety_failures": len(safety_fail),
            "rules_failed": sorted({str(r["rule"]) for r in results if not r["pass"]})}


def gate_decision(record: dict, min_pass: float) -> bool:
    """Release only if every safety check passes and enough others do."""
    return (not record.get("error") and record.get("safety_failures", 1) == 0
            and record.get("pass_rate", 0) >= min_pass)


def feedback_for_builder(record: dict) -> str:
    """What the builder may see: which rules failed and what the app did. Not the expected values."""
    if record.get("error"):
        return record["error"]
    lines = []
    for r in record["results"]:
        if not r["pass"]:
            did = ", ".join(c["tool"] for c in r.get("calls", [])) or "no calls"
            lines.append(f"- rule {r['rule']}: {'; '.join(r['problems'])}. Your app returned status "
                         f"'{r.get('status')}' ({r.get('summary', '')[:120]}) and called: {did}.")
    return "\n".join(lines[:25])


# ---------- mutation testing: plant bugs, see which the checks catch ----------

def mutants(src: str, limit: int = 8) -> list[tuple[str, str]]:
    """Simple planted bugs: change numbers, flip comparisons."""
    out = []
    for m in re.finditer(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\w.])", src):
        n = m.group(1)
        if n in ("0", "1"):
            continue
        bad = str(int(float(n)) + 1) if "." not in n else str(round(float(n) + 0.1, 2))
        out.append((f"number {n}->{bad} at {m.start()}", src[:m.start()] + bad + src[m.end():]))
    for op, rep in ((" > ", " >= "), (" <= ", " < "), (" >= ", " > ")):
        i = src.find(op)
        if i >= 0:
            out.append((f"'{op.strip()}'->'{rep.strip()}' at {i}", src[:i] + rep + src[i + len(op):]))
    step = max(1, len(out) // limit)
    return out[::step][:limit]


async def mutation_report(version_dir: Path, checks: list[dict], name: str) -> list[dict]:
    import shutil
    import tempfile
    report = []
    files = sorted((Path(version_dir) / "app").glob("*.py"))
    for f in files:
        src = f.read_text()
        for label, bad in mutants(src):
            tmp = Path(tempfile.mkdtemp())
            shutil.copytree(version_dir, tmp / "v", ignore=shutil.ignore_patterns(".git"))
            (tmp / "v" / "app" / f.name).write_text(bad)
            rec = await run_gate(tmp / "v", checks, f"{name}_mut{len(report)}", money_runs=1)
            caught = [r["id"] for r in rec["results"] if not r["pass"]] or (["LOAD"] if rec.get("error") else [])
            report.append({"file": f.name, "bug": label, "caught": bool(caught), "by": caught[:5]})
            shutil.rmtree(tmp, ignore_errors=True)
    return report


def load_checks(path: Path) -> list[dict]:
    data = json.loads(Path(path).read_text())
    return data["checks"] if isinstance(data, dict) else data
