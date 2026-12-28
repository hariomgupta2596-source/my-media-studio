(() => {
  "use strict";

  const LAST_PROVIDER_KEY = "mms_last_provider";
  const errBox = document.getElementById("auth-error");
  const okBox = document.getElementById("auth-success");
  const cfg = document.getElementById("auth-config");

  function getCookie(name) {
    const m = document.cookie.match(new RegExp("(?:^|; )" + name + "=([^;]*)"));
    return m ? decodeURIComponent(m[1]) : "";
  }

  function showError(msg) {
    if (okBox) okBox.classList.add("hidden");
    if (!errBox) return;
    errBox.textContent = msg;
    errBox.classList.remove("hidden");
  }

  function showSuccess(msg) {
    if (errBox) errBox.classList.add("hidden");
    if (!okBox) return;
    okBox.textContent = msg;
    okBox.classList.remove("hidden");
  }

  function clearAlerts() {
    if (errBox) errBox.classList.add("hidden");
    if (okBox) okBox.classList.add("hidden");
  }

  function readJson(resp) {
    return resp.text().then((txt) => {
      try {
        return { ok: resp.ok, status: resp.status, data: JSON.parse(txt) };
      } catch {
        return { ok: false, status: resp.status, data: { error: `Unexpected server response (${resp.status}).` } };
      }
    });
  }

  // Highlight last-used OAuth provider button (matches Supabase UX)
  const lastProvider = getCookie(LAST_PROVIDER_KEY) || localStorage.getItem(LAST_PROVIDER_KEY) || "";
  if (lastProvider) {
    document.querySelectorAll(`.provider-btn[data-provider="${lastProvider}"]`).forEach((btn) => {
      btn.classList.add("is-last-used");
      if (!btn.querySelector(".last-used-badge")) {
        const badge = document.createElement("span");
        badge.className = "last-used-badge";
        badge.textContent = "Last used";
        btn.appendChild(badge);
      }
    });
  }

  // Show inline setup instructions instead of broken redirect when OAuth isn't configured
  const setupDrawer = document.getElementById("oauth-setup-drawer");
  const setupTitle = document.getElementById("setup-title");
  const setupDesc = document.getElementById("setup-desc");
  const setupUri = document.getElementById("setup-redirect-uri");
  const setupClose = document.getElementById("setup-close-btn");
  const copyBtn = document.getElementById("copy-redirect-btn");

  function openSetupFor(provider) {
    if (!setupDrawer || !cfg) return;
    const isGh = provider === "github";
    if (setupTitle) setupTitle.textContent = isGh ? "GitHub OAuth setup needed" : "Google OAuth setup needed";
    if (setupDesc) {
      setupDesc.textContent = isGh
        ? "Set GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET in .env or Vercel Environment Variables with this callback URL:"
        : "Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env or Vercel Environment Variables with this redirect URI:";
    }
    if (setupUri) {
      setupUri.textContent = isGh ? cfg.dataset.githubRedirect : cfg.dataset.googleRedirect;
    }
    setupDrawer.classList.remove("hidden");
  }

  document.querySelectorAll(".provider-btn[data-provider]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      if (btn.dataset.configured === "0") {
        e.preventDefault();
        openSetupFor(btn.dataset.provider);
      }
    });
  });

  if (setupClose && setupDrawer) {
    setupClose.addEventListener("click", () => setupDrawer.classList.add("hidden"));
  }

  if (copyBtn && setupUri) {
    copyBtn.addEventListener("click", () => {
      navigator.clipboard?.writeText(setupUri.textContent.trim()).then(() => {
        copyBtn.textContent = "Copied";
        setTimeout(() => { copyBtn.textContent = "Copy"; }, 1800);
      });
    });
  }

  // Show/hide password toggle buttons
  document.querySelectorAll("[data-toggle-pw]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = document.getElementById(btn.dataset.togglePw);
      if (!input) return;
      const isHidden = input.type === "password";
      input.type = isHidden ? "text" : "password";
      btn.setAttribute("aria-label", isHidden ? "Hide password" : "Show password");
    });
  });

  // Live password strength indicator on signup
  const signupPw = document.getElementById("signup-password");
  const pwBar = document.getElementById("pw-meter-bar");
  const pwHint = document.getElementById("pw-hint");
  if (signupPw && pwBar && pwHint) {
    signupPw.addEventListener("input", () => {
      const val = signupPw.value;
      let score = 0;
      if (val.length >= 8) score += 1;
      if (val.length >= 12) score += 1;
      if (/[A-Z]/.test(val) && /[a-z]/.test(val)) score += 1;
      if (/\d/.test(val)) score += 1;
      if (/[^A-Za-z0-9]/.test(val)) score += 1;

      const pct = val.length === 0 ? 0 : Math.min(100, score * 20);
      pwBar.style.width = `${pct}%`;
      if (score <= 2) {
        pwBar.style.background = "#ef4444";
        pwHint.textContent = val.length < 8 ? "At least 8 characters required." : "Weak — add uppercase letters or numbers.";
      } else if (score === 3) {
        pwBar.style.background = "#f59e0b";
        pwHint.textContent = "Fair password — add a symbol for extra strength.";
      } else {
        pwBar.style.background = "#3ecf8e";
        pwHint.textContent = "Strong password.";
      }
    });
  }

  // Email Sign-In
  const loginForm = document.getElementById("email-login-form");
  if (loginForm) {
    loginForm.addEventListener("submit", (e) => {
      e.preventDefault();
      clearAlerts();
      const btn = document.getElementById("login-submit-btn");
      const fd = new FormData(loginForm);
      const email = (fd.get("email") || "").trim();
      const password = fd.get("password") || "";
      if (!email || !password) {
        showError("Please enter both your email address and password.");
        return;
      }
      if (btn) { btn.disabled = true; btn.textContent = "Signing in..."; }
      fetch("/auth/email/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password, next: fd.get("next") }),
      })
        .then(readJson)
        .then(({ ok, data }) => {
          if (!ok) {
            if (btn) { btn.disabled = false; btn.textContent = "Sign In"; }
            showError(data.error || "Invalid email or password.");
            return;
          }
          localStorage.setItem(LAST_PROVIDER_KEY, "email");
          window.location.href = data.redirect || "/#studio";
        })
        .catch(() => {
          if (btn) { btn.disabled = false; btn.textContent = "Sign In"; }
          showError("Network error while signing in. Please try again.");
        });
    });
  }

  // Email Sign-Up
  const signupForm = document.getElementById("email-signup-form");
  if (signupForm) {
    signupForm.addEventListener("submit", (e) => {
      e.preventDefault();
      clearAlerts();
      const btn = document.getElementById("signup-submit-btn");
      const fd = new FormData(signupForm);
      const name = (fd.get("name") || "").trim();
      const email = (fd.get("email") || "").trim();
      const password = fd.get("password") || "";
      const confirm = fd.get("confirm_password") || "";
      if (!name || !email) {
        showError("Please enter your name and email address.");
        return;
      }
      if (password.length < 8) {
        showError("Password must be at least 8 characters long.");
        return;
      }
      if (password !== confirm) {
        showError("Passwords do not match.");
        return;
      }
      if (btn) { btn.disabled = true; btn.textContent = "Creating account..."; }
      fetch("/auth/email/signup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, email, password, next: fd.get("next") }),
      })
        .then(readJson)
        .then(({ ok, data }) => {
          if (!ok) {
            if (btn) { btn.disabled = false; btn.textContent = "Create Account"; }
            showError(data.error || "Could not create account.");
            return;
          }
          localStorage.setItem(LAST_PROVIDER_KEY, "email");
          window.location.href = data.redirect || "/#studio";
        })
        .catch(() => {
          if (btn) { btn.disabled = false; btn.textContent = "Create Account"; }
          showError("Network error while creating account.");
        });
    });
  }

  // Forgot Password
  const forgotForm = document.getElementById("forgot-form");
  if (forgotForm) {
    forgotForm.addEventListener("submit", (e) => {
      e.preventDefault();
      clearAlerts();
      const btn = document.getElementById("forgot-submit-btn");
      const fd = new FormData(forgotForm);
      const email = (fd.get("email") || "").trim();
      if (!email) {
        showError("Please enter your email address.");
        return;
      }
      if (btn) { btn.disabled = true; btn.textContent = "Sending..."; }
      fetch("/auth/email/forgot", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email }),
      })
        .then(readJson)
        .then(({ ok, data }) => {
          if (btn) { btn.disabled = false; btn.textContent = "Send Reset Link"; }
          if (!ok) {
            showError(data.error || "Could not process reset request.");
            return;
          }
          showSuccess(data.message || "If an account exists, a reset link is ready.");
          if (data.dev_reset_url) {
            const box = document.getElementById("dev-reset-box");
            const link = document.getElementById("dev-reset-link");
            if (box && link) {
              link.href = data.dev_reset_url;
              link.textContent = data.dev_reset_url;
              box.classList.remove("hidden");
            }
          }
        })
        .catch(() => {
          if (btn) { btn.disabled = false; btn.textContent = "Send Reset Link"; }
          showError("Network error while requesting reset link.");
        });
    });
  }

  // Reset Password
  const resetForm = document.getElementById("reset-form");
  if (resetForm) {
    resetForm.addEventListener("submit", (e) => {
      e.preventDefault();
      clearAlerts();
      const btn = document.getElementById("reset-submit-btn");
      const fd = new FormData(resetForm);
      const password = fd.get("password") || "";
      const confirm = fd.get("confirm_password") || "";
      if (password.length < 8) {
        showError("Password must be at least 8 characters long.");
        return;
      }
      if (password !== confirm) {
        showError("Passwords do not match.");
        return;
      }
      if (btn) { btn.disabled = true; btn.textContent = "Updating..."; }
      fetch("/auth/email/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: fd.get("token"), password }),
      })
        .then(readJson)
        .then(({ ok, data }) => {
          if (!ok) {
            if (btn) { btn.disabled = false; btn.textContent = "Update Password"; }
            showError(data.error || "Could not update password.");
            return;
          }
          showSuccess("Password updated! Redirecting to studio...");
          setTimeout(() => { window.location.href = data.redirect || "/#studio"; }, 650);
        })
        .catch(() => {
          if (btn) { btn.disabled = false; btn.textContent = "Update Password"; }
          showError("Network error updating password.");
        });
    });
  }
})();
