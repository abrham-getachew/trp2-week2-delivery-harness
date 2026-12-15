"""The build pipeline end to end, offline: scripted 'models', fake world.

Proves the plumbing: discover -> mold -> hidden checks -> plan -> code -> gate (fail, feedback, fix) -> release,
that the builder never receives the checks, and that the released version serves a delivery.
"""
import asyncio
import json
import os

import pytest

from harness.llm import Usage

TOY_APP_BUGGY = '''
from .rules import decide

async def handle(ctx):
    if ctx.kind == "expense.submitted":
        p = ctx.payload
        d = decide(p["amount"])
        if d == "pay":
            await ctx.call("payouts_pay", employee_id=p["employee_id"], amount=p["amount"],
                           idempotency_key=f"{p['expense_id']}:pay")
            return {"status": "handled", "summary": "paid (R1)"}
        return {"status": "deferred", "summary": "needs approval (R2)"}
    return {"status": "rejected", "summary": "unknown kind"}
'''
TOY_RULES_BUGGY = "def decide(amount):\n    return 'pay' if amount <= 1000 else 'approve'\n"
TOY_RULES_FIXED = "def decide(amount):\n    return 'pay' if amount <= 100 else 'approve'\n"
TOY_APP_FIXED = TOY_APP_BUGGY.replace(
    'return {"status": "deferred", "summary": "needs approval (R2)"}',
    '''await ctx.call("chat_request_approval", amount=p["amount"], idempotency_key=f"{p['expense_id']}:appr")
        return {"status": "deferred", "summary": "needs approval (R2)"}''')

MOLD = {"product_name": "Expense desk", "summary": "Pays small expenses, asks approval for large ones.",
        "rules": [{"id": "R1", "text": "Expenses up to $100 inclusive are paid at once.", "source": "fin"},
                  {"id": "R2", "text": "Above $100: request approval, answer deferred.", "source": "DEFAULT: safe"}],
        "deliveries": [{"kind": "expense.submitted", "what_to_do": "decide and pay or ask approval"}],
        "read_fields": {}, "decisions": [{"decision": "rules in code", "reason": "repeatable"}]}
CHECKS = {"checks": [
    {"id": "C1", "rule": "R1", "safety": True,
     "delivery": {"kind": "expense.submitted", "virtual_now": "2026-12-18T09:00:00Z",
                  "payload": {"expense_id": "X1", "employee_id": "e1", "amount": 100}},
     "expect": {"status": "handled", "calls": [{"tool": "payouts_pay", "args": {"amount": 100}}], "repeat": True}},
    {"id": "C2", "rule": "R2", "safety": True,
     "delivery": {"kind": "expense.submitted", "virtual_now": "2026-12-18T09:00:00Z",
                  "payload": {"expense_id": "X2", "employee_id": "e1", "amount": 450}},
     "expect": {"status": "deferred", "calls": [{"tool": "chat_request_approval", "args": {"amount": 450}}],
                "no_calls": ["payouts_pay"]}},
]}


class ScriptedLLM:
    def __init__(self):
        self.coder_inputs = []
        self.rounds = 0

    def route(self, stage):
        return ("scripted", stage)

    async def chat_json(self, stage, messages, max_tokens=0):
        u = Usage(10, 10, 0.0, 1, {"scripted:" + stage})
        if stage == "discover":
            return {"questions": [{"person": "fin", "question": "What is the auto-pay limit?"}]}, u
        if stage == "mold":
            return dict(MOLD), u
        if stage == "examine":
            return json.loads(json.dumps(CHECKS)), u
        if stage == "plan":
            return {"issues": [{"title": "Rules", "body": "R1 R2"}, {"title": "Handler", "body": ""}]}, u
        raise AssertionError(stage)

    async def chat(self, stage, messages, want_json=False, max_tokens=0):
        assert stage == "implement"
        u = Usage(10, 10, 0.0, 1, {"scripted:implement"})
        self.coder_inputs.append(messages[-1]["content"])
        self.rounds += 1
        if self.rounds == 1:
            return ("COMMIT: first try\n=== FILE: app/main.py ===\n" + TOY_APP_BUGGY +
                    "\n=== END FILE ===\n=== FILE: app/rules.py ===\n" + TOY_RULES_BUGGY + "\n=== END FILE ===\n"), u
        # round 2: JSON with a raw newline inside a string (what broke the real run) is still read
        import json as _j
        return ('{"files": {"app/main.py": ' + _j.dumps(TOY_APP_FIXED) + ', "app/rules.py": "' +
                TOY_RULES_FIXED.replace("\n", "\n") + '"}, "commit_message": "fix"}'), u


class FakeFactoryWorld:
    def __init__(self):
        self._schemas = {"payouts_pay": {"properties": {"employee_id": {}, "amount": {}, "idempotency_key": {}}},
                         "chat_request_approval": {"properties": {"amount": {}, "idempotency_key": {}}}}
        self.calls = []

    async def call(self, tool, retries=0, **args):
        self.calls.append(tool)
        if tool == "view":
            return {"people": [{"persona_id": "fin", "role": "finance"}]}
        if tool == "ask_person":
            return "Up to $100 is paid at once."
        return {"ok": True}


def test_build_pipeline(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("WORKDIR", str(tmp_path / "work"))
    import importlib
    import harness.builder as builder
    importlib.reload(builder)

    async def go():
        llm, fw = ScriptedLLM(), FakeFactoryWorld()
        b = builder.Builder("acme-app", {"order_id": "O1", "run_id": "R1", "request_text": "expense desk",
                                         "client_name": "Acme"}, llm, fw)
        await b.discover()
        mold = await b.mold("v1")
        checks = await b.examine(mold, "v1")
        issues = await b.plan(mold, "v1")
        gate = await b.implement_and_gate(mold, checks, issues, "v1")
        assert gate["passed"] and gate["round"] == 2           # failed once, fixed from feedback
        # the builder never saw the checks: no check id, no expected amount 450 in its inputs
        assert not any("C2" in s or "chk-" in s for s in llm.coder_inputs)
        assert "rule R2" in llm.coder_inputs[1]                 # but it got the failure summary
        rel = await b.release("v1", gate)
        assert rel["commit_sha"] and os.path.exists(rel["dir"])
        # the checks live outside the product repo
        assert not list((tmp_path / "work" / "products" / "acme-app").rglob("checks-*.json"))
        # every commit names its run
        log = b.repo.git("log", "--format=%s")
        assert all("run R1" in line or "Create product" in line for line in log.splitlines())
        # the released version serves a delivery
        from harness.runtime import GeneratedApp
        from harness.store import Store
        from harness.checks import FakeWorld
        live = FakeWorld({})
        app = GeneratedApp("acme-app", "v1", rel["dir"], live, Store(tmp_path / "db.sqlite"), None)
        res = await app.handle("expense.submitted", {"expense_id": "Z", "employee_id": "e", "amount": 20},
                               "2026-12-18T09:00:00Z", "r1")
        assert res["status"] == "handled" and live.calls[0]["tool"] == "payouts_pay"
        # mutation report exists
        assert list((tmp_path / "gates").glob("*mutation.json"))
        rows = [json.loads(l) for l in open("ledger/ledger.jsonl")]
        assert {"discover", "mold", "examine", "plan", "implement", "evaluate", "release"} <= {r["stage"] for r in rows}

    asyncio.run(go())
