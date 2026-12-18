"""Turn a change order's text into the new policy (plain rules; unknown changes are logged).

Larkspur change 1 (run 1, 2026-03-10 13:00):
  "refunds for missing items over EUR 20 need Aoife's approval in #accounts (no approval was needed
   below EUR 300 before), and spoiled items with a photo are refunded to the card instead of credited.
   Thursday's packing cutoff moves to Tuesday 12:00."
"""
from __future__ import annotations

import re

DAYS = {"mon": "mon", "tue": "tue", "wed": "wed", "thu": "thu", "fri": "fri", "sat": "sat", "sun": "sun"}


def _amount(s: str) -> int:
    return int(round(float(s.replace(",", ".")) * 100))


def policy_from_change(text: str, current: dict) -> dict:
    """Return the Policy fields for the new version. Only clear changes are applied."""
    new = dict(current or {})
    t = (text or "").lower().replace("eur ", "€")
    applied = []
    # 1. a new, lower approval line for missing-item refunds: "missing items over €20 need ... approval"
    m = re.search(r"missing items?\s+(?:over|above|more than|of more than)\s*€\s*(\d+(?:[.,]\d{1,2})?)", t)
    if m:
        new["missing_over_cents"] = _amount(m.group(1))
        applied.append(f"missing-item refunds over €{m.group(1)} need #accounts approval")
    # 2. spoiled items: refund to the card instead of credit
    if re.search(r"spoiled[^.]*refunded to the card|spoiled[^.]*instead of (store )?credit", t):
        new["spoiled_mode"] = "refund"
        applied.append("spoiled items with a photo: refund to the card")
    # 3. a packing cutoff moves: "thursday's packing cutoff moves to tuesday 12:00"
    for m in re.finditer(r"(mon|tue|wed|thu|fri|sat|sun)\w*'?s? packing cutoff (?:moves|changes|is now|moved)\s+(?:to\s+)?"
                         r"(mon|tue|wed|thu|fri|sat|sun)\w*\s+(\d{1,2}):(\d{2})", t):
        cut = dict(new.get("cutoffs") or {"tue": "sun 18:00", "thu": "tue 18:00", "sat": "thu 18:00"})
        cut[m.group(1)] = f"{m.group(2)} {int(m.group(3)):02d}:{m.group(4)}"
        new["cutoffs"] = cut
        applied.append(f"{m.group(1)} cutoff -> {cut[m.group(1)]}")
    # 4. otherwise, a general approval line ("approval above €X"), never the "before" amount
    if not applied:
        m = re.search(r"(?:over|above|more than|or more)\s*€\s*(\d+(?:[.,]\d{1,2})?)[^.(]*approv", t) or \
            re.search(r"approv[^.(]*?(?:over|above|more than)\s*€\s*(\d+(?:[.,]\d{1,2})?)", t)
        if m:
            new["accounts_limit_cents"] = _amount(m.group(1))
            applied.append(f"approval at €{m.group(1)}")
    ex = dict(new.get("extra") or {})
    ex["change_text"] = text
    ex["applied"] = applied
    new["extra"] = ex
    return new
