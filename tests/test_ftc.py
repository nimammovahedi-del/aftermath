import io
import json
import os
import urllib.error

import pytest

from pipeline import fetch, ftc_case, ftc_docs, ftc_index
from pipeline.ftc_docs import classify

FX = os.path.join(os.path.dirname(__file__), "fixtures")
CASES = "https://www.ftc.gov/legal-library/browse/cases-proceedings/"


def fx(name):
    with open(os.path.join(FX, name), "rb") as f:
        return f.read()


# --- listing -------------------------------------------------------------------
def test_listing_first_page():
    p = ftc_index.parse_listing(fx("ftc_list0.html"))
    assert p["has_next"] and p["total"] == 6131
    assert len(p["rows"]) == 6 and p["skipped"] == 1  # a commissioner statement is skipped
    r = p["rows"][0]
    assert r == {
        "slug": "2610091-berettaruger", "url": CASES + "2610091-berettaruger",
        "title": "Beretta/Ruger", "type_of_action": "Administrative", "last_updated": "2026-11-25",
        "matter_numbers": ["2610091"], "docket_numbers": ["C4842"], "case_status": "Pending",
        "summary": r["summary"]}
    assert r["summary"].startswith("The Federal Trade Commission took action")
    assert "\n\n" in r["summary"]  # two paragraphs kept apart
    northrop = p["rows"][1]
    assert northrop["matter_numbers"] == ["181 0005", "C-4652"] and northrop["case_status"] is None


def test_listing_last_page_stops():
    p = ftc_index.parse_listing(fx("ftc_list_last.html"))
    assert not p["has_next"] and p["rows"] == [] and p["skipped"] == 4


class FakeFetcher:
    def __init__(self, pages):
        self.pages = pages
        self.urls = []

    def get(self, url, use_cache=True, max_age=None):
        self.urls.append(url)
        return fetch.Response(url=url, status=200, body=self.pages[url])


def test_crawl_stops_sorts_and_is_stable(tmp_path):
    pages = {ftc_index.page_url(0): fx("ftc_list0.html"), ftc_index.page_url(1): fx("ftc_list_last.html")}
    ff = FakeFetcher(pages)
    res = ftc_index.crawl(ff, str(tmp_path), deadline=1e12)
    assert res == {"complete": True, "cases": 6, "pages": 2}
    assert ff.urls == [ftc_index.LIST_URL, ftc_index.LIST_URL + "?page=1"]
    assert all("items_per_page" not in u for u in ff.urls)  # disallowed by robots.txt
    text1 = (tmp_path / "cases.jsonl").read_text()
    slugs = [json.loads(line)["slug"] for line in text1.splitlines()]
    assert slugs == sorted(slugs)
    meta1 = (tmp_path / "index_meta.json").read_text()
    ftc_index.crawl(FakeFetcher(pages), str(tmp_path), deadline=1e12)
    assert (tmp_path / "cases.jsonl").read_text() == text1
    assert (tmp_path / "index_meta.json").read_text().split("crawl_started_at")[1] == meta1.split("crawl_started_at")[1]


def test_crawl_resumes_after_time_budget(tmp_path):
    pages = {ftc_index.page_url(0): fx("ftc_list0.html"), ftc_index.page_url(1): fx("ftc_list_last.html")}
    import time as _t
    # budget already spent: nothing fetched, state saved
    res = ftc_index.crawl(FakeFetcher(pages), str(tmp_path), deadline=_t.time() - 1)
    assert res["complete"] is False and (tmp_path / "index_state.json").exists()
    assert not (tmp_path / "cases.jsonl").exists()
    res = ftc_index.crawl(FakeFetcher(pages), str(tmp_path), deadline=1e12)
    assert res["complete"] and not (tmp_path / "index_state.json").exists()


# --- case pages ----------------------------------------------------------------
def test_case_admin_consent():
    c = ftc_case.parse_case(fx("ftc_case_beretta.html"), CASES + "2610091-berettaruger")
    assert c["title"] == "Beretta/Ruger"
    assert c["long_title"] == "In the Matter of Beretta Holding S.A., a privately held corporation"
    assert c["enforcement_types"] == ["Part 2 Consents"]
    assert c["docket_numbers"] == ["C4842"] and c["matter_numbers"] == ["2610091"]
    assert c["case_status"] == "Pending" and c["last_updated"] == "2026-11-25"
    assert "Merger" in c["tags"]
    assert [t["date"] for t in c["timeline"]] == ["2026-11-25", "2026-09-16"]
    d = c["timeline"][0]["documents"][1]
    assert d == {"label": "Final Decision and Order",
                 "url": "https://www.ftc.gov/system/files/ftc_gov/pdf/2610091c4842berettarugerfinalorder.pdf",
                 "size": "155.95 KB"}
    pr = c["timeline"][0]["press_releases"][0]
    assert pr["url"].startswith("https://www.ftc.gov/news-events/news/press-releases/2026/11/")


def test_case_federal():
    c = ftc_case.parse_case(fx("ftc_case_progress.html"), CASES + "2423073-progress-residential-llc")
    assert c["civil_action_numbers"] == ["1:26-cv-06782-VMC"]
    assert c["federal_courts"] == ["Northern District of Georgia"]
    assert c["enforcement_types"] == ["Federal Injunctions"]
    labels = [d["label"] for d in c["timeline"][0]["documents"]]
    assert labels[1] == "Stipulated Order for Permanent Injunction, Monetary Judgment, and Other Relief"


def test_case_link_files_and_modification():
    c = ftc_case.parse_case(fx("ftc_case_northrop.html"), CASES + "181-0005-c-4652-northrop-grumman-orbital-atk-matter")
    assert len(c["timeline"]) == 5
    fr = c["timeline"][3]["documents"][0]
    assert fr["link"] is True and fr["size"] is None and fr["url"].endswith("northrop_published_analysis_frn_6-14-18.pdf")
    kinds = {d["label"]: d["kind"] for d in ftc_docs.case_documents(dict(c, slug="n"))}
    assert kinds["Commission Order Modifying Order"] == "order_modification"
    assert kinds["Petition of Northrop Grumman to Reopen and Set Aside Decision and Order"] == "petition"
    assert kinds["Modified Decision and Order [Redacted Public Version]"] == "order"
    assert kinds["Agreement Containing Consent Order"] == "proposed_order"
    assert kinds["Statement of the Bureau of Competition"] == "other"


def test_case_documents_dedupe_and_stable_ids():
    c = ftc_case.parse_case(fx("ftc_case_shein.html"), CASES + "shein")
    docs = ftc_docs.case_documents(c)
    assert [d["kind"] for d in docs] == ["complaint", "proposed_order"]
    again = ftc_docs.case_documents(ftc_case.parse_case(fx("ftc_case_shein.html"), CASES + "shein"))
    assert [d["doc_id"] for d in docs] == [d["doc_id"] for d in again]
    assert docs[1]["doc_id"].split("-", 1)[1].startswith("proposed-stipulated-order-for-permanent")


# --- classifier ----------------------------------------------------------------
@pytest.mark.parametrize("label,kind", [
    ("Decision and Order", "order"),
    ("Final Decision and Order", "order"),
    ("Decision and Order [Public Version]", "order"),
    ("Final Order", "order"),
    ("Stipulated Order for Permanent Injunction, Monetary Judgment, and Other Relief", "order"),
    ("Stipulated Order for Civil Penalties, Permanent Injunction and Other Relief", "order"),
    ("Stipulated Final Judgment", "order"),
    ("Consent Decree", "order"),
    ("Final Judgment and Order for Permanent Injunction", "order"),
    ("Order for Permanent Injunction and Monetary Judgment as to Defendant John Doe", "order"),
    ("Commission Order Modifying Order", "order_modification"),
    ("Order Reopening and Setting Aside Order", "order_modification"),
    ("Order Granting Petition to Reopen and Modify", "order_modification"),
    ("Petition of Northrop Grumman to Reopen and Set Aside Decision and Order", "petition"),
    ("Request to Reopen and Modify Order", "petition"),
    ("Agreement Containing Consent Order", "proposed_order"),
    ("Agreement Containing Consent Orders", "proposed_order"),
    ("Proposed Stipulated Order For Permanent Injunction, Monetary Judgment, and Other Relief", "proposed_order"),
    ("Complaint", "complaint"),
    ("Final Complaint", "complaint"),
    ("Complaint for Permanent Injunction, Monetary Judgment, and Other Relief", "complaint"),
    ("Analysis of Agreement Containing Consent Order to Aid Public Comment", "analysis"),
    ("Federal Register Notice Containing Analysis to Aid Public Comment", "analysis"),
    ("Letters to Commenters", "comment_letters"),
    ("Letter to Commenter Guns Down America", "comment_letters"),
    ("Statement of the Bureau of Competition", "other"),
    ("Temporary Restraining Order", "other"),
    ("Stipulated Preliminary Injunction", "other"),
    ("Order Denying Petition to Reopen", "other"),
    ("Order Withdrawing Matter from Adjudication", "other"),
    ("Order Approving Divestiture", "other"),
    ("Petition to Quash Civil Investigative Demand", "other"),
    ("", "other"),
    ("Decision andOrder", "order"),
    ("Decision and Order [Including Exhibits A-D]", "order"),
    ("Exhibit A", "other"),
    ("Order Attachment A – The Telemarketing Sales Rule", "other"),
    ("Order To Maintain Assets [Redacted Public Version]", "interim_order"),
    ("Order to Hold Separate and Maintain Assets (Public Record Version)", "interim_order"),
    ("Order toMaintain Assets", "interim_order"),
    ("Stipulated Interim Order", "interim_order"),
    ("Interim Monitor Agreement", "other"),
    ("Stipulation as to Entry of Order for Permanent Injunction, Civil Penalty Judgment, and Other Relief", "proposed_order"),
    ("Stipulation", "other"),
    ("Stipulation re Order for Permanent Injunction and Monetary Judgment against Scot Stepek", "proposed_order"),
    ("Stipulation to Enter Order for Permanent Injunction and Monetary Judgment", "proposed_order"),
    ("Joint Stipulation for Order for Permanent Injunction, Monetary Judgment, Civil Penalty Judgment", "proposed_order"),
    ("Stipulation Signed by the Court", "order"),
    ("Stipulated Final Judgment, Order for Compensatory Contempt Relief, and Supplemental Order for Permanent Injunction", "order_modification"),
    ("[Proposed] Stipulated Order Resolving FTC’s Allegations of Contempt and Modifying Stipulated Final Judgment and Order", "order_modification"),
    ("Stipulation to Amend Complaint Pursuant to FRCP 15(a)(2); Proposed Order", "other"),
    ("Order Holding Andris Pukke and Peter Baker in Contempt of Court", "other"),
    ("Order Modifying Fifth Revised Scheduling Order", "other"),
    ("Order Modifying Preliminary Injunction", "other"),
    ("Commission Order Extending Time Period for Issuing Final Decision and Order", "other"),
    ("Stipulated Order to Extend Deadlines", "other"),
    ("Administrative Law Judge's Order Entering Stipulations", "other"),
    ("Order Granting Summary Judgment", "other"),
    ("Federal Trade Commission’s Reply in Support of Partial Summary Judgment on Qualcomm’s Standard", "other"),
    ("Plaintiff Federal Trade Commission’s Complaint for Permanent Injunction and Other Equitable Relief", "complaint"),
    ("[Proposed] First Amended Complaint for Permanent Injunction and Other Equitable Relief", "complaint"),
    ("Respondent's Proposed Order", "other"),
    ("Stipulation and Proposed Order to Dismiss PartnerWeekly, LLC Without Prejudice", "other"),
    ("Proposed Order on Non-Parties' Motions for In Camera Treatment", "other"),
    ("Stipulation For Entry Of Consent Order Compelling Compliance With Civil Investigative Demand", "other"),
    ("Stipulated Order Regarding Residual Payouts of Consumer Redress Fund [Entered by the Court]", "other"),
    ("Stipulated Order Transferring Assets and Partially Modifying the Court’s Orders at Docket 12", "order_modification"),
    ("Google LLC Decision and Order", "order"),
    ("Motion in Opposition to Respondent's Request to Reopen the Record to Admit Additional Exhibits", "other"),
    ("Consent Judgment (Defendant John Lucidi)", "order"),
    ("Joint Motion for Entry of Stipulated Order for Permanent Injunction and Equitable Monetary Relief", "other"),
    ("Exhibit A: Jointly Proposed Stipulated Order for Permanent Injunction, Civil Penalty Judgment, and Other Relief", "proposed_order"),
    ("Motion Exhibit A – (Proposed) Stipulated Final Judgment and Permanent Injunction Against Help the Vets, Inc.", "proposed_order"),
    ("[Proposed] Stipulated Order For Permanent Injunction As To Teikoku Pharma USA, Inc. [Exhibit 1 to the Joint Motion]", "proposed_order"),
    ("Stipulated [Proposed] Order for Permanent Injunction and Other Equitable Relief", "proposed_order"),
    ("Federal Register Notice Containing Proposed Consent Agreement", "other"),
    ("Commission Letter Approving Proposed Divestiture of Three Former Cardinal Nuclear Pharmacies", "other"),
    ("Petition of Cardinal Health, Inc. for Approval of Proposed Divestiture", "other"),
    ("Protective Order Governing Confidential Material", "other"),
    ("(Unsealed) Complaint for Permanent Injunction and Other Equitable Relief", "complaint"),
    ("United States’ Explanation of Consent Decree Procedures", "other"),
    ("Order of United States Court of Appeals for the Eleventh Circuit Affirming Judgment of the District Court", "other"),
    # a party name must not trip a procedural word
    ("Stipulated Final Judgment and Order for Permanent Injunction as to Defendants Crystal Ewing, David Ewing, "
     "Consumer Direct Enterprises, LLC, Top Choice, Inc., Classic Productions, LLC, and Response Processing, LLC", "order"),
    ("Decision and Orders as to Residual Pumpkin Entity LLC and Planet Art LLC", "order"),
    ("Order Granting Summary Judgment as to Defendant Jones", "other"),
    ("Temporary Restraining Order against Response Processing, LLC", "other"),
    ("Order Denying Motion to Dismiss as to Defendant Smith", "other"),
])
def test_classify(label, kind):
    assert classify(label) == kind


# --- fetcher -------------------------------------------------------------------
class FakeResp(io.BytesIO):
    def __init__(self, body, status=200, headers=None):
        super().__init__(body)
        self.status = status
        self.headers = _Headers(headers or {})

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Headers(dict):
    def items(self):
        return list(super().items())


def test_fetcher_retries_429_then_caches(tmp_path):
    calls, sleeps = [], []

    def opener(req, timeout):
        calls.append(req)
        if len(calls) == 1:
            raise urllib.error.HTTPError(req.full_url, 429, "busy", _Headers({"Retry-After": "7"}), io.BytesIO(b""))
        return FakeResp(b"%PDF-1.4 x", headers={"Last-Modified": "Wed, 25 Nov 2026 10:00:00 GMT"})

    f = fetch.Fetcher(cache_dir=str(tmp_path), opener=opener, sleep=sleeps.append, backoff=1, log=lambda *a: None)
    r = f.get("https://www.ftc.gov/system/files/a.pdf")
    assert r.status == 200 and r.body.startswith(b"%PDF") and not r.from_cache
    assert calls[0].get_header("User-agent") == fetch.USER_AGENT
    assert 7 in sleeps  # Retry-After honoured
    assert fetch.http_date_to_iso(r.header("last-modified")) == "2026-11-25T10:00:00Z"
    r2 = f.get("https://www.ftc.gov/system/files/a.pdf")
    assert r2.from_cache and len(calls) == 2


def test_fetcher_per_host_delay(tmp_path):
    sleeps = []
    f = fetch.Fetcher(cache_dir=str(tmp_path), opener=lambda req, timeout: FakeResp(b"ok"),
                      sleep=sleeps.append, log=lambda *a: None)
    f.get("https://www.ftc.gov/a", use_cache=False)
    f.get("https://www.ftc.gov/b", use_cache=False)
    assert sleeps and 4.5 < sleeps[-1] <= 5.0


def test_fetcher_returns_404_without_retry(tmp_path):
    calls = []

    def opener(req, timeout):
        calls.append(1)
        raise urllib.error.HTTPError(req.full_url, 404, "nf", _Headers({}), io.BytesIO(b""))

    f = fetch.Fetcher(cache_dir=str(tmp_path), opener=opener, sleep=lambda s: None, log=lambda *a: None)
    assert f.get("https://x.example/a").status == 404 and len(calls) == 1


# --- PDF text ------------------------------------------------------------------
def make_pdf(pages):
    """A minimal valid PDF with one line of Helvetica text per page ('' = blank page)."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None,
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode() if text else b""
        objs.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                    f"/Resources << /Font << /F1 3 0 R >> >> /Contents {len(objs)} 0 R >>")
        kids.append(len(objs))
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>"
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for i, o in enumerate(objs, 1):
        offsets.append(out.tell())
        body = o if isinstance(o, bytes) else o.encode()
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def test_process_doc_text_and_ocr_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(ftc_docs, "DATA_DIR", str(tmp_path))
    line = "IT IS ORDERED that Respondent shall divest the Assets within ten days. " * 4
    good = make_pdf([line, line])
    scan = make_pdf(["", "", ""])

    class F:
        def get(self, url, use_cache=True):
            body = good if url.endswith("good.pdf") else scan
            return fetch.Response(url=url, status=200, body=body, fetched_at="2026-11-28T00:00:00Z",
                                  headers={"Content-Type": "application/pdf",
                                           "Last-Modified": "Tue, 01 Sep 2026 12:00:00 GMT"})

    base = {"case_slug": "acme", "label": "Decision and Order", "kind": "order", "timeline_date": "2026-09-01"}
    rec = ftc_docs.process_doc(F(), dict(base, doc_id="aaa-decision-and-order", url="https://www.ftc.gov/good.pdf"))
    assert rec["status"] == "ok" and rec["pages"] == 2 and rec["needs_ocr"] is False
    assert rec["http_last_modified"] == "2026-09-01T12:00:00Z" and len(rec["sha256"]) == 64
    text = open(os.path.join(str(tmp_path), "text", "ftc", "acme", "aaa-decision-and-order.txt")).read()
    assert text.count("\f") == 1 and "IT IS ORDERED" in text
    rec2 = ftc_docs.process_doc(F(), dict(base, doc_id="bbb-scan", url="https://www.ftc.gov/scan.pdf"))
    assert rec2["status"] == "ok" and rec2["needs_ocr"] is True and rec2["text_path"] is None


def test_primary_order_prefers_latest_final():
    from pipeline.ftc_testset import primary_order
    c = ftc_case.parse_case(fx("ftc_case_beretta.html"), CASES + "2610091-berettaruger")
    po = primary_order(ftc_docs.case_documents(c))
    assert po["label"] == "Final Decision and Order" and po["timeline_date"] == "2026-11-25"
    c = ftc_case.parse_case(fx("ftc_case_shein.html"), CASES + "shein")
    assert primary_order(ftc_docs.case_documents(c)) is None  # only a proposed order so far


def test_cases_run_skips_current_files(tmp_path):
    html = fx("ftc_case_shein.html")
    url = CASES + "shein"
    rows = [{"slug": "shein", "url": url, "last_updated": None}]
    c = ftc_case.parse_case(html, url)
    rows[0]["last_updated"] = c["last_updated"]
    ff = FakeFetcher({url: html})
    s1 = ftc_case.run(ff, rows, str(tmp_path), deadline=1e12, log=lambda *a: None, skip_current=True)
    assert s1["parsed"] == 1 and len(ff.urls) == 1
    s2 = ftc_case.run(ff, rows, str(tmp_path), deadline=1e12, log=lambda *a: None, skip_current=True)
    assert s2["parsed"] == 0 and s2["skipped_current"] == 1 and len(ff.urls) == 1
    rows[0]["last_updated"] = "2099-01-01"  # FTC updated the case: fetch again
    s3 = ftc_case.run(ff, rows, str(tmp_path), deadline=1e12, log=lambda *a: None, skip_current=True)
    assert s3["parsed"] == 1 and len(ff.urls) == 2


def test_select_cases_date_from():
    idx = [{"slug": "a", "last_updated": "2020-12-31"}, {"slug": "b", "last_updated": "2021-01-01"}]
    assert [r["slug"] for r in ftc_case.select_cases(idx, filt={"date_from": "2021-01-01"})] == ["b"]


def _with_pager(html: bytes, href: str) -> bytes:
    marker = b'view-case-timeline-node view-id-case_timeline_node'
    i = html.index(marker)
    j = html.index(b">", i) + 1
    pager = f'<nav class="pager"><a rel="next" href="{href}">Next</a></nav>'.encode()
    return html[:j] + pager + html[j:]


PAGE2 = (b'<html><body><div class="view-case-timeline-node"><article class="node--type-case-timeline-item">'
         b'<div class="field--name-field-date"><time datetime="2001-01-01T12:00:00Z">Jan 1</time></div>'
         b'</article></div></body></html>')


def test_case_timeline_pager_followed_and_incomplete_marked():
    url = CASES + "shein"
    page1 = _with_pager(fx("ftc_case_shein.html"), "?page=1")
    one = ftc_case.parse_case(fx("ftc_case_shein.html"), url)
    ff = FakeFetcher({url: page1, url + "?page=1": PAGE2})
    c = ftc_case.fetch_case(ff, url, log=lambda *a: None)
    assert ff.urls == [url, url + "?page=1"]
    assert len(c["timeline"]) == len(one["timeline"]) + 1 and c["timeline"][-1]["date"] == "2001-01-01"
    assert "timeline_incomplete" not in c and "timeline_next" not in c

    class Fail(FakeFetcher):
        def get(self, u, use_cache=True, max_age=None):
            if u.endswith("page=1"):
                self.urls.append(u)
                return fetch.Response(url=u, status=500, body=b"")
            return super().get(u, use_cache, max_age)
    c2 = ftc_case.fetch_case(Fail({url: page1}), url, log=lambda *a: None)
    assert c2["timeline_incomplete"] is True and len(c2["timeline"]) == len(one["timeline"])


def test_extract_html_text():
    from pipeline.ftc_docs import extract_html_text
    html = (b"<html><head><title>x</title><style>p{}</style></head><body><script>var a=1;</script>"
            b"<h1>STIPULATED FINAL JUDGMENT</h1><p>IT IS ORDERED that Defendant<b>s</b>&nbsp;shall not<br>misrepresent.</p>"
            b"<p>SO ORDERED this 5th day of October, 1999.</p></body></html>")
    t = extract_html_text(html)
    assert "var a" not in t and "p{}" not in t
    assert t.startswith("STIPULATED FINAL JUDGMENT\n")
    assert "IT IS ORDERED that Defendants shall not\nmisrepresent." in t
    assert t.endswith("SO ORDERED this 5th day of October, 1999.\n")
    assert "47 U.S.C. \u00a7 228(c)" in extract_html_text(b"<html><body><p>47 U.S.C. \xa7 228(c)</p></body></html>")
