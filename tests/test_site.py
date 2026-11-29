"""Site build: clock charts, search index, static assets, home page, brand and base URL."""
import inspect
import json
import re
from datetime import date
from pathlib import Path

from pipeline import build, charts, labels

ROOT = Path(__file__).parent / "fixtures" / "build_root"
SITE = Path(build.ROOT) / "site"


def run(tmp_path, today="2024-04-15"):
    out = tmp_path / "dist"
    report = build.build(out, date.fromisoformat(today), "https://test.example", ROOT, generated_at="2026-01-01T00:00:00Z")
    return out, report


def ob(clause="I", **kw):
    base = {"clause": clause, "anchor": f"c-{clause}", "summary": f"Duty {clause}", "category": "affirmative_act",
            "due_date": None, "term_end": None, "term_start": None, "recurring": None, "continuing_no_end": False}
    return {**base, **kw}


def order(*obs, proposed=False, order_date="2023-07-19"):
    return {"proposed": proposed, "order_date": order_date, "obligations": list(obs)}


# --------------------------------------------------------------------------- charts: date maths

def test_frac_year():
    assert charts.frac_year(date(2024, 1, 1)) == 2024.0
    assert charts.frac_year(date(2024, 7, 2)) == 2024 + 183 / 366   # leap year
    assert charts.frac_year(date(2023, 7, 2)) == 2023 + 182 / 365


def test_recurring_marks_include_end_and_clamp_month_ends():
    marks = charts.recurring_marks(date(2024, 7, 19), date(2033, 7, 19), 1, "years")
    assert len(marks) == 10 and marks[0] == date(2024, 7, 19) and marks[-1] == date(2033, 7, 19)
    feb = charts.recurring_marks(date(2024, 1, 31), date(2024, 4, 30), 1, "months")
    assert feb == [date(2024, 1, 31), date(2024, 2, 29), date(2024, 3, 31), date(2024, 4, 30)]


def test_row_kinds_and_omitted_duties():
    o = order(
        ob("A", due_date="2023-07-26"),                                                   # one-time
        ob("B", term_start="2023-07-19", term_end="2033-07-19"),                          # continuing
        ob("C", due_date="2024-07-19", term_start="2023-07-19", term_end="2033-07-19",
           recurring={"amount": 1, "unit": "years"}),                                     # repeating
        ob("D", category="prohibition", continuing_no_end=True),                          # no end date
        ob("E"),                                                                          # no date at all
        ob("F", term_start=None, term_end="2030-01-01"),                                  # end without start: no bar
    )
    rows = charts.clock_rows(o)
    kinds = {r["clause"]: r["kind"] for r in rows}
    assert kinds == {"A": "due", "B": "bar", "C": "recurring", "D": "open"}
    assert [r["clause"] for r in rows] == ["A", "C", "B", "D"]   # diamonds, repeats, bars, open-ended
    rec = next(r for r in rows if r["kind"] == "recurring")
    assert len(rec["marks"]) == 10
    open_row = next(r for r in rows if r["kind"] == "open")
    assert open_row["start"] == date(2023, 7, 19) and open_row["end"] is None


def test_open_ended_needs_an_order_date_and_proposed_orders_draw_nothing():
    assert charts.clock_rows(order(ob("D", category="prohibition", continuing_no_end=True), order_date=None)) == []
    assert charts.clock_rows(order(ob("A", due_date="2023-07-26"), proposed=True)) == []


def test_clock_svg_draws_today_and_links_rows():
    rows = charts.clock_rows(order(ob("A", due_date="2023-07-26"), ob("B", term_start="2023-07-19", term_end="2033-07-19")))
    svg = charts.clock_svg(rows, date(2026, 11, 29), link_base="/orders/x/")
    assert svg.startswith("<svg") and svg.endswith("</svg>")
    assert 'class="ck-today"' in svg and ">TODAY<" in svg
    assert 'href="/orders/x/#c-A"' in svg and 'href="/orders/x/#c-B"' in svg
    assert svg.count('class="ck-dia"') == 1 and svg.count('class="ck-bar"') == 1
    years = [int(y) for y in re.findall(r'class="ck-yr"[^>]*>(\d{4})<', svg)]
    assert years[0] == 2023 and years[-1] == 2034
    assert charts.clock_svg([], date(2026, 1, 1)) == ""


def test_clock_svg_escapes_text():
    rows = charts.clock_rows(order(ob("A<b>", due_date="2023-07-26", summary='Pay "$5" & <go>')))
    svg = charts.clock_svg(rows, date(2024, 1, 1))
    assert "<b>" not in svg and "&lt;go&gt;" in svg and "&amp;" in svg


def test_pick_rows_is_deterministic_and_capped():
    obs = [ob(f"D{i}", due_date=f"2024-0{i + 1}-01") for i in range(6)] + \
          [ob(f"B{i}", term_start="2023-07-19", term_end=f"20{30 + i}-07-19") for i in range(4)] + \
          [ob("P", category="prohibition", continuing_no_end=True)]
    rows = charts.clock_rows(order(*obs))
    pick = charts.pick_rows(rows, 8)
    assert len(pick) == 8 and pick == charts.pick_rows(rows, 8)
    assert sum(r["kind"] == "due" for r in pick) == 4
    assert any(r["kind"] == "open" for r in pick)
    assert {r["clause"] for r in pick if r["kind"] == "bar"} == {"B3", "B2", "B1"}   # longest first


# --------------------------------------------------------------------------- build: pages, search, static

def test_order_pages_carry_a_chart_only_when_two_duties_are_drawable(tmp_path):
    out, _ = run(tmp_path)
    for slug in ("alpha", "beta", "theta"):
        html = (out / "orders" / slug / "index.html").read_text()
        assert '<svg class="clock"' in html
        assert re.search(r"\d+ of \d+ duties are drawn", html)
    assert '<svg class="clock"' not in (out / "orders" / "gamma" / "index.html").read_text()  # proposed


def test_search_index(tmp_path):
    out, r = run(tmp_path)
    idx = json.loads((out / "data" / "search.json").read_text())
    assert {o["u"] for o in idx} == {f"/orders/{s}/" for s in ("alpha", "beta", "gamma", "theta", "zeta")}
    assert all(set(o) == {"t", "r", "n", "u", "d"} for o in idx)
    alpha = next(o for o in idx if o["u"] == "/orders/alpha/")
    assert alpha["r"] == ["Alpha Inc."] and "C-0001" in alpha["n"]
    assert r["search_index_bytes"] == (out / "data" / "search.json").stat().st_size
    assert r["search_index_bytes"] < 1024 * 1024


def test_static_assets_are_copied_and_counted(tmp_path):
    out, r = run(tmp_path)
    for rel in ("static/site.css", "static/site.js", "static/favicon.svg",
                "static/fonts/inter-latin-opsz-normal.woff2", "static/fonts/LICENSE-Inter.txt"):
        assert (out / rel).is_file(), rel
    assert r["static_files"] == sum(1 for p in (out / "static").rglob("*") if p.is_file())
    assert r["limits"]["file_count"] == sum(1 for p in out.rglob("*") if p.is_file())
    html = (out / "index.html").read_text()
    assert 'href="/static/site.css"' in html and 'src="/static/site.js"' in html
    assert "fonts.googleapis" not in html and "http://" not in html.split("<main")[0].replace("http://www.w3.org", "")


def test_home_renders_from_fixture_data(tmp_path):
    out, r = run(tmp_path)
    html = (out / "index.html").read_text()
    n_orders, n_duties = len(r["published"]), r["obligations_published"]
    assert f'data-count="{n_orders}"' in html and f'data-count="{n_duties}"' in html
    assert f"The ledger holds <span data-count=\"{n_duties}\">{n_duties:,}</span>" in html
    # nothing from the real data set is hard-coded into the page
    for fact in ("13,062", "613", "$25,000,000", "Amazon", "3,417"):
        assert fact not in html, fact
    # status bars use the labels and add up to every duty
    counts = [int(c) for c in re.findall(r'<div class="st2 bar-\w+">.*?data-count="(\d+)"', html)]
    assert sum(counts) == n_duties
    for key, s in labels.load()["statuses"].items():
        if key in r["export_statuses"]:
            assert s["label"] in html
    assert labels.load()["site"]["no_public_record_note"] in html
    assert "Fig. 01" in html and 'class="figsvg"' in html


def test_home_omits_example_sections_without_a_suitable_order(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "pick_example", lambda orders: None)
    out, _ = run(tmp_path)
    html = (out / "index.html").read_text()
    assert "Fig. 02" not in html and "Fig. 03" not in html
    assert "What is on the record." in html


def test_pick_example_prefers_named_order_then_longest_term():
    def o(oid, od, end, proposed=False, shown=3):
        return {"order_id": oid, "proposed": proposed, "order_date": od, "last_end": end, "clock_shown": shown}
    named = o(build.EXAMPLE_ORDER_ID, "2023-07-19", "2033-07-19")
    long_ = o("ftc-long", "2010-01-01", "2040-01-01")
    assert build.pick_example([long_, named]) is named
    assert build.pick_example([long_, o("ftc-short", "2020-01-01", "2025-01-01")]) is long_
    assert build.pick_example([o(build.EXAMPLE_ORDER_ID, None, None, proposed=True)]) is None


def test_number_words_and_money():
    assert build.number_words(20) == "twenty" and build.number_words(3) == "three" and build.number_words(25) == "25"
    assert build.money_short(25_000_000) == "$25M" and build.money_short(1_250_000) == "$1.25M"
    assert build.money_short(40_000) == "$40K" and build.money_short(950) == "$950"


# --------------------------------------------------------------------------- brand, base URL, neutral styling

def test_brand_is_decretal_and_default_base_url(tmp_path):
    assert inspect.signature(build.build).parameters["base_url"].default == "https://decretal.pages.dev"
    assert "https://decretal.pages.dev" in inspect.getsource(build.main)
    out, _ = run(tmp_path)
    for rel in ("index.html", "orders/index.html", "orders/alpha/index.html", "deadlines/index.html",
                "method/index.html", "404.html"):
        html = (out / rel).read_text()
        assert "Decretal" in html and "Aftermath" not in html, rel
    assert labels.load()["site"]["name"] == "Decretal"


def test_no_public_evidence_never_uses_the_accent_or_warning_styling():
    css = (SITE / "static" / "site.css").read_text()
    for rule in re.findall(r"([^{}]*\{[^}]*\})", css):
        sel, body = rule.split("{", 1)
        if "npe" in sel:
            assert not re.search(r"--acc|#f40000|red|orange|yellow|#f[0-9a-f]{2}0{2}", body, re.I), rule
    assert build.STATUS_STYLE["no_public_evidence"] == "npe"


def test_order_page_keeps_anchors_and_notices(tmp_path):
    out, _ = run(tmp_path)
    html = (out / "orders" / "gamma" / "index.html").read_text()
    assert labels.load()["notices"]["proposed"] in html
    assert labels.load()["display_states"]["proposed"]["label"] in html
    assert re.search(r'<section class="drow" id="c-[^"]+"', html)
