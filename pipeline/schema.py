"""Shape of an extracted order file (data/extracted/<order_id>.json) and its validator.

Extraction is done by a Claude batch session; this module is the contract that
session writes to and that every later step reads from.
"""
from __future__ import annotations

OBLIGATION_STATUSES = (
    "not_yet_due", "due_date_unknown", "in_force", "evidence_on_record", "no_public_evidence",
    "modified", "ended_early", "expired",
)
REMEDY_OUTCOMES = (
    "operating_under_buyer", "resold", "closed", "buyer_bankrupt", "reacquired", "unknown",
)
AGREEMENT_STATES = (
    "active", "extended", "breach_declared", "dismissed_on_time", "ended_early", "converted_to_plea",
)
RECORD_TYPES = ("order", "agreement", "merger_remedy")

# What kind of duty a clause creates. Kept short so labelling stays consistent.
CATEGORIES = (
    "prohibition",        # must not do X
    "affirmative_act",    # must do X (delete data, divest, implement a program)
    "payment",            # money judgment, redress, civil penalty
    "notice",             # must tell consumers, customers or employees
    "reporting",          # compliance report to the agency
    "recordkeeping",      # must keep records
    "assessment",         # third-party assessor, monitor or trustee
    "divestiture",        # sell named assets
    "cooperation",        # cooperate with the agency or with an investigation
    "term",               # sets how long the order or agreement lasts
)

# What starts a clock. "fixed_date" means the document states a calendar date.
ANCHORS = ("entry", "issuance", "effective", "service", "signing", "closing", "fixed_date", "event", "none")
FORUMS = ("administrative", "federal_court")
UNITS = ("days", "business_days", "months", "years")

REQUIRED_ORDER = ("order_id", "record_type", "agency", "title", "source_url", "source_sha256", "respondents", "obligations")
REQUIRED_OBLIGATION = ("clause", "summary", "category", "quote", "who")


def validate(order: dict) -> list[str]:
    """Return a list of problems. Empty list means the file is well formed."""
    errs: list[str] = []
    for k in REQUIRED_ORDER:
        if k not in order:
            errs.append(f"order: missing {k}")
    if order.get("forum") not in FORUMS:
        errs.append(f"order: bad forum {order.get('forum')!r}")
    if order.get("record_type") not in RECORD_TYPES:
        errs.append(f"order: bad record_type {order.get('record_type')!r}")
    for i, r in enumerate(order.get("respondents", [])):
        if not r.get("name_as_written"):
            errs.append(f"respondent {i}: missing name_as_written")
    seen: set[str] = set()
    for i, ob in enumerate(order.get("obligations", [])):
        tag = f"obligation {ob.get('clause', i)}"
        for k in REQUIRED_OBLIGATION:
            if not ob.get(k):
                errs.append(f"{tag}: missing {k}")
        if ob.get("category") not in CATEGORIES:
            errs.append(f"{tag}: bad category {ob.get('category')!r}")
        if ob.get("clause") in seen:
            errs.append(f"{tag}: duplicate clause id")
        seen.add(ob.get("clause"))
        for name in ("deadline", "duration"):
            c = ob.get(name)
            if c is None:
                continue
            if c.get("anchor") not in ANCHORS:
                errs.append(f"{tag}: {name} bad anchor {c.get('anchor')!r}")
            if c.get("anchor") == "fixed_date":
                if not c.get("date"):
                    errs.append(f"{tag}: {name} fixed_date needs date")
            elif c.get("anchor") == "event" and not c.get("event"):
                errs.append(f"{tag}: {name} event anchor needs an event description")
            elif c.get("until_event"):
                if name != "duration":
                    errs.append(f"{tag}: until_event is only for durations")
            elif c.get("anchor") not in ("none",):
                if c.get("unit") not in UNITS or not isinstance(c.get("amount"), int):
                    errs.append(f"{tag}: {name} needs integer amount and a unit")
        a = ob.get("amount_usd")
        if a is not None and not isinstance(a, (int, float)):
            errs.append(f"{tag}: amount_usd must be a number")
        if ob.get("category") == "payment" and "judgment_usd" not in ob:
            errs.append(f"{tag}: payment needs judgment_usd (full figure, or null)")
    return errs
