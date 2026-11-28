"""Parse FTC case pages to data/sources/ftc/cases/<slug>.json.

Each file holds the case header (long title, matter/file, docket and civil
action numbers, enforcement type, court, status, tags, summary) and the Case
Timeline: dated entries, each with documents {label, url, size} and press
releases {title, url}. The file is rewritten only when the parsed content
changes, so re-runs give small diffs.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from urllib.parse import urljoin

from .fetch import Fetcher, utcnow_iso
from .ftc_common import (absolute, clean, dumps, field, field_items, iso_date,
                         paragraphs_text, read_jsonl, slug_from_url, soup, src_dir,
                         write_if_changed)

MAX_TIMELINE_PAGES = 20


def _documents(item) -> list[dict]:
    docs = []
    for a in item.select(".field--name-field-media-document a[href]"):
        size_tag = a.find_next_sibling(class_="file-size")
        size = clean(size_tag.get_text()).strip("()") if size_tag else None
        docs.append({"label": clean(a.get_text(" ")) or clean(a.get("title")),
                     "url": absolute(a["href"]), "size": size or None})
    # "field-link-files": plain links to documents (e.g. Federal Register notices)
    for a in item.select(".field--name-field-link-files a[href]"):
        docs.append({"label": clean(a.get_text(" ")), "url": absolute(a["href"]), "size": None,
                     "link": True})
    return docs


def _press(item) -> list[dict]:
    out = []
    for a in item.select(".field--name-field-press-releases a[href]"):
        out.append({"title": clean(a.get_text(" ")), "url": absolute(a["href"])})
    return out


def parse_timeline_items(s) -> list[dict]:
    items = []
    for art in s.find_all("article", class_="node--type-case-timeline-item"):
        date_f = field(art, "field-date")
        entry = {
            "date": iso_date(date_f.find("time")) if date_f else None,
            "documents": _documents(art),
            "press_releases": _press(art),
        }
        # any free text on the entry (title/body) that is not a document or press link
        notes = []
        for name in ("field-title", "body", "field-body", "field-description"):
            f = field(art, name)
            if f is not None:
                t = paragraphs_text(f)
                if t:
                    notes.append(t)
        if notes:
            entry["note"] = "\n\n".join(notes)
        items.append(entry)
    return items


def timeline_next_href(s) -> str | None:
    block = s.find(class_="view-case-timeline-node")
    if block is None:
        return None
    a = block.find("a", attrs={"rel": "next"})
    return a.get("href") if a else None


def parse_case(html: str | bytes, url: str) -> dict:
    s = soup(html)
    art = s.find("article", class_="node--type-case")
    if art is None:
        raise ValueError(f"{url}: no case article on page")
    h1 = s.find("h1")
    date_f = field(art, "field-date")
    tags = [clean(a.get_text(" ")) for a in art.select(".field--name-field-tags-view li a")]
    status = field_items(art, "field-case-status")
    long_title = field_items(art, "field-long-title")
    case = {
        "slug": slug_from_url(url),
        "url": url,
        "title": clean(h1.get_text(" ")) if h1 else "",
        "long_title": long_title[0] if long_title else None,
        "last_updated": iso_date(date_f.find("time")) if date_f else None,
        "case_status": status[0] if status else None,
        "matter_numbers": field_items(art, "field-matter-number"),
        "docket_numbers": field_items(art, "field-docket-number"),
        "civil_action_numbers": field_items(art, "field-civil-action-number"),
        "enforcement_types": field_items(art, "field-enforcement-type"),
        "federal_courts": field_items(art, "field-federal-court"),
        "type_of_action": "; ".join(field_items(art, "field-case-action-type")) or None,
        "tags": tags,
        "summary": paragraphs_text(field(art, "body")),
        "timeline": parse_timeline_items(s),
    }
    nxt = timeline_next_href(s)
    if nxt:
        case["timeline_next"] = urljoin(url, nxt)
    return case


def fetch_case(fetcher: Fetcher, url: str, log=print) -> dict:
    r = fetcher.get(url, use_cache=False)
    if r.status != 200:
        raise RuntimeError(f"HTTP {r.status}")
    case = parse_case(r.body, url)
    pages = 1
    while case.get("timeline_next") and pages < MAX_TIMELINE_PAGES:
        nurl = case.pop("timeline_next")
        log(f"  timeline page {pages + 1}: {nurl}")
        r2 = fetcher.get(nurl, use_cache=False)
        if r2.status != 200:
            case["timeline_incomplete"] = True
            break
        s2 = soup(r2.body)
        case["timeline"].extend(parse_timeline_items(s2))
        nxt = timeline_next_href(s2)
        if nxt:
            case["timeline_next"] = urljoin(nurl, nxt)
        pages += 1
    if case.pop("timeline_next", None):
        case["timeline_incomplete"] = True
    return case


def save_case(case: dict, out_dir: str) -> bool:
    """Write the case JSON. captured_at only moves when the content changed."""
    path = os.path.join(out_dir, f"{case['slug']}.json")
    old = None
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
    if old is not None:
        comparable = {k: v for k, v in old.items() if k != "captured_at"}
        if comparable == case:
            return False
    case = dict(case, captured_at=utcnow_iso())
    return write_if_changed(path, json.dumps(case, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


def select_cases(index: list[dict], slugs=None, filt=None, limit=None) -> list[dict]:
    rows = index
    if slugs:
        want = list(dict.fromkeys(slugs))
        by = {r["slug"]: r for r in index}
        missing = [s for s in want if s not in by]
        if missing:
            print(f"warning: {len(missing)} slugs not in index: {missing[:10]}")
        rows = [by[s] for s in want if s in by]
    if filt:
        def ok(r):
            y = int((r.get("last_updated") or "0000")[:4])
            if "date_from" in filt and (r.get("last_updated") or "") < filt["date_from"]:
                return False
            if "year_from" in filt and y < filt["year_from"]:
                return False
            if "year_to" in filt and y > filt["year_to"]:
                return False
            if "type_of_action" in filt and r.get("type_of_action") != filt["type_of_action"]:
                return False
            return True
        rows = [r for r in rows if ok(r)]
    if limit:
        rows = rows[:limit]
    return rows


def is_current(row: dict, out_dir: str) -> bool:
    """True when a complete case file exists whose last_updated matches the index row.

    Lets a long cases run resume: the next run skips what an earlier run already
    parsed, and re-fetches a case only when the FTC has updated it since.
    """
    path = os.path.join(out_dir, f"{row['slug']}.json")
    if not os.path.exists(path):
        return False
    with open(path, encoding="utf-8") as f:
        old = json.load(f)
    if old.get("timeline_incomplete"):
        return False
    return bool(row.get("last_updated")) and old.get("last_updated") == row.get("last_updated")


def run(fetcher: Fetcher, rows: list[dict], out_dir: str, deadline: float, log=print,
        skip_current: bool = False) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    stats = {"parsed": 0, "changed": 0, "failed": [], "not_reached": 0, "skipped_current": 0}
    for i, row in enumerate(rows):
        if skip_current and is_current(row, out_dir):
            stats["skipped_current"] += 1
            continue
        if time.time() > deadline:
            stats["not_reached"] = sum(1 for r in rows[i:] if not (skip_current and is_current(r, out_dir)))
            log(f"time budget reached; {stats['not_reached']} cases left")
            break
        try:
            case = fetch_case(fetcher, row["url"], log)
        except Exception as e:  # keep going; record the failure
            log(f"FAIL {row['slug']}: {e}")
            stats["failed"].append({"slug": row["slug"], "error": str(e)[:200]})
            continue
        case["slug"] = row["slug"]
        if not case.get("type_of_action"):
            case["type_of_action"] = row.get("type_of_action")
        changed = save_case(case, out_dir)
        stats["parsed"] += 1
        stats["changed"] += changed
        ndocs = sum(len(t["documents"]) for t in case["timeline"])
        log(f"{row['slug']}: {len(case['timeline'])} entries, {ndocs} documents, changed={changed}")
    return stats


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--slugs", default="", help="comma separated")
    ap.add_argument("--slugs-file", default="")
    ap.add_argument("--filter", default="", help='JSON, e.g. {"year_from":2015,"type_of_action":"Federal"}')
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--minutes", type=float, default=40)
    ap.add_argument("--skip-current", action="store_true",
                    help="skip cases whose saved file already matches the index last_updated (resume)")
    a = ap.parse_args(argv)
    slugs = [x for x in a.slugs.split(",") if x]
    if a.slugs_file:
        with open(a.slugs_file, encoding="utf-8") as f:
            slugs += [x.strip() for x in f if x.strip()]
    index = read_jsonl(os.path.join(src_dir(), "cases.jsonl"))
    rows = select_cases(index, slugs, json.loads(a.filter) if a.filter else None, a.limit or None)
    stats = run(Fetcher(), rows, os.path.join(src_dir(), "cases"), time.time() + a.minutes * 60,
                skip_current=a.skip_current)
    print(dumps(stats))
    return 1 if stats["failed"] and not stats["parsed"] else 0


if __name__ == "__main__":
    sys.exit(main())
