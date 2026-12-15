"""Relay transport: no public URL. The harness connects OUT to Sim Hours and loops:

    endpoint_inbox_next  -> wait for the next call (describe, submit_order, order_status, deliver, health)
    endpoint_inbox_ack   -> say we took it
    (do the work)
    endpoint_reply       -> send the tool's output before the item's deadline

Each item is handled in its own task, so a burst of deliveries runs in parallel.
A repeated item (same webhook / message id) gets the first answer again.

The exact argument names of the relay tools are read from their schemas when we connect;
data/relay_tools.json keeps a copy for checking.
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


def _first(d: dict, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return d[k]
    return default


async def run_relay(tools: dict) -> None:
    key = os.environ["RELAY_KEY"]
    relay = World(RELAY_URL, key)
    answered: dict[str, dict] = {}
    running: set[asyncio.Task] = set()
    first = True
    while True:
        try:
            item = await relay.call("endpoint_inbox_next", retries=2, wait_seconds=25, timeout_seconds=25)
            if first:
                Path("data").mkdir(exist_ok=True)
                Path("data/relay_tools.json").write_text(json.dumps(relay._schemas, indent=2))
                log.info("connected to the relay; tools: %s", sorted(relay._schemas))
                first = False
        except WorldError as e:
            log.warning("relay poll failed: %s", e)
            await asyncio.sleep(3)
            continue
        if not item or (isinstance(item, dict) and not _first(item, "item_id", "id", "message_id")
                        and not _first(item, "item", "message")):
            continue
        if isinstance(item, dict) and isinstance(_first(item, "item", "message"), dict):
            item = _first(item, "item", "message")
        t = asyncio.create_task(_handle(relay, tools, item, answered))
        running.add(t)
        t.add_done_callback(running.discard)


async def _handle(relay: World, tools: dict, item: dict, answered: dict) -> None:
    item_id = str(_first(item, "item_id", "id", "message_id"))
    dedupe = str(_first(item, "webhook_id", "message_id", "item_id", "id"))
    tool = _first(item, "tool", "name", "method")
    args = _first(item, "arguments", "args", "input", "params", default={}) or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {}
    try:
        await relay.call("endpoint_inbox_ack", retries=2, item_id=item_id, id=item_id)
    except WorldError as e:
        log.warning("ack %s failed: %s", item_id, e)

    if dedupe in answered:
        output = answered[dedupe]
    else:
        fn = tools.get(str(tool))
        if fn is None:
            output = {"error": f"unknown tool {tool}"}
        else:
            try:
                params = inspect.signature(fn).parameters
                res = fn(**{k: v for k, v in args.items() if k in params})
                output = await res if inspect.isawaitable(res) else res
            except Exception as e:
                log.exception("tool %s failed", tool)
                output = {"error": f"{type(e).__name__}: {e}"}
        answered[dedupe] = output
    try:
        await relay.call("endpoint_reply", retries=3, item_id=item_id, id=item_id, output=output, result=output)
    except WorldError as e:
        log.error("reply %s failed: %s", item_id, e)
