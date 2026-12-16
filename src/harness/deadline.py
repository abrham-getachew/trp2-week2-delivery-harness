"""When the answer to the current relay item must be back at Sim Hours (wall clock, seconds).

Deadlines run from sent_wall_ms (Halden: 120 s per delivery). Each relay item sets this for its own
task, so a slow Sim Hours queue does not make our answer late."""
import contextvars
import time

DELIVER_DEADLINE_S = 120
_deadline: contextvars.ContextVar[float | None] = contextvars.ContextVar("deadline", default=None)


def set_from_item(item: dict, allowed_s: float = DELIVER_DEADLINE_S) -> None:
    sent = item.get("sent_wall_ms") or (item.get("payload") or {}).get("sent_wall_ms") \
        if isinstance(item, dict) else None
    try:
        sent_s = float(sent) / 1000.0
    except (TypeError, ValueError):
        return
    age = time.time() - sent_s
    if -5 <= age <= allowed_s:            # ignore it if this PC's clock is clearly off
        _deadline.set(sent_s + allowed_s)


def answer_by(default_budget_s: float) -> float:
    """Wall time by which we must have answered, keeping a safety margin for the reply itself."""
    own = time.time() + default_budget_s
    d = _deadline.get()
    return min(own, d - 15) if d else own
