"""Server-side SVG charts for the static site. No JavaScript is needed to read them.

clock_rows(order) turns an order page model (pipeline.build.order_model) into chart
rows, using only dates the build has already computed:
- "due":       a one-time duty with a computed due date and no computed end: a diamond.
- "recurring": a duty that repeats (every N units) with a computed first due date and
               a computed end: one square per occurrence, all drawn alike.
- "bar":       a continuing duty with a computed start and end: a bar.
- "open":      a continuing duty (prohibition or term clause) with no deadline and no
               duration, in an order with a known date: a bar from the order date that
               ends in an arrow (no end date).
Anything else (dates not public, proposed orders, duties with no clock) is not drawn;
callers say how many rows are shown out of the total.

clock_svg(rows, today) draws them with a "today" line at the build date. flow_svg(...)
draws the landing page's Fig. 01. All styling is by CSS class (site/static/site.css).
"""
from __future__ import annotations

import calendar
import re
from datetime import date
from html import escape

from . import clocks

KIND_RANK = {"due": 0, "recurring": 1, "bar": 2, "open": 3}
MAX_MARKS = 60


def frac_year(d: date) -> float:
    """2024-07-02 -> 2024.5 (day of year over days in that year)."""
    days = 366 if calendar.isleap(d.year) else 365
    return d.year + (d.timetuple().tm_yday - 1) / days


def _d(s: str | None) -> date | None:
    try:
        return date.fromisoformat(s) if s else None
    except ValueError:
        return None


def recurring_marks(first: date, end: date, amount: int, unit: str) -> list[date]:
    """first, first + 1 interval, ... up to and including end (at most MAX_MARKS)."""
    out, k = [], 0
    while len(out) < MAX_MARKS:
        d = clocks.add(first, amount * k, unit)
        if d > end:
            break
        out.append(d)
        k += 1
    return out


def clock_row(order: dict, ob: dict) -> dict | None:
    """One chart row for an obligation of a page model, or None when it has no drawable date."""
    if order.get("proposed"):
        return None
    due, end, start = _d(ob.get("due_date")), _d(ob.get("term_end")), _d(ob.get("term_start"))
    base = {"clause": ob["clause"], "anchor": ob["anchor"], "summary": ob["summary"],
            "category": ob["category"], "category_label": ob.get("category_label", ob["category"])}
    rec = ob.get("recurring") or {}
    if end and start and start <= end:
        if due and isinstance(rec.get("amount"), int) and rec["amount"] > 0 and rec.get("unit") and due <= end:
            try:
                marks = recurring_marks(due, end, rec["amount"], rec["unit"])
            except ValueError:
                marks = []
            if len(marks) >= 2:
                return {**base, "kind": "recurring", "start": start, "end": end, "marks": marks}
        return {**base, "kind": "bar", "start": start, "end": end, "marks": []}
    if due:
        return {**base, "kind": "due", "start": due, "end": due, "marks": [due]}
    od = _d(order.get("order_date"))
    if od and ob.get("continuing_no_end"):
        return {**base, "kind": "open", "start": od, "end": None, "marks": []}
    return None


def natural_key(clause: str) -> list:
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"(\d+)", clause)]


def clock_rows(order: dict) -> list[dict]:
    rows = [r for r in (clock_row(order, ob) for ob in order["obligations"]) if r]
    rows.sort(key=lambda r: (KIND_RANK[r["kind"]], r["start"], r["end"] or date.max, natural_key(r["clause"])))
    return rows


def pick_rows(rows: list[dict], limit: int) -> list[dict]:
    """A deterministic subset for a small chart: up to half one-time duties (earliest first),
    then continuing ones (longest first), then one open-ended duty, then anything left."""
    if len(rows) <= limit:
        return rows
    due = [r for r in rows if r["kind"] == "due"]
    cont = sorted((r for r in rows if r["kind"] in ("bar", "recurring")),
                  key=lambda r: (-(r["end"] - r["start"]).days, natural_key(r["clause"])))
    opn = [r for r in rows if r["kind"] == "open"]
    chosen = due[:limit // 2] + cont[:max(0, limit - limit // 2 - (1 if opn else 0))] + opn[:1]
    for r in rows:
        if len(chosen) >= limit:
            break
        if r not in chosen:
            chosen.append(r)
    chosen = chosen[:limit]
    return [r for r in rows if r in chosen]


def _short(s: str, n: int) -> str:
    s = " ".join(s.split())
    if len(s) <= n:
        return s
    cut = s[:n - 1].rsplit(" ", 1)[0].rstrip(",;:.")
    return cut + "…"


def _f(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".")


def clock_svg(rows: list[dict], today: date, *, width: int = 1344, link_base: str = "",
              set_aside: date | None = None, title: str = "Clock chart", today_label: str = "TODAY",
              open_label: str = "NO END DATE", set_aside_label: str = "SET ASIDE") -> str:
    """SVG markup (a string, already escaped) for the given rows. Returns "" when rows is empty."""
    if not rows:
        return ""
    dates = [today] + [r["start"] for r in rows] + [r["end"] for r in rows if r["end"]] + \
        [m for r in rows for m in r["marks"]] + ([set_aside] if set_aside else [])
    y0, y1 = min(dates).year, max(dates).year + 1
    span = y1 - y0
    step = 1 if span <= 24 else 2 if span <= 48 else 5
    x0, right = 330, 20
    rw = width - x0 - right - 12
    def X(d: date | float) -> float:
        v = frac_year(d) if isinstance(d, date) else d
        return x0 + (v - y0) / span * rw
    rh = 40
    H = 60 + len(rows) * rh + 10
    out = [f'<svg class="clock" viewBox="0 0 {width} {H}" width="{width}" height="{H}" role="img" '
           f'aria-label="{escape(title)}" preserveAspectRatio="xMinYMin meet">']
    out.append('<g class="ck-grid">')
    for y in range(y0, y1 + 1, step):
        out.append(f'<line x1="{_f(X(float(y)))}" y1="34" x2="{_f(X(float(y)))}" y2="{H}"/>'
                   f'<text class="ck-yr" x="{_f(X(float(y)) + 4)}" y="26">{y}</text>')
    out.append('</g>')
    for i, r in enumerate(rows):
        y = 52 + i * rh
        cl = r["clause"]
        sx = max(70, len(cl) * 11 + 14)
        label = _short(r["summary"], max(8, int((x0 - 14 - sx) / 7.3)))
        href = f'{link_base}#{r["anchor"]}'
        when = (f'due {r["start"].isoformat()}' if r["kind"] == "due" else
                f'{r["start"].isoformat()} to {r["end"].isoformat()}' if r["end"] else
                f'from {r["start"].isoformat()}, no end date')
        out.append(f'<a class="ck-row ck-{r["kind"]}" href="{escape(href)}">'
                   f'<title>{escape(cl)}: {escape(r["summary"])} ({when})</title>'
                   f'<text class="ck-cl" x="0" y="{y + 17}">{escape(cl)}</text>'
                   f'<text class="ck-lb" x="{sx}" y="{y + 16}">{escape(label)}</text>'
                   f'<line class="ck-rule" x1="0" y1="{y + rh - 6}" x2="{width}" y2="{y + rh - 6}"/>')
        if r["kind"] == "due":
            cx = X(r["start"])
            out.append(f'<rect class="ck-dia" x="{_f(cx - 7)}" y="{y + 4}" width="14" height="14" '
                       f'transform="rotate(45 {_f(cx)} {y + 11})"/>')
        elif r["kind"] == "recurring":
            out.append(f'<line class="ck-dash" x1="{_f(X(r["start"]))}" y1="{y + 11}" x2="{_f(X(r["end"]))}" y2="{y + 11}"/>')
            for m in r["marks"]:
                out.append(f'<rect class="ck-mark" x="{_f(X(m) - 5)}" y="{y + 6}" width="10" height="10"/>')
        elif r["kind"] == "bar":
            out.append(f'<rect class="ck-bar" x="{_f(X(r["start"]))}" y="{y + 3}" '
                       f'width="{_f(max(2.0, X(r["end"]) - X(r["start"])))}" height="17"/>')
        else:
            xs, xe = X(r["start"]), width - 20
            out.append(f'<rect class="ck-bar ck-open" x="{_f(xs)}" y="{y + 3}" width="{_f(max(2.0, xe - xs))}" height="17"/>'
                       f'<polygon class="ck-arrow" points="{xe},{y - 2} {width},{y + 11.5} {xe},{y + 25}"/>')
            if xe - xs > 160:
                out.append(f'<text class="ck-open-t" x="{_f(xe - 12)}" y="{y + 15.5}" text-anchor="end">{escape(open_label)}</text>')
        out.append('</a>')
    if set_aside:
        sx_ = X(set_aside)
        out.append(f'<g class="ck-setaside"><line x1="{_f(sx_)}" y1="34" x2="{_f(sx_)}" y2="{H}"/>'
                   f'<text x="{_f(sx_ - 4)}" y="46" text-anchor="end">{escape(set_aside_label)}</text></g>')
    tx = X(today)
    out.append(f'<g class="ck-today"><line x1="{_f(tx)}" y1="8" x2="{_f(tx)}" y2="{H}"/>'
               f'<rect x="{_f(tx - 28)}" y="0" width="56" height="16"/>'
               f'<text x="{_f(tx)}" y="11.5" text-anchor="middle">{escape(today_label)}</text></g>')
    out.append('</svg>')
    return "".join(out)


def _pct(v: float) -> str:
    return f"{max(0.0, min(100.0, v)):.2f}".rstrip("0").rstrip(".") + "%"


def clock_html(rows: list[dict], today: date, *, link_base: str = "", set_aside: date | None = None,
               title: str = "Clock chart", today_label: str = "TODAY", open_label: str = "NO END DATE",
               set_aside_label: str = "SET ASIDE") -> str:
    """The same rows as clock_svg, laid out in HTML for narrow screens: one row per duty, its label on
    one line and its marks on a full-width track under it. Positions are percentages, so text keeps
    its size at any width. Returns "" when rows is empty."""
    if not rows:
        return ""
    dates = [today] + [r["start"] for r in rows] + [r["end"] for r in rows if r["end"]] + \
        [m for r in rows for m in r["marks"]] + ([set_aside] if set_aside else [])
    y0, y1 = min(dates).year, max(dates).year + 1
    span = y1 - y0
    step = next(s for s in (1, 2, 5, 10, 20, 50) if span / s <= 5)

    def P(d: date | float) -> float:
        v = frac_year(d) if isinstance(d, date) else d
        return (v - y0) / span * 100

    def tag(x: float, cls: str, text: str) -> str:
        side = " l" if x < 10 else " r" if x > 90 else ""
        return f'<span class="ckm-tag {cls}{side}" style="left:{_pct(x)}">{escape(text)}</span>'

    tx = P(today)
    out = [f'<div class="ckm" role="group" aria-label="{escape(title)}">',
           '<div class="ckm-head" aria-hidden="true">', tag(tx, "ckm-now", today_label)]
    if set_aside:
        out.append(tag(P(set_aside), "ckm-sa", set_aside_label))
    out.append('</div><div class="ckm-ax" aria-hidden="true">')
    for y in range(y0, y1 + 1, step):
        x = P(float(y))
        out.append(f'<i style="left:{_pct(x)}"></i>' + (f'<span style="left:{_pct(x)}">{y}</span>' if x <= 86 else ""))
    out.append('</div>')
    out.append(f'<span class="ckm-line ckm-now" style="left:{_pct(tx)}" aria-hidden="true"></span>')
    if set_aside:
        out.append(f'<span class="ckm-line ckm-sa" style="left:{_pct(P(set_aside))}" aria-hidden="true"></span>')
    out.append('<ol class="ckm-rows">')
    for r in rows:
        when = (f'due {r["start"].isoformat()}' if r["kind"] == "due" else
                f'{r["start"].isoformat()} to {r["end"].isoformat()}' if r["end"] else
                f'from {r["start"].isoformat()}, no end date')
        xs = P(r["start"])
        track = []
        if r["kind"] == "due":
            track.append(f'<i class="ck-dia" style="left:{_pct(xs)}"></i>')
        elif r["kind"] == "recurring":
            xe = P(r["end"])
            track.append(f'<i class="ck-dash" style="left:{_pct(xs)};width:{_pct(xe - xs)}"></i>')
            track += [f'<i class="ck-mark" style="left:{_pct(P(m))}"></i>' for m in r["marks"]]
        elif r["kind"] == "bar":
            xe = P(r["end"])
            track.append(f'<i class="ck-bar" style="left:{_pct(xs)};width:{_pct(max(0.6, xe - xs))}"></i>')
        else:
            w = 100 - xs
            track.append(f'<i class="ck-bar ck-open" style="left:{_pct(xs)};width:{_pct(w)}">'
                         + (f'<span>{escape(open_label)}</span>' if w >= 45 else "") + '</i>')
        out.append(f'<li><a class="ckm-r ck-{r["kind"]}" href="{escape(link_base)}#{escape(r["anchor"])}">'
                   f'<span class="ckm-t"><b>{escape(r["clause"])}</b> {escape(r["summary"])}</span>'
                   f'<span class="sr"> ({when})</span>'
                   f'<span class="ckm-tr" aria-hidden="true">{"".join(track)}</span></a></li>')
    out.append('</ol></div>')
    return "".join(out)


# ----------------------------------------------------------------------------- Fig. 01 on the landing page

FLOW_EDGES = ('<g class="fl-lines"><path d="M190 125H520"/><path d="M270 125C320 125 330 45 380 45H520"/>'
              '<path d="M270 125C320 125 330 205 380 205H520"/><g class="fl-soft"><path d="M690 45H770C820 45 830 125 880 125"/>'
              '<path d="M690 205H770C820 205 830 125 880 125"/></g><path d="M690 125H960"/><path class="fl-grey" d="M1130 125H1190"/></g>'
              '<rect class="jn" x="264" y="119" width="12" height="12" transform="rotate(45 270 125)"/>'
              '<rect class="jn" x="874" y="119" width="12" height="12" transform="rotate(45 880 125)"/>')
FLOW_POS = [(40, 125, 150), (500, 45, 190), (470, 125, 220), (500, 205, 190), (960, 125, 170), (1190, 125, 150)]


def flow_svg(nodes: list[dict]) -> str:
    """nodes: six dicts with "title" and "sub" (already worded; numbers from data)."""
    out = ['<svg class="figsvg" viewBox="0 0 1376 250" width="1376" height="250" role="group" '
           'aria-label="How an order becomes a ledger">', FLOW_EDGES]
    for i, (n, (x, y, w)) in enumerate(zip(nodes, FLOW_POS)):
        led = i == 4
        h = 50 if led else 44
        rx = h / 2 if led else 9
        hr = (h + 14) / 2 if led else 14
        out.append(
            f'<g class="nd{" led" if led else ""}" data-i="{i}" tabindex="0" role="button" aria-describedby="fn-{i}" '
            f'aria-label="{escape(n["title"])}: {escape(n["sub"])}" style="transition-delay:{0.15 * i + 0.3:.2f}s">'
            f'<rect class="halo" x="{x - 7}" y="{_f(y - h / 2 - 7)}" width="{w + 14}" height="{h + 14}" rx="{_f(hr)}"/>'
            f'<rect class="box" x="{x}" y="{_f(y - h / 2)}" width="{w}" height="{h}" rx="{_f(rx)}"/>'
            f'<text class="nt" x="{_f(x + w / 2)}" y="{y + 1}" text-anchor="middle">{escape(n["title"])}</text>'
            f'<text class="ns" x="{_f(x + w / 2)}" y="{y + 14}" text-anchor="middle">{escape(n["sub"])}</text>'
            f'<circle class="bd" cx="{x + 6}" cy="{_f(y - h / 2)}" r="10"/>'
            f'<text class="bt" x="{x + 6}" y="{_f(y - h / 2 + 3.5)}" text-anchor="middle">{i + 1}</text></g>')
    out.append('</svg>')
    return "".join(out)


# ----------------------------------------------------------------------------- bar charts (orders, deadlines)

def _bars(rows: list[dict], x0: float, y0: float, w: float, h: float, top: int, *, counts: bool = True,
          label_every: int = 1, bar_frac: float = 0.62) -> list[str]:
    """Vertical bars for rows [{"label", "count", "href"?, "cls"?, "title"?}] in the box (x0, y0, w, h);
    y0 + h is the baseline. Bars scale against top. Labels sit under the baseline."""
    out = [f'<line class="vb-base" x1="{_f(x0)}" y1="{_f(y0 + h)}" x2="{_f(x0 + w)}" y2="{_f(y0 + h)}"/>']
    n = max(1, len(rows))
    slot = w / n
    bw = max(2.0, slot * bar_frac)
    for i, r in enumerate(rows):
        cx = x0 + slot * i + slot / 2
        c = int(r.get("count") or 0)
        bh = (c / top * h) if top else 0
        if c and bh < 2:
            bh = 2
        cls = " ".join(x for x in ("vb", r.get("cls")) if x)
        title = r.get("title") or f'{r["label"]}: {c:,}'
        inner = [f'<title>{escape(title)}</title>']
        # a full-height hit area so short bars are easy to click
        inner.append(f'<rect class="vb-hit" x="{_f(cx - slot / 2)}" y="{_f(y0)}" width="{_f(slot)}" height="{_f(h)}"/>')
        low = int(r.get("lower") or 0)
        if c and 0 < low < c:
            lh = bh * low / c
            inner.append(f'<rect class="vb past" x="{_f(cx - bw / 2)}" y="{_f(y0 + h - lh)}" width="{_f(bw)}" height="{_f(lh)}"/>'
                         f'<rect class="{cls}" x="{_f(cx - bw / 2)}" y="{_f(y0 + h - bh)}" width="{_f(bw)}" height="{_f(bh - lh)}"/>')
        elif c:
            inner.append(f'<rect class="{cls}" x="{_f(cx - bw / 2)}" y="{_f(y0 + h - bh)}" width="{_f(bw)}" height="{_f(bh)}"/>')
        if c:
            if counts:
                inner.append(f'<text class="vb-n" x="{_f(cx)}" y="{_f(y0 + h - bh - 5)}" text-anchor="middle">{c:,}</text>')
        if label_every and (i % label_every == 0 or i == n - 1 and label_every == 1):
            inner.append(f'<text class="vb-x" x="{_f(cx)}" y="{_f(y0 + h + 16)}" text-anchor="middle">{escape(str(r["label"]))}</text>')
        body = "".join(inner)
        if r.get("href"):
            out.append(f'<a class="vb-a" href="{escape(r["href"])}">{body}</a>')
        else:
            out.append(f'<g class="vb-a">{body}</g>')
    return out


def _marker(x: float, y_top: float, y_bot: float, label: str) -> str:
    return (f'<g class="ck-today"><line x1="{_f(x)}" y1="{_f(y_top + 8)}" x2="{_f(x)}" y2="{_f(y_bot)}"/>'
            f'<rect x="{_f(x - 28)}" y="{_f(y_top)}" width="56" height="16"/>'
            f'<text x="{_f(x)}" y="{_f(y_top + 11.5)}" text-anchor="middle">{escape(label)}</text></g>')


def bars_svg(rows: list[dict], *, width: int = 1344, height: int = 260, title: str = "Bar chart",
             cls: str = "", label_every: int = 1, counts: bool = True, marker: float | None = None,
             marker_label: str = "TODAY") -> str:
    """A labelled vertical bar chart. marker is a position in bar units (0 = left edge of the first
    slot, len(rows) = right edge of the last) where a "today" line is drawn. Returns "" for no rows."""
    if not rows:
        return ""
    top = max((int(r.get("count") or 0) for r in rows), default=0)
    x0, y0, right, bottom = 4, 30 if marker is not None else 20, 4, 24
    w, h = width - x0 - right, height - y0 - bottom
    out = [f'<svg class="bars {cls}" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" '
           f'aria-label="{escape(title)}" preserveAspectRatio="xMinYMin meet">']
    out += _bars(rows, x0, y0, w, h, top, counts=counts, label_every=label_every)
    if marker is not None:
        out.append(_marker(x0 + w * marker / len(rows), 0, y0 + h, marker_label))
    out.append("</svg>")
    return "".join(out)


def range_svg(years: list[int], series: list[dict], *, today: date, width: int = 1344, panel_h: int = 150,
              title: str = "By year", today_label: str = "TODAY") -> str:
    """Small multiples sharing one year axis. series: [{"label", "counts": {year: n}, "cls", "past_before"}];
    bars for years before past_before are drawn grey."""
    if not years or not series:
        return ""
    x0, right, gap, head = 4, 4, 66, 30
    w = width - x0 - right
    H = head + len(series) * (panel_h + gap)
    out = [f'<svg class="bars range" viewBox="0 0 {width} {H}" width="{width}" height="{H}" role="img" '
           f'aria-label="{escape(title)}" preserveAspectRatio="xMinYMin meet">']
    step = 1 if len(years) <= 20 else 2 if len(years) <= 40 else 5
    for k, s in enumerate(series):
        y = head + k * (panel_h + gap)
        rows = [{"label": yr, "count": s["counts"].get(yr, 0),
                 "cls": "past" if s.get("past_before") and yr < s["past_before"] else s.get("cls"),
                 "title": f'{yr}: {s["counts"].get(yr, 0):,} {s.get("unit", "")}'.rstrip()} for yr in years]
        top = max((r["count"] for r in rows), default=0)
        out.append(f'<text class="rg-t" x="{x0}" y="{y - 6}">{escape(s["label"])}</text>')
        out += _bars(rows, x0, y + 14, w, panel_h - 14, top, counts=True, label_every=step, bar_frac=0.7)
    pos = (frac_year(today) - years[0]) / (years[-1] + 1 - years[0])
    out.append(_marker(x0 + w * pos, 0, H - 26, today_label))
    out.append("</svg>")
    return "".join(out)


# ----------------------------------------------------------------------------- method page pipeline

def method_flow_svg(nodes: list[dict], guide: dict, reject: dict) -> str:
    """Seven linked steps in a row; a reading guide feeding step 4 from above, and the quote
    check (step 5) branching down to "not published". nodes: [{"title", "sub", "href"}]."""
    W, y, bw, gap = 1376, 130, 166, 34
    xs = [6 + i * (bw + gap) for i in range(len(nodes))]
    out = [f'<svg class="figsvg mflow" viewBox="0 0 {W} 300" width="{W}" height="300" role="group" '
           f'aria-label="How an order becomes a row in the ledger">', '<g class="fl-lines">']
    for i in range(len(nodes) - 1):
        out.append(f'<path d="M{xs[i] + bw} {y}H{xs[i + 1]}"/>')
    gx = xs[3] + bw / 2
    out.append(f'<g class="fl-soft"><path d="M{_f(gx)} 52V{y - 24}"/></g>')
    rx = xs[4] + bw / 2
    out.append(f'<path class="fl-grey" d="M{_f(rx)} {y + 24}V236"/>')
    out.append('</g>')
    for i in range(len(nodes) - 1):
        out.append(f'<rect class="jn" x="{_f(xs[i] + bw + gap / 2 - 5)}" y="{y - 5}" width="10" height="10" '
                   f'transform="rotate(45 {_f(xs[i] + bw + gap / 2)} {y})"/>')
    # reading guide (input) and the reject branch
    out.append(f'<a class="nd aux" href="{escape(guide["href"])}" style="transition-delay:.2s">'
               f'<rect class="box" x="{_f(gx - 95)}" y="8" width="190" height="44" rx="4"/>'
               f'<text class="nt" x="{_f(gx)}" y="29" text-anchor="middle">{escape(guide["title"])}</text>'
               f'<text class="ns" x="{_f(gx)}" y="43" text-anchor="middle">{escape(guide["sub"])}</text></a>')
    out.append(f'<a class="nd rej" href="{escape(reject["href"])}" style="transition-delay:1.3s">'
               f'<rect class="box" x="{_f(rx - 95)}" y="236" width="190" height="48" rx="9"/>'
               f'<text class="nt" x="{_f(rx)}" y="258" text-anchor="middle">{escape(reject["title"])}</text>'
               f'<text class="ns" x="{_f(rx)}" y="273" text-anchor="middle">{escape(reject["sub"])}</text></a>')
    out.append(f'<text class="mf-lab" x="{_f(rx + 8)}" y="{y + 52}">NOT FOUND</text>')
    out.append(f'<text class="mf-lab" x="{_f(xs[4] + bw + gap / 2)}" y="{y + 20}" text-anchor="middle">FOUND</text>')
    for i, (n, x) in enumerate(zip(nodes, xs)):
        led = i == len(nodes) - 1
        h = 50 if led else 48
        out.append(
            f'<a class="nd{" led" if led else ""}" href="{escape(n["href"])}" style="transition-delay:{0.15 * i + 0.3:.2f}s">'
            f'<title>{escape(n["title"])}: {escape(n["sub"])}</title>'
            f'<rect class="box" x="{x}" y="{_f(y - h / 2)}" width="{bw}" height="{h}" rx="{_f(h / 2 if led else 9)}"/>'
            f'<text class="nt" x="{_f(x + bw / 2)}" y="{y + 2}" text-anchor="middle">{escape(n["title"])}</text>'
            f'<text class="ns" x="{_f(x + bw / 2)}" y="{y + 16}" text-anchor="middle">{escape(n["sub"])}</text>'
            f'<circle class="bd" cx="{x + 6}" cy="{_f(y - h / 2)}" r="10"/>'
            f'<text class="bt" x="{x + 6}" y="{_f(y - h / 2 + 3.5)}" text-anchor="middle">{i + 1}</text></a>')
    out.append('</svg>')
    return "".join(out)
