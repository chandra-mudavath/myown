/* HR workspace: a click anywhere on a row opens it, the sidebar picker jumps to another employee on
   the same tab, and clicking a day in an attendance grid fills in the "Correct a day" form. */
(function () {
    document.querySelectorAll("tr[data-href]").forEach(function (row) {
        row.addEventListener("click", function (ev) {
            if (ev.target.closest("a, button, form, input, select")) return;
            window.location = row.dataset.href;
        });
    });
    // Offer letter HR signature dropdown: show the chosen signature, fill in its HR name, open the upload fields
    var sigSelect = document.querySelector("[data-hr-signature-select]");
    if (sigSelect) {
        var preview = document.querySelector("[data-hr-signature-preview]");
        var newFields = document.querySelector("[data-hr-signature-new]");
        var hrName = document.getElementById("f-signatory_name");
        var newName = document.getElementById("f-signature_name");
        var syncSignature = function (fillName) {
            var opt = sigSelect.options[sigSelect.selectedIndex];
            var image = opt && opt.dataset.image;
            preview.innerHTML = "";
            if (image) {
                var img = document.createElement("img");
                img.src = image; img.alt = "Selected signature";
                preview.appendChild(img);
            }
            var uploading = sigSelect.value === "upload";
            newFields.hidden = !uploading;
            if (newName) newName.required = uploading;
            if (fillName && hrName && opt && opt.dataset.name) hrName.value = opt.dataset.name;
        };
        sigSelect.addEventListener("change", function () { syncSignature(true); });
        if (newName && hrName) newName.addEventListener("input", function () { if (sigSelect.value === "upload") hrName.value = newName.value; });
        syncSignature(false);
    }
    var picker = document.querySelector("[data-hr-picker]");
    if (picker) {
        picker.addEventListener("change", function () {
            window.location = (picker.dataset.base || "/hr/employees") + "/" + encodeURIComponent(picker.value) + "?tab=" + encodeURIComponent(picker.dataset.tab || "summary");
        });
    }
    var correct = document.querySelector("form[data-hr-correct]");
    if (correct) {
        document.querySelectorAll("[data-day]").forEach(function (cell) {
            cell.addEventListener("click", function () {
                var day = correct.querySelector("[name=day]");
                if (day) day.value = cell.dataset.day;
                var who = correct.querySelector("select[name=staff_id]");
                if (who && cell.dataset.staff) who.value = cell.dataset.staff;
                correct.scrollIntoView({ behavior: "smooth", block: "center" });
                var status = correct.querySelector("[name=status]");
                if (status) status.focus();
            });
        });
    }
})();

/* Phones and tablets (under 1024px): the HR sidebar slides in as a drawer from the header's menu button,
   the same way as the admin portal (admin.css has the drawer styles). Backdrop, x and Escape close it. */
(function () {
    var body = document.body;
    var sidebar = document.getElementById("admin-sidebar");
    var backdrop = document.querySelector(".admin-backdrop");
    var btns = document.querySelectorAll(".admin-menu-toggle");
    if (!sidebar || !backdrop || !btns.length) return;
    var isOpen = false, lastTrigger = null;
    function close(restoreFocus) {
        if (!isOpen) return;
        isOpen = false;
        body.classList.remove("admin-nav-open", "admin-drawer-open");
        btns.forEach(function (b) { b.setAttribute("aria-expanded", "false"); });
        if (restoreFocus && lastTrigger) lastTrigger.focus();
    }
    function open(trigger) {
        isOpen = true; lastTrigger = trigger;
        body.classList.add("admin-nav-open", "admin-drawer-open");
        btns.forEach(function (b) { b.setAttribute("aria-expanded", "true"); });
        var first = sidebar.querySelector(".admin-drawer-close");
        if (first) first.focus({ preventScroll: true });
    }
    btns.forEach(function (b) { b.addEventListener("click", function () { if (isOpen) close(true); else open(b); }); });
    backdrop.addEventListener("click", function () { close(true); });
    sidebar.querySelectorAll(".admin-drawer-close").forEach(function (b) { b.addEventListener("click", function () { close(true); }); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape" && isOpen) close(true); });
    sidebar.addEventListener("click", function (e) { if (e.target.closest("a")) close(false); });
    window.matchMedia("(min-width: 1024px)").addEventListener("change", function (e) { if (e.matches) close(false); });
})();

/* Header account menu (Dec 2026): the caret pill opens the menu; a click anywhere else, or Esc, closes it. */
(function () {
    const btn = document.querySelector(".admin-header .admin-user");
    const menu = btn && btn.parentElement.querySelector(".admin-account-menu");
    if (!menu) return;
    function set(open) { btn.setAttribute("aria-expanded", String(open)); menu.hidden = !open; }
    btn.addEventListener("click", function (e) { e.stopPropagation(); set(menu.hidden); });
    document.addEventListener("click", function (e) { if (!menu.hidden && !menu.contains(e.target)) set(false); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !menu.hidden) { set(false); btn.focus(); } });
})();
