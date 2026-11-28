"""Classify FTC case documents, download the order-like ones, extract text.

Kinds: order, order_modification, petition, proposed_order, interim_order
(Order to Maintain Assets / Hold Separate: imposes duties while a merger
order is pending, never the main order), complaint, analysis, comment_letters,
other. Documents of the kinds in DOWNLOAD_KINDS are
downloaded (PDFs are never committed), hashed and indexed in
data/sources/ftc/docs.jsonl; their text goes to data/text/ftc/<slug>/<doc_id>.txt
with one form feed between pages (HTML order pages, posted for some older
orders, become one page of text). PDFs with almost no extractable text get
needs_ocr: true.

Note: the label alone cannot tell a proposed Decision and Order (published for
comment alongside the Agreement Containing Consent Order) from the final one;
both classify as `order`. Picking the operative order is left to selection
(latest dated entry wins).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import time

from .fetch import Fetcher, FetchError, http_date_to_iso
from .ftc_common import DATA_DIR, dumps, jsonl_text, read_jsonl, src_dir, write_if_changed

KINDS = ("order", "order_modification", "petition", "proposed_order", "interim_order", "complaint",
         "analysis", "comment_letters", "other")
DOWNLOAD_KINDS = ("order", "order_modification", "proposed_order", "petition", "interim_order")

_R = lambda p: re.compile(p, re.I)  # noqa: E731

COMMENT = _R(r"\bcomment(er|ers|s)?\b|\bletters? to\b|\bletter from\b")
ANALYSIS = _R(r"\banalysis\b|\baid public comment\b")
# interlocutory or procedural orders: not the operative order
NOT_ORDER = _R(r"temporary restraining|\btro\b|preliminary injunction|protective order|scheduling"
               r"|show cause|withdraw|\bmotion\b|\bdenying\b|\bextension\b|\bstay(ing)?\b|asset freeze"
               r"|appointing|receiver|\bcivil investigative demand\b|\bcid\b|\bquash\b|briefing"
               r"|court of appeals|\bcircuit\b|supreme court|certiorari|\bbrief\b|verdict|contempt|incarcerat"
               r"|\bexplanation\b|\bnotice\b|\bstatement\b|\bopinion\b|\bmemorandum\b|^(public |motion )?(exhibit|attachment|appendix|appendices)\b"
               r"|amend (the )?complaint|deposition|discovery|\bletter\b|\bextend|\bdismiss|in camera|treatment of"
               r"|administrative law judge|\bsummary judgment\b|\breply\b|\bopposition\b|\bresponse\b|residual"
               r"|^respondents?['’]?s?\b|^complaint counsel")
# procedural orders that "modify" something other than the final order
PROCEDURAL_MOD = _R(r"scheduling|preliminary injunction|protective order|\btro\b|temporary restraining")
MODIFICATION = _R(r"order (modifying|reopening|setting aside|vacating|granting (the )?(petition|request))"
                  r"|modifying (the )?(decision and )?order|reopen(ing)? and (modify|modifying|set(ting)? aside)"
                  r"|order to (modify|reopen|set aside)|order terminating|set(ting)? aside (the )?order"
                  r"|(modified|supplemental) order for permanent injunction"
                  r"|modifying (the )?(stipulated )?(final )?(judgment|order)"
                  r"|partially modifying")
INTERIM = _R(r"order\s*to\s*(hold\s+separate|maintain\s+assets)|\bhold separate (order|agreement)\b"
             r"|\binterim order\b")
STIPULATION_FOR_ENTRY = _R(r"^(joint )?stipulation (as to|for|regarding|re:?|on|to) (the )?(entry of|enter|entry|order|final order|proposed)\b")
PETITION = _R(r"\b(petition|request|application)\b.*\b(reopen|modif|set aside|vacate|terminat)")
COMPLAINT = _R(r"\bcomplaint\b")
ORDERISH = _R(r"\b(order|judgment|decree|injunction)\b")
PROPOSED = _R(r"agreement containing (a )?consent|\[proposed\]|\bproposed\b.*\b(order|judgment|decree|injunction)\b"
              r"|consent agreement")
ORDER = _R(r"decision\s*and\s*order|final order|\bstipulated\b.*\b(order|judgment)\b|consent decree"
           r"|final judgment|\bjudgment\b|permanent injunction|consent order|order to cease and desist"
           r"|cease and desist order|\border\b.*\b(for|of) (civil penalt|permanent|monetary|equitable|settlement)"
           r"|modified decision and order|^order$|^decision$|settlement order|\border (approving|entering)\b"
           r"|stipulation signed by")


LEADING_COMPLAINT = _R(r"^(\[proposed\] )?(plaintiff\S* (federal trade commission\S* )?)?"
                       r"(final |amended |first amended |second amended |proposed |administrative |revised )?complaint\b")
LEADING_ORDER = _R(r"^(commission |final |modified )?(order|decision)\b")
REQUESTER = _R(r"\b(petition|request|application|motion)\b")
APPROVAL = _R(r"approv\w* (of )?(the )?(proposed )?(divest|application|appointment|monitor|acqui|buyer|sale|transfer)")


# the party clause of a label: "... as to Defendants X, Response Processing, LLC"
PARTY_TAIL = _R(r"\s(as to|against)\s+(?!(the )?(entry|motion|order)\b).*$")
ORDER_KINDS = ("order", "proposed_order", "order_modification", "interim_order")


def classify(label: str) -> str:
    """Map a document label to one of KINDS.

    A party name can trip a procedural word ("Response Processing, LLC", "Residual
    Pumpkin Entity"), so a label that reads as `other` is classified again without
    its party clause, and the result is kept when it is an order kind.
    """
    k = _classify(label)
    if k == "other":
        core = PARTY_TAIL.sub("", label or "")
        if core != (label or ""):
            k2 = _classify(core)
            if k2 in ORDER_KINDS:
                return k2
    return k


def _classify(label: str) -> str:
    """Map a document label to one of KINDS. Rule order matters."""
    s = re.sub(r"\s+", " ", label or "").strip()
    s = re.sub(r"^(\((?![^)]*proposed)[^)]*\)|\[(?![^\]]*proposed)[^\]]*\])\s*", "", s, flags=re.I)  # "(Unsealed) Complaint ..." / "[Seal Lifted] ..."
    if not s:
        return "other"
    if ANALYSIS.search(s):
        return "analysis"
    if COMMENT.search(s) and not LEADING_ORDER.search(s):
        return "comment_letters"
    if LEADING_COMPLAINT.search(s):
        return "complaint"
    if REQUESTER.search(s) and not LEADING_ORDER.search(s):
        if re.search(r"\bexhibit\b", s, re.I) and PROPOSED.search(s):
            return "proposed_order"  # the proposed order attached to a motion
        if re.search(r"\b(opposition|reply|response|answer)\b", s, re.I):
            return "other"
        return "petition" if PETITION.search(s) else "other"
    if re.match(r"(public |motion )?(exhibit|attachment|appendix|appendices)\b", s, re.I):
        return "proposed_order" if PROPOSED.search(s) else "other"
    if MODIFICATION.search(s):
        return "other" if PROCEDURAL_MOD.search(s) else "order_modification"
    if INTERIM.search(s):
        return "interim_order"
    if STIPULATION_FOR_ENTRY.search(s) and not NOT_ORDER.search(s):
        return "proposed_order"  # the parties' stipulation, carrying the order they ask the court to enter
    if APPROVAL.search(s):
        return "other"
    if COMPLAINT.search(s) and not ORDERISH.search(s):
        return "complaint"
    if PROPOSED.search(s) and not NOT_ORDER.search(s):
        return "proposed_order"
    if ORDER.search(s) and not NOT_ORDER.search(s):
        return "order"
    return "other"


def _slugify(s: str, n: int = 48) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")
    return s[:n].rstrip("-") or "doc"


def doc_id(url: str, label: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:10] + "-" + _slugify(label)


def case_documents(case: dict) -> list[dict]:
    """Flatten a parsed case into documents with kind and doc_id (deduped by URL)."""
    out, seen = [], set()
    for entry in case.get("timeline", []):
        for d in entry.get("documents", []):
            if d["url"] in seen:
                continue
            seen.add(d["url"])
            out.append({"doc_id": doc_id(d["url"], d["label"]), "case_slug": case["slug"],
                        "label": d["label"], "kind": classify(d["label"]), "url": d["url"],
                        "timeline_date": entry.get("date"), "listed_size": d.get("size")})
    return out


# text extraction ------------------------------------------------------------
def extract_pdf_text(data: bytes) -> tuple[list[str], str | None]:
    """Return (pages, error). Pages are plain text, one string per page."""
    from pypdf import PdfReader
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as e:  # noqa: BLE001
                return [], f"encrypted: {e}"
        pages = []
        for p in reader.pages:
            try:
                pages.append(p.extract_text() or "")
            except Exception as e:  # noqa: BLE001 - one bad page should not lose the rest
                pages.append("")
                print(f"  page extract error: {e}")
        return pages, None
    except Exception as e:  # noqa: BLE001
        return [], f"{type(e).__name__}: {e}"[:300]


def extract_html_text(data: bytes) -> str:
    """Plain text of an HTML order page (older orders were posted as .htm). Scripts and styles dropped."""
    from bs4 import BeautifulSoup, UnicodeDammit
    # old ftc.gov pages are windows-1252 ("\xa7 228" must not become a replacement character)
    ud = UnicodeDammit(data, ["utf-8", "windows-1252"], is_html=True)
    doc = BeautifulSoup(ud.unicode_markup or data.decode("windows-1252", errors="replace"), "html.parser")
    for t in doc(["script", "style", "noscript", "head"]):
        t.decompose()
    for br in doc.find_all("br"):
        br.replace_with("\n")
    # block elements end a line; inline ones (<b>, <i>, <a>, <font>) join without a break
    for t in doc.find_all(["p", "div", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6",
                           "blockquote", "pre", "center", "table", "dt", "dd", "hr"]):
        t.insert_before("\n")
        t.insert_after("\n")
    text = doc.get_text("")
    lines = [re.sub(r"[ \t\xa0]+", " ", ln).strip() for ln in text.replace("\r", "\n").split("\n")]
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")
    return out + "\n" if out else ""


OCR_MIN_CHARS_PER_PAGE = 200  # a typed legal page has ~1,500-3,000 non-space characters


def needs_ocr(pages: list[str]) -> bool:
    """True when the text layer is too thin to be the document (scans, image-only PDFs)."""
    chars = sum(len(re.sub(r"\s", "", p)) for p in pages)
    return chars < max(200, OCR_MIN_CHARS_PER_PAGE * len(pages))


def page_text(pages: list[str]) -> str:
    cleaned = []
    for p in pages:
        p = p.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n")
        p = "\n".join(line.rstrip() for line in p.split("\n")).strip("\n")
        cleaned.append(p)
    return "\n\f\n".join(cleaned) + "\n"


def text_path_for(slug: str, did: str) -> str:
    return os.path.join(DATA_DIR, "text", "ftc", slug, did + ".txt")


def process_doc(fetcher: Fetcher, doc: dict, log=print) -> dict:
    rec = dict(doc)
    try:
        r = fetcher.get(doc["url"])
    except FetchError as e:
        rec.update(status="fetch_failed", error=str(e)[:300])
        return rec
    rec["captured_at"] = r.fetched_at
    if r.status != 200:
        rec.update(status=f"http_{r.status}")
        return rec
    data = r.body
    ctype = (r.header("Content-Type") or "").split(";")[0].strip().lower()
    rec.update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data), content_type=ctype or None,
               http_last_modified=http_date_to_iso(r.header("Last-Modified")))
    if not data.startswith(b"%PDF") and "pdf" not in ctype:
        if ctype in ("text/html", "application/xhtml+xml") or re.search(rb"<html|<body", data[:2048], re.I):
            text = extract_html_text(data)
            rec.update(status="ok", format="html", pages=1, text_chars=len(re.sub(r"\s", "", text)),
                       needs_ocr=False)
            tp = text_path_for(doc["case_slug"], doc["doc_id"])
            if rec["text_chars"] > 0:
                write_if_changed(tp, text)
                rec["text_path"] = tp.replace(os.sep, "/")
            else:
                rec["text_path"] = None
            return rec
        rec.update(status="not_pdf")
        return rec
    pages, err = extract_pdf_text(data)
    if err:
        rec.update(status="extract_failed", error=err, needs_ocr=True)
        return rec
    text = page_text(pages)
    rec.update(status="ok", pages=len(pages), text_chars=len(re.sub(r"\s", "", text)),
               needs_ocr=needs_ocr(pages))
    tp = text_path_for(doc["case_slug"], doc["doc_id"])
    if rec["text_chars"] > 0:
        write_if_changed(tp, text)
        rec["text_path"] = tp.replace(os.sep, "/")
    else:
        rec["text_path"] = None
    return rec


def load_docs_index(path: str) -> dict:
    return {r["doc_id"]: r for r in read_jsonl(path)}


def save_docs_index(path: str, by_id: dict) -> bool:
    rows = sorted(by_id.values(), key=lambda r: (r["case_slug"], r.get("timeline_date") or "", r["doc_id"]))
    return write_if_changed(path, jsonl_text(rows))


def run(fetcher: Fetcher, slugs: list[str], deadline: float, kinds=DOWNLOAD_KINDS,
        refresh: bool = False, log=print) -> dict:
    sdir = src_dir()
    idx_path = os.path.join(sdir, "docs.jsonl")
    by_id = load_docs_index(idx_path)
    stats = {"cases": 0, "downloaded": 0, "skipped_known": 0, "needs_ocr": 0, "failed": [],
             "missing_case_files": [], "not_reached": 0}
    queue = []
    for slug in slugs:
        cp = os.path.join(sdir, "cases", f"{slug}.json")
        if not os.path.exists(cp):
            stats["missing_case_files"].append(slug)
            continue
        with open(cp, encoding="utf-8") as f:
            case = json.load(f)
        stats["cases"] += 1
        for d in case_documents(case):
            if d["kind"] in kinds:
                queue.append(d)
    log(f"{len(queue)} documents to consider from {stats['cases']} cases")
    since_save = 0
    for i, d in enumerate(queue):
        old = by_id.get(d["doc_id"])
        if old and not refresh and str(old.get("status", "")).startswith("http_4") \
                and old.get("url") == d["url"]:
            stats["skipped_known"] += 1  # a 404/410 is not retried on every run
            by_id[d["doc_id"]] = {**old, **{k: d[k] for k in ("label", "kind", "timeline_date", "listed_size")}}
            continue
        if old and old.get("status") == "ok" and not refresh:
            # metadata (label, kind) may have changed; keep the download fields
            by_id[d["doc_id"]] = {**old, **{k: d[k] for k in ("label", "kind", "timeline_date", "listed_size")}}
            stats["skipped_known"] += 1
            continue
        if time.time() > deadline:
            stats["not_reached"] = len(queue) - i
            log(f"time budget reached; {stats['not_reached']} documents left")
            break
        rec = process_doc(fetcher, d, log)
        by_id[d["doc_id"]] = rec
        if rec.get("status") == "ok":
            stats["downloaded"] += 1
            stats["needs_ocr"] += bool(rec.get("needs_ocr"))
        else:
            stats["failed"].append({"doc_id": d["doc_id"], "status": rec.get("status")})
        log(f"{d['case_slug']} {d['kind']:<18} {rec.get('status')} {rec.get('pages', '-')}p "
            f"ocr={rec.get('needs_ocr')} {d['label'][:70]}")
        since_save += 1
        if since_save >= 10:
            save_docs_index(idx_path, by_id)
            since_save = 0
    save_docs_index(idx_path, by_id)
    return stats


def cases_since(date_from: str) -> list[str]:
    """Slugs of parsed case files whose last_updated is on or after date_from."""
    cdir = os.path.join(src_dir(), "cases")
    out = []
    for f in sorted(os.listdir(cdir)):
        if not f.endswith(".json"):
            continue
        with open(os.path.join(cdir, f), encoding="utf-8") as fh:
            c = json.load(fh)
        if (c.get("last_updated") or "") >= date_from:
            out.append(f[:-5])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--slugs", default="")
    ap.add_argument("--slugs-file", default="")
    ap.add_argument("--all-cases", action="store_true", help="every parsed case file")
    ap.add_argument("--filter", default="", help='JSON {"date_from": "2021-01-01"}: parsed case files '
                    'whose last_updated is on or after the date')
    ap.add_argument("--kinds", default=",".join(DOWNLOAD_KINDS))
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--minutes", type=float, default=40)
    a = ap.parse_args(argv)
    slugs = [x for x in a.slugs.split(",") if x]
    if a.slugs_file:
        with open(a.slugs_file, encoding="utf-8") as f:
            slugs += [x.strip() for x in f if x.strip()]
    if a.all_cases:
        cdir = os.path.join(src_dir(), "cases")
        slugs += sorted(f[:-5] for f in os.listdir(cdir) if f.endswith(".json"))
    if a.filter:
        slugs += cases_since(json.loads(a.filter).get("date_from", ""))
    slugs = list(dict.fromkeys(slugs))
    stats = run(Fetcher(), slugs, time.time() + a.minutes * 60,
                tuple(k for k in a.kinds.split(",") if k), a.refresh)
    print(dumps(stats))
    return 0


if __name__ == "__main__":
    sys.exit(main())
