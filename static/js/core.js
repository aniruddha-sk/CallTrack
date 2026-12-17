/* CallTrack core: lite-mode detection, toasts, dialogs, PWA install. Loaded on every page. */
(function () {
  "use strict";
  var root = document.documentElement;

  // Reduce blur/animation on low-power devices (runs before first paint).
  try {
    var lowCPU = navigator.hardwareConcurrency && navigator.hardwareConcurrency <= 4;
    var lowMem = navigator.deviceMemory && navigator.deviceMemory <= 4;
    var saveData = navigator.connection && navigator.connection.saveData;
    var reduceT = window.matchMedia && matchMedia("(prefers-reduced-transparency: reduce)").matches;
    if ((lowCPU && lowMem) || saveData || reduceT) root.classList.add("lite");
  } catch (e) { /* ignore */ }

  var CT = (window.CT = window.CT || {});

  /* ---------------------------------------------------------------- toasts */
  var ICONS = { success: "i-check-circle", error: "i-alert", info: "i-sparkle" };
  CT.toast = function (message, opts) {
    opts = opts || {};
    var box = document.getElementById("toasts");
    if (!box) return;
    var kind = opts.kind || "info";
    var el = document.createElement("div");
    el.className = "toast toast-" + kind;
    el.setAttribute("role", kind === "error" ? "alert" : "status");
    el.innerHTML = '<span class="toast-icon"><svg class="i"><use href="#' + ICONS[kind] + '"/></svg></span>' +
      '<span class="toast-msg"></span>';
    el.querySelector(".toast-msg").textContent = message;
    if (opts.action) {
      var b = document.createElement("button");
      b.type = "button"; b.className = "toast-action"; b.textContent = opts.action.label;
      b.addEventListener("click", function () { dismiss(); opts.action.run(); });
      el.appendChild(b);
    }
    // Keep at most 3 on screen.
    while (box.children.length >= 3) box.removeChild(box.firstChild);
    box.appendChild(el);
    var timer = setTimeout(dismiss, opts.duration || (opts.action ? 5200 : 3000));
    el.addEventListener("mouseenter", function () { clearTimeout(timer); });
    el.addEventListener("mouseleave", function () { timer = setTimeout(dismiss, 1600); });
    function dismiss() {
      clearTimeout(timer);
      if (!el.isConnected || el.classList.contains("is-out")) return;
      el.classList.add("is-out");
      el.addEventListener("animationend", function () { el.remove(); }, { once: true });
      setTimeout(function () { el.remove(); }, 400);
    }
    return dismiss;
  };

  /* ---------------------------------------------------------------- dialogs */
  CT.openModal = function (dlg) {
    if (dlg.open) return;
    dlg.classList.remove("is-closing");
    dlg.showModal();
  };
  CT.closeModal = function (dlg, value) {
    if (!dlg.open || dlg.classList.contains("is-closing")) return;
    var reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    dlg.classList.add("is-closing");
    setTimeout(function () { dlg.classList.remove("is-closing"); dlg.close(value || ""); }, reduce ? 0 : 170);
  };
  document.addEventListener("click", function (e) {
    var dlg = e.target.closest && e.target.closest("dialog.modal");
    if (!dlg) return;
    // Backdrop click (the dialog element itself, outside the card) or [data-close].
    if (e.target === dlg || e.target.closest("[data-close]")) { e.preventDefault(); CT.closeModal(dlg, "cancel"); }
  });
  document.addEventListener("cancel", function (e) {      // Esc key → animated close
    if (e.target.matches && e.target.matches("dialog.modal")) { e.preventDefault(); CT.closeModal(e.target, "cancel"); }
  }, true);

  /* ---------------------------------------------------------------- PWA */
  var deferred = null;
  var DISMISS_KEY = "ct-install-dismissed";
  var isStandalone = function () {
    return matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  };
  var ua = navigator.userAgent;
  var isIOS = /iphone|ipad|ipod/i.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  var dismissedRecently = function () {
    var t = +localStorage.getItem(DISMISS_KEY) || 0;
    return Date.now() - t < 7 * 864e5;
  };

  function card() { return document.getElementById("installCard"); }
  function setTriggers(show) {
    document.querySelectorAll(".install-trigger").forEach(function (b) { b.hidden = !show; });
  }
  function showCard(force) {
    var c = card();
    if (!c || isStandalone() || (!force && dismissedRecently())) return;
    c.querySelector("[data-ios]").hidden = !(isIOS && !deferred);
    c.querySelector("[data-default]").hidden = isIOS && !deferred;
    c.querySelector("#installBtn").hidden = isIOS && !deferred;
    c.classList.remove("is-out");
    c.hidden = false;
  }
  function hideCard(remember) {
    var c = card();
    if (!c || c.hidden) return;
    if (remember) localStorage.setItem(DISMISS_KEY, String(Date.now()));
    c.classList.add("is-out");
    setTimeout(function () { c.hidden = true; c.classList.remove("is-out"); }, 240);
  }
  CT.install = function () {
    if (deferred) {
      deferred.prompt();
      deferred.userChoice.then(function (choice) {
        if (choice.outcome === "accepted") { hideCard(false); setTriggers(false); }
        deferred = null;
      });
    } else if (isIOS) {
      showCard(true);
    }
  };

  window.addEventListener("beforeinstallprompt", function (e) {
    e.preventDefault();
    deferred = e;
    setTriggers(true);
    setTimeout(function () { showCard(false); }, 2200);
  });
  window.addEventListener("appinstalled", function () {
    deferred = null;
    hideCard(false);
    setTriggers(false);
    CT.toast("CallTrack installed. Open it from your home screen.", { kind: "success" });
  });

  document.addEventListener("DOMContentLoaded", function () {
    var c = card();
    if (c) {
      c.querySelector("#installBtn").addEventListener("click", CT.install);
      c.querySelector("#installDismiss").addEventListener("click", function () { hideCard(true); });
    }
    document.querySelectorAll(".install-trigger").forEach(function (b) { b.addEventListener("click", CT.install); });
    if (isIOS && !isStandalone()) {
      setTriggers(true);
      setTimeout(function () { showCard(false); }, 2600);
    }

    // Flash messages → toasts (the auth page shows them inline instead).
    var flash = document.getElementById("flashData");
    if (flash && !document.body.classList.contains("page-auth")) {
      flash.content.querySelectorAll("i").forEach(function (i) {
        CT.toast(i.textContent, { kind: i.dataset.kind === "error" ? "error" : "success" });
      });
    }
  });

  if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "localhost" || location.hostname === "127.0.0.1")) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function () { /* non-fatal */ });
    });
  }
})();
