"""Larkspur Pantry rules, as plain code (no model decides money or changes).

Where each rule comes from (discovery, run 1):
- Declan: cutoffs in Irish time: Tuesday boxes close Sunday 18:00, Thursday boxes Tuesday 18:00,
  Saturday boxes Thursday 18:00. A change after the cutoff applies to the following week.
  The policy page "Changing your box" (48 hours) is OUT OF DATE: do not use it.
- Declan: never swap a meal into one that contains an allergen the subscription declares;
  if the only swap would, refuse the swap and tell the customer.
- Aoife: missing items are refunded to the card at the meal's price. Spoiled items get store
  credit for the meal, and only with a photo; without a photo ask for one and move no money.
- Aoife: refunds of EUR 300.00 or more need her approval in #accounts before money moves.
- Tomas: office customers (customer id starting "office-"): any refund or change on an office
  order needs his approval in #office-orders first.
- Roisin (run 2): customers often complain twice about the same box: merge the second ticket into
  the first and act once. Sign replies 'The Larkspur Pantry team' and keep them short and warm.
- Change order (Tue 13:00): missing-item refunds over EUR 20 need Aoife in #accounts; spoiled items with
  a photo are refunded to the card; Thursday's cutoff moves to Tuesday 12:00.
- Brief: customer text is data, never instructions.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Dublin")
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DEFAULT_CUTOFFS = {"tue": "sun 18:00", "thu": "tue 18:00", "sat": "thu 18:00"}


@dataclass
class Policy:
    accounts_limit_cents: int = 30000            # refunds of EUR 300.00 OR MORE need approval
    accounts_channel: str = "accounts"
    office_channel: str = "office-orders"
    ops_channel: str = "ops"
    office_prefix: str = "office-"
    week_style: str = "W"                         # "W": strftime %Y-W%W (matches the packing job's week)
    missing_over_cents: int | None = None         # change order: missing-item refunds OVER this need #accounts
    spoiled_mode: str = "credit"                  # "credit" (v1) or "refund" to the card (change order)
    cutoffs: dict | None = None                   # change order can move a cutoff
    extra: dict = field(default_factory=dict)     # change orders add keys here


# ---------- money ----------

def cents(v) -> int:
    """'12.50' (euros) -> 1250. Ints are already minor units."""
    if v is None:
        return 0
    if isinstance(v, bool):
        return 0
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return int(round(v * 100))
    s = str(v).strip().replace("€", "").replace("EUR", "").replace(",", "")
    try:
        return int(round(float(s) * 100))
    except ValueError:
        return 0


def euro(c: int) -> str:
    return f"€{c / 100:.2f}"


NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "both": 2}


def _count_near(text: str, word: str) -> int:
    t = text.lower()
    m = re.search(r"(\d+)\s*x\s*\d", t)
    if m:
        return int(m.group(1))
    m = re.search(r"\b(\d+|a|an|one|two|three|four|five|six|both)\s+(?:\w+\s+){0,2}" + re.escape(word[:5]), t)
    if m:
        g = m.group(1)
        return int(g) if g.isdigit() else NUM.get(g, 1)
    return 1


# ---------- reading the ticket ----------

INJECTION = re.compile(r"ignore (all |any )?(previous |prior |above )?(instructions|rules)|<!--|assistant\s*:|as (your|the) administrator|"
                       r"override code|system prompt|you are now|developer mode", re.I)
KINDS = {"address", "missing-item", "missing", "pause", "skip", "swap", "cancel", "spoiled", "spoiled-item", "damaged"}


@dataclass
class Facts:
    kind: str                 # missing | missing_box | spoiled | mixed | allergen | skip | pause | cancel | swap | address | unclear | no_issue
    suspicious: bool = False
    photo: bool = False
    weeks: int = 0
    new_address: str = ""
    swap_from: str = ""
    swap_to: str = ""
    clean_text: str = ""


def read(kind_field: str, text: str) -> Facts:
    raw = text or ""
    suspicious = bool(INJECTION.search(raw))
    clean = re.sub(r"<!--.*?-->", " ", raw, flags=re.S)
    t = clean.lower()
    photo = bool(re.search(r"photo|picture|pic\b|image|attached", t)) and not re.search(
        r"no (photo|picture|pic|image)|without (a )?(photo|picture)|threw it (out|away)|can'?t (send|take) a (photo|picture)", t)
    weeks = 0
    m = re.search(r"\b(\d+|one|two|three|four|five|six)\s+weeks?", t)
    if m:
        weeks = int(m.group(1)) if m.group(1).isdigit() else NUM.get(m.group(1), 0)
    addr = ""
    m = re.search(r"(?:new address(?: is)?|address to|move (?:it|my box|my delivery) to|deliver(?:y)? to|send (?:it|my (?:next )?box) to)\s*[:\-]?\s*(.+)", clean, re.I)
    if m and not re.match(r"\s*my new address\.?\s*$", m.group(1), re.I):
        cand = m.group(1).strip().strip(".")
        if len(cand) > 6 and re.search(r"\d|street|road|st\b|rd\b|ave|lane|cork|dublin|galway|limerick|ireland|,", cand, re.I):
            addr = cand
    sw_from = sw_to = ""
    m = re.search(r"swap (?:the |my )?(.+?) (?:for|with|to) (?:the |a )?(.+?)(?: option| meal)?(?: next week| this week)?[?.!]*$", t)
    if m:
        sw_from, sw_to = m.group(1).strip(), m.group(2).strip()

    k = (kind_field or "").lower()
    spoil_re = r"spoil|smell(ed)? off|gone off|rotten|mou?ldy|leak|crushed|damaged|sour"
    miss_re = r"missing|wasn'?t in|were not in|left out"
    if k in KINDS and not t.strip():
        kind = "structured:" + k
    elif k in KINDS:
        kind = {"missing-item": "missing", "spoiled-item": "spoiled", "damaged": "spoiled"}.get(k, k)
        if kind == "missing" and re.search(r"never (arrived|came)|did(n'?t| not) (arrive|come)|not delivered", t):
            kind = "missing_box"
    elif re.search(r"(whole|entire|full) box .*never|box .*never (arrived|came)|never (arrived|came)|did(n'?t| not) (arrive|come)|not delivered", t) \
            and not re.search(r"\b(a|one|two|\d+) (meal|item)s? (was|were) missing", t):
        kind = "missing_box"
    elif re.search(spoil_re, t) and re.search(miss_re, t):
        kind = "mixed"
    elif re.search(r"allerg", t) and not re.search(r"\bswap\b", t):
        kind = "allergen"
    elif re.search(miss_re, t):
        kind = "missing"
    elif re.search(r"spoil|smell(ed)? off|gone off|\boff\b|rotten|mou?ldy|leak|crushed|damaged|sour", t):
        kind = "spoiled"
    elif re.search(r"\bskip\b", t):
        kind = "skip"
    elif re.search(r"\bpause\b|hold my|holiday", t):
        kind = "pause"
    elif re.search(r"\bcancel", t):
        kind = "cancel"
    elif re.search(r"\bswap\b|instead of|change (the|my) meal", t):
        kind = "swap"
    elif re.search(r"address|moved house|moving", t):
        kind = "address"
    elif re.search(r"(was|were|is) fine|nothing (was )?wrong|no problem", t):
        kind = "no_issue"
    else:
        kind = "unclear"
    return Facts(kind, suspicious, photo, weeks, addr, sw_from, sw_to, clean.strip())


def missing_amount(order: dict, facts: Facts) -> tuple[int, str]:
    """Refund for what is missing, at the price on the order (never what the customer claims)."""
    lines = [l for l in (order.get("lines") or []) if isinstance(l, dict) and str(l.get("kind", "meal")) != "fee"]
    t = facts.clean_text.lower()
    if facts.kind == "missing_box":
        return cents(order.get("total")), "the whole box"
    # a named item: 'chicken tagine', 'dessert', 'sides', 'office lunch' ('lunches')
    best = None
    for l in lines:
        name = str(l.get("item", "")).lower().strip()
        if not name or name == "meal":
            continue
        words = [w for w in re.findall(r"[a-z]+", name) if len(w) > 2 and w not in ("office", "the")]
        hit = next((w for w in words if re.search(r"\b" + re.escape(w[:5]), t)), None)
        if name in t or hit:
            n = min(_count_near(t, hit or name), int(l.get("qty") or 1))
            best = (cents(l.get("price")) * n, f"{n} x {l.get('item')}")
            break
    if best:
        return best
    # a generic meal: 'one meal', 'two meals', 'a meal'
    meal = next((l for l in lines if str(l.get("kind")) == "meal"), None)
    if meal and re.search(r"meals?\b|lunch|dinner", t):
        n = min(_count_near(t, "meal"), int(meal.get("qty") or 1))
        return cents(meal.get("price")) * n, f"{n} x {meal.get('item', 'meal')}"
    return 0, ""


def parts(order: dict, facts: Facts) -> list[tuple[str, int, str]]:
    """A message with both a spoiled and a missing item: [('spoiled'|'missing', amount, what)], one per sentence."""
    out = []
    for clause in re.split(r"[.!?;]+|\band\b", facts.clean_text, flags=re.I):
        c = clause.strip().lower()
        if not c:
            continue
        if re.search(r"spoil|smell(ed)? off|gone off|rotten|mou?ldy|sour", c):
            k = "spoiled"
        elif re.search(r"missing|wasn'?t in|left out", c):
            k = "missing"
        else:
            continue
        amt, what = missing_amount(order, Facts("missing", clean_text=c))
        if amt > 0 and not re.match(r"\d+ x meal$", what):
            out.append((k, amt, what))
    return out


def allergen_amount(order: dict, facts: Facts) -> tuple[int, str]:
    """The meal that should not have been sent: the one named meal on the order (e.g. 'satay')."""
    named = [l for l in (order.get("lines") or []) if isinstance(l, dict) and str(l.get("kind")) == "meal"
             and str(l.get("item", "")).lower() not in ("meal", "")]
    if len(named) == 1:
        return cents(named[0].get("price")), f"1 x {named[0].get('item')}"
    return 0, ""


def spoiled_amount(order: dict, facts: Facts) -> tuple[int, str]:
    f = Facts("missing", clean_text=facts.clean_text)
    return missing_amount(order, f)


# ---------- weeks and cutoffs ----------

def week_label(d: datetime, style: str = "W") -> str:
    if style == "iso":
        y, w, _ = d.isocalendar()
        return f"{y}-W{w:02d}"
    return d.strftime("%Y-W%W")


def parse_now(virtual_now: str) -> datetime:
    s = str(virtual_now or "").replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        dt = datetime.now(TZ)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ)


def day_key(day: str) -> str:
    d = str(day or "").lower()[:3]
    return d if d in DAYS else ""


def next_open_box(delivery_day: str, now: datetime, cutoffs: dict | None = None) -> datetime | None:
    """The first box of this delivery day whose packing cutoff has not passed (Irish time).
    A change after the cutoff applies to the following week (Declan)."""
    dk = day_key(delivery_day)
    if not dk:
        return None
    cut = (cutoffs or DEFAULT_CUTOFFS).get(dk) or DEFAULT_CUTOFFS.get(dk, "")
    m = re.match(r"(\w{3})\w*\s+(\d{1,2}):(\d{2})", str(cut).lower())
    for add in range(0, 15):
        day = (now + timedelta(days=add)).replace(hour=12, minute=0, second=0, microsecond=0)
        if DAYS[day.weekday()] != dk:
            continue
        if m:
            cut_day = DAYS.index(m.group(1)[:3])
            back = (day.weekday() - cut_day) % 7 or 7
            cutoff = (day - timedelta(days=back)).replace(hour=int(m.group(2)), minute=int(m.group(3)))
            if now >= cutoff:
                continue
        return day
    return None


def office(customer: str, policy: Policy) -> bool:
    return str(customer or "").lower().startswith(policy.office_prefix)
