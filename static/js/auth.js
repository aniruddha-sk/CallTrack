/* Login / registration: show-password, strength meter, validation, no double submit. */
(function () {
  "use strict";
  var form = document.getElementById("authForm");
  if (!form) return;
  var isRegister = form.dataset.mode === "register";
  var errBox = document.getElementById("formError");
  var pw = form.querySelector("#password");
  var confirmPw = form.querySelector("#confirm");
  var meter = document.getElementById("strength");

  form.querySelectorAll("[data-toggle-pw]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var show = pw.type === "password";
      pw.type = show ? "text" : "password";
      if (confirmPw) confirmPw.type = pw.type;
      btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
      btn.querySelector("use").setAttribute("href", show ? "#i-eye-off" : "#i-eye");
    });
  });

  if (meter) {
    pw.addEventListener("input", function () {
      var v = pw.value, s = 0;
      if (v.length >= 8) s++;
      if (v.length >= 12) s++;
      if (/[A-Z]/.test(v) && /[a-z]/.test(v)) s++;
      if (/\d/.test(v) && /[^A-Za-z0-9]/.test(v)) s++;
      meter.dataset.s = v ? Math.max(1, s) : 0;
    });
  }

  function fail(msg, field) {
    errBox.textContent = msg;
    errBox.hidden = false;
    if (field) field.focus();
    return false;
  }

  form.addEventListener("submit", function (e) {
    errBox.hidden = true;
    var user = form.querySelector("#username");
    var u = user.value.trim();
    var ok = true;
    if (!u) ok = fail("Enter your username.", user);
    else if (isRegister && !/^[A-Za-z0-9_.]{3,32}$/.test(u)) ok = fail("Username must be 3–32 characters: letters, numbers, dot or underscore.", user);
    else if (!pw.value) ok = fail("Enter your password.", pw);
    else if (isRegister && pw.value.length < 8) ok = fail("Password must be at least 8 characters.", pw);
    else if (isRegister && pw.value !== confirmPw.value) ok = fail("Passwords do not match.", confirmPw);
    if (!ok) { e.preventDefault(); return; }
    var btn = form.querySelector('button[type="submit"]');
    if (btn.disabled) { e.preventDefault(); return; }
    btn.disabled = true;
    btn.querySelector("span").textContent = isRegister ? "Creating account…" : "Signing in…";
  });

  // Restore the button if the page is shown from the back/forward cache.
  window.addEventListener("pageshow", function (e) {
    if (e.persisted) {
      var btn = form.querySelector('button[type="submit"]');
      btn.disabled = false;
      btn.querySelector("span").textContent = isRegister ? "Create account" : "Sign in";
    }
  });
})();
