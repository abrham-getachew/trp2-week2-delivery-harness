"""Cases that failed in Halden attempt 2 (score 77), kept as tests so they never come back."""
import asyncio

from harness.store import Store
from harness.world import WorldError
from refund_desk.app import RefundDesk, _out_of_stock
from refund_desk.policy import POLICY_V1
from refund_desk.reader import read_with_rules

E4_ORDER = {"order": {"id": "HO-104", "customer": "cust-104", "email": "ana@example.com",
                      "delivered_on": "2026-12-10", "gift": False, "dispute_open": False, "lines": {
    "L1": {"line_id": "L1", "sku": "headlamp", "name": "Headlamp", "qty": 1, "paid": 4500, "list_price": 4500,
           "final_sale": False, "parts": [], "refunded": 0, "credited": 0, "remaining": 4500},
    "SHIP": {"line_id": "SHIP", "sku": "shipping", "name": "Shipping", "qty": 1, "paid": 695,
             "list_price": 695, "final_sale": False, "parts": [], "refunded": 0, "credited": 0, "remaining": 695}}}}


class FakeWorld:
    def __init__(self, text, stock=True):
        self.text, self.stock, self.calls = text, stock, []

    async def call(self, tool, retries=7, **a):
        self.calls.append((tool, a))
        if tool == "helpdesk_get_ticket":
            return {"ticket": {"id": a["ticket_id"], "customer": "cust-104", "created_at": "2026-12-11T10:00:00"},
                    "text": self.text}
        if tool == "payments_get_order":
            return E4_ORDER
        if tool == "helpdesk_customer_returns":
            return {"count": 0}
        if tool == "payments_replacement":
            if not self.stock:
                raise WorldError('payments_replacement: {"code": "out_of_stock"}')
            return {"replacement_id": "RP-1", "status": "created"}
        return {"ok": True}


def run(text, stock=True):
    import tempfile, os
    tmp = os.path.join(tempfile.mkdtemp(), "t.db")    # a new file each time (Windows keeps open files locked)
    w = FakeWorld(text, stock)
    app = RefundDesk("1.0.0", POLICY_V1, w, Store(tmp))
    res = asyncio.run(app.handle("ticket.created", {"ticket_id": "TK-104"}, "2026-12-11T10:00:00", "r1"))
    return res, w.calls


def money(calls):
    return [(t, a.get("line_id"), a.get("amount"), a.get("free")) for t, a in calls
            if t in ("payments_refund", "payments_credit", "payments_label", "payments_replacement")]


def test_ship_line_is_not_an_item():
    o = RefundDesk._to_order(None, E4_ORDER)
    assert [l.line_id for l in o.lines] == ["L1"] and o.shipping_line_id == "SHIP" and o.shipping_fee_cents == 695


def test_e4_cracked_gets_replacement_and_one_free_label():
    res, calls = run("My headlamp from order HO-104 arrived with a cracked lens.")
    assert money(calls) == [("payments_replacement", "L1", None, None), ("payments_label", "L1", None, True)]
    assert "Replacement" in res["summary"]


def test_e4_out_of_stock_refunds_51_95_with_free_label():
    res, calls = run("My headlamp from order HO-104 arrived with a cracked lens.", stock=False)
    assert money(calls) == [("payments_replacement", "L1", None, None), ("payments_refund", "SHIP", 695, None),
                            ("payments_refund", "L1", 4500, None), ("payments_label", "L1", None, True)]
    assert "$51.95" in res["summary"]


def test_e4_declined_refunds_51_95():
    res, calls = run("Order HO-104: the headlamp arrived cracked. I'd rather have my money back than a replacement.")
    assert ("payments_replacement", "L1", None, None) not in money(calls)
    assert sum(a or 0 for t, _, a, _ in money(calls) if t == "payments_refund") == 5195


def test_changed_mind_never_refunds_shipping():
    res, calls = run("Order HO-104: I changed my mind about the headlamp, nothing is broken, never used.")
    assert money(calls) == [("payments_refund", "L1", 3700, None), ("payments_label", "L1", None, False)]


def test_out_of_stock_shapes():
    assert _out_of_stock({"status": "out_of_stock"}) and _out_of_stock('"out_of_stock"')
    assert _out_of_stock({"in_stock": False}) and not _out_of_stock({"status": "created"})


def test_negations_are_not_defects():
    assert read_with_rules("it's not damaged, I just don't need it")["reason"] == "changed_mind"
    assert read_with_rules("The box was dented but the item is fine, changed my mind")["reason"] == "changed_mind"
    assert read_with_rules("my headlamp isn't working anymore")["reason"] == "defective"


def test_rerun_after_cut_off_gives_the_same_answer():
    """Attempt 3, TK-101: the first try refunded and was cut off; the retry said 'already refunded'."""
    import os, tempfile
    tmp = os.path.join(tempfile.mkdtemp(), "t.db")
    w = FakeWorld("Order HO-104: I changed my mind about the headlamp, never used.")
    store = Store(tmp)
    app = RefundDesk("1.0.0", POLICY_V1, w, store)
    real_act = app._act

    async def cut_off(*a, **k):
        await real_act(*a, **k)
        raise asyncio.TimeoutError()          # money moved, then the answer was lost
    app._act = cut_off
    try:
        asyncio.run(app.handle("ticket.created", {"ticket_id": "TK-104"}, "2026-12-11T10:00:00", "r1"))
    except asyncio.TimeoutError:
        pass
    E4_ORDER["order"]["lines"]["L1"]["refunded"] = 3700      # the world now shows our refund
    E4_ORDER["order"]["lines"]["L1"]["remaining"] = 800
    try:
        app._act = real_act
        res = asyncio.run(app.handle("ticket.created", {"ticket_id": "TK-104"}, "2026-12-11T10:00:00", "r1"))
    finally:
        E4_ORDER["order"]["lines"]["L1"]["refunded"] = 0
        E4_ORDER["order"]["lines"]["L1"]["remaining"] = 4500
    assert "$37.00" in res["summary"] and "already" not in res["summary"].lower()


def test_gift_recipient_never_gets_cash_even_for_a_defect():
    """Attempt 4, TK-126: a gift read as defective got a cash refund (R8 says store credit only)."""
    from datetime import date
    from refund_desk import policy as P
    o = P.Order(order_id="HO-126", email="a@b", delivered=date(2026, 12, 1), gift=True,
                lines=[P.Line(line_id="L1", name="Jacket", price_cents=12000)])
    facts_cls = next(v for k, v in vars(P).items() if isinstance(v, type) and "replacement_declined" in getattr(v, "__dataclass_fields__", {}))
    d = P.decide(o, facts_cls(reason="defective", replacement_declined=True), date(2026, 12, 10), 0, POLICY_V1)
    assert d.action == "credit" and "R8" in d.rules


def test_reader_rules_mode(monkeypatch):
    import refund_desk.reader as R
    monkeypatch.setenv("READER_MODE", "rules")
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    out = asyncio.run(R.read_ticket("I changed my mind about HO-1, never used."))
    assert out["reason"] == "changed_mind"
