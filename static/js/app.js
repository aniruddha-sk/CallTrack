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
    var init = { method: opts.method || "GET", credentials: "same-origin", signal: opts.signal, keepalive: !!opts.keepalive,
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
  var DEFAULTS = { q: "", msg: "", resume: "", final: "", stage: "", field: "any", from: "", to: "", sort: "custom", page: 1, per_page: 50 };
  var FILTER_KEYS = ["msg", "resume", "final", "stage", "from", "to"];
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
  function renderStats(s) {
    if (!s) return;
    stats = s;
    lastTotalAll = s.total;
    $$(".stat", el.stats).forEach(function (card) {
      var key = card.dataset.stat, v = s[key] || 0;
      $("[data-value]", card).textContent = fmtInt(v);
    });
    $("#greetSub").textContent = s.total
      ? fmtInt(s.to_message) + " to message · " + fmtInt(s.followups) + " follow-ups open · " + fmtInt(s.final) + " finalised"
      : "Add your first numbers to get started.";
    highlightStat();
  }
  function highlightStat() {
    $$(".stat", el.stats).forEach(function (card) {
      var f = card.dataset.filter, active;
      if (f === "all") active = !state.msg && !state.resume && !state.final && !state.stage && !state.from && !state.q;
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
      state.msg = state.resume = state.final = state.stage = "";
      if (!turnOff) state[kv[0]] = kv[1];
    }
    syncFilterInputs(); reload();
    el.wrap.scrollIntoView({ block: "nearest" });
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
    if (!d) return '<td class="c-date"><span class="date-empty">—</span></td>';
    return '<td class="c-date' + hitClass(field, s) + '" title="' + esc(fmtFull(s)) + '">' + fmtDay(d) + ", " + fmtTime(d) + "</td>";
  }
  function reviewCell(c, n) {
    var text = c["call" + n + "_review"];
    var label = ["First", "Second", "Third"][n - 1] + " call review";
    return '<td class="c-review"><button type="button" class="review-btn' + (text ? "" : " is-empty") +
      '" data-act="review" data-call="' + n + '" aria-label="' + label + (text ? ": " + esc(text) : "") + '"' +
      (text ? ' title="' + esc(text) + '"' : "") + "><span>" + (text ? esc(text) : "Add note") + "</span></button></td>";
  }
  function rowHTML(c, sn) {
    var mDone = c.message_done, rej = c.rejected, fDone = c.final_done && !rej;
    var statusAt = rej ? c.rejected_at : fDone ? c.final_at : null;
    var status = rej ? ["badge-rejected", "REJECTED", "Rejected "] : fDone ? ["badge-final", "FINAL DONE", "Final done "] : ["", "PENDING", "Not finalised yet"];
    return '<tr data-id="' + c.id + '"' + (rej ? ' class="is-rejected"' : "") + ">" +
      '<td class="c-sn">' + sn + "</td>" +
      '<td class="c-uid' + hitClass("created", c.created_at) + '" title="Added ' + esc(fmtFull(c.created_at)) + '">' + esc(c.code) + ' <span class="sub">' + fmtDay(parseDT(c.created_at)) + "</span></td>" +
      '<td class="c-mobile"><span class="mobile-cell"><span class="mobile-num">' + fmtMobile(c.mobile) + "</span>" +
        '<button type="button" class="btn-icon copy-btn" data-act="copy" aria-label="Copy number" title="Copy number' + (mDone ? "" : " and mark message done") + '">' +
        '<svg class="i i-sm"><use href="#i-copy"/></svg></button></span></td>' +
      '<td class="c-name"><button type="button" class="review-btn name-btn' + (c.name ? "" : " is-empty") + '" data-act="name" aria-label="Candidate name' +
        (c.name ? ": " + esc(c.name) : "") + '" title="' + (c.name ? esc(c.name) + " · click to edit" : "Add the candidate's name") + '"><span>' + (c.name ? esc(c.name) : "Add name") + "</span></button></td>" +
      '<td class="c-msg' + hitClass("message", c.message_at) + '"><button type="button" class="badge' + (mDone ? " badge-done" : "") + '" data-act="msg" ' +
        'aria-pressed="' + mDone + '" title="' + (mDone ? "Messaged " + esc(fmtFull(c.message_at)) + " · click to undo" : "Click to mark as messaged") + '">' + (mDone ? "DONE" : "UNDONE") + "</button>" +
        (mDone && c.message_at ? ' <span class="sub">' + fmtDay(parseDT(c.message_at)) + "</span>" : "") + "</td>" +
      '<td class="c-resume' + hitClass("resume", c.resume_at) + '"><button type="button" class="badge' + (c.resume_done ? " badge-done" : "") + '" data-act="resume" ' +
        'aria-pressed="' + c.resume_done + '" title="' + (c.resume_done ? "Resume received " + esc(fmtFull(c.resume_at)) + " · click to set back to pending" : "Click when the resume has been received") + '">' +
        (c.resume_done ? "DONE" : "PENDING") + "</button>" +
        (c.resume_done ? ' <span class="sub">' + esc(fmtFull(c.resume_at)) + "</span>" : "") + "</td>" +
      reviewCell(c, 1) + dateCell(c.call1_at, "call1") +
      reviewCell(c, 2) + dateCell(c.call2_at, "call2") +
      reviewCell(c, 3) + dateCell(c.call3_at, "call3") +
      '<td class="c-final' + (hitClass("final", c.final_at) || hitClass("rejected", c.rejected_at)) + '"><span class="badge ' + status[0] + '" title="' + status[2] + esc(fmtFull(statusAt)) + '">' + status[1] + "</span>" +
        (statusAt ? ' <span class="sub">' + fmtDay(parseDT(statusAt)) + "</span>" : "") + "</td>" +
      '<td class="c-actions"><span class="actions">' + actionList(c).filter(function (a) { return !a.barOnly; }).slice(1).map(actionHTML).join("") + "</span>" +
        '<button type="button" class="act-toggle" data-act="toggle" aria-label="Actions for ' + fmtMobile(c.mobile) + '" aria-expanded="' + (openId === c.id) + '">' +
        '<svg class="i"><use href="#i-chev-down"/></svg></button></td></tr>';
  }

  // Every action for a contact. Desktop shows them in the Actions column (Copy sits next to the
  // number there); small screens show them in the row's expandable action bar.
  function actionList(c) {
    var fDone = c.final_done && !c.rejected;
    return [
      { act: "copy", icon: "i-copy", label: "Copy number" },
      { act: "name", icon: "i-user", label: c.name ? "Edit name" : "Add name", title: "Candidate name", barOnly: true },
      // On wide screens the Resume Status column has its own button, so this one is only in the bar.
      { act: "resume", icon: c.resume_done ? "i-undo" : "i-file", label: c.resume_done ? "Undo resume" : "Got resume",
        title: c.resume_done ? "Set the resume back to pending" : "Mark the resume as received", barOnly: true },
      { act: "final", icon: fDone ? "i-undo" : "i-check", label: fDone ? "Reopen" : "Accept", title: fDone ? "Undo final done" : "Accept: mark final done", text: true },
      { act: "reject", icon: c.rejected ? "i-undo" : "i-x", label: c.rejected ? "Restore" : "Reject", title: c.rejected ? "Undo the rejection and restore the previous status" : "Mark as rejected", text: true },
      { act: "whatsapp", icon: "i-whatsapp", label: "WhatsApp", title: "Open WhatsApp chat" + (templates.some(function (t) { return t.active; }) ? " with a default message" : "") + (c.message_done ? "" : " and mark message done"), href: "https://wa.me/91" + c.mobile },
      { act: "call", icon: "i-phone", label: "Call", href: "tel:+91" + c.mobile },
      { act: "history", icon: "i-history", label: "History" },
      { act: "delete", icon: "i-trash", label: "Delete" }
    ];
  }
  function actionTag(a, cls, inner) {
    var attrs = ' class="' + cls + " act-" + a.act + '" data-act="' + a.act + '" title="' + esc(a.title || a.label) + '"';
    return a.href
      ? "<a" + attrs + ' href="' + a.href + '"' + (a.act === "whatsapp" ? ' target="_blank" rel="noopener noreferrer"' : "") + ">" + inner + "</a>"
      : '<button type="button"' + attrs + ">" + inner + "</button>";
  }
  function actionHTML(a) {
    return a.text ? actionTag(a, "act-text", a.label)
      : actionTag(a, "btn-icon", '<svg class="i i-sm" role="img" aria-label="' + a.label + '"><use href="#' + a.icon + '"/></svg>');
  }

  /* Expandable action bar: one extra row under the contact, at most one open at a time. */
  var openId = null;
  function barHTML(c) {
    return '<tr class="bar-row' + (c.rejected ? " is-rejected" : "") + '" data-id="' + c.id + '"><td colspan="14"><div class="bar" role="group" aria-label="Actions for ' + fmtMobile(c.mobile) + '">' +
      '<div class="bar-title"><b>' + fmtMobile(c.mobile) + "</b> " + esc(c.code) + (c.name ? ' · <b class="bar-name">' + esc(c.name) + "</b>" : "") + "</div>" +
      '<div class="bar-actions">' + actionList(c).map(function (a) {
        return actionTag(a, "bar-btn", '<svg class="i"><use href="#' + a.icon + '"/></svg><span>' + a.label + "</span>");
      }).join("") + "</div></div></td></tr>";
  }
  function setBar(id) {
    var old = $(".bar-row", el.rows);
    if (old) old.remove();
    openId = id;
    $$(".act-toggle", el.rows).forEach(function (b) { b.setAttribute("aria-expanded", String(+b.closest("tr").dataset.id === id)); });
    var tr = id && el.rows.querySelector('tr[data-id="' + id + '"]');
    if (!tr) return;
    tr.insertAdjacentHTML("afterend", barHTML(rowsById.get(id)));
    tr.nextSibling.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  function serialFor(id) {
    var idx = 0, i = 0;
    rowsById.forEach(function (_c, key) { if (key === id) idx = i; i++; });
    return (state.page - 1) * state.per_page + idx + 1;
  }
  function updateRow(c) {
    rowsById.set(c.id, c);
    var tr = el.rows.querySelector('tr[data-id="' + c.id + '"]');
    if (!tr) return;
    // Redrawing replaces the buttons, so put keyboard focus back where it was.
    var f = document.activeElement, fRow = f && f.dataset.act && f.closest("tr");
    var inBar = fRow && fRow.classList.contains("bar-row"), hadFocus = fRow && +fRow.dataset.id === c.id;
    var bar = openId === c.id && tr.nextElementSibling;
    var tmp = document.createElement("tbody");
    tmp.innerHTML = rowHTML(c, serialFor(c.id)) + (bar ? barHTML(c) : "");
    if (bar) bar.replaceWith(tmp.lastChild);
    tr.replaceWith(tmp.firstChild);
    if (hadFocus) {
      var sel = '[data-act="' + f.dataset.act + '"]' + (f.dataset.call ? '[data-call="' + f.dataset.call + '"]' : "");
      var again = el.rows.querySelector((inBar ? ".bar-row " : 'tr[data-id="' + c.id + '"] ') + sel);
      if (again) again.focus({ preventScroll: true });
    }
  }
  function showLoading() {
    el.rows.innerHTML = '<tr class="loading"><td colspan="14">Loading contacts…</td></tr>';
  }
  function emptyState(filtered) {
    el.empty.hidden = false;
    el.empty.innerHTML = filtered
      ? "<h3>No contacts match</h3><p>Try a different name, number or ID, or loosen the filters.</p>" +
        '<button class="btn" type="button" data-empty="clear">Clear filters</button>'
      : "<h3>No numbers yet</h3><p>Paste a list of mobile numbers and CallTrack will give each one its own permanent ID.</p>" +
        '<button class="btn btn-primary" type="button" data-empty="add">Add numbers</button>';
  }
  el.empty.addEventListener("click", function (e) {
    var b = e.target.closest("[data-empty]");
    if (!b) return;
    if (b.dataset.empty === "add") openAdd(); else clearFilters();
  });

  function renderList(data) {
    rowsById.clear();
    data.rows.forEach(function (c) { rowsById.set(c.id, c); });
    var base = (data.page - 1) * data.per_page;
    el.rows.innerHTML = data.rows.map(function (c, i) { return rowHTML(c, base + i + 1); }).join("");
    setBar(rowsById.has(openId) ? openId : null);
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
    load();
    el.wrap.scrollTop = 0;
  });

  var SUMMARY_LABELS = [["created", "added"], ["message", "messaged"], ["resume", "resumes"], ["call1", "1st calls"], ["call2", "2nd calls"], ["call3", "3rd calls"], ["final", "final done"], ["rejected", "rejected"]];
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
  function isFiltered() { return !!(state.q || state.msg || state.resume || state.final || state.stage || state.from); }

  function load() {
    if (listCtrl) listCtrl.abort();
    listCtrl = new AbortController();
    writeURL();
    highlightStat();
    updateFilterBadge();
    if (firstLoad) showLoading(); else el.table.classList.add("is-loading");
    var p = new URLSearchParams();
    ["q", "msg", "resume", "final", "stage", "field", "from", "to", "sort", "page", "per_page"].forEach(function (k) { if (state[k] !== "" && state[k] != null) p.set(k, state[k]); });
    return api("/api/contacts?" + p.toString(), { signal: listCtrl.signal }).then(function (data) {
      state.page = data.page;
      renderList(data);
      firstLoad = false;
      el.table.classList.remove("is-loading");
    }).catch(function (err) {
      if (err.name === "AbortError") return;
      el.table.classList.remove("is-loading");
      if (firstLoad) el.rows.innerHTML = "";
      CT.toast(err.message, { kind: "error" });
    });
  }
  function reload() { state.page = 1; return load(); }
  function refreshStats() { return api("/api/stats").then(renderStats).catch(function () {}); }

  /* ================================================================ filters */
  function syncFilterInputs() {
    $$("[data-f]", el.filters).forEach(function (inp) { inp.value = state[inp.dataset.f]; });
    el.sort.value = state.sort;
    el.perPage.value = String(state.per_page);
    el.search.value = state.q;
    $('[data-f="to"]', el.filters).min = state.from || "";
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
    if (state.from && state.to && state.to < state.from) {
      CT.toast("The end date is before the start date, so it was cleared.", { kind: "error" });
      state.to = "";
    }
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
    // Errors are already shown as a toast where they happen.
    Promise.resolve().then(fn).catch(function () {}).finally(function () { busy.delete(id); });
  }

  function setMessage(c, done, quiet, via, template) {
    var prev = c;
    updateRow(Object.assign({}, c, { message_done: done, message_at: done ? localISO().replace("T", " ") : null }));
    return api("/api/contacts/" + c.id + "/message", { method: "POST", body: { done: done, at: localISO(), via: via, template: template }, keepalive: true })   // still saved if WhatsApp takes over the screen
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

  // Shared by Final Done and Reject: optimistic update, save, then offer Undo.
  function setStatus(c, action, body, optimistic, message, undo) {
    updateRow(Object.assign({}, c, optimistic));
    body.at = localISO();
    return api("/api/contacts/" + c.id + "/" + action, { method: "POST", body: body })
      .then(function (res) {
        updateRow(res.contact); renderStats(res.stats);
        if (undo) {
          CT.toast(message + " · " + fmtMobile(c.mobile), {
            kind: "success",
            action: { label: "Undo", run: function () { guard(c.id, function () { return undo(res.contact); }); } }
          });
        }
        return res.contact;
      })
      .catch(function (err) { updateRow(c); CT.toast(err.message, { kind: "error" }); throw err; });
  }
  function stamp() { return localISO().replace("T", " "); }

  function setFinal(c, done, quiet) {
    return setStatus(c, "final", { done: done },
      { final_done: done, final_at: done ? (c.final_at || stamp()) : null, rejected: done ? false : c.rejected, rejected_at: done ? null : c.rejected_at },
      done ? "Final done" : "Reopened",
      quiet ? null : function (now) {
        if (!c.rejected) return setFinal(now, !done, true);
        // Final Done replaced a rejection: put both statuses back as they were.
        return (c.final_done ? Promise.resolve(now) : setFinal(now, false, true)).then(function (x) { return setRejected(x, true, true); });
      });
  }

  function setRejected(c, rejected, quiet) {
    return setStatus(c, "reject", { rejected: rejected }, { rejected: rejected, rejected_at: rejected ? stamp() : null },
      rejected ? "Rejected" : "Rejection removed",
      quiet ? null : function (now) { return setRejected(now, !rejected, true); });
  }

  function setResume(c, done, quiet) {
    return setStatus(c, "resume", { done: done }, { resume_done: done, resume_at: done ? stamp() : null },
      done ? "Resume received" : "Resume set back to pending",
      quiet ? null : function (now) { return setResume(now, !done, true); });
  }

  // Copy and WhatsApp both count as messaging the contact.
  function markMessaged(id, via, text, after, template) {
    after = after || function () {};
    var c = rowsById.get(id);
    if (!c) return;
    if (c.message_done) { after(id); CT.toast(text, { kind: "success" }); return; }
    guard(id, function () {
      return setMessage(c, true, true, via, template).then(function (fresh) {
        after(id);
        CT.toast(text + " · message marked done", {
          kind: "success",
          action: { label: "Undo", run: function () { guard(id, function () { return setMessage(fresh, false, true); }); } }
        });
      });
    });
  }
  function showCopied(id) {
    $$('tr[data-id="' + id + '"] [data-act="copy"]', el.rows).forEach(function (b) {
      b.classList.add("is-copied"); $("use", b).setAttribute("href", "#i-check");
    });
  }

  el.rows.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-act]");
    if (!btn) return;
    var tr = btn.closest("tr"), id = +tr.dataset.id, c = rowsById.get(id);
    if (!c) return;
    var act = btn.dataset.act;

    if (act === "toggle") {
      setBar(openId === id ? null : id);
    } else if (act === "copy") {
      copyText(c.mobile).then(function () { markMessaged(id, "copy", "Copied " + fmtMobile(c.mobile), showCopied); },
        function () { CT.toast("Couldn't access the clipboard. Number: " + c.mobile, { kind: "error", duration: 6000 }); });
    } else if (act === "whatsapp") {
      if (!/^[6-9]\d{9}$/.test(c.mobile)) {
        e.preventDefault();
        CT.toast(c.mobile + " is not a valid mobile number.", { kind: "error" });
        return;
      }
      var saved = templates.filter(function (t) { return t.active; });
      if (saved.length) { e.preventDefault(); openPicker(btn, c, saved); return; }
      // The link itself opens the chat; update the row only after the browser has followed it.
      setTimeout(function () { markMessaged(id, "whatsapp", "WhatsApp opened for " + fmtMobile(c.mobile)); }, 0);
    } else if (act === "name") {
      openName(c);
    } else if (act === "resume") {
      guard(id, function () { return setResume(c, !c.resume_done); });
    } else if (act === "msg") {
      guard(id, function () { return setMessage(c, !c.message_done).catch(function () {}); });
    } else if (act === "final") {
      guard(id, function () { return setFinal(c, c.rejected || !c.final_done); });
    } else if (act === "reject") {
      if (c.rejected) { guard(id, function () { return setRejected(c, false); }); return; }
      confirmDialog({
        title: "Reject " + fmtMobile(c.mobile) + "?",
        text: "The contact is marked as REJECTED. Its ID, reviews and history are kept, and you can restore it at any time.",
        ok: "Reject"
      }).then(function (yes) { if (yes) guard(id, function () { return setRejected(c, true); }); });
    } else if (act === "review") {
      openReview(c, +btn.dataset.call);
    } else if (act === "history") {
      openHistory(c);
    } else if (act === "delete") {
      confirmDialog({
        title: "Delete " + fmtMobile(c.mobile) + "?",
        text: "This permanently removes the contact (" + c.code + "), its reviews and its activity history.",
        ok: "Delete"
      }).then(function (yes) {
        if (!yes) return;
        guard(id, function () {
          return api("/api/contacts/" + id, { method: "DELETE" }).then(function (res) {
            renderStats(res.stats);
            CT.toast("Deleted " + fmtMobile(c.mobile), { kind: "success" });
            load();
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
      state.page = 1; syncFilterInputs(); load();
    }).catch(function (err) {
      CT.toast(err.message, { kind: "error" });
      renderDry(lastDry);
    });
  });

  /* ================================================================ shuffle */
  $("#shuffleBtn").addEventListener("click", function () {
    var b = this;
    if (!lastTotalAll) { CT.toast("Add some numbers first."); return; }
    b.disabled = true;
    api("/api/contacts/shuffle", { method: "POST", body: {} }).then(function () {
      state.sort = "custom"; state.page = 1; syncFilterInputs();
      return load();
    }).then(function () {
      CT.toast("Shuffled " + fmtInt(lastTotalAll) + " contacts · IDs and reviews unchanged", { kind: "success" });
    }).catch(function (err) { CT.toast(err.message, { kind: "error" }); })
      .finally(function () { b.disabled = false; });
  });

  /* ================================================================ review modal */
  var reviewModal = $("#reviewModal"), rText = $("#reviewText"), rAt = $("#reviewAt"), rTabs = $("#reviewTabs");
  var rContact = null, rCall = 1, drafts = {};
  function toInputDT(s) { return s ? s.replace(" ", "T").slice(0, 16) : ""; }
  function nowInput() { return localISO().slice(0, 16); }

  function openReview(c, n) {
    rContact = c; drafts = {};
    $("#reviewMeta").textContent = fmtMobile(c.mobile) + " · " + c.code;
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
    confirmDialog({ title: "Clear the " + label + " call review?", text: "The note and date are removed from the table. The old note stays in the activity history.", ok: "Clear review" })
      .then(function (yes) {
        if (!yes) return;
        api("/api/contacts/" + rContact.id + "/review", { method: "POST", body: { call: rCall, text: "" } })
          .then(function (res) { updateRow(res.contact); renderStats(res.stats); CT.toast("Review cleared", { kind: "success" }); })
          .catch(function (err) { CT.toast(err.message, { kind: "error" }); });
      });
  });

  /* ================================================================ candidate name */
  var nameModal = $("#nameModal"), nameInput = $("#nameInput"), nameSave = $("#nameSave"), nameContact = null;
  function openName(c) {
    nameContact = c;
    $("#nameMeta").textContent = fmtMobile(c.mobile) + " · " + c.code + (c.resume_done ? " · resume received" : "");
    nameInput.value = c.name || "";
    CT.openModal(nameModal);
    setTimeout(function () { nameInput.focus(); nameInput.select(); }, 60);
  }
  $("#nameForm").addEventListener("submit", function (e) {
    e.preventDefault();
    if (nameSave.disabled || !nameContact) return;
    var c = nameContact, name = nameInput.value.replace(/\s+/g, " ").trim();
    if (name === (c.name || "")) { CT.closeModal(nameModal); return; }
    nameSave.disabled = true;
    api("/api/contacts/" + c.id + "/name", { method: "POST", body: { name: name || null } })
      .then(function (res) {
        updateRow(res.contact);
        CT.closeModal(nameModal);
        CT.toast(name ? "Name saved · " + res.contact.name : "Name removed", { kind: "success" });
      })
      .catch(function (err) { CT.toast(err.message, { kind: "error" }); })
      .finally(function () { nameSave.disabled = false; });
  });

  /* ================================================================ history modal */
  var ACTION_LABELS = {
    message_done: "Message done",
    message_undone: "Message marked undone",
    call1: "First call review",
    call2: "Second call review",
    call3: "Third call review",
    call1_cleared: "First call review cleared",
    call2_cleared: "Second call review cleared",
    call3_cleared: "Third call review cleared",
    final_done: "Final done",
    final_reopened: "Final reopened",
    rejected: "Rejected",
    unrejected: "Rejection removed",
    resume_done: "Resume received",
    name_set: "Candidate name saved",
    name_cleared: "Candidate name removed",
    resume_pending: "Resume set back to pending"
  };
  function timelineItem(it) {
    return '<li><div class="tl-title">' + esc(ACTION_LABELS[it.action] || it.action) + '<span class="tl-time">' + esc(fmtFull(it.at)) + "</span></div>" +
      (it.detail ? '<div class="tl-text">' + esc(it.detail) + "</div>" : "") + "</li>";
  }
  var historyModal = $("#historyModal");
  function openHistory(c) {
    $("#historyMeta").textContent = fmtMobile(c.mobile) + " · " + c.code + (c.name ? " · " + c.name : "") + " · added " + fmtFull(c.created_at);
    var list = $("#historyList");
    list.innerHTML = '<li class="timeline-empty">Loading…</li>';
    CT.openModal(historyModal);
    api("/api/contacts/" + c.id + "/history").then(function (d) {
      list.innerHTML = d.items.length ? d.items.map(timelineItem).join("") : '<li class="timeline-empty">No activity yet. Copy the number or add a call review to begin.</li>';
    }).catch(function (err) { list.innerHTML = '<li class="timeline-empty">' + esc(err.message) + "</li>"; });
  }

  /* ================================================================ WhatsApp message picker */
  var templates = [];
  var picker = document.createElement("div");
  picker.className = "wa-pop"; picker.hidden = true;
  picker.setAttribute("role", "menu");
  document.body.appendChild(picker);
  var pickerAnchor = null, pickerContact = null;

  function waLink(c, text) { return "https://wa.me/91" + c.mobile + (text ? "?text=" + encodeURIComponent(text) : ""); }
  function waItem(c, title, preview, text, tid) {
    return '<a class="wa-item" role="menuitem" target="_blank" rel="noopener noreferrer" data-wa="open"' + (tid ? ' data-tid="' + tid + '"' : "") +
      ' href="' + esc(waLink(c, text)) + '"><span class="wa-title">' + esc(title) + '</span><span class="wa-text">' + esc(preview) + "</span></a>";
  }
  function openPicker(anchor, c, list) {
    pickerAnchor = anchor; pickerContact = c;
    picker.innerHTML = '<div class="wa-head"><span><b>' + fmtMobile(c.mobile) + "</b> " + esc(c.code) + " · choose a message</span>" +
      '<button type="button" class="btn-icon" data-wa="close" aria-label="Close"><svg class="i i-sm"><use href="#i-x"/></svg></button></div>' +
      '<div class="wa-list">' + list.map(function (t) { return waItem(c, t.title, t.content, t.content, t.id); }).join("") +
      waItem(c, "Open chat only", "No message filled in") + "</div>" +
      '<button type="button" class="wa-manage" data-wa="manage">Manage default messages</button>';
    picker.hidden = false;
    picker.classList.toggle("is-sheet", matchMedia("(max-width: 680px)").matches);
    picker.style.left = picker.style.top = "";
    placePicker();
    $(".wa-item", picker).focus({ preventScroll: true });
  }
  // Next to its button, flipped above it near the bottom of the window. Called again on scroll, so the
  // menu moves with the table; it closes only once the button has scrolled out of sight.
  function placePicker() {
    if (picker.hidden || picker.classList.contains("is-sheet")) return;
    if (!document.contains(pickerAnchor)) { closePicker(false); return; }
    var a = pickerAnchor.getBoundingClientRect(), w = picker.offsetWidth, h = picker.offsetHeight;
    if (a.bottom < 0 || a.top > innerHeight || a.right < 0 || a.left > innerWidth) { closePicker(false); return; }
    picker.style.left = Math.min(Math.max(8, a.right - w), innerWidth - w - 8) + "px";
    picker.style.top = (a.bottom + 4 + h > innerHeight - 8 ? Math.max(8, a.top - 4 - h) : a.bottom + 4) + "px";
  }
  function closePicker(refocus) {
    if (picker.hidden) return;
    picker.hidden = true;
    if (refocus && pickerAnchor && document.contains(pickerAnchor)) pickerAnchor.focus({ preventScroll: true });
    pickerAnchor = pickerContact = null;
  }
  picker.addEventListener("click", function (e) {
    var b = e.target.closest("[data-wa]");
    if (!b) return;
    var c = pickerContact, kind = b.dataset.wa;
    if (kind === "open") {
      // The link opens WhatsApp with the text filled in. Nothing is sent: the user presses Send there.
      var t = templates.filter(function (x) { return String(x.id) === b.dataset.tid; })[0];
      setTimeout(function () {
        markMessaged(c.id, "whatsapp", "WhatsApp opened for " + fmtMobile(c.mobile) + (t ? " with “" + t.title + "”" : ""), null, t && t.title);
      }, 0);
      closePicker(false);
    } else if (kind === "manage") { closePicker(false); openTemplates(); }
    else closePicker(true);
  });
  document.addEventListener("click", function (e) {
    if (!picker.hidden && !picker.contains(e.target) && !(pickerAnchor && pickerAnchor.contains(e.target))) closePicker(false);
  });
  document.addEventListener("keydown", function (e) {
    if (picker.hidden) return;
    if (e.key === "Escape") { e.preventDefault(); closePicker(true); return; }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      var items = $$("a, button", picker), i = items.indexOf(document.activeElement);
      e.preventDefault();
      items[(i + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus();
    }
  });
  window.addEventListener("scroll", function (e) { if (!(e.target.nodeType === 1 && picker.contains(e.target))) placePicker(); }, true);
  window.addEventListener("resize", function () { closePicker(false); });

  /* ================================================================ default messages */
  var tplModal = $("#tplModal"), tplForm = $("#tplForm"), tplName = $("#tplName"), tplText = $("#tplText"), tplSave = $("#tplSave");
  var editingId = null;
  function loadTemplates() {
    return api("/api/templates").then(function (d) { setTemplates(d.items); }).catch(function () {});
  }
  function setTemplates(items) {
    templates = items;
    $("#tplTotal").textContent = items.length;
    $("#tplList").innerHTML = items.length ? items.map(function (t) {
      return '<li class="tpl-item' + (t.active ? "" : " is-off") + '" data-tid="' + t.id + '">' +
        '<div class="tpl-main"><div class="tpl-title">' + esc(t.title) + (t.active ? "" : ' <span class="badge">OFF</span>') + "</div>" +
        '<div class="tpl-text">' + esc(t.content) + "</div>" +
        '<div class="tpl-meta">Added ' + esc(fmtFull(t.created_at)) + (t.updated_at !== t.created_at ? " · edited " + esc(fmtFull(t.updated_at)) : "") + "</div></div>" +
        '<div class="tpl-actions"><label class="tpl-switch" title="Show this message in the WhatsApp list"><input type="checkbox" data-tpl="toggle"' + (t.active ? " checked" : "") + '><span>' + (t.active ? "On" : "Off") + "</span></label>" +
        '<button type="button" class="btn" data-tpl="edit">Edit</button><button type="button" class="btn btn-danger-text" data-tpl="delete">Delete</button></div></li>';
    }).join("") : '<li class="tpl-empty">No messages yet. Add your first one above, for example “Hii” or a resume request.</li>';
    // Row titles mention whether a message can be chosen; redraw them.
    rowsById.forEach(function (c) { updateRow(c); });
  }
  function resetTplForm() {
    editingId = null; tplName.value = tplText.value = "";
    $("#tplFormTitle").textContent = "Add a new message";
    $("#tplCancel").hidden = true; tplSave.textContent = "Save message";
    updateChars();
  }
  function updateChars() { $("#tplChars").textContent = fmtInt(tplText.value.length) + " / 2,000"; }
  function openTemplates() {
    resetTplForm();
    CT.openModal(tplModal);
    loadTemplates();
    setTimeout(function () { tplName.focus(); }, 60);
  }
  $("#openTemplates").addEventListener("click", function () { $(".menu-pop").hidden = true; openTemplates(); });
  tplText.addEventListener("input", updateChars);
  $("#tplCancel").addEventListener("click", resetTplForm);
  tplForm.addEventListener("submit", function (e) {
    e.preventDefault();
    if (tplSave.disabled) return;
    var title = tplName.value.trim(), content = tplText.value.trim();
    if (!title) { CT.toast("Enter a message title.", { kind: "error" }); tplName.focus(); return; }
    if (!content) { CT.toast("Enter the message.", { kind: "error" }); tplText.focus(); return; }
    tplSave.disabled = true;
    var editing = editingId;
    api(editing ? "/api/templates/" + editing : "/api/templates", { method: editing ? "PUT" : "POST", body: { title: title, content: content } })
      .then(function (d) {
        setTemplates(d.items); resetTplForm();
        CT.toast(editing ? "Message updated" : "Message saved", { kind: "success" });
      })
      .catch(function (err) { CT.toast(err.message, { kind: "error" }); })
      .finally(function () { tplSave.disabled = false; });
  });
  $("#tplList").addEventListener("click", function (e) {
    var b = e.target.closest("[data-tpl]");
    if (!b || b.dataset.tpl === "toggle") return;
    var tid = +b.closest("[data-tid]").dataset.tid, t = templates.filter(function (x) { return x.id === tid; })[0];
    if (!t) return;
    if (b.dataset.tpl === "edit") {
      editingId = tid; tplName.value = t.title; tplText.value = t.content; updateChars();
      $("#tplFormTitle").textContent = "Edit “" + t.title + "”";
      $("#tplCancel").hidden = false; tplSave.textContent = "Save changes";
      tplName.focus();
    } else {
      confirmDialog({ title: "Delete “" + t.title + "”?", text: "It is removed from your default messages. Contacts and their history are not affected.", ok: "Delete" })
        .then(function (yes) {
          if (!yes) return;
          api("/api/templates/" + tid, { method: "DELETE" }).then(function (d) {
            setTemplates(d.items);
            if (editingId === tid) resetTplForm();
            CT.toast("Message deleted", { kind: "success" });
          }).catch(function (err) { CT.toast(err.message, { kind: "error" }); });
        });
    }
  });
  $("#tplList").addEventListener("change", function (e) {
    var box = e.target.closest('[data-tpl="toggle"]');
    if (!box) return;
    var tid = +box.closest("[data-tid]").dataset.tid;
    box.disabled = true;
    api("/api/templates/" + tid, { method: "PUT", body: { active: box.checked } })
      .then(function (d) { setTemplates(d.items); })
      .catch(function (err) { box.checked = !box.checked; box.disabled = false; CT.toast(err.message, { kind: "error" }); });
  });

  /* ================================================================ boot */
  var wantsAdd = new URLSearchParams(location.search).get("add") === "1";   // manifest shortcut
  syncFilterInputs();
  if (state.msg || state.resume || state.final || state.stage || state.from) setFiltersOpen(true);
  refreshStats();
  loadTemplates();
  load();
  if (wantsAdd) setTimeout(openAdd, 300);
  // Refresh when the user comes back to the tab after a while (other device may have changed data).
  var hiddenAt = 0;
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) hiddenAt = Date.now();
    else if (hiddenAt && Date.now() - hiddenAt > 60000 && !document.querySelector("dialog[open]")) { refreshStats(); load(); }
  });
})();
