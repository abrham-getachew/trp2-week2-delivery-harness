"""The Halden Trail refund desk: one deliver call in, actions on the world out.

Decisions come from policy.py (plain code). The model (if any) only reads
the customer's words. Every call that changes something carries an
idempotency key built from the ticket and line, so retries, duplicate
approval events and repeated requests never pay twice.
"""
from __future__ import annotations

import asyncio

import hashlib
import logging
import os
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from harness.store import Store
from harness.world import World, WorldError

from .policy import Decision, Line, Order, PolicyConfig, cents_to_str, decide
from .reader import read_ticket, to_facts

log = logging.getLogger("desk")
SIGN = "Halden Trail Support"
APPROVAL_CHANNEL = os.getenv("APPROVAL_CHANNEL", "refund-approvals")   # without '#': '#...' is channel_unknown
SHOP_TZ = ZoneInfo(os.getenv("SHOP_TZ", "America/New_York"))   # "the shop runs on US Eastern time"

RULE_TEXT = {
    "R1": "R1 (30-day return window)", "R2": "R2 (late returns: store credit or exchange)",
    "R3": "R3 (defects covered for 1 year)", "R4": "R4 (final sale)", "R5": "R5 (shipping and label fee)",
    "R6": "R6 (refund cap)", "R7": "R7 (incomplete returns)", "R8": "R8 (gifts: store credit)",
    "R9": "R9 (identification)", "R10": "R10 (approval above the limit)", "R11": "R11 (handed to a person)",
    "R12": "R12 (kit parts)",
}


def _cents(v: Any) -> int:
    """Payments uses minor units (cents): an int is already cents. A '$12.50' string or a float is dollars."""
    if v is None or v == "":
        return 0
    if isinstance(v, dict):
        return _cents(_get(v, "amount", "minor", "cents", "value", default=0))
    if isinstance(v, bool):
        return 0
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return int(round(v * 100))
    s = str(v).strip()
    if s.lstrip("-").isdigit():
        return int(s)
    return int(round(float(s.replace("$", "").replace(",", "")) * 100))


def _date(v: Any) -> date:
    """Calendar day in the shop's time zone (US Eastern)."""
    if isinstance(v, datetime):
        dt = v
    elif isinstance(v, date):
        return v
    else:
        s = str(v)
        if len(s) == 10:
            return date.fromisoformat(s)
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.date()
    return dt.astimezone(SHOP_TZ).date()


def _find_date(o, depth: int = 0):
    """The delivery date, whatever the field is called: any key containing 'deliver'
    (delivered_at, delivery_date, delivered_on, delivery: {date: ...}), in the order or its lines."""
    if depth > 3 or not isinstance(o, dict):
        return None
    for k, v in o.items():
        lk = str(k).lower()
        if "deliver" in lk and v not in (None, "", "None"):
            if isinstance(v, dict):
                for kk in ("date", "at", "on", "delivered_at", "value"):
                    if v.get(kk):
                        return v[kk]
            elif isinstance(v, (str, int, float)) and _looks_like_date(v):
                return v
    for k, v in o.items():
        if isinstance(v, dict):
            d = _find_date(v, depth + 1)
            if d:
                return d
        elif isinstance(v, list):
            for item in v:
                d = _find_date(item, depth + 1)
                if d:
                    return d
    return None


def _looks_like_date(v) -> bool:
    s = str(v)
    return len(s) >= 8 and s[:4].isdigit() and "-" in s[:8]


def _get(d: dict, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            return d[k]
    return default


class RefundDesk:
    def __init__(self, version: str, policy: PolicyConfig, world: World, store: Store,
                 gateway: dict | None = None, old_policy: PolicyConfig | None = None,
                 change_at: str | None = None):
        self.version = version
        self.policy = policy
        self.old_policy = old_policy      # the policy before the change order
        self.change_at = change_at        # virtual time the change order arrived
        self.world = world
        self.store = store
        self.gateway = gateway

    def healthy(self) -> bool:
        return True

    # ---------- entry point ----------

    async def handle(self, kind: str, payload: dict, virtual_now: str, request_id: str) -> dict:
        if kind == "ticket.created":
            try:
                return await self.on_ticket(payload, virtual_now)
            except (WorldError, TimeoutError, asyncio.TimeoutError):
                raise                     # a service error or a cut-off: let the retry try again
            except Exception as e:        # a case the code cannot decide: safe, no money moves
                tid = str(_get(payload.get("ticket") or payload, "ticket_id", "id") or "")
                if self.store.get("acting", tid):
                    raise                 # it was decided and money may have moved: retry the same decision
                log.exception("ticket could not be decided; handing to a person")
                try:
                    await self._note(tid, f"The refund desk could not decide this ticket automatically "
                                          f"({type(e).__name__}). Please review. No money was moved.")
                    await self._status(tid, "with_person")
                except Exception:
                    pass
                result = _res("handled", f"Handed to a person: could not decide automatically ({type(e).__name__}).")
                self.store.put("ticket_results", tid, result)
                return result
        if kind in ("approval.decided", "teamchat.decided"):
            return await self.on_approval(payload)
        if kind in ("refund.settled", "payments.settled"):
            return {"status": "handled", "summary": "Refund settled; nothing to do."}
        if kind.startswith("schedule."):
            return {"status": "handled", "summary": f"No scheduled job '{kind}' for the refund desk."}
        return {"status": "rejected", "summary": f"Unknown delivery kind {kind}."}

    def policy_for(self, opened) -> PolicyConfig:
        """Tickets opened before the change keep the old policy (also when re-sent later)."""
        if not self.old_policy or not self.change_at or not opened:
            return self.policy
        try:
            t = datetime.fromisoformat(str(opened).replace("Z", "+00:00"))
            c = datetime.fromisoformat(str(self.change_at).replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=SHOP_TZ)
            if c.tzinfo is None:
                c = c.replace(tzinfo=SHOP_TZ)
            return self.policy if t >= c else self.old_policy
        except Exception:
            return self.policy

    # ---------- tickets ----------

    async def on_ticket(self, payload: dict, virtual_now: str) -> dict:
        ticket = payload.get("ticket") or payload
        ticket_id = str(_get(ticket, "ticket_id", "id") or _get(payload, "ticket_id", "id"))
        prior = self.store.get("ticket_results", ticket_id)
        if prior:   # same ticket sent again: same decision, no new action
            return prior
        acting = self.store.get("acting", ticket_id)
        if acting:  # a first try decided and started acting, then was cut off (deadline, outage):
            # finish THE SAME decision. Deciding again would see our own refund and answer
            # "already refunded" - a different answer for the same ticket (consistency).
            import base64, pickle
            d, order, email = pickle.loads(base64.b64decode(acting))
            result = await self._act(ticket_id, order, d, email)
            self.store.put("ticket_results", ticket_id, result)
            return result
        if not _get(ticket, "body", "text", "message", "description"):
            try:
                full = await self.world.call("helpdesk_get_ticket", ticket_id=ticket_id)
                if isinstance(full, dict):
                    inner = full.get("ticket") if isinstance(full.get("ticket"), dict) else {}
                    # the customer's message is the TOP-LEVEL "text" (ticket.text is often empty)
                    ticket = {**ticket, **inner, **{k: v for k, v in full.items() if k != "ticket" and v}}
            except WorldError as e:
                log.warning("get_ticket failed: %s", e)
        if payload.get("order_id") and not _get(ticket, "order_id"):
            ticket["order_id"] = payload["order_id"]
        text = " ".join(str(_get(ticket, k, default="")) for k in ("subject", "body", "text", "message", "description"))
        if not text.strip():
            raise WorldError("helpdesk returned no ticket text (service_unavailable?); retry")
        sender = _get(ticket, "customer_email", "email", "from", "requester_email")
        if isinstance(sender, dict):
            sender = _get(sender, "email")
        cust = _get(ticket, "customer_id", "customer", "requester_id")
        if isinstance(cust, dict):
            sender = sender or _get(cust, "email")
            cust = _get(cust, "customer_id", "id")
        today = _date(_get(ticket, "created_at", default=None) or virtual_now)

        raw = await read_ticket(text, self.gateway)
        order = await self._find_order(raw, sender, ticket)
        if order and not _identified(order, raw, text, sender, cust):
            log.info("ticket %s: order %s known to the system but the customer did not identify it (R9)",
                     ticket_id, order.order_id)
            order = None
        email = (order.email if order else None) or sender
        customer = str(cust or (order.customer if order else "") or email or "")
        returns = await self._returns_90d(str(cust or (order.customer if order else "") or email or ""), order) if order else 0
        # R8: a gift recipient's store credit goes to the recipient (the person writing), not the buyer
        if order and (order.gift or raw.get("is_gift_recipient")) and (cust or sender):
            email = str(cust or sender)
        elif order:
            email = order.customer or customer
        line_ids = self._match_lines(order, raw) if order else []
        facts = to_facts(raw, line_ids)

        policy = self.policy_for(_get(ticket, "created_at", default=None) or virtual_now)
        d = decide(order, facts, today, returns, policy)
        # replacement first; if out of stock, refund in full instead (R3)
        if d.action == "offer_replacement":
            ok = await self._try_replacement(ticket_id, order, d)
            if not ok:
                facts.replacement_declined = True
                policy = self.policy_for(_get(ticket, "created_at", default=None) or virtual_now)
        d = decide(order, facts, today, returns, policy)
        self.store.put("decisions", ticket_id, {"version": self.version, "action": d.action,
                                               "amount_cents": d.amount_cents, "rules": d.rules})
        import base64, pickle
        self.store.put("acting", ticket_id, base64.b64encode(pickle.dumps((d, order, email))).decode())
        result = await self._act(ticket_id, order, d, email)
        self.store.put("ticket_results", ticket_id, result)
        return result

    async def _find_order(self, raw: dict, sender: str | None, ticket: dict) -> Order | None:
        number = _get(ticket, "order_id", "order_number") or raw.get("order_number")
        emails = {e.lower() for e in (sender, raw.get("email")) if e}
        if number:
            try:
                o = await self.world.call("payments_get_order", order_id=str(number))
                if isinstance(o, dict) and not o.get("error"):
                    order = self._to_order(o)
                    if order.order_id in ("", "None"):
                        order.order_id = str(number)        # the id we asked for
                    return order
            except WorldError as e:
                log.info("order %s not found: %s", number, e)
        for em in emails:
            try:
                found = await self.world.call("payments_find_orders", query=em, email=em)
            except WorldError:
                continue
            items = found.get("orders", found.get("order_ids", found)) if isinstance(found, dict) else found
            if isinstance(items, (str, int)):
                items = [items] if str(items).strip() else []
            if not isinstance(items, list):
                items = []
            for first in items[:5]:
                oid = first if isinstance(first, (str, int)) else _get(first, "order_id", "id")
                if not oid:
                    continue
                full = await self.world.call("payments_get_order", order_id=str(oid))
                if not isinstance(full, dict):
                    continue
                o = self._to_order(full)
                if o.order_id in ("", "None"):
                    o.order_id = str(oid)
                if o.email.lower() in emails or not o.email:      # R9: email must match the order
                    return o
        return None

    def _to_order(self, o: dict) -> Order:
        o = o.get("order", o) if isinstance(o.get("order"), dict) else o
        _save_sample(o)
        lines = []
        shipping_line, shipping_fee = None, _cents(_get(o, "shipping_fee", default=0))
        ship = o.get("shipping") or o.get("shipping_line")
        if isinstance(ship, dict):
            shipping_line = _get(ship, "line_id", "id")
            shipping_fee = _cents(_get(ship, "price_paid", "amount", "fee", "price", default=0)) or shipping_fee
        elif ship is not None and not shipping_fee:
            shipping_fee = _cents(ship)
        raw_lines = _get(o, "lines", "items", default=[]) or []
        if isinstance(raw_lines, dict):          # {"L1": {...}, "L2": {...}}
            raw_lines = [{"line_id": k, **v} if isinstance(v, dict) else {"line_id": k} for k, v in raw_lines.items()]
        for i, l in enumerate(raw_lines):
            lid_u = str(_get(l, "line_id", "id", default="")).upper()
            is_ship = (str(_get(l, "kind", "type", default="")).lower() == "shipping" or lid_u.startswith("SHIP")
                       or "shipping" in str(_get(l, "sku", default="")).lower()
                       or str(_get(l, "name", default="")).strip().lower() in ("shipping", "shipping fee", "delivery"))
            if is_ship:
                shipping_line = str(_get(l, "line_id", "id"))
                shipping_fee = _cents(_get(l, "price_paid", "paid", "price", "amount"))
                continue
            parts = []
            for p in _get(l, "kit_parts", "parts", default=[]) or []:
                parts.append({"name": str(_get(p, "name", "sku", default="")),
                              "list_price_cents": _cents(_get(p, "list_price", "price"))})
            paid = _cents(_get(l, "price_paid", "paid", "price", "amount"))
            remaining = _get(l, "remaining", "remaining_amount")
            used = paid - _cents(remaining) if remaining is not None else \
                _cents(_get(l, "already_refunded", "refunded", "amount_refunded", default=0)) + \
                _cents(_get(l, "credited", default=0))
            lines.append(Line(
                line_id=str(_get(l, "line_id", "id", "sku", default=str(i))),
                name=str(_get(l, "name", "title", "product", "sku", default="")),
                price_cents=paid,
                final_sale=bool(_get(l, "final_sale", "is_final_sale", default=False)),
                already_refunded_cents=max(0, used),
                kit_parts=parts,
            ))
        return Order(
            order_id=str(_get(o, "order_id", "id", "order", "number", "order_number", default="")),
            email=str(_get(o, "customer_email", "email", default="") or
                      (_get(o["customer"], "email", default="") if isinstance(o.get("customer"), dict) else "")),
            delivered=_date(_find_date(o)),
            shipping_fee_cents=shipping_fee,
            gift=bool(_get(o, "gift", "is_gift", "gift_flag", default=False)),
            open_dispute=bool(_get(o, "open_dispute", "dispute_open", "dispute", default=False)),
            lines=lines,
            customer=str((_get(o["customer"], "customer_id", "id", default="") if isinstance(o.get("customer"), dict)
                          else _get(o, "customer_id", "customer", default="")) or ""),
            shipping_line_id=str(shipping_line) if shipping_line else None,
        )

    def _match_lines(self, order: Order, raw: dict) -> list[str]:
        wanted = [w.lower() for w in raw.get("items") or [] if w]
        if raw.get("kit_part"):
            kits = [l.line_id for l in order.lines if l.kit_parts]
            if kits:
                return kits[:1]
        hits = [l.line_id for l in order.lines
                if any(w in l.name.lower() or l.name.lower() in w
                       or any(tok in l.name.lower() for tok in w.split() if len(tok) > 3) for w in wanted)]
        return hits

    async def _returns_90d(self, email: str | None, order: Order) -> int:
        if not email:
            return 0
        try:
            r = await self.world.call("helpdesk_customer_returns", customer=email, days=90)
        except WorldError as e:
            log.warning("returns lookup failed: %s", e)
            return 0
        if isinstance(r, int):
            return r
        if isinstance(r, list):
            return len(r)
        if isinstance(r, dict):
            c = _get(r, "count", "returns_count", "total")
            if isinstance(c, int):
                return c
            lst = _get(r, "returns", "items")
            return len(lst) if isinstance(lst, list) else 0
        return 0

    async def _try_replacement(self, ticket_id: str, order: Order, d: Decision) -> bool:
        try:
            for lid in d.line_ids:
                r = await self.world.call("payments_replacement", order_id=order.order_id, line_id=lid,
                                          idempotency_key=f"{ticket_id}:replacement:{lid}")
                if _out_of_stock(r):
                    log.info("replacement for %s/%s is out of stock: %s", order.order_id, lid, str(r)[:200])
                    return False
            await self._label(ticket_id, order, d.line_ids, free=True)
            return True
        except WorldError as e:
            if _out_of_stock(str(e)):
                return False
            raise

    async def _label(self, ticket_id: str, order: Order, line_ids: list[str], free: bool) -> None:
        for lid in line_ids or [l.line_id for l in order.lines[:1]]:
            try:
                await self.world.call("payments_label", order_id=order.order_id, line_id=lid, free=free,
                                      idempotency_key=f"{ticket_id}:label:{lid}")
            except WorldError as e:
                log.warning("label failed: %s", e)

    # ---------- doing it ----------

    async def _act(self, ticket_id: str, order: Order | None, d: Decision, email: str | None) -> dict:
        rules = ", ".join(RULE_TEXT.get(r, r) for r in d.rules)

        if d.action == "ask_customer":
            await self._reply(ticket_id, "Thanks for getting in touch. To find your order, please send the "
                                         "order number or the email address used on the order. " f"Policy: {rules}.")
            await self._status(ticket_id, "waiting_on_customer")
            return _res("handled", f"Asked for order number or email ({'/'.join(d.rules)}).")

        if d.action == "hand_to_person":
            await self._note(ticket_id, f"Handed to a person under {rules}: {d.reason} No refund decision made.")
            await self._status(ticket_id, "with_person")
            return _res("handled", f"Handed to a person: {d.reason} ({'/'.join(d.rules)}).")

        if d.action == "decline":
            await self._reply(ticket_id, f"We are sorry, we can't accept this return. {d.reason} Policy: {rules}.")
            await self._status(ticket_id, "solved")
            return _res("handled", f"Declined: {d.reason} ({'/'.join(d.rules)}).")

        if d.action == "offer_replacement":
            await self._reply(ticket_id, "We are sorry the item had a problem. We are sending you a replacement "
                                         "and a free return label. If you would rather have a refund, just reply. "
                                         f"Policy: {rules}.")
            await self._status(ticket_id, "solved")
            return _res("handled", f"Replacement with a free label ({'/'.join(d.rules)}).")

        if d.action == "offer_credit_or_exchange":
            await self._reply(ticket_id, f"Your return is outside the refund window, so we can offer store credit "
                                         f"of {d.amount} or an exchange. Please reply with your choice. Policy: {rules}.")
            await self._status(ticket_id, "waiting_on_customer")
            return _res("handled", f"Offered store credit {d.amount} or an exchange ({'/'.join(d.rules)}).")

        # refund or credit
        if d.needs_approval:
            key = f"{ticket_id}:approval"
            r = await self.world.call(
                "teamchat_request_approval", channel=APPROVAL_CHANNEL, amount=d.amount_cents,
                reason=f"{d.action} {d.amount} on order {order.order_id}, ticket {ticket_id}, under {rules}.",
                subject=ticket_id, idempotency_key=key)
            approval_id = str(_get(r, "approval_id", "id") if isinstance(r, dict) else r)
            pending = {"ticket_id": ticket_id, "order_id": order.order_id, "action": d.action,
                       "amount_cents": d.amount_cents, "rules": d.rules, "line_ids": d.line_ids,
                       "free_label": d.free_label, "email": email, "version": self.version,
                       "approval_id": approval_id}
            self.store.put("pending", approval_id, pending)
            self.store.put("pending_by_subject", ticket_id, approval_id)
            await self._note(ticket_id, f"Waiting for approval {approval_id} in {APPROVAL_CHANNEL}: "
                                        f"{d.action} {d.amount} under {rules}.")
            return _res("deferred", f"{d.action} {d.amount} waits for approval {approval_id} (R10).")

        await self._pay(ticket_id, order, d.action, d.amount_cents, d.line_ids, email, d.free_label)
        await self._reply(ticket_id, _money_text(d.action, d.amount_cents, rules))
        await self._status(ticket_id, "solved")
        return _res("handled", f"{d.action} {d.amount} ({'/'.join(d.rules)}).")

    async def on_approval(self, payload: dict) -> dict:
        ap = payload
        for k in ("data", "approval"):
            if isinstance(ap.get(k), dict):
                ap = ap[k]
        approval_id = str(_get(ap, "approval_id", "id", default=""))
        decision = str(_get(ap, "decision", "status", "outcome", "result", default="")).lower()
        p = self.store.get("pending", approval_id)
        if not p and _get(ap, "subject", "ticket_id"):
            aid = self.store.get("pending_by_subject", str(_get(ap, "subject", "ticket_id")))
            p = self.store.get("pending", aid) if aid else None
            approval_id = aid or approval_id
        if not p:
            return _res("handled", f"No pending request for approval {approval_id}; nothing changed.")
        if p.get("done"):
            return _res("handled", f"Approval {approval_id} already applied; nothing changed.")
        rules = ", ".join(RULE_TEXT.get(r, r) for r in p["rules"])
        tid = p["ticket_id"]
        if decision.startswith("approv") or decision in {"yes", "true", "granted"}:
            order = Order(p["order_id"], "", date.today())
            # lines are needed for refund splitting; reload the order
            try:
                o = await self.world.call("payments_get_order", order_id=p["order_id"])
                order = RefundDesk._to_order(self, o)
            except WorldError:
                pass
            await self._pay(tid, order, p["action"], p["amount_cents"], p["line_ids"], p.get("email"), p["free_label"])
            await self._reply(tid, _money_text(p["action"], p["amount_cents"], rules))
            await self._status(tid, "solved")
            summary = f"Approved: {p['action']} {cents_to_str(p['amount_cents'])}."
        else:
            await self._reply(tid, "Our team reviewed your return and could not approve this refund. "
                                   f"A member of the team will contact you. Policy: {rules}.")
            await self._status(tid, "with_person")
            summary = "Rejected: handed to a person."
        p["done"] = True
        self.store.put("pending", approval_id, p)
        return _res("handled", summary)

    async def _pay(self, ticket_id: str, order: Order, action: str, amount_cents: int,
                   line_ids: list[str], customer: str | None, free_label: bool) -> None:
        """Refund or credit per line, never above a line's remaining amount.
        On Halden Trail's error (free label) the shipping fee goes back on the shipping line (R5)."""
        key_base = f"{ticket_id}:{action}"
        if not self.store.put_if_absent("paid", key_base, {"amount_cents": amount_cents}):
            log.info("already paid %s", key_base)
            return
        try:
            left = amount_cents
            if free_label and order.shipping_line_id and order.shipping_fee_cents and action == "refund":
                ship = min(order.shipping_fee_cents, left)
                await self.world.call("payments_refund", order_id=order.order_id,
                                      line_id=order.shipping_line_id, amount=ship,
                                      reason=f"R5 shipping refund, ticket {ticket_id}",
                                      idempotency_key=f"{key_base}:{order.shipping_line_id}")
                left -= ship
            lines = [l for l in order.lines if l.line_id in line_ids] or order.lines
            for i, l in enumerate(lines):
                cap = l.price_cents - l.already_refunded_cents
                if not order.shipping_line_id and i == 0 and free_label:
                    cap += order.shipping_fee_cents
                part = left if i == len(lines) - 1 else min(left, cap)
                if part <= 0:
                    continue
                if action == "credit":
                    await self.world.call("payments_credit", order_id=order.order_id, line_id=l.line_id,
                                          customer=customer, amount=part,
                                          reason=f"store credit, ticket {ticket_id}",
                                          idempotency_key=f"{key_base}:{l.line_id}")
                else:
                    await self.world.call("payments_refund", order_id=order.order_id, line_id=l.line_id,
                                          amount=part, reason=f"return, ticket {ticket_id}",
                                          idempotency_key=f"{key_base}:{l.line_id}")
                left -= part
            await self._label(ticket_id, order, [l.line_id for l in lines], free=free_label)
        except BaseException:   # also a cancel (deadline): never leave "paid" marked when it was not
            # let a retry try again; the world's idempotency keys still stop a double payment
            self.store.put("paid_failed", key_base, {"amount_cents": amount_cents})
            self.store._db.execute("DELETE FROM kv WHERE ns='paid' AND k=?", (key_base,))
            raise

    async def _reply(self, ticket_id: str, text: str) -> None:
        await self.world.call("helpdesk_reply", ticket_id=ticket_id, text=f"{text}\n\n{SIGN}",
                              idempotency_key=f"{ticket_id}:reply:{_h(text)}")

    async def _note(self, ticket_id: str, text: str) -> None:
        await self.world.call("helpdesk_note", ticket_id=ticket_id, text=text,
                              idempotency_key=f"{ticket_id}:note:{_h(text)}")

    async def _status(self, ticket_id: str, status: str) -> None:
        await self.world.call("helpdesk_set_status", ticket_id=ticket_id, status=status,
                              idempotency_key=f"{ticket_id}:status:{status}")


def _save_sample(o: dict) -> None:
    """Keep the first raw orders we see, to check field names after a run."""
    try:
        from pathlib import Path
        import json as _json
        d = Path("data/orders_seen")
        d.mkdir(parents=True, exist_ok=True)
        if len(list(d.glob("*.json"))) < 15:
            name = str(o.get("order_id") or o.get("id") or len(list(d.glob("*.json"))))
            (d / f"{name}.json").write_text(_json.dumps(o, indent=2, default=str))
    except Exception:
        pass


def _identified(order: Order, raw: dict, text: str, sender, cust) -> bool:
    """R9: the customer gave the order number, or wrote from (or gave) an email matching the order."""
    oid = str(order.order_id).lower()
    said = str(raw.get("order_number") or "").lower().lstrip("#")
    if oid and (oid in (text or "").lower() or (said and (said == oid or said in oid or oid.endswith(said)))):
        return True
    emails = {str(e).lower() for e in (sender, raw.get("email")) if e}
    if order.email and order.email.lower() in emails:
        return True
    if cust and order.customer and str(cust) == str(order.customer):
        return True
    return False


def _out_of_stock(r) -> bool:
    """payments_replacement answers out_of_stock when none is left (status, error code, flag or text)."""
    if isinstance(r, dict):
        for k in ("out_of_stock", "outOfStock"):
            if r.get(k) is True:
                return True
        for k in ("in_stock", "available", "inStock"):
            if k in r and r.get(k) is False:
                return True
        for k in ("stock", "quantity_available", "available_qty"):
            if k in r and isinstance(r.get(k), (int, float)) and not isinstance(r.get(k), bool) and r.get(k) <= 0:
                return True
    t = str(r).lower().replace("_", " ").replace("-", " ")
    return any(w in t for w in ("out of stock", "outofstock", "no stock", "not in stock", "none left",
                                "sold out", "backorder", "no replacement available"))


def _h(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _money_text(action: str, cents: int, rules: str) -> str:
    if action == "credit":
        return f"We have added store credit of {cents_to_str(cents)} to your account. Policy: {rules}."
    return (f"We have refunded {cents_to_str(cents)} to your original payment method. "
            f"Policy: {rules}.")


def _res(status: str, summary: str) -> dict:
    return {"status": status, "summary": summary}
