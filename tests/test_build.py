import gzip
import hashlib
import json
import re
from datetime import date
from pathlib import Path

import pytest

from pipeline import build, labels, schema

ROOT = Path(__file__).parent / "fixtures" / "build_root"
CONTRACT_FIELDS = {"id", "record_type", "order_id", "agency", "order_title", "order_date", "order_url",
                   "respondents", "obligation", "source_url", "source_sha256", "captured_at", "confidence",
                   "page_url", "updated_at"}
OBLIGATION_FIELDS = {"summary", "category", "due_date", "term_end", "status", "status_as_of", "evidence_url"}
RESPONDENT_FIELDS = {"name_as_written", "role", "state", "address", "identifiers"}


def run(tmp_path, today="2024-04-15", name="dist", **kw):
    out = tmp_path / name
    report = build.build(out, date.fromisoformat(today), "https://test.example", ROOT,
                         generated_at="2026-01-01T00:00:00Z", **kw)
    return out, report


def records(out):
    with gzip.open(out / "exports" / "v1" / "obligations.ndjson.gz", "rt") as f:
        return {r["id"]: r for r in map(json.loads, f)}


def page(out, slug):
    return (out / "orders" / slug / "index.html").read_text()


# --------------------------------------------------------------------------- publish filter

def test_publish_filter_skips_v1_invalid_and_broken_files(tmp_path):
    out, r = run(tmp_path)
    assert r["files_seen"] == 8
    assert sorted(r["published"]) == ["ftc-alpha", "ftc-beta", "ftc-gamma", "ftc-theta", "ftc-zeta"]
    reasons = {s["file"]: s["reason"] for s in r["skipped"]}
    assert set(reasons) == {"broken.json", "delta.json", "eps.json"}
    assert "not 'v2'" in reasons["delta.json"]
    assert reasons["eps.json"].startswith("schema:") and "forum" in reasons["eps.json"]
    assert "JSON" in reasons["broken.json"]
    assert not (out / "orders" / "delta").exists() and not (out / "orders" / "eps").exists()
    saved = json.loads((out / "build-report.json").read_text())
    assert saved["published"] == r["published"]


def test_unverified_quote_is_dropped(tmp_path):
    out, r = run(tmp_path)
    assert {"id": "ftc-alpha#IV", "reason": "quote not found in source text"} in r["obligations_dropped"]
    recs = records(out)
    assert "ftc-alpha#IV" not in recs and "ftc-alpha#I" in recs
    assert "never sell widgets" not in page(out, "alpha")
    assert r["obligations_published"] == len(recs) == 6 + 2 * 4


# --------------------------------------------------------------------------- clocks

def test_clock_resolution_and_unresolved_anchors(tmp_path):
    out, _ = run(tmp_path)
    recs = records(out)
    assert recs["ftc-alpha#II.A"]["obligation"]["due_date"] == "2024-04-30"
    assert recs["ftc-alpha#I"]["obligation"]["term_end"] == "2044-03-01"
    assert recs["ftc-alpha#II.B"]["obligation"]["due_date"] is None        # effective date not known
    assert recs["ftc-alpha#III"]["obligation"]["due_date"] is None         # event
    html = page(out, "alpha")
    assert "Due 2024-04-30 (60 days after issuance of the order)" in html
    assert "Due 30 days after the order&#39;s effective date; date not public" in html
    assert "counted from the event “Payment Date”; date not public" in html
    # federal order with no printed entry date: nothing resolved, and no catalog date used
    assert recs["ftc-zeta#II.A"]["obligation"]["due_date"] is None
    assert recs["ftc-zeta#II.A"]["order_date"] is None
    assert "date not public" in page(out, "zeta")


def test_catalog_date_used_for_undated_entered_administrative_order_and_flagged(tmp_path):
    out, r = run(tmp_path, today="2025-02-01")
    assert r["workarounds"]["issuance_from_case_page"] == ["ftc-beta"]
    rec = records(out)["ftc-beta#II.A"]
    assert rec["order_date"] == "2025-01-10" and rec["order_date_source"] == "ftc_case_page"
    assert rec["obligation"]["due_date"] == "2025-03-11"
    html = page(out, "beta")
    assert "date taken from the FTC case page" in html
    assert "start date taken from the FTC case page" in html
    # an order that prints its own date is not flagged
    assert records(out)["ftc-alpha#II.A"]["order_date_source"] == "order"
    assert "taken from the FTC case page" not in page(out, "alpha")


# --------------------------------------------------------------------------- statuses

def test_statuses_follow_dates_and_stay_in_vocabulary(tmp_path):
    out, _ = run(tmp_path, today="2024-04-15")
    recs = records(out)
    assert recs["ftc-alpha#II.A"]["obligation"]["status"] == "not_yet_due"
    assert recs["ftc-alpha#II.B"]["obligation"]["status"] == "due_date_unknown"  # effective date not public
    assert recs["ftc-alpha#III"]["obligation"]["status"] == "due_date_unknown"   # event
    assert recs["ftc-alpha#I"]["obligation"]["status"] == "in_force"             # prohibition, term running
    assert recs["ftc-alpha#V"]["obligation"]["status"] == "in_force"             # the term clause
    assert recs["ftc-zeta#I"]["obligation"]["status"] == "in_force"              # end not computable
    assert recs["ftc-zeta#II.A"]["obligation"]["status"] == "due_date_unknown"  # federal, no entry date
    out2, _ = run(tmp_path, today="2024-06-01", name="later")
    assert records(out2)["ftc-alpha#II.A"]["obligation"]["status"] == "no_public_evidence"
    out3, _ = run(tmp_path, today="2045-01-01", name="much-later")
    assert records(out3)["ftc-alpha#I"]["obligation"]["status"] == "expired"
    assert records(out3)["ftc-alpha#II.B"]["obligation"]["status"] == "due_date_unknown"
    for o in (out, out2, out3):
        for rec in records(o).values():
            assert rec["obligation"]["status"] in schema.OBLIGATION_STATUSES + (None,)
            if not rec["order_id"] == "ftc-theta":          # the set-aside fixture links its record
                assert rec["obligation"]["evidence_url"] is None


def test_status_labels_are_one_place_and_neutral():
    data = labels.load()
    assert set(data["statuses"]) == set(schema.OBLIGATION_STATUSES)
    npe = labels.status("no_public_evidence")
    assert npe["label"] == "No public record of completion found"
    assert labels.status("in_force")["label"] == "In force"
    assert "says nothing about whether it is being followed" in labels.status("in_force")["explanation"]
    assert labels.status("due_date_unknown")["label"] == "Due date not public"
    assert "does not mean the duty was not met" in npe["explanation"]
    banned = re.compile(r"breach|violat|fail|overdue|missed|non-?complian|delinquent|\blate\b", re.I)
    assert not banned.search(json.dumps(data))
    for t in (Path(build.ROOT) / "site" / "templates").glob("*.html"):
        assert not banned.search(t.read_text()), t.name


def test_rendered_label_and_explanation_on_page(tmp_path):
    out, _ = run(tmp_path, today="2024-06-01")
    html = page(out, "alpha")
    assert labels.status("in_force")["label"] in html
    assert labels.status("no_public_evidence")["label"] in html
    assert "does not mean the duty was not met" in html


# --------------------------------------------------------------------------- proposed and notices

def test_proposed_order_has_null_status_and_display_state(tmp_path):
    out, r = run(tmp_path)
    recs = [v for k, v in records(out).items() if k.startswith("ftc-gamma#")]
    assert recs and all(x["obligation"]["status"] is None and x["obligation"]["proposed"] for x in recs)
    assert all(x["obligation"]["due_date"] is None for x in recs)
    html = page(out, "gamma")
    assert "Proposed order, not in force" in html
    assert labels.load()["notices"]["proposed"] in html
    assert "No public record of completion found" not in html
    assert r["proposed_orders"] == 1
    assert not any(x["obligation"]["proposed"] for k, x in records(out).items() if not k.startswith("ftc-gamma#"))


def test_modification_and_petition_notices_do_not_change_status(tmp_path):
    out, _ = run(tmp_path, today="2025-07-01")
    html = page(out, "alpha")
    assert "This order was modified on 2025-06-01:" in html
    assert 'href="https://www.ftc.gov/alpha-mod.pdf"' in html
    assert "filed on 2025-04-01:" in html and "Petition to Reopen" in html
    assert records(out)["ftc-alpha#II.A"]["obligation"]["status"] == "no_public_evidence"


def test_money_shows_judgment_and_payable(tmp_path):
    out, _ = run(tmp_path)
    html = page(out, "alpha")
    assert "Judgment: $1,000,000.50. Payable: $0 (part or all of the judgment is suspended)." in html


# --------------------------------------------------------------------------- export

def test_export_contract_fields(tmp_path):
    out, _ = run(tmp_path)
    m = json.loads((out / "exports" / "v1" / "manifest.json").read_text())
    assert m["schema_version"] == "1" and m["generated_at"]
    (f,) = m["files"]
    data = (out / "exports" / "v1" / f["path"]).read_bytes()
    assert f["sha256"] == hashlib.sha256(data).hexdigest()
    recs = records(out)
    assert f["count"] == len(recs)
    for rid, rec in recs.items():
        assert CONTRACT_FIELDS <= set(rec)
        assert OBLIGATION_FIELDS <= set(rec["obligation"])
        assert rec["id"] == f"{rec['order_id']}#{rec['obligation']['clause']}" == rid
        assert rec["record_type"] == "order" and rec["agency"] == "FTC"
        assert 0 <= rec["confidence"] <= 1
        for resp in rec["respondents"]:
            assert RESPONDENT_FIELDS <= set(resp) and set(resp["identifiers"]) >= {"cik", "lei", "uei"}
    a = recs["ftc-alpha#II.A"]
    assert a["page_url"] == "https://test.example/orders/alpha/#c-II.A"
    assert a["order_url"] == "https://www.ftc.gov/legal-library/browse/cases-proceedings/alpha"
    assert a["source_url"] == "https://www.ftc.gov/alpha.pdf"
    assert a["captured_at"] == "2026-11-28T00:00:00Z"
    assert a["respondents"][0]["identifiers"]["cik"] == "0000123"
    assert a["obligation"]["status_as_of"] == "2024-04-15"
    assert 'id="c-II.A"' in page(out, "alpha")


def test_export_is_deterministic(tmp_path):
    out1, r1 = run(tmp_path, name="one")
    r2 = build.build(tmp_path / "two", date(2024, 4, 15), "https://test.example", ROOT)  # different generated_at
    a = (out1 / "exports/v1/obligations.ndjson.gz").read_bytes()
    b = (tmp_path / "two" / "exports/v1/obligations.ndjson.gz").read_bytes()
    assert a == b
    assert r1["export"]["files"][0]["sha256"] == r2["export"]["files"][0]["sha256"]
    ids = [json.loads(line)["id"] for line in gzip.decompress(a).decode().splitlines()]
    assert ids == sorted(ids)


# --------------------------------------------------------------------------- pages and limits

def test_pages_and_search_index(tmp_path):
    out, r = run(tmp_path, today="2024-04-15")
    for rel in ("index.html", "orders/index.html", "deadlines/index.html", "method/index.html", "_headers", "404.html"):
        assert (out / rel).is_file(), rel
    method = (out / "method" / "index.html").read_text()
    assert "contactunvault@gmail.com" in method and "will be posted here" not in method and "not legal advice" in method
    assert "CONTACT_EMAIL_TBD" not in method
    idx = json.loads((out / "data" / "orders.json").read_text())
    assert {o["id"] for o in idx} == {"alpha", "beta", "gamma", "theta", "zeta"}
    assert set(idx[0]) == {"id", "title", "respondents", "date", "forum", "status", "obligations"}
    dl = (out / "deadlines" / "index.html").read_text()
    assert "2024-04-30" in dl            # alpha II.A, inside the window
    assert "gamma" not in dl             # proposed orders are not listed
    assert "max-age=300" in (out / "_headers").read_text()
    assert r["limits"]["file_count"] == sum(1 for p in out.rglob("*") if p.is_file())


def test_orders_list_paginates(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "ORDERS_PER_PAGE", 3)
    out, _ = run(tmp_path)
    assert (out / "orders" / "page" / "2" / "index.html").is_file()
    assert 'href="/orders/page/2/"' in (out / "orders" / "index.html").read_text()


def test_file_count_guard(tmp_path):
    _, r = run(tmp_path, max_files=5)
    assert r["limits"]["errors"] and "exceeds the limit of 5" in r["limits"]["errors"][0]
    _, r = run(tmp_path, name="small", max_bytes=100)
    assert any("byte limit" in e for e in r["limits"]["errors"])
    _, r = run(tmp_path, name="ok")
    assert r["limits"]["errors"] == []


def test_cli_fails_when_limits_exceeded(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(build, "MAX_FILES", 3)
    real = build.build
    monkeypatch.setattr(build, "build", lambda out, today, base, root, **kw: real(out, today, base, root, max_files=3, **kw))
    rc = build.main(["--out", str(tmp_path / "d"), "--today", "2024-04-15", "--root", str(ROOT)])
    assert rc == 1
    assert "LIMIT EXCEEDED" in capsys.readouterr().out


def test_refuses_to_wipe_a_non_build_directory(tmp_path):
    (tmp_path / "keep").mkdir()
    (tmp_path / "keep" / "important.txt").write_text("x")
    with pytest.raises(build.BuildError):
        build.build(tmp_path / "keep", date(2024, 4, 15), root=ROOT)
    assert (tmp_path / "keep" / "important.txt").exists()


# --------------------------------------------------------------------------- entry wording, set-aside, reproducibility

def test_administrative_entry_clock_counts_from_issuance_and_says_so(tmp_path):
    out, r = run(tmp_path)
    rec = records(out)["ftc-alpha#II.C"]
    assert rec["obligation"]["due_date"] == "2024-03-31"
    assert "ftc-alpha" in r["workarounds"]["entry_from_issuance"]
    assert "the order says \u201centry\u201d; counted from its issue date" in page(out, "alpha")
    # combined with a case-page issuance date, both notes show
    out2, _ = run(tmp_path, today="2025-02-01", name="b")
    assert records(out2)["ftc-beta#II.A"]["obligation"]["due_date"] == "2025-03-11"
    # federal orders never borrow the issuance date for entry
    assert records(out)["ftc-zeta#II.A"]["obligation"]["due_date"] is None


@pytest.mark.parametrize("label,expected", [
    ("Order Reopening and Setting Aside Order", True),
    ("Commission Order Reopening and Setting Aside Order", True),
    ("Commission Order Granting Petition to Reopen and Set Aside", True),
    ("Order Setting Aside Decision and Order", True),
    ("Order Vacating the Final Order", True),
    ("Order Vacating Consent Judgment", True),
    ("Commission Order Reopening and Modifying Order", False),
    ("Order Setting Aside in Part the Decision and Order", False),
    ("Stipulated Order Partially Modifying the Court's Orders", False),
    ("Order Denying Petition to Reopen and Set Aside Order", False),
    ("Petition to Reopen and Set Aside Order", False),
    ("Petition of Northrop Grumman to Reopen and Set Aside Decision and Order", False),
    ("Order Vacating Status Conference", False),
    ("Order Granting Petition for Review, Vacating Administrative Law Judge's Decision, and Remanding", False),
    ("[Proposed] Order Setting Aside Order", False),
    ("", False),
    (None, False),
])
def test_sets_aside_whole_order(label, expected):
    assert build.sets_aside_whole_order(label) is expected


def test_set_aside_order_marks_every_duty_ended_early(tmp_path):
    out, r = run(tmp_path, today="2026-01-01")
    recs = [v for k, v in records(out).items() if k.startswith("ftc-theta#")]
    assert recs and all(x["obligation"]["status"] == "ended_early" for x in recs)
    assert all(x["obligation"]["status_as_of"] == "2025-05-05" for x in recs)
    assert all(x["obligation"]["evidence_url"] == "https://www.ftc.gov/theta-setaside.pdf" for x in recs)
    html = page(out, "theta")
    assert "This order was set aside on 2025-05-05:" in html
    assert "This order was modified on 2024-09-01:" in html       # the plain modification stays a notice
    assert labels.status("ended_early")["label"] in html
    assert 'href="https://www.ftc.gov/theta-setaside.pdf"' in html
    # an ordinary modification changes nothing
    assert records(out)["ftc-alpha#I"]["obligation"]["status"] == "in_force"
    assert records(out)["ftc-alpha#I"]["obligation"]["evidence_url"] is None
    assert any(x.startswith("ftc-theta:") for x in r["workarounds"]["set_aside"])
    # before the set-aside date the duties keep their ordinary statuses
    early, _ = run(tmp_path, today="2025-01-01", name="early")
    assert records(early)["ftc-theta#I"]["obligation"]["status"] == "in_force"


def test_cli_build_with_today_is_byte_reproducible(tmp_path):
    for n in ("a", "b"):
        assert build.main(["--out", str(tmp_path / n), "--today", "2024-04-15", "--root", str(ROOT)]) == 0
    for rel in ("exports/v1/manifest.json", "exports/v1/obligations.ndjson.gz"):
        assert (tmp_path / "a" / rel).read_bytes() == (tmp_path / "b" / rel).read_bytes(), rel
    m = json.loads((tmp_path / "a" / "exports/v1/manifest.json").read_text())
    assert m["generated_at"] == "2024-04-15T00:00:00Z"


# --------------------------------------------------------------------------- court filing stamp

def test_court_order_without_entry_date_counts_from_filing_stamp(tmp_path):
    import shutil
    root = tmp_path / "root"
    shutil.copytree(ROOT, root)
    f = root / "data" / "extracted" / "ftc" / "zeta.json"
    d = json.loads(f.read_text())
    d["anchor_dates"]["filed"] = "2024-03-04"
    for ob in d["obligations"]:
        if ob["clause"] == "II.A":
            ob["deadline"]["anchor"] = "entry"
    f.write_text(json.dumps(d))
    out = tmp_path / "dist"
    r = build.build(out, date.fromisoformat("2024-04-15"), "https://test.example", root,
                    generated_at="2026-01-01T00:00:00Z")
    assert r["workarounds"]["entry_from_filed"] == ["ftc-zeta"]
    rec = records(out)["ftc-zeta#II.A"]
    assert rec["order_date"] == "2024-03-04" and rec["order_date_source"] == "court_filing_stamp"
    assert rec["obligation"]["due_date"] is not None
    assert "filing stamp" in page(out, "zeta")
