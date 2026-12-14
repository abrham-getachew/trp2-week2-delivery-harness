"""The front door: an MCP server that implements Factory contract v1.

Tools: describe, submit_order, order_status, deliver.
Every call must carry the registration secret (Bearer) and a fresh
X-SimHours-Signature (HMAC-SHA256 of "<t>.<raw body>").

Run:  python -m harness.server     (reads .env; listens on PORT, default 8000, path /mcp)
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse

from .factory import Factory, commit_sha
from .store import Store

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("front-door")


def _load_env(path: str = ".env") -> None:
    p = Path(path)
    if p.exists():
        for line in p.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


_load_env()
SECRET = os.getenv("SIMHOURS_SECRET", "")
REPO_URL = os.getenv("REPO_URL", "https://github.com/abrham-getachew/trp2-week2-delivery-harness")
MAX_SKEW = 300  # seconds

store = Store()
factory = Factory(store, REPO_URL)
mcp = FastMCP("abrham-delivery-harness", stateless_http=True, json_response=True,
              transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))


@mcp.tool()
def describe() -> dict:
    """Factory contract v1: who this harness is."""
    return {"contract_version": "1", "name": "abrham-delivery-harness", "version": "0.1.0",
            "repo_url": REPO_URL, "harnesses": ["plain-code"],
            "models": [os.getenv("READER_MODEL", "gpt-4o-mini") + " (reads customer messages only)"]}


@mcp.tool()
async def submit_order(order_id: str, run_id: str = "", kind: str = "new_product", product_id: str = "",
                       client_name: str = "", request_text: str = "", world: dict | None = None,
                       virtual_now: str = "", model_gateway: dict | None = None) -> dict:
    """Take an order (new_product or change). Answers fast; the work runs in the background."""
    order = {"order_id": order_id, "run_id": run_id, "kind": kind, "product_id": product_id,
             "client_name": client_name, "request_text": request_text, "world": world or {},
             "virtual_now": virtual_now, "model_gateway": model_gateway}
    return factory.submit(order)


@mcp.tool()
def order_status(order_id: str) -> dict:
    """State of an order."""
    return factory.status(order_id)


_inflight: dict[str, asyncio.Future] = {}


@mcp.tool()
async def deliver(product_id: str, request_id: str, kind: str, virtual_now: str = "",
                  payload: dict | None = None) -> dict:
    """Pass one live request to the product's live version. Same request_id -> same result, no new action."""
    done = store.get("deliveries", request_id)
    if done:
        return done
    if request_id in _inflight:              # same id arriving while the first is still running
        return await asyncio.shield(_inflight[request_id])
    fut: asyncio.Future = asyncio.get_running_loop().create_future()
    _inflight[request_id] = fut
    started = time.time()
    version = factory.live_version(product_id)   # pinned at arrival: a switch mid-request doesn't move it
    try:
        app = factory.app_for(product_id, version)
        if app is None:
            res = {"status": "rejected", "summary": f"No live version for {product_id}."}
        else:
            res = await asyncio.wait_for(app.handle(kind, payload or {}, virtual_now, request_id), timeout=100)
        result = {"request_id": request_id, "status": res["status"], "served_by_version": version or "",
                  "summary": res["summary"]}
        store.put("deliveries", request_id, result)
    except Exception as e:
        log.exception("deliver %s failed", request_id)
        # not stored: Sim Hours retries once with the same id, and we try again
        result = {"request_id": request_id, "status": "deferred", "served_by_version": version or "",
                  "summary": f"Temporary error, will retry: {str(e)[:200]}"}
    finally:
        _inflight.pop(request_id, None)
    if not fut.done():
        fut.set_result(result)
    _log_delivery(product_id, request_id, kind, result, time.time() - started, virtual_now)
    return result


def _log_delivery(product_id, request_id, kind, result, seconds, virtual_now) -> None:
    Path("deliveries").mkdir(exist_ok=True)
    with open(Path("deliveries") / f"{product_id}.jsonl", "a") as f:
        f.write(json.dumps({"time": datetime.utcnow().isoformat() + "Z", "virtual_now": virtual_now,
                            "request_id": request_id, "kind": kind, "version": result["served_by_version"],
                            "status": result["status"], "seconds": round(seconds, 3),
                            "summary": result["summary"], "commit": commit_sha()}) + "\n")


# ---------- auth: Bearer secret + HMAC signature ----------

def verify(auth: str, sig_header: str, body: bytes, now: float | None = None) -> bool:
    if not SECRET:
        return True   # local testing only; always set SIMHOURS_SECRET for real runs
    if not hmac.compare_digest(auth, f"Bearer {SECRET}"):
        return False
    if not sig_header:
        return False
    parts = dict(p.split("=", 1) for p in sig_header.split(",") if "=" in p)
    try:
        t = int(parts.get("t", "0"))
    except ValueError:
        return False
    if abs((now or time.time()) - t) > MAX_SKEW:
        return False
    want = hmac.new(SECRET.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, parts.get("v1", ""))


class AuthMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/health":
            return await self.app(scope, receive, send)
        chunks = []
        more = True
        while more:
            msg = await receive()
            chunks.append(msg.get("body", b""))
            more = msg.get("more_body", False)
        body = b"".join(chunks)
        headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        if not verify(headers.get("authorization", ""), headers.get("x-simhours-signature", ""), body):
            log.warning("rejected call: bad secret or signature")
            return await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)

        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()
        return await self.app(scope, replay, send)


def build_app():
    app = mcp.streamable_http_app()

    async def health(request):
        return JSONResponse({"ok": True, "commit": commit_sha()})
    app.add_route("/health", health)
    return AuthMiddleware(app)


def main() -> None:
    port = int(os.getenv("PORT", "8000"))
    log.info("front door on http://0.0.0.0:%s/mcp", port)
    uvicorn.run(build_app(), host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    main()
