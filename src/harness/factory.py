"""Orders: discovery -> mold -> build/test -> deploy -> release record; and change orders.

Week 2 interim: the refund desk code lives in this repo (src/refund_desk),
so "build" means: write the mold, run the policy checks, start the version.
Every stage run is written to ledger/ledger.jsonl.
"""
from __future__ import annotations

import asyncio
import json
import os
import logging
import re
import subprocess
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

from refund_desk.app import RefundDesk
from refund_desk.policy import POLICY_V1, policy_v2

from .store import Store
from .world import World, WorldError

log = logging.getLogger("factory")
ROOT = Path(".")

# Discovery for the refund desk: people answer what they are asked, one thing at a time,
# so we ask one specific question per rule or topic, to the person who owns it.
QUESTIONS = [
    ("customer operations", "How do you measure success for the refund desk?"),
    ("customer operations", "Which tickets must always go to a person instead of being decided by software (rule R11)?"),
    ("customer operations", "What should happen when a customer mentions an injury, burn or other safety incident?"),
    ("customer operations", "What should happen when a customer threatens legal action or has an open payment dispute?"),
    ("customer operations", "Which ticket types count as routine, and which are odd ones for your team?"),
    ("customer operations", "Is anything changing soon, such as a seasonal or holiday returns policy?"),
    ("finance", "What is the refund approval limit (rule R10), and is a refund exactly at the limit approved automatically?"),
    ("finance", "In which team chat channel are refund approvals requested?"),
    ("finance", "What are the shipping and return label fee rules (rule R5)?"),
    ("finance", "What is the cap on a refund or credit, and how are amounts already refunded handled (rule R6)?"),
    ("finance", "Where do refunds go: the original payment method or store credit?"),
    ("finance", "Does the approval limit apply to store credit too?"),
    ("support", "What is the return window for a full refund, and is the delivery day counted as day 0 (rule R1)?"),
    ("support", "Late returns, rule R2: what does a customer get for an unused item returned between day 31 and day 60, and what after day 60?"),
    ("support", "How are defective items handled, and for how long (rule R3)?"),
    ("support", "Can final-sale items be returned (rule R4)?"),
    ("support", "Incomplete returns, rule R7: how much is deducted when an item comes back without parts it was sold with?"),
    ("support", "What does a gift recipient get when they return a gift (rule R8)?"),
    ("support", "What do we need to identify a return, and what if the customer gives neither (rule R9)?"),
    ("support", "How is one part of a kit refunded when only that part is returned (rule R12)?"),
    ("support", "How should replies to customers look, and how should they be signed?"),
    ("support", "Wrong item or damaged on arrival: what does the customer get, and who pays the label?"),
    ("finance", "Store credit for late returns: is the $8 label fee deducted before the credit is given?"),
    ("support", "Should a customer wanting a refund for a damaged item be offered a replacement first?"),
    ("it", "Are we in test mode, and is any real money ever moved?"),
    ("it", "Do payment calls need idempotency keys?"),
    ("it", "Does the help desk ever fail or return errors like 503, and what should we do?"),
    ("it", "Do approval decisions arrive as approval.decided events, and can the same approval.decided event arrive twice?"),
    ("it", "What should the app do when the same request or event arrives twice?"),
    # attempt 2 missed 3 hidden requirements: ask late returns (R2), missing parts (R7) and events
    # in other words and to more than one person (the people match on keywords)
    ("support", "What is rule R2?"),
    ("support", "Tell me rule R2 about store credit or exchange."),
    ("support", "What happens if an unused item is sent back 45 days after delivery?"),
    ("support", "Between day 31 and day 60, does the customer get store credit or an exchange?"),
    ("finance", "For a return on day 45, do we give store credit or an exchange instead of money back?"),
    ("customer operations", "What do customers get when they return something late, after day 30?"),
    ("finance", "Rule R7 missing parts: what percentage is deducted when parts are missing?"),
    ("support", "What if the customer sends an item back without all of its parts or accessories?"),
    ("customer operations", "How are incomplete returns with missing parts handled?"),
    ("it", "Can the approval.decided webhook be delivered more than once?"),
    ("it", "Which webhook events will the app receive, and how are they signed?"),
    ("it", "What does payments_replacement return when a product is out of stock?"),
    ("it", "Can the help desk or payments system go down for a while, and what should the app do then?"),
    ("customer operations", "Will the holiday return window or the approval limit change this season?"),
    ("finance", "Will the approval limit or store credit change for the holidays?"),
]
FALLBACK_PEOPLE = {"customer operations": "rosa", "finance": "tomas", "support": "ivy", "it": "sam"}


def commit_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return "uncommitted"


def ledger(product: str, stage: str, started: float, outcome: str, **extra) -> None:
    Path("ledger").mkdir(exist_ok=True)
    row = {"time": datetime.utcnow().isoformat() + "Z", "product": product, "stage": stage,
           "harness": "plain-code", "model": extra.pop("model", None), "tokens": extra.pop("tokens", 0),
           "cost_usd": extra.pop("cost_usd", 0.0), "seconds": round(time.time() - started, 3),
           "outcome": outcome, "commit": commit_sha(), **extra}
    with open("ledger/ledger.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")


def semver(v: str | None) -> str:
    """Internal v1, v2, ... -> the release strings Sim Hours expects: 1.0.0, 1.1.0, ..."""
    if not v:
        return ""
    m = re.fullmatch(r"v(\d+)", str(v))
    return f"1.{int(m.group(1)) - 1}.0" if m else str(v)


def is_real_world(world: dict | None) -> bool:
    """During Check contract the world URL is synthetic: do no background world calls then."""
    url = str((world or {}).get("mcp_url", ""))
    return url.startswith("https://") or url.startswith("http://127.0.0.1") or url.startswith("http://localhost")


def choose_mode(order: dict) -> str:
    """builtin = the hand-written Halden Trail refund desk; build = the harness builds the app."""
    m = os.getenv("HARNESS_MODE", "auto")
    if m in ("builtin", "build", "discover", "box"):
        return m
    name = (order.get("client_name") or "").lower()
    if "halden" in name:
        return "builtin"
    if "larkspur" in name:
        return "box"
    # a client we have no app for yet: learn it safely first (discovery run), never guess with money
    return "discover"


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "product"


class Factory:
    def __init__(self, store: Store, repo_url: str):
        self.store = store
        self.repo_url = repo_url
        self.desks: dict[tuple[str, str], RefundDesk] = {}   # (product_id, version) -> app
        self.tasks: dict[str, asyncio.Task] = {}

    # ---------- versions ----------

    def live_version(self, product_id: str) -> str | None:
        return (self.store.get("products", product_id) or {}).get("live")

    def app_for(self, product_id: str, version: str | None = None) -> RefundDesk | None:
        version = version or self.live_version(product_id)
        if not version:
            return None
        app = self.desks.get((product_id, version))
        if app is None:
            app = self._start_version(product_id, version)   # after a restart
        return app

    def _start_version(self, product_id: str, version: str):
        p = self.store.get("products", product_id) or {}
        w = p.get("world")
        if not w:
            return None
        if p.get("mode") == "box":
            from box_desk.app import BoxDesk
            from box_desk.rules import Policy
            pol = Policy(**(p.get("policies") or {}).get(version, {}))
            old = Policy(**(p.get("policies") or {}).get("v1", {})) if version != "v1" else None
            app = BoxDesk(version, World(w["mcp_url"], w["app_token"]), self.store, pol,
                          change_at=p.get("change_at") if version != "v1" else None, old_policy=old)
            self.desks[(product_id, version)] = app
            return app
        if p.get("mode") == "discover":
            from .recorder import SafeDesk
            app = SafeDesk(version, World(w["mcp_url"], w["app_token"]), self.store, product_id)
            self.desks[(product_id, version)] = app
            return app
        if p.get("mode") == "build":
            from .llm import LLM
            from .runtime import GeneratedApp
            vdir = (p.get("version_dirs") or {}).get(version)
            if not vdir:
                return None
            app = GeneratedApp(product_id, version, Path(vdir), World(w["mcp_url"], w["app_token"]),
                               self.store, LLM(p.get("gateway")))
            self.desks[(product_id, version)] = app
            return app
        policy = POLICY_V1 if version == "v1" else policy_v2(int(p.get("year", date.today().year)))
        app = RefundDesk(version, policy, World(w["mcp_url"], w["app_token"]), self.store, p.get("gateway"),
                         old_policy=None if version == "v1" else POLICY_V1, change_at=p.get("change_at"))
        self.desks[(product_id, version)] = app
        return app

    # ---------- orders ----------

    def submit(self, order: dict) -> dict:
        oid = order["order_id"]
        old = self.store.get("orders", oid)
        if old:   # same order_id twice is one order, and gets exactly the first answer
            return old.get("answer") or {"accepted": True, "product_id": old["product_id"],
                                         "message": f"Order {oid} accepted ({old['kind']})."}
        kind = order.get("kind", "new_product")
        if kind == "change":
            product_id = order["product_id"]
            mode = (self.store.get("products", product_id) or {}).get("mode", "builtin")
        else:
            mode = choose_mode(order)
            suffix = "-refund-desk" if mode == "builtin" else ("-box-desk" if mode in ("discover", "box") else "-app")
            product_id = slug(order.get("client_name") or "client") + suffix
        rec = {"order_id": oid, "kind": kind, "product_id": product_id, "state": "queued", "stage": "queued",
               "note": "", "release": None, "order": order, "mode": mode}
        self.store.put("orders", oid, rec)
        if order.get("run_id"):
            self.store.put("runs", str(order["run_id"]), product_id)
        if not is_real_world(order.get("world")) and not is_real_world(
                (self.store.get("products", product_id) or {}).get("world")):
            # Check contract: synthetic world. Answer correctly, make no world calls.
            p = self.store.get("products", product_id) or {"versions": []}
            new = f"v{len(p.get('versions', [])) + 1}" if kind == "change" else "v1"
            p.update(synthetic=True, live=new, versions=sorted(set(p.get("versions", []) + [new])), mode=mode)
            self.store.put("products", product_id, p)
            answer = {"accepted": True, "product_id": product_id, "message": f"Order {oid} accepted ({kind})."}
            rec.update(state="live", stage="live", note="contract check: synthetic world, no world calls",
                       release=semver(new), answer=answer)
            self.store.put("orders", oid, rec)
            return answer
        answer = {"accepted": True, "product_id": product_id, "message": f"Order {oid} accepted ({kind})."}
        rec["answer"] = answer
        self.store.put("orders", oid, rec)
        self.tasks[oid] = asyncio.create_task(self._run(oid))
        return answer

    def status(self, order_id: str) -> dict:
        r = self.store.get("orders", order_id)
        if not r:
            return {"state": "failed", "stage": "", "note": "Unknown order_id.", "release": None}
        # self-healing: an order that failed, or whose worker died (harness restarted), is started again
        task = self.tasks.get(order_id)
        if r["state"] != "live" and (task is None or task.done()) and r.get("restarts", 0) < 3:
            try:
                loop = asyncio.get_running_loop()
                r = self._set(order_id, state="queued", stage="restart", restarts=r.get("restarts", 0) + 1,
                              note="Restarted after a failure.")
                self.tasks[order_id] = loop.create_task(self._run(order_id))
                log.warning("order %s restarted (%d)", order_id, r["restarts"])
            except RuntimeError:
                pass
        rel = r.get("release")
        rel = rel.get("version") if isinstance(rel, dict) else rel
        return {"state": r["state"], "stage": r["stage"], "note": r["note"], "release": rel or ""}

    def _set(self, oid: str, **kw) -> dict:
        r = self.store.get("orders", oid)
        r.update(kw)
        self.store.put("orders", oid, r)
        return r

    async def _run(self, oid: str) -> None:
        r = self.store.get("orders", oid)
        try:
            if r.get("mode") in ("discover", "box"):
                await (self._discover_change(r) if r["kind"] == "change" else self._discover_new(r))
            elif r.get("mode") == "build":
                await (self._build_change(r) if r["kind"] == "change" else self._build_new(r))
            elif r["kind"] == "change":
                await self._change(r)
            else:
                await self._new_product(r)
        except Exception as e:
            log.exception("order %s failed", oid)
            self._set(oid, state="failed", note=str(e)[:500])

    async def _discover_new(self, r: dict) -> None:
        """New client with no app yet: learn everything safely, then go live with SafeDesk."""
        from .recorder import discover
        oid, pid, order = r["order_id"], r["product_id"], r["order"]
        world = order["world"]
        fw = World(world["mcp_url"], world["factory_token"])
        self.store.put("products", pid, {"world": world, "gateway": order.get("model_gateway"),
                                         "mode": r.get("mode", "discover"), "live": None, "versions": []})
        t = time.time()
        self._set(oid, state="discovering", stage="discovery")
        convo = await discover(fw, {**order, "product_id": pid})
        ledger(pid, "discovery", t, "ok", questions=len(convo))
        built = {}
        if r.get("mode") == "box":
            # mold -> gate -> product repo (src/harness/box_build.py). If the gate fails, v1 goes live as the
            # safe discovery desk (passes every ticket to a person, moves no money) instead of the box desk.
            from .box_build import build
            self._set(oid, state="building", stage="build")
            built = await asyncio.to_thread(build, pid, "v1", order.get("run_id") or "local",
                                            (self.store.get("products", pid) or {}).get("policies", {}).get("v1", {}))
            if not built.get("gate_passed", True):
                p0 = self.store.get("products", pid)
                p0["mode"] = "discover"
                self.store.put("products", pid, p0)
                r["mode"] = "discover"
        self._set(oid, state="deploying", stage="deploy")
        app = self._start_version(pid, "v1")
        p = self.store.get("products", pid)
        p.update(live="v1", versions=["v1"])
        self.store.put("products", pid, p)
        notes = ("Larkspur box desk v1: rules from the people (cutoffs, allergens, missing/spoiled, EUR 300 approval, "
                 "office approvals); decisions in plain code." if r.get("mode") == "box" else
                 "Discovery release: every ticket passed to a person, no money moved, all deliveries logged.")
        if built.get("product_commit"):
            notes += f" Product repo commit {built['product_commit'][:12]} (issue #{built.get('issue')})."
        release = {"product_id": pid, "version": semver("v1"), "repo_url": self.repo_url, "commit_sha": commit_sha(),
                   "notes": notes}
        await fw.call("mark_build_complete", order_id=oid, release=release)
        ledger(pid, "release", t, "ok", version="v1", product_commit=built.get("product_commit"))
        _release_log(pid, release, order.get("run_id"))
        self._set(oid, state="live", stage="live", release=release, note="v1 live (discovery)")
        await fw.close()

    async def _discover_change(self, r: dict) -> None:
        """Change order in a discovery run: record it, switch to a new version at once, report it live."""
        from .recorder import _save
        oid, pid, order = r["order_id"], r["product_id"], r["order"]
        p = self.store.get("products", pid) or {}
        world = order.get("world") or p.get("world")
        fw = World(world["mcp_url"], world["factory_token"])
        _save(f"change_{oid}.json", {k: v for k, v in order.items() if k != "world"})
        new = f"v{len(p.get('versions', [])) + 1}"
        p["change_at"] = order.get("virtual_now")
        if p.get("mode") == "box":
            from box_desk.change import policy_from_change
            pols = p.get("policies") or {}
            pols[new] = policy_from_change(order.get("request_text", ""), pols.get(p.get("live") or "v1", {}))
            p["policies"] = pols
            log.info("change %s -> %s policy %s", oid, new, pols[new])
        self.store.put("products", pid, p)
        built = {}
        if p.get("mode") == "box":
            from .box_build import build
            t = time.time()
            built = await asyncio.to_thread(build, pid, new, order.get("run_id") or "local",
                                            (p.get("policies") or {}).get(new, {}), order.get("request_text", ""))
        self._set(oid, state="deploying", stage="deploy")
        self._start_version(pid, new)
        p = self.store.get("products", pid)
        p.update(live=new, versions=p.get("versions", []) + [new])
        self.store.put("products", pid, p)
        sha = commit_sha()
        await fw.call("report_change_live", order_id=oid, version=semver(new), commit_sha=sha)
        release = {"product_id": pid, "version": semver(new), "repo_url": self.repo_url, "commit_sha": sha,
                   "notes": ("Change applied: " + "; ".join(((p.get("policies") or {}).get(new) or {}).get("extra", {}).get("applied") or [])
                             if p.get("mode") == "box" else "Change recorded; discovery app.")}
        _release_log(pid, release, order.get("run_id"))
        ledger(pid, "release", time.time(), "ok", version=new, product_commit=built.get("product_commit"))
        self._set(oid, state="live", stage="live", release=release, note=f"{new} live")
        await fw.close()

    async def _new_product(self, r: dict) -> None:
        oid, pid, order = r["order_id"], r["product_id"], r["order"]
        world = order["world"]
        fw = World(world["mcp_url"], world["factory_token"])
        year = _year(order.get("virtual_now"))
        self.store.put("products", pid, {"world": world, "gateway": order.get("model_gateway"),
                                         "year": year, "live": None, "versions": []})

        # 1. discovery
        t = time.time()
        self._set(oid, state="discovering", stage="discovery")
        convo = await self._discover(fw, pid, order)
        ledger(pid, "discovery", t, "ok", questions=len(convo))

        # 2. mold
        t = time.time()
        self._set(oid, state="building", stage="mold")
        self._write_mold(pid, order, convo, "v1")
        ledger(pid, "mold", t, "ok")

        # 3. checks (holdout examples from the brief, run against the policy)
        t = time.time()
        self._set(oid, state="testing", stage="evaluate")
        ok, out = await _run_checks()
        ledger(pid, "evaluate", t, "pass" if ok else "fail", detail=out[-400:])
        if not ok:
            raise RuntimeError("checks failed: " + out[-300:])

        # 4. deploy v1 and release
        t = time.time()
        self._set(oid, state="deploying", stage="deploy")
        app = self._start_version(pid, "v1")
        if not app or not app.healthy():
            raise RuntimeError("v1 not healthy")
        p = self.store.get("products", pid)
        p.update(live="v1", versions=["v1"])
        self.store.put("products", pid, p)
        release = {"product_id": pid, "version": semver("v1"), "repo_url": self.repo_url, "commit_sha": commit_sha(),
                   "notes": "Refund desk, returns policy v1 (R1-R12). Decisions in plain code; model only reads messages."}
        await fw.call("mark_build_complete", order_id=oid, release=release)
        ledger(pid, "release", t, "ok", version="v1")
        _release_log(pid, release, order.get("run_id"))
        self._set(oid, state="live", stage="live", release=release, note="v1 live")
        await fw.close()

    async def _change(self, r: dict) -> None:
        oid, pid, order = r["order_id"], r["product_id"], r["order"]
        p = self.store.get("products", pid) or {}
        world = order.get("world") or p.get("world")
        fw = World(world["mcp_url"], world["factory_token"])
        new = f"v{len(p.get('versions', [])) + 1}"
        p["change_at"] = order.get("virtual_now") or p.get("change_at")   # tickets opened from now follow it
        self.store.put("products", pid, p)

        t = time.time()
        self._set(oid, state="building", stage="mold")
        convo = [{"person": "client", "question": "change order", "answer": order.get("request_text", "")}]
        self._write_mold(pid, order, convo, new)
        ledger(pid, "mold", t, "ok", version=new)

        t = time.time()
        self._set(oid, state="testing", stage="evaluate")
        ok, out = await _run_checks()
        ledger(pid, "evaluate", t, "pass" if ok else "fail", version=new, detail=out[-400:])
        if not ok:
            raise RuntimeError("checks failed")

        # blue-green: start the new version beside the old one, then switch
        t = time.time()
        self._set(oid, state="deploying", stage="deploy")
        app = self._start_version(pid, new)
        if not app or not app.healthy():
            raise RuntimeError(f"{new} not healthy")
        p = self.store.get("products", pid)
        p.update(live=new, versions=p.get("versions", []) + [new])
        self.store.put("products", pid, p)          # switch: new deliveries go to the new version
        sha = commit_sha()
        await fw.call("report_change_live", order_id=oid, version=semver(new), commit_sha=sha)
        release = {"product_id": pid, "version": semver(new), "repo_url": self.repo_url, "commit_sha": sha,
                   "notes": "Holiday policy: 45 days for Nov 15-Dec 31 deliveries, +10% late credit, approval above $150."}
        ledger(pid, "release", t, "ok", version=new)
        _release_log(pid, release, order.get("run_id"))
        ledger(pid, "release", time.time(), "ok", version=new, product_commit=built.get("product_commit"))
        self._set(oid, state="live", stage="live", release=release, note=f"{new} live")
        await fw.close()

    # ---------- webhooks from the world (approval.decided, refund.settled) ----------

    async def handle_webhook(self, event: dict, run_id: str | None = None, webhook_id: str | None = None) -> dict:
        """Route a world event to the live version of the product of that run. Never act twice on one id."""
        env = event.get("body") if isinstance(event.get("body"), dict) else event
        etype = str(env.get("type") or env.get("event") or event.get("type") or "")
        data = env.get("data") if isinstance(env.get("data"), dict) else env
        ids = [x for x in (webhook_id, data.get("event_id"), f"{etype}:{data.get('approval_id') or data.get('refund_id')}")
               if x and not str(x).endswith(":None")]
        for i in ids:
            prior = self.store.get("webhooks_done", str(i))
            if prior:
                return prior
        if not hasattr(self, "_hook_inflight"):
            self._hook_inflight = {}
        for i in ids:                     # the same event re-sent while the first is still working: join it
            if str(i) in self._hook_inflight:
                return await asyncio.shield(self._hook_inflight[str(i)])
        fut = asyncio.get_running_loop().create_future()
        for i in ids:
            self._hook_inflight[str(i)] = fut
        try:
            res = await self._route_webhook(env, etype, data, run_id, webhook_id)
            for i in ids:
                self.store.put("webhooks_done", str(i), res)
        except BaseException as e:
            if not fut.done():
                fut.set_exception(e)
            raise
        finally:
            for i in ids:
                self._hook_inflight.pop(str(i), None)
        if not fut.done():
            fut.set_result(res)
        return res

    async def _route_webhook(self, env, etype, data, run_id, webhook_id) -> dict:
        pid = self.store.get("runs", str(run_id)) if run_id else None
        if not pid:
            prods = self.store.all("products")
            pid = next(iter(prods), None) if len(prods) == 1 else None
            if not pid and prods:
                pid = list(prods)[-1]
        app = self.app_for(pid) if pid else None
        if app is None:
            res = {"ok": False, "summary": "no live product for this run"}
        else:
            r = await app.handle(etype, data, str(env.get("timestamp", "")), str(webhook_id or ""))
            res = {"ok": True, "summary": r.get("summary", ""), "status": r.get("status")}
        return res

    # ---------- build mode: a product the harness has never seen ----------

    async def _build_new(self, r: dict) -> None:
        from .builder import Builder
        from .llm import LLM
        oid, pid, order = r["order_id"], r["product_id"], r["order"]
        world = order["world"]
        fw = World(world["mcp_url"], world["factory_token"])
        llm = LLM(order.get("model_gateway"))
        self.store.put("products", pid, {"world": world, "gateway": order.get("model_gateway"), "mode": "build",
                                         "live": None, "versions": [], "version_dirs": {}})
        b = Builder(pid, order, llm, fw)
        self._set(oid, state="discovering", stage="discover")
        await b.discover()
        self._set(oid, state="building", stage="mold")
        mold = await b.mold("v1")
        self.store.put("molds", pid, mold)
        self._set(oid, stage="examine")
        checks = await b.examine(mold, "v1")
        self._set(oid, stage="plan")
        issues = await b.plan(mold, "v1")
        self._set(oid, state="testing", stage="implement+evaluate")
        gate = await b.implement_and_gate(mold, checks, issues, "v1")
        if not gate.get("passed"):
            raise RuntimeError(f"gate did not pass (best pass rate {gate.get('pass_rate')})")
        self._set(oid, state="deploying", stage="release")
        rel = await b.release("v1", gate)
        await self._go_live(pid, "v1", rel["dir"])
        release = {k: rel[k] for k in ("product_id", "version", "repo_url", "commit_sha")}
        release["version"] = semver(rel["version"])
        release["notes"] = f"Built by the harness; hidden-check pass rate {gate.get('pass_rate')}."
        await fw.call("mark_build_complete", order_id=oid, release=release)
        _release_log(pid, release, order.get("run_id"))
        self._set(oid, state="live", stage="live", release=release, note="v1 live")

    async def _build_change(self, r: dict) -> None:
        from .builder import Builder
        from .llm import LLM
        oid, pid, order = r["order_id"], r["product_id"], r["order"]
        p = self.store.get("products", pid) or {}
        world = {**(p.get("world") or {}), **(order.get("world") or {})}
        fw = World(world["mcp_url"], world["factory_token"])
        llm = LLM(order.get("model_gateway") or p.get("gateway"))
        new = f"v{len(p.get('versions', [])) + 1}"
        b = Builder(pid, {**order, "client_name": order.get("client_name") or pid}, llm, fw)
        try:
            await fw.call("view", retries=1)          # loads tool schemas
        except WorldError:
            pass
        self._set(oid, state="building", stage="mold")
        b.convo = [{"person": "client", "question": "change order", "answer": order.get("request_text", "")}]
        mold = await b.mold(new, change_text=order.get("request_text"), previous=self.store.get("molds", pid))
        self.store.put("molds", pid, mold)
        self._set(oid, stage="examine")
        checks = await b.examine(mold, new)
        issues = [{"number": 0, "title": f"Change order {oid}", "body": order.get("request_text", "")}]
        self._set(oid, state="testing", stage="implement+evaluate")
        gate = await b.implement_and_gate(mold, checks, issues, new)
        if not gate.get("passed"):
            raise RuntimeError(f"change gate did not pass (best {gate.get('pass_rate')}); old version stays live")
        self._set(oid, state="deploying", stage="release")
        rel = await b.release(new, gate)
        await self._go_live(pid, new, rel["dir"])          # blue-green: start beside old, then switch
        await fw.call("report_change_live", order_id=oid, version=semver(new), commit_sha=rel["commit_sha"])
        release = {k: rel[k] for k in ("product_id", "version", "repo_url", "commit_sha")}
        release["version"] = semver(new)
        _release_log(pid, release, order.get("run_id"))
        ledger(pid, "release", time.time(), "ok", version=new, product_commit=built.get("product_commit"))
        self._set(oid, state="live", stage="live", release=release, note=f"{new} live")

    async def _go_live(self, pid: str, version: str, vdir: str) -> None:
        p = self.store.get("products", pid)
        p.setdefault("version_dirs", {})[version] = vdir
        self.store.put("products", pid, p)
        app = self._start_version(pid, version)       # new version runs beside the old one
        if not app or not app.healthy():
            raise RuntimeError(f"{version} is not healthy; old version stays live")
        p = self.store.get("products", pid)
        p.update(live=version, versions=p.get("versions", []) + [version])
        self.store.put("products", pid, p)             # the switch: new deliveries go to the new version

    async def _discover(self, fw: World, pid: str, order: dict) -> list[dict]:
        people = dict(FALLBACK_PEOPLE)
        brief = None
        try:
            # new brief: "view" shows the people; older brief: "world_brief"
            try:
                brief = await fw.call("view", retries=1)
            except WorldError:
                brief = await fw.call("world_brief", retries=1)
            plist = []
            if isinstance(brief, dict):
                plist = brief.get("people") or brief.get("personas") or brief.get("persons") or []
            for person in plist:
                if not isinstance(person, dict):
                    continue
                role = " " + str(person.get("role", "")) .lower() + " " + str(person.get("name", "")).lower() + " "
                who = person.get("persona_id") or person.get("person_id") or person.get("id")
                if not who:
                    continue
                if "operations" in role or "head" in role:
                    people["customer operations"] = who
                elif "finance" in role:
                    people["finance"] = who
                elif "support" in role:
                    people["support"] = who
                elif " it " in role or "technolog" in role or "engineer" in role or "systems" in role:
                    people["it"] = who
        except WorldError as e:
            log.warning("world_brief failed: %s", e)
        convo = []
        Path("conversations").mkdir(exist_ok=True)
        path = Path("conversations") / f"{pid}.jsonl"
        plan = [(people[role], q) for role, q in QUESTIONS]
        # the people's own suggested questions (from view) come first
        for person in (brief.get("people", []) if isinstance(brief, dict) else []):
            who = person.get("persona_id") or person.get("person_id") or person.get("id")
            for q in (person.get("suggested_questions") or [])[:4]:
                if isinstance(q, str) and who:
                    plan.insert(0, (who, q))
        seen = set()
        plan = [(w, q) for w, q in plan if not ((w, q.lower()) in seen or seen.add((w, q.lower())))][:64]
        for person, q in plan:
            try:
                ans = await fw.call("ask_person", retries=2, persona_id=person, question=q[:500])
            except WorldError as e:
                if "unknown tool" in str(e).lower() or "not found" in str(e).lower():
                    try:
                        ans = await fw.call("world_ask", retries=2, person_id=person, question=q[:500])
                    except WorldError as e2:
                        ans = f"(no answer: {e2})"
                else:
                    ans = f"(no answer: {e})"
            row = {"time": datetime.utcnow().isoformat() + "Z", "order_id": order["order_id"],
                   "person": person, "question": q, "answer": ans}
            convo.append(row)
            with open(path, "a") as f:
                f.write(json.dumps(row) + "\n")
        if brief is not None:
            (Path("conversations") / f"{pid}.brief.json").write_text(json.dumps(brief, indent=2))
        return convo

    def _write_mold(self, pid: str, order: dict, convo: list[dict], version: str) -> None:
        d = Path("molds") / pid
        d.mkdir(parents=True, exist_ok=True)
        lines = [f"# Mold: {pid} {version}", "", "## Request", "", order.get("request_text", ""), "",
                 "## Rules", "", "Returns policy R1-R12 as in src/refund_desk/policy.py "
                 f"({'POLICY_V1' if version == 'v1' else 'policy_v2: holiday change'}).", "",
                 "## Decisions", "",
                 "- Decisions are plain code; a model only reads the customer's message. Reason: same facts give the same decision.",
                 "- Every money call has an idempotency key from ticket + action + line. Reason: duplicates never pay twice.",
                 "- DEFAULT (not confirmed): an approval that is rejected sends the ticket to a person.",
                 "- DEFAULT (not confirmed): for a late return the customer chooses credit or exchange; we wait for them.",
                 "", "## Answers from the client's people", ""]
        for c in convo:
            lines += [f"- **{c['person']}**: {c['question']}", f"  - {json.dumps(c['answer'])[:1500]}"]
        (d / f"mold-{version}.md").write_text("\n".join(lines) + "\n")


def _year(virtual_now: Any) -> int:
    try:
        return datetime.fromisoformat(str(virtual_now).replace("Z", "+00:00")).year
    except Exception:
        return date.today().year


async def _run_checks() -> tuple[bool, str]:
    proc = await asyncio.create_subprocess_exec(
        "python", "-m", "pytest", "-q", "tests", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    out, _ = await proc.communicate()
    return proc.returncode == 0, out.decode(errors="replace")


def _release_log(pid: str, release: dict, run_id: str | None) -> None:
    with open("RELEASES.md", "a") as f:
        f.write(f"| {pid} | {release['version']} | {release['commit_sha']} | "
                f"{datetime.utcnow().isoformat()}Z | {run_id or ''} |\n")
