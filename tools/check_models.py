"""Check that every routed model answers.  Run:  python tools/check_models.py"""
import asyncio
import sys
from pathlib import Path

try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from harness.server import _load_env  # noqa: E402  (also loads .env)
from harness.llm import LLM  # noqa: E402


async def main():
    _load_env()
    llm = LLM()
    for stage in ("discover", "examine", "implement", "read_ticket"):
        p, m = llm.route(stage)
        try:
            data, u = await llm.chat_json(stage, [
                {"role": "system", "content": 'Return ONLY JSON: {"ok": true, "two_plus_two": <number>}'},
                {"role": "user", "content": "check"}], max_tokens=200)
            print(f"OK    {stage:12} {p}:{m}  answer={data}  tokens={u.tokens_in}+{u.tokens_out}")
        except Exception as e:
            print(f"FAIL  {stage:12} {p}:{m}  {str(e)[:200]}")

asyncio.run(main())
