"""Order selection (pipeline/ftc_orders.py) on real case files from data/sources/ftc/cases/.

Case JSON fixtures are copies of committed case files. Order texts are short
excerpts in the shape of the real extracted texts (the signature and caption
lines that the signals look at), supplied through a fake docs index.
"""
import json
import os

from pipeline import ftc_orders as fo
from pipeline.ftc_docs import case_documents, classify

FX = os.path.join(os.path.dirname(__file__), "fixtures", "ftc_cases")


def case(slug):
    with open(os.path.join(FX, slug + ".json"), encoding="utf-8") as f:
        return json.load(f)


def rows_for(slug, texts=None, ocr=()):
    """Rows with every order document 'downloaded'; texts maps a label prefix to text."""
    c = case(slug)
    texts = texts or {}
    idx, by_id = {}, {}
    for d in case_documents(c):
        t = next((v for k, v in texts.items() if d["label"].startswith(k)), "")
        rec = {"doc_id": d["doc_id"], "status": "ok", "sha256": "x" * 64,
               "text_path": f"data/text/ftc/{slug}/{d['doc_id']}.txt",
               "needs_ocr": d["label"] in ocr, "_text": t}
        idx[d["doc_id"]] = rec
        by_id[d["doc_id"]] = d
    return fo.case_orders(c, idx, read_text=lambda rec: (rec or {}).get("_text", ""))


def names(row):
    return {s["name"] for s in row["signals"]}


ISSUED = "UNITED STATES OF AMERICA\nBEFORE THE FEDERAL TRADE COMMISSION\n...\nBy the Commission.\n\nApril J. Tabor\nSecretary\nSEAL:\nISSUED:  June 17, 2021\n"
ISSUED_BLANK = "UNITED STATES OF AMERICA\nBEFORE THE FEDERAL TRADE COMMISSION\n...\nBy the Commission.\nSEAL:\nISSUED:\n"


# --- administrative ------------------------------------------------------------
def test_admin_final_decision_and_order_is_latest_and_entered():
    rows = rows_for("202-3114-bionatrol-health-llc-matter", {"Decision and Order": ISSUED_BLANK})
    assert len(rows) == 1
    r = rows[0]
    assert r["order_id"] == "ftc-202-3114-bionatrol-health-llc-matter"
    assert r["forum"] == "administrative"
    assert r["timeline_date"] == "2021-03-05"  # the final copy, not the 2020-12-17 comment copy
    # final-approval press release and a later date than the agreement outweigh the blank ISSUED line
    assert {"timeline_final_approval_press_release", "timeline_after_consent_agreement",
            "text_issued_blank"} <= names(r)
    assert r["status"] == "entered"
    assert "latest-dated Decision and Order" in r["selection_reason"]


def test_admin_comment_stage_copy_only_is_unknown_not_proposed():
    rows = rows_for("1010215-graco-inc-matter")
    assert len(rows) == 1
    assert "timeline_same_date_as_consent_agreement" in names(rows[0])
    assert rows[0]["status"] == "unknown"


def test_admin_modified_decision_supersedes_original_and_links_modification():
    rows = rows_for("172-3196-dun-bradstreet-inc-dba-db", {"Modified Decision and Order": ISSUED})
    assert len(rows) == 1
    r = rows[0]
    assert r["label"] == "Modified Decision and Order" and r["timeline_date"] == "2026-01-16"
    assert [s["date"] for s in r["supersedes"]] == ["2022-04-07"]
    assert [m["label"] for m in r["modified_by"]] == ["Commission Order to Show Cause and Order Modifying Order"]
    assert r["modified_by"][0]["date"] == "2026-01-16"
    assert r["status"] == "entered"


def test_admin_petition_and_modification_linked():
    r = rows_for("081-0245-aea-investors-2006-fund-lp-et-al", {"Decision and Order": ISSUED})[0]
    assert r["timeline_date"] == "2010-08-31"
    assert len(r["petitions"]) == 1
    assert r["modified_by"][0]["date"] == "2013-05-02"


def test_interim_orders_are_listed_but_never_the_order():
    rows = rows_for("101-0137-hertz-global-holdings-inc-matter")
    assert len(rows) == 1
    r = rows[0]
    assert r["label"].startswith("Decision and Order") and r["timeline_date"] == "2013-07-11"
    assert {i["date"] for i in r["interim_orders"]} == {"2012-11-15", "2013-07-11"}
    assert classify("Order To Maintain Assets [Redacted Public Version]") == "interim_order"


# --- federal -------------------------------------------------------------------
BLANK_SIGNED = ("Case 1:14-cv-01420   Document 1-3   Filed 08/20/14   Page 1 of 3\nFINAL JUDGMENT\n...\n"
                "Dated: ________________\n\n\n\n_____________________________\nUnited States District Judge\n")
SIGNED = ("Case 1:24-cv-04280-SEG Document 21 Filed 09/27/24 Page 1 of 25\n...\n"
          "SO ORDERED this 27th day of September, 2024.\nUNITED STATES DISTRICT JUDGE\n")


def test_federal_one_row_per_party_group():
    rows = rows_for("022-3171-ameridebt-inc")
    notes = [r["parties_note"] for r in rows]
    assert len(rows) == 3
    assert rows[0]["order_id"] == "ftc-022-3171-ameridebt-inc" and notes[0] == "AmeriDebt, Inc."
    assert rows[1]["order_id"] == "ftc-022-3171-ameridebt-inc--pamela-pukke"
    assert rows[2]["order_id"] == "ftc-022-3171-ameridebt-inc--debtworks-inc-and-andris-pukke"
    assert all(r["forum"] == "federal_court" for r in rows)
    # the Debtworks order is posted twice: one copy is the row, the other is kept as a copy
    assert len(rows[2]["other_copies"]) == 1


def test_federal_unsigned_copy_is_proposed_and_readable_copy_kept():
    label = "Stipulated Final Judgment and Permanent Injunction As to Defendants Debtworks"
    c = case("022-3171-ameridebt-inc")
    copies = [d for d in case_documents(c) if d["label"].startswith(label)]
    assert len(copies) == 2
    # one copy is a scan (needs OCR) with an ECF header; the other has text with a blank date line
    idx = {}
    for d in case_documents(c):
        idx[d["doc_id"]] = {"status": "ok", "text_path": "t", "needs_ocr": False, "_text": ""}
    idx[copies[0]["doc_id"]].update(needs_ocr=True, _text="Document 30 Filed 01/09/06\n")
    idx[copies[1]["doc_id"]].update(_text="IT IS SO ORDERED.\nDated:\nUNITED STATES DISTRICT COURT JUDGE\n")
    rows = fo.case_orders(c, idx, read_text=lambda rec: (rec or {}).get("_text", ""))
    r = [r for r in rows if r["label"].startswith(label)][0]
    assert r["doc_id"] == copies[0]["doc_id"] and r["needs_ocr"] and r["status"] == "unknown"
    assert r["readable_copy"]["doc_id"] == copies[1]["doc_id"]
    # blank date (-2) against a date after the complaint (+1): not enough either way
    assert r["readable_copy"]["status"] == "unknown"
    assert r["readable_copy"]["score"] == -1


def test_federal_label_entered_beats_proposed_copy():
    rows = rows_for("1310172-mallinckrodt-ard-inc-questcor-pharmaceuticals")
    assert len(rows) == 1
    r = rows[0]
    assert "As Approved by United States District Court Judge" in r["label"]
    assert "label_entered" in names(r) and r["status"] == "entered"
    assert [c["kind"] for c in r["candidates"]] == ["order", "proposed_order"]


def test_federal_only_proposed_copies_posted():
    rows = rows_for("2123087-response-tree-llc", {
        "Stipulation as to Entry": "Case 2:24-cv-00001 Document 1-2 Filed 01/02/24 Page 1 of 20\n",
        "Proposed Stipulated Order": "Case 2:24-cv-00001 Document 1-3 Filed 01/02/24 Page 1 of 20\n"
                                     "SO ORDERED this _day of __ , 202_.\nUNITED STATES DISTRICT JUDGE\n"})
    assert len(rows) == 1  # the stipulation and the proposed order are copies of one instrument
    assert rows[0]["status"] == "proposed"
    assert rows[0]["forum"] == "federal_court"  # the index calls this case Administrative


def test_federal_distinct_instruments_for_same_parties_are_separate_rows():
    rows = rows_for("082-3055-publishers-business-services-inc-et-al")
    labels = [r["label"] for r in rows]
    assert "Permanent Injunction" in labels and "Stipulated Order for Monetary Judgment" in labels
    assert len({r["order_id"] for r in rows}) == len(rows)


def test_federal_two_defendant_groups_lifelock():
    rows = rows_for("072-3069-x100023-lifelock-inc-corporation")
    assert len(rows) == 2
    assert rows[1]["order_id"].endswith("--maynard")
    # the contempt-era proposed modifying order is a modification, not a third order
    assert any("Contempt" in m["label"] for m in rows[0]["modified_by"])


# --- text signals --------------------------------------------------------------
def test_text_signals_blank_and_filled():
    assert dict(fo.text_signals(BLANK_SIGNED)) == {"text_dated_blank_above_judge": -2, "text_ecf_attachment": -1}
    assert dict(fo.text_signals(SIGNED)) == {"text_so_ordered_dated": 3, "text_ecf_docket_entry": 1}
    assert dict(fo.text_signals(ISSUED)) == {"text_issued_date": 3}
    assert dict(fo.text_signals(ISSUED_BLANK)) == {"text_issued_blank": -1}
    ewing = "IT IS FURTHER ORDERED ...\nSO ORDERED, this day of \t ,2007.\n[Name of judge]\nUNITED STATES DISTRICT JUDGE\n"
    assert dict(fo.text_signals(ewing)) == {"text_so_ordered_blank": -2}
    # a certificate of service date is not the court's date
    service = "I hereby certify that on this 17th day of April 2008, a true copy was served.\n"
    assert fo.text_signals(service) == []
    caption = "UNITED STATES DISTRICT COURT\n(PROPOSED) FINAL JUDGMENT AND ORDER\n"
    assert dict(fo.text_signals(caption)) == {"text_caption_proposed": -2}
    signed_dated = "IT IS SO ORDERED.\nDated: June 2, 2019\n\n/s/ Jane Roe\nUnited States District Judge\n"
    assert dict(fo.text_signals(signed_dated)) == {"text_dated_judge_signature": 2,
                                                   "text_judge_electronic_signature": 3}
    chba = "SO ORDERED this 17thday of __M_ay___,, 2023.\n/s/ I. Leo Glasser, U.S. District Judge\n"
    assert dict(fo.text_signals(chba)) == {"text_so_ordered_dated": 3, "text_judge_electronic_signature": 3}
    # forms seen in 2021-2026 orders
    assert dict(fo.text_signals("SO ORDERED. DATED: February 23, 2023 - 14 - 23cv0313\n")) == {"text_so_ordered_dated": 3}
    assert dict(fo.text_signals("SO ORDERED: JAMES V. SELNA\nUNITED STATES DISTRICT JUDGE\nDATED: July 17, 2020\n")) \
        == {"text_so_ordered_dated": 3}
    assert dict(fo.text_signals("so ordered.\ns/James G. Carr\nSr. U.S. District Judge\nDate: 9/8/2022\n")) \
        == {"text_so_ordered_dated": 3, "text_judge_electronic_signature": 3}
    assert dict(fo.text_signals("SO ORDERED, this ___23rd___day of March, 2021.\n")) == {"text_so_ordered_dated": 3}
    assert dict(fo.text_signals("SO ORDERED, this ___9th______ day of ____August____________, 2023.\n")) \
        == {"text_so_ordered_dated": 3}
    assert dict(fo.text_signals("It is further ordered. DATED THIS 13th Day of May 2026.\n")) == {"text_so_ordered_dated": 3}
    # the parties' signature dates are not the court's
    stip = ("SO ORDERED this _____ day of ________________, 20___.\nUNITED STATES DISTRICT JUDGE\n"
            "SO STIPULATED AND AGREED:\nFor Plaintiff Federal Trade Commission:\nDated: January 26, 2021\n")
    assert dict(fo.text_signals(stip)) == {"text_so_ordered_blank": -2}
    # a handwritten day garbled by the text layer is weaker evidence than a printed date
    for garbled in ("SO ORDERED this j_ day of I UNITED STATES DISTRICT JUDGE\n",
                    "SO ORDERED, this DcAday of __ .._A~~:-'-A-----~.\\ ___ , 2015\n",
                    "SO ORDERED this ~dayof !)-1~\\ ,2016.\n"):
        assert dict(fo.text_signals(garbled)) == {"text_so_ordered_handwritten_day": 2}, garbled
    assert dict(fo.text_signals("SO ORDERED this_ day of _____ _, 2021.\n")) == {"text_so_ordered_blank": -2}
    flsd = "Case 0:15-cv-61034-JIC Document 143 Entered on FLSD Docket 08/06/2024 Page 1 of 11\n"
    assert dict(fo.text_signals(flsd)) == {"text_ecf_docket_entry": 1}


def test_label_signals_and_parties():
    assert dict(fo.label_signals("[Proposed] Stipulated Order For Permanent Injunction")) == {"label_proposed": -3}
    assert dict(fo.label_signals("Stipulated Order (entered)")) == {"label_entered": 3}
    assert dict(fo.label_signals("Decision and Order [Including Exhibit A]")) == {}
    assert dict(fo.label_signals("Decision and Order C-4733")) == {"label_docket_c_number": 2}
    assert fo.parties_note("Stipulation as to Entry of Order for Permanent Injunction") is None
    assert fo.parties_note("Order for Permanent Injunction as to Defendant John Doe") == "Defendant John Doe"
    assert fo.parties_key("Defendants Debtworks, Inc. and Andris Pukke") == \
        fo.parties_key("Defendants DebtWorks Inc and Andris Pukke")
    assert fo.parties_note("Consent Judgment (Defendant John Lucidi)") == "Defendant John Lucidi"
    assert fo.parties_note("Judgment and Permanent Injunction - Jay Wigdore") == "Jay Wigdore"
    assert fo.parties_note("iHeart Decision and Order") == "iHeart"
    assert fo.parties_note("Final Decision and Order (Public Version)") is None
    assert fo.parties_note("Appendix A to Proposed Decision and Order") is None
    assert fo.parties_note("Final Order ... as to Defendants Lanier Law LLC and Rogelio (Roger) Robles") == \
        "Defendants Lanier Law LLC and Rogelio (Roger) Robles"
    for a in ("Agreement Containing Consent Order", "Agreement with Respondent Google LLC Containing Consent Order",
              "BetterHelp Agreement Containing Consent Order", "Agreement Regarding Final Order"):
        assert fo.AGREEMENT.search(a), a
    assert not fo.AGREEMENT.search("Stipulated Settlement Agreement and Order for Permanent Injunction")
    assert fo.status_from(2, "federal_court", []) == "unknown"  # weak signals alone are not enough
    assert fo.status_from(-3, "administrative", [("text_issued_blank", -1)]) == "unknown"
    assert fo.status_from(-3, "administrative", [("label_proposed", -3)]) == "proposed"


def test_admin_only_consent_agreement_posted_is_one_proposed_row():
    rows = rows_for("202-3047-hempmecbd-matter")
    assert len(rows) == 1
    r = rows[0]
    assert r["label"] == "Agreement Containing Consent Order"
    assert r["timeline_date"] == "2021-03-05"  # the latest agreement
    assert "only_consent_agreement_posted" in names(r)
    assert r["status"] == "proposed"
    assert [c["doc_id"] for c in r["other_copies"] + r["supersedes"]]  # the earlier agreement is listed
