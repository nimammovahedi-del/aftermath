"""Crawl the FTC "Cases and Proceedings" listing to data/sources/ftc/cases.jsonl.

robots.txt on www.ftc.gov disallows any URL with `items_per_page=`, so the crawl
uses the default page size (`?page=N`, 20 rows) and follows the pager's
rel="next" link until it disappears. The listing also carries commissioner
statements; only `node--type-case` rows are kept.

A full crawl is ~310 requests at 5 s each, so it is resumable: when the time
budget runs out, rows so far and the next page are saved to
data/sources/ftc/index_state.json and the next run continues from there.
cases.jsonl is only replaced when a crawl reaches the last page.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

from .fetch import Fetcher, utcnow_iso
from .ftc_common import (BASE, absolute, clean, dumps, field, field_items, iso_date,
                         jsonl_text, paragraphs_text, slug_from_url, soup, src_dir,
                         write_if_changed)

LIST_URL = BASE + "/legal-library/browse/cases-proceedings"


def page_url(n: int) -> str:
    return LIST_URL if n == 0 else f"{LIST_URL}?page={n}"


def parse_listing(html: str | bytes) -> dict:
    """Return {rows, has_next, total, skipped} for one listing page."""
    s = soup(html)
    rows, skipped = [], 0
    for art in s.find_all("article", class_="node--view-mode-search-result"):
        classes = art.get("class", [])
        if "node--type-case" not in classes:
            skipped += 1
            continue
        a = art.select_one("h3.node-title a") or art.find("a")
        href = art.get("about") or (a.get("href") if a else "")
        url = absolute(href)
        date_f = field(art, "field-date")
        status = field_items(art, "field-case-status")
        types = field_items(art, "field-case-action-type")
        rows.append({
            "slug": slug_from_url(url),
            "url": url,
            "title": clean(a.get_text(" ")) if a else "",
            "type_of_action": "; ".join(types) or None,
            "last_updated": iso_date(date_f.find("time")) if date_f else None,
            "matter_numbers": field_items(art, "field-matter-number"),
            "docket_numbers": field_items(art, "field-docket-number"),
            "case_status": status[0] if status else None,
            "summary": paragraphs_text(field(art, "body")),
        })
    has_next = s.find("a", attrs={"rel": "next"}) is not None
    total = None
    summ = s.find(class_="view-summary")
    if summ:
        m = re.search(r"of\s+([\d,]+)", summ.get_text())
        if m:
            total = int(m.group(1).replace(",", ""))
    return {"rows": rows, "has_next": has_next, "total": total, "skipped": skipped}


def merge_rows(rows: list[dict]) -> list[dict]:
    """Deduplicate by slug (first seen wins: the listing is newest first) and sort."""
    by = {}
    for r in rows:
        by.setdefault(r["slug"], r)
    return [by[k] for k in sorted(by)]


def crawl(fetcher: Fetcher, out_dir: str, deadline: float, max_pages: int = 1000,
          restart: bool = False, log=print) -> dict:
    state_p = os.path.join(out_dir, "index_state.json")
    state = None
    if os.path.exists(state_p) and not restart:
        with open(state_p, encoding="utf-8") as f:
            state = json.load(f)
        log(f"resuming crawl started {state['started_at']} at page {state['next_page']}")
    if state is None:
        state = {"started_at": utcnow_iso(), "next_page": 0, "rows": [], "skipped": 0,
                 "total_listed": None, "pages": 0}
    done = False
    n = state["next_page"]
    while n < max_pages:
        if time.time() > deadline:
            log(f"time budget reached before page {n}; saving state")
            break
        r = fetcher.get(page_url(n), use_cache=False)
        if r.status != 200:
            raise RuntimeError(f"listing page {n}: HTTP {r.status}")
        p = parse_listing(r.body)
        state["rows"].extend(p["rows"])
        state["skipped"] += p["skipped"]
        state["pages"] += 1
        if p["total"] is not None:
            state["total_listed"] = p["total"]
        log(f"page {n}: {len(p['rows'])} cases, {p['skipped']} other, next={p['has_next']}")
        n += 1
        state["next_page"] = n
        if not p["has_next"]:
            done = True
            break
        if not p["rows"] and not p["skipped"]:
            raise RuntimeError(f"listing page {n - 1} had no rows but a next link")
    os.makedirs(out_dir, exist_ok=True)
    if done:
        rows = merge_rows(state["rows"])
        changed = write_if_changed(os.path.join(out_dir, "cases.jsonl"), jsonl_text(rows))
        meta = {"source": LIST_URL, "pages": n, "cases": len(rows),
                "other_rows_skipped": state["skipped"], "total_listed": state["total_listed"],
                "crawl_started_at": state["started_at"]}
        if changed:
            meta["crawl_finished_at"] = utcnow_iso()
        else:  # keep the old file untouched when the data did not change
            old_p = os.path.join(out_dir, "index_meta.json")
            if os.path.exists(old_p):
                with open(old_p, encoding="utf-8") as f:
                    old = json.load(f)
                meta["crawl_started_at"] = old.get("crawl_started_at", meta["crawl_started_at"])
                meta["crawl_finished_at"] = old.get("crawl_finished_at")
        write_if_changed(os.path.join(out_dir, "index_meta.json"),
                         json.dumps(meta, indent=2, sort_keys=True) + "\n")
        if os.path.exists(state_p):
            os.remove(state_p)
        log(f"crawl complete: {len(rows)} cases from {n} pages (changed={changed})")
        return {"complete": True, "cases": len(rows), "pages": n}
    with open(state_p, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, sort_keys=True)
    return {"complete": False, "next_page": n, "rows_so_far": len(state["rows"])}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--minutes", type=float, default=40)
    ap.add_argument("--max-pages", type=int, default=1000)
    ap.add_argument("--restart", action="store_true")
    a = ap.parse_args(argv)
    res = crawl(Fetcher(), src_dir(), time.time() + a.minutes * 60, a.max_pages, a.restart)
    print(dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
