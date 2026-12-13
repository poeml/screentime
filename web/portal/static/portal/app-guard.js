/* UX only: authoritative gate is AppGuardMiddleware. */
(() => {
    "use strict";
    const body = document.body;
    if (!body.hasAttribute("data-app-guard")) return;
    const root = document.documentElement;
    const form = document.querySelector("[data-app-lock]");
    const token = form?.elements.csrfmiddlewaretoken.value;
    let timer, checking = false, hidden = document.hidden;
    function cover() { root.classList.add("guard-covered"); }
    function reveal() { root.classList.remove("guard-covered"); }
    function go() {
        cover();
        const url = new URL(body.dataset.guardUnlock, location.href);
        url.searchParams.set("next", location.pathname + location.search);
        location.replace(url.href);
    }
    function lock() {
        if (!form || !token) return Promise.resolve();
        return fetch(form.getAttribute("action"), {
            method: "POST", credentials: "same-origin", keepalive: true, cache: "no-store",
            headers: {"X-CSRFToken": token, "Accept": "application/json"}
        });
    }
    async function check(conceal = false) {
        if (document.hidden || checking) return;
        if (conceal) cover();
        checking = true;
        clearTimeout(timer);
        try {
            const response = await fetch(body.dataset.guardStatus, {
                cache: "no-store", credentials: "same-origin", redirect: "error",
                headers: {"Accept": "application/json"}
            });
            if (!response.ok) throw new Error();
            const status = await response.json();
            if (status.locked) { go(); return; }
            if (!document.hidden) reveal();
            timer = setTimeout(() => check(true), Math.max(100, Math.min(15000, status.remaining * 1000 + 50)));
        } catch (_) {
            // Fail closed visually. Do not silently restore stale protected data.
            cover();
            timer = setTimeout(() => check(true), 3000);
        } finally { checking = false; }
    }
    document.addEventListener("visibilitychange", () => {
        if (document.hidden) {
            hidden = true;
            cover();
            clearTimeout(timer);
            if (body.dataset.appGuard === "0") lock().catch(() => {});
        } else if (hidden) {
            hidden = false;
            if (body.dataset.appGuard === "0") {
                cover();
                lock().then(response => { if (!response?.ok) throw new Error(); go(); })
                    .catch(() => go());
            } else check(true);
        }
    });
    window.addEventListener("pageshow", () => check(true));
    window.addEventListener("online", () => check(true));
    check(true);
})();
