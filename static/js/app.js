/* CallTrack dashboard. Vanilla JS, event delegation, no dependencies. */
(function () {
  "use strict";
  var CT = window.CT;
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var CSRF = $('meta[name="csrf-token"]').content;

  /* ================================================================ utils */
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function localISO(d) {
    d = d || new Date();
    return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()) + "T" +
      pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds());
  }
  function dayISO(d) { return localISO(d).slice(0, 10); }
  function parseDT(s) {               // "YYYY-MM-DD HH:MM:SS" (local) → Date
    if (!s) return null;
    var m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?/.exec(s);
    return m ? new Date(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)) : null;
  }
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var thisYear = new Date().getFullYear();
  function fmtDay(d) { return d.getDate() + " " + MONTHS[d.getMonth()] + (d.getFullYear() !== thisYear ? " " + d.getFullYear() : ""); }
  function fmtTime(d) {
    var h = d.getHours(), ap = h >= 12 ? "PM" : "AM";
    return ((h % 12) || 12) + ":" + pad(d.getMinutes()) + " " + ap;
  }
  function fmtFull(s) { var d = parseDT(s); return d ? fmtDay(d) + ", " + fmtTime(d) : ""; }
  function fmtMobile(m) { return m.slice(0, 5) + " " + m.slice(5); }
  function fmtInt(n) { return Number(n).toLocaleString("en-IN"); }
  function debounce(fn, ms) {
    var t; return function () { var a = arguments, self = this; clearTimeout(t); t = setTimeout(function () { fn.apply(self, a); }, ms); };
  }

  function api(path, opts) {
    opts = opts || {};
    var init = { method: opts.method || "GET", credentials: "same-origin", signal: opts.signal,
      headers: { "Accept": "application/json", "X-CSRF-Token": CSRF } };
    if (opts.body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(opts.body); }
    return fetch(path, init).then(function (r) {
      if (r.status === 401) { location.href = "/login?next=/"; throw new Error("Signed out"); }
      return r.json().catch(function () { return {}; }).then(function (data) {
        if (!r.ok) throw new Error(data.error || "Something went wrong. Please try again.");
        return data;
      });
    }, function (err) {
      if (err.name === "AbortError") throw err;
      throw new Error(navigator.onLine ? "Could not reach the server." : "You're offline. Changes were not saved.");
    });
  }

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).catch(function () { return legacyCopy(text); });
    }
    return legacyCopy(text);
  }
  function legacyCopy(text) {
    return new Promise(function (resolve, reject) {
      var ta = document.createElement("textarea");
      ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select();
      var ok = false; try { ok = document.execCommand("copy"); } catch (e) { /* ignore */ }
      ta.remove(); ok ? resolve() : reject(new Error("Copy failed"));
    });
  }

  /* ================================================================ state */
  var DEFAULTS = { q: "", msg: "", final: "", stage: "", field: "any", from: "", to: "", sort: "custom", page: 1, per_page: 50 };
  var FILTER_KEYS = ["msg", "final", "stage", "from", "to"];
  var state = Object.assign({}, DEFAULTS);
  (function readURL() {
    var p = new URLSearchParams(location.search);
    Object.keys(DEFAULTS).forEach(function (k) { if (p.has(k)) state[k] = p.get(k); });
    state.page = Math.max(1, parseInt(state.page, 10) || 1);
    state.per_page = [25, 50, 100, 200].indexOf(+state.per_page) >= 0 ? +state.per_page : 50;
  })();
  var rowsById = new Map();
  var stats = null;
  var listCtrl = null;
  var firstLoad = true;
  var lastTotalAll = null;

  function writeURL() {
    var p = new URLSearchParams();
    Object.keys(DEFAULTS).forEach(function (k) { if (String(state[k]) !== String(DEFAULTS[k])) p.set(k, state[k]); });
    var qs = p.toString();
    history.replaceState(null, "", qs ? "?" + qs : location.pathname);
  }

  /* ================================================================ elements */
  var el = {
    rows: $("#rows"), table: $("#table"), wrap: $("#tableWrap"), empty: $("#empty"),
    search: $("#searchInput"), count: $("#countChip"), pagerInfo: $("#pagerInfo"), pages: $("#pages"),
    perPage: $("#perPage"), sort: $("#sortSelect"), filters: $("#filters"), filterToggle: $("#filterToggle"),
    filterCount: $("#filterCount"), summary: $("#summary"), stats: $("#stats")
  };

  /* ================================================================ header */
  (function header() {
    var now = new Date();
    $("#todayLabel").textContent = now.toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long" });
    var h = now.getHours();
    $("#greetWord").textContent = h < 5 ? "Good evening" : h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";

    var menu = $("#userMenu"), btn = $("#userMenuBtn"), pop = $(".menu-pop", menu);
    function setOpen(open) { pop.hidden = !open; btn.setAttribute("aria-expanded", String(open)); }
    btn.addEventListener("click", function (e) { e.stopPropagation(); setOpen(pop.hidden); });
    document.addEventListener("click", function (e) { if (!menu.contains(e.target)) setOpen(false); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") setOpen(false); });

    // "/" or Ctrl/⌘+K focuses search.
    document.addEventListener("keydown", function (e) {
      var typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) || document.querySelector("dialog[open]");
      if ((e.key === "/" && !typing) || ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k")) {
        e.preventDefault(); el.search.focus(); el.search.select();
      }
    });
  })();

  /* ================================================================ stats */
  var tweens = new WeakMap();
  function animateNumber(node, to) {
    var from = parseInt(node.dataset.n || "0", 10);
    node.dataset.n = to;
    if (from === to || matchMedia("(prefers-reduced-motion: reduce)").matches || node.textContent === "–") {
      node.textContent = fmtInt(to); return;
    }
    cancelAnimationFrame(tweens.get(node));
    var start = performance.now(), dur = 520;
    (function step(t) {
      var k = Math.min(1, (t - start) / dur), e = 1 - Math.pow(1 - k, 3);
      node.textContent = fmtInt(Math.round(from + (to - from) * e));
      if (k < 1) tweens.set(node, requestAnimationFrame(step));
    })(start);
  }
  function renderStats(s) {
    if (!s) return;
    stats = s;
    lastTotalAll = s.total;
    $$(".stat", el.stats).forEach(function (card) {
      var key = card.dataset.stat, v = s[key] || 0;
      animateNumber($("[data-value]", card), v);
      $("[data-bar]", card).style.width = (s.total ? (key === "total" ? 100 : (v / s.total) * 100) : 0) + "%";
    });
    var open = s.messaged - s.final;
    $("#greetSub").textContent = s.total
      ? fmtInt(s.pending) + " to message · " + fmtInt(Math.max(open, 0)) + " follow-ups open · " + fmtInt(s.final) + " finalised"
      : "Add your first numbers to get started.";
    highlightStat();
  }
  function highlightStat() {
    $$(".stat", el.stats).forEach(function (card) {
      var f = card.dataset.filter, active;
      if (f === "all") active = !state.msg && !state.final && !state.stage && !state.from && !state.q;
      else { var kv = f.split(":"); active = state[kv[0]] === kv[1]; }
      card.classList.toggle("is-active", !!active);
    });
  }
  el.stats.addEventListener("click", function (e) {
    var card = e.target.closest(".stat");
    if (!card) return;
    var f = card.dataset.filter;
    if (f === "all") { FILTER_KEYS.forEach(function (k) { state[k] = DEFAULTS[k]; }); state.field = "any"; state.q = ""; el.search.value = ""; }
    else {
      var kv = f.split(":");
      var turnOff = state[kv[0]] === kv[1];
      state.msg = state.final = state.stage = "";
      if (!turnOff) state[kv[0]] = kv[1];
    }
    syncFilterInputs(); reload();
    el.wrap.scrollIntoView({ behavior: "smooth", block: "nearest" });
  });

  /* ================================================================ rendering */
  function inRange(s) {
    if (!state.from || !s) return false;
    var day = s.slice(0, 10), to = state.to && state.to >= state.from ? state.to : state.from;
    return day >= state.from && day <= to;
  }
  function hitClass(field, s) {
    if (!state.from || !s) return "";
    return (state.field === "any" || state.field === field) && inRange(s) ? " is-hit" : "";
  }
  function dateCell(s, field) {
    var d = parseDT(s);
    if (!d) return '<td class="c-date date-cell"><span class="date-empty">—</span></td>';
    return '<td class="c-date date-cell' + hitClass(field, s) + '" title="' + esc(fmtFull(s)) + '">' +
      fmtDay(d) + '<span class="sub">' + fmtTime(d) + "</span></td>";
  }
  function reviewCell(c, n) {
    var text = c["call" + n + "_review"];
    var label = ["First", "Second", "Third"][n - 1] + " call review";
    return '<td class="c-review"><button type="button" class="review-btn' + (text ? "" : " is-empty") +
      '" data-act="review" data-call="' + n + '" aria-label="' + label + '"' + (text ? ' title="' + esc(text) + '"' : "") + "><span>" +
      (text ? esc(text) : "Add note") + "</span></button></td>";
  }
  function rowHTML(c, sn) {
    var mDone = c.message_done, fDone = c.final_done;
    return '<tr data-id="' + c.id + '">' +
      '<td class="c-sn">' + sn + "</td>" +
      '<td class="c-uid' + hitClass("created", c.created_at) + '"><span class="uid">' + esc(c.uid) + '</span><span class="sub">Added ' + esc(fmtDay(parseDT(c.created_at))) + "</span></td>" +
      '<td class="c-mobile"><span class="mobile-cell"><span class="mobile-num">' + fmtMobile(c.mobile) + "</span>" +
        '<button type="button" class="btn-icon btn-icon-sm copy-btn" data-act="copy" aria-label="Copy number" title="Copy number' + (mDone ? "" : " and mark message done") + '">' +
        '<svg class="i i-sm"><use href="#i-copy"/></svg></button></span></td>' +
      '<td class="c-status' + hitClass("message", c.message_at) + '"><button type="button" class="badge ' + (mDone ? "badge-done" : "badge-undone") + '" data-act="msg" ' +
        'aria-pressed="' + mDone + '" title="' + (mDone ? "Messaged " + esc(fmtFull(c.message_at)) + " · click to undo" : "Click to mark as messaged") + '"><i></i>' + (mDone ? "DONE" : "UNDONE") + "</button>" +
        (mDone && c.message_at ? '<span class="sub">' + fmtDay(parseDT(c.message_at)) + "</span>" : "") + "</td>" +
      reviewCell(c, 1) + dateCell(c.call1_at, "call1") +
      reviewCell(c, 2) + dateCell(c.call2_at, "call2") +
      reviewCell(c, 3) + dateCell(c.call3_at, "call3") +
      '<td class="c-status' + hitClass("final", c.final_at) + '"><span class="badge ' + (fDone ? "badge-final" : "badge-pending") + '" title="' + (fDone ? "Final done " + esc(fmtFull(c.final_at)) : "Not finalised yet") + '"><i></i>' + (fDone ? "FINAL DONE" : "PENDING") + "</span>" +
        (fDone && c.final_at ? '<span class="sub">' + fmtDay(parseDT(c.final_at)) + "</span>" : "") + "</td>" +
      '<td class="c-actions"><span class="actions">' +
        '<button type="button" class="btn-icon act-final' + (fDone ? " is-on" : "") + '" data-act="final" aria-pressed="' + fDone + '" aria-label="' + (fDone ? "Reopen (undo final done)" : "Mark final done") + '" title="' + (fDone ? "Reopen" : "Mark final done") + '"><svg class="i"><use href="#' + (fDone ? "i-undo" : "i-check-circle") + '"/></svg></button>' +
        '<a class="btn-icon" href="tel:+91' + c.mobile + '" aria-label="Call ' + fmtMobile(c.mobile) + '" title="Call"><svg class="i"><use href="#i-phone"/></svg></a>' +
        '<button type="button" class="btn-icon" data-act="history" aria-label="Activity history" title="History"><svg class="i"><use href="#i-history"/></svg></button>' +
        '<button type="button" class="btn-icon act-del" data-act="delete" aria-label="Delete contact" title="Delete"><svg class="i"><use href="#i-trash"/></svg></button>' +
      "</span></td></tr>";
  }
  function serialFor(id) {
    var idx = 0, i = 0;
    rowsById.forEach(function (_c, key) { if (key === id) idx = i; i++; });
    return (state.page - 1) * state.per_page + idx + 1;
  }
  function updateRow(c, flashBadge) {
    rowsById.set(c.id, c);
    var tr = el.rows.querySelector('tr[data-id="' + c.id + '"]');
    if (!tr) return;
    var tmp = document.createElement("tbody");
    tmp.innerHTML = rowHTML(c, serialFor(c.id));
    var fresh = tmp.firstChild;
    tr.replaceWith(fresh);
    if (flashBadge) {
      var b = fresh.querySelector(flashBadge);
      if (b) b.classList.add("is-pop");
    }
  }
  function skeleton() {
    var cells = "", rows = "";
    for (var c = 0; c < 12; c++) cells += "<td><span style=\"width:" + (40 + ((c * 37) % 50)) + '%"></span></td>';
    for (var r = 0; r < 8; r++) rows += '<tr class="skel">' + cells + "</tr>";
    el.rows.innerHTML = rows;
  }
  function emptyState(filtered) {
    el.empty.hidden = false;
    el.empty.innerHTML = filtered
      ? '<div><div class="empty-art"><svg class="i"><use href="#i-search"/></svg></div><h3>No contacts match</h3>' +
        "<p>Try a different number or ID, or loosen the filters.</p>" +
        '<button class="btn btn-glass" type="button" data-empty="clear"><svg class="i"><use href="#i-x"/></svg>Clear filters</button></div>'
      : '<div><div class="empty-art"><svg class="i"><use href="#i-inbox"/></svg></div><h3>No numbers yet</h3>' +
        "<p>Paste a list of mobile numbers and CallTrack will give each one its own permanent ID.</p>" +
        '<button class="btn btn-primary" type="button" data-empty="add"><svg class="i"><use href="#i-plus"/></svg>Add numbers</button></div>';
  }
  el.empty.addEventListener("click", function (e) {
    var b = e.target.closest("[data-empty]");
    if (!b) return;
    if (b.dataset.empty === "add") openAdd(); else clearFilters();
  });

  function renderList(data, animate) {
    rowsById.clear();
    data.rows.forEach(function (c) { rowsById.set(c.id, c); });
    var base = (data.page - 1) * data.per_page;
    el.rows.innerHTML = data.rows.map(function (c, i) { return rowHTML(c, base + i + 1); }).join("");
    if (animate) $$("tr", el.rows).forEach(function (tr, i) { tr.style.setProperty("--d", Math.min(i, 30)); tr.classList.add("is-in"); });
    el.count.textContent = fmtInt(data.total);
    var filtered = isFiltered();
    if (!data.rows.length) emptyState(filtered || (lastTotalAll && lastTotalAll > 0)); else el.empty.hidden = true;
    el.table.hidden = !data.rows.length;
    var from = data.total ? base + 1 : 0, to = base + data.rows.length;
    el.pagerInfo.textContent = data.total ? "Showing " + fmtInt(from) + "–" + fmtInt(to) + " of " + fmtInt(data.total) : "No contacts";
    renderPages(data.page, data.pages);
    renderSummary(data.summary);
  }

  function renderPages(page, pages) {
    var html = '<button class="page-btn" data-page="' + (page - 1) + '" aria-label="Previous page"' + (page <= 1 ? " disabled" : "") + '><svg class="i i-sm"><use href="#i-chev-left"/></svg></button>';
    var list = [], i;
    if (pages <= 7) for (i = 1; i <= pages; i++) list.push(i);
    else {
      list = [1];
      var s = Math.max(2, page - 1), e = Math.min(pages - 1, page + 1);
      if (page <= 3) { s = 2; e = 4; } else if (page >= pages - 2) { s = pages - 3; e = pages - 1; }
      if (s > 2) list.push("…");
      for (i = s; i <= e; i++) list.push(i);
      if (e < pages - 1) list.push("…");
      list.push(pages);
    }
    list.forEach(function (p) {
      html += p === "…" ? '<span class="page-gap">…</span>'
        : '<button class="page-btn' + (p === page ? " is-current" : "") + '" data-page="' + p + '"' + (p === page ? ' aria-current="page"' : "") + ">" + p + "</button>";
    });
    html += '<button class="page-btn" data-page="' + (page + 1) + '" aria-label="Next page"' + (page >= pages ? " disabled" : "") + '><svg class="i i-sm"><use href="#i-chev-right"/></svg></button>';
    el.pages.innerHTML = html;
  }
  el.pages.addEventListener("click", function (e) {
    var b = e.target.closest("[data-page]");
    if (!b || b.disabled) return;
    state.page = +b.dataset.page;
    load({ animate: true });
    el.wrap.scrollTop = 0;
  });

  var SUMMARY_LABELS = [["created", "added"], ["message", "messaged"], ["call1", "1st calls"], ["call2", "2nd calls"], ["call3", "3rd calls"], ["final", "final done"]];
  function renderSummary(sum) {
    if (!sum || !state.from) { el.summary.hidden = true; return; }
    var a = parseDT(state.from + " 00:00"), b = state.to && state.to > state.from ? parseDT(state.to + " 00:00") : null;
    var label = b ? fmtDay(a) + " – " + fmtDay(b) : fmtDay(a);
    el.summary.innerHTML = "<strong>Activity " + (b ? "" : "on ") + esc(label) + "</strong>" +
      SUMMARY_LABELS.map(function (p) {
        return '<button type="button" class="pill' + (state.field === p[0] ? " is-active" : "") + '" data-field="' + p[0] + '"><b>' + fmtInt(sum[p[0]]) + "</b>" + p[1] + "</button>";
      }).join("");
    el.summary.hidden = false;
  }
  el.summary.addEventListener("click", function (e) {
    var b = e.target.closest("[data-field]");
    if (!b) return;
    state.field = state.field === b.dataset.field ? "any" : b.dataset.field;
    syncFilterInputs(); reload();
  });

  /* ================================================================ loading */
  function isFiltered() { return !!(state.q || state.msg || state.final || state.stage || state.from); }

  function load(opts) {
    opts = opts || {};
    if (listCtrl) listCtrl.abort();
    listCtrl = new AbortController();
    writeURL();
    highlightStat();
    updateFilterBadge();
    if (firstLoad) skeleton(); else el.table.classList.add("is-loading");
    var p = new URLSearchParams();
    ["q", "msg", "final", "stage", "field", "from", "to", "sort", "page", "per_page"].forEach(function (k) { if (state[k] !== "" && state[k] != null) p.set(k, state[k]); });
    return api("/api/contacts?" + p.toString(), { signal: listCtrl.signal }).then(function (data) {
      state.page = data.page;
      renderList(data, opts.animate || firstLoad);
      firstLoad = false;
      el.table.classList.remove("is-loading");
    }).catch(function (err) {
      if (err.name === "AbortError") return;
      el.table.classList.remove("is-loading");
      if (firstLoad) el.rows.innerHTML = "";
      CT.toast(err.message, { kind: "error" });
    });
  }
  function reload() { state.page = 1; return load({ animate: true }); }
  function refreshStats() { return api("/api/stats").then(renderStats).catch(function () {}); }

  /* ================================================================ filters */
  function syncFilterInputs() {
    $$("[data-f]", el.filters).forEach(function (inp) { inp.value = state[inp.dataset.f]; });
    el.sort.value = state.sort;
    el.perPage.value = String(state.per_page);
    el.search.value = state.q;
    $$("[data-quick]").forEach(function (b) { b.classList.toggle("is-active", quickMatches(b.dataset.quick)); });
  }
  function updateFilterBadge() {
    var n = FILTER_KEYS.filter(function (k) { return k !== "to" && state[k]; }).length + (state.from && state.field !== "any" ? 1 : 0);
    el.filterCount.hidden = !n;
    el.filterCount.textContent = n;
  }
  function setFiltersOpen(open) {
    el.filters.dataset.open = String(open);
    el.filterToggle.setAttribute("aria-expanded", String(open));
  }
  function clearFilters() {
    FILTER_KEYS.forEach(function (k) { state[k] = DEFAULTS[k]; });
    state.field = "any"; state.q = "";
    syncFilterInputs(); reload();
  }
  function quickRange(key) {
    var t = new Date(), from = new Date(t), to = new Date(t);
    if (key === "yesterday") { from.setDate(t.getDate() - 1); to = new Date(from); }
    if (key === "7d") from.setDate(t.getDate() - 6);
    if (key === "30d") from.setDate(t.getDate() - 29);
    return [dayISO(from), key === "today" || key === "yesterday" ? "" : dayISO(to)];
  }
  function quickMatches(key) { var r = quickRange(key); return state.from === r[0] && state.to === r[1]; }

  el.filterToggle.addEventListener("click", function () { setFiltersOpen(el.filters.dataset.open !== "true"); });
  el.filters.addEventListener("change", function (e) {
    var k = e.target.dataset.f;
    if (!k) return;
    state[k] = e.target.value;
    if (k === "to" && state.to && !state.from) state.from = state.to;
    syncFilterInputs(); reload();
  });
  el.filters.addEventListener("click", function (e) {
    var q = e.target.closest("[data-quick]");
    if (!q) return;
    if (quickMatches(q.dataset.quick)) { state.from = state.to = ""; }
    else { var r = quickRange(q.dataset.quick); state.from = r[0]; state.to = r[1]; }
    syncFilterInputs(); reload();
  });
  $("#clearFilters").addEventListener("click", clearFilters);
  el.sort.addEventListener("change", function () { state.sort = el.sort.value; reload(); });
  el.perPage.addEventListener("change", function () { state.per_page = +el.perPage.value; reload(); });
  el.search.addEventListener("input", debounce(function () {
    var v = el.search.value.trim();
    if (v === state.q) return;
    state.q = v; reload();
  }, 260));

  /* ================================================================ row actions */
  var busy = new Set();
  function guard(id, fn) {
    if (busy.has(id)) return;
    busy.add(id);
    Promise.resolve().then(fn).finally(function () { busy.delete(id); });
  }

  function setMessage(c, done, quiet) {
    var prev = c;
    updateRow(Object.assign({}, c, { message_done: done, message_at: done ? localISO().replace("T", " ") : null }), ".c-status .badge");
    return api("/api/contacts/" + c.id + "/message", { method: "POST", body: { done: done, at: localISO() } })
      .then(function (res) {
        updateRow(res.contact); renderStats(res.stats);
        if (!quiet) {
          CT.toast(done ? "Marked as messaged" : "Message marked as undone", {
            kind: "success",
            action: { label: "Undo", run: function () { guard(c.id, function () { return setMessage(res.contact, !done, true); }); } }
          });
        }
        return res.contact;
      })
      .catch(function (err) { updateRow(prev); CT.toast(err.message, { kind: "error" }); throw err; });
  }

  function setFinal(c, done, quiet) {
    var prev = c;
    updateRow(Object.assign({}, c, { final_done: done, final_at: done ? localISO().replace("T", " ") : null }), "td:nth-child(11) .badge");
    return api("/api/contacts/" + c.id + "/final", { method: "POST", body: { done: done, at: localISO() } })
      .then(function (res) {
        updateRow(res.contact); renderStats(res.stats);
        if (!quiet) {
          CT.toast(done ? "Final done · " + fmtMobile(c.mobile) : "Reopened · " + fmtMobile(c.mobile), {
            kind: "success",
            action: { label: "Undo", run: function () { guard(c.id, function () { return setFinal(res.contact, !done, true); }); } }
          });
        }
      })
      .catch(function (err) { updateRow(prev); CT.toast(err.message, { kind: "error" }); });
  }

  el.rows.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-act]");
    if (!btn) return;
    var tr = btn.closest("tr"), id = +tr.dataset.id, c = rowsById.get(id);
    if (!c) return;
    var act = btn.dataset.act;

    if (act === "copy") {
      copyText(c.mobile).then(function () {
        var cb = el.rows.querySelector('tr[data-id="' + id + '"] .copy-btn');
        if (cb) { cb.classList.add("is-copied"); cb.querySelector("use").setAttribute("href", "#i-check"); }
        if (c.message_done) { CT.toast("Copied " + fmtMobile(c.mobile), { kind: "success" }); return; }
        guard(id, function () {
          return setMessage(c, true, true).then(function (fresh) {
            CT.toast("Copied " + fmtMobile(c.mobile) + " · message marked done", {
              kind: "success",
              action: { label: "Undo", run: function () { guard(id, function () { return setMessage(fresh, false, true); }); } }
            });
            var cb2 = el.rows.querySelector('tr[data-id="' + id + '"] .copy-btn');
            if (cb2) { cb2.classList.add("is-copied"); cb2.querySelector("use").setAttribute("href", "#i-check"); }
          }).catch(function () {});
        });
      }, function () { CT.toast("Couldn't access the clipboard. Number: " + c.mobile, { kind: "error", duration: 6000 }); });
    } else if (act === "msg") {
      guard(id, function () { return setMessage(c, !c.message_done).catch(function () {}); });
    } else if (act === "final") {
      guard(id, function () { return setFinal(c, !c.final_done); });
    } else if (act === "review") {
      openReview(c, +btn.dataset.call);
    } else if (act === "history") {
      openHistory(c);
    } else if (act === "delete") {
      confirmDialog({
        title: "Delete " + fmtMobile(c.mobile) + "?",
        text: "This permanently removes the contact (" + c.uid + "), its reviews and its activity history.",
        ok: "Delete"
      }).then(function (yes) {
        if (!yes) return;
        guard(id, function () {
          return api("/api/contacts/" + id, { method: "DELETE" }).then(function (res) {
            renderStats(res.stats);
            var row = el.rows.querySelector('tr[data-id="' + id + '"]');
            CT.toast("Deleted " + fmtMobile(c.mobile), { kind: "success" });
            if (row) { row.style.transition = "opacity .2s"; row.style.opacity = "0"; }
            setTimeout(function () { load(); }, 200);
          }).catch(function (err) { CT.toast(err.message, { kind: "error" }); });
        });
      });
    }
  });

  /* ================================================================ confirm */
  var confirmModal = $("#confirmModal");
  function confirmDialog(o) {
    $("#confirmTitle").textContent = o.title;
    $("#confirmText").textContent = o.text;
    $("#confirmOk").textContent = o.ok || "Confirm";
    CT.openModal(confirmModal);
    $("#confirmModal [data-close]").focus();
    return new Promise(function (resolve) {
      confirmModal.addEventListener("close", function () { resolve(confirmModal.returnValue === "ok"); }, { once: true });
    });
  }

  /* ================================================================ add numbers */
  var addModal = $("#addModal"), addText = $("#addText"), addSubmit = $("#addSubmit"), parseBox = $("#parseStats");
  var dryCtrl = null, lastDry = null;
  function openAdd() {
    addText.value = ""; lastDry = null; renderDry(null);
    CT.openModal(addModal);
    setTimeout(function () { addText.focus(); }, 60);
  }
  function renderDry(d) {
    ["new", "already_saved", "duplicates_in_paste", "invalid"].forEach(function (k) {
      $('[data-k="' + k + '"]', parseBox).textContent = d ? fmtInt(d[k]) : 0;
    });
    $(".pchip-ok", parseBox).classList.toggle("has", !!(d && d.new));
    $(".pchip-bad", parseBox).classList.toggle("has", !!(d && d.invalid));
    var inv = $("#invalidList");
    inv.hidden = !(d && d.invalid);
    if (d && d.invalid) inv.textContent = "Invalid: " + d.invalid_samples.join(", ") + (d.invalid > d.invalid_samples.length ? " …" : "");
    addSubmit.disabled = !(d && d.new);
    addSubmit.textContent = d && d.new ? "Add " + fmtInt(d.new) + " number" + (d.new === 1 ? "" : "s") : "Add numbers";
  }
  var dryRun = debounce(function () {
    var text = addText.value;
    if (dryCtrl) dryCtrl.abort();
    if (!text.trim()) { lastDry = null; renderDry(null); return; }
    dryCtrl = new AbortController();
    api("/api/contacts/bulk", { method: "POST", body: { text: text, dry_run: true }, signal: dryCtrl.signal })
      .then(function (d) { lastDry = d; renderDry(d); })
      .catch(function (err) { if (err.name !== "AbortError") { addSubmit.disabled = true; CT.toast(err.message, { kind: "error" }); } });
  }, 280);
  addText.addEventListener("input", function () { addSubmit.disabled = true; dryRun(); });
  addText.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !addSubmit.disabled) { e.preventDefault(); $("#addForm").requestSubmit(); }
  });
  $("#addBtn").addEventListener("click", openAdd);
  $("#addForm").addEventListener("submit", function (e) {
    e.preventDefault();
    if (addSubmit.disabled) return;
    addSubmit.disabled = true;
    addSubmit.textContent = "Adding…";
    api("/api/contacts/bulk", { method: "POST", body: { text: addText.value } }).then(function (res) {
      renderStats(res.stats);
      CT.closeModal(addModal);
      var extra = [];
      if (res.already_saved) extra.push(fmtInt(res.already_saved) + " already saved");
      if (res.invalid) extra.push(fmtInt(res.invalid) + " invalid");
      CT.toast("Added " + fmtInt(res.added) + " number" + (res.added === 1 ? "" : "s") + (extra.length ? " · " + extra.join(", ") + " skipped" : ""), { kind: "success" });
      if (state.sort !== "custom" && state.sort !== "newest") state.sort = "custom";
      state.page = 1; syncFilterInputs(); load({ animate: true });
    }).catch(function (err) {
      CT.toast(err.message, { kind: "error" });
      renderDry(lastDry);
    });
  });

  /* ================================================================ shuffle */
  $("#shuffleBtn").addEventListener("click", function () {
    var b = this;
    if (b.classList.contains("is-busy")) return;
    if (!lastTotalAll) { CT.toast("Add some numbers first."); return; }
    b.classList.add("is-busy"); b.disabled = true;
    api("/api/contacts/shuffle", { method: "POST", body: {} }).then(function () {
      state.sort = "custom"; state.page = 1; syncFilterInputs();
      return load({ animate: true });
    }).then(function () {
      CT.toast("Shuffled " + fmtInt(lastTotalAll) + " contacts · IDs and reviews unchanged", { kind: "success" });
    }).catch(function (err) { CT.toast(err.message, { kind: "error" }); })
      .finally(function () { setTimeout(function () { b.classList.remove("is-busy"); b.disabled = false; }, 400); });
  });

  /* ================================================================ review modal */
  var reviewModal = $("#reviewModal"), rText = $("#reviewText"), rAt = $("#reviewAt"), rTabs = $("#reviewTabs");
  var rContact = null, rCall = 1, drafts = {};
  function toInputDT(s) { return s ? s.replace(" ", "T").slice(0, 16) : ""; }
  function nowInput() { return localISO().slice(0, 16); }

  function openReview(c, n) {
    rContact = c; drafts = {};
    $("#reviewMeta").textContent = fmtMobile(c.mobile) + " · " + c.uid;
    selectCall(n, true);
    CT.openModal(reviewModal);
    setTimeout(function () { rText.focus(); rText.setSelectionRange(rText.value.length, rText.value.length); }, 60);
  }
  function stash() { if (rContact) drafts[rCall] = { text: rText.value, at: rAt.value }; }
  function selectCall(n, fresh) {
    if (!fresh) stash();
    rCall = n;
    var c = rContact, d = drafts[n];
    rText.value = d ? d.text : c["call" + n + "_review"] || "";
    rAt.value = d ? d.at : toInputDT(c["call" + n + "_at"]) || nowInput();
    $$("button", rTabs).forEach(function (b) {
      var k = +b.dataset.call;
      b.setAttribute("aria-selected", String(k === n));
      b.classList.toggle("has-note", !!c["call" + k + "_review"]);
    });
    $(".seg-thumb", rTabs).style.transform = "translateX(" + (n - 1) * 100 + "%)";
    $("#reviewTitle").textContent = ["First", "Second", "Third"][n - 1] + " call review";
    $("#reviewClear").hidden = !c["call" + n + "_review"];
    var hist = $("#reviewHistory");
    hist.open = false;
    $(".timeline", hist).innerHTML = "";
  }
  rTabs.addEventListener("click", function (e) {
    var b = e.target.closest("[data-call]");
    if (b) { selectCall(+b.dataset.call); rText.focus(); }
  });
  $("#quickNotes").addEventListener("click", function (e) {
    var p = e.target.closest(".pill");
    if (!p) return;
    rText.value = rText.value.trim() ? rText.value.trim() + " " + p.textContent : p.textContent;
    rText.focus();
  });
  $("#reviewNow").addEventListener("click", function () { rAt.value = nowInput(); });
  rText.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $("#reviewForm").requestSubmit(); }
  });
  $("#reviewHistory").addEventListener("toggle", function () {
    if (!this.open || !rContact) return;
    var list = $(".timeline", this), n = rCall;
    list.innerHTML = '<li class="timeline-empty">Loading…</li>';
    api("/api/contacts/" + rContact.id + "/history").then(function (d) {
      var items = d.items.filter(function (it) { return it.action === "call" + n || it.action === "call" + n + "_cleared"; });
      list.innerHTML = items.length ? items.map(timelineItem).join("") : '<li class="timeline-empty">No earlier notes for this call.</li>';
    }).catch(function (err) { list.innerHTML = '<li class="timeline-empty">' + esc(err.message) + "</li>"; });
  });

  function saveReview(text) {
    var btn = $("#reviewSave");
    if (btn.disabled) return;
    if (text && !rAt.value) { CT.toast("Choose the call date and time.", { kind: "error" }); rAt.focus(); return; }
    btn.disabled = true; btn.textContent = "Saving…";
    var c = rContact, n = rCall;
    api("/api/contacts/" + c.id + "/review", { method: "POST", body: { call: n, text: text, at: rAt.value ? rAt.value + (rAt.value.length === 16 ? ":00" : "") : null } })
      .then(function (res) {
        updateRow(res.contact); renderStats(res.stats);
        var tr = el.rows.querySelector('tr[data-id="' + c.id + '"]');
        if (tr) tr.classList.add("is-flash");
        CT.closeModal(reviewModal);
        CT.toast(text ? ["First", "Second", "Third"][n - 1] + " call review saved" : "Review cleared", { kind: "success" });
      })
      .catch(function (err) { CT.toast(err.message, { kind: "error" }); })
      .finally(function () { btn.disabled = false; btn.textContent = "Save review"; });
  }
  $("#reviewForm").addEventListener("submit", function (e) { e.preventDefault(); saveReview(rText.value.trim()); });
  $("#reviewClear").addEventListener("click", function () {
    var label = ["first", "second", "third"][rCall - 1];
    CT.closeModal(reviewModal);
    setTimeout(function () {
      confirmDialog({ title: "Clear the " + label + " call review?", text: "The note and date are removed from the table. The old note stays in the activity history.", ok: "Clear review" })
        .then(function (yes) {
          if (!yes) return;
          api("/api/contacts/" + rContact.id + "/review", { method: "POST", body: { call: rCall, text: "" } })
            .then(function (res) { updateRow(res.contact); renderStats(res.stats); CT.toast("Review cleared", { kind: "success" }); })
            .catch(function (err) { CT.toast(err.message, { kind: "error" }); });
        });
    }, 190);
  });

  /* ================================================================ history modal */
  var ACTION_META = {
    message_done: ["Message done", "i-send", "ok"],
    message_undone: ["Message marked undone", "i-undo", ""],
    call1: ["First call review", "i-phone-call", "call"],
    call2: ["Second call review", "i-phone-call", "call"],
    call3: ["Third call review", "i-phone-call", "call"],
    call1_cleared: ["First call review cleared", "i-x", ""],
    call2_cleared: ["Second call review cleared", "i-x", ""],
    call3_cleared: ["Third call review cleared", "i-x", ""],
    final_done: ["Final done", "i-flag", "ok"],
    final_reopened: ["Final reopened", "i-undo", ""]
  };
  function timelineItem(it) {
    var m = ACTION_META[it.action] || [it.action, "i-sparkle", ""];
    return '<li><span class="tl-dot ' + m[2] + '"><svg class="i"><use href="#' + m[1] + '"/></svg></span><div>' +
      '<div class="tl-title">' + esc(m[0]) + "</div>" +
      (it.detail ? '<div class="tl-text">' + esc(it.detail) + "</div>" : "") +
      '<div class="tl-time">' + esc(fmtFull(it.at)) + "</div></div></li>";
  }
  var historyModal = $("#historyModal");
  function openHistory(c) {
    $("#historyMeta").textContent = fmtMobile(c.mobile) + " · " + c.uid + " · added " + fmtFull(c.created_at);
    var list = $("#historyList");
    list.innerHTML = '<li class="timeline-empty">Loading…</li>';
    CT.openModal(historyModal);
    api("/api/contacts/" + c.id + "/history").then(function (d) {
      list.innerHTML = d.items.length ? d.items.map(timelineItem).join("") : '<li class="timeline-empty">No activity yet. Copy the number or add a call review to begin.</li>';
    }).catch(function (err) { list.innerHTML = '<li class="timeline-empty">' + esc(err.message) + "</li>"; });
  }

  /* ================================================================ boot */
  var wantsAdd = new URLSearchParams(location.search).get("add") === "1";   // manifest shortcut
  syncFilterInputs();
  if (state.msg || state.final || state.stage || state.from) setFiltersOpen(true);
  refreshStats();
  load();
  if (wantsAdd) setTimeout(openAdd, 300);
  // Refresh when the user comes back to the tab after a while (other device may have changed data).
  var hiddenAt = 0;
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) hiddenAt = Date.now();
    else if (hiddenAt && Date.now() - hiddenAt > 60000 && !document.querySelector("dialog[open]")) { refreshStats(); load(); }
  });
})();
