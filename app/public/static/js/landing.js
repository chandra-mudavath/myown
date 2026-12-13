document.addEventListener("DOMContentLoaded", () => {
    document.body.classList.add("loaded-success");

    const heroCaption = document.querySelector(".hero-art span");
    if (heroCaption) {
        heroCaption.classList.add("hero-art-typed");
        heroCaption.dataset.typedWords =
            "One team. One clear filing process.|One workflow. Every return on track.|One practice. Complete visibility.";
    }

    document.querySelectorAll("[data-typed-words]").forEach((typedElement) => {
        const words = typedElement.dataset.typedWords.split("|");
        let wordIndex = 0;
        let characterIndex = typedElement.textContent.length;
        let deleting = true;

        window.setInterval(() => {
            const currentWord = words[wordIndex];
            if (deleting) {
                characterIndex -= 1;
                if (characterIndex <= 0) {
                    deleting = false;
                    wordIndex = (wordIndex + 1) % words.length;
                }
            } else {
                characterIndex += 1;
                if (characterIndex >= words[wordIndex].length) deleting = true;
            }
            typedElement.textContent = (deleting ? currentWord : words[wordIndex]).slice(0, characterIndex);
        }, 115);
    });

    // No slide-in on scroll: every section shows in place, fitted to the screen (client feedback, Nov 2026).
    // The scroll-reveal (sections sliding in from top / right / bottom / left) was removed.

    const menuButton = document.querySelector(".menu-mobile");
    const menu = document.getElementById("landing-menu");
    if (menuButton && menu) {
        menuButton.addEventListener("click", () => {
            const isOpen = menuButton.classList.toggle("show");
            menu.classList.toggle("hidden", !isOpen);
            menu.classList.toggle("mobile-open", isOpen);
            menuButton.setAttribute("aria-expanded", String(isOpen));
            // the page behind the open menu doesn't scroll (P1-04)
            document.documentElement.classList.toggle("menu-lock", isOpen);
        });

        menu.querySelectorAll("a").forEach((link) => {
            link.addEventListener("click", () => {
                menuButton.classList.remove("show");
                menu.classList.add("hidden");
                menu.classList.remove("mobile-open");
                menuButton.setAttribute("aria-expanded", "false");
                document.documentElement.classList.remove("menu-lock");
            });
        });
    }

    const servicesAccordion = document.querySelector("[data-services-accordion]");
    if (servicesAccordion) {
        const serviceItems = [...servicesAccordion.querySelectorAll("[data-service-item]")];

        const serviceFromHash = () => {
            const item = document.getElementById(window.location.hash.slice(1));
            return item?.matches("[data-service-item]") ? item : null;
        };

        // instant: close without the collapse animation, so the page doesn't shift after we scroll.
        const setServiceState = (item, isOpen, instant = false) => {
            const trigger = item.querySelector(".service-trigger");
            const panel = item.querySelector(".service-panel");
            const toggle = item.querySelector(".service-toggle");
            if (!trigger || !panel || !toggle) return;

            item.classList.toggle("is-open", isOpen);
            trigger.setAttribute("aria-expanded", String(isOpen));
            toggle.textContent = isOpen ? "−" : "+";

            if (isOpen) {
                panel.hidden = false;
            } else if (instant) {
                panel.hidden = true;
            } else {
                window.setTimeout(() => {
                    if (!item.classList.contains("is-open")) panel.hidden = true;
                }, 600);
            }
        };

        const navbarHeight = () => document.querySelector(".main-nav")?.offsetHeight ?? 80;

        const scrollToItemIfNeeded = (item) => {
            const trigger = item.querySelector(".service-trigger");
            if (!trigger) return;
            const rect = trigger.getBoundingClientRect();
            const offset = navbarHeight() + 16;
            // Only scroll if trigger is above the visible area (hidden behind navbar)
            if (rect.top < offset) {
                const top = window.scrollY + rect.top - offset;
                window.scrollTo({ top, behavior: "smooth" });
            }
        };

        serviceItems.forEach((item) => {
            item.querySelector(".service-trigger")?.addEventListener("click", () => {
                const shouldOpen = !item.classList.contains("is-open");
                serviceItems.forEach((serviceItem) => setServiceState(serviceItem, shouldOpen && serviceItem === item));
                if (shouldOpen) {
                    // After transitions complete, check if trigger slipped above navbar
                    window.setTimeout(() => scrollToItemIfNeeded(item), 650);
                }
            });
        });

        // Linked straight to a service (globe, header menu): open only that one and bring its heading
        // just below the navbar. Others close instantly; we scroll again once the panel has opened.
        const scrollToItem = (item) => {
            const trigger = item.querySelector(".service-trigger");
            if (!trigger) return;
            const top = window.scrollY + trigger.getBoundingClientRect().top - (navbarHeight() + 16);
            window.scrollTo({ top: Math.max(0, top), behavior: "auto" });
        };
        const openFromHash = (item) => {
            serviceItems.forEach((serviceItem) => setServiceState(serviceItem, serviceItem === item, true));
            window.requestAnimationFrame(() => scrollToItem(item));
            window.setTimeout(() => scrollToItem(item), 650);
        };

        const hashItem = serviceFromHash();
        if (hashItem) {
            if ("scrollRestoration" in history) history.scrollRestoration = "manual";
            openFromHash(hashItem);
            window.addEventListener("load", () => scrollToItem(hashItem), { once: true });
        }

        window.addEventListener("hashchange", () => {
            const item = serviceFromHash();
            if (item) openFromHash(item);
        });
    }

    const navigation = document.querySelector(".main-nav");
    const backTop = document.querySelector(".back-top");
    backTop?.addEventListener("click", (event) => {
        event.preventDefault();
        const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        window.scrollTo({ top: 0, behavior: reduceMotion ? "auto" : "smooth" });
    });
    const sections = [...document.querySelectorAll(".section[id]")];
    const links = [...document.querySelectorAll('.navbar a[href^="#"]')];

    window.addEventListener("scroll", () => {
        const scrollPosition = window.scrollY;
        navigation?.classList.toggle("navbar-scrolled", scrollPosition >= 80);
        backTop?.classList.toggle("visible", scrollPosition > 300);

        let activeId = "hero";
        sections.forEach((section) => {
            if (section.offsetTop <= scrollPosition + 120) activeId = section.id;
        });
        links.forEach((link) => link.classList.toggle("active", link.getAttribute("href") === `#${activeId}`));
    });

    links.forEach((link) => {
        link.addEventListener("click", (event) => {
            const target = document.querySelector(link.getAttribute("href"));
            if (!target) return;
            event.preventDefault();
            // Home goes to the very top: the hero sits below the fixed header, so scrolling to the
            // element itself would hide its heading behind the header.
            if (target.id === "hero") {
                window.scrollTo({ top: 0, behavior: "smooth" });
                return;
            }
            // The header is fixed (and taller since the bigger logo), so a plain scrollIntoView left the section
            // heading under it. Land the heading just below the header's real height instead.
            const header = document.querySelector(".site-header, header");
            const heading = target.querySelector(".section-header, h2") || target;
            const gap = (header ? header.getBoundingClientRect().height : 0) + 20;
            window.scrollTo({ top: Math.max(0, heading.getBoundingClientRect().top + window.scrollY - gap), behavior: "smooth" });
        });
    });

    // Contact form: sent to the server (saved for the team + emailed to info@); thanks only after it's saved
    const contactForm = document.getElementById("contact-form");
    contactForm?.addEventListener("submit", async (event) => {
        event.preventDefault();
        const ok = document.getElementById("contact-success");
        const err = document.getElementById("contact-error");
        const button = contactForm.querySelector("button[type=submit]");
        const show = (msg) => {
            ok.classList.add("hidden");
            if (err) { err.textContent = msg; err.classList.remove("hidden"); } else { alert(msg); }
        };
        err?.classList.add("hidden");
        const name = document.getElementById("contact-name").value.trim();
        const email = document.getElementById("contact-email").value.trim();
        const phone = document.getElementById("contact-phone");
        syncContactPhone();
        if (!name || !email) { show("Please fill in your name and email."); return; }
        if (!phone?.value || phone.value.length < 11) { show("Please enter a valid phone number."); return; }
        button.disabled = true;
        try {
            const res = await fetch("/contact", {
                method: "POST",
                headers: { "Content-Type": "application/json", Accept: "application/json" },
                body: JSON.stringify({ name, email, phone: phone.value, message: document.getElementById("contact-msg").value }),
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok || !data.ok) { show(data.error || "Your inquiry couldn't be sent. Please try again, or email info@covrenttax.com."); return; }
            contactForm.reset();
            syncContactPhone();
            ok.classList.remove("hidden");
        } catch (e) {
            show("Your inquiry couldn't be sent. Check your connection and try again.");
        } finally {
            button.disabled = false;
        }
    });
});

// Contact form country-code picker (country-picker.js).
let syncContactPhone = () => {};

document.addEventListener("DOMContentLoaded", () => {
    syncContactPhone = initCountryPhonePicker("contact-");
});
