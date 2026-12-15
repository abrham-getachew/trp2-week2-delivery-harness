"""Client for the Sim Hours world (an MCP server at world.mcp_url).

The exact argument names of each world tool are read from the tool's own
schema at runtime, so we only send arguments the tool accepts. Every tool
schema is logged to data/world_tools.json the first time we connect.
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

log = logging.getLogger("world")
DATA = Path("data")

# Our name for an argument -> other names a tool may use for it.
ALIASES = {
    "ticket_id": ["ticket_id", "id", "ticket"],
    "order_id": ["order_id", "order_number", "order"],
    "email": ["email", "customer_email"],
    "customer_email": ["customer_email", "email"],
    "amount": ["amount", "amount_usd", "value"],
    "amount_cents": ["amount_cents"],
    "line_id": ["line_id", "line", "item_id", "sku"],
    "body": ["body", "text", "message", "reply"],
    "status": ["status"],
    "days": ["days", "window_days", "last_days"],
    "channel": ["channel", "channel_id"],
    "summary": ["summary", "reason", "description", "text"],
    "idempotency_key": ["idempotency_key"],
    "item_id": ["item_id", "id", "message_id"],
    "output": ["output", "result", "reply"],
    "wait_seconds": ["wait_seconds", "timeout_seconds", "wait", "timeout"],
    "person_id": ["persona_id", "person_id", "person"],
    "persona_id": ["persona_id", "person_id", "person"],
    "question": ["question", "text"],
}


class WorldError(RuntimeError):
    pass


class World:
    def __init__(self, mcp_url: str, token: str):
        self.url = mcp_url
        self.token = token
        self._schemas: dict[str, dict] = {}

    async def _call_once(self, tool: str, args: dict[str, Any]):
        """One short MCP session per call: safe across asyncio tasks and restarts."""
        async with streamablehttp_client(self.url, headers={"Authorization": f"Bearer {self.token}"},
                                         timeout=30) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                if not self._schemas:
                    tools = await session.list_tools()
                    self._schemas = {t.name: (t.inputSchema or {}) for t in tools.tools}
                    DATA.mkdir(exist_ok=True)
                    (DATA / "world_tools.json").write_text(json.dumps(self._schemas, indent=2))
                return await session.call_tool(tool, self._fit_args(tool, args))

    async def close(self) -> None:
        return None

    def _fit_args(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        props = (self._schemas.get(tool) or {}).get("properties")
        if not props:
            return {k: v for k, v in args.items() if v is not None}
        out: dict[str, Any] = {}
        for key, val in args.items():
            if val is None:
                continue
            for name in [key] + ALIASES.get(key, []):
                if name in props and name not in out:
                    out[name] = val
                    break
        # pass the token as an argument too, if the tool asks for one
        for tname in ("token", "app_token", "factory_token"):
            if tname in props and tname not in out:
                out[tname] = self.token
        return out

    async def call(self, tool: str, retries: int = 4, **args) -> Any:
        """Call a world tool. Retries on errors like 503 (Sam: the help desk sometimes returns 503)."""
        delay = 0.5
        last: Exception | None = None
        for attempt in range(retries + 1):
            try:
                res = await self._call_once(tool, args)
                data = _result_data(res)
                if res.isError:
                    msg = json.dumps(data) if not isinstance(data, str) else data
                    if _retryable(msg) and attempt < retries:
                        raise WorldError(msg)
                    raise WorldError(f"{tool}: {msg}")
                return data
            except WorldError as e:
                last = e
                if not _retryable(str(e)) or attempt == retries:
                    raise
            except Exception as e:  # connection problems: reconnect and retry
                last = e
                if attempt == retries:
                    raise WorldError(f"{tool}: {e}") from e
            await asyncio.sleep(delay)
            delay = min(delay * 2, 8)
        raise WorldError(f"{tool}: {last}")


def _retryable(msg: str) -> bool:
    m = msg.lower()
    return any(s in m for s in ("503", "unavailable", "timeout", "try again", "temporar", "429", "502", "504"))


def _result_data(res) -> Any:
    if getattr(res, "structuredContent", None):
        sc = res.structuredContent
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    texts = [c.text for c in res.content if getattr(c, "type", "") == "text"]
    joined = "\n".join(texts)
    try:
        return json.loads(joined)
    except Exception:
        return joined
