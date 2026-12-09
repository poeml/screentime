/* SPDX-License-Identifier: GPL-3.0-or-later
 * Progressive enhancement: without JS, ordinary POST/redirect still works.
 * One in-flight operation per card. A lost response is retried with exactly
 * the same operation ID and payload, never a new debit or grant.
 */
(() => {
    "use strict";
    const pending = new WeakMap();
    function busy(card, value) {
        card.setAttribute("aria-busy", String(value));
        for (const button of card.querySelectorAll("form[data-adjust] button")) {
            if (value) button.disabled = true;
        }
    }

    async function send(card, job) {
        if (job.running) return;
        job.running = true;
        const restoreFocus = card.contains(document.activeElement);
        busy(card, true);
        const retry = card.querySelector("[data-retry-area]");
        retry.hidden = true;
        const feedback = card.querySelector("[data-feedback]");
        feedback.textContent = feedback.dataset.saving;
        feedback.classList.remove("error");
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 15000);
        try {
            const response = await fetch(job.url, {
                method: "POST",
                signal: controller.signal,
                credentials: "same-origin",
                redirect: "error",
                headers: {"X-Zeitfarm-Fragment": "1", "Accept": "application/json"},
                body: job.body,
                cache: "no-store",
            });
            if (!response.ok) throw new Error("Unconfirmed request");
            const data = await response.json();
            const fragment = document.createElement("template");
            fragment.innerHTML = data.html;
            const next = fragment.content.firstElementChild;
            if (!next || next.id !== card.id || !next.hasAttribute("data-account")) {
                throw new Error("Invalid account response");
            }
            // Preserve the viewport and return keyboard focus to the same
            // control where possible; avoid scrolling a newly focused button.
            const y = window.scrollY, x = window.scrollX;
            card.replaceWith(next);
            if (restoreFocus) {
                const controls = Array.from(next.querySelectorAll("button[name=action]"));
                const target = controls.find(b => b.value === job.action && !b.disabled)
                    || (job.permission ? next.querySelector("[data-permission]:not(:disabled)") : null);
                if (target) target.focus({preventScroll: true});
            }
            window.scrollTo(x, y);
            pending.delete(card);
        } catch (error) {
            // Keep the original operation ID and lock other account actions.
            // A retry is explicit; there is no speculative balance update.
            feedback.textContent = "";
            retry.hidden = false;
            card.setAttribute("aria-busy", "false");
            retry.querySelector("button").focus({preventScroll: true});
        } finally {
            clearTimeout(timeout);
            job.running = false;
        }
    }

    document.addEventListener("submit", event => {
        const form = event.target;
        if (!form.matches("form[data-adjust]")) return;
        const card = form.closest("[data-account]");
        const submitter = event.submitter;
        if (!card || !submitter || submitter.name !== "action") return;
        event.preventDefault();
        if (pending.has(card)) return;
        const body = new FormData(form);
        body.set("action", submitter.value);
        // Named controls called "action" shadow HTMLFormElement.action.
        // Read the attribute, not the DOM's named-property getter.
        const job = {url: new URL(form.getAttribute("action"), document.baseURI).href, body, action: submitter.value,
                     permission: submitter.hasAttribute("data-permission"), running: false};
        pending.set(card, job);
        send(card, job);
    });

    document.addEventListener("click", event => {
        const button = event.target.closest("[data-retry]");
        if (!button) return;
        const card = button.closest("[data-account]");
        const job = pending.get(card);
        if (job) send(card, job);
    });
})();
