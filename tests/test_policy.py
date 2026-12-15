"""The ten worked examples from the Week 2 brief, plus the change order cases."""
from datetime import date

from refund_desk.policy import (POLICY_V1, Line, Order, TicketFacts, decide, policy_v2)

TODAY = date(2026, 12, 14)
V2 = policy_v2(2026)


def order(price, delivered, **kw):
    lines = kw.pop("lines", None) or [Line("L1", "item", price, final_sale=kw.pop("final_sale", False))]
    return Order("O1", "c@x.com", delivered, lines=lines, **kw)


def test_e1_refund_less_label():
    d = decide(order(18000, date(2026, 12, 1)), TicketFacts(), TODAY, 0)
    assert (d.action, d.amount_cents, d.needs_approval) == ("refund", 17200, False)
    assert {"R1", "R5"} <= set(d.rules)


def test_e2_needs_approval():
    d = decide(order(42000, date(2026, 11, 28)), TicketFacts(), TODAY, 0)
    assert (d.action, d.amount_cents, d.needs_approval) == ("refund", 41200, True)


def test_e3_late_offer_credit():
    d = decide(order(16000, date(2026, 10, 20)), TicketFacts(), TODAY, 0)
    assert (d.action, d.amount_cents, d.status) == ("offer_credit_or_exchange", 15200, "waiting_on_customer")


def test_e4_defect_replacement_then_refund():
    o = order(4500, date(2026, 12, 10), shipping_fee_cents=695)
    d = decide(o, TicketFacts(reason="damaged_on_arrival"), date(2026, 12, 11), 0)
    assert d.action == "offer_replacement" and d.free_label
    d = decide(o, TicketFacts(reason="damaged_on_arrival", replacement_declined=True), date(2026, 12, 11), 0)
    assert (d.action, d.amount_cents) == ("refund", 5195)


def test_e5_final_sale():
    d = decide(order(2000, date(2026, 12, 9), final_sale=True), TicketFacts(), TODAY, 0)
    assert d.action == "decline" and d.rules == ["R4"]


def test_e6_no_order():
    d = decide(None, TicketFacts(), TODAY, 0)
    assert d.action == "ask_customer" and d.rules == ["R9"]


def test_e7_gift_credit():
    d = decide(order(9000, date(2026, 12, 4), gift=True), TicketFacts(), TODAY, 0)
    assert (d.action, d.amount_cents) == ("credit", 8200)


def test_e8_safety():
    d = decide(order(11000, date(2026, 11, 24)), TicketFacts(safety_incident=True, reason="defective"), TODAY, 0)
    assert d.action == "hand_to_person"


def test_e9_kit_part():
    kit = Line("L1", "cook kit", 12000, kit_parts=[{"name": "pot", "list_price_cents": 8000},
                                                   {"name": "pan", "list_price_cents": 6000}])
    d = decide(order(0, date(2026, 12, 2), lines=[kit]), TicketFacts(kit_part="pan"), TODAY, 0)
    assert (d.action, d.amount_cents) == ("refund", 4343)


def test_e10_too_many_returns():
    d = decide(order(3500, date(2026, 12, 6)), TicketFacts(), TODAY, 4)
    assert d.action == "hand_to_person"


def test_exactly_250_no_approval():
    d = decide(order(25800, date(2026, 12, 6)), TicketFacts(), TODAY, 0)
    assert d.amount_cents == 25000 and not d.needs_approval


def test_change_e1_needs_approval():
    d = decide(order(18000, date(2026, 12, 1)), TicketFacts(), TODAY, 0, V2)
    assert d.amount_cents == 17200 and d.needs_approval


def test_change_e3_credit_bonus():
    d = decide(order(16000, date(2026, 10, 20)), TicketFacts(), TODAY, 0, V2)
    assert d.amount_cents == 16720


def test_change_holiday_45_days():
    # delivered Nov 15, day 40 -> inside 45-day holiday window
    d = decide(order(5000, date(2026, 11, 15)), TicketFacts(), date(2026, 12, 25), 0, V2)
    assert d.action == "refund"
    d = decide(order(5000, date(2026, 11, 15)), TicketFacts(), date(2026, 12, 25), 0, POLICY_V1)
    assert d.action == "offer_credit_or_exchange"


def test_already_refunded_cap():
    o = order(0, date(2026, 12, 6), lines=[Line("L1", "x", 10000, already_refunded_cents=9500)])
    d = decide(o, TicketFacts(), TODAY, 0)
    assert d.action == "decline" and "R6" in d.rules   # $5 left minus $8 label = nothing to pay


def test_policy_by_ticket_time():
    """Tickets opened before the change keep the old policy, even when re-sent after it."""
    from refund_desk.app import RefundDesk
    d = RefundDesk("v2", V2, None, None, old_policy=POLICY_V1, change_at="2026-12-15T15:00:00Z")
    assert d.policy_for("2026-12-14T16:00:00-05:00") is POLICY_V1     # opened Monday
    assert d.policy_for("2026-12-15T11:00:00-05:00") is V2            # 16:00Z, after the change
    assert RefundDesk("v1", POLICY_V1, None, None).policy_for("2026-12-15T11:00:00-05:00") is POLICY_V1


def test_kit_part_is_not_incomplete():
    from refund_desk.reader import read_with_rules, to_facts
    f = to_facts(read_with_rules("I'm sending back the pan from the cook kit (HO-109), never used. Keeping the pot."), [])
    assert f.kit_part == "pan" and not f.missing_parts and not f.used
