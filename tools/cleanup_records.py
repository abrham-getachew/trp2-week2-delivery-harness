"""One-off: remove test/rehearsal records from the harness repository before the Final 3 submission.

Removes the zips of raw discovery data (kept outside git now), the contract-check and build-test products
(conversations, molds, gates, deliveries) and their ledger rows. Real runs are kept.
Run from the repository root:  python tools/cleanup_records.py
"""
import json
from pathlib import Path

TEST = ("build-test", "check-client-name")
removed = []
for pat in ["discovery*.zip", "deliveries/check-client-name-*", "conversations/build-test-*",
            "conversations/halden-trail-build-test-app*", "gates/build-test-*"]:
    for p in Path(".").glob(pat):
        p.unlink(); removed.append(str(p))
for d in list(Path("molds").glob("build-test-*")) + list(Path("molds").glob("halden-trail-build-test-app")):
    for f in d.rglob("*"):
        if f.is_file():
            f.unlink()
    d.rmdir() if not any(d.iterdir()) else None
    removed.append(str(d))
led = Path("ledger/ledger.jsonl")
if led.exists():
    rows = [l for l in led.read_text(encoding="utf-8").splitlines() if l.strip()]
    keep = [l for l in rows if not any(t in json.loads(l).get("product", "") for t in TEST)]
    led.write_text("\n".join(keep) + "\n", encoding="utf-8")
    removed.append(f"ledger: {len(rows) - len(keep)} test rows")
print("removed:", *removed, sep="\n  ")
