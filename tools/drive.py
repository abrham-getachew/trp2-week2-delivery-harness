"""Play a mini Halden Trail shift against the local front door, signing calls like Sim Hours.

Run (three terminals):  python tools/fake_world.py ;  python run.py ;  python tools/drive.py
"""
import asyncio
import hashlib
import hmac
import json
import os
import sys
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

SECRET = os.getenv("SIMHOURS_SECRET", "test-secret")
FRONT = os.getenv("FRONT_DOOR", "http://127.0.0.1:8000/mcp")
WORLD = "http://127.0.0.1:9000/mcp"


class Sign(httpx.Auth):
    """Standard Webhooks signing, like Sim Hours."""
    requires_request_body = True

    def auth_flow(self, request):
        import base64
        import uuid
        t = str(int(time.time()))
        wid = "msg_" + uuid.uuid4().hex
        sig = base64.b64encode(hmac.new(SECRET.encode(), f"{wid}.{t}.".encode() + request.content,
                                        hashlib.sha256).digest()).decode()
        request.headers["webhook-id"] = wid
        request.headers["webhook-timestamp"] = t
        request.headers["webhook-signature"] = f"v1,{sig}"
        yield request


async def call(s, tool, **args):
    r = await s.call_tool(tool, args)
    out = r.structuredContent or json.loads(r.content[0].text)
    return out.get("result", out) if isinstance(out, dict) and set(out) == {"result"} else out


async def main():
    async with streamablehttp_client(FRONT, auth=Sign()) as (rd, wr, _), ClientSession(rd, wr) as s:
        await s.initialize()
        print("describe:", await call(s, "describe"))
        world = {"mcp_url": WORLD, "factory_token": "f", "app_token": "a", "expires_at": ""}
        r = await call(s, "submit_order", order_id="O1", run_id="R1", kind="new_product", client_name="Halden Trail",
                       request_text="refund desk", world=world, virtual_now="2026-12-14T09:00:00Z")
        print("submit:", r)
        print("again :", await call(s, "submit_order", order_id="O1", kind="new_product", client_name="Halden Trail", world=world))
        pid = r["product_id"]
        for _ in range(60):
            st = await call(s, "order_status", order_id="O1")
            if st["state"] in ("live", "failed"):
                break
            await asyncio.sleep(0.5)
        print("status:", st["state"], st["note"])
        if st["state"] != "live":
            sys.exit(1)

        async def deliver(rid, kind, payload, now="2026-12-14T10:00:00Z"):
            res = await call(s, "deliver", product_id=pid, request_id=rid, kind=kind, virtual_now=now, payload=payload)
            print(f"  {rid:6} {res['served_by_version']} {res['status']:9} {res['summary']}")
            return res

        for i in range(1, 12):
            await deliver(f"r{i}", "ticket.created", {"ticket_id": f"T{i}"})
        await deliver("r1", "ticket.created", {"ticket_id": "T1"})                    # repeat id
        await deliver("a1", "approval.decided", {"approval_id": "AP-T2", "decision": "approved", "event_id": "ev1"})
        await deliver("a2", "approval.decided", {"approval_id": "AP-T2", "decision": "approved", "event_id": "ev1"})  # dup event

        print("change order...")
        await call(s, "submit_order", order_id="C1", run_id="R1", kind="change", product_id=pid,
                   request_text="holiday policy", world=world)
        for _ in range(60):
            st = await call(s, "order_status", order_id="C1")
            if st["state"] in ("live", "failed"):
                break
            await asyncio.sleep(0.5)
        print("change status:", st["state"], st["note"])
        # after the change: E1-like and E3-like tickets as new requests (re-sent under new ids)
        await deliver("r20", "ticket.created", {"ticket_id": "T12"}, "2026-12-15T10:00:00Z")
        await deliver("r21", "ticket.created", {"ticket_id": "T13"}, "2026-12-15T10:00:00Z")
        await deliver("r22", "ticket.created", {"ticket_id": "T1"})   # re-sent under a new id

    async with streamablehttp_client(WORLD) as (rd, wr, _), ClientSession(rd, wr) as w:
        await w.initialize()
        log = json.loads((await w.call_tool("debug_log", {})).content[0].text)
        print("\nworld side effects:")
        for e in log:
            if e["tool"] in ("refund", "credit", "replacement", "approval_request", "status", "report_change_live"):
                print("  ", {k: v for k, v in e.items() if k != "summary"})


if __name__ == "__main__":
    asyncio.run(main())
