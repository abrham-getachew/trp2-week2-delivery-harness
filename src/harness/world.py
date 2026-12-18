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
CALL_TIMEOUT_S = 30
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
    "output": ["output"],
    "error": ["error"],
    "idempotency_key": ["idempotency_key"],
    "message_id": ["message_id", "item_id", "id"],
    "wait_s": ["wait_s", "wait_seconds", "wait"],
    "text": ["text", "body", "message"],
    "customer": ["customer", "customer_id", "customer_email"],
    "query": ["query", "customer", "email"],
    "person_id": ["persona_id", "person_id", "person"],
    "persona_id": ["persona_id", "person_id", "person"],
    "question": ["question", "text"],
}


# Same job, different names in different world versions: the guide's names come first.
TOOL_ALIASES = {
    "helpdesk_set_status": ["helpdesk_set_status", "helpdesk_set_ticket_status"],
    "payments_refund": ["payments_refund", "payments_refund_line"],
    "payments_credit": ["payments_credit", "payments_credit_line", "payments_issue_credit"],
    "view": ["view", "world_brief"],
    "ask_person": ["ask_person", "world_ask"],
}


class WorldError(RuntimeError):
    pass


class World:
    """A client for one MCP server (the world, or the Sim Hours relay).

    One long-lived session, owned by its own background task (the MCP client must open and close
    its connection in the same task). Every other task sends its calls through that one session,
    so a call costs one round trip instead of a new connection each time.
    """

    def __init__(self, mcp_url: str, token: str):
        self.url = mcp_url
        self.token = token
        self._schemas: dict[str, dict] = {}
        self._descriptions: dict[str, str] = {}
        self._session: ClientSession | None = None
        self._owner: asyncio.Task | None = None
        self._ready: asyncio.Event | None = None
        self._stop: asyncio.Event | None = None
        self._lock: asyncio.Lock | None = None

    async def _get_session(self) -> ClientSession:
        if self._session is not None and self._owner is not None and not self._owner.done():
            return self._session
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self._session is not None and self._owner is not None and not self._owner.done():
                return self._session
            self._ready, self._stop = asyncio.Event(), asyncio.Event()
            failure: list[BaseException] = []
            self._owner = asyncio.create_task(self._own(failure))
            await self._ready.wait()
            if failure or self._session is None:
                raise failure[0] if failure else RuntimeError("could not connect")
            return self._session

    async def _own(self, failure: list) -> None:
        try:
            async with streamablehttp_client(self.url, headers={"Authorization": f"Bearer {self.token}"},
                                             timeout=30, sse_read_timeout=300) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    if not self._schemas:
                        tools = await session.list_tools()
                        self._schemas = {t.name: (t.inputSchema or {}) for t in tools.tools}
                        self._descriptions = {t.name: (t.description or "") for t in tools.tools}
                        DATA.mkdir(exist_ok=True)
                        (DATA / "world_tools.json").write_text(json.dumps(self._schemas, indent=2))
                    self._session = session
                    self._ready.set()
                    await self._stop.wait()
        except BaseException as e:      # noqa: BLE001 - reported to the waiting caller
            failure.append(e)
        finally:
            self._session = None
            self._ready.set()

    async def _call_once(self, tool: str, args: dict[str, Any]):
        """One call with a hard time limit: a hung connection (e.g. after a 504) is dropped and
        reconnected instead of blocking forever."""
        try:
            session = await asyncio.wait_for(self._get_session(), timeout=30)
        except asyncio.TimeoutError:
            await self.close()
            raise WorldError("connect timeout")
        limit = 45 if tool == "endpoint_inbox_next" else CALL_TIMEOUT_S
        try:
            return await asyncio.wait_for(session.call_tool(tool, self._fit_args(tool, args)), timeout=limit)
        except asyncio.TimeoutError:
            log.warning("%s timed out after %ss; reconnecting", tool, limit)
            await self.close()
            raise WorldError(f"{tool}: timeout")
        except Exception:
            await self.close()          # the connection may be broken: the next try reconnects
            raise

    async def close(self) -> None:
        if self._stop is not None:
            self._stop.set()
        if self._owner is not None:
            try:
                await asyncio.wait_for(asyncio.shield(self._owner), 5)
            except Exception:
                pass
        self._session, self._owner = None, None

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

    def resolve(self, tool: str) -> str:
        """Pick the name this world uses for a tool (once its tool list is known)."""
        if not self._schemas or tool in self._schemas:
            return tool
        for alt in TOOL_ALIASES.get(tool, []):
            if alt in self._schemas:
                return alt
        for canon, alts in TOOL_ALIASES.items():
            if tool in alts:
                for alt in [canon] + alts:
                    if alt in self._schemas:
                        return alt
        return tool

    async def call(self, tool: str, retries: int = 7, **args) -> Any:
        """Call a world tool. Retries on errors like 503 (Sam: the help desk sometimes returns 503)."""
        delay = 0.5
        last: Exception | None = None
        for attempt in range(retries + 1):
            try:
                res = await self._call_once(self.resolve(tool), args)
                data = _result_data(res)
                if res.isError:
                    msg = json.dumps(data) if not isinstance(data, str) else data
                    if _retryable(msg) and attempt < retries:
                        raise WorldError(msg)
                    raise WorldError(f"{tool}: {msg}")
                try:
                    return unwrap(data)
                except WorldError as e:
                    if _retryable(str(e)) and attempt < retries:
                        raise
                    raise WorldError(f"{tool}: {e}") from None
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
    return any(s in m for s in ("503", "unavailable", "timeout", "try again", "temporar", "429", "502", "504",
                                "service_unavailable", "retry"))


def unwrap(data: Any) -> Any:
    """Sim Hours wraps tool answers: {"ok": bool, "data": {"status", "replayed", "response": {...}, "tool"},
    "error": ..., "grade": ...}. Return the real answer; raise WorldError when ok is false."""
    if isinstance(data, dict) and "ok" in data and ("data" in data or "error" in data):
        if data.get("ok") is False or data.get("error"):
            err = data.get("error")
            raise WorldError(json.dumps(err, default=str) if not isinstance(err, str) else err)
        inner = data.get("data")
        if isinstance(inner, dict) and "response" in inner:
            return inner["response"]
        return inner
    return data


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
