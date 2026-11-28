"""Corporate Prosecution Registry (corporate-prosecution-registry.com): DPA and NPA index.

    python3 -m pipeline.cpr --minutes 30 --texts 30

The Registry (Garrett and Ashley; Duke Law and UVA) publishes bulk files at
/media/corp-crime.json and /media/corp-crime.csv, and its browse table loads
/media/table-data.json, which adds SLUG (detail page /detail/<SLUG>) and AGMT_URL
(agreement file /media/agreement/<AGMT_URL>).

Reuse. The About page licenses the database under Creative Commons
Attribution-NonCommercial 4.0 and says the primary documents are U.S. government
works (17 U.S.C. 105). The stage records that text with its hash in
data/sources/cpr/licence.json on every run. While the licence is NonCommercial
(or the licence text cannot be found), the stage runs in `links_only` mode: it
writes an index of links, not the Registry's coded fields. Each row of
data/sources/cpr/agreements.jsonl then holds only what is needed to find the
agreement (company as written, date, DPA/NPA, the Registry detail URL, the
agreement URL) plus source, licence and retrieval date. Counts are in
data/sources/cpr/summary.json; the bulk files themselves are not committed.

Agreement texts. The agreements are government works, so the stage downloads the
--texts most recent rows that link an agreement file, extracts the text with
pypdf (same rules as the FTC docs stage; thin text layers get needs_ocr) to
data/text/cpr/<slug>.txt and records hash, pages and size in
data/sources/cpr/agreement_docs.jsonl. PDFs are not committed.

DOJ cross-check. A few title-filtered queries to the justice.gov press release
JSON API (`parameters[title]=...`, the HTML site is not used) are saved to
data/sources/cpr/doj_press_crosscheck.json with a match of recent Registry rows
against the titles.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import quote, urlencode

from bs4 import BeautifulSoup

from .fetch import Fetcher, FetchError, Robots
from .ftc_common import DATA_DIR, dumps, jsonl_text, read_jsonl, write_if_changed
from .ftc_docs import extract_pdf_text, needs_ocr, page_text

BASE = "https://corporate-prosecution-registry.com"
ABOUT = BASE + "/about/"
TABLE = BASE + "/media/table-data.json"
BULK = BASE + "/media/corp-crime.json"
DOJ_API = "https://www.justice.gov/api/v1/press_releases.json"
DOJ_QUERIES = ("deferred prosecution agreement", "non-prosecution agreement", "breach", "monitor")
SOURCE = "Corporate Prosecution Registry (Brandon L. Garrett and Jon Ashley, Duke University and Univ. of Virginia)"
SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ ()'&,+-]{0,200}$")


def src_dir() -> str:
    return os.path.join(DATA_DIR, "sources", "cpr")


def text_dir() -> str:
    return os.path.join(DATA_DIR, "text", "cpr")


# licence ---------------------------------------------------------------------
def licence_text(about_html: bytes | str) -> dict:
    """The paragraph of the About page that states the licence, and what it says."""
    s = BeautifulSoup(about_html, "html.parser")
    for t in s(["script", "style"]):
        t.decompose()
    text = re.sub(r"\s+", " ", s.get_text(" "))
    m = re.search(r"We want to encourage the broadest possible use.*?please contact us\.", text, re.I)
    para = m.group(0) if m else None
    links = [a["href"] for a in s.find_all("a", href=True) if "creativecommons.org" in a["href"]]
    nc = bool(para and re.search(r"non-?commercial", para, re.I)) or any("by-nc" in u for u in links)
    return {"paragraph": para, "licence_links": sorted(set(links)), "noncommercial": nc,
            "mode": "links_only" if (nc or not para) else "full"}


# rows ------------------------------------------------------------------------
def disposition(v: str | None) -> str | None:
    v = (v or "").strip().upper()
    return {"DP": "DPA", "DPA": "DPA", "NP": "NPA", "NPA": "NPA"}.get(v)


def table_rows(data) -> list[dict]:
    if isinstance(data, dict):
        data = data.get("data") or []
    return [r for r in data if isinstance(r, dict)]


def agreement_url(name: str | None) -> str | None:
    name = (name or "").strip()
    if not name or ".." in name or "/" in name or "\\" in name or ":" in name or not SAFE.match(name):
        return None
    return f"{BASE}/media/agreement/{quote(name)}"


def detail_url(slug: str | None) -> str | None:
    slug = (slug or "").strip()
    if not slug or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,200}$", slug):
        return None
    return f"{BASE}/detail/{slug}"


def link_row(r: dict, retrieved_at: str, licence: str) -> dict | None:
    kind = disposition(r.get("DISPOSITION_TYPE"))
    if not kind:
        return None
    d = (r.get("DATE") or "").strip()[:10] or None
    return {"company_as_written": (r.get("COMPANY") or "").strip() or None, "disposition_type": kind,
            "date": d if d and re.match(r"^\d{4}-\d{2}-\d{2}$", d) else None,
            "registry_slug": (r.get("SLUG") or "").strip() or None,
            "registry_url": detail_url(r.get("SLUG")), "agreement_url": agreement_url(r.get("AGMT_URL")),
            "source": SOURCE, "source_url": TABLE, "licence": licence, "retrieved_at": retrieved_at}


def build_index(table: list[dict], retrieved_at: str, licence: str) -> list[dict]:
    out = [x for x in (link_row(r, retrieved_at, licence) for r in table) if x]
    out.sort(key=lambda x: (x["date"] or "", x["registry_slug"] or "", x["company_as_written"] or ""))
    return out


def summarise(rows: list[dict], bulk_fields: list[str], bulk_count: int | None, table_count: int) -> dict:
    by_year: dict[str, Counter] = {}
    for r in rows:
        by_year.setdefault((r["date"] or "????")[:4], Counter())[r["disposition_type"]] += 1
    return {"table_rows_all_dispositions": table_count, "bulk_rows_all_dispositions": bulk_count,
            "bulk_fields": bulk_fields, "dpa_npa_rows": len(rows),
            "by_type": dict(Counter(r["disposition_type"] for r in rows)),
            "with_agreement_link": sum(1 for r in rows if r["agreement_url"]),
            "with_agreement_link_by_type": dict(Counter(r["disposition_type"] for r in rows if r["agreement_url"])),
            "by_year": {y: dict(c) for y, c in sorted(by_year.items())}}


# agreement texts -------------------------------------------------------------
def safe_name(slug: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", (slug or "").lower()).strip("-")[:120] or "doc"


def fetch_agreement(fetcher: Fetcher, row: dict) -> dict:
    rec = {"registry_slug": row["registry_slug"], "company_as_written": row["company_as_written"],
           "date": row["date"], "disposition_type": row["disposition_type"], "url": row["agreement_url"]}
    try:
        r = fetcher.get(row["agreement_url"])
    except FetchError as e:
        return {**rec, "status": "fetch_failed", "error": str(e)[:200]}
    rec["captured_at"] = r.fetched_at
    if r.status != 200:
        return {**rec, "status": f"http_{r.status}"}
    data = r.body
    rec.update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data),
               content_type=(r.header("Content-Type") or "").split(";")[0].strip() or None)
    if not data.startswith(b"%PDF"):
        return {**rec, "status": "not_pdf"}
    pages, err = extract_pdf_text(data)
    if err:
        return {**rec, "status": "extract_failed", "error": err, "needs_ocr": True}
    text = page_text(pages)
    rec.update(status="ok", pages=len(pages), text_chars=len(re.sub(r"\s", "", text)), needs_ocr=needs_ocr(pages))
    if rec["text_chars"]:
        tp = os.path.join(text_dir(), safe_name(row["registry_slug"] or row["company_as_written"]) + ".txt")
        write_if_changed(tp, text)
        rec["text_path"] = tp.replace(os.sep, "/")
    return rec


def most_recent_with_pdf(rows: list[dict], n: int) -> list[dict]:
    have = [r for r in rows if r["agreement_url"] and r["date"] and r["registry_slug"]]
    return sorted(have, key=lambda r: (r["date"], r["registry_slug"]), reverse=True)[:n]


# DOJ cross-check -------------------------------------------------------------
def doj_url(title: str, page: int = 0, pagesize: int = 100) -> str:
    return DOJ_API + "?" + urlencode({"pagesize": pagesize, "page": page, "parameters[title]": title})


def press_item(r: dict) -> dict:
    ts = r.get("date")
    try:
        d = datetime.fromtimestamp(int(ts), timezone.utc).date().isoformat()
    except (TypeError, ValueError):
        d = None
    comps = [c.get("name") if isinstance(c, dict) else c for c in (r.get("component") or [])]
    return {"date": d, "title": re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", r.get("title") or "")).strip(), "url": r.get("url"),
            "components": [c for c in comps if c]}


STOP = {"the", "inc", "llc", "ltd", "corp", "corporation", "company", "co", "group", "holdings", "and", "of", "s", "a",
        "plc", "ag", "sa", "nv", "bank", "international", "us", "usa", "na", "llp", "lp"}


def name_tokens(name: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", (name or "").lower()) if t not in STOP and len(t) > 2]


def crosscheck(rows: list[dict], press: list[dict], since: str) -> dict:
    """For Registry rows on or after `since`, is the company's first distinctive word in a press title?"""
    recent = [r for r in rows if (r["date"] or "") >= since]
    hits, misses = [], []
    for r in recent:
        toks = name_tokens(r["company_as_written"])
        m = next((p for p in press if toks and re.search(r"\b" + re.escape(toks[0]) + r"\b", p["title"], re.I)), None)
        (hits if m else misses).append({"company": r["company_as_written"], "date": r["date"],
                                        "type": r["disposition_type"], "press": m and m["url"]})
    return {"since": since, "registry_rows": len(recent), "found_in_titles": len(hits), "hits": hits,
            "not_found": misses}


def doj_queries(fetcher: Fetcher, robots: Robots, log=print) -> dict:
    out = {}
    if not robots.allowed(DOJ_API):
        return {"error": {"error": "justice.gov robots.txt disallows the API, or robots.txt could not be read",
                          "robots_status": robots.status.get("https://www.justice.gov")}}
    for q in DOJ_QUERIES:
        try:
            r = fetcher.get(doj_url(q), use_cache=False)
            d = json.loads(r.body) if r.status == 200 else {}
            count = int(((d.get("metadata") or {}).get("resultset") or {}).get("count") or 0)
            items = [press_item(x) for x in d.get("results") or []]
            if count > 100:  # results come oldest first: read the last page too
                r2 = fetcher.get(doj_url(q, page=(count - 1) // 100), use_cache=False)
                if r2.status == 200:
                    items += [press_item(x) for x in json.loads(r2.body).get("results") or []]
            items = sorted({i["url"]: i for i in items if i["url"]}.values(), key=lambda i: i["date"] or "", reverse=True)
            out[q] = {"status": r.status, "count": count, "items": items}
            log(f"doj '{q}': {r.status} count={count} kept={len(items)}")
        except (FetchError, ValueError) as e:
            out[q] = {"error": str(e)[:200]}
    return out


def run_doj(fetcher: Fetcher, robots: Robots, rows: list[dict], log=print) -> dict:
    press = doj_queries(fetcher, robots, log)
    titles = [i for q in press.values() if isinstance(q, dict) for i in q.get("items", [])]
    xc = {"queries": press, "match": crosscheck(rows, titles, "2024-01-01"),
          "robots_status": robots.status.get("https://www.justice.gov"),
          "retrieved_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")}
    write_if_changed(os.path.join(src_dir(), "doj_press_crosscheck.json"),
                     json.dumps(xc, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    return {"queries": {q: (v.get("count") if "count" in v else v.get("error")) for q, v in press.items()
                        if isinstance(v, dict)}, "found_in_titles": xc["match"]["found_in_titles"]}


def run(fetcher: Fetcher, n_texts: int, deadline: float, log=print) -> dict:
    os.makedirs(src_dir(), exist_ok=True)
    robots = Robots(fetcher)
    for u in (ABOUT, TABLE, BULK):
        if not robots.allowed(u):
            raise SystemExit(f"robots.txt disallows {u}")
    about = fetcher.get(ABOUT, use_cache=False)
    lic = licence_text(about.body)
    lic.update(url=ABOUT, http_status=about.status, page_sha256=hashlib.sha256(about.body).hexdigest(),
               retrieved_at=about.fetched_at, robots_status=robots.status)
    write_if_changed(os.path.join(src_dir(), "licence.json"), json.dumps(lic, indent=1, sort_keys=True) + "\n")
    log(f"licence: noncommercial={lic['noncommercial']} mode={lic['mode']}")
    tr = fetcher.get(TABLE, use_cache=False)
    if tr.status != 200:
        raise SystemExit(f"{TABLE}: HTTP {tr.status}")
    table = table_rows(json.loads(tr.body))
    bulk_fields, bulk_count = [], None
    br = fetcher.get(BULK, use_cache=False)
    if br.status == 200:
        try:
            bulk = table_rows(json.loads(br.body))
            bulk_count = len(bulk)
            bulk_fields = sorted({k for r in bulk for k in r})
        except ValueError:
            pass
    licence = "CC BY-NC 4.0 (database); agreements are U.S. government works" if lic["noncommercial"] else "see licence.json"
    if lic["mode"] != "links_only":
        log("licence is not NonCommercial: still writing links only; widening the fields is a decision for the owner")
    rows = build_index(table, tr.fetched_at, licence)
    write_if_changed(os.path.join(src_dir(), "agreements.jsonl"), jsonl_text(rows))
    summary = summarise(rows, bulk_fields, bulk_count, len(table))
    summary.update(table_sha256=hashlib.sha256(tr.body).hexdigest(), table_bytes=len(tr.body),
                   bulk_sha256=hashlib.sha256(br.body).hexdigest() if br.status == 200 else None,
                   bulk_bytes=len(br.body), retrieved_at=tr.fetched_at, mode="links_only")
    write_if_changed(os.path.join(src_dir(), "summary.json"), json.dumps(summary, indent=1, sort_keys=True) + "\n")
    docs_p = os.path.join(src_dir(), "agreement_docs.jsonl")
    docs = {d["registry_slug"]: d for d in read_jsonl(docs_p)}
    for r in most_recent_with_pdf(rows, n_texts):
        if time.time() > deadline:
            log("time budget reached in agreement downloads")
            break
        if docs.get(r["registry_slug"], {}).get("status") == "ok":
            continue
        d = fetch_agreement(fetcher, r)
        docs[r["registry_slug"]] = d
        log(f"{r['date']} {r['disposition_type']} {d.get('status')} {d.get('pages', '-')}p ocr={d.get('needs_ocr')} "
            f"{(r['company_as_written'] or '')[:60]}")
    write_if_changed(docs_p, jsonl_text(sorted(docs.values(), key=lambda d: (d.get("date") or "", d["registry_slug"]))))
    run_doj(fetcher, robots, rows, log)
    return {"dpa_npa_rows": len(rows), "texts_ok": sum(1 for d in docs.values() if d.get("status") == "ok"),
            "requests": fetcher.requests_made}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--texts", type=int, default=30)
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--doj-only", action="store_true", help="only the DOJ press cross-check, against the committed index")
    a = ap.parse_args(argv)
    # justice.gov robots.txt asks Crawl-delay: 10
    f = Fetcher(host_delays={"www.ftc.gov": 5.0, "www.justice.gov": 10.0, "corporate-prosecution-registry.com": 3.0})
    if a.doj_only:
        print(dumps(run_doj(f, Robots(f), read_jsonl(os.path.join(src_dir(), "agreements.jsonl")))))
        return 0
    print(dumps(run(f, a.texts, time.time() + a.minutes * 60)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
