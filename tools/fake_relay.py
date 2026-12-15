"""A fake Sim Hours RELAY that plays a mini Halden Trail run through the relay protocol.

Run: python tools/fake_world.py   (port 9000)
     python tools/fake_relay.py   (port 9100; prints the results)
     $env:SIMHOURS_RELAY_KEY="k"; $env:RELAY_URL="http://127.0.0.1:9100/mcp"; python run.py
"""
import asyncio
import json
import threading
import time
import uuid

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

r = FastMCP("fake-relay", stateless_http=True, json_response=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
INBOX: asyncio.Queue | None = None
WAIT: dict[str, asyncio.Future] = {}
ACKS: list[str] = []
LOOP = None


@r.tool()
async def endpoint_inbox_next(wait_s: int = 20) -> dict:
    try:
        item = await asyncio.wait_for(INBOX.get(), timeout=min(wait_s, 2))
        return {"item": item}
    except asyncio.TimeoutError:
        return {"item": None}


@r.tool()
def endpoint_inbox_ack(message_id: str) -> dict:
    ACKS.append(message_id)
    return {"acked": True}


@r.tool()
def endpoint_reply(message_id: str, output: dict | None = None, error: dict | None = None) -> dict:
    f = WAIT.get(message_id)
    if f and not f.done():
        f.get_loop().call_soon_threadsafe(f.set_result, output if output is not None else {"ERROR": error})
        return {"status": "accepted"}
    return {"status": "duplicate"}


async def send(item: dict, timeout: float = 120) -> dict:
    mid = item.setdefault("message_id", "m_" + uuid.uuid4().hex[:10])
    fut = asyncio.get_running_loop().create_future()
    WAIT[mid] = fut
    await INBOX.put(item)
    return await asyncio.wait_for(fut, timeout)


def call(tool, args, wid=None):
    return {"kind": "call", "tool": tool, "arguments": args, "webhook_id": wid or "wh_" + uuid.uuid4().hex[:8]}


async def scenario():
    await asyncio.sleep(1)
    print("waiting for the harness to connect...")
    print("health  :", (await send({"kind": "health"}))["contract_version"])
    print("probe   :", await send({"kind": "probe"}))
    world = {"mcp_url": "http://127.0.0.1:9000/mcp", "factory_token": "f", "app_token": "a",
             "webhook_secret": "whsec_eA==", "expires_at": ""}
    res = await send(call("submit_order", {"order_id": "O1", "run_id": "RUN1", "kind": "new_product",
                                           "client_name": "Halden Trail", "request_text": "refund desk",
                                           "world": world, "virtual_now": "2026-12-14T13:00:00Z"}, "wh_submit"))
    print("submit  :", res)
    again = await send(call("submit_order", {"order_id": "O1"}, "wh_submit"))      # same webhook-id
    print("retry   :", again == res)
    pid = res["product_id"]
    for _ in range(60):
        st = await send(call("order_status", {"order_id": "O1"}))
        if st["state"] in ("live", "failed"):
            break
        await asyncio.sleep(0.5)
    print("status  :", st)
    for i in (1, 2, 3, 6, 11):
        d = await send(call("deliver", {"product_id": pid, "request_id": f"r{i}", "kind": "ticket.created",
                                        "virtual_now": "2026-12-14T13:00:00Z", "payload": {"ticket_id": f"T{i}", "order_id": ""}}))
        print(f"  T{i:<3}", d["served_by_version"], d["status"], d["summary"][:90])
    ev = {"type": "approval.decided", "timestamp": "2026-12-14T13:20:00Z",
          "data": {"approval_id": "AP-T2", "subject": "T2", "amount": 41200, "decision": "approved", "by": "tomas"}}
    print("webhook :", await send({"kind": "webhook", "run_id": "RUN1", "webhook_id": "wh_ap1", **ev}))
    print("dup hook:", await send({"kind": "webhook", "run_id": "RUN1", "webhook_id": "wh_ap1", **ev}))
    print("2nd id  :", await send({"kind": "webhook", "run_id": "RUN1", "webhook_id": "wh_ap2", **ev}))
    res = await send(call("submit_order", {"order_id": "C1", "run_id": "RUN1", "kind": "change", "product_id": pid,
                                           "request_text": "holiday policy", "world": world}))
    for _ in range(60):
        st = await send(call("order_status", {"order_id": "C1"}))
        if st["state"] in ("live", "failed"):
            break
        await asyncio.sleep(0.5)
    print("change  :", st)
    d = await send(call("deliver", {"product_id": pid, "request_id": "r13", "kind": "ticket.created",
                                    "virtual_now": "2026-12-15T13:00:00Z", "payload": {"ticket_id": "T13"}}))
    print("  T13 ", d["served_by_version"], d["status"], d["summary"][:90])
    print("acks    :", len(ACKS))
    print("DONE")


def main():
    global INBOX
    INBOX = asyncio.Queue()

    async def both():
        server = uvicorn.Server(uvicorn.Config(r.streamable_http_app(), host="127.0.0.1", port=9100, log_level="warning"))
        t = asyncio.create_task(server.serve())
        await scenario()
        server.should_exit = True
        await t
    asyncio.run(both())


if __name__ == "__main__":
    main()
