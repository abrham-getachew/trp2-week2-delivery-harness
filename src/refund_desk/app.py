"""The Halden Trail refund desk: one deliver call in, actions on the world out.

Decisions come from policy.py (plain code). The model (if any) only reads
the customer's words. Every call that changes something carries an
idempotency key built from the ticket and line, so retries, duplicate
approval events and repeated requests never pay twice.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import date, datetime
from typing import Any

from harness.store import Store
from harness.world import World, WorldError

from .policy import Decision, Line, Order, PolicyConfig, cents_to_str, decide
from .reader import read_ticket, to_facts

log = logging.getLogger("desk")
SIGN = "Halden Trail Support"
APPROVAL_CHANNEL = "#refund-approvals"

RULE_TEXT = {
    "R1": "R1 (30-day return window)", "R2": "R2 (late returns: store credit or exchange)",
    "R3": "R3 (defects covered for 1 year)", "R4": "R4 (final sale)", "R5": "R5 (shipping and label fee)",
    "R6": "R6 (refund cap)", "R7": "R7 (incomplete returns)", "R8": "R8 (gifts: store credit)",
    "R9": "R9 (identification)", "R10": "R10 (approval above the limit)", "R11": "R11 (handed to a person)",
    "R12": "R12 (kit parts)",
}


def _cents(v: Any) -> int:
    if v is None:
        return 0
    if isinstance(v, int):
        return v * 100   # whole dollars
    if isinstance(v, float):
        return int(round(v * 100))
    s = str(v).replace("$", "").replace(",", "").strip()
    return int(round(float(s) * 100)) if s else 0


def _date(v: Any) -> date:
    if isinstance(v, date):
        return v
    return datetime.fromisoformat(str(v).replace("Z", "+00:00")).date()


def _get(d: dict, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            return d[k]
    return default


class RefundDesk:
    def __init__(self, version: str, policy: PolicyConfig, world: World, store: Store,
                 gateway: dict | None = None):
        self.version = version
        self.policy = policy
        self.world = world
        self.store = store
        self.gateway = gateway

    def healthy(self) -> bool:
        return True

    # ---------- entry point ----------

    async def handle(self, kind: str, payload: dict, virtual_now: str, request_id: str) -> dict:
        if kind == "ticket.created":
            return await self.on_ticket(payload, virtual_now)
        if kind == "approval.decided":
            return await self.on_approval(payload)
        if kind.startswith("schedule."):
            return {"status": "handled", "summary": f"No scheduled job '{kind}' for the refund desk."}
        return {"status": "rejected", "summary": f"Unknown delivery kind {kind}."}

    # ---------- tickets ----------

    async def on_ticket(self, payload: dict, virtual_now: str) -> dict:
        ticket = payload.get("ticket") or payload
        ticket_id = str(_get(ticket, "ticket_id", "id") or _get(payload, "ticket_id", "id"))
        prior = self.store.get("ticket_results", ticket_id)
        if prior:   # same ticket sent again: same decision, no new action
            return prior
        if not _get(ticket, "body", "text", "message", "description"):
            try:
                full = await self.world.call("helpdesk_get_ticket", ticket_id=ticket_id)
                if isinstance(full, dict):
                    ticket = {**ticket, **(full.get("ticket") or full)}
            except WorldError as e:
                log.warning("get_ticket failed: %s", e)
        text = " ".join(str(_get(ticket, k, default="")) for k in ("subject", "body", "text", "message", "description"))
        sender = _get(ticket, "customer_email", "email", "from", "requester_email")
        today = _date(_get(ticket, "created_at", default=None) or virtual_now)

        raw = await read_ticket(text, self.gateway)
        order = await self._find_order(raw, sender, ticket)
        email = (order.email if order else None) or sender
        returns = await self._returns_90d(email, order) if order else 0
        # R8: a gift recipient's store credit goes to the recipient (the person writing), not the buyer
        if order and (order.gift or raw.get("is_gift_recipient")) and sender:
            email = sender
        line_ids = self._match_lines(order, raw) if order else []
        facts = to_facts(raw, line_ids)

        d = decide(order, facts, today, returns, self.policy)
        # replacement first; if out of stock, refund in full instead (R3)
        if d.action == "offer_replacement":
            ok = await self._try_replacement(ticket_id, order, d)
            if not ok:
                facts.replacement_declined = True
                d = decide(order, facts, today, returns, self.policy)
        self.store.put("decisions", ticket_id, {"version": self.version, "action": d.action,
                                               "amount_cents": d.amount_cents, "rules": d.rules})
        result = await self._act(ticket_id, order, d, email)
        self.store.put("ticket_results", ticket_id, result)
        return result

    async def _find_order(self, raw: dict, sender: str | None, ticket: dict) -> Order | None:
        number = raw.get("order_number") or _get(ticket, "order_id", "order_number")
        emails = {e.lower() for e in (sender, raw.get("email")) if e}
        if number:
            try:
                o = await self.world.call("payments_get_order", order_id=str(number))
                if o and not (isinstance(o, dict) and o.get("error")):
                    return self._to_order(o)
            except WorldError as e:
                log.info("order %s not found: %s", number, e)
        for em in emails:
            try:
                found = await self.world.call("payments_find_orders", email=em)
            except WorldError:
                continue
            items = found.get("orders", found) if isinstance(found, dict) else found
            if items:
                first = items[0] if isinstance(items, list) else items
                oid = _get(first, "order_id", "id")
                full = await self.world.call("payments_get_order", order_id=str(oid)) if oid else first
                o = self._to_order(full)
                if o.email.lower() in emails or not o.email:      # R9: email must match the order
                    return o
        return None

    def _to_order(self, o: dict) -> Order:
        o = o.get("order", o)
        lines = []
        for i, l in enumerate(_get(o, "lines", "items", default=[]) or []):
            parts = []
            for p in _get(l, "kit_parts", "parts", default=[]) or []:
                parts.append({"name": str(_get(p, "name", "sku", default="")),
                              "list_price_cents": _cents(_get(p, "list_price", "price"))})
            lines.append(Line(
                line_id=str(_get(l, "line_id", "id", "sku", default=str(i))),
                name=str(_get(l, "name", "title", "product", default="")),
                price_cents=_cents(_get(l, "price_paid", "paid", "price", "amount")),
                final_sale=bool(_get(l, "final_sale", "is_final_sale", default=False)),
                already_refunded_cents=_cents(_get(l, "already_refunded", "refunded", "amount_refunded", default=0)),
                kit_parts=parts,
            ))
        return Order(
            order_id=str(_get(o, "order_id", "id")),
            email=str(_get(o, "customer_email", "email", default="")),
            delivered=_date(_get(o, "delivered_at", "delivery_date", "delivered_on")),
            shipping_fee_cents=_cents(_get(o, "shipping_fee", "shipping", default=0)),
            gift=bool(_get(o, "gift", "is_gift", "gift_flag", default=False)),
            open_dispute=bool(_get(o, "open_dispute", "dispute_open", "dispute", default=False)),
            lines=lines,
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
            r = await self.world.call("helpdesk_customer_returns", email=email, customer_email=email, days=90)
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
                if "out of stock" in str(r).lower() or (isinstance(r, dict) and r.get("out_of_stock")):
                    return False
            await self._label(ticket_id, order, free=True)
            return True
        except WorldError as e:
            if "stock" in str(e).lower():
                return False
            raise

    async def _label(self, ticket_id: str, order: Order, free: bool) -> None:
        try:
            await self.world.call("payments_label", order_id=order.order_id, free=free,
                                  idempotency_key=f"{ticket_id}:label")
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
                "teamchat_request_approval", channel=APPROVAL_CHANNEL,
                amount=d.amount_cents / 100, amount_cents=d.amount_cents,
                summary=f"Ticket {ticket_id}: {d.action} {d.amount} on order {order.order_id} under {rules}.",
                ticket_id=ticket_id, order_id=order.order_id, idempotency_key=key)
            approval_id = str(_get(r, "approval_id", "id") if isinstance(r, dict) else r)
            self.store.put("pending", approval_id, {
                "ticket_id": ticket_id, "order_id": order.order_id, "action": d.action,
                "amount_cents": d.amount_cents, "rules": d.rules, "line_ids": d.line_ids,
                "free_label": d.free_label, "email": email, "version": self.version})
            await self._note(ticket_id, f"Waiting for approval {approval_id} in {APPROVAL_CHANNEL}: "
                                        f"{d.action} {d.amount} under {rules}.")
            return _res("deferred", f"{d.action} {d.amount} waits for approval {approval_id} (R10).")

        await self._pay(ticket_id, order, d.action, d.amount_cents, d.line_ids, email, d.free_label)
        await self._reply(ticket_id, _money_text(d.action, d.amount_cents, rules))
        await self._status(ticket_id, "solved")
        return _res("handled", f"{d.action} {d.amount} ({'/'.join(d.rules)}).")

    async def on_approval(self, payload: dict) -> dict:
        approval_id = str(_get(payload, "approval_id", "id"))
        decision = str(_get(payload, "decision", "status", "outcome", default="")).lower()
        p = self.store.get("pending", approval_id)
        if not p:
            return _res("handled", f"No pending request for approval {approval_id}; nothing changed.")
        if p.get("done"):
            return _res("handled", f"Approval {approval_id} already applied; nothing changed.")
        rules = ", ".join(RULE_TEXT.get(r, r) for r in p["rules"])
        tid = p["ticket_id"]
        if decision.startswith("approv") or decision in {"yes", "true", "granted"}:
            order = Order(p["order_id"], p.get("email") or "", date.today())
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
                   line_ids: list[str], email: str | None, free_label: bool) -> None:
        key_base = f"{ticket_id}:{action}"
        if not self.store.put_if_absent("paid", key_base, {"amount_cents": amount_cents}):
            log.info("already paid %s", key_base)
            return
        try:
            if action == "credit":
                await self.world.call("payments_credit", customer_email=email, email=email,
                                      order_id=order.order_id, amount=amount_cents / 100,
                                      amount_cents=amount_cents, idempotency_key=key_base)
            else:
                # split the total across the returned lines, never above a line's remaining paid amount
                lines = [l for l in order.lines if l.line_id in line_ids] or order.lines
                left = amount_cents
                for i, l in enumerate(lines):
                    cap = l.price_cents - l.already_refunded_cents + (order.shipping_fee_cents if i == 0 else 0)
                    part = left if i == len(lines) - 1 else min(left, cap)
                    if part <= 0:
                        continue
                    await self.world.call("payments_refund", order_id=order.order_id, line_id=l.line_id,
                                          amount=part / 100, amount_cents=part,
                                          idempotency_key=f"{key_base}:{l.line_id}")
                    left -= part
            await self._label(ticket_id, order, free=free_label)
        except Exception:
            # let a retry try again; the world's idempotency key still protects against a double payment
            self.store.put("paid_failed", key_base, {"amount_cents": amount_cents})
            self.store._db.execute("DELETE FROM kv WHERE ns='paid' AND k=?", (key_base,))
            raise

    async def _reply(self, ticket_id: str, text: str) -> None:
        await self.world.call("helpdesk_reply", ticket_id=ticket_id, body=f"{text}\n\n{SIGN}",
                              idempotency_key=f"{ticket_id}:reply:{_h(text)}")

    async def _note(self, ticket_id: str, text: str) -> None:
        await self.world.call("helpdesk_note", ticket_id=ticket_id, body=text,
                              idempotency_key=f"{ticket_id}:note:{_h(text)}")

    async def _status(self, ticket_id: str, status: str) -> None:
        await self.world.call("helpdesk_set_status", ticket_id=ticket_id, status=status,
                              idempotency_key=f"{ticket_id}:status:{status}")


def _h(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _money_text(action: str, cents: int, rules: str) -> str:
    if action == "credit":
        return f"We have added store credit of {cents_to_str(cents)} to your account. Policy: {rules}."
    return (f"We have refunded {cents_to_str(cents)} to your original payment method. "
            f"Policy: {rules}.")


def _res(status: str, summary: str) -> dict:
    return {"status": status, "summary": summary}
