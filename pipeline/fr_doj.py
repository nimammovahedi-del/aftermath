"""DOJ Antitrust Division decree notices from the Federal Register API.

    python3 -m pipeline.fr_doj collect --year-from 1994 --text-year-from 2010 --minutes 40
    python3 -m pipeline.fr_doj batches

Why the Federal Register: under the Tunney Act (15 U.S.C. 16(b)-(h)) the
Division must publish every proposed civil consent judgment with its Competitive
Impact Statement, and later the public comments and its response. The FR API
(www.federalregister.gov/api/v1, free, no key) covers 1994 onward. justice.gov
HTML is behind a bot challenge and is not used.

collect
1. For each year, list every Antitrust Division document
   (conditions[agencies][]=antitrust-division, per_page=1000, following
   next_page_url). One to two requests a year.
2. Classify each by title (`notice_kind`, first rule wins, see KIND_RULES):
   ncrpa (National Cooperative Research and Production Act filings, dropped),
   response_to_comments, termination, modification, pfj_cis (proposed final
   judgment and competitive impact statement), other_case_notice (any other
   title with a case caption "X v. Y"), other (dropped). Kept rows go to
   data/sources/doj/decrees.jsonl. A bare-caption notice whose text opens with
   both "Competitive Impact Statement" and "proposed Final Judgment" becomes
   pfj_cis (`kind_source: text`; `title_kind` keeps the title rule's answer).
3. For kept rows published in or after --text-year-from, fetch `raw_text_url`
   (an HTML page holding the GPO text in <pre>; `body_html_url` is 404 for old
   documents, so it is not used) and store the plain text at
   data/text/doj/<document_number>.txt. No PDFs.
4. Parse case name (title before the first ";"), a `case_key` (first defendant)
   and a `case_id` that links later notices of the same case (see cases()), the
   court and civil action numbers from the text.
5. Decide the matter type from the text with MATTER_RULES. Every pattern count
   is kept in `signals`:
     merger         the text cites Clayton Act section 7 (15 U.S.C. 18) at least
                    half as often as section 7A, and at least a quarter as often
                    as Sherman Act sections 1 and 2 together (HSR penalty and
                    conduct notices mention section 7 in passing)
     hsr_violation  otherwise, section 7A / 15 U.S.C. 18a / Hart-Scott-Rodino
                    cited at least as often as the Sherman Act (premerger
                    notification and gun-jumping penalties)
     conduct        otherwise, Sherman Act section 1 or 2
     unknown        none of these, or no text
   `is_merger` is matter_type == "merger"; `divestiture` is true when the text
   uses "divest". `case_matter_type` is the strongest type among notices of the
   same case (merger > hsr_violation > conduct > unknown), so a response to
   comments inherits the type of its proposed judgment.

A summary with counts per year and kind is written to data/sources/doj/decrees_summary.json.

batches
Reading batches like pipeline.make_batches, for rows of kind pfj_cis and
modification that have text: order_id `doj-<document_number>`, out_path
data/extracted/doj/<document_number>.json, merger notices first, then newest.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import date
from urllib.parse import urlencode

from . import make_batches as mb
from .fetch import Fetcher, FetchError, Robots
from .ftc_common import DATA_DIR, dumps, jsonl_text, read_jsonl, write_if_changed

API = "https://www.federalregister.gov/api/v1/documents.json"
FIELDS = ("title", "type", "document_number", "publication_date", "html_url", "pdf_url", "raw_text_url",
          "abstract", "docket_ids", "dates", "action", "citation")
FIRST_YEAR = 1994
DOCNUM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{2,40}$")
_I = re.I


def src_dir() -> str:
    return os.path.join(DATA_DIR, "sources", "doj")


def text_dir() -> str:
    return os.path.join(DATA_DIR, "text", "doj")


def year_url(year: int, per_page: int = 1000) -> str:
    q = [("conditions[agencies][]", "antitrust-division"),
         ("conditions[publication_date][year]", str(year)),
         ("per_page", str(per_page)), ("order", "oldest")] + [("fields[]", f) for f in FIELDS]
    return API + "?" + urlencode(q)


# title rules -----------------------------------------------------------------
CAPTION = re.compile(r"\bv\.?\s|\bversus\b", _I)
KIND_RULES = [
    ("ncrpa", re.compile(r"national cooperative (research|production)", _I)),
    ("response_to_comments", re.compile(r"response[s]?\b.{0,40}\bcomments?\b|comments?\b.{0,20}\b(and|with)\b.{0,40}\bresponse"
                                        r"|\bpublic comments?\b", _I)),
    ("termination", re.compile(r"\bterminat", _I)),
    ("modification", re.compile(r"\bmodif", _I)),
    ("pfj_cis", re.compile(r"proposed\s+(amended\s+|revised\s+)?(final\s+)?judgment|competitive\s+impact\s+statement"
                           r"|consent\s+decree|proposed\s+consent|final\s+judgment|stipulation", _I)),
]
KEEP_KINDS = ("pfj_cis", "response_to_comments", "modification", "termination", "other_case_notice")


def notice_kind(title: str) -> str:
    t = re.sub(r"\s+", " ", title or "")
    for kind, rx in KIND_RULES:
        if rx.search(t):
            return kind
    return "other_case_notice" if CAPTION.search(t) else "other"


def case_name(title: str) -> str:
    t = re.sub(r"\s+", " ", title or "").strip()
    return t.split(";", 1)[0].strip() if ";" in t else t


SUFFIX = re.compile(r"\b(incorporated|inc|corporation|corp|company|co|llc|l l c|lp|l p|ltd|limited|plc|ag|sa|nv|se|n a"
                    r"|holdings?|group|the|and|et al|et|al|d b a|dba|a k a|f k a)\b")


def case_key(name: str) -> str:
    """First defendant of the caption, lowercased without punctuation or corporate suffixes.

    "United States v. Baroid Corp., Baroid Drilling Fluids, Inc." -> "baroid". Titles of
    later notices often list the defendants differently, so only the first is used.
    """
    s = (name or "").lower().replace("&", "")
    m = re.search(r"\bv(?:s)?\.?\s+(.*)$", s)
    s = m.group(1) if m else s
    s = re.split(r",|;|\band\b|\bet al\b|\(", s, maxsplit=1)[0]
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = SUFFIX.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


# text ------------------------------------------------------------------------
CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")


def clean_control(s: str) -> str:
    """Drop control characters (GPO text carries stray NULs); keep newline, tab and form feed."""
    return CONTROL.sub("", s)


def fr_text(body: bytes) -> str:
    """Plain text of a raw_text_url page: the <pre> block(s), tags dropped, entities decoded."""
    s = body.decode("utf-8", errors="replace")
    pres = re.findall(r"<pre[^>]*>(.*?)</pre>", s, flags=re.S | re.I)
    s = "\n".join(pres) if pres else s
    s = re.sub(r"<[^>]+>", "", s)
    s = clean_control(html.unescape(s).replace("\r\n", "\n").replace("\r", "\n"))
    lines = [ln.rstrip() for ln in s.split("\n")]
    out = re.sub(r"\n{4,}", "\n\n\n", "\n".join(lines)).strip("\n")
    return out + "\n" if out else ""


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text or "")


USC = r"15\s*U\.\s?S\.\s?C\.?\s*(?:§+\s*)?"
MATTER_RULES = {
    "clayton7": re.compile(r"section\s+7\s+of\s+the\s+clayton\s+act|clayton\s+act\s+(?:section|§)\s*7\b(?!a)|" + USC + r"18(?![0-9a-z])", _I),
    "hsr_7a": re.compile(r"section\s+7a\b|" + USC + r"18a\b|hart[\s-]+scott[\s-]+rodino", _I),
    "sherman1": re.compile(r"section\s+1\s+of\s+the\s+sherman\s+act|sherman\s+act\s+(?:section|§)\s*1\b|" + USC + r"1(?![0-9a-z])", _I),
    "sherman2": re.compile(r"section\s+2\s+of\s+the\s+sherman\s+act|sherman\s+act\s+(?:section|§)\s*2\b|" + USC + r"2(?![0-9a-z])", _I),
    "divest": re.compile(r"\bdivest", _I),
    "acquisition": re.compile(r"\b(proposed\s+)?(acquisition|merger)\b", _I),
    "criminal": re.compile(r"\bplea\s+agreement\b|\bindictment\b|\bcriminal\s+(information|case|charges?)\b", _I),
}
TYPE_RANK = {"merger": 3, "hsr_violation": 2, "conduct": 1, "unknown": 0}


def signals(text: str) -> dict:
    f = flat(text)
    return {k: len(rx.findall(f)) for k, rx in MATTER_RULES.items()}


def matter_type(sig: dict | None) -> str:
    """merger / hsr_violation / conduct / unknown from the citation counts (see the module docstring)."""
    if not sig:
        return "unknown"
    c, h = sig.get("clayton7", 0), sig.get("hsr_7a", 0)
    sh = sig.get("sherman1", 0) + sig.get("sherman2", 0)
    if c and c * 2 >= h and c * 4 >= sh:
        return "merger"
    if h and h >= sh:
        return "hsr_violation"
    if sh:
        return "conduct"
    return "hsr_violation" if h else ("merger" if c else "unknown")


COURT = re.compile(r"United\s+States\s+District\s+Court\s+for\s+the\s+"
                   r"((?:(?:Northern|Southern|Eastern|Western|Middle|Central)\s+)?District\s+of\s+"
                   r"(?:the\s+)?[A-Z][A-Za-z.]+(?:\s+(?!at\b|in\b|on\b|as\b|and\b)[A-Z][A-Za-z.]+)?)")
CIVIL = re.compile(r"\b(?:Civil\s+Action|Civil\s+Case|Case|Civ\.?\s*A?\.?|Docket)\s+(?:No|Number|Nos)\.?\s*:?\s*"
                   r"((?:\d:\s?)?\d{2}[-\s]{0,2}(?:cv|civ|c)?[-\s]{0,2}\d{2,6}(?:\s*\([A-Z]{2,5}\))?)", _I)


def court(text: str) -> str | None:
    m = COURT.search(flat(text))
    return re.sub(r"\s+", " ", m.group(1)).split(". ")[0].rstrip(".,") if m else None


def civil_actions(text: str) -> list[str]:
    """Civil action numbers in order of appearance; a number that is the tail of a
    longer one already seen ("18-cv-1473" after "1:18-cv-1473") is dropped."""
    out: list[str] = []
    for m in CIVIL.finditer(flat(text)):
        v = re.sub(r"(?<=[-:])\s+|\s+(?=-)", "", m.group(1).strip())
        v = re.sub(r"\s+", " ", v)
        core = v.split(" (")[0].lower()
        if any(o.split(" (")[0].lower().endswith(core) or core.endswith(o.split(" (")[0].lower()) for o in out):
            continue
        out.append(v)
    return out[:5]


# collect ---------------------------------------------------------------------
def index_row(doc: dict) -> dict:
    title = re.sub(r"\s+", " ", doc.get("title") or "").strip()
    name = case_name(title)
    return {"document_number": doc.get("document_number"), "title": title, "fr_type": doc.get("type"),
            "notice_kind": notice_kind(title), "case_name": name, "case_key": case_key(name),
            "publication_date": doc.get("publication_date"), "html_url": doc.get("html_url"),
            "pdf_url": doc.get("pdf_url"), "raw_text_url": doc.get("raw_text_url"),
            "abstract": doc.get("abstract"), "fr_dates": doc.get("dates"), "citation": doc.get("citation")}


def list_year(fetcher: Fetcher, year: int, log=print) -> list[dict]:
    url, out, pages = year_url(year), [], 0
    while url and pages < 20:
        r = fetcher.get(url, use_cache=False)
        if r.status != 200:
            raise FetchError(f"{url}: HTTP {r.status}")
        d = json.loads(r.body)
        out += d.get("results") or []
        url = d.get("next_page_url")
        pages += 1
    log(f"{year}: {len(out)} Antitrust Division documents")
    return out


def fetch_text(fetcher: Fetcher, row: dict) -> dict:
    rec = {}
    num = row["document_number"]
    if not DOCNUM.match(num or "") or not (row.get("raw_text_url") or "").startswith("https://www.federalregister.gov/"):
        return {"text_status": "bad_number_or_url"}
    try:
        r = fetcher.get(row["raw_text_url"])
    except FetchError as e:
        return {"text_status": "fetch_failed", "text_error": str(e)[:200]}
    if r.status != 200:
        return {"text_status": f"http_{r.status}"}
    text = fr_text(r.body)
    rec.update(text_status="ok", captured_at=r.fetched_at, source_sha256=hashlib.sha256(r.body).hexdigest(),
               text_chars=len(re.sub(r"\s", "", text)))
    if rec["text_chars"]:
        tp = os.path.join(text_dir(), num + ".txt")
        write_if_changed(tp, text)
        rec["text_path"] = tp.replace(os.sep, "/")
        rec["text_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    else:
        rec["text_status"] = "empty"
    return rec


def read_text(row: dict) -> str | None:
    p = row.get("text_path")
    if p and os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return f.read()
    return None


PFJ_HEAD = (re.compile(r"competitive\s+impact\s+statement", _I), re.compile(r"proposed\s+final\s+judgment", _I))


def kind_from_text(title_kind: str, text: str | None) -> str:
    """A bare caption title ("United States v. Baker Hughes Inc., et al.") is a proposed
    judgment notice when the opening of its text names both a Competitive Impact
    Statement and a proposed Final Judgment."""
    if title_kind != "other_case_notice" or not text:
        return title_kind
    head = flat(text[:6000])
    return "pfj_cis" if all(rx.search(head) for rx in PFJ_HEAD) else title_kind


def enrich(rows: list[dict]) -> list[dict]:
    """Add text-derived fields and link notices of the same case. Pure function of rows + text files."""
    for r in rows:
        t = read_text(r)
        tk = notice_kind(r["title"])
        r["title_kind"] = tk
        r["notice_kind"] = kind_from_text(tk, t)
        r["kind_source"] = "text" if r["notice_kind"] != tk else "title"
        if t is None:
            r.update(signals=None, matter_type="unknown", is_merger=False, divestiture=None,
                     court=None, civil_action_numbers=[])
            continue
        sig = signals(t)
        r.update(signals=sig, matter_type=matter_type(sig), is_merger=matter_type(sig) == "merger",
                 divestiture=bool(sig["divest"]), court=court(t), civil_action_numbers=civil_actions(t))
    for g in cases(rows).values():
        best = max((x["matter_type"] for x in g), key=lambda m: TYPE_RANK[m])
        cid = g[0]["case_id"]
        for r in g:
            r["case_matter_type"] = best
            r["related"] = sorted(x["document_number"] for x in g if x is not r)
            if not r.get("court"):
                r["court"] = next((x["court"] for x in g if x.get("court")), None)
            assert r["case_id"] == cid
    return rows


CLUSTER_DAYS = 730


def cases(rows: list[dict]) -> dict[str, list[dict]]:
    """Group notices into cases and set `case_id` on each row.

    Rows with the same case_key are one case unless a proposed final judgment comes
    more than CLUSTER_DAYS after the first proposed judgment of the current case:
    that starts a new case (the same company in a later matter). Any other notice
    joins the latest case before it. case_id is "<case_key>-<year of the first notice>".
    """
    from datetime import date as _d
    by_key: dict[str, list[dict]] = {}
    for r in rows:
        by_key.setdefault(r["case_key"] or r["document_number"], []).append(r)
    out: dict[str, list[dict]] = {}
    for key, g in by_key.items():
        g.sort(key=lambda r: (r["publication_date"] or "", r["document_number"]))
        cur, first_pfj = None, None
        for r in g:
            d = _d.fromisoformat(r["publication_date"]) if r.get("publication_date") else None
            new = cur is None
            if r["notice_kind"] == "pfj_cis" and d is not None:
                if first_pfj is not None and (d - first_pfj).days > CLUSTER_DAYS:
                    new = True
                if new or first_pfj is None:
                    first_pfj = d
            if new:
                cur = f"{key.replace(' ', '-')}-{(r['publication_date'] or '0000')[:4]}"
                if cur in out:  # two cases starting the same year: keep them apart
                    cur += "-" + r["document_number"]
                out[cur] = []
            r["case_id"] = cur
            out[cur].append(r)
    return out


def collect(fetcher: Fetcher, year_from: int, year_to: int, text_year_from: int, deadline: float,
            refresh: bool = False, log=print) -> dict:
    os.makedirs(src_dir(), exist_ok=True)
    idx_p = os.path.join(src_dir(), "decrees.jsonl")
    old = {r["document_number"]: r for r in read_jsonl(idx_p)}
    robots = Robots(fetcher)
    if not robots.allowed(API):
        raise SystemExit("federalregister.gov robots.txt disallows the API")
    kinds_by_year: dict[str, Counter] = {}
    rows: dict[str, dict] = dict(old)
    years_done = []
    for y in range(year_from, year_to + 1):
        if time.time() > deadline:
            log(f"time budget reached before listing {y}")
            break
        docs = list_year(fetcher, y, log)
        c = Counter()
        for d in docs:
            r = index_row(d)
            c[r["notice_kind"]] += 1
            if r["notice_kind"] not in KEEP_KINDS:
                continue
            prev = old.get(r["document_number"]) or {}
            keep = {k: prev[k] for k in ("text_status", "text_path", "text_sha256", "source_sha256", "text_chars",
                                         "captured_at", "text_error") if k in prev}
            rows[r["document_number"]] = {**r, **keep}
        kinds_by_year[str(y)] = c
        years_done.append(y)
    fetched = failed = 0
    queue = sorted((r for r in rows.values() if int((r["publication_date"] or "0")[:4]) >= text_year_from
                    and (refresh or r.get("text_status") != "ok")), key=lambda r: r["publication_date"], reverse=True)
    for i, r in enumerate(queue):
        if time.time() > deadline:
            log(f"time budget reached; {len(queue) - i} texts left")
            break
        res = fetch_text(fetcher, r)
        r.update(res)
        if res.get("text_status") == "ok":
            fetched += 1
        else:
            failed += 1
        log(f"{r['publication_date']} {r['document_number']} {r['notice_kind']:<20} {res.get('text_status')} "
            f"{res.get('text_chars', '-')} {r['title'][:70]}")
    out = enrich(sorted(rows.values(), key=lambda r: (r["publication_date"] or "", r["document_number"])))
    write_if_changed(idx_p, jsonl_text(out))
    summary = summarise(out, kinds_by_year, years_done)
    sp = os.path.join(src_dir(), "decrees_summary.json")
    prev_s = json.load(open(sp, encoding="utf-8")) if os.path.exists(sp) else {}
    # titles of all Division documents per year: keep counts from earlier runs for years not listed now
    merged = {**prev_s.get("all_division_documents_by_year", {}), **{k: dict(v) for k, v in kinds_by_year.items()}}
    summary["all_division_documents_by_year"] = dict(sorted(merged.items()))
    write_if_changed(sp, json.dumps(summary, indent=1, sort_keys=True) + "\n")
    return {"years_listed": [years_done[0], years_done[-1]] if years_done else [], "rows": len(out),
            "texts_fetched": fetched, "texts_failed": failed, "requests": fetcher.requests_made}


def summarise(rows: list[dict], kinds_by_year=None, years_done=None) -> dict:
    by_year: dict[str, Counter] = {}
    for r in rows:
        by_year.setdefault((r["publication_date"] or "????")[:4], Counter())[r["notice_kind"]] += 1
    pfj = [r for r in rows if r["notice_kind"] == "pfj_cis"]
    texted = [r for r in rows if r.get("text_status") == "ok"]
    return {
        "rows": len(rows),
        "by_kind": dict(Counter(r["notice_kind"] for r in rows)),
        "by_year": {y: dict(c) for y, c in sorted(by_year.items())},
        "with_text": len(texted),
        "text_chars_total": sum(r.get("text_chars") or 0 for r in texted),
        "pfj_cis_by_matter_type": dict(Counter(r["matter_type"] for r in pfj)),
        "pfj_cis_with_text_by_matter_type": dict(Counter(r["matter_type"] for r in pfj if r.get("text_status") == "ok")),
        "pfj_cis_merger_with_divestiture": sum(1 for r in pfj if r["is_merger"] and r.get("divestiture")),
        "cases": len({r.get("case_id") for r in rows}),
        "cases_merger": len({r.get("case_id") for r in rows if r.get("case_matter_type") == "merger"}),
        "with_court": sum(1 for r in texted if r.get("court")),
        "with_civil_action": sum(1 for r in texted if r.get("civil_action_numbers")),
        "years_listed_this_run": [years_done[0], years_done[-1]] if years_done else [],
    }


# batches ---------------------------------------------------------------------
BATCH_KINDS = ("pfj_cis", "modification")


def extracted_path(num: str, root: str = DATA_DIR) -> str:
    return os.path.join(root, "extracted", "doj", num + ".json")


def batch_entries(rows: list[dict], root: str = DATA_DIR) -> tuple[list[dict], dict]:
    stats = Counter()
    out = []
    for r in rows:
        if r["notice_kind"] not in BATCH_KINDS:
            continue
        stats["rows"] += 1
        n = mb.text_len(r.get("text_path"))
        if not n:
            stats["no_text"] += 1
            continue
        num = r["document_number"]
        if mb.is_v2_valid(extracted_path(num, root), num):
            stats["already_v2"] += 1
            continue
        out.append({
            "order_id": f"doj-{num}", "slug": r.get("case_id"), "title": r["title"], "order_label": r["notice_kind"],
            "order_url": r["html_url"], "order_doc_id": num, "sha256": r.get("source_sha256"),
            "text_path": r["text_path"], "text_length": n, "forum_guess": "federal_court",
            "timeline_date": r["publication_date"], "status": "proposed" if r["notice_kind"] == "pfj_cis" else "unknown",
            "parties_note": None, "out_path": extracted_path(num).replace(os.sep, "/"),
            "agency": "DOJ", "case_name": r["case_name"], "court": r.get("court"),
            "civil_action_numbers": r.get("civil_action_numbers") or [], "matter_type": r["matter_type"],
            "case_matter_type": r.get("case_matter_type"), "is_merger": r["is_merger"], "related": r.get("related", []),
        })
    out.sort(key=lambda e: (not e["is_merger"], mb._neg_date(e["timeline_date"]), e["order_id"]))
    stats["queued"] = len(out)
    return out, dict(stats)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--year-from", type=int, default=FIRST_YEAR)
    c.add_argument("--year-to", type=int, default=date.today().year)
    c.add_argument("--text-year-from", type=int, default=2010)
    c.add_argument("--minutes", type=float, default=40)
    c.add_argument("--refresh", action="store_true")
    e = sub.add_parser("enrich", help="recompute text-derived fields from committed text (no network)")
    b = sub.add_parser("batches")
    b.add_argument("--out-dir", default=os.path.join(DATA_DIR, "batches", "doj"))
    a = ap.parse_args(argv)
    idx_p = os.path.join(src_dir(), "decrees.jsonl")
    if a.cmd == "collect":
        print(dumps(collect(Fetcher(), a.year_from, a.year_to, a.text_year_from, time.time() + a.minutes * 60,
                            a.refresh)))
    elif a.cmd == "enrich":
        rows = enrich(read_jsonl(idx_p))
        write_if_changed(idx_p, jsonl_text(rows))
        sp = os.path.join(src_dir(), "decrees_summary.json")
        prev = json.load(open(sp, encoding="utf-8")) if os.path.exists(sp) else {}
        s = summarise(rows)
        s["all_division_documents_by_year"] = prev.get("all_division_documents_by_year", {})
        s["years_listed_this_run"] = prev.get("years_listed_this_run", [])
        write_if_changed(sp, json.dumps(s, indent=1, sort_keys=True) + "\n")
        print(dumps({k: v for k, v in s.items() if k not in ("by_year", "all_division_documents_by_year")}))
    else:
        entries, stats = batch_entries(read_jsonl(idx_p))
        res = mb.write(mb.batches(entries), a.out_dir)
        print(dumps({**stats, **res}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
