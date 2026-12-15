"""Model calls with routing, retries and a cost record.

Every stage asks for a model by its stage name ("discover", "mold", "examine",
"plan", "implement", "read_ticket"). ROUTES decides which provider and model
serve it. Each call returns the text and usage; the caller writes the ledger.

Providers (all OpenAI-compatible chat/completions):
  gateway     - the metered model service Sim Hours sends in submit_order (or
                SIMHOURS_MODEL_OPENAI_BASE_URL + SIMHOURS_MODEL_API_KEY in the sandbox)
  openrouter  - OPENROUTER_API_KEY
  gemini      - GEMINI_API_KEY (Google's OpenAI-compatible endpoint)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field

import httpx

log = logging.getLogger("llm")

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
OPENROUTER_URL = "https://openrouter.ai/api/v1"

# Default routing. Builder and examiner use DIFFERENT providers on purpose:
# the examiner is a second opinion, not a copy of the builder.
DEFAULT_ROUTES = {
    "discover":    ("gemini", "gemini-3.5-flash"),
    "mold":        ("gemini", "gemini-3.5-flash"),
    "examine":     ("gemini", "gemini-3.5-flash"),
    "plan":        ("gemini", "gemini-3.7-flash"),
    "implement":   ("gemini", "gemini-3.7-flash"),     # builder: a different model from the examiner
    "read_ticket": ("gemini", "gemini-3.5-flash-lite"),
}
# If a model answers 404 (renamed or retired), the next one in its list is tried, and the one
# that works is remembered for the rest of the run (data/model_choice.json).
FALLBACKS = {
    "gemini": ["gemini-3.5-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.7-flash", "gemini-3.8-flash",
               "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-2.5-flash", "gemini-2.5-flash-lite",
               "gemini-flash-latest"],
    "openrouter": ["recursive/flint-v1.1:free", "~recursive/flint-latest:free", "meta/muse-ember-1.1:free",
                   "openrouter/free"],
}
_WORKING: dict[tuple[str, str], str] = {}
# When Sim Hours gives a gateway, every stage uses it (its cost is measured by Sim Hours).
GATEWAY_ROUTES = {
    "discover":    ("gateway", os.getenv("GATEWAY_SMALL_MODEL", "gpt-4o-mini")),
    "mold":        ("gateway", os.getenv("GATEWAY_SMALL_MODEL", "gpt-4o-mini")),
    "examine":     ("gateway", os.getenv("GATEWAY_EXAMINER_MODEL", "claude-haiku-4-5")),
    "plan":        ("gateway", os.getenv("GATEWAY_CODER_MODEL", "gpt-4o-mini")),
    "implement":   ("gateway", os.getenv("GATEWAY_CODER_MODEL", "gpt-4o-mini")),
    "read_ticket": ("gateway", os.getenv("GATEWAY_SMALL_MODEL", "gpt-4o-mini")),
}

# Rough prices in USD per 1M tokens (input, output). Free tiers are 0.
PRICES = {"gpt-4o-mini": (0.15, 0.60), "claude-haiku-4-5": (1.0, 5.0), "gpt-4.1-mini": (0.4, 1.6)}


@dataclass
class Usage:
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    calls: int = 0
    models: set = field(default_factory=set)

    def add(self, other: "Usage") -> None:
        self.tokens_in += other.tokens_in
        self.tokens_out += other.tokens_out
        self.cost_usd += other.cost_usd
        self.calls += other.calls
        self.models |= other.models


class Budget:
    """Kill switch: stops model calls once a run's budget is spent."""

    def __init__(self, usd: float | None):
        self.limit = usd
        self.spent = 0.0

    def check(self) -> None:
        if self.limit is not None and self.spent >= self.limit:
            raise RuntimeError(f"model budget spent (${self.spent:.4f} of ${self.limit})")


class LLM:
    def __init__(self, gateway: dict | None = None, budget_usd: float | None = None):
        self.gateway = _gateway_from(gateway)
        self.routes = dict(GATEWAY_ROUTES if self.gateway else DEFAULT_ROUTES)
        override = os.getenv("ROUTES_JSON")   # e.g. {"implement": ["openrouter", "some/model"]}
        if override:
            for k, v in json.loads(override).items():
                self.routes[k] = tuple(v)
        b = budget_usd if budget_usd is not None else (self.gateway or {}).get("budget_usd")
        if b is None and os.getenv("SIMHOURS_BUDGET_USD"):
            b = float(os.getenv("SIMHOURS_BUDGET_USD"))
        self.budget = Budget(b)

    def route(self, stage: str) -> tuple[str, str]:
        return self.routes.get(stage, self.routes["implement"])

    def _available(self, provider: str) -> tuple[str, str] | None:
        if provider == "gateway" and self.gateway:
            return self.gateway["base_url"], self.gateway["api_key"]
        if provider == "gemini" and os.getenv("GEMINI_API_KEY"):
            return GEMINI_URL, os.environ["GEMINI_API_KEY"]
        if provider == "openrouter" and os.getenv("OPENROUTER_API_KEY"):
            return OPENROUTER_URL, os.environ["OPENROUTER_API_KEY"]
        return None

    def _endpoint(self, provider: str, model: str) -> tuple[str, str, str, str]:
        ep = self._available(provider)
        if ep:
            return provider, model, *ep
        for p in ("gateway", "openrouter", "gemini"):      # fall back to whatever is configured
            ep = self._available(p)
            if ep:
                fallback = {"gemini": FALLBACKS["gemini"][0], "openrouter": FALLBACKS["openrouter"][0],
                            "gateway": os.getenv("GATEWAY_SMALL_MODEL", "gpt-4o-mini")}[p]
                return p, fallback, *ep
        raise RuntimeError("no model key configured (set GEMINI_API_KEY or OPENROUTER_API_KEY)")

    async def chat(self, stage: str, messages: list[dict], want_json: bool = False,
                   max_tokens: int = 8000) -> tuple[str, Usage]:
        provider, model = self.route(stage)
        provider, model, base, key = self._endpoint(provider, model)
        start = _WORKING.get((provider, model), model)
        candidates = [start] + [m for m in [model] + FALLBACKS.get(provider, []) if m != start]
        last: Exception | None = None
        for cand in candidates:
            try:
                text, usage = await self._chat_once(provider, cand, base, key, messages, want_json, max_tokens, stage)
                if cand != model:
                    _WORKING[(provider, model)] = cand
                    _remember(provider, model, cand)
                return text, usage
            except ModelMissing as e:
                log.warning("model %s/%s not available (%s); trying the next one", provider, cand, e)
                last = e
        raise RuntimeError(f"no working model for stage {stage} on {provider}: {last}")

    async def _chat_once(self, provider: str, model: str, base: str, key: str, messages: list[dict],
                         want_json: bool, max_tokens: int, stage: str) -> tuple[str, Usage]:
        body: dict = {"model": model, "messages": messages, "temperature": 0, "max_tokens": max_tokens}
        if want_json:
            body["response_format"] = {"type": "json_object"}
        delay = 2.0
        for attempt in range(5):
            self.budget.check()
            try:
                text, u, status, err = await _stream_chat(base, key, body)
                if status == 404 or (status == 400 and "model" in err.lower()
                                     and ("not found" in err.lower() or "invalid" in err.lower()
                                          or "not a valid" in err.lower())):
                    raise ModelMissing(f"{status}: {err[:150]}")
                if status in (503, 529) and attempt >= 1 and ("demand" in err or "overload" in err
                                                              or "unavailable" in err.lower()):
                    raise ModelMissing(f"busy twice ({status})")     # move on to the next model
                if status in (429, 500, 502, 503, 504):
                    raise ValueError(f"{status}: {err[:150]}")
                if status == 400 and want_json and "response_format" in body:
                    body.pop("response_format")       # some free models refuse json mode
                    continue
                if status in (401, 403):
                    raise RuntimeError(f"{provider} refused the key ({status}): {err[:150]}")
                if status != 200:
                    raise ValueError(f"{status}: {err[:200]}")
                if not text.strip():
                    body["max_tokens"] = max(int(body.get("max_tokens", 1000)) * 2, 4000)
                    raise ValueError("empty answer (the model may have spent its tokens thinking)")
                usage = Usage(u.get("prompt_tokens", 0), u.get("completion_tokens", 0), 0.0, 1, {f"{provider}:{model}"})
                pin, pout = PRICES.get(model, (0.0, 0.0))
                usage.cost_usd = (usage.tokens_in * pin + usage.tokens_out * pout) / 1e6
                if isinstance(u.get("cost"), (int, float)):
                    usage.cost_usd = float(u["cost"])
                self.budget.spent += usage.cost_usd
                return text, usage
            except (httpx.HTTPError, KeyError, ValueError) as e:
                log.warning("model %s/%s attempt %d failed: %s", provider, model, attempt + 1, e)
                if attempt == 4:
                    raise RuntimeError(f"model call failed for stage {stage}: {e}") from e
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)
        raise RuntimeError("unreachable")

    async def chat_json(self, stage: str, messages: list[dict], max_tokens: int = 8000) -> tuple[dict, Usage]:
        text, usage = await self.chat(stage, messages, want_json=True, max_tokens=max_tokens)
        try:
            return parse_json(text), usage
        except (ValueError, json.JSONDecodeError):
            retry = messages + [{"role": "assistant", "content": text[:2000]},
                                {"role": "user", "content": "That was not valid JSON. Reply again with ONLY the JSON object."}]
            text2, u2 = await self.chat(stage, retry, want_json=True, max_tokens=max_tokens)
            usage.add(u2)
            return parse_json(text2), usage


class ModelMissing(Exception):
    pass


async def _stream_chat(base: str, key: str, body: dict) -> tuple[str, dict, int, str]:
    """Stream the answer: a long answer never hits a read timeout while text keeps arriving.
    Returns (text, usage, http status, error text)."""
    body = {**body, "stream": True, "stream_options": {"include_usage": True}}
    timeout = httpx.Timeout(connect=30, read=120, write=60, pool=30)   # read = max silence between chunks
    parts: list[str] = []
    usage: dict = {}
    async with httpx.AsyncClient(timeout=timeout) as c:
        async with c.stream("POST", f"{base.rstrip('/')}/chat/completions",
                            headers={"Authorization": f"Bearer {key}"}, json=body) as r:
            if r.status_code != 200:
                err = (await r.aread()).decode(errors="replace")
                if r.status_code == 400 and "stream_options" in err:
                    body.pop("stream_options", None)
                return "", {}, r.status_code, err
            async for line in r.aiter_lines():
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                if chunk.get("usage"):
                    usage = chunk["usage"]
                for ch in chunk.get("choices") or []:
                    delta = ch.get("delta") or ch.get("message") or {}
                    if delta.get("content"):
                        parts.append(delta["content"])
    return "".join(parts), usage, 200, ""


def _remember(provider: str, asked: str, works: str) -> None:
    try:
        from pathlib import Path
        p = Path("data/model_choice.json")
        p.parent.mkdir(exist_ok=True)
        d = json.loads(p.read_text()) if p.exists() else {}
        d[f"{provider}:{asked}"] = works
        p.write_text(json.dumps(d, indent=2))
    except Exception:
        pass


def parse_json(text: str):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    try:
        return json.loads(text, strict=False)          # strict=False: raw newlines inside strings are OK
    except json.JSONDecodeError:
        start = min([i for i in (text.find("{"), text.find("[")) if i >= 0] or [0])
        end = max(text.rfind("}"), text.rfind("]"))
        return json.loads(text[start:end + 1], strict=False)


def _gateway_from(gw: dict | None) -> dict | None:
    gw = dict(gw or {})
    base = None
    for k in ("openai_base_url", "openai_url", "base_url", "openai"):
        v = gw.get(k)
        if isinstance(v, dict):
            v = v.get("base_url") or v.get("url")
        if v:
            base = v
            break
    base = base or os.getenv("SIMHOURS_MODEL_OPENAI_BASE_URL")
    key = gw.get("api_key") or gw.get("key") or os.getenv("SIMHOURS_MODEL_API_KEY")
    if base and key:
        return {"base_url": str(base), "api_key": str(key),
                "budget_usd": gw.get("budget_usd") or gw.get("budget")}
    return None


def now() -> float:
    return time.time()
