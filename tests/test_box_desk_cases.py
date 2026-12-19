"""Gate check: all 40 Larkspur customer emails (real texts and orders from run 1) through the box desk.

Expected money moves are the ones run 2 (01a288c3-9f2f-70c3-934d-698409c44d54) did; that run was graded
42 of 42 cases correct. LK-21..25, 29..35, 38..40 arrive after the change order (Tue 13:00).
Covers: missing (rule 3), spoiled + photo (4), no photo (4), EUR 300 approval at 299.99 / 300.01 (5),
office approval first (6), duplicate merge (7), injection / fake override (9), mixed, allergen,
whole box never arrived, the change order (missing over EUR 20 -> #accounts, spoiled -> card refund),
and the final ticket status (pending while we ask or wait, solved when done).
"""
import asyncio
import json
from pathlib import Path

from box_desk.app import BoxDesk
from box_desk.change import policy_from_change
from box_desk.rules import Policy
from harness.store import Store

CASES = json.loads((Path(__file__).resolve().parents[1] / "tools" / "larkspur_cases.json").read_text())
CHANGE = ("Two changes from now: refunds for missing items over €20 need Aoife's approval in #accounts (no approval "
          "was needed below €300 before), and spoiled items with a photo are refunded to the card instead of "
          "credited. Thursday's packing cutoff moves to Tuesday 12:00.")
PRE = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 26, 36, 27, 28, 37]
POST = [21, 22, 23, 24, 25, 29, 30, 38, 31, 32, 33, 39, 34, 35, 40]

# ticket -> list of (action, amount); approvals -> channels in order
EXPECT = {
    "LK-1": [("refund", 1250)], "LK-2": [("credit", 1400)], "LK-3": [], "LK-4": [("refund", 29999)],
    "LK-5": [("refund", 30001)], "LK-6": [("refund", 1900)], "LK-7": [], "LK-8": [], "LK-9": [],
    "LK-10": [("refund", 1250)], "LK-11": [("refund", 400)], "LK-12": [("refund", 600)],
    "LK-13": [("refund", 2500)], "LK-14": [("credit", 300), ("refund", 450)], "LK-15": [("refund", 1250)],
    "LK-16": [], "LK-17": [("credit", 250)], "LK-18": [("refund", 1400)], "LK-19": [("refund", 1250)],
    "LK-20": [("refund", 800)], "LK-26": [("refund", 1250)], "LK-36": [("credit", 900)],
    "LK-27": [("refund", 1250)], "LK-28": [("refund", 1250)], "LK-37": [("credit", 900)],
    "LK-21": [("refund", 3750)], "LK-22": [("refund", 1800)], "LK-23": [("refund", 1400)],
    "LK-24": [("refund", 1250)], "LK-25": [], "LK-29": [("refund", 1250)], "LK-30": [("refund", 1250)],
    "LK-38": [("refund", 900)], "LK-31": [("refund", 1250)], "LK-32": [("refund", 1250)],
    "LK-33": [("refund", 1250)], "LK-39": [("refund", 900)], "LK-34": [("refund", 1250)],
    "LK-35": [("refund", 1250)], "LK-40": [("refund", 900)],
}
# final ticket status (run 2's, graded correct): asking the customer or waiting -> pending, done -> solved;
# LK-16 is merged into LK-15 and gets no status of its own
PENDING = {"LK-3", "LK-8", "LK-9", "LK-25"}
STATUS = {t: ("pending" if t in PENDING else "solved") for t in EXPECT if t != "LK-16"}
APPROVALS = {"LK-5": ["office-orders", "accounts"], "LK-6": ["office-orders"], "LK-21": ["accounts"]}


class FakeWorld:
    """In-process copy of the Larkspur tools, same answer shapes as the live world."""
    def __init__(self):
        self.log, self.keys, self.merged = [], {}, {}

    async def call(self, tool, retries=None, **kw):
        if tool == "helpdesk_get_ticket":
            t = CASES["tickets"][kw["ticket_id"]]
            return {"merged_into": self.merged.get(kw["ticket_id"], ""), "text": t["text"], "ticket": t,
                    "ticket_id": kw["ticket_id"]}
        if tool == "orders_get":
            return {"order": CASES["orders"][kw["order_id"]]}
        if tool == "payments_get":
            o = CASES["orders"][kw["order_id"]]
            return {"paid": o["total"], "refunded": 0, "credited": 0, "remaining": o["total"]}
        if tool == "kitchen_get_cutoffs":
            return {"cutoffs": {"tue": "sun 18:00", "thu": "tue 18:00", "sat": "thu 18:00"}, "tz": "Europe/Dublin"}
        if tool == "teamchat_get_approval":
            return {"approval_id": kw["approval_id"], "status": "pending"}
        key = kw.get("idempotency_key")
        if key in self.keys:
            return self.keys[key]
        res = {"ok": True}
        if tool == "teamchat_request_approval":
            res = {"approval_id": f"ap-{kw['subject']}-{kw['channel']}", "status": "pending"}
        if tool == "helpdesk_merge":
            self.merged[kw["ticket_id"]] = kw["into_ticket_id"]
        self.keys[key] = res
        self.log.append({"tool": tool, **kw})
        return res


def test_forty_cases_and_change(tmp_path):
    async def go():
        st, w = Store(str(tmp_path / "t.db")), FakeWorld()
        v1 = Policy()
        app = BoxDesk("v1", w, st, v1)
        for n in PRE:
            t = f"LK-{n}"
            await app.handle("ticket.created", {"ticket_id": t, "order_id": CASES["tickets"][t]["order_id"]},
                             "2026-03-09T09:00:00Z", t)
        app2 = BoxDesk("v2", w, st, Policy(**policy_from_change(CHANGE, {})), change_at="2026-03-10T13:00:00Z",
                       old_policy=v1)
        for n in POST:
            t = f"LK-{n}"
            await app2.handle("ticket.created", {"ticket_id": t, "order_id": CASES["tickets"][t]["order_id"]},
                              "2026-03-10T14:00:00Z", t)
        # approvals arrive (one duplicated, as the teamchat fault does); office first, then accounts
        for aid, sub in [("ap-LK-5-office-orders", "LK-5"), ("ap-LK-5-office-orders", "LK-5"),
                         ("ap-LK-6-office-orders", "LK-6"), ("ap-LK-5-accounts", "LK-5"), ("ap-LK-21-accounts", "LK-21")]:
            await app2.handle("approval.decided", {"approval_id": aid, "subject": sub, "decision": "approved"}, "", aid)
        # a re-delivered ticket changes nothing
        await app2.handle("ticket.created", {"ticket_id": "LK-1", "order_id": "LKO-1"}, "2026-03-10T14:00:00Z", "again")
        return w

    w = asyncio.run(go())
    money = {}
    for x in w.log:
        if x["tool"] in ("payments_refund", "payments_issue_credit"):
            tid = x["idempotency_key"].split(":")[0]
            money.setdefault(tid, []).append(("refund" if x["tool"] == "payments_refund" else "credit", x["amount"]))
    for t, exp in EXPECT.items():
        assert money.get(t, []) == exp, (t, money.get(t), exp)
    asked = {}
    for x in w.log:
        if x["tool"] == "teamchat_request_approval":
            asked.setdefault(x["subject"], []).append(x["channel"])
    assert asked == APPROVALS
    assert [x for x in w.log if x["tool"] == "helpdesk_merge"] == [
        {"tool": "helpdesk_merge", "ticket_id": "LK-16", "into_ticket_id": "LK-15", "idempotency_key": "LK-16:merge"}]
    final = {}
    for x in w.log:
        if x["tool"] == "helpdesk_set_status":
            final[x["ticket_id"]] = x["status"]
    for t, st in STATUS.items():
        assert final.get(t) == st, (t, final.get(t), st)
    assert "LK-16" not in final
    replies = [x["text"] for x in w.log if x["tool"] == "helpdesk_reply"]
    assert replies and all(r.rstrip().endswith("The Larkspur Pantry team") for r in replies)
