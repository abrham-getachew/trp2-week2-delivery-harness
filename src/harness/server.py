"""The front door: an MCP server that implements Factory contract v1.

Tools: describe, submit_order, order_status, deliver.
Every call must carry the registration secret (Bearer) and a fresh
X-SimHours-Signature (HMAC-SHA256 of "<t>.<raw body>").

Run:  python -m harness.server     (reads .env; listens on PORT, default 8000, path /mcp)
"""
from __future__ import annotations

import asyncio
import base64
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

from .factory import Factory, commit_sha, semver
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
SECRET = os.getenv("SIMHOURS_SIGNING_SECRET") or os.getenv("SIMHOURS_SECRET", "")
REPO_URL = os.getenv("REPO_URL", "https://github.com/abrham-getachew/trp2-week2-delivery-harness")
MAX_SKEW = 300  # seconds

store = Store()
factory = Factory(store, REPO_URL)
mcp = FastMCP("abrham-delivery-harness", stateless_http=True, json_response=True,
              transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))


@mcp.tool()
def describe() -> dict:
    """Factory contract v1: who this harness is."""
    from .llm import LLM
    routes = LLM().routes
    return {"contract_version": "1", "name": "abrham-delivery-harness", "version": "0.2.0",
            "repo_url": REPO_URL,
            "harnesses": ["builtin-refund-desk (Halden Trail)", "abrham-coder (JSON file-writing coding agent)",
                          "hidden-checks gate"],
            "models": sorted({f"{p}:{m} ({stage})" for stage, (p, m) in routes.items()})}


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
def health() -> dict:
    """Health check: the front door is up and knows its live versions."""
    products = store.all("products")
    return {"ok": True, "commit": commit_sha(),
            "live": {pid: p.get("live") for pid, p in products.items()}}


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
        app = None if (store.get("products", product_id) or {}).get("synthetic") else factory.app_for(product_id, version)
        if (store.get("products", product_id) or {}).get("synthetic"):
            res = {"status": "handled", "summary": "Contract check: received (synthetic world, no actions)."}
        elif app is None:
            res = {"status": "rejected", "summary": f"No live version for {product_id}."}
        else:
            res = await _handle_with_retries(app, kind, payload or {}, virtual_now, request_id)
        result = {"request_id": request_id, "status": res["status"], "served_by_version": semver(version),
                  "summary": str(res["summary"])[:2000]}
        store.put("deliveries", request_id, result)
    except Exception as e:
        log.exception("deliver %s failed", request_id)
        # not stored: Sim Hours retries once with the same id, and we try again
        result = {"request_id": request_id, "status": "deferred", "served_by_version": semver(version),
                  "summary": f"Temporary error, will retry: {str(e)[:200]}"}
    finally:
        _inflight.pop(request_id, None)
    if not fut.done():
        fut.set_result(result)
    _log_delivery(product_id, request_id, kind, result, time.time() - started, virtual_now)
    return result


async def webhook(event: dict, run_id: str = "", webhook_id: str = "") -> dict:
    return await factory.handle_webhook(event, run_id, webhook_id)


TOOLS = {"describe": describe, "submit_order": submit_order, "order_status": order_status,
         "deliver": deliver, "health": health}


async def _handle_with_retries(app, kind, payload, virtual_now, request_id) -> dict:
    """A service outage (503, empty ticket) must not lose the ticket: Sim Hours never retries a
    'deferred' answer. Retry inside the deadline (Halden: 120 s from sending; we keep a hard budget
    of 95 s so the answer is never late); if the service is still down, answer 'deferred' and keep
    retrying in the background until the work is done (the end state is what is graded).
    Budget 45 s (was 95): in Larkspur run 5 answers sent after 70-92 s were counted late while Sim Hours
    was slow (RESULTS.md, LK-20)."""
    from .world import WorldError
    from .deadline import answer_by
    budget_end = answer_by(float(os.getenv("DELIVER_BUDGET_S", "45")))
    while True:
        left = budget_end - time.time()
        if left > 8:
            try:
                return await asyncio.wait_for(app.handle(kind, payload, virtual_now, request_id),
                                              timeout=min(60, left - 3))
            except (WorldError, asyncio.TimeoutError) as e:
                log.warning("deliver %s: %s; retrying", request_id, str(e)[:120] or type(e).__name__)
                if budget_end - time.time() > 13:
                    await asyncio.sleep(5)
                    continue
        log.warning("deliver %s: still failing; finishing in the background", request_id)
        asyncio.get_running_loop().create_task(_finish_later(app, kind, payload, virtual_now, request_id))
        return {"status": "deferred", "summary": "Accepted; a service is unavailable, so the work "
                                                 "finishes as soon as it is back."}


async def _finish_later(app, kind, payload, virtual_now, request_id) -> None:
    for _ in range(90):                     # up to about 15 minutes
        await asyncio.sleep(10)
        try:
            res = await asyncio.wait_for(app.handle(kind, payload, virtual_now, request_id), timeout=60)
            log.info("deliver %s finished in the background: %s", request_id, res.get("summary", "")[:120])
            return
        except Exception as e:      # noqa: BLE001
            log.warning("background retry %s: %s", request_id, str(e)[:120])


def _log_delivery(product_id, request_id, kind, result, seconds, virtual_now) -> None:
    if (store.get("products", product_id) or {}).get("synthetic"):
        return                    # Sim Hours contract checks (synthetic world) are not client traffic
    Path("deliveries").mkdir(exist_ok=True)
    with open(Path("deliveries") / f"{product_id}.jsonl", "a") as f:
        f.write(json.dumps({"time": datetime.utcnow().isoformat() + "Z", "virtual_now": virtual_now,
                            "request_id": request_id, "kind": kind, "version": result["served_by_version"],
                            "status": result["status"], "seconds": round(seconds, 3),
                            "summary": result["summary"], "commit": commit_sha()}) + "\n")


# ---------- auth: Standard Webhooks signatures + one answer per webhook-id ----------

def _key(secret: str | None = None) -> bytes:
    secret = SECRET if secret is None else secret
    if secret.startswith("whsec_"):
        return base64.b64decode(secret[len("whsec_"):])
    return secret.encode()


def verify(headers: dict, body: bytes, now: float | None = None, secret: str | None = None) -> bool:
    """Standard Webhooks: v1 = base64(HMAC-SHA256(key, "<webhook-id>.<webhook-timestamp>.<body>")).
    Also accepts the brief's older X-SimHours-Signature form."""
    secret = SECRET if secret is None else secret
    if not secret:
        return True   # local testing only; always set SIMHOURS_SIGNING_SECRET for real runs
    now = now or time.time()
    wid, wts, wsig = headers.get("webhook-id"), headers.get("webhook-timestamp"), headers.get("webhook-signature")
    if wid and wts and wsig:
        try:
            ts = int(wts)
        except ValueError:
            return False
        if abs(now - ts) > MAX_SKEW:
            return False
        want = base64.b64encode(hmac.new(_key(secret), f"{wid}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
        for part in wsig.split():
            version, _, sig = part.partition(",")
            if version == "v1" and hmac.compare_digest(sig, want):
                return True
        return False
    legacy = headers.get("x-simhours-signature", "")
    if legacy:
        parts = dict(p.split("=", 1) for p in legacy.split(",") if "=" in p)
        try:
            t = int(parts.get("t", "0"))
        except ValueError:
            return False
        if abs(now - t) > MAX_SKEW:
            return False
        want = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(want, parts.get("v1", ""))
    return False


_seen_inflight: dict[str, asyncio.Event] = {}


class AuthMiddleware:
    """Refuses unsigned or stale calls. A repeated webhook-id gets the first answer again and nothing runs twice."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/health" or scope["path"].startswith("/webhooks/"):
            return await self.app(scope, receive, send)
        chunks, more = [], True
        while more:
            msg = await receive()
            chunks.append(msg.get("body", b""))
            more = msg.get("more_body", False)
        body = b"".join(chunks)
        headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        if not verify(headers, body):
            log.warning("refused call: bad or old signature")
            return await JSONResponse({"error": "invalid signature"}, status_code=401)(scope, receive, send)

        wid = headers.get("webhook-id")
        if wid and scope.get("method") == "POST":
            if wid in _seen_inflight:                   # same id still running: wait for its answer
                await _seen_inflight[wid].wait()
            cached = store.get("webhooks", wid)
            if cached:
                log.info("repeated webhook-id %s: answering the first result again", wid)
                await send({"type": "http.response.start", "status": cached["status"],
                            "headers": [(k.encode(), v.encode()) for k, v in cached["headers"]]})
                await send({"type": "http.response.body", "body": base64.b64decode(cached["body"])})
                return
            _seen_inflight[wid] = asyncio.Event()

        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        captured = {"status": 200, "headers": [], "body": b""}

        async def capture(message):
            if message["type"] == "http.response.start":
                captured["status"] = message["status"]
                captured["headers"] = [(k.decode(), v.decode()) for k, v in message.get("headers", [])
                                       if k.decode().lower() not in ("content-length", "mcp-session-id")]
            elif message["type"] == "http.response.body":
                captured["body"] += message.get("body", b"")
            await send(message)

        try:
            await self.app(scope, replay, capture if wid else send)
        finally:
            if wid and wid in _seen_inflight:
                if captured["status"] < 500:
                    store.put("webhooks", wid, {"status": captured["status"], "headers": captured["headers"],
                                                "body": base64.b64encode(captured["body"]).decode()})
                _seen_inflight.pop(wid).set()


def build_app():
    app = mcp.streamable_http_app()

    async def health(request):
        return JSONResponse({"ok": True, "commit": commit_sha()})
    app.add_route("/health", health)

    async def hook(request):
        body = await request.body()
        h = {k.lower(): v for k, v in request.headers.items()}
        run_id = request.path_params.get("run_id")
        pid = store.get("runs", str(run_id))
        world = (store.get("products", pid) or {}).get("world") or {}
        if not verify(h, body, secret=world.get("webhook_secret") or ""):   # signed with world.webhook_secret
            return JSONResponse({"error": "invalid signature"}, status_code=401)
        try:
            event = json.loads(body)
        except ValueError:
            return JSONResponse({"error": "bad json"}, status_code=400)
        res = await factory.handle_webhook(event, request.path_params.get("run_id"), h.get("webhook-id"))
        return JSONResponse(res)
    app.add_route("/webhooks/{run_id}", hook, methods=["POST"])
    return AuthMiddleware(app)


async def _relay_main(run_relay) -> None:
    """On start, finish any real order that is not live yet (it failed, or the harness was restarted)."""
    from .factory import is_real_world
    for oid, r in factory.store.all("orders").items():
        try:
            if r.get("state") != "live" and is_real_world((r.get("order") or {}).get("world")):
                log.warning("order %s is %s after a restart: building it again", oid, r.get("state"))
                factory.status(oid)
        except Exception:
            log.exception("resume of %s failed", oid)
    await run_relay(TOOLS, factory.handle_webhook)


def main() -> None:
    if os.getenv("SIMHOURS_RELAY_KEY") or os.getenv("RELAY_KEY"):
        from .relay import run_relay
        log.info("relay mode: connecting out to %s", os.getenv("RELAY_URL", "https://simhours.10academy.org/api/mcp/relay"))
        asyncio.run(_relay_main(run_relay))
        return
    port = int(os.getenv("PORT", "8000"))
    log.info("front door on http://0.0.0.0:%s/mcp", port)
    uvicorn.run(build_app(), host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    main()
