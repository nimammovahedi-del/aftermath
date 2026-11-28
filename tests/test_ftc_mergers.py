from pipeline import ftc_mergers as fm


def test_after_kind_rules():
    k = fm.after_kind
    assert k("Commission Letter Approving the Divestiture of Penn Traffic Supermarket Business Assets") == "approval_letter"
    assert k("Letter Appointing Monitor and Approving Monitor Agreement") == "approval_letter"
    assert k("Commission Letter Granting Request For Extension of Time Within Which To Effect Divestiture") == "approval_letter"
    assert k("Petition of Linde AG, Praxair Inc., and Linde PLC For Approval of the Proposed Divestiture") == "application"
    assert k("Petition of Divestiture Trustee for Approval of Proposed Divestiture to Moran Foods, Inc.") == "application"
    assert k("Application for Approval of Change in Divestiture Document") == "application"
    assert k("Interim Monitor Agreement") == "monitor_agreement"
    assert k("Petition of Northrop Grumman to Reopen and Set Aside Decision and Order") == "reopen_petition"
    assert k("Commission Order Granting in Part and Denying in Part Respondents' Petition to Reopen") == "order_on_petition"
    assert k("List of Divested Assets") == "divestiture_list"
    # litigation housekeeping is not evidence of what happened after an order
    assert k("Administrative Law Judge's Order Granting Motion for Extension of Time") is None
    assert k("Order Granting Respondent JUUL Labs, Inc.'s Third Motion for In Camera Treatment") is None
    assert k("Commission Order Granting Continuance") is None
    assert k("Decision and Order") is None


def test_uncollected_rule():
    assert fm.is_competition_matter(["211 0187"]) is True
    assert fm.is_competition_matter(["002-3256"]) is False
    assert fm.is_competition_matter([]) is None
    assert fm.looks_merger({"matter_numbers": ["211 0187"], "title": "A/B", "summary": "to settle charges that the acquisition"})
    assert fm.looks_merger({"matter_numbers": ["211 0187"], "title": "A/B", "summary": ""})  # competition, no summary
    assert not fm.looks_merger({"matter_numbers": ["211 0187"], "title": "A", "summary": "price fixing among dentists"})
    assert not fm.looks_merger({"matter_numbers": ["202 3047"], "title": "A", "summary": "deceptive claims after it merged"})
    assert fm.looks_merger({"matter_numbers": [], "title": "A", "summary": "divest two hospitals"})


def _case(slug, tags, timeline):
    return {"slug": slug, "title": slug.title(), "url": "u/" + slug, "tags": tags, "timeline": timeline,
            "matter_numbers": ["211 0001"], "docket_numbers": ["C-4000"], "last_updated": "2022-01-01"}


def test_build_rows_and_summary():
    tl = [{"date": "2022-01-01", "documents": [
              {"label": "Decision and Order", "url": "https://x/do.pdf"},
              {"label": "Order to Maintain Assets", "url": "https://x/oma.pdf"}]},
          {"date": "2022-06-01", "documents": [
              {"label": "Commission Letter Approving Divestiture to Buyer Co.", "url": "https://x/l.pdf"},
              {"label": "Application for Approval of Proposed Divestiture to Buyer Co.", "url": "https://x/a.pdf"}]}]
    cases = [_case("a-merger", ["Competition", "Merger"], tl), _case("b-consumer", ["Consumer Protection"], tl),
             _case("c-litigated", ["Merger"], [])]
    from pipeline.ftc_docs import doc_id
    orders = [{"slug": "a-merger", "order_id": "ftc-a-merger", "status": "entered", "label": "Decision and Order",
               "doc_id": doc_id("https://x/do.pdf", "Decision and Order"), "url": "https://x/do.pdf",
               "timeline_date": "2022-01-01", "modified_by": []}]
    oma = doc_id("https://x/oma.pdf", "Order to Maintain Assets")
    docs = [{"doc_id": oma, "status": "ok", "text_path": "t/oma.txt"}]
    index = [{"slug": "a-merger"}, {"slug": "old-1", "matter_numbers": ["991 0001"], "title": "X", "summary": "acquisition",
                                    "last_updated": "1999-05-05"},
             {"slug": "old-2", "matter_numbers": ["992 0001"], "title": "Y", "summary": "acquisition", "last_updated": "1999-05-05"}]
    rows, s = fm.build(cases, orders, docs, index)
    assert [r["slug"] for r in rows] == ["a-merger", "c-litigated"]
    a = rows[0]
    assert a["has_order"] and a["orders"][0]["order_id"] == "ftc-a-merger"
    assert a["interim_orders"] == [{"doc_id": oma, "label": "Order to Maintain Assets", "date": "2022-01-01",
                                    "url": "https://x/oma.pdf", "download_status": "ok", "text_path": "t/oma.txt"}]
    assert sorted(x["kind"] for x in a["after_order"]) == ["application", "approval_letter"]
    assert not rows[1]["has_order"]
    assert s["merger_cases_parsed"] == 2 and s["with_order"] == 1 and s["with_interim_order"] == 1
    assert s["uncollected_estimate"] == 1 and s["uncollected_by_decade"] == {"1990s": 1}
