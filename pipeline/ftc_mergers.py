"""Catalogue FTC merger consent orders already collected: data/sources/ftc/merger_orders.jsonl.

    python3 -m pipeline.ftc_mergers

No network. Inputs: parsed case files (data/sources/ftc/cases/*.json), orders.jsonl,
docs.jsonl and the listing index cases.jsonl.

One row per parsed case tagged `Merger` on its FTC case page. Each row lists
- `orders`: the operative order rows from orders.jsonl (order_id, status, label,
  dates, text path). `has_order` is false for merger cases with no order on the
  page (litigated, abandoned, or a complaint only).
- `interim_orders`: every timeline document that classifies as an interim
  order (Order to Maintain Assets, Hold Separate), with download status.
- `after_order`: timeline documents that are evidence of what happened after
  the order, each with a `kind` from AFTER_RULES (first rule that matches the
  label wins, after labels of litigation housekeeping (motions, subpoenas, in
  camera, continuances, ...) are dropped): order_on_petition, approval_letter,
  application, trustee_or_extension, monitor_agreement, reopen_petition,
  divestiture_list.

`uncollected_estimate` in the summary counts listing rows whose case page is not
parsed yet and that look like merger matters. The listing carries no tags, so the
rule is transparent but approximate: the title or summary says acquisition /
merger / divestiture / joint venture, and, when the row has a matter number, it is
a Bureau of Competition number (third digit 1, as in "211 0187"; a competition
row with an empty summary also counts). Checked against the 612 parsed
cases, the text rule alone finds 86 of 97 tagged merger cases and 16 untagged ones.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter

from .ftc_common import DATA_DIR, dumps, jsonl_text, read_jsonl, src_dir, write_if_changed
from .ftc_docs import case_documents

_I = re.I
# litigation housekeeping that shares words with the evidence kinds
PROCEDURAL = re.compile(r"\bmotion\b|subpoena|in camera|continuance|scheduling|briefing|amic|intervene"
                        r"|oral argument|certiorari|restraining|preliminary injunction|\bstay\b|official notice", _I)
AFTER_RULES = [
    ("order_on_petition", re.compile(r"\border\b.*\b(granting|denying)\b.*\bpetition\b.*\b(reopen|modify|set aside)", _I)),
    ("approval_letter", re.compile(r"\bletters?\b.*\b(approv\w*|granting)\b"
                                   r"|\border approving\b.*\b(divest|application|petition|sale|acqui|appointment|monitor)", _I)),
    ("application", re.compile(r"^(respondents?['’]?s? )?(application|petition|request)\b.*\b(approv\w*)\b", _I)),
    ("trustee_or_extension", re.compile(r"divestiture trustee|\bextension of (the )?(time\b.*\bdivest|divestiture period)", _I)),
    ("monitor_agreement", re.compile(r"\bmonitor (agreement|continuation|letter)\b|\binterim monitor\b", _I)),
    ("reopen_petition", re.compile(r"\bpetition\b.*\breopen\b", _I)),
    ("divestiture_list", re.compile(r"\blist of (divested )?assets\b|\bdivested assets\b", _I)),
]
MERGERISH = re.compile(r"\b(acqui\w*|merg(?:er|e|ed|ing)\w*|divest\w*|joint venture)\b", _I)


def after_kind(label: str) -> str | None:
    if PROCEDURAL.search(label or ""):
        return None
    for kind, rx in AFTER_RULES:
        if rx.search(label or ""):
            return kind
    return None


def is_competition_matter(matter_numbers: list[str]) -> bool | None:
    """True for a Bureau of Competition matter number (third digit 1); None when there is none."""
    for m in matter_numbers or []:
        d = re.sub(r"\D", "", m)
        if len(d) >= 7:
            return d[2] == "1"
    return None


def looks_merger(index_row: dict) -> bool:
    text = (index_row.get("title") or "") + " " + (index_row.get("summary") or "")
    says = bool(MERGERISH.search(text))
    comp = is_competition_matter(index_row.get("matter_numbers"))
    if comp is None:
        return says
    return comp and (says or not (index_row.get("summary") or "").strip())


def case_row(case: dict, orders: list[dict], docs_by_id: dict) -> dict:
    docs = case_documents(case)
    interim, after = [], []
    for d in docs:
        dl = docs_by_id.get(d["doc_id"]) or {}
        base = {"doc_id": d["doc_id"], "label": d["label"], "date": d["timeline_date"], "url": d["url"]}
        if d["kind"] == "interim_order":
            interim.append({**base, "download_status": dl.get("status"), "text_path": dl.get("text_path")})
            continue
        k = after_kind(d["label"])
        if k:
            after.append({**base, "kind": k})
    key = lambda x: (x["date"] or "", x["doc_id"])  # noqa: E731
    return {
        "slug": case["slug"],
        "title": case.get("title"),
        "case_url": case.get("url"),
        "type_of_action": case.get("type_of_action"),
        "case_status": case.get("case_status"),
        "matter_numbers": case.get("matter_numbers", []),
        "docket_numbers": case.get("docket_numbers", []),
        "civil_action_numbers": case.get("civil_action_numbers", []),
        "enforcement_types": case.get("enforcement_types", []),
        "tags": case.get("tags", []),
        "last_updated": case.get("last_updated"),
        "summary": case.get("summary"),
        "has_order": bool(orders),
        "orders": [{"order_id": o["order_id"], "status": o.get("status"), "label": o.get("label"),
                    "doc_id": o.get("doc_id"), "url": o.get("url"), "timeline_date": o.get("timeline_date"),
                    "forum": o.get("forum"), "text_path": o.get("text_path"), "needs_ocr": o.get("needs_ocr"),
                    "modified_by": [m.get("doc_id") for m in o.get("modified_by", [])]}
                   for o in sorted(orders, key=lambda o: o["order_id"])],
        "interim_orders": sorted(interim, key=key),
        "after_order": sorted(after, key=key),
    }


def build(cases: list[dict], orders: list[dict], docs: list[dict], index: list[dict]) -> tuple[list[dict], dict]:
    by_slug: dict[str, list[dict]] = {}
    for o in orders:
        by_slug.setdefault(o["slug"], []).append(o)
    docs_by_id = {d["doc_id"]: d for d in docs}
    rows = [case_row(c, by_slug.get(c["slug"], []), docs_by_id) for c in cases if "Merger" in (c.get("tags") or [])]
    rows.sort(key=lambda r: r["slug"])
    parsed = {c["slug"] for c in cases}
    unc = [r for r in index if r["slug"] not in parsed and looks_merger(r)]
    by_decade = Counter(((r.get("last_updated") or "????")[:3] + "0s") for r in unc)
    after_kinds = Counter(a["kind"] for r in rows for a in r["after_order"])
    summary = {
        "merger_cases_parsed": len(rows),
        "with_order": sum(r["has_order"] for r in rows),
        "order_rows": sum(len(r["orders"]) for r in rows),
        "orders_by_status": dict(Counter(o["status"] for r in rows for o in r["orders"])),
        "with_interim_order": sum(bool(r["interim_orders"]) for r in rows),
        "with_after_order_docs": sum(bool(r["after_order"]) for r in rows),
        "after_order_kinds": dict(sorted(after_kinds.items())),
        "by_last_updated_year": dict(sorted(Counter((r["last_updated"] or "")[:4] for r in rows).items())),
        "uncollected_estimate": len(unc),
        "uncollected_by_decade": dict(sorted(by_decade.items())),
    }
    return rows, summary


def load_cases(cdir: str) -> list[dict]:
    out = []
    for f in sorted(os.listdir(cdir)):
        if f.endswith(".json"):
            with open(os.path.join(cdir, f), encoding="utf-8") as fh:
                out.append(json.load(fh))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", default=src_dir())
    a = ap.parse_args(argv)
    rows, summary = build(load_cases(os.path.join(a.src, "cases")),
                          read_jsonl(os.path.join(a.src, "orders.jsonl")),
                          read_jsonl(os.path.join(a.src, "docs.jsonl")),
                          read_jsonl(os.path.join(a.src, "cases.jsonl")))
    write_if_changed(os.path.join(a.src, "merger_orders.jsonl"), jsonl_text(rows))
    write_if_changed(os.path.join(a.src, "merger_orders_summary.json"),
                     json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
