// Popovers (<details class="admin-doc-pop">): a click anywhere outside, or Esc, closes them; opening one closes the others
document.addEventListener("click", function (e) {
    document.querySelectorAll("details.admin-doc-pop[open]").forEach(function (pop) {
        if (!pop.contains(e.target)) pop.removeAttribute("open");
    });
});
document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    document.querySelectorAll("details.admin-doc-pop[open]").forEach(function (pop) {
        pop.removeAttribute("open");
        pop.querySelector("summary")?.focus();
    });
});

document.addEventListener("DOMContentLoaded", function () {
    const modalOverlay = document.getElementById("admin-modal-overlay");
    const modalTitle = document.getElementById("modal-title");
    const modalBody = document.getElementById("modal-body");
    const modalCloseBtn = document.getElementById("modal-close-btn");
    let shouldRefreshOnClose = false;

    // Dropdown options for the quick-action forms come from the lookup tables
    // (tax years, filing types, document types, staff roles), loaded once per page.
    let formOptionsPromise = null;
    function loadFormOptions() {
        if (!formOptionsPromise) {
            formOptionsPromise = fetch("/admin/api/form-options").then((res) => {
                if (!res.ok) throw new Error("Could not load form options");
                return res.json();
            });
            formOptionsPromise.catch(() => { formOptionsPromise = null; });
        }
        return formOptionsPromise;
    }
    function escapeHtml(value) {
        return String(value).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
    }
    function optionTags(items, selected) {
        return items.map(({ code, name }) =>
            `<option value="${escapeHtml(code)}"${code === selected ? " selected" : ""}>${escapeHtml(name)}</option>`
        ).join("");
    }
    function yearOptions(opts) {
        return optionTags(opts.tax_years.map((y) => ({ code: y, name: y })), opts.default_tax_year);
    }

    let modalOpener = null;  // the shortcut button, so focus goes back to it on close (FIX-24)
    function openModal(title, contentHtml) {
        if (!modalOverlay || !modalTitle || !modalBody) return;
        shouldRefreshOnClose = false;
        modalOpener = document.activeElement;
        modalTitle.textContent = title;
        modalBody.innerHTML = contentHtml;
        modalOverlay.removeAttribute("hidden");
    }

    function closeModal() {
        if (!modalOverlay) return;
        modalOverlay.setAttribute("hidden", "");
        if (shouldRefreshOnClose) {
            window.location.reload();
            return;
        }
        if (modalOpener && typeof modalOpener.focus === "function") modalOpener.focus();
    }

    // Escape closes the pop-up, like the x button (FIX-24)
    document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && modalOverlay && !modalOverlay.hasAttribute("hidden")) closeModal();
    });

    if (modalCloseBtn) {
        modalCloseBtn.addEventListener("click", closeModal);
    }

    if (modalOverlay) {
        modalOverlay.addEventListener("click", function (e) {
            if (e.target === modalOverlay) closeModal();
        });
    }

    // Quick Action Handlers
    function bindClientHandler() {
        const html = `
            <form id="form-quick-client">
                <div class="modal-form-group">
                    <label>First Name *</label>
                    <input type="text" name="first_name" required pattern="[A-Za-z0-9 \\-]*[A-Za-z][A-Za-z0-9 \\-]*" title="Letters, numbers, spaces and hyphens" placeholder="John">
                </div>
                <div class="modal-form-group">
                    <label>Last Name *</label>
                    <input type="text" name="last_name" required pattern="[A-Za-z0-9 \\-]*[A-Za-z][A-Za-z0-9 \\-]*" title="Letters, numbers, spaces and hyphens" placeholder="Doe">
                </div>
                <div class="modal-form-group">
                    <label>Email Address *</label>
                    <input type="email" name="email" required pattern="[A-Za-z][A-Za-z0-9._+\\-]*@[A-Za-z][A-Za-z0-9\\-]*(\\.[A-Za-z0-9\\-]+)*\\.[A-Za-z]{2,}" title="Start with a letter, e.g. name@gmail.com" placeholder="client@example.com">
                </div>
                <div class="modal-form-group">
                    <label>Phone Number *</label>
                    <input type="tel" name="phone" required placeholder="+1 555-0199">
                </div>
                <button type="submit" class="modal-btn-submit">Create Client</button>
            </form>
        `;
        openModal("+ Add New Client", html);

        document.getElementById("form-quick-client").addEventListener("submit", async function (e) {
            e.preventDefault();
            const formData = new FormData(this);
            try {
                const res = await fetch("/admin/quick-action/client", { method: "POST", body: formData });
                const data = await res.json();
                if (res.ok && data.success) {
                    shouldRefreshOnClose = true;
                    modalBody.innerHTML = `
                        <div class="success-credentials-box">
                            <h4 style="margin-top:0; color:#15803d; font-size:1.1rem;">🎉 Client Account Created!</h4>
                            <p><strong>Client Number:</strong> ${data.client_number}</p>
                            <p><strong>Email:</strong> ${data.email}</p>
                            <p style="margin-top:0.75rem;"><strong>Auto-Generated Temporary Password:</strong></p>
                            <p><span class="cred-highlight">${data.temp_password}</span></p>
                            <small style="display:block; margin-top:0.75rem; color:#166534;">Please share these credentials securely with the client. They'll choose their own password at their first sign-in.</small>
                            <button type="button" id="btn-close-and-refresh" class="modal-btn-submit" style="margin-top: 1rem; background: #166534;">Done & Refresh Dashboard</button>
                        </div>
                    `;
                    const doneBtn = document.getElementById("btn-close-and-refresh");
                    if (doneBtn) doneBtn.addEventListener("click", closeModal);
                } else {
                    alert(data.detail || "Failed to create client.");
                }
            } catch (err) {
                alert("Error submitting request.");
            }
        });
    }

    // Bind triggers for Client Creation
    ["btn-quick-new-client", "rail-btn-new-client", "mob-btn-new-client"].forEach(id => {
        const btn = document.getElementById(id);
        if (btn) btn.addEventListener("click", bindClientHandler);
    });

    // 2. Quick Action: + New Staff
    async function bindStaffHandler() {
        let opts;
        try {
            opts = await loadFormOptions();
        } catch (err) {
            openModal("+ Create New Staff", "<p style='text-align:center;color:#ef4444;'>Couldn't load staff roles. Refresh the page and try again.</p>");
            return;
        }
        const html = `
            <form id="form-quick-staff">
                <div class="modal-form-group">
                    <label>First Name *</label>
                    <input type="text" name="first_name" required pattern="[A-Za-z0-9 \\-]*[A-Za-z][A-Za-z0-9 \\-]*" title="Letters, numbers, spaces and hyphens" placeholder="Jane">
                </div>
                <div class="modal-form-group">
                    <label>Last Name *</label>
                    <input type="text" name="last_name" required pattern="[A-Za-z0-9 \\-]*[A-Za-z][A-Za-z0-9 \\-]*" title="Letters, numbers, spaces and hyphens" placeholder="Smith">
                </div>
                <div class="modal-form-group">
                    <label>Email Address *</label>
                    <input type="email" name="email" required pattern="[A-Za-z][A-Za-z0-9._+\\-]*@[A-Za-z][A-Za-z0-9\\-]*(\\.[A-Za-z0-9\\-]+)*\\.[A-Za-z]{2,}" title="Start with a letter, e.g. name@gmail.com" placeholder="staff@covrenttax.com">
                </div>
                <div class="modal-form-group">
                    <label>Role *</label>
                    <select name="role">
                        ${optionTags(opts.staff_roles)}
                    </select>
                </div>
                <button type="submit" class="modal-btn-submit">Create Staff Member</button>
            </form>
        `;
        openModal("+ Add New Staff", html);

        document.getElementById("form-quick-staff").addEventListener("submit", async function (e) {
            e.preventDefault();
            const formData = new FormData(this);
            try {
                const res = await fetch("/admin/quick-action/staff", { method: "POST", body: formData });
                const data = await res.json();
                if (res.ok && data.success) {
                    shouldRefreshOnClose = true;
                    modalBody.innerHTML = `
                        <div class="success-credentials-box">
                            <h4 style="margin-top:0; color:#15803d; font-size:1.1rem;">🎉 Staff Member Created!</h4>
                            <p><strong>Staff Number:</strong> ${data.staff_number}</p>
                            <p><strong>Email:</strong> ${data.email}</p>
                            <p style="margin-top:0.75rem;"><strong>Auto-Generated Temporary Password:</strong></p>
                            <p><span class="cred-highlight">${data.temp_password}</span></p>
                            <small style="display:block; margin-top:0.75rem; color:#166534;">Please share these credentials with the new staff member. They'll choose their own password at their first sign-in.</small>
                            <button type="button" id="btn-close-and-refresh-staff" class="modal-btn-submit" style="margin-top: 1rem; background: #166534;">Done & Refresh Dashboard</button>
                        </div>
                    `;
                    const doneBtn = document.getElementById("btn-close-and-refresh-staff");
                    if (doneBtn) doneBtn.addEventListener("click", closeModal);
                } else {
                    alert(data.detail || "Error creating staff");
                }
            } catch (err) {
                alert("Network or server error while creating staff.");
            }
        });
    }

    ["btn-quick-new-staff", "rail-btn-new-staff", "mob-btn-new-staff"].forEach(id => {
        const btn = document.getElementById(id);
        if (btn) btn.addEventListener("click", bindStaffHandler);
    });

    // 3. Quick Action: + New Filing
    async function bindFilingHandler() {
        openModal("+ Create New Filing", "<p style='text-align:center;'>Loading clients...</p>");
        try {
            const res = await fetch("/admin/api/clients");
            const clients = await res.json();
            const opts = await loadFormOptions();

            let clientOptionsHtml = clients.map(c => `<option value="${c.id}">${c.name} (${c.client_number})</option>`).join("");
            if (!clients.length) {
                clientOptionsHtml = `<option value="">No clients found - Create a client first</option>`;
            }

            const html = `
                <form id="form-quick-filing">
                    <div class="modal-form-group">
                        <label>Select Client *</label>
                        <select name="client_id" required>
                            ${clientOptionsHtml}
                        </select>
                    </div>
                    <div class="modal-form-group">
                        <label>Tax Year *</label>
                        <select name="tax_year" required>
                            ${yearOptions(opts)}
                        </select>
                    </div>
                    <div class="modal-form-group">
                        <label>Filing Type *</label>
                        <select name="filing_type" required>
                            ${optionTags(opts.tax_types, "individual")}
                        </select>
                    </div>
                    <button type="submit" class="modal-btn-submit">Start New Filing</button>
                </form>
            `;
            openModal("+ Create New Filing", html);

            document.getElementById("form-quick-filing").addEventListener("submit", async function (e) {
                e.preventDefault();
                const formData = new FormData(this);
                try {
                    const createRes = await fetch("/admin/quick-action/filing", { method: "POST", body: formData });
                    const data = await createRes.json();
                    if (createRes.ok && data.success) {
                        window.location.href = data.redirect_url;
                    } else {
                        alert(data.detail || "Error creating filing.");
                    }
                } catch (err) {
                    alert("Error submitting new filing form.");
                }
            });
        } catch (err) {
            openModal("+ Create New Filing", "<p style='color:red;'>Failed to load client list.</p>");
        }
    }

    ["btn-quick-new-filing", "rail-btn-new-filing", "mob-btn-new-filing"].forEach(id => {
        const btn = document.getElementById(id);
        if (btn) btn.addEventListener("click", bindFilingHandler);
    });

    // 4. Quick Action: Upload Document
    function bindUploadDocHandler() {
        const promptHtml = `
            <div style="text-align: center; padding: 0.5rem 0;">
                <p style="font-size: 1rem; font-weight: 600; margin-bottom: 1.5rem; color: var(--ink-primary);">
                    How would you like to upload the document?
                </p>
                <div style="display: flex; flex-direction: column; gap: 0.85rem;">
                    <button type="button" id="btn-upload-existing-filing" class="modal-btn-submit" style="background: #2563eb;">
                        📄 Upload for Existing Filing
                    </button>
                    <button type="button" id="btn-upload-new-filing" class="modal-btn-submit" style="background: #059669;">
                        ✨ Start New Filing & Upload Document
                    </button>
                </div>
            </div>
        `;
        openModal("↑ Select Upload Destination", promptHtml);

        // Handler: Existing Filing
        document.getElementById("btn-upload-existing-filing").addEventListener("click", async function () {
            openModal("↑ Upload Document for Existing Filing", "<p style='text-align:center;'>Loading filings...</p>");
            try {
                const res = await fetch("/admin/api/filings");
                const filings = await res.json();
                const opts = await loadFormOptions();

                let filingOptionsHtml = filings.map(f => `<option value="${f.id}">${f.case_id} — ${f.client_name} (TY ${f.tax_year})</option>`).join("");
                if (!filings.length) {
                    filingOptionsHtml = `<option value="">No filings found</option>`;
                }

                const html = `
                    <form id="form-quick-upload-doc" enctype="multipart/form-data">
                        <div class="modal-form-group">
                            <label>Select Existing Case / Filing *</label>
                            <select name="filing_id" required>
                                ${filingOptionsHtml}
                            </select>
                        </div>
                        <div class="modal-form-group">
                            <label>Document Category / Type *</label>
                            <select name="doc_type" required>
                                ${optionTags(opts.document_types, "OTHER")}
                            </select>
                        </div>
                        <div class="modal-form-group">
                            <label>Select File *</label>
                            <input type="file" name="file" required>
                        </div>
                        <button type="submit" class="modal-btn-submit">Upload Document</button>
                    </form>
                `;
                openModal("↑ Upload Document for Existing Filing", html);

                document.getElementById("form-quick-upload-doc").addEventListener("submit", async function (e) {
                    e.preventDefault();
                    const formData = new FormData(this);
                    try {
                        const uploadRes = await fetch("/admin/quick-action/upload-document", { method: "POST", body: formData });
                        const data = await uploadRes.json();
                        if (uploadRes.ok && data.success) {
                            modalBody.innerHTML = `
                                <div class="success-credentials-box">
                                    <h4 style="margin-top:0; color:#15803d; font-size:1.1rem;">✅ Document Uploaded!</h4>
                                    <p>${data.message}</p>
                                    <p style="margin-top:0.5rem;">Associated Case: <strong>${data.case_number}</strong></p>
                                    <button type="button" id="btn-close-refresh-doc" class="modal-btn-submit" style="margin-top: 1rem; background: #166534;">Done & Refresh Dashboard</button>
                                </div>
                            `;
                            shouldRefreshOnClose = true;
                            document.getElementById("btn-close-refresh-doc").addEventListener("click", closeModal);
                        } else {
                            alert(data.detail || "Error uploading document.");
                        }
                    } catch (err) {
                        alert("Error uploading document.");
                    }
                });
            } catch (err) {
                openModal("↑ Upload Document for Existing Filing", "<p style='color:red;'>Failed to load filings list.</p>");
            }
        });

        // Handler: New Filing
        document.getElementById("btn-upload-new-filing").addEventListener("click", async function () {
            openModal("✨ Create New Filing with Document", "<p style='text-align:center;'>Loading clients...</p>");
            try {
                const res = await fetch("/admin/api/clients");
                const clients = await res.json();
                const opts = await loadFormOptions();

                let clientOptionsHtml = clients.map(c => `<option value="${c.id}">${c.name} (${c.client_number})</option>`).join("");
                if (!clients.length) {
                    clientOptionsHtml = `<option value="">No clients found - Create a client first</option>`;
                }

                const html = `
                    <form id="form-quick-new-filing-doc" enctype="multipart/form-data">
                        <div class="modal-form-group">
                            <label>Select Client *</label>
                            <select name="client_id" required>
                                ${clientOptionsHtml}
                            </select>
                        </div>
                        <div class="modal-form-group">
                            <label>Tax Year *</label>
                            <select name="tax_year" required>
                                ${yearOptions(opts)}
                            </select>
                        </div>
                        <div class="modal-form-group">
                            <label>Filing Type *</label>
                            <select name="filing_type" required>
                                ${optionTags(opts.tax_types, "individual")}
                            </select>
                        </div>
                        <div class="modal-form-group">
                            <label>Document Category / Type *</label>
                            <select name="doc_type" required>
                                ${optionTags(opts.document_types, "OTHER")}
                            </select>
                        </div>
                        <div class="modal-form-group">
                            <label>Select Initial Document *</label>
                            <input type="file" name="file" required>
                        </div>
                        <button type="submit" class="modal-btn-submit">Create Filing & Upload Document</button>
                    </form>
                `;
                openModal("✨ Create New Filing with Document", html);

                document.getElementById("form-quick-new-filing-doc").addEventListener("submit", async function (e) {
                    e.preventDefault();
                    const formData = new FormData(this);
                    try {
                        const response = await fetch("/admin/quick-action/new-filing-with-doc", { method: "POST", body: formData });
                        const data = await response.json();
                        if (response.ok && data.success) {
                            window.location.href = data.redirect_url;
                        } else {
                            alert(data.detail || "Error creating filing with document.");
                        }
                    } catch (err) {
                        alert("Error creating filing with document.");
                    }
                });
            } catch (err) {
                openModal("✨ Create New Filing with Document", "<p style='color:red;'>Failed to load clients list.</p>");
            }
        });
    }

    ["btn-quick-upload-doc", "rail-btn-upload-doc", "mob-btn-upload-doc"].forEach(id => {
        const btn = document.getElementById(id);
        if (btn) btn.addEventListener("click", bindUploadDocHandler);
    });

    // Admin Avatar Upload Trigger & Header Dropdowns
    const adminAvatarInput = document.getElementById("admin-avatar-input");
    const adminAvatarPreview = document.getElementById("admin-sidebar-preview");
    const adminInitialsSpan = document.getElementById("admin-sidebar-initials");
    const adminHeaderAvatars = document.querySelectorAll(".admin-header-actions img, .admin-header-actions .admin-avatar");
    if (adminAvatarInput) {
        adminAvatarInput.addEventListener("change", async function() {
            if (!this.files || !this.files[0]) return;
            const formData = new FormData();
            formData.append("file", this.files[0]);
            try {
                const res = await fetch("/admin/profile/avatar", { method: "POST", body: formData });
                const data = await res.json();
                if (res.ok && data.avatar_url) {
                    if (adminAvatarPreview) {
                        adminAvatarPreview.src = data.avatar_url;
                        adminAvatarPreview.style.display = "block";
                        const link = document.getElementById("admin-sidebar-link");
                        if (link) {
                            link.href = "javascript:void(0)";
                            link.setAttribute("onclick", `openAvatarModal('${data.avatar_url}')`);
                            link.style.display = "block";
                        }
                    }
                    if (adminInitialsSpan) adminInitialsSpan.style.display = "none";
                    adminHeaderAvatars.forEach(el => {
                        if (el.tagName === "IMG") {
                            el.src = data.avatar_url;
                        } else {
                            const newImg = document.createElement("img");
                            newImg.src = data.avatar_url;
                            newImg.alt = "Admin Avatar";
                            newImg.style.cssText = "width: 36px; height: 36px; border-radius: 50%; object-fit: cover; border: 2px solid var(--brand, #2563eb);";
                            el.parentNode.replaceChild(newImg, el);
                        }
                    });
                    alert("Admin profile picture updated successfully!");
                } else {
                    alert(data.detail || "Error uploading profile picture.");
                }
            } catch (err) {
                alert("Failed to upload profile picture.");
            }
        });
    }

    // Toggle admin header account dropdown menus
    document.addEventListener("click", function(e) {
        const btn = e.target.closest(".admin-avatar-btn");
        if (btn) {
            e.stopPropagation();
            const menu = btn.parentElement.querySelector(".admin-account-menu");
            if (menu) {
                const isOpen = btn.getAttribute("aria-expanded") === "true";
                btn.setAttribute("aria-expanded", String(!isOpen));
                menu.hidden = isOpen;
            }
        } else {
            document.querySelectorAll(".admin-avatar-btn").forEach(b => {
                b.setAttribute("aria-expanded", "false");
                const m = b.parentElement.querySelector(".admin-account-menu");
                if (m) m.hidden = true;
            });
        }
    });
});

// ── Work Queue: select cases and assign them in one go ──
(function () {
    const bar = document.querySelector("[data-bulk-assign]");
    if (!bar) return;
    const all = document.querySelector("[data-select-all]");
    const rows = () => [...document.querySelectorAll("[data-select-row]")];
    const count = bar.querySelector("[data-bulk-count]");
    const submit = bar.querySelector("[data-bulk-submit]");
    function refresh() {
        const n = rows().filter((r) => r.checked).length;
        count.textContent = n ? `${n} case${n === 1 ? "" : "s"} selected` : "No cases selected";
        submit.disabled = n === 0;
        bar.classList.toggle("has-selection", n > 0);
        if (all) {
            all.checked = n > 0 && n === rows().length;
            all.indeterminate = n > 0 && n < rows().length;
        }
    }
    all?.addEventListener("change", () => { rows().forEach((r) => { r.checked = all.checked; }); refresh(); });
    rows().forEach((r) => r.addEventListener("change", refresh));
    refresh();
})();

// Settings: a row's fields post through a hidden form (form="…"); highlight that row's Save button once
// anything in it changes, so it's clear the change isn't saved yet.
document.querySelectorAll(".admin-settings-block [form]:not(button)").forEach((field) => {
    const mark = () => {
        const btn = document.querySelector(`button[type="submit"][form="${field.getAttribute("form")}"]`);
        if (!btn) return;
        btn.classList.add("is-dirty");
        btn.textContent = "Save changes";
        btn.closest("tr")?.classList.add("is-dirty");
    };
    field.addEventListener("change", mark);
    field.addEventListener("input", mark);
});

// Small screens: the sidebar (under 1024px) and the right rail (under 1280px) slide in as drawers.
(function () {
    const body = document.body;
    const sidebar = document.getElementById("admin-sidebar");
    const rail = document.getElementById("admin-rail");
    const backdrop = document.querySelector(".admin-backdrop");
    const menuBtns = document.querySelectorAll(".admin-menu-toggle");
    const railBtns = document.querySelectorAll(".admin-rail-toggle");
    if (!sidebar || !backdrop) return;
    if (rail) railBtns.forEach((b) => { b.hidden = false; });

    const drawers = { nav: { panel: sidebar, btns: menuBtns, cls: "admin-nav-open" },
                      rail: { panel: rail, btns: railBtns, cls: "admin-rail-open" } };
    let openName = null, lastTrigger = null;

    function close(restoreFocus) {
        if (!openName) return;
        const d = drawers[openName];
        body.classList.remove(d.cls, "admin-drawer-open");
        d.btns.forEach((b) => b.setAttribute("aria-expanded", "false"));
        openName = null;
        if (restoreFocus && lastTrigger) lastTrigger.focus();
    }
    function open(name, trigger) {
        const d = drawers[name];
        if (!d.panel) return;
        close(false);
        openName = name; lastTrigger = trigger;
        body.classList.add(d.cls, "admin-drawer-open");
        d.btns.forEach((b) => b.setAttribute("aria-expanded", "true"));
        const first = d.panel.querySelector(".admin-drawer-close");
        if (first) first.focus({ preventScroll: true });
    }
    menuBtns.forEach((b) => b.addEventListener("click", () => openName === "nav" ? close(true) : open("nav", b)));
    railBtns.forEach((b) => b.addEventListener("click", () => openName === "rail" ? close(true) : open("rail", b)));
    backdrop.addEventListener("click", () => close(true));
    document.querySelectorAll(".admin-drawer-close").forEach((b) => b.addEventListener("click", () => close(true)));
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && openName) close(true); });
    // Following a menu link or starting a quick action closes the drawer
    sidebar.addEventListener("click", (e) => { if (e.target.closest("a.admin-nav-item")) close(false); });
    if (rail) rail.addEventListener("click", (e) => { if (e.target.closest(".quick-action-btn, a")) close(false); });
    // Growing the window past a breakpoint shows the panel in place, so drop the drawer state
    const wide = { nav: window.matchMedia("(min-width: 1024px)"), rail: window.matchMedia("(min-width: 1280px)") };
    Object.entries(wide).forEach(([name, mq]) => mq.addEventListener("change", (e) => { if (e.matches && openName === name) close(false); }));
})();
