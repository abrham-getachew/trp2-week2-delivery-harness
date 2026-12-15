"""Friday dry run: the harness BUILDS the refund desk from scratch with real models, against the fake world.

Run (3 terminals):  python tools/fake_world.py
                    $env:HARNESS_MODE="build"; $env:SIMHOURS_SIGNING_SECRET="test-secret"; python run.py
                    $env:SIMHOURS_SECRET="test-secret"; python tools/drive_build.py
"""
import asyncio
import time

from drive import FRONT, WORLD, Sign, call  # noqa: F401
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


async def main():
    async with streamablehttp_client(FRONT, auth=Sign(), timeout=60) as (rd, wr, _), ClientSession(rd, wr) as s:
        await s.initialize()
        world = {"mcp_url": WORLD, "factory_token": "f", "app_token": "a", "expires_at": ""}
        oid = f"B{int(time.time())}"
        r = await call(s, "submit_order", order_id=oid, run_id="DRY-" + oid, kind="new_product",
                       client_name=f"Build Test {oid}", request_text=(
                           "We sell outdoor gear online and get about 400 return and refund requests a week. We want "
                           "software that reads each request, checks the order, applies our returns policy, refunds or "
                           "offers credit or an exchange, asks the customer when something is missing, and passes the "
                           "odd ones to my team. Any refund over our approval limit needs one of us to approve it in "
                           "our team chat first. Every decision should say which part of the policy it rests on."),
                       world=world, virtual_now="2026-12-14T15:00:00Z")
        pid = r["product_id"]
        print("submitted:", r)
        t0, last = time.time(), None
        while True:
            st = await call(s, "order_status", order_id=oid)
            if (st["state"], st["stage"]) != last:
                print(f"  {int(time.time() - t0):4}s  {st['state']:12} {st['stage']}  {st.get('note', '')[:120]}")
                last = (st["state"], st["stage"])
            if st["state"] in ("live", "failed"):
                break
            await asyncio.sleep(3)
        if st["state"] != "live":
            return
        for i in range(1, 11):
            res = await call(s, "deliver", product_id=pid, request_id=f"{oid}-{i}", kind="ticket.created",
                             virtual_now="2026-12-14T15:00:00Z", payload={"ticket_id": f"T{i}"})
            print(f"  T{i:<3} {res['status']:9} {res['summary'][:110]}")

asyncio.run(main())
