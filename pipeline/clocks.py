"""Turn relative terms ("within 60 days of entry", "for 20 years") into dates."""
from __future__ import annotations
from datetime import date, timedelta
import calendar


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def add(d: date, amount: int, unit: str) -> date:
    if unit == "days":
        return d + timedelta(days=amount)
    if unit == "business_days":
        step = 1 if amount >= 0 else -1
        left = abs(amount)
        while left:
            d += timedelta(days=step)
            if d.weekday() < 5:
                left -= 1
        return d
    if unit == "months":
        return _add_months(d, amount)
    if unit == "years":
        return _add_months(d, 12 * amount)
    raise ValueError(unit)


def resolve(clock: dict | None, anchors: dict[str, str]) -> str | None:
    """clock: {"anchor","amount","unit"} or {"anchor":"fixed_date","date"}.
    anchors: known dates for this order, e.g. {"entry": "2024-03-01"}.
    Returns an ISO date, or None when the anchor date is not known yet."""
    if not clock or clock.get("anchor") in (None, "none"):
        return None
    if clock["anchor"] == "fixed_date":
        return clock["date"]
    if clock.get("until_event") or clock.get("amount") is None:
        return None  # open-ended: runs until an event with no computable date
    start = anchors.get(clock["anchor"])
    if not start:
        return None
    return add(date.fromisoformat(start), clock["amount"], clock["unit"]).isoformat()


def status(ob: dict, anchors: dict[str, str], today: date, has_evidence: bool = False) -> str:
    """Neutral status for one obligation. Overrides (modified, ended_early) are
    set from events elsewhere and win over this."""
    if ob.get("status_override"):
        return ob["status_override"]
    end = resolve(ob.get("duration"), anchors)
    if end and date.fromisoformat(end) < today:
        return "expired"
    if has_evidence:
        return "evidence_on_record"
    due = resolve(ob.get("deadline"), anchors)
    if due and date.fromisoformat(due) >= today:
        return "not_yet_due"
    if due is None and ob.get("deadline") and ob["deadline"].get("anchor") not in ("none", None):
        return "not_yet_due"  # anchor date unknown: do not claim a due date has passed
    return "no_public_evidence"
