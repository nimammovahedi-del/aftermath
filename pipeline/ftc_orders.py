"""Choose the operative order instrument(s) of each FTC case: data/sources/ftc/orders.jsonl.

One row per operative order in a case. Rows are built from the parsed case file
(timeline dates, labels, press releases) and docs.jsonl (download status, text).
No network.

How a case's order documents become rows
1. Candidates are documents of kind `order` and `proposed_order`.
2. Candidates are grouped by the parties named in the label ("... as to
   Defendant X", "... against X"). A label without such a clause binds the whole
   case. Each group is one order instrument and becomes one row; the other
   documents in the group are earlier or duplicate copies (`other_copies`).
3. Each candidate gets a transparent score. Every signal that fired is recorded
   with its weight in `signals`:
     label    "[Proposed]" (-3), "Stipulation as to entry" (-2), an exhibit (-2),
              "entered" / "as approved by" / "signed by the court" (+3),
              a docket C-number (+2)
     timeline administrative: a press release on the same entry saying the
              Commission finalized / gave final approval (+3); dated after the
              Agreement Containing Consent Order (+2); same date as it (-2).
              federal: dated after the complaint (+1)
     text     a stamped "ISSUED: <date>" (+3) or a blank "ISSUED:" (-1); a
              filled "SO ORDERED this 27th day of September, 2024" (+3) or a
              blank one (-2); "SO ORDERED. Dated: March 30, 2022" (+3);
              a handwritten day the text layer garbled ("SO ORDERED this j_ day of", +2); a blank "Dated: ____" above the judge's line (-2) or a
              dated one (+2); "/s/ <name>, District Judge" (+3); "[PROPOSED]" in the caption (-2); the court's ECF
              header shows an attachment ("Document 2-1": the copy lodged with
              another filing, -1) or a docket entry of its own ("Document 21",
              "Entered on FLSD Docket", +1)
4. Pick per group. Administrative: the latest-dated Decision and Order wins (the
   final one is posted under the approval date), score breaks ties. Federal: the
   highest score wins, then the later date, then `order` over `proposed_order`.
5. Status from the winner's score: >= 2 `entered`, <= -2 `proposed`, else
   `unknown`. Administrative orders are only `entered` or `unknown` (a comment
   stage copy is not called proposed unless its label says so), as the
   Commission's final order is normally posted without a label change.

A case whose page posts no order but only the signed "Agreement Containing Consent
Order" (its PDF carries the proposed Decision and Order) gets one row from the
latest agreement, with the signal `only_consent_agreement_posted` (-3) and status
`proposed`.

Modifications (`order_modification`) are attached to the rows they modify
(matching parties, else every row) as `modified_by`; earlier copies a row
replaces are in `supersedes`. Petitions are listed as `petitions`, and interim
orders (Order to Maintain Assets / Hold Separate) as `interim_orders`; neither
is ever the main order.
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

# weak signals alone (an ECF docket entry +1, dated after the complaint +1) stay `unknown`
ENTERED_AT, PROPOSED_AT = 3, -2

MONTHS = r"(?:January|February|March|April|May|June|July|August|September|October|November|December|Jan\.?|Feb\.?|Mar\.?|Apr\.?|Jun\.?|Jul\.?|Aug\.?|Sept?\.?|Oct\.?|Nov\.?|Dec\.?)"
_I = re.I

# label signals ---------------------------------------------------------------
L_PROPOSED = re.compile(r"[\[(]\s*proposed\s*[\])]|\bproposed\b", _I)
L_STIPULATION = re.compile(r"^(joint )?stipulation\b(?!\s+(signed|and final judgment))", _I)
L_EXHIBIT = re.compile(r"\b(exhibit|attachment)\b", _I)
L_ENTERED = re.compile(r"\(entered\)|\bas entered\b|\bentered\b(?! into)|as approved by|signed by (the )?(court|judge)"
                       r"|\bsigned\b", _I)
L_CNUMBER = re.compile(r"\bC-?\s?\d{4}\b")
FINAL_PRESS = re.compile(r"\bfinaliz|\bfinal (consent |administrative )?(order|approval)|approves? final|approved final"
                         r"|gives? final approval|\bmade final\b", _I)
# the respondent's signed agreement: dates the comment stage, never an order row itself
AGREEMENT = re.compile(r"^(\w+\s+)?agreement\b(?!.*\bstipulated\b)|agreement\b.{0,80}\bcontaining\b|consent agreement", _I)
DECISION_ORDER = re.compile(r"decision\s*and\s*order|\bfinal order\b|^order$|cease and desist", _I)

# text signals ----------------------------------------------------------------
T_ISSUED_DATE = re.compile(r"ISSUED:?[ \t]*" + MONTHS + r"[ \t]+\d{1,2},?[ \t]*(19|20)\d\d")
T_ISSUED_BLANK = re.compile(r"ISSUED:?[ \t_]*(\n|$)(?![ \t]*" + MONTHS + r")")
# a filled court date line; "I certify that on this 17th day of April" (service) does not count
# underscores around a filled-in value are the printed blank: "this ___23rd___day of ____August____, 2023"
T_DAY_FILLED = re.compile(r"(?:ORDERED|DATED|Dated|Entered|ENTERED|SIGNED|Signed)\b[^\n]{0,30}?(?:\b|(?<=_))(\d{1,2}(st|nd|rd|th)?|[^\s_]{1,8})"
                          r"[ \t_]*(?i:day)[ \t]*(?i:of)[ \t_]*" + MONTHS + r"[ \t_,]*(19|20)\d\d")
# a day number is printed even if OCR garbled the month: "SO ORDERED this 17thday of __M_ay___,, 2023."
T_DAY_NUMBER = re.compile(r"(?:ORDERED|DATED|Dated|ENTERED|Entered|SIGNED|Signed)\b[^\n]{0,30}?(?:\b|(?<=_))\d{1,2}(st|nd|rd|th)?[ \t_]*(?i:day)[ \t]*(?i:of)\b[^\n]{0,30}?(19|20)\d\d")
# "SO ORDERED. Dated: March 30, 2022" / "SO ORDERED. s/... Judge Date: 9/8/2022": a dated line after the court's
# ordering words, not crossing into the parties' "SO STIPULATED AND AGREED" signature blocks
T_SO_ORDERED_DATED = re.compile(r"SO ORDERED(?:(?!STIPULATED|AGREED|PLAINTIFF|DEFENDANT|COUNSEL|RESPECTFULLY)[\s\S]){0,300}?"
                                r"\b(?:Dated|Date|Signed|Entered)(?: on)?:?[ \t]*(?:" + MONTHS
                                + r"[ \t]+\d{1,2},?[ \t]*(19|20)\d\d|\d{1,2}/\d{1,2}/(19|20)?\d\d)\b", _I)
# a handwritten day that the text layer garbled: "SO ORDERED this j_ day of", "this DcAday of", "this 3() day of A/blf~"
T_DAY_HANDWRITTEN = re.compile(r"SO ORDERED,?[ \t]*this[ \t]*([^\n]{0,14}?)[ \t]*day[ \t]*of", _I)
# an electronic signature: "/s/ I. Leo Glasser, U.S. District Judge"
T_JUDGE_ESIGN = re.compile(r"(?:/s/|(?<![\w/])s/(?=[A-Z]))[^\n]{0,80}(\n[^\n]{0,80}){0,2}?\b(District|Magistrate|Circuit) Judge", _I)
T_DAY_BLANK = re.compile(r"(?:SO ORDERED|IT IS SO ORDERED|ORDERED|DATED|Dated|ENTERED|Entered|DONE AND ORDERED)"
                         r"[^\n]{0,40}?day[ \t]*of[ \t_]*,?[ \t_]*(19|20)?[\d_]{0,2}[ \t]*\.?[ \t]*(\n|$)", _I)
T_BLANK_DAY_SIMPLE = re.compile(r"\bthis[ \t_]*day[ \t]*of[ \t_]*,", _I)
T_DATED_BLANK_JUDGE = re.compile(r"\bDated:?[ \t_]*(,?[ \t]*(19|20)[\d_]{0,2})?[ \t]*\n(?:[^\n]{0,80}\n){0,6}?[^\n]*\bJudge\b", _I)
T_DATED_JUDGE = re.compile(r"\bDated:?[ \t]*" + MONTHS + r"[ \t]+\d{1,2},?[ \t]*(19|20)\d\d[^\n]*\n(?:[^\n]{0,80}\n){0,6}?[^\n]*\bJudge\b", _I)
T_CAPTION_PROPOSED = re.compile(r"[\[(]\s*PROPOSED\s*[\])]|^\s*PROPOSED\s+(STIPULATED|FINAL|ORDER|JUDGMENT|CONSENT)", re.M)
T_ECF = re.compile(r"Document[ \t]+(\d+)(-\d+)?[ \t]+(Filed|Entered)|Entered on [A-Z]{2,5} Docket")


def label_signals(label: str) -> list[tuple[str, int]]:
    s = label or ""
    out = []
    if L_PROPOSED.search(s):
        out.append(("label_proposed", -3))
    if L_STIPULATION.search(s):
        out.append(("label_stipulation", -2))
    if L_EXHIBIT.search(s) and not re.search(r"(including|with) (public )?(exhibit|attachment)", s, _I):
        out.append(("label_exhibit", -2))
    if L_ENTERED.search(s) and not L_PROPOSED.search(s):
        out.append(("label_entered", 3))
    if L_CNUMBER.search(s):
        out.append(("label_docket_c_number", 2))
    return out


def text_signals(text: str) -> list[tuple[str, int]]:
    """Cheap signals of issuance or entry in an order's extracted text."""
    if not text:
        return []
    out = []
    if T_ISSUED_DATE.search(text):
        out.append(("text_issued_date", 3))
    elif T_ISSUED_BLANK.search(text):
        out.append(("text_issued_blank", -1))
    # the dated line under "SO ORDERED" counts once: here, or below as a dated judge signature
    if T_DAY_FILLED.search(text) or T_DAY_NUMBER.search(text) \
            or (T_SO_ORDERED_DATED.search(text) and not T_DATED_JUDGE.search(text)):
        out.append(("text_so_ordered_dated", 3))
    elif any(re.sub(r"[_\s,.]", "", m.group(1)) for m in T_DAY_HANDWRITTEN.finditer(text)):
        out.append(("text_so_ordered_handwritten_day", 2))
    elif T_DAY_BLANK.search(text) or T_BLANK_DAY_SIMPLE.search(text):
        out.append(("text_so_ordered_blank", -2))
    if T_DATED_JUDGE.search(text):
        out.append(("text_dated_judge_signature", 2))
    elif T_DATED_BLANK_JUDGE.search(text):
        out.append(("text_dated_blank_above_judge", -2))
    if T_JUDGE_ESIGN.search(text):
        out.append(("text_judge_electronic_signature", 3))
    if T_CAPTION_PROPOSED.search(text[:4000]):
        out.append(("text_caption_proposed", -2))
    m = T_ECF.search(text[:3000])
    if m:
        if m.group(2):
            out.append(("text_ecf_attachment", -1))
        else:
            out.append(("text_ecf_docket_entry", 1))
    return out


# parties ---------------------------------------------------------------------
PARTIES = re.compile(r"\b(?:as to|against|with respect to|regarding)\b\s+(?!(the )?entry\b)(.+)$", _I)
PARTY_STOP = {"defendant", "defendants", "respondent", "respondents", "relief", "settling", "corporate",
              "individual", "individually", "and", "the", "inc", "llc", "corp", "corporation", "co",
              "ltd", "lp", "l", "p", "an", "a", "of", "as", "officer", "et", "al", "d", "b", "dba"}


COPY_MARKER = re.compile(r"entered|redacted|public|version|signed|proposed|pdf|seal|without signatures|including"
                         r"|exhibit|appendi|attachment|corrected|amended|modified|final", _I)
GENERIC_PREFIX = re.compile(r"^(final|modified|proposed|corrected|amended|commission|revised|\[[^\]]*\])$", _I)


def parties_note(label: str) -> str | None:
    """Which parties an order binds, from its label, or None when it reads as the whole case.

    Forms seen on ftc.gov: "... as to Defendant X", "... Against X", "Consent Judgment
    (Defendant X)", "Judgment and Permanent Injunction - X", "Google LLC Decision and Order".
    """
    raw = label or ""
    s = re.sub(r"\[[^\]]*\]", "", raw)
    s = re.sub(r"\(([^)]*)\)", lambda m: "" if COPY_MARKER.search(m.group(1)) else m.group(0), s)
    m = PARTIES.search(s)
    if m:
        return m.group(2).strip(" ,;:-") or None
    for par in re.findall(r"\(([^)]*)\)", s):
        if re.search(r"[A-Z]", par):
            return par.strip(" ,;:-") or None
    s = re.sub(r"\([^)]*\)", "", s)
    m = re.search(r"\s[-–]\s+([A-Z].+)$", s)
    if m:
        return m.group(1).strip(" ,;:-") or None
    m = re.match(r"^(.+?)\s+(?:final\s+|modified\s+)?decision and orders?\b", s.strip(), _I)
    if m and not GENERIC_PREFIX.match(m.group(1).strip()) \
            and not re.search(r"\b(appendix|exhibit|attachment|to|text of)\b", m.group(1), _I):
        return m.group(1).strip(" ,;:-")
    return None


def parties_key(note: str | None) -> str:
    if not note:
        return ""
    toks = re.findall(r"[a-z0-9]+", note.lower())
    toks = sorted({t for t in toks if t not in PARTY_STOP and len(t) > 1})
    return " ".join(toks)


CORE_STOP = {"proposed", "jointly", "stipulated", "stipulation", "exhibit", "attachment", "motion", "the", "and",
             "of", "for", "to", "as", "entry", "a", "an", "other", "relief", "redacted", "public", "version",
             "corrected", "amended", "final", "approved", "by", "entered", "signed", "court", "judge"}


def label_core(label: str) -> set[str]:
    """Words that name the instrument, without copy markers ("[Proposed]", "Exhibit A:", "(entered)")."""
    return set(label_core_words(label))


def label_core_words(label: str) -> list[str]:
    s = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", label or "")
    s = PARTIES.sub(" ", s)
    s = re.sub(r"\bas approved by\b.*$|\bexhibit\s+\w+\b", " ", s, flags=_I)
    return [t for t in re.findall(r"[a-z]+", s.lower()) if t not in CORE_STOP and len(t) > 1]


def same_instrument(a: str, b: str, threshold: float = 0.6) -> bool:
    ca, cb = label_core(a), label_core(b)
    if not ca or not cb:
        return True
    return len(ca & cb) / len(ca | cb) >= threshold


def same_parties(a: str, b: str, threshold: float = 0.7) -> bool:
    """Party keys that name the same defendants ("Antonio Lia" / "Antonio “Tony” Lia")."""
    if a == b:
        return True
    sa, sb = set(a.split()), set(b.split())
    if not sa or not sb:
        return False
    return len(sa & sb) / len(sa | sb) >= threshold


def short_slug(s: str, n: int = 40) -> str:
    s = re.sub(r"\b(defendants?|respondents?|relief)\b", " ", (s or "").lower())
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:n].rstrip("-") or "order"


# forum -----------------------------------------------------------------------
def forum_guess(case: dict, docs: list[dict], text: str) -> tuple[str, str]:
    t = text or ""
    if re.search(r"UNITED STATES DISTRICT COURT|Document[ \t]+\d+(-\d+)?[ \t]+Filed|Entered on [A-Z]{2,5} Docket", t[:6000], _I):
        return "federal_court", "text names a district court or shows an ECF header"
    if re.search(r"UNITED STATES OF AMERICA\s*\n?\s*(BEFORE THE )?FEDERAL TRADE COMMISSION|By the Commission|DOCKET NO\.?\s*C-?\d", t, _I):
        return "administrative", "text is a Commission order (caption, docket C-number or 'By the Commission')"
    if case.get("civil_action_numbers") or case.get("federal_courts"):
        return "federal_court", "case lists a civil action number or federal court"
    if any(re.search(r"stipulated|judgment|consent decree|permanent injunction", d["label"], _I) for d in docs):
        return "federal_court", "label names a court instrument (stipulated order, judgment, decree)"
    if (case.get("type_of_action") or "").startswith("Federal"):
        return "federal_court", "case type of action is Federal"
    if (case.get("type_of_action") or "").startswith("Administrative") or case.get("docket_numbers"):
        return "administrative", "case type of action is Administrative"
    return "unknown", "no signal"


# selection -------------------------------------------------------------------
def _read_text(rec: dict | None, root: str = ".") -> str:
    if not rec or not rec.get("text_path"):
        return ""
    p = os.path.join(root, rec["text_path"])
    if not os.path.exists(p):
        return ""
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()


def score_candidate(d: dict, ctx: dict, text: str) -> list[tuple[str, int]]:
    sig = label_signals(d["label"])
    date = d.get("timeline_date") or ""
    if ctx["forum"] == "administrative":
        if ctx["final_press_dates"] and date in ctx["final_press_dates"]:
            sig.append(("timeline_final_approval_press_release", 3))
        if ctx["agreement_date"] and date:
            if date > ctx["agreement_date"]:
                sig.append(("timeline_after_consent_agreement", 2))
            elif date == ctx["agreement_date"]:
                sig.append(("timeline_same_date_as_consent_agreement", -2))
    else:
        if ctx["complaint_date"] and date and date > ctx["complaint_date"]:
            sig.append(("timeline_after_complaint", 1))
    sig += text_signals(text)
    return sig


def status_from(score: int, forum: str, signals: list[tuple[str, int]]) -> str:
    if score >= ENTERED_AT:
        return "entered"
    if score <= PROPOSED_AT:
        if forum == "administrative" and not any(n in ("label_proposed", "only_consent_agreement_posted")
                                                 for n, _ in signals):
            return "unknown"
        return "proposed"
    return "unknown"


def _case_context(case: dict, docs: list[dict]) -> dict:
    final_press = set()
    for e in case.get("timeline", []):
        if any(FINAL_PRESS.search(p.get("title", "")) for p in e.get("press_releases", [])):
            final_press.add(e.get("date"))
        if e.get("note") and FINAL_PRESS.search(e["note"]):
            final_press.add(e.get("date"))
    agreements = sorted(d["timeline_date"] for d in docs if d.get("timeline_date")
                        and AGREEMENT.search(d["label"]))
    complaints = sorted(d["timeline_date"] for d in docs if d["kind"] == "complaint" and d.get("timeline_date"))
    return {"final_press_dates": final_press, "agreement_date": agreements[0] if agreements else None,
            "complaint_date": complaints[0] if complaints else None}


def _brief(d: dict) -> dict:
    return {"doc_id": d["doc_id"], "label": d["label"], "date": d.get("timeline_date"), "url": d["url"]}


def case_orders(case: dict, docs_index: dict, read_text=None) -> list[dict]:
    """Rows for one parsed case. docs_index maps doc_id -> docs.jsonl record."""
    read_text = read_text or (lambda rec: _read_text(rec))
    docs = case_documents(case)
    cands = [d for d in docs if d["kind"] in ("order", "proposed_order")
             and not AGREEMENT.search(d["label"])]
    agreement_only = False
    if not cands:
        # the case page posts only the signed consent agreement, whose PDF carries the proposed
        # Decision and Order: one row, always `proposed`
        cands = [d for d in docs if d["kind"] == "proposed_order" and AGREEMENT.search(d["label"])]
        agreement_only = bool(cands)
    if not cands:
        return []
    ctx = _case_context(case, docs)
    texts = {d["doc_id"]: read_text(docs_index.get(d["doc_id"])) for d in cands}
    # one forum for the case, from the best text available
    sample = next((texts[d["doc_id"]] for d in sorted(cands, key=lambda d: d.get("timeline_date") or "", reverse=True)
                   if texts[d["doc_id"]]), "")
    forum, forum_reason = forum_guess(case, cands, sample)
    ctx["forum"] = forum

    # group copies of one instrument: same parties; in federal cases also a similar label
    # (a case can hold a 2010 injunction and a 2022 stipulated money judgment for the same parties)
    groups: dict[str, list[dict]] = {}
    for d in sorted(cands, key=lambda d: (d.get("timeline_date") or "", d["doc_id"])):
        pk = parties_key(parties_note(d["label"]))
        key = None
        for k, members in groups.items():
            if not same_parties(k.split("|")[0], pk):
                continue
            pk = k.split("|")[0]
            # a named party group is one instrument; whole-case labels also need a similar label
            if forum == "administrative" or pk or any(same_instrument(d["label"], m["label"]) for m in members):
                key = k
                break
        if key is None:
            key = f"{pk}|{sum(1 for k in groups if k.split('|')[0] == pk)}"
        groups.setdefault(key, []).append(d)

    picked = []
    for key, members in groups.items():
        scored = []
        for d in members:
            sig = score_candidate(d, ctx, texts[d["doc_id"]])
            if agreement_only:
                # dates relative to the agreement say nothing when the candidate is the agreement
                sig = [("only_consent_agreement_posted", -3)] + [x for x in sig if "consent_agreement" not in x[0]]
            scored.append((d, sig, sum(w for _, w in sig)))
        if forum == "administrative":
            def rank(x):
                d, _, sc = x
                return (bool(DECISION_ORDER.search(d["label"])) or d["kind"] == "order",
                        d.get("timeline_date") or "", sc, d["kind"] == "order")
        else:
            def rank(x):
                d, _, sc = x
                rec = docs_index.get(d["doc_id"]) or {}
                return (sc, d.get("timeline_date") or "", d["kind"] == "order",
                        bool(rec.get("text_path")) and not rec.get("needs_ocr"))
        scored.sort(key=rank, reverse=True)
        best, sig, sc = scored[0]
        status = "proposed" if agreement_only else status_from(sc, forum, sig)
        reason = (f"{forum}: picked from {len(members)} candidate(s) in this party group; "
                  + ("latest-dated Decision and Order" if forum == "administrative" else "highest score")
                  + f"; score {sc:+d} ({', '.join(f'{n} {w:+d}' for n, w in sig) or 'no signals'}) -> {status}")
        others = [x[0] for x in scored[1:]]
        readable = None
        brec = docs_index.get(best["doc_id"]) or {}
        if not brec.get("text_path") or brec.get("needs_ocr"):
            for d, sig2, s2 in scored[1:]:
                r2 = docs_index.get(d["doc_id"]) or {}
                if r2.get("status") == "ok" and r2.get("text_path") and not r2.get("needs_ocr"):
                    readable = {"doc_id": d["doc_id"], "label": d["label"], "text_path": r2["text_path"],
                                "sha256": r2.get("sha256"), "score": s2,
                                "status": status_from(s2, forum, sig2)}
                    break
        picked.append({"key": key, "pk": key.split("|")[0], "doc": best, "readable": readable, "signals": sig, "score": sc, "status": status,
                       "reason": reason, "others": others,
                       "candidates": [{"doc_id": d["doc_id"], "score": s, "kind": d["kind"]} for d, _, s in scored]})

    # the main instrument (keeps the bare id): the whole-case group, else the earliest dated
    picked.sort(key=lambda p: (p["pk"] != "", p["doc"].get("timeline_date") or "9999", p["doc"]["doc_id"]))
    mods = [d for d in docs if d["kind"] == "order_modification"]
    petitions = [d for d in docs if d["kind"] == "petition"]
    interim = [d for d in docs if d["kind"] == "interim_order"]
    rows, used = [], set()
    for i, p in enumerate(picked):
        d = p["doc"]
        note = parties_note(d["label"])
        if i == 0:
            oid = f"ftc-{case['slug']}"
        else:
            suffix = short_slug(note) if note else short_slug(" ".join(dict.fromkeys(label_core_words(d["label"]))), 30)
            oid = f"ftc-{case['slug']}--{suffix}"
            if oid in used:
                oid = f"{oid}-{i + 1}"
        used.add(oid)
        rec = docs_index.get(d["doc_id"]) or {}

        def applies(x):
            k = parties_key(parties_note(x["label"]))
            return not k or same_parties(k, p["pk"]) or len(picked) == 1
        my_mods = [m for m in mods if applies(m)]
        rows.append({
            "order_id": oid,
            "slug": case["slug"],
            "title": case.get("title"),
            "case_last_updated": case.get("last_updated"),
            "forum": forum,
            "forum_reason": forum_reason,
            "doc_id": d["doc_id"],
            "kind": d["kind"],
            "label": d["label"],
            "url": d["url"],
            "timeline_date": d.get("timeline_date"),
            "status": p["status"],
            "score": p["score"],
            "signals": [{"name": n, "weight": w} for n, w in p["signals"]],
            "parties_note": note,
            "supersedes": [_brief(o) for o in p["others"]
                           if (o.get("timeline_date") or "") < (d.get("timeline_date") or "")],
            "other_copies": [_brief(o) for o in p["others"]
                             if (o.get("timeline_date") or "") >= (d.get("timeline_date") or "")],
            "modified_by": sorted((_brief(m) for m in my_mods), key=lambda b: b["date"] or ""),
            "petitions": [m["doc_id"] for m in petitions if applies(m)],
            "interim_orders": [_brief(m) for m in interim],
            "download_status": rec.get("status"),
            "sha256": rec.get("sha256"),
            "needs_ocr": bool(rec.get("needs_ocr")) if rec else None,
            "text_path": rec.get("text_path") if rec.get("status") == "ok" else None,
            "text_chars": rec.get("text_chars"),
            "readable_copy": p["readable"],
            "selection_reason": p["reason"],
            "candidates": p["candidates"],
        })
    return rows


def build(case_dir: str, docs_path: str, date_from: str = "", root: str = ".") -> list[dict]:
    docs_index = {r["doc_id"]: r for r in read_jsonl(docs_path)}
    rows = []
    for f in sorted(os.listdir(case_dir)):
        if not f.endswith(".json"):
            continue
        with open(os.path.join(case_dir, f), encoding="utf-8") as fh:
            case = json.load(fh)
        if date_from and (case.get("last_updated") or "") < date_from:
            continue
        rows += case_orders(case, docs_index, lambda rec: _read_text(rec, root))
    return rows


def summary(rows: list[dict]) -> dict:
    return {"rows": len(rows), "cases": len({r["slug"] for r in rows}),
            "by_status": dict(Counter(r["status"] for r in rows)),
            "by_forum": dict(Counter(r["forum"] for r in rows)),
            "by_status_forum": dict(Counter(f"{r['forum']}/{r['status']}" for r in rows)),
            "with_text": sum(1 for r in rows if r["text_path"] and not r["needs_ocr"]),
            "needs_ocr": sum(1 for r in rows if r["needs_ocr"]),
            "not_downloaded": sum(1 for r in rows if r["download_status"] != "ok")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date-from", default="", help="only cases with last_updated on or after (YYYY-MM-DD)")
    ap.add_argument("--out", default=os.path.join(src_dir(), "orders.jsonl"))
    a = ap.parse_args(argv)
    rows = build(os.path.join(src_dir(), "cases"), os.path.join(src_dir(), "docs.jsonl"), a.date_from)
    changed = write_if_changed(a.out, jsonl_text(rows))
    print(dumps(dict(summary(rows), changed=changed, out=a.out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
