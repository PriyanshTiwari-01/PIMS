/* PIMS Client-Side UI Enhancements (Vanilla JS + HTMX hooks) */

(function () {
  "use strict";

  const THEME_KEY = "pims-theme";

  function applyTheme(theme) {
    if (theme === "dark") {
      document.documentElement.setAttribute("data-theme", "dark");
    } else {
      document.documentElement.removeAttribute("data-theme");
    }
    document.querySelectorAll("[data-theme-toggle]").forEach(function (btn) {
      btn.setAttribute("aria-pressed", theme === "dark" ? "true" : "false");
      const label = btn.querySelector("[data-theme-label]");
      if (label) {
        label.textContent = theme === "dark" ? "Light" : "Dark";
      }
    });
  }

  function currentTheme() {
    return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
  }

  function initThemeToggles() {
    applyTheme(currentTheme());
    document.addEventListener("click", function (event) {
      const toggle = event.target.closest("[data-theme-toggle]");
      if (!toggle) return;
      const next = currentTheme() === "dark" ? "light" : "dark";
      try {
        localStorage.setItem(THEME_KEY, next);
      } catch (_err) {
        // Ignore storage restrictions
      }
      applyTheme(next);
    });
  }

  /* ==================== Sidebar (Mobile) ==================== */

  function initSidebar() {
    const sidebar = document.getElementById("app-sidebar");
    const backdrop = document.getElementById("sidebar-backdrop");
    if (!sidebar || !backdrop) return;

    function closeSidebar() {
      sidebar.classList.remove("is-open");
      backdrop.classList.remove("is-open");
      document.querySelectorAll("[data-sidebar-toggle]").forEach(function (btn) {
        btn.setAttribute("aria-expanded", "false");
      });
    }

    function openSidebar() {
      sidebar.classList.add("is-open");
      backdrop.classList.add("is-open");
      document.querySelectorAll("[data-sidebar-toggle]").forEach(function (btn) {
        btn.setAttribute("aria-expanded", "true");
      });
    }

    document.addEventListener("click", function (event) {
      const btn = event.target.closest("[data-sidebar-toggle]");
      if (btn) {
        if (sidebar.classList.contains("is-open")) {
          closeSidebar();
        } else {
          openSidebar();
        }
        return;
      }
      if (event.target === backdrop) {
        closeSidebar();
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && sidebar.classList.contains("is-open")) {
        closeSidebar();
      }
    });

    sidebar.addEventListener("click", function (event) {
      if (event.target.closest(".nav-link") && sidebar.classList.contains("is-open")) {
        closeSidebar();
      }
    });
  }

  /* ==================== User Menu Dropdown ==================== */

  function initUserMenu() {
    const btn = document.getElementById("user-menu-btn");
    const menu = document.getElementById("user-menu-dropdown");
    if (!btn || !menu) return;

    function closeMenu() {
      menu.hidden = true;
      btn.setAttribute("aria-expanded", "false");
    }

    btn.addEventListener("click", function (event) {
      event.stopPropagation();
      const willOpen = menu.hidden;
      menu.hidden = !willOpen;
      btn.setAttribute("aria-expanded", willOpen ? "true" : "false");
    });

    document.addEventListener("click", function (event) {
      if (!menu.hidden && !menu.contains(event.target) && !btn.contains(event.target)) {
        closeMenu();
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !menu.hidden) {
        closeMenu();
        btn.focus();
      }
    });
  }

  /* ==================== Slide-Over Drawer ==================== */

  let lastDrawerOpener = null;

  function openDrawer(opener) {
    const root = document.getElementById("drawer-root");
    if (!root) return;
    const alreadyOpen = root.classList.contains("is-open");
    if (!alreadyOpen) {
      if (opener) {
        lastDrawerOpener = opener;
      } else if (document.activeElement instanceof HTMLElement) {
        lastDrawerOpener = document.activeElement;
      }
    }
    root.classList.add("is-open");
    root.setAttribute("aria-hidden", "false");
    document.body.style.overflow = "hidden";

    if (!alreadyOpen) {
      const focusTarget = root.querySelector("input:not([type=hidden]), select, textarea, [data-drawer-close]");
      if (focusTarget) {
        window.setTimeout(function () {
          focusTarget.focus();
        }, 20);
      }
    }
  }

  function closeDrawer() {
    const root = document.getElementById("drawer-root");
    if (!root) return;
    root.classList.remove("is-open");
    root.setAttribute("aria-hidden", "true");
    document.body.style.overflow = "";
    const content = document.getElementById("drawer-content");
    if (content) {
      content.innerHTML = "";
    }
    if (lastDrawerOpener && typeof lastDrawerOpener.focus === "function") {
      lastDrawerOpener.focus();
      lastDrawerOpener = null;
    }
  }

  function initDrawer() {
    document.addEventListener("click", function (event) {
      if (event.target.closest("[data-drawer-close]")) {
        closeDrawer();
      }
    });

    document.addEventListener("keydown", function (event) {
      const root = document.getElementById("drawer-root");
      if (!root || !root.classList.contains("is-open")) return;
      if (event.key === "Escape") {
        closeDrawer();
        return;
      }
      if (event.key === "Tab") {
        const focusables = root.querySelectorAll(
          'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
        );
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    });

    document.body.addEventListener("htmx:afterSwap", function (event) {
      const target = event.detail && event.detail.target;
      if (target && target.id === "drawer-content" && target.querySelector(".drawer-header")) {
        openDrawer();
      }
    });

    document.body.addEventListener("closeDrawer", function () {
      closeDrawer();
    });
  }

  /* ==================== Toast Notifications ==================== */

  function showToast(message, variant) {
    const region = document.getElementById("toast-region");
    if (!region || !message) return;

    const toast = document.createElement("div");
    toast.className = "toast is-" + (variant || "info");
    toast.setAttribute("role", "status");

    const text = document.createElement("span");
    text.textContent = message;

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "toast-close";
    closeBtn.setAttribute("aria-label", "Dismiss notification");
    closeBtn.innerHTML = "&times;";
    closeBtn.addEventListener("click", function () {
      toast.remove();
    });

    toast.appendChild(text);
    toast.appendChild(closeBtn);
    region.appendChild(toast);

    window.setTimeout(function () {
      if (toast.isConnected) {
        toast.remove();
      }
    }, 4500);
  }

  window.pimsToast = showToast;

  function initToasts() {
    document.body.addEventListener("showToast", function (event) {
      const detail = event.detail || {};
      showToast(detail.message || "Action completed.", detail.variant || "success");
    });

    document.body.addEventListener("htmx:responseError", function (event) {
      const xhr = event.detail && event.detail.xhr;
      if (xhr && xhr.status === 401) {
        window.location.href = "/login";
        return;
      }
      showToast("Request failed. Please verify your input and try again.", "error");
    });
  }

  /* ==================== Confirm Dialog ==================== */

  function initConfirmDialog() {
    const dialog = document.getElementById("confirm-dialog");
    if (!dialog) return;

    const titleEl = document.getElementById("confirm-dialog-title");
    const msgEl = document.getElementById("confirm-dialog-message");
    const okBtn = document.getElementById("confirm-dialog-ok");
    const cancelBtn = document.getElementById("confirm-dialog-cancel");
    let pendingCallback = null;

    function openConfirm(opts, onConfirm) {
      titleEl.textContent = opts.title || "Confirm action";
      msgEl.textContent = opts.message || "Are you sure you want to continue?";
      okBtn.textContent = opts.confirmLabel || "Confirm";
      okBtn.className = "btn " + (opts.variant === "danger" ? "btn-danger" : "btn-primary");
      pendingCallback = onConfirm;
      if (typeof dialog.showModal === "function") {
        dialog.showModal();
      } else {
        dialog.setAttribute("open", "open");
      }
    }

    function closeConfirm() {
      pendingCallback = null;
      if (typeof dialog.close === "function") {
        dialog.close();
      } else {
        dialog.removeAttribute("open");
      }
    }

    okBtn.addEventListener("click", function () {
      const cb = pendingCallback;
      closeConfirm();
      if (typeof cb === "function") cb();
    });

    cancelBtn.addEventListener("click", closeConfirm);

    dialog.addEventListener("cancel", function () {
      pendingCallback = null;
    });

    document.body.addEventListener("htmx:confirm", function (event) {
      if (!event.detail || !event.detail.question) return;
      event.preventDefault();
      const elt = event.detail.elt;
      openConfirm(
        {
          title: (elt && elt.getAttribute("data-confirm-title")) || "Confirm action",
          message: event.detail.question,
          confirmLabel: (elt && elt.getAttribute("data-confirm-label")) || "Confirm",
          variant: (elt && elt.getAttribute("data-confirm-variant")) || "danger",
        },
        function () {
          event.detail.issueRequest(true);
        }
      );
    });
  }

  /* ==================== Password Toggle ==================== */

  function initPasswordToggles() {
    document.addEventListener("click", function (event) {
      const btn = event.target.closest("[data-toggle-password]");
      if (!btn) return;
      const targetId = btn.getAttribute("data-toggle-password");
      const input = document.getElementById(targetId);
      if (!input) return;
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.textContent = show ? "Hide" : "Show";
      btn.setAttribute("aria-pressed", show ? "true" : "false");
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    initThemeToggles();
    initSidebar();
    initUserMenu();
    initDrawer();
    initToasts();
    initConfirmDialog();
    initPasswordToggles();
  });
})();
