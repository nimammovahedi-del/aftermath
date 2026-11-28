"""Write reading batches for model readers from data/sources/ftc/orders.jsonl.

    python3 -m pipeline.make_batches --date-from 2021-01-01

Rules
- Only rows whose order text is available (downloaded, text_path exists) and not
  needs_ocr.
- Status `entered` and `unknown` first, `proposed` last; within a status, newest
  timeline date first, then order_id.
- Skip orders that already have a v2-valid extracted file. The file is
  data/extracted/ftc/<order_id without the "ftc-" prefix>.json; it is v2-valid
  when extraction.guide is "v2", its source_doc_id is the row's doc_id (a file
  read from another copy does not count) and pipeline.check_extracted passes.
- A batch holds at most 10 orders or 350,000 characters of text, whichever
  comes first (an order longer than the cap goes alone).
- Output: data/batches/ftc/batch-NNNN.json. Older batch files beyond the new
  count are removed, so the folder always matches orders.jsonl.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import check_extracted
from .ftc_common import DATA_DIR, dumps, read_jsonl, src_dir, write_if_changed

MAX_ORDERS = 10
MAX_CHARS = 350_000
GUIDE = "v2"
STATUS_ORDER = {"entered": 0, "unknown": 0, "proposed": 1}


def extracted_path(order_id: str, root: str = DATA_DIR) -> str:
    name = order_id[4:] if order_id.startswith("ftc-") else order_id
    return os.path.join(root, "extracted", "ftc", name + ".json")


def is_v2_valid(path: str, doc_id: str) -> bool:
    if not os.path.exists(path):
        return False
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return False
    if (d.get("extraction") or {}).get("guide") != GUIDE or d.get("source_doc_id") != doc_id:
        return False
    try:
        ok, _ = check_extracted.check(path)
    except Exception:  # noqa: BLE001 - a malformed file is simply not valid
        return False
    return ok


def text_len(path: str) -> int | None:
    if not path or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8", errors="replace") as f:
        return len(f.read())


def reader_entry(r: dict, chars: int) -> dict:
    return {
        "order_id": r["order_id"],
        "slug": r["slug"],
        "title": r.get("title"),
        "order_label": r.get("label"),
        "order_url": r["url"],
        "order_doc_id": r["doc_id"],
        "sha256": r.get("sha256"),
        "text_path": r["text_path"],
        "text_length": chars,
        "forum_guess": r.get("forum"),
        "timeline_date": r.get("timeline_date"),
        "status": r.get("status"),
        "parties_note": r.get("parties_note"),
        "output_path": extracted_path(r["order_id"]).replace(os.sep, "/"),
    }


def select(rows: list[dict], date_from: str = "", root: str = DATA_DIR) -> tuple[list[dict], dict]:
    stats = {"rows": 0, "no_text": 0, "needs_ocr": 0, "already_v2": 0, "queued": 0}
    out = []
    for r in rows:
        if date_from and (r.get("case_last_updated") or "") < date_from:
            continue
        stats["rows"] += 1
        if r.get("needs_ocr"):
            stats["needs_ocr"] += 1
            continue
        n = text_len(r.get("text_path"))
        if not n:
            stats["no_text"] += 1
            continue
        if is_v2_valid(extracted_path(r["order_id"], root), r["doc_id"]):
            stats["already_v2"] += 1
            continue
        out.append(reader_entry(r, n))
    out.sort(key=lambda e: (STATUS_ORDER.get(e["status"], 1), _neg_date(e["timeline_date"]), e["order_id"]))
    stats["queued"] = len(out)
    return out, stats


def _neg_date(d: str | None) -> str:
    # newest first while keeping a plain string sort
    return "".join(chr(0x7f - ord(c)) for c in (d or "0000-00-00"))


def batches(entries: list[dict], max_orders: int = MAX_ORDERS, max_chars: int = MAX_CHARS) -> list[list[dict]]:
    out, cur, size = [], [], 0
    for e in entries:
        if cur and (len(cur) >= max_orders or size + e["text_length"] > max_chars):
            out.append(cur)
            cur, size = [], 0
        cur.append(e)
        size += e["text_length"]
    if cur:
        out.append(cur)
    return out


def write(groups: list[list[dict]], out_dir: str) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    names = []
    for i, g in enumerate(groups, 1):
        name = f"batch-{i:04d}"
        doc = {"batch": name, "guide": "docs/extraction-guide.md", "guide_version": GUIDE,
               "orders": g, "order_count": len(g), "text_chars": sum(e["text_length"] for e in g)}
        write_if_changed(os.path.join(out_dir, name + ".json"),
                         json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        names.append(name + ".json")
    removed = 0
    for f in os.listdir(out_dir):
        if f.startswith("batch-") and f.endswith(".json") and f not in names:
            os.remove(os.path.join(out_dir, f))
            removed += 1
    return {"batches": len(groups), "orders": sum(len(g) for g in groups),
            "text_chars": sum(e["text_length"] for g in groups for e in g), "removed_stale": removed}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--orders", default=os.path.join(src_dir(), "orders.jsonl"))
    ap.add_argument("--date-from", default="")
    ap.add_argument("--out-dir", default=os.path.join(DATA_DIR, "batches", "ftc"))
    a = ap.parse_args(argv)
    entries, stats = select(read_jsonl(a.orders), a.date_from)
    res = write(batches(entries), a.out_dir)
    print(dumps({**stats, **res}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
