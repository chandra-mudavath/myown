(function () {
    const profileRoot = document.querySelector("[data-profile]");
    let initialProfile = JSON.parse(profileRoot.dataset.profile);
    const globalMessage = document.getElementById("global-message");
    document.getElementById("completion-bar").style.width = `${initialProfile.completion_percentage}%`;

    // FastAPI returns `detail` as a string, or a list of validation errors.
    function errorText(result, fallback) {
        if (Array.isArray(result.detail)) return result.detail.map((d) => String(d.msg).replace(/^Value error, /, "")).join(" ");
        return result.detail || fallback;
    }

    function showMessage(message, isError) {
        globalMessage.textContent = message;
        globalMessage.className = `cx-alert cx-message visible ${isError ? "cx-alert--error" : "cx-alert--success"}`;
        globalMessage.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }

    function setProfile(profile) {
        document.getElementById("completion-value").textContent = `${profile.completion_percentage}%`;
        document.getElementById("completion-bar").style.width = `${profile.completion_percentage}%`;
        document.getElementById("completion-help").textContent = profile.missing_fields.length
            ? `Complete: ${profile.missing_fields.join(", ")}.`
            : "Your profile is complete.";
        const personal = document.querySelector('[data-form="personal"]');
        personal.querySelector('[name="first_name"]').value = profile.first_name || "";
        personal.querySelector('[name="middle_name"]').value = profile.middle_name || "";
        personal.querySelector('[name="no_middle_name"]').checked = !!profile.no_middle_name;
        personal.querySelector('[name="last_name"]').value = profile.last_name || "";
        personal.querySelector('[name="gender"]').value = profile.gender || "";
        personal.querySelector('[name="date_of_birth"]').value = profile.date_of_birth || "";
        personal.querySelector('[name="occupation"]').value = profile.occupation || "";
        // The SSN never comes back from the server: the box stays empty and shows the last 4 digits (Dec 2026)
        const ssn = personal.querySelector('[name="ssn"]');
        ssn.value = "";
        ssn.placeholder = profile.ssn_masked || "123-45-6789";
        ssn.required = !profile.ssn_masked;
        personal.querySelector("[data-ssn-hint]").textContent = profile.ssn_masked
            ? `Saved as ${profile.ssn_masked}. Leave blank to keep it.`
            : "9 digits, as on your Social Security card.";
        document.querySelector('[data-form="address"] [name="address_line_1"]').value = profile.address_line_1 || "";
        document.querySelector('[data-form="address"] [name="address_line_2"]').value = profile.address_line_2 || "";
        document.querySelector('[data-form="address"] [name="city"]').value = profile.city || "";
        document.querySelector('[data-form="address"] [name="state_province"]').value = profile.state_province || "";
        document.querySelector('[data-form="address"] [name="postal_code"]').value = profile.postal_code || "";
        document.querySelector('[data-form="address"] [name="country"]').value = profile.country || "";
        const phone = document.querySelector('[data-form="contact"] [name="phone"]');  // contact part moved to Email & Mobile (Dec 2026)
        if (phone) phone.value = profile.phone || "";
    }

    function enterEdit(section) {
        section.classList.add("editing");
        section.querySelectorAll("input:not([readonly]), select").forEach((input) => {
            input.disabled = false;
        });
        section.querySelector(".edit-button").hidden = true;
        syncMiddleName();
        syncSpouse();
        if (section.querySelector('[data-form="personal"]') || section.matches('[data-form="personal"]')) fillSecureNumbers(section);
    }

    // Edit shows the saved SSN / ITIN, passport and visa numbers in full so the client can correct them; the page
    // otherwise shows the last 4 digits only. Cancel / Save empties the boxes again (client feedback, Dec 2026).
    async function fillSecureNumbers(section) {
        try {
            const response = await fetch("/client/api/secure-numbers", { cache: "no-store" });
            if (!response.ok || !section.classList.contains("editing")) return;
            const numbers = await response.json();
            Object.entries(numbers).forEach(([name, value]) => {
                const box = section.querySelector(`input[name="${name}"]`);
                if (box && value && !box.value) box.value = value;
            });
        } catch (error) {
            /* the boxes stay empty: blank keeps the saved number */
        }
    }

    function cancelEdit(section) {
        setProfile(initialProfile);
        resetSpouse();
        section.classList.remove("editing");
        section.querySelectorAll("input:not([readonly]), select").forEach((input) => {
            input.disabled = true;
        });
        section.querySelector(".edit-button").hidden = false;
        syncSpouse();
    }

    // Filing status + spouse details (client feedback, Dec 2026; was the Marital status tab). Every status but Single
    // shows Spouse details; hidden parts are switched off so their required fields never block Save.
    const filingStatus = document.querySelector("[data-filing-status]");
    const spouseBlock = document.querySelector("[data-spouse-block]");
    const dateLabels = filingStatus ? JSON.parse(filingStatus.dataset.dateLabels || "{}") : {};
    function showPart(el, show, editing) {
        if (!el) return;
        el.hidden = !show;
        el.querySelectorAll("input, select").forEach((f) => { f.disabled = !show || !editing; });
    }
    function syncSpouse() {
        if (!filingStatus || !spouseBlock) return;
        const editing = !filingStatus.disabled;
        const status = filingStatus.value;
        showPart(spouseBlock, !!status && status !== "single", editing);
        if (spouseBlock.hidden) return;
        const idType = spouseBlock.querySelector('[name="spouse_id"]:checked');
        const applying = !!idType && idType.value === "applying";
        showPart(spouseBlock.querySelector("[data-spouse-idnum]"), !applying, editing);
        spouseBlock.querySelector("[data-spouse-idnum-label]").textContent = `${idType && idType.value === "itin" ? "ITIN" : "SSN"} number`;
        // Applying ITIN: "Apply ITIN through" us (passport / visa box) or Self
        showPart(spouseBlock.querySelector("[data-spouse-itin-via]"), applying, editing);
        showPart(spouseBlock.querySelector("[data-spouse-itin-block]"),
            applying && spouseBlock.querySelector('[name="spouse_itin_via"]').value === "covrenttax", editing);
        showPart(spouseBlock.querySelector("[data-spouse-visa-other]"),
            spouseBlock.querySelector("[data-spouse-visa]").value === "Other", editing);
        spouseBlock.querySelector("[data-spouse-date-label]").textContent = dateLabels[status] || "Date of marriage";
    }
    // Cancel puts back what was saved; a successful save makes the new answers the saved ones
    function spouseFields() {
        return filingStatus ? [filingStatus, ...spouseBlock.querySelectorAll("input, select")] : [];
    }
    function resetSpouse() {
        spouseFields().forEach((f) => {
            if (f.type === "radio") f.checked = f.defaultChecked;
            else if (f.tagName === "SELECT") [...f.options].forEach((o) => { o.selected = o.defaultSelected; });
            else f.value = f.defaultValue;
        });
    }
    // Secure numbers (spouse SSN / ITIN, passport, visa) never come back: the box empties and shows the last 4 digits
    function maskBox(box, mask, hint, emptyHint) {
        if (!box) return;
        box.value = box.defaultValue = "";
        box.placeholder = mask ? (hint ? mask : `Saved ${mask} (leave blank to keep)`) : (box.dataset.emptyPlaceholder || "");
        box.required = !mask;
        if (hint) hint.textContent = mask ? `Saved as ${mask}. Leave blank to keep it.` : emptyHint;
    }
    function commitSpouse(idMasked, itinMasked) {
        spouseFields().forEach((f) => {
            if (f.type === "radio") f.defaultChecked = f.checked;
            else if (f.tagName === "SELECT") [...f.options].forEach((o) => { o.defaultSelected = o.selected; });
            else f.defaultValue = f.value;
        });
        if (!spouseBlock) return;
        maskBox(spouseBlock.querySelector('[name="spouse_id_number"]'), idMasked,
            spouseBlock.querySelector("[data-spouse-id-hint]"), "9 digits.");
        Object.entries(itinMasked || {}).forEach(([key, mask]) => {
            maskBox(spouseBlock.querySelector(`[name="itin_${key}"]`), mask);
        });
    }
    if (filingStatus) {
        document.querySelector('[data-form="personal"]').addEventListener("change", (e) => {
            if (e.target.matches('[data-filing-status], [name="spouse_id"], [data-spouse-visa], [name="spouse_itin_via"]')) syncSpouse();
        });
        syncSpouse();
    }

    // "No middle name" ticked: the middle name box is cleared, switched off and not required
    const noMiddle = document.querySelector("[data-no-middle]");
    const middleName = document.querySelector("[data-middle-name]");
    function syncMiddleName() {
        if (!noMiddle || !middleName) return;
        const editing = !noMiddle.disabled;
        if (noMiddle.checked) middleName.value = "";
        middleName.disabled = !editing || noMiddle.checked;
        middleName.required = !noMiddle.checked;
    }
    if (noMiddle) noMiddle.addEventListener("change", syncMiddleName);

    document
        .querySelectorAll(".edit-button")
        .forEach((button) => button.addEventListener("click", () => enterEdit(button.closest(".profile-section"))));
    document
        .querySelectorAll(".cancel-button")
        .forEach((button) => button.addEventListener("click", () => cancelEdit(button.closest(".profile-section"))));
    document.querySelectorAll("[data-form]").forEach((form) =>
        form.addEventListener("submit", async (event) => {
            event.preventDefault();
            const section = form.closest(".profile-section");
            const saveButton = form.querySelector(".save-button");
            saveButton.disabled = true;
            saveButton.textContent = "Saving...";
            const payload = Object.fromEntries(new FormData(form).entries());
            Object.keys(payload).forEach((key) => {
                if (payload[key] === "") payload[key] = null;
            });
            try {
                const response = await fetch(form.dataset.endpoint, {
                    method: "PUT",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(payload),
                });
                const result = await response.json();
                if (!response.ok) throw new Error(errorText(result, "We could not save your changes. Please try again."));
                setProfile(result.profile);
                initialProfile = result.profile;
                if (form.dataset.form === "personal") commitSpouse(result.spouse_id_masked, result.itin_masked);
                section.classList.remove("editing");
                section.querySelectorAll("input:not([readonly]), select").forEach((input) => {
                    input.disabled = true;
                });
                section.querySelector(".edit-button").hidden = false;
                if (form.dataset.form === "personal") syncSpouse();
                showMessage(result.message, false);
                // Saved: on to the next tab, Taxpayer → Address → Type of return (→ Dependents is done by the
                // Type of return form itself) (client feedback, Dec 2026)
                const next = { personal: "address", address: "return-type" }[form.dataset.form];
                const tab = next && document.querySelector(`[role="tab"][aria-controls="${next}"]`);
                if (tab) {
                    tab.click();
                    tab.closest("[data-cx-tabs]").scrollIntoView({ behavior: "smooth", block: "start" });
                }
            } catch (error) {
                showMessage(error.message, true);
            }
            saveButton.disabled = false;
            saveButton.textContent = form.dataset.form === "contact" ? "Save phone" : "Save changes";
        })
    );

    document.getElementById("email-form")?.addEventListener("submit", async (event) => {
        event.preventDefault();
        const button = event.target.querySelector("button");
        button.disabled = true;
        button.textContent = "Requesting...";
        try {
            const response = await fetch("/client/api/email-request", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ email: event.target.email.value }),
            });
            const result = await response.json();
            if (!response.ok) throw new Error(errorText(result, "We could not submit your request. Please try again."));
            showMessage(result.message, false);
            event.target.reset();
        } catch (error) {
            showMessage(error.message, true);
        }
        button.disabled = false;
        button.textContent = "Request change";
    });

    const avatarInput = document.getElementById("avatar-input");
    const avatarPreview = document.getElementById("avatar-preview");
    if (avatarInput) {
        avatarInput.addEventListener("change", async function () {
            if (!this.files || !this.files[0]) return;
            const formData = new FormData();
            formData.append("file", this.files[0]);
            try {
                const res = await fetch("/client/api/avatar", { method: "POST", body: formData });
                const data = await res.json();
                if (res.ok && data.avatar_url) {
                    if (avatarPreview) avatarPreview.src = data.avatar_url;
                    showMessage("Profile picture updated!", false);
                } else {
                    showMessage(data.detail || "Failed to update profile picture.", true);
                }
            } catch (err) {
                showMessage("Error uploading profile picture.", true);
            }
        });
    }
})();
