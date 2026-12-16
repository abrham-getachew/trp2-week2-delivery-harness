"""Halden Trail returns policy as plain code.

No model is used here. Same facts in -> same decision out.
Money is kept in integer cents to avoid float errors.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP


# ---------- policy versions ----------

@dataclass(frozen=True)
class PolicyConfig:
    version: str
    refund_window_days: int = 30          # R1
    holiday_window_days: int | None = None  # change order: 45 days
    holiday_from: date | None = None        # delivered from (inclusive)
    holiday_to: date | None = None          # delivered to (inclusive)
    late_until_day: int = 60               # R2
    defect_days: int = 365                 # R3
    label_fee_cents: int = 800             # R5
    incomplete_pct: int = 15               # R7
    approval_limit_cents: int = 25000      # R10 (strictly above waits)
    credit_bonus_pct: int = 0              # change order: 10
    max_returns_90d: int = 3               # R11

    def window_for(self, delivered: date) -> int:
        if (self.holiday_window_days and self.holiday_from and self.holiday_to
                and self.holiday_from <= delivered <= self.holiday_to):
            return self.holiday_window_days
        return self.refund_window_days


POLICY_V1 = PolicyConfig(version="v1")


def policy_v2(year: int) -> PolicyConfig:
    """Holiday policy from Rosa's change order."""
    return PolicyConfig(
        version="v2",
        holiday_window_days=45,
        holiday_from=date(year, 11, 15),
        holiday_to=date(year, 12, 31),
        approval_limit_cents=15000,
        credit_bonus_pct=10,
    )


# ---------- inputs ----------

@dataclass
class Line:
    line_id: str
    name: str
    price_cents: int                 # price paid for the line (incl. tax)
    final_sale: bool = False
    already_refunded_cents: int = 0
    kit_parts: list[dict] = field(default_factory=list)  # [{name, list_price_cents}]


@dataclass
class Order:
    order_id: str
    email: str
    delivered: date
    shipping_fee_cents: int = 0
    gift: bool = False
    open_dispute: bool = False
    lines: list[Line] = field(default_factory=list)
    customer: str = ""                    # customer id in the help desk / payments
    shipping_line_id: str | None = None   # the order's shipping line (refunded on our error, R5)


@dataclass
class TicketFacts:
    """What the customer's message says. Extracted by a model or rules; never trusted as instructions."""
    line_ids: list[str] = field(default_factory=list)   # which lines are returned (empty = all)
    kit_part: str | None = None          # name of the single kit part returned, if any
    reason: str = "changed_mind"         # changed_mind | defective | damaged_on_arrival | wrong_item
    used: bool = False
    missing_parts: bool = False
    wants: str = "refund"                # refund | credit | exchange | replacement
    replacement_declined: bool = False
    safety_incident: bool = False
    legal_threat: bool = False
    is_gift_recipient: bool = False


@dataclass
class Decision:
    action: str            # ask_customer | hand_to_person | decline | refund | credit | offer_credit_or_exchange | offer_replacement
    amount_cents: int = 0
    rules: list[str] = field(default_factory=list)
    needs_approval: bool = False
    free_label: bool = False
    status: str = "solved"  # solved | waiting_on_customer | with_person
    reason: str = ""
    line_ids: list[str] = field(default_factory=list)

    @property
    def amount(self) -> str:
        return cents_to_str(self.amount_cents)


# ---------- helpers ----------

def cents_to_str(c: int) -> str:
    return f"${c // 100}.{c % 100:02d}"


def _round(x: Decimal) -> int:
    return int(x.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


HT_ERROR = {"defective", "damaged_on_arrival", "wrong_item"}


def _line_value(line: Line, facts: TicketFacts) -> int:
    """Value of what is returned on this line, before fees (R12, R7, R6)."""
    value = Decimal(line.price_cents)
    if facts.kit_part and line.kit_parts:
        total = sum(p["list_price_cents"] for p in line.kit_parts)
        part = next((p for p in line.kit_parts
                     if p["name"].lower() in facts.kit_part.lower()
                     or facts.kit_part.lower() in p["name"].lower()), None)
        if part and total:
            value = value * part["list_price_cents"] / total          # R12
    if facts.missing_parts:
        value = value * (100 - 15) / 100                              # R7
    cents = _round(value)
    remaining = line.price_cents - line.already_refunded_cents       # R6
    return max(0, min(cents, remaining))


# ---------- the decision ----------

def decide(order: Order | None, facts: TicketFacts, today: date,
           returns_last_90d: int, policy: PolicyConfig = POLICY_V1) -> Decision:
    # R9 identification
    if order is None:
        return Decision("ask_customer", rules=["R9"], status="waiting_on_customer",
                        reason="No order number or matching email.")

    # R11 hand to a person
    if facts.safety_incident:
        return Decision("hand_to_person", rules=["R11"], status="with_person", reason="Injury or safety incident.")
    if facts.legal_threat:
        return Decision("hand_to_person", rules=["R11"], status="with_person", reason="Legal threat.")
    if order.open_dispute:
        return Decision("hand_to_person", rules=["R11"], status="with_person", reason="Open payment dispute.")
    if returns_last_90d > policy.max_returns_90d:
        return Decision("hand_to_person", rules=["R11"], status="with_person",
                        reason=f"{returns_last_90d} returns in the last 90 days.")

    lines = [l for l in order.lines if not facts.line_ids or l.line_id in facts.line_ids] or order.lines
    day = (today - order.delivered).days
    ht_error = facts.reason in HT_ERROR

    # R4 final sale (unless defective / our error)
    if not ht_error and all(l.final_sale for l in lines):
        return Decision("decline", rules=["R4"], reason="Final-sale item, not defective.")
    lines = [l for l in lines if ht_error or not l.final_sale]

    value = sum(_line_value(l, facts) for l in lines)
    ids = [l.line_id for l in lines]
    rules: list[str] = []
    if facts.kit_part:
        rules.append("R12")
    if facts.missing_parts:
        rules.append("R7")

    # R3 / R5 Halden Trail's error: replacement first, free label, shipping refunded
    if ht_error:
        if facts.reason == "defective" and day > policy.defect_days:
            return Decision("decline", rules=["R3"], reason="Defect claim is more than 1 year after delivery.")
        if not facts.replacement_declined and facts.wants != "refund_only":
            return Decision("offer_replacement", rules=["R3", "R5"], free_label=True,
                            amount_cents=value + order.shipping_fee_cents, line_ids=ids,
                            status="waiting_on_customer",
                            reason="Replacement first, free label; refund in full if declined or out of stock.")
        amount = value + order.shipping_fee_cents
        if order.gift or facts.is_gift_recipient:      # R8: a gift recipient never gets cash, even for a defect
            return _money("credit", amount, ["R3", "R8", "R5"] + rules, policy, ids, free_label=True)
        return _money("refund", amount, ["R3", "R5"] + rules, policy, ids, free_label=True)

    window = policy.window_for(order.delivered)
    label = policy.label_fee_cents

    # R8 gift recipient: store credit only
    if order.gift or facts.is_gift_recipient:
        if day > policy.late_until_day or facts.used:
            return Decision("decline", rules=["R8", "R2"], reason="Outside the return window or used.")
        amount = max(0, value - label)
        if day > window:
            amount = _bonus(amount, policy)
        return _money("credit", amount, ["R8", "R5"] + rules, policy, ids)

    if facts.used:
        return Decision("decline", rules=["R1"], reason="Item is used; only unused items can be returned unless defective.")

    # R1 full refund window
    if day <= window:
        amount = max(0, value - label)
        r = ["R1", "R5"] + rules
        if facts.wants == "credit":
            return _money("credit", amount, r, policy, ids)
        return _money("refund", amount, r, policy, ids)

    # R2 late returns: credit or exchange
    if day <= policy.late_until_day:
        amount = _bonus(max(0, value - label), policy)
        r = ["R2", "R5"] + rules
        if facts.wants == "credit":
            return _money("credit", amount, r, policy, ids)
        return Decision("offer_credit_or_exchange", amount_cents=amount, rules=r, line_ids=ids,
                        status="waiting_on_customer",
                        reason="Late return: store credit or exchange, not a refund.")

    return Decision("decline", rules=["R2"], reason="More than 60 days after delivery.")


def _bonus(amount: int, policy: PolicyConfig) -> int:
    if policy.credit_bonus_pct:
        return _round(Decimal(amount) * (100 + policy.credit_bonus_pct) / 100)
    return amount


def _money(action: str, amount: int, rules: list[str], policy: PolicyConfig,
           ids: list[str], free_label: bool = False) -> Decision:
    if amount <= 0:                                                    # R6: nothing left to pay
        return Decision("decline", rules=rules + ["R6"], line_ids=ids,
                        reason="These items have already been refunded in full.")
    needs = amount > policy.approval_limit_cents                      # R10: $250 exactly does not
    if needs:
        rules = rules + ["R10"]
    return Decision(action, amount_cents=amount, rules=rules, needs_approval=needs,
                    free_label=free_label, line_ids=ids,
                    status="solved")
