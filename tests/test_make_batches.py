import json

from pipeline import make_batches as mb


def row(oid, status="entered", date="2024-01-01", ocr=False, text="x" * 100, tmp=None, doc="d1", lu="2024-02-01"):
    tp = None
    if text is not None:
        p = tmp / (oid + ".txt")
        p.write_text(text)
        tp = str(p)
    return {"order_id": oid, "slug": oid[4:], "title": "T", "label": "Decision and Order", "url": "u",
            "doc_id": doc, "sha256": "s", "text_path": tp, "needs_ocr": ocr, "forum": "administrative",
            "timeline_date": date, "status": status, "parties_note": None, "case_last_updated": lu}


def test_select_order_filters_and_sorting(tmp_path):
    rows = [row("ftc-a", "proposed", tmp=tmp_path), row("ftc-b", "unknown", "2022-01-01", tmp=tmp_path),
            row("ftc-c", "entered", "2025-01-01", tmp=tmp_path), row("ftc-d", ocr=True, tmp=tmp_path),
            row("ftc-e", text=None, tmp=tmp_path), row("ftc-f", lu="2019-05-05", tmp=tmp_path)]
    entries, stats = mb.select(rows, "2021-01-01", root=str(tmp_path))
    assert [e["order_id"] for e in entries] == ["ftc-c", "ftc-b", "ftc-a"]  # proposed last
    assert stats == {"rows": 5, "no_text": 1, "needs_ocr": 1, "already_v2": 0, "queued": 3}
    e = entries[0]
    assert e["output_path"].endswith("extracted/ftc/c.json")
    assert set(e) >= {"order_id", "slug", "title", "order_url", "sha256", "order_doc_id", "text_path",
                      "forum_guess", "timeline_date", "status", "parties_note"}


def test_batches_cap_orders_and_chars():
    es = [{"text_length": 100_000} for _ in range(5)] + [{"text_length": 10} for _ in range(12)] + [{"text_length": 400_000}]
    bs = mb.batches(es)
    assert [len(b) for b in bs] == [3, 10, 4, 1]
    assert all(sum(e["text_length"] for e in b) <= 350_000 or len(b) == 1 for b in bs)


def test_v2_valid_requires_guide_and_same_doc(tmp_path, monkeypatch):
    text = tmp_path / "t.txt"
    text.write_text("Respondent shall not misrepresent the privacy of any product or service it sells.")
    ob = {"clause": "I", "summary": "No misrepresentation.", "category": "prohibition", "who": "Respondent",
          "quote": "Respondent shall not misrepresent the privacy of any product or service"}
    d = {"order_id": "ftc-x", "record_type": "order", "agency": "FTC", "title": "X", "source_url": "u",
         "source_sha256": "s", "source_doc_id": "d1", "text_path": str(text), "forum": "administrative",
         "respondents": [{"name_as_written": "X Inc."}], "obligations": [ob],
         "extraction": {"guide": "v2"}}
    p = tmp_path / "x.json"
    p.write_text(json.dumps(d))
    assert mb.is_v2_valid(str(p), "d1")
    assert not mb.is_v2_valid(str(p), "d2")  # read from another copy
    d["extraction"] = {}
    p.write_text(json.dumps(d))
    assert not mb.is_v2_valid(str(p), "d1")  # v1 file


def test_write_removes_stale(tmp_path):
    (tmp_path / "batch-0009.json").write_text("{}")
    res = mb.write([[{"text_length": 5, "order_id": "ftc-a"}]], str(tmp_path))
    assert res["removed_stale"] == 1 and (tmp_path / "batch-0001.json").exists()
