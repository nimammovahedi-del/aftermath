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
