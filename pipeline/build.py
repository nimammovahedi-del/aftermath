"""Build the static site and the /exports/v1/ snapshot from committed data.

Usage: python3 -m pipeline.build --out dist [--today YYYY-MM-DD] [--base-url URL] [--root DIR]

What publishes
- An order file publishes only when it parses, passes pipeline.schema.validate,
  was read under extraction guide "v2", and its text_path exists.
- Inside a published order, an obligation publishes only when its quote verifies
  against the text (pipeline.verify) and is at most 600 characters once
  normalised (the same limit as pipeline.check_extracted). An order left with no
  verified obligations is skipped.

Dates and statuses
- Clock anchors come from the order's own anchor_dates. For an administrative
  order whose text prints no issuance date and whose catalog status is
  "entered", the FTC case page timeline date is used as the issuance anchor and
  the order carries date_from_catalog = True, which every page shows.
- An administrative order whose clock says "entry of this Order" has its entry
  anchor counted from the issuance date (printed or from the case page), and the
  page says so.
- Anchors with no known date (effective, service, events, ...) stay unresolved
  and are shown as "date not public". Nothing is guessed.
- Status comes from pipeline.clocks.status with has_evidence False (no evidence
  matching yet). A proposed order (catalog status "proposed", or an unsigned
  copy the catalog does not list as entered) gets no status: export status is
  null with obligation.proposed true, and pages show the display state
  "proposed". Modification documents are shown as notices; they never change a
  status on their own, except one that sets aside or vacates the whole order
  (sets_aside_whole_order): then every obligation is ended_early, with
  status_as_of and evidence_url taken from that document.

All markup lives in site/templates/, all wording in site/labels.json.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from . import charts, clocks, export, labels, schema, verify, views

ROOT = Path(__file__).resolve().parent.parent
MAX_FILES = 18_000
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_QUOTE_CHARS = 600
ORDERS_PER_PAGE = 500
DEADLINE_WINDOW_DAYS = 180
DATE_ANCHORS = ("entry", "issuance", "effective", "service", "signing", "closing")
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class BuildError(Exception):
    pass


# ----------------------------------------------------------------------------- inputs

def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


class Sources:
    """orders.jsonl rows, docs.jsonl rows and case files for one agency."""

    def __init__(self, src_dir: Path):
        self.dir = src_dir
        self.orders = {r["order_id"]: r for r in read_jsonl(src_dir / "orders.jsonl") if r.get("order_id")}
        self.docs = {r["doc_id"]: r for r in read_jsonl(src_dir / "docs.jsonl") if r.get("doc_id")}
        self._cases: dict[str, dict | None] = {}

    def case(self, slug: str | None) -> dict | None:
        if not slug:
            return None
        if slug not in self._cases:
            p = self.dir / "cases" / f"{slug}.json"
            try:
                self._cases[slug] = json.loads(p.read_text()) if p.exists() else None
            except json.JSONDecodeError:
                self._cases[slug] = None
        return self._cases[slug]


def valid_iso(s) -> bool:
    if not isinstance(s, str) or not ISO.match(s):
        return False
    try:
        date.fromisoformat(s)
        return True
    except ValueError:
        return False


def load_extracted(root: Path, report: dict) -> list[dict]:
    """Apply the publish filter. Returns orders with only verified obligations."""
    seen_ids: set[str] = set()
    out = []
    files = sorted((root / "data" / "extracted" / "ftc").glob("*.json"))
    report["files_seen"] = len(files)

    def skip(f: Path, reason: str):
        report["skipped"].append({"file": f.name, "reason": reason})

    for f in files:
        try:
            order = json.loads(f.read_text())
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
            skip(f, f"not readable JSON ({type(e).__name__})")
            continue
        if not isinstance(order, dict):
            skip(f, "not a JSON object")
            continue
        guide = (order.get("extraction") or {}).get("guide")
        if guide != "v2":
            skip(f, f"extraction guide is {guide!r}, not 'v2'")
            continue
        try:
            errs = schema.validate(order)
        except Exception as e:  # wrong types deep in the file
            errs = [f"validator crashed: {type(e).__name__}"]
        if errs:
            skip(f, "schema: " + "; ".join(errs[:3]) + (f" (+{len(errs) - 3} more)" if len(errs) > 3 else ""))
            continue
        if order["order_id"] in seen_ids:
            skip(f, f"duplicate order_id {order['order_id']}")
            continue
        tp = order.get("text_path")
        text_file = (root / tp) if tp else None
        if not text_file or not text_file.is_file():
            skip(f, f"text_path missing or not found: {tp!r}")
            continue
        order = copy.deepcopy(order)
        text = text_file.read_text(errors="replace")
        verify.verify_order(order, text)
        kept = []
        for ob in order["obligations"]:
            oid = f"{order['order_id']}#{ob.get('clause')}"
            if not ob.pop("quote_verified", False):
                report["obligations_dropped"].append({"id": oid, "reason": "quote not found in source text"})
            elif len(verify.normalise(ob["quote"])) > MAX_QUOTE_CHARS:
                report["obligations_dropped"].append({"id": oid, "reason": "quote longer than 600 characters"})
            else:
                kept.append(ob)
        if not kept:
            skip(f, "no obligation with a verified quote")
            continue
        order["obligations"] = kept
        order["_file"] = f.name
        seen_ids.add(order["order_id"])
        out.append(order)
    return out


# ----------------------------------------------------------------------------- clocks and wording

def anchor_phrase(clock: dict) -> str:
    return labels.load()["anchors"].get(clock.get("anchor"), str(clock.get("anchor")))


def clock_text(kind: str, clock: dict | None, anchors: dict, proposed: bool, notes: dict | None = None) -> str | None:
    """kind is "due" (deadline) or "runs" (duration). notes maps an anchor to a suffix
    saying where its date came from. Wording from labels.json."""
    t = labels.load()["clock_text"]
    if not clock:
        return t["none"] if kind == "due" else None
    a = clock.get("anchor")
    if a in (None, "none"):
        return t["none"] if kind == "due" else t["runs_none"]
    if a == "fixed_date":
        return t[f"{kind}_fixed"].format(date=clock["date"])
    event = clock.get("event")
    amount = clock.get("amount")
    if kind == "runs" and (clock.get("until_event") or amount in (None, 0)) and a == "event":
        return t["runs_until_event"].format(event=event)
    if amount is None:
        return t["runs_none"] if kind == "runs" else t["none"]
    sp = labels.span(amount, clock.get("unit"))
    if a == "event":
        if proposed:
            return t[f"{kind}_proposed_event"].format(span=sp, event=event)
        if kind == "due" and amount == 0:
            return t["due_event_zero"].format(event=event)
        return t["due_event" if kind == "due" else "runs_event"].format(span=sp, event=event)
    key = "due_zero" if kind == "due" and amount == 0 else kind
    if proposed:
        return t[f"{key}_proposed"].format(span=sp, anchor=anchor_phrase(clock))
    resolved = clocks.resolve(clock, anchors)
    if resolved:
        note = (notes or {}).get(a, "")
        return t[f"{key}_resolved"].format(date=resolved, span=sp, anchor=anchor_phrase(clock), note=note)
    return t[f"{key}_unresolved"].format(span=sp, anchor=anchor_phrase(clock))


def recurring_text(rec: dict | None) -> str | None:
    if not rec or not isinstance(rec.get("amount"), int) or not rec.get("unit"):
        return None
    return labels.load()["clock_text"]["recurring"].format(span=labels.span(rec["amount"], rec["unit"]))


def usd(x) -> str | None:
    if x is None or isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    if float(x) == int(x):
        return f"${int(x):,}"
    return f"${x:,.2f}"


def html_anchor(clause: str, used: set[str]) -> str:
    base = "c-" + re.sub(r"[^A-Za-z0-9._-]+", "-", clause).strip("-")
    a, n = base, 2
    while a in used:
        a, n = f"{base}-{n}", n + 1
    used.add(a)
    return a


# ----------------------------------------------------------------------------- set-aside orders

SET_ASIDE = re.compile(r"\bset(?:ting|s)?[\s-]+aside\b|\bvacat(?:e|es|ed|ing)\b(?:\s+and\s+\w+)?\s+(?:the\s+|its\s+|this\s+)?"
                       r"(?:final\s+|consent\s+|decision\s+and\s+|stipulated\s+)?(?:order|judgment)\b", re.I)
NOT_WHOLE = re.compile(r"\bin\s+part\b|\bpartial|\bmodif|\bden(?:y|ies|ied|ying)\b|\bproposed\b", re.I)


def sets_aside_whole_order(label: str | None) -> bool:
    """True when a modification document's label sets aside or vacates the whole
    order ("Order Reopening and Setting Aside Order", "Order Vacating the Final
    Order"). Labels that modify, act in part, deny, are proposed, or are a
    petition do not count,
    nor does vacating something else ("Order Vacating Status Conference")."""
    s = (label or "").strip()
    if re.match(r"(?:\w+\s+){0,4}?petition\b", s, re.I) and not re.match(r"(?:commission\s+)?order\b", s, re.I):
        return False  # a petition asks for a set-aside; it does not grant one
    return bool(SET_ASIDE.search(s)) and not NOT_WHOLE.search(s)


# ----------------------------------------------------------------------------- page models

def order_model(order: dict, src: Sources, today: date, report: dict) -> dict:
    L = labels.load()
    oid = order["order_id"]
    row = src.orders.get(oid)
    if row is None:
        report["workarounds"]["no_orders_jsonl_row"].append(oid)
        row = {}
    case = src.case(row.get("slug"))
    if row and case is None:
        report["workarounds"]["no_case_file"].append(oid)
    catalog_status = row.get("status") or "unknown"
    timeline_date = row.get("timeline_date") if valid_iso(row.get("timeline_date")) else None

    printed = {}
    for k, v in (order.get("anchor_dates") or {}).items():
        if k in DATE_ANCHORS and v:
            if valid_iso(v):
                printed[k] = v
            else:
                report["workarounds"]["bad_anchor_date"].append(f"{oid}: {k}={v!r}")
    anchors = dict(printed)

    proposed = catalog_status == "proposed" or (bool(order.get("is_proposed_or_unsigned")) and catalog_status != "entered")
    if proposed and printed:
        report["workarounds"]["proposed_but_dated"].append(oid)

    date_from_catalog = False
    if (not proposed and "issuance" not in anchors and order.get("forum") == "administrative"
            and catalog_status == "entered" and timeline_date):
        anchors["issuance"] = timeline_date
        date_from_catalog = True
        report["workarounds"]["issuance_from_case_page"].append(oid)
    if proposed:
        anchors = {}

    # administrative orders sometimes word a clock "entry of this Order": count it from the issue date
    entry_from_issuance = False
    if order.get("forum") == "administrative" and "entry" not in anchors and anchors.get("issuance"):
        anchors["entry"] = anchors["issuance"]
        entry_from_issuance = True
        if any((ob.get(n) or {}).get("anchor") == "entry" for ob in order["obligations"] for n in ("deadline", "duration")):
            report["workarounds"]["entry_from_issuance"].append(oid)
    # court orders whose judge's date line is unreadable in the text: count "entry" from the clerk's filing stamp
    entry_from_filed = False
    filed = (order.get("anchor_dates") or {}).get("filed")
    if (not proposed and order.get("forum") != "administrative" and "entry" not in anchors
            and valid_iso(filed)):
        anchors["entry"] = filed
        entry_from_filed = True
        report["workarounds"]["entry_from_filed"].append(oid)
    ct = L["clock_text"]
    cat_note = ct["from_catalog_suffix"] if date_from_catalog else ""
    notes = {"issuance": cat_note}
    if entry_from_issuance:
        notes["entry"] = ct["entry_from_issuance_suffix"] + cat_note
    if entry_from_filed:
        notes["entry"] = ct["entry_from_filed_suffix"]

    set_aside = None
    for m in sorted((m for m in row.get("modified_by") or [] if isinstance(m, dict)), key=lambda m: m.get("date") or ""):
        if sets_aside_whole_order(m.get("label")) and valid_iso(m.get("date")) and m["date"] <= today.isoformat():
            set_aside = {"date": m["date"], "label": m.get("label"), "url": m.get("url")}
            break
    if set_aside:
        if proposed:
            report["workarounds"]["set_aside_but_proposed"].append(oid)
            set_aside = None
        else:
            report["workarounds"]["set_aside"].append(f"{oid}: {set_aside['date']} {set_aside['label']}")

    order_date = anchors.get("issuance") or anchors.get("entry")
    order_date_source = ("ftc_case_page" if date_from_catalog else
                         "court_filing_stamp" if (entry_from_filed and not anchors.get("issuance")) else "order") if order_date else None
    if not proposed and not order_date:
        report["workarounds"]["no_order_date"].append(oid)

    used: set[str] = set()
    obs = []
    for ob in order["obligations"]:
        clock_ob = {"deadline": ob.get("deadline"), "duration": ob.get("duration"), "category": ob.get("category"),
                    "status_override": "ended_early" if set_aside else None}
        try:
            due = clocks.resolve(ob.get("deadline"), anchors)
            end = clocks.resolve(ob.get("duration"), anchors)
            st = None if proposed else clocks.status(clock_ob, anchors, today, has_evidence=False)
            deadline_txt = clock_text("due", ob.get("deadline"), anchors, proposed, notes)
            duration_txt = clock_text("runs", ob.get("duration"), anchors, proposed, notes)
        except (ValueError, KeyError, TypeError) as e:
            report["obligations_dropped"].append({"id": f"{oid}#{ob['clause']}", "reason": f"clock error: {type(e).__name__}: {e}"})
            continue
        for name, val in (("deadline", ob.get("deadline")), ("duration", ob.get("duration"))):
            a = (val or {}).get("anchor")
            if val and a not in (None, "none", "fixed_date") and not (name == "duration" and val.get("until_event")) \
                    and not anchors.get(a) and not proposed:
                report["workarounds"]["unresolved_clocks"][a] = report["workarounds"]["unresolved_clocks"].get(a, 0) + 1
        if st is not None and st not in schema.OBLIGATION_STATUSES:
            raise BuildError(f"status {st!r} is outside the fixed vocabulary")
        shown = labels.display_state("proposed") if proposed else labels.status(st)
        conf = ob.get("confidence")
        dur = ob.get("duration") or {}
        term_start = None
        if end:
            if dur.get("anchor") == "fixed_date":
                term_start = order_date
            else:
                term_start = anchors.get(dur.get("anchor"))
        continuing_no_end = (not clocks.has_clock(ob.get("deadline")) and not clocks.has_clock(ob.get("duration"))
                             and ob.get("category") in clocks.CONTINUING_CATEGORIES)
        obs.append({
            "clause": ob["clause"],
            "anchor": html_anchor(ob["clause"], used),
            "summary": ob["summary"],
            "category": ob["category"],
            "category_label": L["categories"].get(ob["category"], ob["category"]),
            "who": ob["who"],
            "reports_to": ob.get("reports_to"),
            "quote": ob["quote"],
            "deadline_text": deadline_txt,
            "duration_text": duration_txt,
            "recurring_text": recurring_text(ob.get("recurring")),
            "deadline_clock": ob.get("deadline") if isinstance(ob.get("deadline"), dict) else None,
            "due_date": due,
            "term_end": end,
            "term_start": term_start,
            "recurring": ob.get("recurring") if isinstance(ob.get("recurring"), dict) else None,
            "continuing_no_end": continuing_no_end,
            "status": st,
            "status_as_of": set_aside["date"] if set_aside else today.isoformat(),
            "evidence_url": set_aside["url"] if set_aside else None,
            "evidence_text": L["evidence_text"].format(label=set_aside["label"], date=set_aside["date"]) if set_aside else None,
            "status_label": shown["label"],
            "status_explanation": shown["explanation"],
            "judgment": usd(ob.get("judgment_usd")),
            "payable": usd(ob.get("amount_usd")),
            "payable_stated": ob.get("amount_usd") is not None,
            "amount_value": max([v for v in (ob.get("judgment_usd"), ob.get("amount_usd"))
                                 if isinstance(v, (int, float)) and not isinstance(v, bool)], default=None),
            "suspended": bool(ob.get("suspended")),
            "confidence": conf if isinstance(conf, (int, float)) and not isinstance(conf, bool) else None,
        })

    def doc_link(d: dict) -> dict:
        return {"date": d.get("date") or d.get("timeline_date"), "label": d.get("label") or d.get("doc_id"), "url": d.get("url")}

    mods = [{**doc_link(m), "sets_aside": sets_aside_whole_order(m.get("label"))}
            for m in row.get("modified_by") or [] if isinstance(m, dict)]
    pets = []
    for p in row.get("petitions") or []:
        d = src.docs.get(p) if isinstance(p, str) else p
        pets.append(doc_link(d) if isinstance(d, dict) else {"date": None, "label": str(p), "url": None})
    mods.sort(key=lambda d: d["date"] or "")
    pets.sort(key=lambda d: d["date"] or "")

    slug = oid[4:] if oid.startswith("ftc-") else oid
    term = order.get("term") or None
    doc = src.docs.get(order.get("source_doc_id") or row.get("doc_id") or "") or {}
    respondents = []
    for r in order.get("respondents") or []:
        respondents.append({**r, "role_label": L["roles"].get(r.get("role"), r.get("role"))})
    return {
        "order_id": oid,
        "slug": slug,
        "path": f"/orders/{slug}/",
        "record_type": order.get("record_type", "order"),
        "agency": order.get("agency", "FTC"),
        "title": order["title"],
        "case_title": (case or {}).get("long_title") or (case or {}).get("title") or row.get("title"),
        "case_url": (case or {}).get("url"),
        "matter_numbers": [m for m in (case or {}).get("matter_numbers") or [] if isinstance(m, str)],
        "civil_action_numbers": [m for m in (case or {}).get("civil_action_numbers") or [] if isinstance(m, str)],
        "forum": order["forum"],
        "forum_label": L["forums"].get(order["forum"], order["forum"]),
        "court": order.get("court"),
        "docket_numbers": order.get("docket_numbers") or [],
        "respondents": respondents,
        "source_url": order["source_url"],
        "source_sha256": order["source_sha256"],
        "text_path": order.get("text_path"),
        "captured_at": doc.get("captured_at"),
        "updated_at": (order.get("extraction") or {}).get("date"),
        "catalog_status": catalog_status,
        "catalog_status_label": L["catalog_status"].get(catalog_status, catalog_status),
        "catalog_timeline_date": timeline_date,
        "order_date": order_date,
        "order_date_source": order_date_source,
        "order_date_source_label": L["date_source"].get(order_date_source) if order_date_source else None,
        "list_date": order_date or timeline_date,
        "list_date_from_case_page": not order_date or date_from_catalog,
        "printed_dates": printed,
        "date_from_catalog": date_from_catalog,
        "no_dates": not proposed and not order_date,
        "proposed": proposed,
        "unsigned_but_entered": bool(order.get("is_proposed_or_unsigned")) and not proposed,
        "covers_only_some_parties": bool(order.get("covers_only_some_parties")),
        "modifications": mods,
        "petitions": pets,
        "term_text": clock_text("runs", term, anchors, proposed, notes) if term else None,
        "set_aside": set_aside,
        "obligations": obs,
    }


# ----------------------------------------------------------------------------- charts, home page, search

EXAMPLE_ORDER_ID = "ftc-192-3128-amazoncom-alexa-us-v"
HOME_CHART_ROWS = 8
STATUS_STYLE = {"in_force": "inf", "not_yet_due": "nyd", "evidence_on_record": "rec", "no_public_evidence": "npe",
                "expired": "exp", "ended_early": "end", "modified": "mod", "due_date_unknown": "unk", "proposed": "prop"}
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]


def long_date(s: str | None) -> str:
    """2023-07-19 -> 19 July 2023."""
    if not valid_iso(s):
        return s or ""
    d = date.fromisoformat(s)
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


NUMBER_WORDS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
                "sixteen seventeen eighteen nineteen twenty").split()
TENS = {30: "thirty", 40: "forty", 50: "fifty"}


def number_words(n: int) -> str:
    """3 -> "three", 20 -> "twenty", 30 -> "thirty"; other numbers as digits."""
    if 0 <= n < len(NUMBER_WORDS):
        return NUMBER_WORDS[n]
    return TENS.get(n, str(n))


def money_short(x) -> str | None:
    """25000000 -> $25M, 1250000 -> $1.25M, 40000 -> $40K."""
    if x is None:
        return None
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(x) >= div:
            v = f"{x / div:.2f}".rstrip("0").rstrip(".")
            return f"${v}{suf}"
    return usd(x)


def years_between(a: str, b: str) -> int:
    return round((date.fromisoformat(b) - date.fromisoformat(a)).days / 365.25)


def status_key(o: dict, ob: dict) -> str:
    return "proposed" if o["proposed"] else ob["status"]


def status_rows(orders: list[dict]) -> list[dict]:
    """Counts per status (plus the proposed display state), largest first, for the status bars."""
    L = labels.load()
    counts: dict[str, int] = {}
    for o in orders:
        for ob in o["obligations"]:
            k = status_key(o, ob)
            counts[k] = counts.get(k, 0) + 1
    order = list(L["statuses"]) + ["proposed"]
    keys = sorted((k for k in counts if counts[k]), key=lambda k: (-counts[k], order.index(k)))
    top = max(counts.values(), default=0) or 1
    rows = []
    for k in keys:
        lab = L["display_states"]["proposed"] if k == "proposed" else L["statuses"][k]
        rows.append({"key": k, "style": STATUS_STYLE[k], "label": lab["label"], "count": counts[k],
                     "pct": round(counts[k] / top * 100, 1), "share": round(counts[k] / sum(counts.values()) * 100, 2)})
    return rows


def add_clock(o: dict, today: date) -> None:
    """Attach the order's clock chart (drawn when at least two duties have drawable dates)."""
    L = labels.load()["site"]["chart"]
    rows = charts.clock_rows(o)
    o["clock_rows"] = rows
    o["clock_shown"] = len(rows)
    ck = dict(link_base="", title=f"Clock chart for {o['title']}",
              set_aside=date.fromisoformat(o["set_aside"]["date"]) if o["set_aside"] else None,
              today_label=L["today"], open_label=L["open"], set_aside_label=L["set_aside"])
    o["clock_svg"] = charts.clock_svg(rows, today, **ck) if len(rows) >= 2 else ""
    o["clock_html"] = charts.clock_html(rows, today, **ck) if len(rows) >= 2 else ""
    o["clock_kinds"] = sorted({r["kind"] for r in rows}, key=charts.KIND_RANK.get)
    o["status_rows"] = status_rows([o])
    kinds: dict[str, int] = {}
    for ob in o["obligations"]:
        kinds[ob["category"]] = kinds.get(ob["category"], 0) + 1
    cats = labels.load()["categories"]
    o["kind_counts"] = [{"key": k, "label": cats.get(k, k), "count": n}
                        for k, n in sorted(kinds.items(), key=lambda kv: (-kv[1], kv[0]))]
    ends = [ob["term_end"] for ob in o["obligations"] if ob["term_end"]]
    o["last_end"] = max(ends) if ends else None
    pays = [ob for ob in o["obligations"] if ob["category"] == "payment" and (ob["judgment"] or ob["payable"])]
    o["main_payment"] = max(pays, key=lambda ob: ob["amount_value"] or 0) if pays else None
    o["main_payment_short"] = money_short(o["main_payment"]["amount_value"]) if o["main_payment"] else None


def pick_example(orders: list[dict]) -> dict | None:
    """The order shown on the home page: EXAMPLE_ORDER_ID when published and not proposed; otherwise the
    non-proposed dated order whose last computed end date is furthest from its order date (ties: order_id)."""
    for o in orders:
        if o["order_id"] == EXAMPLE_ORDER_ID and not o["proposed"] and o["order_date"]:
            return o
    cands = [o for o in orders if not o["proposed"] and o["order_date"] and o["last_end"] and o["clock_shown"] >= 2]
    if not cands:
        return None
    return max(cands, key=lambda o: ((date.fromisoformat(o["last_end"]) - date.fromisoformat(o["order_date"])).days,
                                     o["order_id"]))


def anatomy_duty(o: dict) -> dict:
    """The duty shown in the anatomy card: a payment with a due date, else any duty with a due date, else the first."""
    obs = o["obligations"]
    for test in (lambda ob: ob["category"] == "payment" and ob["due_date"], lambda ob: ob["due_date"], lambda ob: True):
        for ob in obs:
            if test(ob):
                return ob
    return obs[0]


def short_quote(q: str, n: int = 170) -> tuple[str, bool]:
    q = " ".join(q.split())
    if len(q) <= n:
        return q, False
    return q[:n].rsplit(" ", 1)[0], True


def home_model(orders: list[dict], today: date) -> dict:
    L = labels.load()
    S = L["site"]
    all_obs = [(o, ob) for o in orders for ob in o["obligations"]]
    cats: dict[str, int] = {}
    for _, ob in all_obs:
        cats[ob["category"]] = cats.get(ob["category"], 0) + 1
    spans = [years_between(ob["term_start"], ob["term_end"]) for o, ob in all_obs
             if not o["proposed"] and ob["term_start"] and ob["term_end"] and ob["term_start"] <= ob["term_end"]]
    # how long an order runs: per order, its longest computed duty; the most common value is "typical"
    span_counts: dict[int, int] = {}
    for o in orders:
        ys = [years_between(ob["term_start"], ob["term_end"]) for ob in o["obligations"]
              if not o["proposed"] and ob["term_start"] and ob["term_end"] and ob["term_start"] <= ob["term_end"]]
        if ys and max(ys) > 0:
            span_counts[max(ys)] = span_counts.get(max(ys), 0) + 1
    typical = max(span_counts, key=lambda y: (span_counts[y], y)) if span_counts else None
    years = sorted(o["list_date"][:4] for o in orders if o["list_date"])
    m = {
        "orders": len(orders),
        "duties": len(all_obs),
        "in_force": sum(1 for o, ob in all_obs if not o["proposed"] and ob["status"] == "in_force"),
        "longest_years": max(spans) if spans else None,
        "typical_years": typical,
        "typical_years_words": number_words(typical) if typical else None,
        "year_from": years[0] if years else None,
        "year_to": years[-1] if years else None,
        "status_rows": status_rows(orders),
        "n_statuses": len(L["statuses"]),
    }
    fl = S["flow"]
    m["flow_nodes"] = [
        {"title": fl[0]["title"], "sub": fl[0]["sub"].format(n=f"{len(orders):,}")},
        {"title": fl[1]["title"], "sub": fl[1]["sub"].format(n=f"{cats.get('prohibition', 0):,}")},
        {"title": fl[2]["title"], "sub": fl[2]["sub"].format(n=f"{cats.get('affirmative_act', 0) + cats.get('notice', 0):,}")},
        {"title": fl[3]["title"], "sub": fl[3]["sub"].format(n=f"{cats.get('payment', 0):,}")},
        {"title": fl[4]["title"], "sub": fl[4]["sub"]},
        {"title": fl[5]["title"], "sub": fl[5]["sub"].format(n=m["n_statuses"])},
    ]
    m["flow_notes"] = [{**n, "what": f["what"].format(n=m["n_statuses"]), "why": f["why"]}
                       for n, f in zip(m["flow_nodes"], fl)]
    m["flow_svg"] = charts.flow_svg(m["flow_nodes"])
    ex = pick_example(orders)
    m["example"] = None
    if ex:
        C = S["chart"]
        rows = charts.pick_rows(ex["clock_rows"], HOME_CHART_ROWS)
        ck = dict(link_base=ex["path"], title=f"Clock chart for {ex['title']}",
                  set_aside=date.fromisoformat(ex["set_aside"]["date"]) if ex["set_aside"] else None,
                  today_label=C["today"], open_label=C["open"], set_aside_label=C["set_aside"])
        svg = charts.clock_svg(rows, today, **ck) if len(rows) >= 2 else ""
        ck_html = charts.clock_html(rows, today, **ck) if len(rows) >= 2 else ""
        span = years_between(ex["order_date"], ex["last_end"]) if ex["last_end"] else None
        duty = anatomy_duty(ex)
        q, cut = short_quote(duty["quote"])
        m["example"] = {
            "order": ex, "chart_svg": svg, "chart_html": ck_html, "shown": len(rows), "total": len(ex["obligations"]),
            "kinds": sorted({r["kind"] for r in rows}, key=charts.KIND_RANK.get),
            "span_years": span, "date_long": long_date(ex["order_date"]),
            "verb": S["date_verb"].get(ex["forum"], S["date_verb"]["default"]),
            "duty": duty, "duty_quote": q, "duty_quote_cut": cut,
            "duty_style": STATUS_STYLE[status_key(ex, duty)],
        }
    return m


def search_index(orders: list[dict]) -> list[dict]:
    """Small static index for the nav search: title, names as written, matter and docket numbers, URL."""
    out = []
    for o in orders:
        nums = []
        for n in o["matter_numbers"] + o["docket_numbers"] + o["civil_action_numbers"]:
            if n and n not in nums:
                nums.append(n)
        names = []
        for r in o["respondents"]:
            nm = r.get("name_as_written")
            if nm and nm not in names:
                names.append(nm)
        out.append({"t": o["title"], "r": names, "n": nums, "u": o["path"], "d": o["list_date"]})
    return out


def copy_static(src: Path, dest: Path) -> int:
    """Copy site/static/ to dist/static/. Returns the number of files copied."""
    if not src.is_dir():
        return 0
    shutil.copytree(src, dest)
    return sum(1 for p in dest.rglob("*") if p.is_file())


# ----------------------------------------------------------------------------- output

def env(templates: Path) -> Environment:
    e = Environment(loader=FileSystemLoader(str(templates)), autoescape=select_autoescape(["html"]),
                    undefined=StrictUndefined, keep_trailing_newline=True, trim_blocks=True, lstrip_blocks=True)
    return e


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def check_limits(out: Path, max_files: int = MAX_FILES, max_bytes: int = MAX_FILE_BYTES) -> dict:
    files = [p for p in out.rglob("*") if p.is_file()]
    big = sorted((p.stat().st_size, str(p.relative_to(out))) for p in files)
    errors = []
    if len(files) > max_files:
        errors.append(f"{len(files)} files exceeds the limit of {max_files}")
    for size, name in big:
        if size > max_bytes:
            errors.append(f"{name} is {size} bytes, over the {max_bytes} byte limit")
    largest = big[-1] if big else (0, None)
    return {"file_count": len(files), "largest_file": {"path": largest[1], "bytes": largest[0]}, "errors": errors}


def prepare_out(out: Path):
    if out.exists():
        if any(out.iterdir()) and not (out / "build-report.json").exists():
            raise BuildError(f"{out} exists, is not empty and is not a previous build; refusing to delete it")
        shutil.rmtree(out)
    out.mkdir(parents=True)


def build(out: Path, today: date, base_url: str = "https://decretal.pages.dev", root: Path = ROOT,
          site_dir: Path | None = None, max_files: int = MAX_FILES, max_bytes: int = MAX_FILE_BYTES,
          generated_at: str | None = None) -> dict:
    site_dir = site_dir or (ROOT / "site")
    report = {
        "today": today.isoformat(),
        "files_seen": 0, "published": [], "skipped": [],
        "obligations_published": 0, "obligations_dropped": [],
        "workarounds": {"issuance_from_case_page": [], "no_order_date": [],
                        "entry_from_issuance": [], "entry_from_filed": [], "set_aside": [], "set_aside_but_proposed": [], "no_orders_jsonl_row": [],
                        "no_case_file": [], "bad_anchor_date": [], "proposed_but_dated": [], "unresolved_clocks": {}},
    }
    src = Sources(root / "data" / "sources" / "ftc")
    orders = [order_model(o, src, today, report) for o in load_extracted(root, report)]
    orders = [o for o in orders if o["obligations"]]
    orders.sort(key=lambda o: (o["list_date"] or "", o["order_id"]), reverse=True)
    report["published"] = [o["order_id"] for o in orders]
    report["obligations_published"] = sum(len(o["obligations"]) for o in orders)
    report["proposed_orders"] = sum(o["proposed"] for o in orders)

    prepare_out(out)
    e = env(site_dir / "templates")
    L = labels.load()
    counts = {
        "orders": len(orders),
        "obligations": report["obligations_published"],
        "administrative": sum(o["forum"] == "administrative" for o in orders),
        "federal_court": sum(o["forum"] == "federal_court" for o in orders),
        "proposed": sum(o["proposed"] for o in orders),
    }
    for o in orders:
        add_clock(o, today)
    common = {"labels": L, "today": today.isoformat(), "counts": counts, "year": today.year,
              "status_style": STATUS_STYLE, "long_date": long_date}

    base = base_url.rstrip("/")

    def render(name: str, rel: str, **ctx):
        path = "/" + (rel[:-len("index.html")] if rel.endswith("index.html") else rel)
        write(out / rel, e.get_template(name).render(**common, base_url=base, page_path=path, **ctx))

    report["static_files"] = copy_static(site_dir / "static", out / "static")
    render("home.html", "index.html", home=home_model(orders, today))
    pages = [orders[i:i + ORDERS_PER_PAGE] for i in range(0, len(orders), ORDERS_PER_PAGE)] or [[]]
    page_urls = ["/orders/"] + [f"/orders/page/{n}/" for n in range(2, len(pages) + 1)]
    all_status = status_rows(orders)
    ostats = views.orders_stats(orders, all_status)
    companies = views.company_groups(orders)
    tabs = {"all": len(orders), "year": sum(1 for y in ostats["years"] if y["count"]), "company": companies["names"], "duty": len(ostats["kinds"])}
    oc = {"stats": ostats, "tabs": tabs}
    for n, chunk in enumerate(pages, 1):
        rel = "orders/index.html" if n == 1 else f"orders/page/{n}/index.html"
        render("orders.html", rel, orders=chunk, page=n, page_urls=page_urls, view="all", **oc)
    render("orders_year.html", "orders/year/index.html", view="year", groups=views.year_groups(orders), **oc)
    render("orders_company.html", "orders/company/index.html", view="company", companies=companies, **oc)
    render("orders_duty.html", "orders/duty/index.html", view="duty", **oc)
    for o in orders:
        render("order.html", f"orders/{o['slug']}/index.html", order=o)

    lo, hi = today - timedelta(days=DEADLINE_WINDOW_DAYS), today + timedelta(days=DEADLINE_WINDOW_DAYS)
    items = []
    for o in orders:
        if o["proposed"]:
            continue
        for ob in o["obligations"]:
            if ob["due_date"] and lo <= date.fromisoformat(ob["due_date"]) <= hi:
                items.append({"order": o, "ob": ob, "date": ob["due_date"]})
    items.sort(key=lambda x: (x["date"], x["order"]["order_id"], x["ob"]["clause"]))
    for x in items:
        x["q"] = " ".join([x["order"]["title"]] + views.order_names(x["order"]) + views.order_numbers(x["order"])).lower()
    upcoming = [x for x in items if x["date"] >= today.isoformat()]
    past = [x for x in items if x["date"] < today.isoformat()]
    render("deadlines.html", "deadlines/index.html",
           upcoming=upcoming, past=past,
           upcoming_months=views.group_by_month(upcoming), past_months=views.group_by_month(list(reversed(past))),
           months=views.deadline_months(items, lo, hi, today), long_range=views.long_range(orders, today),
           kinds=views.deadline_kinds(items),
           window_days=DEADLINE_WINDOW_DAYS, window_start=lo.isoformat(), window_end=hi.isoformat())
    render("method.html", "method/index.html",
           method=views.method_model(orders, src, report, root, all_status, pick_example(orders)))
    render("404.html", "404.html")

    index = [{"id": o["slug"], "title": o["title"], "respondents": [r["name_as_written"] for r in o["respondents"]],
              "date": o["list_date"], "forum": o["forum"], "status": o["catalog_status"],
              "obligations": len(o["obligations"])} for o in orders]
    write(out / "data" / "orders.json", json.dumps(index, ensure_ascii=False, separators=(",", ":")) + "\n")
    olist = json.dumps(views.orders_list_json(orders), ensure_ascii=False, separators=(",", ":")) + "\n"
    write(out / "data" / "orders-list.json", olist)
    report["orders_list_bytes"] = len(olist.encode("utf-8"))
    search = json.dumps(search_index(orders), ensure_ascii=False, separators=(",", ":")) + "\n"
    write(out / "data" / "search.json", search)
    report["search_index_bytes"] = len(search.encode("utf-8"))

    records = [export.record(o, ob, base_url) for o in orders for ob in o["obligations"]]
    gen = generated_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    report["export"] = export.write(out / "exports" / "v1", records, gen)
    st_counts: dict[str, int] = {}
    for rec in records:
        k = rec["obligation"]["status"] or "null (proposed)"
        st_counts[k] = st_counts.get(k, 0) + 1
    report["export_statuses"] = st_counts

    headers = site_dir / "_headers"
    if headers.exists():
        shutil.copyfile(headers, out / "_headers")

    report_path = out / "build-report.json"
    write(report_path, "{}")  # placeholder so the count includes the report itself
    report["limits"] = check_limits(out, max_files, max_bytes)
    write(report_path, json.dumps(report, indent=2, sort_keys=True) + "\n")
    report["limits"] = check_limits(out, max_files, max_bytes)
    return report


def summary(r: dict) -> str:
    w = r["workarounds"]
    lines = [
        f"build for {r['today']}",
        f"order files seen:        {r['files_seen']}",
        f"orders published:        {len(r['published'])}",
        f"files skipped:           {len(r['skipped'])}",
    ]
    reasons: dict[str, int] = {}
    for s in r["skipped"]:
        key = s["reason"].split(":")[0] if s["reason"].startswith("schema") else s["reason"]
        reasons[key] = reasons.get(key, 0) + 1
    for k, v in sorted(reasons.items(), key=lambda kv: -kv[1]):
        lines.append(f"  {v:5d}  {k}")
    lines += [
        f"obligations published:   {r['obligations_published']}",
        f"obligations dropped:     {len(r['obligations_dropped'])}",
        f"issuance date from FTC case page: {len(w['issuance_from_case_page'])}",
        f"orders with no order date (not proposed): {len(w['no_order_date'])}",
        f"orders shown as proposed:         {r['proposed_orders']}",
        f"entry clocks counted from issuance (administrative): {len(w['entry_from_issuance'])} orders",
        f"entry date taken from the court filing stamp: {len(w['entry_from_filed'])} orders",
        f"orders set aside (all duties ended_early): {len(w['set_aside'])}",
        f"unresolved clocks by anchor:      {json.dumps(w['unresolved_clocks'], sort_keys=True)}",
        f"no orders.jsonl row: {len(w['no_orders_jsonl_row'])}; no case file: {len(w['no_case_file'])}; "
        f"bad anchor dates: {len(w['bad_anchor_date'])}; proposed but dated: {len(w['proposed_but_dated'])}",
        f"export statuses:         {json.dumps(r['export_statuses'], sort_keys=True)}",
        f"export records:          {r['export']['files'][0]['count']}  sha256 {r['export']['files'][0]['sha256'][:16]}...",
        f"search index:            {r.get('search_index_bytes', 0)} bytes (data/search.json)",
        f"files in build:          {r['limits']['file_count']}  (largest {r['limits']['largest_file']['bytes']} bytes: "
        f"{r['limits']['largest_file']['path']})",
    ]
    for err in r["limits"]["errors"]:
        lines.append(f"LIMIT EXCEEDED: {err}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="dist")
    ap.add_argument("--today", default=None, help="YYYY-MM-DD; defaults to the current date")
    ap.add_argument("--base-url", default="https://decretal.pages.dev")
    ap.add_argument("--root", default=str(ROOT), help="repo root holding data/")
    args = ap.parse_args(argv)
    today = date.fromisoformat(args.today) if args.today else date.today()
    try:
        r = build(Path(args.out), today, args.base_url, Path(args.root),
                  generated_at=f"{today.isoformat()}T00:00:00Z" if args.today else None)
    except BuildError as e:
        print(f"build failed: {e}", file=sys.stderr)
        return 2
    print(summary(r))
    if r["limits"]["errors"]:
        print("build failed: Cloudflare static asset limits exceeded", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
