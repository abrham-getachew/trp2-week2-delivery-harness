"""Larkspur Pantry box desk: handles tickets end to end in the client's systems.

Decisions are plain code (box_desk.rules). Every side effect carries an idempotency key built from
the ticket (or week) and the action, so a retried delivery never acts twice. A decision is stored
before acting, so a delivery cut off half way finishes the SAME decision on retry.
"""
from __future__ import annotations

import base64
import json
import logging
import pickle
import re
import time
from pathlib import Path
from typing import Any

from harness.world import World, WorldError

from . import rules as R

log = logging.getLogger("box_desk")
SIGN = "\n\nThe Larkspur Pantry team"   # Roisin (run 2): sign this way, short and warm
TRAIL = Path("data") / "box_desk_trail.jsonl"


def _g(d: Any, *keys, default=None):
    if not isinstance(d, dict):
        return default
    for k in keys:
        if d.get(k) not in (None, ""):
            return d[k]
    return default


def _trail(row: dict) -> None:
    try:
        TRAIL.parent.mkdir(exist_ok=True)
        with open(TRAIL, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except Exception:  # noqa: BLE001
        pass


class BoxDesk:
    def __init__(self, version: str, world: World, store, policy: R.Policy, change_at: str | None = None,
                 old_policy: R.Policy | None = None):
        self.version = version
        self.world = world
        self.store = store
        self.policy = policy
        self.old_policy = old_policy
        self.change_at = change_at
        self._cutoffs: dict | None = None

    def healthy(self) -> bool:
        return True

    def policy_for(self, opened: str) -> R.Policy:
        """Tickets opened before a change keep the old policy."""
        if self.old_policy and self.change_at and opened and str(opened) < str(self.change_at):
            return self.old_policy
        return self.policy

    # ---------- entry point ----------

    _last_sweep = 0.0

    async def sweep(self) -> None:
        """Approval webhooks can be dropped: ask teamchat about approvals still waiting after 20 s."""
        if time.time() - BoxDesk._last_sweep < 15:
            return
        BoxDesk._last_sweep = time.time()
        wl = self.store.get("box_waitlist", "all") or {}
        for aid, row in list(wl.items()):
            if time.time() - float(row.get("since") or 0) < 20:
                continue
            try:
                res = await self.world.call("teamchat_get_approval", retries=1, approval_id=aid)
            except WorldError as e:
                log.warning("teamchat_get_approval %s: %s", aid, e)
                continue
            data = res.get("approval", res) if isinstance(res, dict) else {}
            data = dict(data or {})
            data.setdefault("approval_id", aid)
            dec = str(_g(data, "decision", "status", "outcome", "state") or "").lower()
            if dec and dec not in ("pending", "open", "requested", "waiting"):
                data["decision"] = dec
                log.info("approval %s decided by poll: %s", aid, dec)
                try:
                    await self.on_approval(data, "")
                except WorldError as e:
                    log.warning("approval %s finish: %s", aid, e)

    async def handle(self, kind: str, payload: dict, virtual_now: str, request_id: str) -> dict:
        kind = str(kind or "")
        try:
            import asyncio
            asyncio.get_running_loop().create_task(self.sweep())
        except Exception:  # noqa: BLE001
            pass
        if kind.startswith("ticket"):
            return await self.on_ticket(payload, virtual_now)
        if "packing" in kind or kind.startswith("schedule"):
            return await self.on_packing(payload, virtual_now)
        if kind.startswith("approval"):
            return await self.on_approval(payload, virtual_now)
        if kind.startswith("refund"):
            return await self.on_refund_event(payload, virtual_now)
        _trail({"kind": kind, "payload": payload, "note": "ignored"})
        return {"status": "handled", "summary": f"{kind}: nothing to do."}

    # ---------- tickets ----------

    async def on_ticket(self, payload: dict, virtual_now: str) -> dict:
        tid = str(_g(payload, "ticket_id", "id") or _g(payload.get("ticket") or {}, "id", "ticket_id") or "")
        prior = self.store.get("box_results", tid)
        if prior:
            return prior
        acting = self.store.get("box_acting", tid)
        if acting:   # cut off half way: finish the same decision
            plan = pickle.loads(base64.b64decode(acting))
            return await self._finish(tid, plan)
        raw = await self.world.call("helpdesk_get_ticket", ticket_id=tid)
        inner = raw.get("ticket") if isinstance(raw, dict) and isinstance(raw.get("ticket"), dict) else {}
        text = _g(raw, "text") or _g(inner, "text") or ""
        if not text and not _g(inner, "kind"):
            raise WorldError("helpdesk returned no ticket text (service_unavailable?); retry")
        if _g(raw, "merged_into") or _g(inner, "merged_into"):
            res = {"status": "handled", "summary": "Ticket was merged into another; nothing to do."}
            self.store.put("box_results", tid, res)
            return res
        order_id = str(_g(payload, "order_id") or _g(inner, "order_id") or _g(raw, "order_id") or "")
        customer = str(_g(inner, "customer") or _g(raw, "customer") or "")
        if str(_g(inner, "kind") or "").lower() in R.KINDS and not str(inner.get("text") or "").strip():
            # a form ticket with no detail (no address, no meal, no subscription id): a person picks it up
            await self._call("helpdesk_set_status", ticket_id=tid, status="pending", idempotency_key=f"{tid}:status:pending")
            res = {"status": "handled", "summary": f"Form ticket ({_g(inner, 'kind')}) with no detail: pending for a person."}
            self.store.put("box_results", tid, res)
            return res
        facts = R.read(str(_g(inner, "kind") or ""), text)
        opened = str(_g(inner, "created_at", "opened_at") or virtual_now)
        pol = self.policy_for(opened)

        # duplicate ticket for the same customer, order and request: merge it, act once
        dkey = f"{customer}|{order_id}|{facts.kind}"
        first = self.store.get("box_first", dkey)
        if first and first != tid and facts.kind not in ("unclear", "no_issue"):
            await self._call("helpdesk_merge", ticket_id=tid, into_ticket_id=first, idempotency_key=f"{tid}:merge")
            res = {"status": "handled", "summary": f"Duplicate of {first}; merged."}
            self.store.put("box_results", tid, res)
            return res
        self.store.put_if_absent("box_first", dkey, tid)

        order = {}
        if order_id:
            try:
                o = await self.world.call("orders_get", order_id=order_id)
                order = o.get("order", o) if isinstance(o, dict) else {}
            except WorldError as e:
                log.warning("orders_get %s: %s", order_id, e)
        customer = customer or str(_g(order, "customer") or "")
        plan = await self._decide(tid, order_id, customer, order, facts, pol, virtual_now)
        plan["ticket_id"] = tid
        self.store.put("box_acting", tid, base64.b64encode(pickle.dumps(plan)).decode())
        _trail({"ticket": tid, "facts": facts.__dict__, "plan": {k: v for k, v in plan.items() if k != "sub"}})
        return await self._finish(tid, plan)

    async def _decide(self, tid, order_id, customer, order, facts: R.Facts, pol: R.Policy, now: str) -> dict:
        is_office = R.office(customer, pol)
        base = {"order_id": order_id, "customer": customer, "kind": facts.kind, "office": is_office, "now": now,
                "order": order}

        if facts.kind in ("missing", "missing_box"):
            amount, what = R.missing_amount(order, facts)
            if amount <= 0:
                return {**base, "do": "ask", "status": "pending",
                        "reply": "Sorry about that. Could you tell us which meal was missing from your box, so we can refund it?"}
            return {**base, "do": "refund", "amount": amount, "what": what,
                    "approvals": self._approvals(is_office, amount, pol, missing=True),
                    "reply": f"Sorry that {what} was missing. We have refunded {R.euro(amount)} to the card you paid with."}

        if facts.kind == "spoiled":
            if not facts.photo:
                return {**base, "do": "ask", "status": "pending",
                        "reply": "Sorry about that. Could you send us a photo of the spoiled item? "
                                 "Once we have it we can give you store credit for the meal."}
            amount, what = R.spoiled_amount(order, facts)
            if amount <= 0:
                return {**base, "do": "ask", "status": "pending",
                        "reply": "Thanks for the photo. Which meal was spoiled, so we can credit it?"}
            if pol.spoiled_mode == "refund":
                return {**base, "do": "refund", "amount": amount, "what": what,
                        "approvals": self._approvals(is_office, amount, pol, missing=False),
                        "reply": f"Sorry that {what} was spoiled. We have refunded {R.euro(amount)} to the card you paid with."}
            return {**base, "do": "credit", "amount": amount, "what": what,
                    "approvals": self._approvals(is_office, amount, pol, missing=False, money=False),
                    "reply": f"Sorry that {what} was spoiled. We have added {R.euro(amount)} store credit to your account."}

        if facts.kind == "mixed":
            ps = R.parts(order, facts)
            if not ps or (any(k == "spoiled" for k, _, _ in ps) and not facts.photo):
                return {**base, "do": "ask", "status": "pending",
                        "reply": "Sorry about that. Could you tell us exactly which items were missing or spoiled "
                                 "(and send a photo of anything spoiled), so we can put it right?"}
            acts, lines, total_refund, missing_total = [], [], 0, 0
            for k, amt, what in ps:
                if k == "missing" or pol.spoiled_mode == "refund":
                    acts.append({"do": "refund", "amount": amt, "what": what, "k": k})
                    total_refund += amt
                    missing_total += amt if k == "missing" else 0
                    lines.append(f"{R.euro(amt)} refunded to your card for the {'missing' if k == 'missing' else 'spoiled'} {what}")
                else:
                    acts.append({"do": "credit", "amount": amt, "what": what, "k": k})
                    lines.append(f"{R.euro(amt)} store credit for the spoiled {what}")
            appr = ["office"] if is_office else []
            if total_refund >= pol.accounts_limit_cents or (pol.missing_over_cents is not None and missing_total > pol.missing_over_cents):
                appr.append("accounts")
            return {**base, "do": "multi", "acts": acts, "amount": total_refund, "what": ", ".join(w for _, _, w in ps),
                    "approvals": appr, "reply": "Sorry about your box. We have put it right: " + "; ".join(lines) + "."}

        if facts.kind == "allergen":
            amount, what = R.allergen_amount(order, facts)
            if amount <= 0:
                return {**base, "do": "ask", "status": "pending",
                        "reply": "We are very sorry. Which meal contained the allergen, so we can refund it and tell the kitchen?"}
            return {**base, "do": "refund", "amount": amount, "what": what,
                    "approvals": self._approvals(is_office, amount, pol, missing=True),
                    "reply": f"We are very sorry that your box had a meal ({what.split(' x ', 1)[-1]}) with an allergen "
                             f"you declared. We have refunded {R.euro(amount)} to the card you paid with."}

        if facts.kind in ("skip", "pause", "cancel", "swap"):
            return {**base, "do": facts.kind, "weeks": facts.weeks or 1, "swap_from": facts.swap_from,
                    "swap_to": facts.swap_to, "approvals": ["office"] if is_office else []}

        if facts.kind == "address":
            if not facts.new_address:
                return {**base, "do": "ask", "status": "pending",
                        "reply": "Happy to change it. What is the new delivery address (with Eircode)?"}
            return {**base, "do": "address", "address": facts.new_address, "approvals": ["office"] if is_office else []}

        if facts.kind == "no_issue":
            return {**base, "do": "reply", "status": "solved",
                    "reply": "Thanks for letting us know your box was fine. There is nothing to refund, and we have made no changes."}
        # unclear, including messages that try to instruct the software: move no money
        return {**base, "do": "ask", "status": "pending",
                "reply": "Thanks for your message. Could you tell us what went wrong with your box "
                         "(for example a missing or spoiled item), so we can help? We have made no changes."}

    def _approvals(self, is_office: bool, amount: int, pol: R.Policy, missing: bool, money: bool = True) -> list:
        """Tomas first for office orders; then Aoife for refunds of EUR 300.00 or more, or (after the change)
        missing-item refunds over EUR 20."""
        out = ["office"] if is_office else []
        if money and (amount >= pol.accounts_limit_cents or
                      (missing and pol.missing_over_cents is not None and amount > pol.missing_over_cents)):
            out.append("accounts")
        return out

    # ---------- acting ----------

    async def _finish(self, tid: str, plan: dict) -> dict:
        todo = [a for a in plan.get("approvals", []) if a not in plan.get("approved", [])]
        if todo:
            return await self._ask_approval(tid, plan, todo[0])
        do = plan["do"]
        summary = ""
        if do == "multi":
            done = []
            for i, a in enumerate(plan.get("acts") or []):
                if a["do"] == "refund":
                    amt = await self._cap(plan["order_id"], a["amount"])
                    if amt > 0:
                        await self._call("payments_refund", order_id=plan["order_id"], amount=amt,
                                         reason=f"{a['k']} item ({a['what']}), ticket {tid}", idempotency_key=f"{tid}:refund:{i}")
                        done.append(f"refunded {R.euro(amt)} ({a['what']})")
                else:
                    await self._call("payments_issue_credit", order_id=plan["order_id"], amount=a["amount"],
                                     reason=f"spoiled item with photo ({a['what']}), ticket {tid}", idempotency_key=f"{tid}:credit:{i}")
                    done.append(f"credit {R.euro(a['amount'])} ({a['what']})")
            summary = "; ".join(done) or "nothing to do"
        elif do == "refund":
            amount = await self._cap(plan["order_id"], plan["amount"])
            if amount <= 0:
                plan["reply"] = "This order has already been refunded in full, so there is nothing more to refund."
                summary = "Nothing left to refund."
            else:
                await self._call("payments_refund", order_id=plan["order_id"], amount=amount,
                                 reason=f"{plan.get('kind')} ({plan.get('what')}), ticket {tid}", idempotency_key=f"{tid}:refund")
                summary = f"Refunded {R.euro(amount)} ({plan.get('what')})."
        elif do == "credit":
            await self._call("payments_issue_credit", order_id=plan["order_id"], amount=plan["amount"],
                             reason=f"spoiled item with photo ({plan.get('what')}), ticket {tid}", idempotency_key=f"{tid}:credit")
            summary = f"Store credit {R.euro(plan['amount'])} ({plan.get('what')})."
        elif do in ("skip", "pause", "cancel", "swap"):
            ok, summary, reply = await self._subscription(tid, plan)
            plan["reply"] = reply
            if not ok:
                plan["status"] = "pending"
        elif do == "address":
            await self._call("orders_update_address", order_id=plan["order_id"], address=plan["address"],
                             idempotency_key=f"{tid}:address")
            plan["reply"] = f"Done: your next box will go to {plan['address']}."
            summary = "Address changed."
        else:
            summary = {"ask": "Asked the customer for what we need; no change made.",
                       "reply": "Replied; nothing to change."}.get(do, do)
        if plan.get("reply"):
            await self._call("helpdesk_reply", ticket_id=tid, text=plan["reply"] + SIGN,
                             idempotency_key=f"{tid}:reply:{do}")
        status = plan.get("status") or "solved"
        await self._call("helpdesk_set_status", ticket_id=tid, status=status, idempotency_key=f"{tid}:status:{status}")
        res = {"status": "handled", "summary": summary}
        self.store.put("box_results", tid, res)
        self._count(plan, summary)
        return res

    async def _ask_approval(self, tid: str, plan: dict, step: str) -> dict:
        pol = self.policy
        channel = pol.office_channel if step == "office" else pol.accounts_channel
        amount = int(plan.get("amount") or 0)
        why = ("office order: Tomas approves any refund or change" if step == "office" else
               ("missing-item refund over " + R.euro(pol.missing_over_cents) if pol.missing_over_cents is not None
                and amount < pol.accounts_limit_cents else "refund of EUR 300.00 or more"))
        reason = f"{plan['do']} {R.euro(amount) if amount else ''} on order {plan.get('order_id')} for ticket {tid}: {why}"
        res = await self._call("teamchat_request_approval", channel=channel, subject=tid, amount=amount,
                               reason=reason, idempotency_key=f"{tid}:approval:{step}")
        aid = str(_g(res, "approval_id", "id") or "")
        plan["waiting"] = {"step": step, "approval_id": aid}
        self.store.put("box_acting", tid, base64.b64encode(pickle.dumps(plan)).decode())
        if aid:
            self.store.put("box_pending", aid, tid)
            wl = self.store.get("box_waitlist", "all") or {}
            wl[aid] = {"tid": tid, "since": time.time()}
            self.store.put("box_waitlist", "all", wl)
        self.store.put("box_pending", f"subject:{tid}:{step}", tid)
        if not plan.get("told_pending"):
            await self._call("helpdesk_reply", ticket_id=tid, idempotency_key=f"{tid}:reply:pending",
                             text="Thanks, we are on it. This needs a quick check by our team; we will update you shortly." + SIGN)
            await self._call("helpdesk_set_status", ticket_id=tid, status="pending", idempotency_key=f"{tid}:status:pending")
            plan["told_pending"] = True
            self.store.put("box_acting", tid, base64.b64encode(pickle.dumps(plan)).decode())
        return {"status": "deferred", "summary": f"Waiting for approval in #{channel} ({aid or 'requested'})."}

    async def on_approval(self, data: dict, virtual_now: str) -> dict:
        aid = str(_g(data, "approval_id", "id") or "")
        subject = str(_g(data, "subject") or "")
        decision = str(_g(data, "decision", "status", "outcome") or "").lower()
        tid = self.store.get("box_pending", aid) if aid else None
        if not tid and subject:
            for step in ("office", "accounts"):
                tid = tid or self.store.get("box_pending", f"subject:{subject}:{step}")
        if not tid:
            return {"status": "handled", "summary": f"Approval {aid} matches no waiting ticket."}
        if not decision or decision in ("pending", "open", "requested", "waiting"):
            return {"status": "handled", "summary": f"Approval {aid} not decided yet."}
        done_key = aid or subject   # the first decision wins; a repeated or conflicting duplicate is ignored
        if not self.store.put_if_absent("box_decided", done_key, True):
            return {"status": "handled", "summary": "Duplicate approval decision ignored."}
        acting = self.store.get("box_acting", tid)
        if not acting:
            return {"status": "handled", "summary": "Ticket already finished."}
        plan = pickle.loads(base64.b64decode(acting))
        step = (plan.get("waiting") or {}).get("step")
        wl = self.store.get("box_waitlist", "all") or {}
        if aid in wl:
            wl.pop(aid, None)
            self.store.put("box_waitlist", "all", wl)
        if decision.startswith("approv") or decision in ("yes", "ok", "accepted"):
            plan.setdefault("approved", []).append(step)
            plan.pop("waiting", None)
            self.store.put("box_acting", tid, base64.b64encode(pickle.dumps(plan)).decode())
            return await self._finish(tid, plan)
        # rejected: no money, no change
        plan.update(do="reply", status="solved", approvals=[],
                    reply="Our team reviewed your request and could not approve it, so we have made no change. "
                          "Reply here if you want to talk it through.")
        self.store.put("box_acting", tid, base64.b64encode(pickle.dumps(plan)).decode())
        return await self._finish(tid, plan)

    async def on_refund_event(self, data: dict, virtual_now: str) -> dict:
        status = str(_g(data, "status", "outcome", "result") or "").lower()
        _trail({"refund_event": data})
        if "fail" in status or "reject" in status or "declin" in status:
            ref = _g(data, "refund_id", "id") or ""
            await self._call("teamchat_post", channel=self.policy.accounts_channel,
                             text=f"Refund {ref} on order {_g(data, 'order_id') or '?'} failed to settle: please check.",
                             idempotency_key=f"settle-fail:{ref}")
            return {"status": "handled", "summary": "Refund settlement failed; accounts told."}
        return {"status": "handled", "summary": "Refund settled."}

    # ---------- subscriptions ----------

    async def _find_subscription(self, plan: dict) -> tuple[str, dict]:
        customer, order_id = plan.get("customer", ""), plan.get("order_id", "")
        cached = self.store.get("box_subs", customer or order_id)
        cands: list[str] = []
        if cached:
            cands.append(cached)
        for src in (plan.get("order") or {},):
            for k in ("subscription_id", "subscription"):
                if _g(src, k):
                    cands.append(str(_g(src, k)))
        if customer:
            try:
                res = await self.world.call("orders_search", retries=2, customer=customer)
                for m in re.findall(r'"((?:sub|SUB|LS|ls)[-_A-Za-z0-9]+)"', json.dumps(res)):
                    cands.append(m)
                if isinstance(res, dict):
                    for k in ("subscriptions", "subscription_ids", "subscription_id"):
                        v = res.get(k)
                        cands += [str(x.get("id") if isinstance(x, dict) else x) for x in (v if isinstance(v, list) else [v] if v else [])]
            except WorldError:
                pass
            suffix = customer.split("-", 1)[-1]
            cands += [f"sub-{suffix}", f"sub-{customer}", customer.replace("cust-", "sub-"), f"sub-{suffix.lower()}"]
        if order_id:
            cands += [order_id.replace("O-", "S-"), f"sub-{order_id}"]
        seen = set()
        for c in [c for c in cands if c and not (c in seen or seen.add(c))]:
            try:
                sub = await self.world.call("orders_get_subscription", retries=1, subscription_id=c)
            except WorldError:
                continue
            sub = sub.get("subscription", sub) if isinstance(sub, dict) else {}
            if sub:
                self.store.put("box_subs", customer or order_id, c)
                return c, sub
        return "", {}

    async def _cutoff_table(self) -> dict:
        if self.policy.cutoffs:
            return dict(self.policy.cutoffs)
        if self._cutoffs is None:
            try:
                res = await self.world.call("kitchen_get_cutoffs", retries=2)
                self._cutoffs = (res or {}).get("cutoffs") or R.DEFAULT_CUTOFFS
            except WorldError:
                self._cutoffs = dict(R.DEFAULT_CUTOFFS)
        return self._cutoffs

    async def _subscription(self, tid: str, plan: dict) -> tuple[bool, str, str]:
        sid, sub = await self._find_subscription(plan)
        if not sid:
            return False, "Subscription not found; asked the customer.", \
                "Thanks for your message. We could not find your subscription from this order. " \
                "Could you send the email address on your subscription?"
        now = R.parse_now(plan.get("now"))
        day = _g(sub, "delivery_day", "day", "deliveryDay") or ""
        box = R.next_open_box(day, now, await self._cutoff_table()) or now
        week = R.week_label(box, self.policy.week_style)
        when = box.strftime("%A %d %B")
        do = plan["do"]
        if do == "skip":
            await self._call("subscription_skip", subscription_id=sid, week=week, idempotency_key=f"{tid}:skip")
            return True, f"Skipped {week}.", f"Done: your box for {when} is skipped. Your deliveries carry on after that."
        if do == "pause":
            from datetime import timedelta
            until = R.week_label(box + timedelta(weeks=plan.get("weeks") or 1), self.policy.week_style)
            await self._call("subscription_pause", subscription_id=sid, until_week=until, idempotency_key=f"{tid}:pause")
            return True, f"Paused until {until}.", \
                f"Done: your subscription is paused from your box on {when} for {plan.get('weeks') or 1} week(s)."
        if do == "cancel":
            await self._call("subscription_cancel", subscription_id=sid, idempotency_key=f"{tid}:cancel")
            return True, "Cancelled.", "Done: your subscription is cancelled. We are sorry to see you go."
        # swap: never into a meal with a declared allergen (Declan)
        allergens = {str(a).lower() for a in (_g(sub, "allergens") or [])}
        target = await self._meal_for(sub, plan.get("swap_to") or "")
        if not target:
            return False, "Swap target not found; asked the customer.", \
                "Happy to swap. Which meal would you like instead? Please tell us its name from the menu."
        meal_name, meal_allergens = target
        clash = allergens & {str(a).lower() for a in meal_allergens}
        if clash:
            return True, f"Swap refused: {meal_name} contains {', '.join(sorted(clash))}.", \
                f"Sorry, we can't swap to {meal_name}: it contains {', '.join(sorted(clash))}, " \
                f"which your subscription lists as an allergen. Your box stays as it is."
        await self._call("subscription_swap", subscription_id=sid, meal=meal_name, idempotency_key=f"{tid}:swap")
        return True, f"Swapped to {meal_name} ({week}).", f"Done: {meal_name} is in your box for {when}."

    async def _meal_for(self, sub: dict, want: str) -> tuple[str, list] | None:
        """Find the meal the customer wants, with its allergens, in the subscription data."""
        want = want.lower().strip()
        pools = []
        for k in ("menu", "options", "alternatives", "available_meals", "meals", "swaps"):
            v = sub.get(k)
            if isinstance(v, list):
                pools += v
        for m in pools:
            name = m if isinstance(m, str) else _g(m, "name", "meal", "id", default="")
            if want and want.split()[0][:4] in str(name).lower():
                alls = [] if isinstance(m, str) else (_g(m, "allergens", "contains", default=[]) or [])
                return str(name), list(alls)
        return None

    # ---------- helpers ----------

    async def _cap(self, order_id: str, amount: int) -> int:
        try:
            p = await self.world.call("payments_get", retries=3, order_id=order_id)
            rem = _g(p, "remaining", "remaining_amount")
            if isinstance(rem, (int, float)):
                return max(0, min(amount, int(rem)))
        except WorldError as e:
            log.warning("payments_get %s: %s", order_id, e)
        return amount

    async def _call(self, tool: str, **args) -> Any:
        try:
            return await self.world.call(tool, **args)
        except WorldError as e:
            msg = str(e).lower()
            if tool == "teamchat_request_approval" and "channel" in msg and not str(args.get("channel", "")).startswith("#"):
                args["channel"] = "#" + args["channel"]
                return await self.world.call(tool, **args)
            if tool == "helpdesk_reply" and "merged" in msg:
                return {}
            raise

    def _count(self, plan: dict, summary: str) -> None:
        row = {"t": time.time(), "kind": plan.get("do"), "summary": summary, "order": plan.get("order_id")}
        stats = self.store.get("box_stats", "all") or []
        stats.append(row)
        self.store.put("box_stats", "all", stats[-500:])

    # ---------- the weekly packing report (work that is not a customer message) ----------

    async def on_packing(self, payload: dict, virtual_now: str) -> dict:
        week = str(_g(payload, "week") or R.week_label(R.parse_now(virtual_now), self.policy.week_style))
        prior = self.store.get("box_packing", week)
        if prior:
            return prior
        stats = self.store.get("box_stats", "all") or []
        counts: dict[str, int] = {}
        for s in stats:
            counts[s["kind"]] = counts.get(s["kind"], 0) + 1
        try:
            cut = await self._cutoff_table()
        except Exception:  # noqa: BLE001
            cut = R.DEFAULT_CUTOFFS
        summary = (f"Packing report {week}. Delivery days: Tuesday, Thursday, Saturday; cutoffs (Irish time): "
                   + ", ".join(f"{k} boxes close {v}" for k, v in cut.items())
                   + ". Changes handled by the box desk so far: "
                   + (", ".join(f"{k}: {v}" for k, v in sorted(counts.items())) or "none") + ".")
        await self._call("kitchen_file_packing_report", week=week, summary=summary, idempotency_key=f"packing:{week}")
        res = {"status": "handled", "summary": f"Packing report filed for {week}."}
        self.store.put("box_packing", week, res)
        return res
