"""Relay transport (Factory contract v1): no public URL. The harness connects OUT to Sim Hours.

    connect   https://<sim hours>/api/mcp/relay   with   Authorization: Bearer <SIMHOURS_RELAY_KEY>
    loop      endpoint_inbox_next(wait_s=20) -> {"item": {...}} or {"item": null}
              endpoint_inbox_ack(message_id)
              handle the item by its kind:  call | health | webhook | probe
              endpoint_reply(message_id, output={...})   or   endpoint_reply(message_id, error={"code": ...})

Items are handled in parallel (a burst of deliveries), with up to 3 polls open at once (the limit is 4).
An item offered again (same message_id, e.g. after a missed ack) or a call retried with the same
webhook-id gets the FIRST answer again; nothing runs twice.
Nothing on the relay is Standard-Webhooks signed.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
from pathlib import Path

from .world import World, WorldError

log = logging.getLogger("relay")
RELAY_URL = os.getenv("RELAY_URL", "https://simhours.10academy.org/api/mcp/relay")
POLLERS = 2


def _first(d, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return d[k]
    return default


async def run_relay(tools: dict, webhook_handler=None) -> None:
    key = os.getenv("SIMHOURS_RELAY_KEY") or os.environ["RELAY_KEY"]
    relay = World(RELAY_URL, key)
    state = {"answered": {}, "inflight": {}, "first": True}
    await asyncio.gather(*(_poller(i, relay, tools, webhook_handler, state) for i in range(POLLERS)))


async def _poller(n: int, relay: World, tools: dict, webhook_handler, state: dict) -> None:
    running: set[asyncio.Task] = set()
    while True:
        try:
            res = await relay.call("endpoint_inbox_next", retries=1, wait_s=20)
        except WorldError as e:
            log.warning("[poll %d] relay poll failed: %s", n, e)
            await asyncio.sleep(3)
            continue
        if state["first"]:
            state["first"] = False
            Path("data").mkdir(exist_ok=True)
            Path("data/relay_tools.json").write_text(json.dumps(relay._schemas, indent=2))
            log.info("connected to the relay (%d pollers)", POLLERS)
        item = res.get("item") if isinstance(res, dict) and "item" in res else res
        if not isinstance(item, dict) or not item:
            continue
        t = asyncio.create_task(_handle(relay, tools, webhook_handler, item, state))
        running.add(t)
        t.add_done_callback(running.discard)


async def _handle(relay: World, tools: dict, webhook_handler, item: dict, state: dict) -> None:
    mid = str(_first(item, "message_id", "id", "item_id"))
    kind = str(_first(item, "kind", "type", default="call"))
    async def ack():
        try:
            await relay.call("endpoint_inbox_ack", retries=2, message_id=mid)
        except WorldError as e:
            log.warning("ack %s failed: %s", mid, e)
    asyncio.create_task(ack())          # ack in parallel: the deadline (5 s for health) runs from sending
    from . import deadline
    deadline.set_from_item(item)        # this task's answer-by time, from sent_wall_ms

    payload = _first(item, "payload", "request", "body", default=None)
    payload = payload if isinstance(payload, dict) else {}
    src = {**payload, **item}
    wid = str(_first(src, "webhook_id", "webhook-id", default="") or "")
    keys = [f"m:{mid}"] + ([f"w:{wid}"] if wid else [])

    # an item offered again, or a call retried with the same webhook-id: first answer again
    for k in keys:
        if k in state["answered"]:
            return await _reply(relay, mid, state["answered"][k])
        if k in state["inflight"]:
            out = await asyncio.shield(state["inflight"][k])
            return await _reply(relay, mid, out)
    fut = asyncio.get_running_loop().create_future()
    for k in keys:
        state["inflight"][k] = fut

    try:
        if kind in ("health",):
            out = await _call_tool(tools, "describe", {})
            out = {**out, "ok": True}
        elif kind in ("probe", "ping"):
            out = {"ok": True}
        elif kind == "webhook":
            event = _first(src, "event", "envelope", "body", default=None)
            if not isinstance(event, dict):
                event = {k: src[k] for k in ("type", "timestamp", "data") if k in src}
            run_id = _first(src, "run_id", default="") or ""
            if webhook_handler:
                # answer the webhook quickly; the work (an approved refund) goes on and is never lost:
                # a re-sent webhook joins it through the approval id dedupe
                work = asyncio.ensure_future(webhook_handler(event, run_id, wid))
                try:
                    out = await asyncio.wait_for(asyncio.shield(work), timeout=8)
                except asyncio.TimeoutError:
                    out = {"ok": True, "status": "accepted", "note": "being processed"}
            else:
                out = {"ok": False}
        else:   # call
            tool = _first(src, "tool", "name", "method")
            args = _first(src, "arguments", "args", "input", "params", default={}) or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            out = await _call_tool(tools, str(tool), args)
    except Exception as e:
        log.exception("relay item %s (%s) failed", mid, kind)
        out = {"__error__": {"code": "internal_error", "message": str(e)[:300]}}

    for k in keys:
        state["answered"][k] = out
        state["inflight"].pop(k, None)
    if not fut.done():
        fut.set_result(out)
    await _reply(relay, mid, out)


async def _call_tool(tools: dict, name: str, args: dict) -> dict:
    fn = tools.get(name)
    if fn is None:
        return {"__error__": {"code": "unknown_tool", "message": name}}
    params = inspect.signature(fn).parameters
    res = fn(**{k: v for k, v in (args or {}).items() if k in params})
    res = await res if inspect.isawaitable(res) else res
    return res if isinstance(res, dict) else {"result": res}


async def _reply(relay: World, mid: str, out: dict) -> None:
    try:
        if isinstance(out, dict) and "__error__" in out:
            r = await relay.call("endpoint_reply", retries=3, message_id=mid, error=out["__error__"])
        else:
            r = await relay.call("endpoint_reply", retries=3, message_id=mid, output=out)
        if isinstance(r, dict) and r.get("status") not in (None, "accepted", "duplicate"):
            log.warning("reply %s: %s", mid, r)
    except WorldError as e:
        log.error("reply %s failed: %s", mid, e)
