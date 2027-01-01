/* app/platform/static/js/main.js — global utilities */
"use strict";

// API helper — wraps fetch with JSON defaults and error handling
window.api = {
    async request(method, url, body = null) {
        const opts = {
            method,
            headers: { "Content-Type": "application/json" },
            credentials: "same-origin",
        };
        if (body) opts.body = JSON.stringify(body);
        const res = await fetch(url, opts);
        if (!res.ok) throw await res.json();
        return res.json();
    },
    get: (url) => window.api.request("GET", url),
    post: (url, body) => window.api.request("POST", url, body),
};

// Global Theme Toggle — the single source of theme behaviour for every page.
// theme-init.js applies the saved theme before first paint; this keeps it in sync.
const THEME_TOGGLE_SELECTOR = ".theme-toggle, .auth-theme-toggle";

const readSavedTheme = () => {
    try {
        return window.localStorage.getItem("theme");
    } catch {
        return null;
    }
};

const applyTheme = (theme) => {
    const isDark = theme === "dark";
    const label = isDark ? "Switch to light theme" : "Switch to dark theme";
    document.documentElement.setAttribute("data-theme", isDark ? "dark" : "light");

    document.querySelectorAll(THEME_TOGGLE_SELECTOR).forEach((btn) => {
        btn.setAttribute("aria-label", label);
        btn.setAttribute("title", label);
        btn.setAttribute("aria-pressed", String(isDark));
    });
};

document.addEventListener("DOMContentLoaded", () => {
    applyTheme(readSavedTheme() === "dark" ? "dark" : "light");

    document.querySelectorAll(THEME_TOGGLE_SELECTOR).forEach((btn) => {
        btn.addEventListener("click", (e) => {
            e.preventDefault();
            const nextTheme = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
            applyTheme(nextTheme);
            try {
                window.localStorage.setItem("theme", nextTheme);
            } catch {
                // Storage unavailable (e.g. private mode): theme still applies for this page view.
            }
        });
    });

    // Dynamic footer year
    const footerYear = document.getElementById("footer-year");
    if (footerYear) {
        footerYear.textContent = new Date().getFullYear();
    }
});

// Keep tabs in sync when the theme is changed in another window.
window.addEventListener("storage", (e) => {
    if (e.key === "theme") applyTheme(e.newValue === "dark" ? "dark" : "light");
});

// Pages restored by the browser Back/Forward cache skip DOMContentLoaded, so
// re-read the saved theme in case it changed on another page in the meantime.
window.addEventListener("pageshow", (e) => {
    if (e.persisted) applyTheme(readSavedTheme() === "dark" ? "dark" : "light");
});

// Global avatar lightbox handlers
window.openAvatarModal = function (imageUrl) {
    const modal = document.getElementById("avatar-lightbox-modal");
    const img = document.getElementById("avatar-lightbox-img");
    if (modal && img && imageUrl) {
        img.src = imageUrl;
        modal.classList.add("is-open");
    }
};

window.closeAvatarModal = function () {
    const modal = document.getElementById("avatar-lightbox-modal");
    if (modal) {
        modal.classList.remove("is-open");
    }
};

document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") window.closeAvatarModal();
});

document.addEventListener("click", function (e) {
    const modal = document.getElementById("avatar-lightbox-modal");
    if (e.target === modal) window.closeAvatarModal();
});

// HR letters on phones (Dec 2026): the letter keeps its A4 layout and is scaled down to fit its box
// (CSS sets .hr-doc-page to 760px wide below 820px). The box height follows the scaled letter.
(() => {
    const fit = () => {
        document.querySelectorAll(".hr-doc-paper").forEach((box) => {
            const page = box.querySelector(".hr-doc-page");
            if (!page) return;
            page.style.transform = "";
            box.style.height = "";
            const pageWidth = page.offsetWidth;
            const room = box.clientWidth;
            if (!pageWidth || pageWidth <= room) return;
            const scale = room / pageWidth;
            page.style.transform = `scale(${scale})`;
            box.style.height = `${Math.ceil(page.offsetHeight * scale) + 2}px`;
        });
    };
    document.addEventListener("DOMContentLoaded", fit);
    window.addEventListener("load", fit);
    window.addEventListener("resize", fit);
})();

/* Admin, HR and Staff sidebars (Dec 2026): every menu item opens a new page, so the menu used to jump back to the
   top and the open item could be out of sight. The menu's scroll position is kept for the next page (per portal), and
   the open item is always brought into view. Only the menu scrolls, never the page.
   Admin / HR: the whole sidebar scrolls under a sticky logo. Staff: only the menu list scrolls (the logo is outside it). */
(function () {
    function keepPlace() {
        const side = document.querySelector(".admin-sidebar") || document.querySelector(".staff-sidebar .sidebar-nav");
        if (!side) return;
        const key = "side-scroll:" + location.pathname.split("/")[1];  // admin / hr / staff
        try {
            const saved = Number(sessionStorage.getItem(key));
            if (saved) side.scrollTop = saved;
        } catch (e) { /* storage unavailable */ }
        const current = side.querySelector(".admin-nav-item.active, .sidebar-nav-item.active, .staff-stage-item.active");
        if (current) {
            const brand = side.querySelector(":scope > .admin-brand");
            const box = side.getBoundingClientRect(), item = current.getBoundingClientRect();
            const top = box.top + (brand ? brand.offsetHeight : 0);  // below a logo that stays on top
            if (item.top < top || item.bottom > box.bottom) {
                side.scrollTop += item.top - top - (box.bottom - top - item.height) / 2;  // centre it
            }
        }
        const remember = function () {
            try { sessionStorage.setItem(key, String(side.scrollTop)); } catch (e) { /* storage unavailable */ }
        };
        side.addEventListener("click", remember);
        window.addEventListener("pagehide", remember);
    }
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", keepPlace);
    else keepPlace();
})();

// ── Date fields typed by hand (client feedback, Dec 31 2026) ─────────────────
// Chrome lets the year box take 6 digits (e.g. 275760) unless the field has a max, and a day that doesn't exist in
// the month (31 for April, 29 Feb in a normal year) leaves the field "bad". Every date field gets a 4-digit year
// range (1900-9999, unless the page set its own min/max) and a clear message when what was typed isn't a real date.
// Picking from the calendar is unaffected.
(function () {
    const MSG = "Enter a valid date as mm/dd/yyyy, e.g. 12/23/1997.";
    const prepare = (el) => {
        if (el.dataset.dateGuard) return;
        el.dataset.dateGuard = "1";
        if (!el.max) el.max = "9999-12-31";
        if (!el.min) el.min = "1900-01-01";
    };
    const check = (el) => {
        const year = el.value ? Number(el.value.slice(0, 4)) : 0;
        const bad = el.validity.badInput || (el.value && (!/^\d{4}-\d{2}-\d{2}$/.test(el.value) || year < 1900 || year > 9999));
        el.setCustomValidity(bad ? MSG : "");
    };
    const isDate = (el) => el instanceof HTMLInputElement && el.type === "date";
    const prepareAll = () => document.querySelectorAll('input[type="date"]').forEach(prepare);
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", prepareAll);
    else prepareAll();
    // Fields added later (e.g. another dependent row) are set up the moment they get focus, before any typing
    document.addEventListener("focusin", (e) => { if (isDate(e.target)) prepare(e.target); });
    ["input", "change", "blur"].forEach((type) =>
        document.addEventListener(type, (e) => { if (isDate(e.target)) check(e.target); }, true));
    // Check every date field when a submit button is pressed (before the browser's own check), so a half-typed
    // date can't slip through and the message is ours
    document.addEventListener("click", (e) => {
        const btn = e.target instanceof Element && e.target.closest('button[type="submit"], button:not([type]), input[type="submit"]');
        const form = btn && btn.form;
        if (form) form.querySelectorAll('input[type="date"]').forEach(check);
    }, true);
})();
