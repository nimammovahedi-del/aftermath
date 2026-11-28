from datetime import date
from pipeline import clocks, verify, schema

SRC = """IT IS FURTHER ORDERED that Respondent, within sixty (60) days after the
effective date of this Order, must delete or de-
stroy all Covered Information “collected” from consumers.
This Order will terminate twenty (20) years from the date of its issuance."""


def test_quote_survives_linebreaks_hyphens_and_curly_quotes():
    o = {"obligations": [
        {"quote": 'must delete or destroy all Covered Information "collected" from consumers'},
        {"quote": "within sixty (60) days [...] This Order will terminate twenty (20) years"},
        {"quote": "must pay a civil penalty of five million dollars to the Commission"},
    ]}
    r = verify.verify_order(o, SRC)
    assert [x["quote_verified"] for x in o["obligations"]] == [True, True, False]
    assert r["verified"] == 2 and r["failed"] == 1


def test_short_quotes_never_verify():
    o = {"obligations": [{"quote": "this Order"}]}
    assert verify.verify_order(o, SRC)["failed"] == 1


def test_clock_math():
    assert clocks.add(date(2024, 1, 31), 1, "months") == date(2024, 2, 29)
    assert clocks.add(date(2024, 2, 29), 20, "years") == date(2044, 2, 29)
    assert clocks.add(date(2024, 3, 1), 3, "business_days") == date(2024, 3, 6)
    assert clocks.resolve({"anchor": "issuance", "amount": 60, "unit": "days"}, {"issuance": "2024-03-01"}) == "2024-04-30"
    assert clocks.resolve({"anchor": "entry", "amount": 60, "unit": "days"}, {}) is None


def test_status_is_neutral_and_never_guesses():
    ob = {"deadline": {"anchor": "issuance", "amount": 60, "unit": "days"},
          "duration": {"anchor": "issuance", "amount": 20, "unit": "years"}}
    a = {"issuance": "2024-03-01"}
    assert clocks.status(ob, a, date(2024, 3, 15)) == "not_yet_due"
    assert clocks.status(ob, a, date(2025, 1, 1)) == "no_public_evidence"
    assert clocks.status(ob, a, date(2025, 1, 1), has_evidence=True) == "evidence_on_record"
    assert clocks.status(ob, a, date(2045, 1, 1)) == "expired"
    assert clocks.status(ob, {}, date(2030, 1, 1)) == "due_date_unknown"  # unknown anchor
    assert clocks.status({**ob, "status_override": "modified"}, a, date(2025, 1, 1)) == "modified"


def test_status_continuing_duties_and_unknown_dates():
    a = {"issuance": "2024-03-01"}
    term = {"anchor": "issuance", "amount": 20, "unit": "years"}
    today = date(2025, 1, 1)
    # continuing duties: prohibitions, the term clause, anything with a duration and no deadline
    assert clocks.status({"category": "prohibition", "deadline": None, "duration": None}, a, today) == "in_force"
    assert clocks.status({"category": "term", "duration": term}, a, today) == "in_force"
    assert clocks.status({"category": "recordkeeping", "duration": term}, a, today) == "in_force"
    assert clocks.status({"category": "prohibition", "duration": term}, {}, today) == "in_force"  # end not computable
    assert clocks.status({"category": "notice", "duration": {"anchor": "event", "event": "X", "until_event": True}},
                         a, today) == "in_force"
    assert clocks.status({"category": "prohibition", "duration": term}, a, date(2044, 3, 2)) == "expired"
    # deadline cases
    eff = {"anchor": "effective", "amount": 30, "unit": "days"}
    ev = {"anchor": "event", "event": "Divestiture Date", "amount": 10, "unit": "days"}
    assert clocks.status({"category": "payment", "deadline": eff}, a, today) == "due_date_unknown"
    assert clocks.status({"category": "divestiture", "deadline": ev, "duration": term}, a, today) == "due_date_unknown"
    assert clocks.status({"category": "notice", "deadline": {"anchor": "fixed_date", "date": "2030-01-01"}}, a, today) == "not_yet_due"
    # a one-time duty with no deadline and no duration
    assert clocks.status({"category": "affirmative_act", "deadline": None, "duration": None}, a, today) == "no_public_evidence"
    assert clocks.status({"category": "affirmative_act", "deadline": {"anchor": "none"}}, a, today) == "no_public_evidence"
    # precedence: override > expired > evidence > deadline > in_force
    ob = {"category": "prohibition", "deadline": eff, "duration": term}
    assert clocks.status({**ob, "status_override": "ended_early"}, a, date(2050, 1, 1)) == "ended_early"
    assert clocks.status(ob, a, date(2050, 1, 1), has_evidence=True) == "expired"
    assert clocks.status(ob, a, today, has_evidence=True) == "evidence_on_record"
    assert clocks.status(ob, a, today) == "due_date_unknown"


def test_schema_validator():
    good = {"order_id": "ftc-c4842", "record_type": "order", "forum": "administrative", "agency": "FTC", "title": "t",
            "source_url": "u", "source_sha256": "h", "respondents": [{"name_as_written": "X Inc."}],
            "obligations": [{"clause": "II.A", "summary": "s", "category": "affirmative_act",
                             "quote": "q", "who": "Respondent",
                             "deadline": {"anchor": "issuance", "amount": 60, "unit": "days"}}]}
    assert schema.validate(good) == []
    bad = {**good, "obligations": [{**good["obligations"][0], "category": "nope",
                                    "deadline": {"anchor": "issuance", "unit": "days"}}]}
    assert len(schema.validate(bad)) == 2


def test_schema_v2_rules():
    base = {"order_id": "x", "record_type": "order", "forum": "federal", "agency": "FTC", "title": "t",
            "source_url": "u", "source_sha256": "h", "respondents": [{"name_as_written": "X"}],
            "obligations": [{"clause": "I", "summary": "s", "category": "payment", "quote": "q", "who": "D",
                             "amount_usd": 594987.9,
                             "duration": {"anchor": "event", "event": "Effective Date", "until_event": True}}]}
    errs = schema.validate(base)
    assert any("bad forum" in e for e in errs) and any("judgment_usd" in e for e in errs) and len(errs) == 2
    assert clocks.resolve({"anchor": "event", "event": "x", "until_event": True}, {"event": "2020-01-01"}) is None


def test_federal_register_text_quirks():
    src = "Defendants shall divest the ``Divestiture Assets'' within\n[[Page 12345]]\nninety (90) calendar days after the filing of the Complaint."
    o = {"obligations": [{"quote": 'Defendants shall divest the "Divestiture Assets" within ninety (90) calendar days'}]}
    assert verify.verify_order(o, src)["verified"] == 1
