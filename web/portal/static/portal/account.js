/* SPDX-License-Identifier: GPL-3.0-or-later
 * Progressive enhancement: without JS, ordinary POST/redirect still works.
 * One in-flight operation per card. A lost response is retried with exactly
 * the same operation ID and payload, never a new debit or grant.
 */
(() => {
    "use strict";
    const pending = new WeakMap();
    const readings = new WeakMap();
    const drafts = new WeakMap();
    const MAX_MINUTES = 1440;
    const refreshing = new WeakSet();
    const POLL_MS = 10000;
    const STALE_MS = 25000;

    function duration(value) {
        const seconds = Math.max(0, Math.floor(value));
        if (!seconds) return "0 min";
        const hours = Math.floor(seconds / 3600);
        const minutes = Math.floor(seconds / 60) % 60;
        const rest = seconds % 60;
        return [hours ? hours + " h" : "", minutes ? minutes + " min" : "",
                rest ? rest + " s" : ""].filter(Boolean).join(" ");
    }

    function read(card, source = card) {
        const balance = source.querySelector("[data-balance]");
        if (!balance) return;
        const left = Number(balance.dataset.left);
        const available = Number(balance.dataset.available);
        const leases = (balance.dataset.leases || "").split(",").filter(Boolean).map(Number);
        const valid = balance.hasAttribute("data-available") &&
            Number.isFinite(available) && leases.every(ms => Number.isFinite(ms) && ms >= 0);
        if (!Number.isFinite(left)) return;
        readings.set(card, {left, available, leases, valid, at: performance.now(), failedAt: null});
        // A reconciliation may change the balance without changing its
        // structural live key (e.g. another device is still using time).
        const note = card.querySelector("[data-usage-note]");
        const incoming = source.querySelector("[data-usage-note]");
        if (note && incoming && note !== incoming) {
            if (note.textContent !== incoming.textContent) note.textContent = incoming.textContent;
            note.hidden = incoming.hidden;
        }
        const devices = card.querySelector("[data-device-names]");
        const incomingDevices = source.querySelector("[data-device-names]");
        if (devices && incomingDevices && devices !== incomingDevices) {
            devices.replaceChildren(...Array.from(incomingDevices.childNodes, node => node.cloneNode(true)));
        }
        paint(card);
    }

    function paint(card) {
        const reading = readings.get(card);
        const balance = card.querySelector("[data-balance]");
        const status = card.querySelector("[data-live-status]");
        if (!reading || !balance || !status) return;
        const age = Math.max(0, performance.now() - reading.at);
        const elapsed = Math.min(age, STALE_MS, reading.failedAt ?? Infinity);
        const remaining = reading.leases.reduce((sum, ms) => sum + Math.max(0, ms - elapsed), 0);
        // Keep the first snapshot authoritative to the second; only subtract
        // time covered by a known reservation. Do not spend unreserved credit.
        const spent = reading.leases.reduce((sum, ms) => sum + Math.min(ms, elapsed), 0);
        const value = reading.valid
            ? Math.max(0, Math.floor(reading.available + remaining / 1000 + 0.000001))
            : reading.left;
        const current = elapsed < 1 ? reading.left : value;
        const shown = duration(current);
        if (balance.textContent !== shown) balance.textContent = shown;
        const stale = reading.failedAt !== null || age >= STALE_MS;
        status.hidden = false;
        status.textContent = stale ? status.dataset.stale :
            !reading.valid ? status.dataset.wait :
            remaining > 0 ? status.dataset.running :
            spent > 0 ? status.dataset.wait : status.dataset.idle;
        status.classList.toggle("stale", stale);
        const devices = card.querySelector("[data-active-devices]");
        if (devices) {
            let visible = false;
            for (const node of devices.querySelectorAll("[data-active-device]")) {
                const ms = node.dataset.remainingMs;
                node.hidden = stale || (ms !== "" && Number(ms) <= elapsed);
                const separator = node.previousElementSibling;
                if (separator?.hasAttribute("data-device-separator")) separator.hidden = !visible || node.hidden;
                if (!node.hidden) visible = true;
            }
            devices.hidden = !visible;
        }
        paintDraft(card, current, stale);
    }

    function initDraft(card, delta = 0) {
        const form = card.querySelector("[data-batch]");
        if (!form) return;
        drafts.set(card, delta);
        form.querySelector("[data-batch-steps]").hidden = false;
        form.querySelector("[data-batch-input]").hidden = true;
        form.querySelector("[name=minutes]").type = "hidden";
        form.querySelector("[data-discard]").hidden = false;
        paint(card);
    }

    function paintDraft(card, current, stale) {
        const form = card.querySelector("[data-batch]");
        if (!form || !drafts.has(card)) return;
        const delta = drafts.get(card);
        const restricted = card.dataset.openReservations === "1" && card.dataset.liveControls !== "1";
        const changing = card.dataset.adjustmentPending === "1";
        const input = form.querySelector("[name=minutes]");
        input.value = String(delta);
        form.querySelector("[data-batch-preview]").hidden = !delta;
        form.querySelector("[data-batch-actions]").hidden = !delta;
        const preview = form.querySelector("[data-new-balance]");
        const shown = duration(Math.max(0, current + 60 * delta));
        if (preview.textContent !== shown) preview.textContent = shown;
        form.querySelector("[data-new-balance]").classList.toggle("negative", delta < 0);
        const busy = pending.has(card);
        form.querySelector("[data-discard]").disabled = busy;
        const book = form.querySelector("button[value=book]");
        book.disabled = busy || changing || stale || !delta || (restricted && delta < 0);
        book.classList.toggle("booking-ready", !!delta && !book.disabled);
        for (const button of form.querySelectorAll("[data-step]")) {
            const step = Number(button.dataset.step);
            const next = delta + step;
            button.disabled = busy || changing || Math.abs(next) > MAX_MINUTES ||
                (step < 0 && ((restricted && next < 0) || (current <= 0 && next < 0)));
        }
    }

    function failReading(card) {
        const reading = readings.get(card);
        if (reading && reading.failedAt === null) reading.failedAt = Math.max(0, performance.now() - reading.at);
        paint(card);
    }

    function parseCard(card, html) {
        const fragment = document.createElement("template");
        fragment.innerHTML = html;
        const next = fragment.content.firstElementChild;
        if (!next || next.id !== card.id || !next.hasAttribute("data-account")) {
            throw new Error("Invalid account response");
        }
        return next;
    }

    async function refresh(card) {
        if (document.hidden || !card.dataset.refreshUrl || pending.has(card) || refreshing.has(card)) return;
        refreshing.add(card);
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 8000);
        try {
            const response = await fetch(card.dataset.refreshUrl, {
                method: "GET", signal: controller.signal, credentials: "same-origin",
                redirect: "error", cache: "no-store", headers: {"Accept": "application/json"},
            });
            if (response.status === 423) {
                const denied = await response.json();
                window.location.replace(denied.unlock_url);
                return;
            }
            if (!response.ok) throw new Error("Refresh unavailable");
            const data = await response.json();
            if (!data.ok) throw new Error("Refresh unavailable");
            if (!window.ZeitfarmSession.accept(data)) return;
            const next = parseCard(card, data.html);
            // Never replace a pending write or its exact retry payload.
            if (!card.isConnected || pending.has(card)) return;
            if (card.dataset.liveKey === next.dataset.liveKey ||
                    (card.querySelector("details[open]") &&
                     card.dataset.adjustmentPending === next.dataset.adjustmentPending &&
                     card.dataset.blocked === next.dataset.blocked &&
                     card.dataset.unlimited === next.dataset.unlimited &&
                     card.dataset.openReservations === next.dataset.openReservations &&
                     card.dataset.liveControls === next.dataset.liveControls)) {
                card.dataset.openReservations = next.dataset.openReservations || "0";
                card.dataset.liveControls = next.dataset.liveControls || "0";
                read(card, next);
                return;
            }
            // Only structural changes replace the controls (e.g. a lease
            // starts/ends). Preserve feedback, viewport and keyboard focus.
            const active = card.contains(document.activeElement) ? document.activeElement : null;
            const y = window.scrollY, x = window.scrollX;
            const feedback = card.querySelector("[data-feedback]");
            const newFeedback = next.querySelector("[data-feedback]");
            if (feedback && newFeedback) {
                if (card.dataset.adjustmentPending === "1" && next.dataset.adjustmentPending !== "1") {
                    newFeedback.textContent = newFeedback.dataset.completed || "";
                    newFeedback.classList.remove("error");
                } else {
                    newFeedback.textContent = feedback.textContent;
                    newFeedback.classList.toggle("error", feedback.classList.contains("error"));
                }
            }
            const delta = drafts.get(card) || 0;
            card.replaceWith(next);
            read(next);
            initDraft(next, delta);
            if (active && active.matches("button[name=action],button[data-step],button[data-discard]")) {
                const target = Array.from(next.querySelectorAll("button")).find(button =>
                    !button.disabled && !button.closest("[hidden]") &&
                    (active.hasAttribute("data-step") ? button.dataset.step === active.dataset.step :
                     active.hasAttribute("data-discard") ? button.hasAttribute("data-discard") :
                     button.name === active.name && button.value === active.value));
                if (target) target.focus({preventScroll: true});
            }
            window.scrollTo(x, y);
        } catch (error) {
            if (card.isConnected && !pending.has(card)) failReading(card);
        } finally {
            clearTimeout(timeout);
            refreshing.delete(card);
        }
    }

    function refreshVisible() {
        if (document.hidden) return;
        for (const card of document.querySelectorAll("[data-account]")) refresh(card);
    }

    for (const card of document.querySelectorAll("[data-account]")) { read(card); initDraft(card); }
    setInterval(() => {
        if (document.hidden) return;
        for (const card of document.querySelectorAll("[data-account]")) {
            paint(card);
            // Only while a parent operation is pending, check for completion faster.
            if (card.dataset.adjustmentPending === "1") refresh(card);
        }
    }, 1000);
    setInterval(refreshVisible, POLL_MS);
    document.addEventListener("visibilitychange", refreshVisible);
    window.addEventListener("pageshow", refreshVisible);
    window.addEventListener("online", refreshVisible);
    window.addEventListener("offline", () => {
        for (const card of document.querySelectorAll("[data-account]")) failReading(card);
    });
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
            if (response.status === 423) {
                const denied = await response.json();
                pending.delete(card); // Server explicitly rejected before mutation.
                window.location.assign(denied.unlock_url);
                return;
            }
            if (response.status === 403 && response.headers.get("Content-Type")?.includes("application/json")) {
                const denied = await response.json();
                if (window.ZeitfarmSession.rejected(denied)) {
                    pending.delete(card); // CSRF middleware rejected before mutation; never replay.
                    return;
                }
                throw new Error("Unconfirmed request");
            }
            if (!response.ok) throw new Error("Unconfirmed request");
            const data = await response.json();
            const next = parseCard(card, data.html);
            // Preserve the viewport and return keyboard focus to the same
            // control where possible; avoid scrolling a newly focused button.
            const y = window.scrollY, x = window.scrollX;
            const delta = drafts.get(card) || 0;
            card.replaceWith(next);
            read(next);
            initDraft(next, job.action === "book" && data.ok ? 0 : delta);
            if (restoreFocus) {
                const controls = Array.from(next.querySelectorAll("button[name=action]"));
                const target = controls.find(b => b.value === job.action && !b.disabled)
                    || (job.permission ? next.querySelector("[data-permission]:not(:disabled)") : null)
                    || (job.action === "book" ? next.querySelector("[data-step]:not(:disabled)") : null);
                if (target) target.focus({preventScroll: true});
            }
            window.scrollTo(x, y);
            pending.delete(card);
        } catch (error) {
            // Keep the original operation ID and lock other account actions.
            // A retry is explicit; there is no speculative balance update.
            failReading(card);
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
        if (pending.has(card) || submitter.disabled) return;
        if (form.hasAttribute("data-batch") && (!drafts.get(card) || submitter.value !== "book")) return;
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
        const step = event.target.closest("[data-step]");
        const discard = event.target.closest("[data-discard]");
        if (step || discard) {
            const control = step || discard;
            const card = control.closest("[data-account]");
            if (!card || pending.has(card) || control.disabled) return;
            drafts.set(card, discard ? 0 : (drafts.get(card) || 0) + Number(step.dataset.step));
            paint(card);
            return;
        }
        const button = event.target.closest("[data-retry]");
        if (!button) return;
        const card = button.closest("[data-account]");
        const job = pending.get(card);
        if (job) send(card, job);
    });
})();
