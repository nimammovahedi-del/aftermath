/* Decretal: progressive enhancement only. Every page reads fully without this file. */
(function () {
  "use strict";
  var doc = document, root = doc.documentElement;
  root.classList.add("js");
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function $(s, el) { return (el || doc).querySelector(s); }
  function $$(s, el) { return Array.prototype.slice.call((el || doc).querySelectorAll(s)); }

  /* ---------- reveal on first scroll into view: count up, draw lines, fill bars */
  function countUp(el) {
    var n = +el.getAttribute("data-count");
    if (!isFinite(n) || reduce) return;
    var t0 = performance.now();
    (function f(t) {
      var p = Math.min(1, (t - t0) / 1400), v = Math.round(n * (1 - Math.pow(1 - p, 3)));
      el.textContent = v.toLocaleString("en-US");
      if (p < 1) requestAnimationFrame(f);
    })(t0);
  }
  function reveal(s) {
    s.classList.add("in");
    $$("[data-count]", s).forEach(countUp);
    $$(".fl-lines path", s).forEach(function (p) { p.style.strokeDashoffset = "0"; });
  }
  if (!reduce) {
    $$(".fl-lines path").forEach(function (p) {
      var l = p.getTotalLength();
      p.style.transition = "none"; p.style.strokeDasharray = l; p.style.strokeDashoffset = l;
      p.getBoundingClientRect(); p.style.transition = "";
    });
    $$(".clock").forEach(function (svg) {
      $$(".ck-bar,.ck-dash", svg).forEach(function (r, i) { r.style.transitionDelay = (Math.min(i, 20) * 0.06) + "s"; });
    });
    $$(".st2 i").forEach(function (r, i) { r.style.transitionDelay = (i * 0.12) + "s"; });
    $$(".bars").forEach(function (svg) {
      $$(".vb", svg).forEach(function (r, i) { r.style.transitionDelay = (Math.min(i, 40) * 0.025) + "s"; });
    });
    $$(".hb").forEach(function (ul) {
      $$(".hb-t i", ul).forEach(function (r, i) { r.style.transitionDelay = (i * 0.06) + "s"; });
    });
  }
  var obs = $$(".obs");
  if (reduce || !("IntersectionObserver" in window)) {
    obs.forEach(function (s) { s.classList.add("in"); });
  } else {
    var io = new IntersectionObserver(function (es) {
      es.forEach(function (e) { if (e.isIntersecting) { io.unobserve(e.target); reveal(e.target); } });
    }, { threshold: 0.15, rootMargin: "0px 0px -5% 0px" });
    obs.forEach(function (s) { io.observe(s); });
  }

  /* ---------- Fig. 01: click, tap, Enter or Space opens the card under the chips; again closes it */
  var xw = $("#xpw");
  if (xw) {
    var cur = -1;
    var nodes = $$(".nd"), chips = $$(".chipsn button"), cards = $$(".xp", xw);
    var sel = function (i) {
      if (i === cur) i = -1;
      cur = i;
      nodes.forEach(function (n) { n.classList.toggle("on", +n.getAttribute("data-i") === i); n.setAttribute("aria-pressed", +n.getAttribute("data-i") === i ? "true" : "false"); });
      chips.forEach(function (n) { var on = +n.getAttribute("data-i") === i; n.classList.toggle("on", on); n.setAttribute("aria-expanded", on ? "true" : "false"); });
      cards.forEach(function (c, k) { c.classList.toggle("on", k === i); });
      if (i < 0) { xw.style.maxHeight = "0px"; return; }
      xw.style.maxHeight = (cards[i].offsetHeight + 60) + "px";
    };
    nodes.forEach(function (n) {
      n.addEventListener("click", function () { sel(+n.getAttribute("data-i")); });
      n.addEventListener("keydown", function (e) {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); sel(+n.getAttribute("data-i")); }
      });
    });
    chips.forEach(function (n) { n.addEventListener("click", function () { sel(+n.getAttribute("data-i")); }); });
    window.addEventListener("resize", function () { if (cur >= 0) xw.style.maxHeight = (cards[cur].offsetHeight + 60) + "px"; });
  }

  /* ---------- order page: filter duties by kind */
  var chipbar = $(".chips[data-kind], .dhead .chips");
  if (chipbar) {
    var rows = $$(".drow"), out = $(".showing", chipbar);
    var apply = function (kind) {
      var shown = 0;
      rows.forEach(function (r) { var on = !kind || r.getAttribute("data-kind") === kind; r.hidden = !on; if (on) shown++; });
      $$(".chip", chipbar).forEach(function (c) { var on = c.getAttribute("data-kind") === kind; c.classList.toggle("on", on); c.setAttribute("aria-pressed", on ? "true" : "false"); });
      if (out) out.textContent = "Showing " + shown + " of " + rows.length;
    };
    $$(".chip", chipbar).forEach(function (c) { c.addEventListener("click", function () { apply(c.getAttribute("data-kind")); }); });
    if (out) out.textContent = "Showing " + rows.length + " of " + rows.length;
    if (location.hash) {
      var t = doc.getElementById(location.hash.slice(1));
      if (t && t.hidden) apply("");
    }
  }


  /* ---------- wide charts on narrow screens: start at the recent end, or with today in view */
  $$(".scrollx").forEach(function (box) {
    if (box.scrollWidth <= box.clientWidth + 2) return;
    var svg = $("svg.bars", box);
    if (!svg) return;
    var t = $(".ck-today line", svg);
    if (t) {
      var x = +t.getAttribute("x1"), vb = svg.viewBox.baseVal, w = svg.getBoundingClientRect().width;
      box.scrollLeft = Math.max(0, x / vb.width * w - box.clientWidth / 2);
    } else box.scrollLeft = box.scrollWidth;
  });

  /* when a search is active, the matching rows come first: the charts move below the list */
  var liftList = function (chart, list, active) {
    if (!chart || !list) return;
    var below = !!(list.compareDocumentPosition(chart) & 4);
    if (active && !below) list.parentNode.insertBefore(chart, list.nextSibling);
    else if (!active && below) list.parentNode.insertBefore(chart, list);
  };
  /* ---------- orders page: find as you type, filter chips, sortable columns (over /data/orders-list.json) */
  var otbl = $("#otbl");
  if (otbl) {
    var otb = $("tbody", otbl), orig = otb.innerHTML, pager = $("#pager"), oq = $("#oq"), ostat = $("#oq-stat"),
        oshow = $("#oshow"), ono = $("#ono"), LBL = JSON.parse($("#olabels").textContent),
        odata = null, oload = null, ost = { q: "", f: "", s: "", sort: "d", dir: -1 }, MAXROWS = 1500;
    var loadOrders = function () {
      if (odata || oload) return oload;
      if (ostat) ostat.textContent = "Loading the list of orders…";
      oload = fetch("/data/orders-list.json", { credentials: "same-origin" })
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
        .then(function (d) {
          odata = d.map(function (o, i) {
            return { o: o, i: i, hay: norm([o.t].concat(o.r || [], o.n || [], [o.d || ""]).join(" | ")), num: (o.n || []).map(digits).join(" ") };
          });
          applyOrders();
        })
        .catch(function () { if (ostat) ostat.textContent = "The list of orders could not be loaded; the table below is unfiltered."; });
      return oload;
    };
    var isDefault = function () { return !ost.q.trim() && !ost.f && !ost.s && ost.sort === "d" && ost.dir === -1; };
    var rowHtml = function (o) {
      return '<tr><td data-label="Date" class="m nowrap">' + esc(o.d || "not known") + (o.d && o.c ? " <small>(FTC case page)</small>" : "") +
        '</td><td data-label="Title" class="ttl"><a href="' + esc(o.u) + '">' + esc(o.t) + "</a></td>" +
        '<td data-label="Forum">' + esc(LBL.forums[o.f] || o.f) + '</td><td data-label="Duties" class="num">' + o.k +
        '</td><td data-label="Catalog status">' + esc(LBL.catalog[o.s] || o.s) + "</td></tr>";
    };
    var applyOrders = function () {
      $$(".ofilt .msort[data-sortk]").forEach(function (b) {
        var on = b.getAttribute("data-sortk") === ost.sort && +b.getAttribute("data-dir") === ost.dir;
        b.classList.toggle("on", on); b.setAttribute("aria-pressed", on ? "true" : "false");
      });
      $$("th[data-sort]", otbl).forEach(function (th) {
        var k = th.getAttribute("data-sort");
        if (k === ost.sort) th.setAttribute("aria-sort", ost.dir < 0 ? "descending" : "ascending"); else th.removeAttribute("aria-sort");
      });
      liftList($(".ostats"), $("#list"), !!ost.q.trim());
      if (isDefault()) {
        if (otb.innerHTML !== orig) otb.innerHTML = orig;
        if (pager) pager.hidden = false;
        ono.hidden = true; otbl.parentNode.hidden = false;
        if (oshow) oshow.textContent = ""; if (ostat) ostat.textContent = "";
        return;
      }
      if (!odata) { loadOrders(); return; }
      var words = norm(ost.q).split(" ").filter(Boolean), dg = digits(ost.q);
      var hits = odata.filter(function (it) {
        var o = it.o;
        if (ost.f && o.f !== ost.f) return false;
        if (ost.s && o.s !== ost.s) return false;
        if (!words.length) return true;
        var ok = words.every(function (w) { return it.hay.indexOf(w) >= 0; });
        return ok || (dg.length >= 4 && it.num.indexOf(dg) >= 0);
      });
      var k = ost.sort, dir = ost.dir;
      hits.sort(function (a, b) {
        var x = a.o, y = b.o, c = 0;
        if (k === "d") c = (x.d || "").localeCompare(y.d || "");
        else if (k === "t") c = x.t.localeCompare(y.t, "en", { sensitivity: "base", numeric: true });
        else c = x.k - y.k;
        return c ? c * dir : a.i - b.i;
      });
      otb.innerHTML = hits.slice(0, MAXROWS).map(function (h) { return rowHtml(h.o); }).join("");
      if (pager) pager.hidden = true;
      ono.hidden = hits.length > 0; otbl.parentNode.hidden = hits.length === 0;
      var msg = "Showing " + hits.length.toLocaleString("en-US") + " of " + odata.length.toLocaleString("en-US") + " orders";
      if (oshow) oshow.textContent = msg;
      if (ostat) ostat.textContent = ost.q.trim() ? msg + "." : "";
    };
    var tq = null;
    oq.addEventListener("input", function () {
      ost.q = oq.value; clearTimeout(tq);
      tq = setTimeout(function () {
        applyOrders();
        try { history.replaceState(null, "", ost.q.trim() ? "?q=" + encodeURIComponent(ost.q.trim()) : location.pathname); } catch (e) { /* ignore */ }
      }, 120);
    });
    oq.addEventListener("focus", loadOrders);
    $("#ofind").addEventListener("submit", function (e) { e.preventDefault(); ost.q = oq.value; applyOrders(); });
    $$(".ofilt .chip[data-sortk]").forEach(function (c) {
      c.addEventListener("click", function () { ost.sort = c.getAttribute("data-sortk"); ost.dir = +c.getAttribute("data-dir"); applyOrders(); });
    });
    $$(".ofilt .chip[data-f], .ofilt .chip[data-s]").forEach(function (c) {
      c.addEventListener("click", function () {
        var grp = c.hasAttribute("data-f") ? "f" : "s", v = c.getAttribute("data-" + grp);
        ost[grp] = v;
        $$(".ofilt .chip[data-" + grp + "]").forEach(function (b) { var on = b === c; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on ? "true" : "false"); });
        applyOrders();
      });
    });
    $$("th[data-sort] .sortb", otbl).forEach(function (b) {
      b.addEventListener("click", function () {
        var k = b.parentNode.getAttribute("data-sort");
        if (ost.sort === k) ost.dir = -ost.dir; else { ost.sort = k; ost.dir = k === "t" ? 1 : -1; }
        applyOrders();
      });
    });
    $("#oreset").addEventListener("click", function () {
      ost = { q: "", f: "", s: "", sort: "d", dir: -1 }; oq.value = "";
      $$(".ofilt .chip[data-f], .ofilt .chip[data-s]").forEach(function (b) { var on = b.getAttribute("data-f") === "" || b.getAttribute("data-s") === ""; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on ? "true" : "false"); });
      applyOrders(); oq.focus();
    });
    var q0 = new URLSearchParams(location.search).get("q");
    if (q0) { oq.value = q0; ost.q = q0; applyOrders(); }
  }

  /* ---------- orders by company: filter names */
  var cq = $("#cq");
  if (cq) {
    var citems = $$(".names>li").map(function (li) { return { li: li, n: norm(li.getAttribute("data-n")) }; }),
        cgroups = $$(".lgrp"), cshow = $("#cshow"), cnone = $("#cnone");
    var applyNames = function () {
      var w = norm(cq.value), shown = 0;
      citems.forEach(function (it) { var on = !w || it.n.indexOf(w) >= 0; it.li.hidden = !on; if (on) shown++; });
      cgroups.forEach(function (g) {
        var any = !!$(".names>li:not([hidden])", g);
        g.hidden = !any;
        var a = $('.ljump a[data-l="' + g.id + '"]');
        if (a) a.classList.toggle("off", !any);
      });
      cshow.textContent = (w ? shown.toLocaleString("en-US") + " of " : "") + citems.length.toLocaleString("en-US") + " names";
      cnone.hidden = shown > 0;
    };
    var tc = null;
    cq.addEventListener("input", function () { clearTimeout(tc); tc = setTimeout(applyNames, 100); });
  }

  /* ---------- deadlines: upcoming or passed, kind chips, filter box, month bars */
  var dseg = $(".seg");
  if (dseg) {
    var panels = $$(".dpanel"), drows = $$(".drw"), dq = $("#dq"), dshow = $("#dshow"), dkind = "", cur = "up";
    drows.forEach(function (r) { r._q = norm(r.getAttribute("data-q")); });
    var showPanel = function (p) {
      cur = p;
      panels.forEach(function (x) { x.hidden = x.getAttribute("data-panel") !== p; });
      $$("button", dseg).forEach(function (b) { var on = b.getAttribute("data-panel") === p; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on ? "true" : "false"); });
      applyDl();
    };
    var applyDl = function () {
      var w = norm(dq ? dq.value : ""), words = w.split(" ").filter(Boolean);
      liftList($(".dmonths"), $("#dlist"), words.length > 0);
      drows.forEach(function (r) {
        var on = (!dkind || r.getAttribute("data-kind") === dkind) && words.every(function (x) { return r._q.indexOf(x) >= 0; });
        r.hidden = !on;
      });
      $$(".mgrp").forEach(function (g) { g.hidden = !$(".drw:not([hidden])", g); });
      panels.forEach(function (p) {
        var none = $(".dnone", p), tb = $(".tbox", p);
        if (!tb) return;
        var any = !!$(".drw:not([hidden])", p);
        tb.hidden = !any; if (none) none.hidden = any;
      });
      if (dshow) {
        var p = $('.dpanel[data-panel="' + cur + '"]'), all = $$(".drw", p).length, vis = $$(".drw:not([hidden])", p).length;
        dshow.textContent = "Showing " + vis + " of " + all;
      }
    };
    $$("button", dseg).forEach(function (b) { b.addEventListener("click", function () { showPanel(b.getAttribute("data-panel")); }); });
    $$("#dkinds .chip").forEach(function (c) {
      c.addEventListener("click", function () {
        dkind = c.getAttribute("data-kind");
        $$("#dkinds .chip").forEach(function (b) { var on = b === c; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on ? "true" : "false"); });
        applyDl();
      });
    });
    if (dq) { var td = null; dq.addEventListener("input", function () { clearTimeout(td); td = setTimeout(applyDl, 100); }); }
    var goMonth = function (id, push) {
      var t = doc.getElementById(id);
      if (!t) return false;
      var p = t.closest(".dpanel");
      if (p && p.hidden) showPanel(p.getAttribute("data-panel"));
      if (t.hidden) {   // filtered out: clear the filters
        dkind = ""; if (dq) dq.value = "";
        $$("#dkinds .chip").forEach(function (b) { var on = b.getAttribute("data-kind") === ""; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on ? "true" : "false"); });
        applyDl();
      }
      if (push) { try { history.pushState(null, "", "#" + id); } catch (e) { /* ignore */ } }
      t.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
      return true;
    };
    $$(".mbars a").forEach(function (a) {
      a.addEventListener("click", function (e) {
        var h = a.getAttribute("href") || "";
        if (h.charAt(0) === "#" && goMonth(h.slice(1), true)) e.preventDefault();
      });
    });
    var h0 = location.hash.slice(1), t0 = h0 && doc.getElementById(h0), p0 = t0 && t0.closest(".dpanel");
    showPanel(p0 ? p0.getAttribute("data-panel") : "up");
    if (p0) t0.scrollIntoView();
  }

  /* ---------- nav: mobile menu */
  var nav = $("#nav"), mb = $("#menubtn");
  if (mb) mb.addEventListener("click", function () {
    var open = !nav.classList.contains("menu-open");
    nav.classList.toggle("menu-open", open); mb.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) closeSearch();
  });

  /* ---------- nav search over /data/search.json (fetched once, on first open) */
  var sb = $("#sb"), q = $("#q"), res = $("#q-res"), index = null, loading = null, active = -1;
  function load() {
    if (index || loading) return loading;
    loading = fetch("/data/search.json", { credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (d) {
        index = d.map(function (o) {
          return { o: o, hay: norm([o.t].concat(o.r || [], o.n || []).join(" | ")), num: (o.n || []).map(digits).join(" ") };
        });
        render();
      })
      .catch(function () { res.innerHTML = '<li class="q-none">The search index could not be loaded. <a href="/orders/">Browse all orders</a>.</li>'; });
    return loading;
  }
  function norm(s) { return (s || "").toLowerCase().normalize("NFKD").replace(/[̀-ͯ]/g, "").replace(/[^a-z0-9]+/g, " ").trim(); }
  function digits(s) { return (s || "").replace(/\D+/g, ""); }
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }
  function search(text) {
    var words = norm(text).split(" ").filter(Boolean), d = digits(text);
    if (!words.length) return [];
    var hits = [];
    for (var i = 0; i < index.length; i++) {
      var it = index[i], ok = true, score = 0;
      for (var w = 0; w < words.length; w++) {
        var p = it.hay.indexOf(words[w]);
        if (p < 0) { ok = false; break; }
        score += (p === 0 || it.hay.charAt(p - 1) === " ") ? 2 : 1;
      }
      if (!ok && d.length >= 4 && it.num.indexOf(d) >= 0) { ok = true; score = 5; }
      if (ok) hits.push({ it: it, s: score });
    }
    hits.sort(function (a, b) { return b.s - a.s || (b.it.o.d || "").localeCompare(a.it.o.d || ""); });
    return hits.slice(0, 12);
  }
  function render() {
    if (!index) return;
    var text = q.value, hits = search(text);
    active = -1;
    if (!text.trim()) { res.innerHTML = ""; q.setAttribute("aria-expanded", "false"); return; }
    if (!hits.length) {
      res.innerHTML = '<li class="q-none" role="option" aria-disabled="true">No order matches. Search covers order titles, names as written in the orders, and matter and docket numbers.</li>';
    } else {
      res.innerHTML = hits.map(function (h, k) {
        var o = h.it.o, extra = [].concat(o.r || []).slice(0, 2).join("; ");
        if ((o.n || []).length) extra += (extra ? " · " : "") + o.n.slice(0, 2).join(", ");
        return '<li role="option" id="q-o' + k + '" aria-selected="false"><a href="' + esc(o.u) + '" tabindex="-1"><b>' + esc(o.t) + "</b><span>" + esc(extra) + '</span><i class="m">' + esc(o.d || "") + "</i></a></li>";
      }).join("");
    }
    q.setAttribute("aria-expanded", "true");
  }
  function move(step) {
    var items = $$('[role="option"][id]', res);
    if (!items.length) return;
    active = (active + step + items.length) % items.length;
    items.forEach(function (li, k) { li.setAttribute("aria-selected", k === active ? "true" : "false"); });
    q.setAttribute("aria-activedescendant", items[active].id);
    items[active].scrollIntoView({ block: "nearest" });
  }
  function openSearch() {
    nav.classList.add("open"); nav.classList.remove("menu-open");
    if (mb) mb.setAttribute("aria-expanded", "false");
    sb.setAttribute("aria-expanded", "true"); sb.setAttribute("aria-label", "Close search");
    load(); q.focus();
  }
  function closeSearch() {
    if (!nav.classList.contains("open")) return;
    nav.classList.remove("open"); sb.setAttribute("aria-expanded", "false"); sb.setAttribute("aria-label", "Search orders");
    q.setAttribute("aria-expanded", "false"); q.removeAttribute("aria-activedescendant");
  }
  if (sb && q) {
    sb.setAttribute("role", "button");
    sb.addEventListener("click", function (e) {
      e.preventDefault();
      if (nav.classList.contains("open")) { closeSearch(); sb.focus(); } else openSearch();
    });
    $$(".open-search").forEach(function (a) {
      a.addEventListener("click", function (e) { e.preventDefault(); window.scrollTo({ top: window.scrollY }); openSearch(); });
    });
    q.addEventListener("input", function () { if (index) render(); else load(); });
    q.addEventListener("keydown", function (e) {
      if (e.key === "ArrowDown") { e.preventDefault(); move(1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); move(-1); }
      else if (e.key === "Enter") {
        var items = $$('[role="option"][id] a', res);
        var pick = items[active >= 0 ? active : 0];
        if (pick) { e.preventDefault(); location.href = pick.getAttribute("href"); }
      }
    });
    doc.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        if (nav.classList.contains("open")) { closeSearch(); sb.focus(); }
        if (nav.classList.contains("menu-open")) { nav.classList.remove("menu-open"); mb.setAttribute("aria-expanded", "false"); mb.focus(); }
      }
    });
    doc.addEventListener("click", function (e) {
      if (nav.classList.contains("open") && !nav.contains(e.target) && !e.target.closest(".open-search")) closeSearch();
    });
  }
})();
