"""Real Sim Hours answer shapes (from a recorded Halden Trail order)."""
import pytest

from harness.world import WorldError, unwrap
from refund_desk.app import RefundDesk

REAL = {"ok": True, "data": {"status": "ok", "replayed": False, "response": {"order": {
    "id": "HO-134", "customer": "cust-134", "email": "gus.keller@example.com", "delivered_on": "2026-11-04",
    "gift": False, "dispute_open": False, "lines": {"L1": {
        "line_id": "L1", "sku": "hoodie", "name": "Hoodie", "qty": 1, "paid": 6500, "list_price": 6500,
        "final_sale": False, "parts": [], "refunded": 0, "credited": 0, "remaining": 6500}}}},
    "tool": "payments_get_order"}, "error": None, "grade": None}


def test_unwrap_and_parse_real_order():
    o = RefundDesk._to_order(None, unwrap(REAL))
    assert o.order_id == "HO-134" and o.email == "gus.keller@example.com" and o.customer == "cust-134"
    assert str(o.delivered) == "2026-11-04"
    assert len(o.lines) == 1 and o.lines[0].line_id == "L1" and o.lines[0].price_cents == 6500
    assert o.lines[0].already_refunded_cents == 0


def test_unwrap_error():
    with pytest.raises(WorldError):
        unwrap({"ok": False, "data": None, "error": {"code": "channel_unknown"}, "grade": None})
