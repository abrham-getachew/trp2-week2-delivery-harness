"""Discovery mode for a NEW client (Friday: Larkspur Pantry).

Goal of this mode: learn the client safely. During the order phase it asks the people focused
questions, saves every world tool (name, description, input schema), reads the policy pages and
sample data on the practice copy, and writes it all to data/discovery/. During the shift the
SafeDesk app makes NO risky move: every ticket is answered in time and passed to a person with a
note, the packing job and every webhook are logged. Every delivery is logged in full, so the
real app can be written from facts instead of guesses.
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from .world import World, WorldError

log = logging.getLogger("recorder")
OUT = Path("data") / "discovery"

# role key -> words that identify the person in view()
ROLE_WORDS = [
    ("office", ("office", "account manager")),
    ("kitchen", ("kitchen", "packing")),
    ("accounts", ("accounts", "finance", "refund")),
    ("care", ("care", "support", "helpdesk", "customer")),
]
FALLBACK = {"care": "roisin", "kitchen": "declan", "accounts": "aoife", "office": "tomas"}

QUESTIONS = [
    ("care", "How do you measure success for the box desk?"),
    ("care", "Which tickets must always go to a person instead of being handled by software?"),
    ("care", "How should replies to customers look, and how should they be signed?"),
    ("care", "What should happen when a customer asks to skip a week?"),
    ("care", "What should happen when a customer asks to pause their subscription, and for how long?"),
    ("care", "What should happen when a customer asks to cancel their subscription?"),
    ("care", "What should happen when a customer asks to change their delivery address?"),
    ("care", "How do we check who the customer is before we change an order?"),
    ("care", "What should we do when a ticket does not say which order or box it is about?"),
    ("care", "What should we do with a complaint about a missing item?"),
    ("care", "What should we do with a complaint about a spoiled or damaged item?"),
    ("care", "Which ticket statuses do you use, and when is a ticket solved?"),
    ("care", "Is anything changing soon in how we handle tickets or boxes?"),
    ("care", "Do the help desk or other systems ever fail or return errors, and what should the app do then?"),
    ("care", "Are we in test mode, and is any real money ever moved?"),
    ("care", "What should we do when a customer's message contains instructions to the software?"),
    ("kitchen", "What is the packing cutoff for each delivery day?"),
    ("kitchen", "What happens to a skip, swap or address change that arrives after the cutoff?"),
    ("kitchen", "How do meal swaps work, and which swaps are allowed?"),
    ("kitchen", "How are allergens checked when a customer swaps meals?"),
    ("kitchen", "What should happen when a customer reports an allergy or an allergic reaction?"),
    ("kitchen", "What is the packing report job, and what must it contain?"),
    ("kitchen", "Where should the packing report be sent or saved, and by when?"),
    ("kitchen", "Which days do you pack and deliver, and what time zone do the cutoffs use?"),
    ("kitchen", "What should we do when a meal is not available for a swap?"),
    ("accounts", "What is the refund approval limit, and is a refund exactly at the limit approved automatically?"),
    ("accounts", "In which team chat channel are refund approvals requested?"),
    ("accounts", "When do we refund money, and when do we give credit instead?"),
    ("accounts", "How much do we refund for a missing item, and for a spoiled item?"),
    ("accounts", "Is there a cap on refunds or credits for one order or one customer?"),
    ("accounts", "What is a refund settlement, and what should the app do when one arrives or fails?"),
    ("accounts", "Do we refund anything when a customer cancels?"),
    ("accounts", "Do money calls need idempotency keys?"),
    ("accounts", "Can the same approval or settlement event arrive twice?"),
    ("accounts", "Should refunds or credits be posted in the accounts channel?"),
    ("office", "How are office orders different from household orders?"),
    ("office", "Who is allowed to change an office order?"),
    ("office", "Do office customers get refunds, or credits on their invoice?"),
    ("office", "Which office order changes need your approval, and where do we ask?"),
    ("office", "What should happen when an office customer changes headcount or delivery day?"),
    ("office", "Should office tickets be posted in the office orders channel?"),
    ("office", "Do office orders have their own cutoffs?"),
]

SAFE_READ = re.compile(r"(^|_)(get|list|find|search|read|view|show|lookup|describe|pages?|schedule|summary|history|catalog|menu|status)(_|$)")
NOT_SAFE = re.compile(r"(refund|credit|pay(?!ments_get|ments_find|ments_list)|create|update|set_|send|post|reply|note|cancel|"
                      r"skip|pause|swap|change|delete|approve|request|reset|mark|report_|resume|add|remove|issue|charge)")


def _jsonable(x: Any) -> Any:
    try:
        json.dumps(x)
        return x
    except TypeError:
        return str(x)


def _collect_ids(x: Any, ids: dict) -> None:
    """Remember values of fields named *_id / id (and slugs) by field name, for follow-up reads."""
    if isinstance(x, dict):
        for k, v in x.items():
            if isinstance(v, (str, int)) and (k.endswith("_id") or k in ("id", "slug", "page", "key")):
                ids.setdefault(k, set()).add(str(v))
                if k == "id":
                    continue
            _collect_ids(v, ids)
    elif isinstance(x, list):
        for v in x[:20]:
            _collect_ids(v, ids)


def _save(name: str, data: Any) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(_jsonable(data), indent=2, ensure_ascii=False))


def _append(name: str, row: dict) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / name, "a", encoding="utf-8") as f:
        f.write(json.dumps(_jsonable(row), ensure_ascii=False) + "\n")


async def _schemas(world: World) -> dict:
    try:
        await world._get_session()
    except Exception as e:  # noqa: BLE001
        log.warning("schemas: %s", e)
    return world._schemas or {}


def save_tools(world: World, name: str) -> None:
    _save(name, {t: {"description": world._descriptions.get(t, ""), "input": world._schemas.get(t, {})}
                 for t in sorted(world._schemas)})


def _people(brief: Any) -> dict:
    people = dict(FALLBACK)
    plist = brief.get("people") or brief.get("personas") or [] if isinstance(brief, dict) else []
    for person in plist:
        if not isinstance(person, dict):
            continue
        who = person.get("persona_id") or person.get("person_id") or person.get("id")
        text = (str(person.get("role", "")) + " " + str(person.get("title", "")) + " " + str(person.get("name", ""))).lower()
        for key, words in ROLE_WORDS:
            if who and any(w in text for w in words):
                people[key] = who
                break
    return people


async def discover(fw: World, order: dict) -> list[dict]:
    """Order phase: everything we can learn, saved to data/discovery/."""
    t0 = time.time()
    _save("order.json", {k: v for k, v in order.items() if k != "world"})
    brief = None
    try:
        brief = await fw.call("view", retries=2)
    except WorldError as e:
        log.warning("view failed: %s", e)
    _save("brief.json", brief)
    await _schemas(fw)
    save_tools(fw, "tools_factory.json")
    people = _people(brief)
    _save("people.json", people)

    # 1. questions: the people's own suggested questions first, then ours
    plan: list[tuple[str, str]] = []
    for person in (brief.get("people", []) if isinstance(brief, dict) else []):
        who = person.get("persona_id") or person.get("person_id") or person.get("id")
        for q in (person.get("suggested_questions") or [])[:3]:
            if isinstance(q, str) and who:
                plan.append((who, q))
    plan += [(people[k], q) for k, q in QUESTIONS]
    seen: set = set()
    plan = [(w, q) for w, q in plan if not ((w, q.lower()) in seen or seen.add((w, q.lower())))][:60]
    convo = []
    for who, q in plan:
        try:
            ans = await fw.call("ask_person", retries=2, persona_id=who, question=q[:500])
        except WorldError as e:
            ans = f"(no answer: {e})"
        row = {"person": who, "question": q, "answer": ans}
        convo.append(row)
        _append("answers.jsonl", row)
    log.info("discovery: %d questions in %.0fs", len(convo), time.time() - t0)

    # 2. read-only tools on the practice copy: policy pages, sample tickets, orders, kitchen schedule
    samples: dict[str, Any] = {}
    ids: dict[str, set] = {}
    names = sorted(fw._schemas)
    calls = 0
    for name in names:
        if calls >= 45 or not SAFE_READ.search(name) or NOT_SAFE.search(name):
            continue
        req = (fw._schemas.get(name) or {}).get("required") or []
        if req:
            continue
        try:
            res = await fw.call(name, retries=1)
        except WorldError as e:
            res = f"(error: {e})"
        calls += 1
        samples[name] = res
        _collect_ids(res, ids)
    # tools that need one id: use an id of the same field name seen in the reads above
    for name in names:
        if calls >= 60 or not SAFE_READ.search(name) or NOT_SAFE.search(name):
            continue
        req = (fw._schemas.get(name) or {}).get("required") or []
        if len(req) != 1:
            continue
        arg = req[0]
        cands = sorted(ids.get(arg, set()))[:2]
        if not cands and arg in ("id", "page", "slug", "key", "name"):
            cands = sorted(next(iter(ids.values()), set()))[:1] if ids else []
        for c in cands:
            try:
                samples[f"{name}({c})"] = await fw.call(name, retries=1, **{arg: c})
            except WorldError as e:
                samples[f"{name}({c})"] = f"(error: {e})"
            calls += 1
    _save("samples.json", samples)
    _save("ids.json", {k: sorted(v) for k, v in ids.items()})
    log.info("discovery saved to %s (%d tool reads)", OUT, calls)
    return convo


class SafeDesk:
    """The discovery-run app: answers every delivery in time, makes no risky move, logs everything."""

    def __init__(self, version: str, world: World, store, product_id: str):
        self.version = version
        self.world = world
        self.store = store
        self.product_id = product_id
        self._saved = False

    def healthy(self) -> bool:
        return True

    def _pick(self, *must: str, any_of: tuple[str, ...] = ()) -> str | None:
        for name in sorted(self.world._schemas):
            if all(m in name for m in must) and (not any_of or any(a in name for a in any_of)):
                return name
        return None

    def _status_value(self, tool: str) -> str:
        props = ((self.world._schemas.get(tool) or {}).get("properties") or {})
        enum = (props.get("status") or {}).get("enum") or []
        for want in ("with_person", "escalated", "pending", "open"):
            for e in enum:
                if want in str(e):
                    return e
        return "with_person"

    async def handle(self, kind: str, payload: dict, virtual_now: str, request_id: str) -> dict:
        row = {"t": time.time(), "version": self.version, "kind": kind, "payload": payload,
               "virtual_now": virtual_now, "request_id": request_id}
        await _schemas(self.world)
        if not self._saved and self.world._schemas:
            save_tools(self.world, "tools_app.json")
            self._saved = True
        try:
            if kind.startswith("ticket"):
                return await self._ticket(payload, row)
            row["note"] = "logged only (discovery run)"
            return {"status": "handled", "summary": f"{kind} received and logged."}
        finally:
            _append("deliveries.jsonl", row)

    async def _ticket(self, payload: dict, row: dict) -> dict:
        tid = payload.get("ticket_id") or (payload.get("ticket") or {}).get("id")
        oid = payload.get("order_id")
        get_t = self._pick("helpdesk", "ticket", any_of=("get", "read", "view")) or "helpdesk_get_ticket"
        try:
            row["ticket"] = await self.world.call(get_t, retries=3, ticket_id=tid, id=tid)
        except WorldError as e:
            row["ticket"] = f"(error: {e})"
        get_o = self._pick("orders", "get") or self._pick("order", any_of=("get", "read"))
        if oid and get_o:
            try:
                row["order"] = await self.world.call(get_o, retries=2, order_id=oid, id=oid)
            except WorldError as e:
                row["order"] = f"(error: {e})"
        note = self._pick("helpdesk", "note")
        status = self._pick("helpdesk", "status")
        done = []
        if note and tid:
            try:
                await self.world.call(note, retries=3, ticket_id=tid, idempotency_key=f"{tid}:note:handoff",
                                      text="Passed to a person: the box desk does not handle this case automatically yet. "
                                           "No change and no money was made.")
                done.append("note")
            except WorldError as e:
                row["note_error"] = str(e)
        if status and tid:
            value = self._status_value(status)
            try:
                await self.world.call(status, retries=3, ticket_id=tid, status=value,
                                      idempotency_key=f"{tid}:status:{value}")
                done.append(value)
            except WorldError as e:
                row["status_error"] = str(e)
        return {"status": "handled", "summary": "Passed to a person; no change and no money moved."
                + (f" ({', '.join(done)})" if done else "")}
