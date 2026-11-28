"""Build the FTC order test set (data/testset/ftc50.json).

Three steps, run locally on committed data (no network):

  candidates  stratified pick from cases.jsonl across last_updated years and
              Administrative/Federal, favouring company cases that ended in an order
  pick        from parsed case files, choose cases with an `order` document,
              aiming at a mix of administrative (competition, consumer protection,
              merger) and federal stipulated orders
  write       write the test set from the chosen slugs and docs.jsonl, keeping only
              cases whose primary order has real extracted text
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict

from .ftc_common import read_jsonl, src_dir
from .ftc_docs import case_documents

COMPANY = re.compile(r"\b(inc|llc|l\.l\.c|corp|corporation|company|co|ltd|holdings?|group|lp|l\.p|plc|"
                     r"partners|technologies|systems|international|bank|health|pharma\w*|labs?)\b\.?", re.I)
ORDERY = re.compile(r"\border\b|settle|consent|agreed|divest|judgment|banned|will pay|required to", re.I)
LITIGATING = re.compile(r"\bsued\b|seeks? to block|to block|preliminary injunction|abandon|administrative complaint"
                        r"|challeng|trial|appeal", re.I)
SETTLED = re.compile(r"stipulated|settle|agreed to|will pay|banned|consent", re.I)
MERGER = re.compile(r"acqui|merger|divest", re.I)


def score(r: dict) -> float:
    s = 0.0
    title = r.get("title", "")
    if COMPANY.search(title):
        s += 3
    if r.get("case_status") in ("Closed", "Under Order"):
        s += 1
    summ = r.get("summary", "")
    if ORDERY.search(summ):
        s += 2
    if SETTLED.search(summ):
        s += 2
    if LITIGATING.search(summ):
        s -= 3
    if not summ:
        s -= 1
    return s


def candidates(index: list[dict], years=range(2012, 2027), per_cell=3, merger_extra=0) -> list[dict]:
    cells = defaultdict(list)
    for r in index:
        y = (r.get("last_updated") or "")[:4]
        t = r.get("type_of_action")
        if y.isdigit() and int(y) in years and t in ("Administrative", "Federal"):
            cells[(int(y), t)].append(r)
    picked = {}
    for key in sorted(cells):
        rows = sorted(cells[key], key=lambda r: (-score(r), r["slug"]))
        for r in rows[:per_cell]:
            picked[r["slug"]] = r
    # extra administrative merger cases (divestiture orders)
    mergers = [r for r in index if r.get("type_of_action") == "Administrative"
               and MERGER.search(r.get("summary", "")) and r["slug"] not in picked
               and (r.get("last_updated") or "")[:4].isdigit() and int(r["last_updated"][:4]) in years]
    mergers.sort(key=lambda r: (-score(r), r["last_updated"], r["slug"]))
    step = max(1, len(mergers) // max(1, merger_extra))
    for r in mergers[::step][:merger_extra]:
        picked[r["slug"]] = r
    return sorted(picked.values(), key=lambda r: r["slug"])


def load_case(slug: str) -> dict | None:
    p = os.path.join(src_dir(), "cases", f"{slug}.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


MAIN_LABEL = ("stipulated", "final", "decision", "modified decision", "consent decree", "order for permanent",
              "corrected final", "amended final", "default judgment")


def is_main_order(d: dict) -> bool:
    return d["label"].lower().startswith(MAIN_LABEL)


def primary_order(docs: list[dict]) -> dict | None:
    """The operative order: latest dated `order`, preferring final/stipulated labels."""
    orders = [d for d in docs if d["kind"] == "order"]
    if not orders:
        return None

    def rank(d):
        return (is_main_order(d), d.get("timeline_date") or "", -len(d["label"]))
    return max(orders, key=rank)


def classify_case(case: dict) -> dict:
    tags = case.get("tags", [])
    t = (case.get("type_of_action") or "")
    et = " ".join(case.get("enforcement_types", []))
    return {
        "type": "administrative" if t == "Administrative" else "federal" if t == "Federal" else t.lower(),
        "mission": "competition" if "Competition" in tags else "consumer_protection" if "Consumer Protection" in tags else None,
        "merger": "Merger" in tags,
        "enforcement_types": case.get("enforcement_types", []),
        "consent": "Consent" in et,
    }


def pick(slugs: list[str], n=50, n_admin=30, want_mergers=7) -> list[str]:
    admin, fed = [], []
    for s in slugs:
        c = load_case(s)
        if not c:
            continue
        po = primary_order(case_documents(c))
        if not po:
            continue
        info = classify_case(c)
        (admin if info["type"] == "administrative" else fed).append((s, info, po))
    # administrative: a few mergers, the rest alternating consumer protection / competition
    mergers = [x for x in admin if x[1]["merger"]]
    nonmerger = [x for x in admin if not x[1]["merger"]]
    comp = [x for x in nonmerger if x[1]["mission"] == "competition"]
    cons = [x for x in nonmerger if x[1]["mission"] != "competition"]
    chosen_admin = mergers[:want_mergers]
    spare_mergers = mergers[want_mergers:]
    while len(chosen_admin) < n_admin and (comp or cons):
        for pool in (cons, comp):
            if pool and len(chosen_admin) < n_admin:
                chosen_admin.append(pool.pop(0))
    while len(chosen_admin) < n_admin and spare_mergers:
        chosen_admin.append(spare_mergers.pop(0))
    chosen_fed = fed[: n - len(chosen_admin)]
    if len(chosen_admin) + len(chosen_fed) < n:  # top up from whatever is left
        left = [x for x in admin if x not in chosen_admin]
        chosen_admin += left[: n - len(chosen_admin) - len(chosen_fed)]
    return sorted(x[0] for x in chosen_admin + chosen_fed)


def write(slugs: list[str], out: str) -> dict:
    docs = {d["doc_id"]: d for d in read_jsonl(os.path.join(src_dir(), "docs.jsonl"))}
    entries, rejected = [], []
    for s in slugs:
        c = load_case(s)
        cd = case_documents(c) if c else []
        # best order with real text
        orders = [d for d in cd if d["kind"] == "order"]
        good = [d for d in orders if docs.get(d["doc_id"], {}).get("status") == "ok"
                and not docs[d["doc_id"]].get("needs_ocr") and docs[d["doc_id"]].get("text_path")]
        po = primary_order(good)
        if po is not None and not is_main_order(po) and any(is_main_order(d) for d in orders):
            po = None  # the operative order has no text; a supplement alone is not enough
        if po is None:
            rejected.append({"slug": s, "reason": "no order with extractable text",
                             "orders": [(d["label"], docs.get(d["doc_id"], {}).get("status"),
                                         docs.get(d["doc_id"], {}).get("needs_ocr")) for d in orders]})
            continue
        rec = docs[po["doc_id"]]
        info = classify_case(c)
        entries.append({
            "slug": s, "title": c["title"], "long_title": c.get("long_title"),
            "type": info["type"], "mission": info["mission"], "merger": info["merger"],
            "enforcement_types": info["enforcement_types"],
            "matter_numbers": c.get("matter_numbers", []), "docket_numbers": c.get("docket_numbers", []),
            "civil_action_numbers": c.get("civil_action_numbers", []),
            "order_doc_id": po["doc_id"], "order_label": po["label"], "order_url": po["url"],
            "order_date": po.get("timeline_date"), "text_path": rec["text_path"],
            "pages": rec.get("pages"), "sha256": rec.get("sha256"),
        })
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"description": "FTC order test set: one primary order per case with extracted text",
                   "count": len(entries), "cases": entries}, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    return {"written": len(entries), "rejected": rejected}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("step", choices=["candidates", "pick", "write"])
    ap.add_argument("--slugs-file")
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--out", default=os.path.join("data", "testset", "ftc50.json"))
    a = ap.parse_args(argv)
    slugs = []
    if a.slugs_file:
        with open(a.slugs_file, encoding="utf-8") as f:
            slugs = [x.strip() for x in f if x.strip()]
    if a.step == "candidates":
        for r in candidates(read_jsonl(os.path.join(src_dir(), "cases.jsonl"))):
            print(r["slug"])
    elif a.step == "pick":
        for s in pick(slugs, a.n):
            print(s)
    else:
        print(json.dumps(write(slugs, a.out), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
