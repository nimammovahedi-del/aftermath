"""Page models for the orders views (all, by year, by company, by type of duty), the deadlines
page and the method page. Everything here is computed at build time from the order page models
made by pipeline.build.order_model; nothing runs when a page is opened.

Company names are grouped only by an exact normalised string (case, runs of whitespace and
trailing punctuation). No fuzzy matching: company matching belongs to the Priors lane.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date

from . import charts, labels

MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]
NO_DATE = "not-known"


# ----------------------------------------------------------------------------- names

def norm_name(s: str) -> str:
    """The grouping key: NFKC, casefolded, whitespace collapsed, trailing punctuation removed."""
    s = unicodedata.normalize("NFKC", s or "")
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"[\s.,;:]+$", "", s)
    return s.casefold()


def sort_key(s: str) -> str:
    return re.sub(r"^[^0-9a-z]+", "", norm_name(s))


def letter_of(s: str) -> str:
    k = sort_key(s)
    c = unicodedata.normalize("NFKD", k[:1])[:1].upper() if k else ""
    return c if "A" <= c <= "Z" else "#"


def _pick_display(forms: dict[str, int]) -> str:
    """Most frequent spelling; ties prefer one that is not all capitals, then alphabetical."""
    return sorted(forms, key=lambda f: (-forms[f], f.isupper(), f))[0]


# ----------------------------------------------------------------------------- orders views

def order_numbers(o: dict) -> list[str]:
    out = []
    for n in o["matter_numbers"] + o["docket_numbers"] + o["civil_action_numbers"]:
        if n and n not in out:
            out.append(n)
    return out


def order_names(o: dict) -> list[str]:
    out = []
    for r in o["respondents"]:
        nm = r.get("name_as_written")
        if nm and nm not in out:
            out.append(nm)
    return out


def orders_list_json(orders: list[dict]) -> list[dict]:
    """Compact rows for the orders page's search, filters and sort (data/orders-list.json):
    t title, r names as written, n numbers, u URL, d list date, c 1 when that date is from the
    FTC case page, f forum key, s catalog status key, k number of duties."""
    return [{"t": o["title"], "r": order_names(o), "n": order_numbers(o), "u": o["path"], "d": o["list_date"],
             "c": 1 if (o["list_date"] and o["list_date_from_case_page"]) else 0, "f": o["forum"],
             "s": o["catalog_status"], "k": len(o["obligations"])} for o in orders]


def year_rows(orders: list[dict]) -> list[dict]:
    """Orders per year, every year from the first to the last (zeros included), oldest first."""
    counts: dict[int, int] = {}
    for o in orders:
        if o["list_date"]:
            y = int(o["list_date"][:4])
            counts[y] = counts.get(y, 0) + 1
    if not counts:
        return []
    return [{"label": y, "count": counts.get(y, 0), "href": f"/orders/year/#y-{y}" if counts.get(y) else None,
             "title": f"{y}: {counts.get(y, 0)} order{'s' if counts.get(y, 0) != 1 else ''}"}
            for y in range(min(counts), max(counts) + 1)]


def year_groups(orders: list[dict]) -> list[dict]:
    groups: dict[str, list] = {}
    for o in orders:
        groups.setdefault(o["list_date"][:4] if o["list_date"] else NO_DATE, []).append(o)
    keys = sorted((k for k in groups if k != NO_DATE), reverse=True) + ([NO_DATE] if NO_DATE in groups else [])
    return [{"year": k, "id": f"y-{k}", "orders": groups[k],
             "duties": sum(len(o["obligations"]) for o in groups[k])} for k in keys]


def kind_rows(orders: list[dict]) -> list[dict]:
    """Per kind of duty: duties, orders carrying it, share of duties, its orders and a status mix."""
    from .build import STATUS_STYLE, status_key  # late import: build imports this module
    L = labels.load()
    cats = L["categories"]
    rows: dict[str, dict] = {}
    for o in orders:
        per: dict[str, int] = {}
        for ob in o["obligations"]:
            k = ob["category"]
            per[k] = per.get(k, 0) + 1
            r = rows.setdefault(k, {"key": k, "label": cats.get(k, k), "duties": 0, "orders": [], "st": {}})
            r["duties"] += 1
            sk = status_key(o, ob)
            r["st"][sk] = r["st"].get(sk, 0) + 1
        for k, n in per.items():
            rows[k]["orders"].append({"o": o, "n": n})
    total = sum(r["duties"] for r in rows.values()) or 1
    top = max((r["duties"] for r in rows.values()), default=0) or 1
    order_keys = list(L["statuses"]) + ["proposed"]
    out = []
    for k in sorted(rows, key=lambda k: (-rows[k]["duties"], list(cats).index(k) if k in cats else 99)):
        r = rows[k]
        st = []
        for sk in sorted(r["st"], key=lambda s: (-r["st"][s], order_keys.index(s))):
            lab = L["display_states"]["proposed"] if sk == "proposed" else L["statuses"][sk]
            st.append({"key": sk, "style": STATUS_STYLE[sk], "label": lab["label"], "count": r["st"][sk],
                       "share": round(r["st"][sk] / r["duties"] * 100, 2)})
        out.append({**r, "n_orders": len(r["orders"]), "pct": round(r["duties"] / top * 100, 1),
                    "share": round(r["duties"] / total * 100, 1), "status_rows": st, "id": f"k-{k}"})
    return out


def company_groups(orders: list[dict]) -> dict:
    """A to Z of names as written, grouped by exact normalised string."""
    groups: dict[str, dict] = {}
    for o in orders:
        seen = set()
        for r in o["respondents"]:
            nm = (r.get("name_as_written") or "").strip()
            if not nm:
                continue
            key = norm_name(nm)
            g = groups.setdefault(key, {"forms": {}, "orders": []})
            g["forms"][nm] = g["forms"].get(nm, 0) + 1
            if key not in seen:
                seen.add(key)
                g["orders"].append(o)
    rows = []
    for key, g in groups.items():
        name = _pick_display(g["forms"])
        os_ = sorted(g["orders"], key=lambda o: (o["list_date"] or "", o["order_id"]), reverse=True)
        rows.append({"name": name, "key": key, "sort": sort_key(name) or key, "letter": letter_of(name),
                     "variants": len(g["forms"]), "orders": os_,
                     "duties": sum(len(o["obligations"]) for o in os_)})
    rows.sort(key=lambda r: (r["letter"] == "#", r["sort"], r["key"]))
    letters: dict[str, list] = {}
    for r in rows:
        letters.setdefault(r["letter"], []).append(r)
    order_l = [chr(c) for c in range(ord("A"), ord("Z") + 1)] + ["#"]
    for i, r in enumerate(rows):
        r["i"] = i
    return {"rows": rows, "names": len(rows),
            "letters": [{"l": l, "id": "l-" + ("0" if l == "#" else l), "rows": letters.get(l, [])} for l in order_l],
            "multi": sum(1 for r in rows if len(r["orders"]) > 1)}


def orders_stats(orders: list[dict], status_rows: list[dict]) -> dict:
    L = labels.load()
    yrs = year_rows(orders)
    kinds = kind_rows(orders)
    n = len(orders) or 1
    forums = []
    for k, lab in L["forums"].items():
        c = sum(o["forum"] == k for o in orders)
        forums.append({"key": k, "label": lab, "count": c, "share": round(c / n * 100, 2)})
    cat = []
    for k, lab in L["catalog_status"].items():
        c = sum(o["catalog_status"] == k for o in orders)
        if c:
            cat.append({"key": k, "label": lab, "count": c, "share": round(c / n * 100, 2)})
    step = 1 if len(yrs) <= 12 else 5
    mini = [dict(r, label=r["label"] if (r["label"] % step == 0 or step == 1) else "") for r in yrs]
    return {
        "years": yrs,
        "year_svg_small": charts.bars_svg(mini, width=420, height=170, cls="mini", counts=False,
                                          title="Orders per year"),
        "year_svg": charts.bars_svg(yrs, width=1344, height=300, title="Orders per year",
                                    label_every=1 if len(yrs) <= 30 else 2),
        "kinds": kinds,
        "forums": forums,
        "catalog": cat,
        "proposed_unsigned": sum(o["proposed"] and o["catalog_status"] != "proposed" for o in orders),
        "proposed_orders": sum(o["proposed"] for o in orders),
        "status_rows": status_rows,
        "no_date": sum(1 for o in orders if not o["list_date"]),
    }


# ----------------------------------------------------------------------------- deadlines

def month_key(d: str) -> str:
    return d[:7]


def month_label(key: str) -> str:
    y, m = key.split("-")
    return f"{MONTHS[int(m) - 1]} {y}"


def deadline_months(items: list[dict], lo: date, hi: date, today: date) -> dict:
    counts: dict[str, int] = {}
    passed: dict[str, int] = {}
    for x in items:
        k = month_key(x["date"])
        counts[k] = counts.get(k, 0) + 1
        if x["date"] < today.isoformat():
            passed[k] = passed.get(k, 0) + 1
    keys = []
    y, m = lo.year, lo.month
    while (y, m) <= (hi.year, hi.month):
        keys.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    tk = today.isoformat()[:7]
    rows = []
    for i, k in enumerate(keys):
        c = counts.get(k, 0)
        yy, mm = k.split("-")
        lab = MONTH_ABBR[int(mm) - 1] + (f" {yy[2:]}" if mm == "01" or i == 0 else "")
        p = passed.get(k, 0)
        rows.append({"label": lab, "key": k, "count": c, "href": f"#m-{k}" if c else None, "lower": p,
                     "cls": "past" if c and p == c else "",
                     "title": f"{month_label(k)}: {c} dut{'y' if c == 1 else 'ies'} due"
                              + (f" ({p} passed, {c - p} upcoming)" if 0 < p < c else "")})
    import calendar
    ti = keys.index(tk) if tk in keys else None
    marker = (ti + (today.day - 0.5) / calendar.monthrange(today.year, today.month)[1]) if ti is not None else None
    return {"rows": rows, "svg": charts.bars_svg(rows, width=1344, height=250, title="Duties due per month",
                                                  marker=marker, marker_label=labels.load()["site"]["chart"]["today"])}


def group_by_month(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for x in rows:
        k = month_key(x["date"])
        if not out or out[-1]["key"] != k:
            out.append({"key": k, "label": month_label(k), "rows": []})
        out[-1]["rows"].append(x)
    return out


def long_range(orders: list[dict], today: date) -> dict | None:
    due: dict[int, int] = {}
    ends: dict[int, int] = {}
    for o in orders:
        if o["proposed"]:
            continue
        for ob in o["obligations"]:
            if ob["due_date"]:
                y = int(ob["due_date"][:4])
                due[y] = due.get(y, 0) + 1
        if o.get("last_end"):
            y = int(o["last_end"][:4])
            ends[y] = ends.get(y, 0) + 1
    ys = list(due) + list(ends)
    if not ys:
        return None
    years = list(range(min(ys + [today.year]), max(ys + [today.year]) + 1))
    series = [{"label": "DUTIES WITH A COMPUTED DUE DATE, BY YEAR DUE", "counts": due, "unit": "duties due",
               "past_before": today.year},
              {"label": "ORDERS, BY THE YEAR THEIR LAST COMPUTED END DATE FALLS", "counts": ends, "cls": "alt",
               "unit": "orders reach their last computed end date"}]
    return {"svg": charts.range_svg(years, series, today=today, title="Due dates and end dates by year",
                                    today_label=labels.load()["site"]["chart"]["today"]),
            "first": years[0], "last": years[-1], "due_total": sum(due.values()), "end_total": sum(ends.values()),
            "due_last": max(due) if due else None, "end_last": max(ends) if ends else None}


def deadline_kinds(items: list[dict]) -> list[dict]:
    cats = labels.load()["categories"]
    c: dict[str, int] = {}
    for x in items:
        c[x["ob"]["category"]] = c.get(x["ob"]["category"], 0) + 1
    return [{"key": k, "label": cats.get(k, k), "count": n} for k, n in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))]


# ----------------------------------------------------------------------------- method page

def _collapse(s: str) -> str:
    return re.sub(r"\s+", " ", s)


def quote_excerpt(o: dict, ob: dict, root, before: int = 170, after: int = 110) -> dict | None:
    """The duty's quote with some of the order text around it, from the stored text file."""
    if not o.get("text_path"):
        return None
    try:
        text = _collapse((root / o["text_path"]).read_text(errors="replace"))
    except OSError:
        return None
    q = _collapse(re.split(r"\s*\[\.\.\.\]\s*", ob["quote"])[0]).strip()
    if len(q) < 25:
        return None
    i = text.find(q)
    if i < 0:
        i = text.lower().find(q.lower())
        if i < 0 or len(text.lower()) != len(text):
            return None
    j = i + len(q)
    a = max(0, i - before)
    a = text.find(" ", a) + 1 if a > 0 else 0
    b = min(len(text), j + after)
    b = text.rfind(" ", j, b) if b < len(text) and text.rfind(" ", j, b) > j else b
    pre, mid, post = text[a:i], text[i:j], text[j:b]
    if re.search(r"(?:\b\d+\b\s+){5}|\bPage \d+ of \d+|\bDocument \d+\b", pre + post):
        return None   # page furniture (line numbers, page headers) around the quote: try another duty
    if len(mid) > 300:
        mid = mid[:300].rsplit(" ", 1)[0] + " …"
        post = ""
    return {"pre": ("… " if a > 0 else "") + pre, "quote": mid, "post": post + (" …" if b < len(text) else ""),
            "order": o, "ob": ob}


def _find_clock_examples(orders: list[dict], first: dict | None):
    pool = ([first] if first else []) + [o for o in orders if o is not first]
    known = unknown = None
    for want in (60, None):
        for o in pool:
            if o["proposed"] or o["date_from_catalog"] or o.get("order_date_source") != "order":
                continue
            for ob in o["obligations"]:
                c = ob.get("deadline_clock") or {}
                if (ob["due_date"] and c.get("anchor") in ("issuance", "entry") and c.get("anchor") in o["printed_dates"]
                    and c.get("unit") == "days"
                        and isinstance(c.get("amount"), int) and c["amount"] > 0
                        and (want is None or c["amount"] == want) and not ob["term_end"]):
                    known = (o, ob, c)
                    break
            if known:
                break
        if known:
            break
    for o in pool:
        if o["proposed"]:
            continue
        for ob in o["obligations"]:
            c = ob.get("deadline_clock") or {}
            if ob["status"] == "due_date_unknown" and c.get("anchor") in ("effective", "service") \
                    and isinstance(c.get("amount"), int) and c["amount"] > 0:
                unknown = (o, ob, c)
                break
        if unknown:
            break
    return known, unknown


def method_model(orders: list[dict], src, report: dict, root, status_rows: list[dict], example: dict | None) -> dict:
    from datetime import timedelta
    from .build import long_date, anatomy_duty
    L = labels.load()
    n_obs = sum(len(o["obligations"]) for o in orders)
    years = sorted(o["list_date"][:4] for o in orders if o["list_date"])
    docs = list(src.docs.values())
    no_text = sum(1 for d in docs if d.get("needs_ocr"))
    st = {r["key"]: r["count"] for r in status_rows}
    dropped_quote = sum(1 for d in report["obligations_dropped"] if "quote" in d["reason"])
    m = {
        "orders": len(orders), "duties": n_obs, "year_from": years[0] if years else None,
        "year_to": years[-1] if years else None, "docs": len(docs), "no_text": no_text,
        "with_text": len(docs) - no_text,
        "catalog": [{"key": k, "label": lab, "count": sum(o["catalog_status"] == k for o in orders)}
                    for k, lab in L["catalog_status"].items()],
        "forums": [{"key": k, "label": lab, "count": sum(o["forum"] == k for o in orders)} for k, lab in L["forums"].items()],
        "status_counts": st, "dropped_quote": dropped_quote, "evidence": st.get("evidence_on_record", 0),
        "proposed_orders": sum(o["proposed"] for o in orders),
        "proposed_catalog": sum(o["proposed"] and o["catalog_status"] == "proposed" for o in orders),
        "proposed_unsigned": sum(o["proposed"] and o["catalog_status"] != "proposed" for o in orders),
    }
    m["flow_nodes"] = [{"title": "PDF on ftc.gov", "sub": f"{len(docs):,} DOCUMENTS", "href": "#sources"},
         {"title": "Hashed, stored", "sub": "SHA-256 · TIME FETCHED", "href": "#sources"},
         {"title": "Plain text", "sub": f"{len(docs) - no_text:,} WITH TEXT", "href": "#sources"},
         {"title": "Read by a program", "sub": "EACH SEPARATE DUTY", "href": "#reading"},
         {"title": "Quote check", "sub": "WORD FOR WORD", "href": "#quotes"},
         {"title": "Clocks", "sub": "DATES FROM THE ORDER", "href": "#dates"},
         {"title": "Ledger row", "sub": f"{n_obs:,} DUTIES", "href": "#statuses"}]
    m["flow_guide"] = {"title": "Written reading guide", "sub": "SAME RULES FOR EVERY ORDER", "href": "#reading"}
    m["flow_reject"] = {"title": "Not published", "sub": f"{dropped_quote:,} THIS BUILD", "href": "#quotes"}
    m["flow_svg"] = charts.method_flow_svg(m["flow_nodes"], m["flow_guide"], m["flow_reject"])
    # quote check example
    m["excerpt"] = None
    pool = ([example] if example else []) + orders
    for o in pool[:80]:
        if o["proposed"]:
            continue
        cands = [anatomy_duty(o)] + [ob for ob in o["obligations"]]
        for ob in cands:
            ex = quote_excerpt(o, ob, root)
            if ex:
                m["excerpt"] = ex
                break
        if m["excerpt"]:
            break
    known, unknown = _find_clock_examples(orders, example)
    m["clock"] = None
    if known:
        o, ob, c = known
        due = date.fromisoformat(ob["due_date"])
        start = due - timedelta(days=c["amount"])
        m["clock"] = {"order": o, "ob": ob, "amount": c["amount"], "span": labels.span(c["amount"], "days"),
                      "anchor": L["anchors"].get(c["anchor"], c["anchor"]), "start": long_date(start.isoformat()),
                      "start_iso": start.isoformat(), "due": long_date(ob["due_date"]), "due_iso": ob["due_date"]}
    m["clock_unknown"] = None
    if unknown:
        o, ob, c = unknown
        m["clock_unknown"] = {"order": o, "ob": ob, "span": labels.span(c["amount"], c.get("unit") or "days"),
                              "anchor": L["anchors"].get(c["anchor"], c["anchor"])}
    return m
