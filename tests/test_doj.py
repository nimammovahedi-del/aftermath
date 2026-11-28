import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from netfake import FakeNet
from pipeline import fr_doj as fd
from pipeline.fetch import Fetcher

FIX = Path(__file__).parent / "fixtures" / "doj"


def test_notice_kind_rules():
    k = fd.notice_kind
    assert k("United States v. Acme, Inc.; Proposed Final Judgment and Competitive Impact Statement") == "pfj_cis"
    assert k("United States v. Acme; Competitive Impact Statement") == "pfj_cis"
    assert k("United States, et al. v. OhioHealth Corporation; Amended Response to Public Comments on the "
             "Proposed Final Judgment") == "response_to_comments"
    assert k("United States v. Acme; Public Comments and Response on Proposed Final Judgment") == "response_to_comments"
    assert k("United States v. Microsoft Corp.; Proposed Modification of Final Judgment") == "modification"
    assert k("United States v. Acme; Proposed Termination of Final Judgment") == "termination"
    assert k("United States v. Acme; Notice of Motion") == "other_case_notice"
    assert k("Notice Pursuant to the National Cooperative Research and Production Act of 1993-Rust Foundation") == "ncrpa"
    assert k("Notice Pursuant to the National Cooperative Research and Production Act of 1993-Final Judgment Group") == "ncrpa"
    assert k("Antitrust Division Business Review Meeting") == "other"
    assert k("Public Comments and Plaintiff's Response; United States of America v. The Thomson Corporation") \
        == "response_to_comments"
    assert k("United States v. Microsoft Corporation; Public Comments; Notice (MTC-00000001 - MTC-00003460)") \
        == "response_to_comments"
    assert k("United States v. Baker Hughes Inc., et al.") == "other_case_notice"


def test_kind_from_text_for_bare_captions():
    t = fd.fr_text((FIX / "raw_merger.html").read_bytes())
    assert fd.kind_from_text("other_case_notice", t) == "pfj_cis"
    assert fd.kind_from_text("other_case_notice", "Notice of a hearing on the motion.") == "other_case_notice"
    assert fd.kind_from_text("response_to_comments", t) == "response_to_comments"
    assert fd.kind_from_text("other_case_notice", None) == "other_case_notice"


def test_case_name_and_key():
    t = "United States of America, et al. v. RealPage, Inc., et al.; Response of the United States to Public Comments"
    assert fd.case_name(t) == "United States of America, et al. v. RealPage, Inc., et al."
    assert fd.case_key(fd.case_name(t)) == "realpage"
    assert fd.case_key("United States v. Baroid Corp., Baroid Drilling Fluids, Inc.") == "baroid"
    assert fd.case_key("U.S. v. AT&T Inc. and DirecTV") == "att"
    assert fd.case_key("United States v. UnitedHealth Group Incorporated and Amedisys, Inc.") == "unitedhealth"


def test_fr_text_strips_html_and_entities():
    t = fd.fr_text((FIX / "raw_merger.html").read_bytes())
    assert t.startswith("[Federal Register Volume 89")
    assert "<pre>" not in t and "Gamma & Sons" in t and "Court’s entry" in t
    assert "</html>" not in t and t.endswith("\n")


def test_matter_type_rules_and_parsed_fields():
    m = fd.fr_text((FIX / "raw_merger.html").read_bytes())
    s = fd.signals(m)
    assert s["clayton7"] == 2 and s["divest"] == 3 and s["hsr_7a"] == 0
    assert fd.matter_type(s) == "merger"
    assert fd.court(m) == "District of Columbia"
    assert fd.civil_actions(m) == ["1:24-cv-00123 (ABC)"]
    c = fd.fr_text((FIX / "raw_conduct.html").read_bytes())
    sc = fd.signals(c)
    assert sc["clayton7"] == 0 and sc["sherman1"] == 2  # 15 U.S.C. 16(b) is not section 1
    assert fd.matter_type(sc) == "conduct"
    assert fd.court(c) == "Southern District of New York"
    assert fd.civil_actions(c) == ["1:23-cv-04567"]
    assert fd.civil_actions("Civil Action No. 1:09-cv-\n02268 and CASE NO.: 1:09-cv-02268; JUDGE") == ["1:09-cv-02268"]
    assert fd.civil_actions("Case No. 1:18-cv-1473 ... Civil Action No. 18-cv-1473 ... Case No. 1:12-cv-01586") \
        == ["1:18-cv-1473", "1:12-cv-01586"]
    assert fd.court("the United States District Court for the District of Columbia. Copies of") == "District of Columbia"
    assert fd.fr_text(b"<pre>a\x00\x00b\x0cc</pre>") == "ab\x0cc\n"
    h = fd.signals(fd.fr_text((FIX / "raw_hsr.html").read_bytes()))
    assert h["clayton7"] == 0 and h["hsr_7a"] == 3  # 18a is not section 7
    assert fd.matter_type(h) == "hsr_violation"
    assert fd.matter_type(None) == "unknown" and fd.matter_type({"divest": 3}) == "unknown"
    # section 7 mentioned in passing in an HSR penalty or a conduct notice
    assert fd.matter_type({"clayton7": 1, "hsr_7a": 30}) == "hsr_violation"
    assert fd.matter_type({"clayton7": 5, "hsr_7a": 25}) == "hsr_violation"
    assert fd.matter_type({"clayton7": 2, "sherman1": 39}) == "conduct"
    assert fd.matter_type({"clayton7": 4, "hsr_7a": 4, "sherman1": 15, "sherman2": 15}) == "conduct"
    assert fd.matter_type({"clayton7": 1, "hsr_7a": 35, "sherman1": 19}) == "hsr_violation"
    assert fd.matter_type({"clayton7": 19, "sherman1": 11, "sherman2": 5}) == "merger"
    assert fd.matter_type({"clayton7": 12, "hsr_7a": 2}) == "merger"


def test_cases_cluster_by_key_and_time():
    rows = [dict(document_number=n, publication_date=d, notice_kind=k, case_key="x")
            for n, d, k in [("1", "2010-01-01", "pfj_cis"), ("2", "2010-06-01", "response_to_comments"),
                            ("3", "2010-09-01", "pfj_cis"), ("4", "2015-01-01", "pfj_cis"),
                            ("5", "2019-01-01", "modification")]]
    c = fd.cases(rows)
    assert {k: [r["document_number"] for r in v] for k, v in c.items()} == {"x-2010": ["1", "2", "3"],
                                                                            "x-2015": ["4", "5"]}


def _doc(num, date, title):
    y, m, d = date.split("-")
    return {"document_number": num, "publication_date": date, "title": title, "type": "Notice",
            "html_url": f"https://www.federalregister.gov/documents/{y}/{m}/{d}/{num}/x", "pdf_url": None,
            "raw_text_url": f"https://www.federalregister.gov/documents/full_text/text/{y}/{m}/{d}/{num}.txt",
            "abstract": None, "dates": None, "citation": None}


def test_collect_end_to_end_with_fake_network(tmp_path, monkeypatch):
    monkeypatch.setattr(fd, "DATA_DIR", str(tmp_path))
    docs_2024 = [_doc("2024-00001", "2024-01-15", "United States v. Acme Widgets, Inc., et al.; Proposed Final Judgment "
                      "and Competitive Impact Statement"),
                 _doc("2024-00002", "2024-04-01", "United States v. Acme Widgets, Inc.; Response to Public Comments"),
                 _doc("2024-00003", "2024-05-01", "Notice Pursuant to the National Cooperative Research and "
                      "Production Act of 1993-Foo"),
                 _doc("2024-00004", "2024-06-01", "United States v. Delta Networks LLC; Proposed Final Judgment and "
                      "Competitive Impact Statement")]
    docs_2009 = [_doc("E9-123", "2009-03-03", "United States v. Old Co.; Proposed Final Judgment")]

    def listing(year, docs):
        return (200, json.dumps({"count": len(docs), "results": docs}).encode(), {"Content-Type": "application/json"})

    routes = {
        "https://www.federalregister.gov/robots.txt": (200, b"User-agent: *\nDisallow: /search\n", {}),
        "https://www.federalregister.gov/documents/full_text/text/2024/01/15/2024-00001.txt":
            (200, (FIX / "raw_merger.html").read_bytes(), {"Content-Type": "text/plain"}),
        "https://www.federalregister.gov/documents/full_text/text/2024/06/01/2024-00004.txt":
            (200, (FIX / "raw_conduct.html").read_bytes(), {"Content-Type": "text/plain"}),
        "https://www.federalregister.gov/documents/full_text/text/2024/04/01/2024-00002.txt":
            (200, b"<html><body><pre>The United States responds to one comment.</pre></body></html>", {}),
    }
    net = FakeNet(routes)
    orig = net.lookup

    def lookup(url):
        if url.startswith(fd.API):
            year = parse_qs(urlsplit(url).query)["conditions[publication_date][year]"][0]
            return listing(year, {"2024": docs_2024, "2009": docs_2009}.get(year, []))
        return orig(url)
    net.lookup = lookup
    f = Fetcher(cache_dir=str(tmp_path / "cache"), opener=net, sleep=lambda s: None, log=lambda *a: None)
    res = fd.collect(f, 2009, 2024, 2010, deadline=1e12, log=lambda *a: None)
    assert res["rows"] == 4 and res["texts_fetched"] == 3 and res["texts_failed"] == 0
    rows = {r["document_number"]: r for r in map(json.loads, open(tmp_path / "sources/doj/decrees.jsonl"))}
    assert "2024-00003" not in rows  # NCRPA dropped
    assert rows["E9-123"].get("text_path") is None and rows["E9-123"]["matter_type"] == "unknown"  # before text year
    a = rows["2024-00001"]
    assert a["is_merger"] and a["divestiture"] and a["court"] == "District of Columbia"
    assert a["text_path"] == str(tmp_path / "text/doj/2024-00001.txt").replace(os.sep, "/")
    assert a["related"] == ["2024-00002"] and a["case_id"] == "acme-widgets-2024"
    resp = rows["2024-00002"]
    assert resp["matter_type"] == "unknown" and resp["case_matter_type"] == "merger"
    assert resp["court"] == "District of Columbia"  # inherited from the case
    assert rows["2024-00004"]["matter_type"] == "conduct" and not rows["2024-00004"]["is_merger"]
    s = json.load(open(tmp_path / "sources/doj/decrees_summary.json"))
    assert s["all_division_documents_by_year"]["2024"] == {"pfj_cis": 2, "response_to_comments": 1, "ncrpa": 1}
    assert s["pfj_cis_by_matter_type"] == {"merger": 1, "conduct": 1, "unknown": 1}
    # second run: text already there, nothing refetched
    n_calls = len(net.calls)
    res2 = fd.collect(f, 2024, 2024, 2010, deadline=1e12, log=lambda *a: None)
    assert res2["texts_fetched"] == 0
    assert [c for c in net.calls[n_calls:] if "full_text" in c] == []

    entries, stats = fd.batch_entries(list(rows.values()), root=str(tmp_path))
    assert [e["order_id"] for e in entries] == ["doj-2024-00001", "doj-2024-00004"]  # merger first
    assert stats == {"rows": 3, "no_text": 1, "queued": 2}
    e = entries[0]
    assert e["out_path"].endswith("extracted/doj/2024-00001.json") and e["status"] == "proposed"
    assert e["order_doc_id"] == "2024-00001" and e["forum_guess"] == "federal_court"


def test_collect_refuses_when_robots_disallow(tmp_path, monkeypatch):
    monkeypatch.setattr(fd, "DATA_DIR", str(tmp_path))
    net = FakeNet({"https://www.federalregister.gov/robots.txt": (200, b"User-agent: *\nDisallow: /api/\n", {})})
    f = Fetcher(cache_dir=str(tmp_path / "c"), opener=net, sleep=lambda s: None, log=lambda *a: None)
    with pytest.raises(SystemExit):
        fd.collect(f, 2024, 2024, 2010, deadline=1e12, log=lambda *a: None)
    assert all("api" not in c for c in net.calls)


def test_bad_document_number_is_not_used_as_a_path():
    assert fd.fetch_text(None, {"document_number": "../../etc", "raw_text_url": "https://www.federalregister.gov/x"}) \
        == {"text_status": "bad_number_or_url"}
    assert fd.fetch_text(None, {"document_number": "2024-1", "raw_text_url": "https://evil.example/x"}) \
        == {"text_status": "bad_number_or_url"}
