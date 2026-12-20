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


# --------------------------------------------------------------------------- orders views, deadlines, method

from pipeline import views  # noqa: E402


def test_bars_svg_links_counts_and_marker():
    rows = [{"label": 2020, "count": 3, "href": "#y-2020"}, {"label": 2021, "count": 0}, {"label": 2022, "count": 1, "cls": "past"}]
    svg = charts.bars_svg(rows, marker=1.5, title="t")
    assert svg.startswith("<svg") and svg.endswith("</svg>")
    assert 'href="#y-2020"' in svg and svg.count('class="vb') >= 2 and 'class="vb past"' in svg
    assert 'class="ck-today"' in svg
    assert charts.bars_svg([]) == ""


def test_company_names_group_only_by_exact_normalised_string():
    assert views.norm_name("Alpha Inc.") == views.norm_name("ALPHA  INC") == views.norm_name(" alpha inc,")
    assert views.norm_name("Alpha Incorporated") != views.norm_name("Alpha Inc.")
    def o(oid, *names):
        return {"order_id": oid, "list_date": "2024-01-01", "obligations": [{}],
                "respondents": [{"name_as_written": n} for n in names]}
    g = views.company_groups([o("a", "Alpha Inc."), o("b", "ALPHA INC"), o("c", "Alpha Incorporated"), o("d", "3M Co")])
    by = {r["key"]: r for r in g["rows"]}
    assert len(by["alpha inc"]["orders"]) == 2 and by["alpha inc"]["variants"] == 2
    assert by["alpha inc"]["name"] == "Alpha Inc."          # ties prefer the form not in capitals
    assert "alpha incorporated" in by and by["3m co"]["letter"] == "#"
    assert [L["l"] for L in g["letters"]][-1] == "#"


def test_orders_views_are_prerendered(tmp_path):
    out, r = run(tmp_path)
    n = len(r["published"])
    for rel in ("orders/index.html", "orders/year/index.html", "orders/company/index.html", "orders/duty/index.html"):
        html = (out / rel).read_text()
        for href in ("/orders/", "/orders/year/", "/orders/company/", "/orders/duty/"):
            assert f'class="vtab' in html and f'href="{href}"' in html, (rel, href)
        assert 'id="oq"' in html and 'action="/orders/"' in html
        assert html.count('aria-current="page"') == 2, rel   # the nav tab and the view tab
    allp = (out / "orders" / "index.html").read_text()
    assert 'id="otbl"' in allp and 'data-sort="d"' in allp and 'class="bars mini"' in allp
    assert allp.count('<tr>') - 1 == n                   # every order rendered without JS
    year = (out / "orders" / "year" / "index.html").read_text()
    assert 'href="/orders/year/#y-2024"' in year and 'id="y-2024"' in year
    comp = (out / "orders" / "company" / "index.html").read_text()
    assert "Alpha Inc." in comp and "shown as written in each order" in comp and 'id="l-A"' in comp
    duty = (out / "orders" / "duty" / "index.html").read_text()
    for k in {ob["category"] for f in ("alpha", "beta") for ob in json.loads((ROOT / "data" / "extracted" / "ftc" / f"{f}.json").read_text())["obligations"]}:
        assert f'id="k-{k}"' in duty, k
    for h in (allp, year, comp, duty):
        assert "$" not in re.sub(r"<script.*?</script>", "", h, flags=re.S).split("<main")[1].split("</main>")[0]  # no money totals


def test_orders_list_json_is_small_and_complete(tmp_path):
    import gzip
    out, r = run(tmp_path)
    raw = (out / "data" / "orders-list.json").read_bytes()
    rows = json.loads(raw)
    assert {o["u"] for o in rows} == {f"/orders/{s}/" for s in ("alpha", "beta", "gamma", "theta", "zeta")}
    assert all(set(o) == {"t", "r", "n", "u", "d", "c", "f", "s", "k"} for o in rows)
    assert len(gzip.compress(raw)) < 100 * 1024 and r["orders_list_bytes"] == len(raw)


def test_deadlines_page_has_charts_switch_and_filters(tmp_path):
    out, _ = run(tmp_path, today="2024-04-15")
    html = (out / "deadlines" / "index.html").read_text()
    assert 'class="chartw scrollx mbars"' in html and 'class="ck-today"' in html
    assert 'id="m-2024-04"' in html and 'href="#m-2024-04"' in html
    assert 'data-panel="up"' in html and 'data-panel="past"' in html and 'id="dq"' in html
    assert re.search(r'<tr class="drw" data-kind="\w+"', html)
    assert "rbars" in html and "LAST COMPUTED END DATE" in html
    assert "Duties counted from a date that is not public, and proposed orders, are not listed." in html
    for s in labels.load()["statuses"].values():
        assert s["explanation"].replace("'", "&#39;") in html


def test_method_page_is_diagrams_with_folded_prose(tmp_path):
    out, r = run(tmp_path)
    html = (out / "method" / "index.html").read_text()
    for a in ("sources", "reading", "quotes", "dates", "statuses", "data", "corrections", "legal"):
        assert f'id="{a}"' in html, a
    assert 'class="figsvg mflow"' in html and html.count('<details class="more">') >= 6
    assert "The quoted order text is the authority, not the summary." in html
    main = html.split("<main")[1].split("</main>")[0]
    tail = main.split('id="corrections"')[1].split("</section>")[0]
    assert "The quoted order text is the authority" in tail and "<details" not in tail
    assert "Summaries are written by the program" not in html and "can still contain errors" not in html
    assert f'data-count="{len(r["published"])}"' in html and "93" in html
    for key, s in labels.load()["statuses"].items():
        assert s["label"] in html
    assert "do not say whether any party has or has not complied" in main.split('id="statuses"')[1].split("<details")[0]


def test_no_placeholder_or_ai_wording_anywhere(tmp_path):
    out, _ = run(tmp_path)
    pages = list(out.rglob("*.html"))
    assert len(pages) >= 10
    for p in pages:
        t = p.read_text()
        for bad in ("CONTACT_EMAIL_TBD", "AI model", "Claude", "language model"):
            assert bad not in t, (p, bad)
    for src in list((SITE / "templates").glob("*.html")) + [SITE / "labels.json"]:
        t = src.read_text()
        assert not re.search(r"\bAI\b|\bmodels?\b|\bClaude\b|\bLLM\b", t), src


def test_every_page_has_share_tags_and_icons(tmp_path):
    out, _ = run(tmp_path)
    for p in out.rglob("*.html"):
        t = p.read_text()
        m = re.search(r'<meta property="og:image" content="([^"]+)">', t)
        assert m and m.group(1).startswith("https://") and m.group(1).endswith("/static/og.png"), p
        assert re.search(r'<meta property="og:url" content="https://[^"]+">', t), p
        assert 'name="twitter:card" content="summary_large_image"' in t and 'name="description"' in t
        assert 'rel="apple-touch-icon"' in t and 'href="/static/site.webmanifest"' in t
    for f in ("favicon.svg", "favicon-32.png", "favicon-48.png", "apple-touch-icon.png", "icon-192.png",
              "icon-512.png", "og.png", "site.webmanifest"):
        assert (out / "static" / f).is_file(), f
    man = json.loads((out / "static" / "site.webmanifest").read_text())
    assert man["name"] == "Decretal" and man["theme_color"] == "#F40000"
    yr = (out / "orders" / "year" / "index.html").read_text()
    assert '<meta property="og:url" content="https://test.example/orders/year/">' in yr


# --------------------------------------------------------------------------- narrow screens

def test_clock_html_keeps_rows_links_and_today_inside_the_track():
    rows = charts.clock_rows(order(ob("A", due_date="2023-07-26"), ob("B<i>", term_start="2023-07-19", term_end="2033-07-19"),
                                   ob("C", category="prohibition", continuing_no_end=True)))
    html = charts.clock_html(rows, date(2026, 11, 29), link_base="/orders/x/", title="t")
    assert html.startswith('<div class="ckm"') and html.endswith("</div>")
    assert html.count('<li><a class="ckm-r') == 3
    assert 'href="/orders/x/#c-A"' in html and "<i>" not in html and "B&lt;i&gt;" in html
    assert html.count('class="ck-dia"') == 1 and html.count('class="ck-bar"') == 1 and "ck-bar ck-open" in html
    assert "ckm-now" in html and ">TODAY<" in html
    assert "(due 2023-07-26)" in html   # the date is in the text for screen readers
    for v in re.findall(r"(?:left|width):(-?[\d.]+)%", html):
        assert 0 <= float(v) <= 100
    years = [int(y) for y in re.findall(r"<span style=\"left:[\d.]+%\">(\d{4})</span>", html)]
    assert 2 <= len(years) <= 6   # few enough labels to read on a phone
    assert charts.clock_html([], date(2026, 1, 1)) == ""


def test_pages_carry_the_phone_variants_and_list_markup(tmp_path):
    out, _ = run(tmp_path)
    for slug in ("alpha", "beta", "theta"):
        html = (out / "orders" / slug / "index.html").read_text()
        assert '<div class="ckmw"><div class="ckm"' in html and 'class="chartw scrollx ckd"' in html
        assert '<div class="chipr"><button type="button" class="chip on" data-kind=""' in html
    home = (out / "index.html").read_text()
    assert 'class="ckmw dark"' in home and re.search(r'<button type="button" data-i="0" data-sub="[^"]+"', home)
    allp = (out / "orders" / "index.html").read_text()
    for m in re.finditer(r'class="num">(\d+)<span class="u"> (\w+)</span>', allp):
        assert m.group(2) == ("duty" if m.group(1) == "1" else "duties")
    assert allp.count('<span class="u">') == allp.count('<tr>') - 1
    assert allp.count('<div class="chipr') == 3 and 'data-ph-short="' in allp
    assert 'data-ph-short="' in (out / "deadlines" / "index.html").read_text()


def test_narrow_screen_rules_never_reach_wide_screens():
    css = re.sub(r"/\*.*?\*/", "", (SITE / "static" / "site.css").read_text(), flags=re.S)
    js = (SITE / "static" / "site.js").read_text()
    # everything that folds or hides rows is inside a media query below 960px
    blocks, depth, start, top = [], 0, 0, []
    for i, c in enumerate(css):
        if c == "{":
            if depth == 0:
                start = i
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                head = css[css.rfind("}", 0, start) + 1:start].strip()
                (blocks if head.startswith("@media") else top).append((head, css[start:i]))
    for sel in (".js .cut", ".js .lgrp.away", ".js .ygroup.shut .tbox", ".js .drow:not(.full) .dd", ".ckd{display:none"):
        found = [h for h, body in blocks if sel in body]
        assert found and all("max-width:959.98px" in h or "max-width:760px" in h for h in found), sel
        assert not any(sel in h + body for h, body in top), sel
    assert ".morebtn,.dmore,.ytog,.ckmw,.phint,.tbl .u{display:none}" in css
    assert ".chipr{display:contents}" in css
    assert '"(max-width: 959.98px)"' in js
    for word in ("Show ", "Full quote and details", "Show less"):
        assert word in js
    assert not re.search(r"\b(AI|model|Claude)\b", js.split("})();")[0].replace("prefers-reduced-motion", ""))


def test_quality_pass_markup(tmp_path):
    out, _ = run(tmp_path)
    base = (out / "index.html").read_text()
    assert '<meta name="color-scheme" content="light">' in base
    assert 'id="q-live" aria-live="polite"' in base
    order = next(p for p in (out / "orders").glob("*/index.html") if 'class="cl"' in p.read_text())
    assert 'translate="no"' in order.read_text()
    css = (out / "static" / "site.css").read_text()
    assert "--mut:#6e6e6e" in css and "tabular-nums" in css and "text-wrap:balance" in css
