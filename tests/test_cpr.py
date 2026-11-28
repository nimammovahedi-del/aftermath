import json
from pathlib import Path

from netfake import FakeNet, minimal_pdf
from pipeline import cpr
from pipeline.fetch import Fetcher

FIX = Path(__file__).parent / "fixtures" / "cpr"


def test_licence_paragraph_and_mode():
    d = cpr.licence_text((FIX / "about.html").read_bytes())
    assert d["paragraph"].startswith("We want to encourage the broadest possible use")
    assert d["paragraph"].endswith("please contact us.")
    assert "Attribution-NonCommercial" in d["paragraph"]
    assert d["licence_links"] == ["https://creativecommons.org/licenses/by-nc/4.0/"]
    assert d["noncommercial"] and d["mode"] == "links_only"
    none = cpr.licence_text(b"<html><body>No licence words here.</body></html>")
    assert none["paragraph"] is None and none["mode"] == "links_only"  # unclear means links only


def test_link_rows_keep_only_dpa_npa_and_safe_urls():
    table = cpr.table_rows(json.loads((FIX / "table-data.json").read_text()))
    rows = cpr.build_index(table, "2026-11-28T00:00:00Z", "CC BY-NC 4.0")
    assert [(r["registry_slug"], r["disposition_type"]) for r in rows] == [
        ("iota-llc", "NPA"), ("eta-shipping", "NPA"), ("zeta-bank-ag", "DPA"), ("kappa-inc", "DPA")]
    by = {r["registry_slug"]: r for r in rows}
    assert by["iota-llc"]["agreement_url"] is None  # path traversal refused
    assert by["eta-shipping"]["agreement_url"] is None
    assert by["kappa-inc"]["agreement_url"] == "https://corporate-prosecution-registry.com/media/agreement/kappa%20dpa.pdf"
    assert by["zeta-bank-ag"]["registry_url"] == "https://corporate-prosecution-registry.com/detail/zeta-bank-ag"
    # links only: none of the Registry's coded fields are carried
    assert "TOTAL_PAYMENT" not in by["zeta-bank-ag"] and set(by["zeta-bank-ag"]) == {
        "company_as_written", "disposition_type", "date", "registry_slug", "registry_url", "agreement_url",
        "source", "source_url", "licence", "retrieved_at"}
    s = cpr.summarise(rows, ["COMPANY"], 7, len(table))
    assert s["by_year"] == {"2019": {"NPA": 1}, "2024": {"NPA": 1}, "2025": {"DPA": 1}, "2026": {"DPA": 1}}
    assert s["with_agreement_link"] == 2
    assert [r["registry_slug"] for r in cpr.most_recent_with_pdf(rows, 1)] == ["kappa-inc"]


def test_press_item_and_crosscheck():
    p = cpr.press_item({"date": "1741046400", "title": "Zeta Bank <br />Enters Deferred Prosecution Agreement",
                        "url": "https://www.justice.gov/opa/pr/zeta", "component": [{"name": "Criminal Division"}]})
    assert p == {"date": "2025-03-04", "title": "Zeta Bank Enters Deferred Prosecution Agreement",
                 "url": "https://www.justice.gov/opa/pr/zeta", "components": ["Criminal Division"]}
    rows = [{"company_as_written": "Zeta Bank AG", "date": "2025-03-04", "disposition_type": "DPA"},
            {"company_as_written": "Eta Shipping Ltd.", "date": "2024-07-01", "disposition_type": "NPA"},
            {"company_as_written": "Iota LLC", "date": "2019-05-05", "disposition_type": "NPA"}]
    x = cpr.crosscheck(rows, [p], "2024-01-01")
    assert x["registry_rows"] == 2 and x["found_in_titles"] == 1
    assert x["hits"][0]["press"] == "https://www.justice.gov/opa/pr/zeta"
    assert cpr.name_tokens("The Bank of Zeta Holdings, Inc.") == ["zeta"]


def test_run_end_to_end_with_fake_network(tmp_path, monkeypatch):
    monkeypatch.setattr(cpr, "DATA_DIR", str(tmp_path))
    pdf = minimal_pdf("DEFERRED PROSECUTION AGREEMENT " * 12)
    routes = {
        "https://corporate-prosecution-registry.com/robots.txt": (404, b"", {}),
        "https://www.justice.gov/robots.txt": (200, b"User-agent: *\nDisallow: /search\n", {}),
        cpr.ABOUT: (200, (FIX / "about.html").read_bytes(), {"Content-Type": "text/html"}),
        cpr.TABLE: (200, (FIX / "table-data.json").read_bytes(), {"Content-Type": "application/json"}),
        cpr.BULK: (200, json.dumps([{"COMPANY": "x", "FINE": 1}, {"COMPANY": "y", "MONITOR_NAME": "z"}]).encode(), {}),
        "https://corporate-prosecution-registry.com/media/agreement/kappa%20dpa.pdf": (200, pdf, {"Content-Type": "application/pdf"}),
        "https://corporate-prosecution-registry.com/media/agreement/zeta_bank_dpa.pdf": (200, b"<html>moved</html>", {"Content-Type": "text/html"}),
        cpr.DOJ_API + "*": (200, json.dumps({"metadata": {"resultset": {"count": "1"}}, "results": [
            {"date": "1768435200", "title": "Kappa Inc. Enters Deferred Prosecution Agreement", "url": "https://www.justice.gov/opa/pr/kappa"}]}).encode(), {}),
    }
    net = FakeNet(routes)
    f = Fetcher(cache_dir=str(tmp_path / "cache"), opener=net, sleep=lambda s: None, log=lambda *a: None)
    res = cpr.run(f, 30, deadline=1e12, log=lambda *a: None)
    assert res["dpa_npa_rows"] == 4 and res["texts_ok"] == 1
    lic = json.load(open(tmp_path / "sources/cpr/licence.json"))
    assert lic["noncommercial"] and lic["robots_status"]["https://corporate-prosecution-registry.com"] == 404
    s = json.load(open(tmp_path / "sources/cpr/summary.json"))
    assert s["bulk_rows_all_dispositions"] == 2 and s["bulk_fields"] == ["COMPANY", "FINE", "MONITOR_NAME"]
    docs = {d["registry_slug"]: d for d in map(json.loads, open(tmp_path / "sources/cpr/agreement_docs.jsonl"))}
    assert docs["kappa-inc"]["status"] == "ok" and not docs["kappa-inc"]["needs_ocr"]
    assert "DEFERRED PROSECUTION" in open(tmp_path / "text/cpr/kappa-inc.txt").read()
    assert docs["zeta-bank-ag"]["status"] == "not_pdf"
    xc = json.load(open(tmp_path / "sources/cpr/doj_press_crosscheck.json"))
    assert xc["match"]["found_in_titles"] == 1
    assert set(xc["queries"]) == set(cpr.DOJ_QUERIES)


def test_doj_crosscheck_respects_unreadable_robots(tmp_path, monkeypatch):
    monkeypatch.setattr(cpr, "DATA_DIR", str(tmp_path))
    net = FakeNet({"https://www.justice.gov/robots.txt": (403, b"challenge", {})})
    f = Fetcher(cache_dir=str(tmp_path / "c"), opener=net, sleep=lambda s: None, log=lambda *a: None)
    from pipeline.fetch import Robots
    res = cpr.run_doj(f, Robots(f), [], log=lambda *a: None)
    assert all("api" not in c for c in net.calls)
    xc = json.load(open(tmp_path / "sources/cpr/doj_press_crosscheck.json"))
    assert xc["robots_status"] == 403 and "error" in xc["queries"]
    assert res["found_in_titles"] == 0
