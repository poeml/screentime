/* Progressive enhancement only. No account data or credentials in storage. */
(() => {
    "use strict";
    const body = document.body;
    let checking = false, navigating = false;
    const session = {
        accept(data) {
            if (navigating) return false;
            if (typeof data.session_marker !== "string" || typeof data.csrf_token !== "string") return false;
            if (data.session_marker !== body.dataset.sessionMarker) {
                // A different authenticated session must never inherit an old form.
                navigating = true;
                location.replace(body.dataset.dashboardUrl);
                return false;
            }
            for (const input of document.querySelectorAll('input[name="csrfmiddlewaretoken"]')) {
                input.value = data.csrf_token;
                input.defaultValue = data.csrf_token;
            }
            return true;
        },
        rejected(data) {
            if (data?.error !== "csrf_failed" || typeof data.recovery_url !== "string") return false;
            const url = new URL(data.recovery_url, location.href);
            if (url.origin !== location.origin) return false;
            navigating = true;
            location.assign(url.href);
            return true;
        }
    };
    window.ZeitfarmSession = session;
    async function refreshSession() {
        if (checking || navigating || document.hidden || !body.dataset.csrfStatus) return;
        checking = true;
        try {
            const response = await fetch(body.dataset.csrfStatus, {credentials: "same-origin",
                cache: "no-store", redirect: "error", headers: {"Accept": "application/json"}});
            if (response.ok) session.accept(await response.json());
        } catch (_) { /* A rejected POST has its own recovery page. */ }
        finally { checking = false; }
    }
    window.addEventListener("pageshow", refreshSession);
    document.addEventListener("visibilitychange", refreshSession);
    window.addEventListener("online", refreshSession);
    const offline = document.querySelector("[data-offline]");
    const standalone = window.matchMedia("(display-mode: standalone)");
    const installed = () => standalone.matches || navigator.standalone === true;
    const buttons = Array.from(document.querySelectorAll("[data-install]"));
    let prompt = null;
    function connection() {
        if (offline) offline.hidden = navigator.onLine !== false;
    }
    function updateInstall() {
        for (const element of document.querySelectorAll("[data-installed]")) element.hidden = !installed();
        for (const element of document.querySelectorAll("[data-browser-only]")) element.hidden = installed();
        for (const button of buttons) button.hidden = installed() || !prompt;
    }
    window.addEventListener("online", connection);
    window.addEventListener("offline", connection);
    window.addEventListener("pageshow", connection);
    window.addEventListener("beforeinstallprompt", event => {
        if (!buttons.length) return;
        event.preventDefault();
        prompt = event;
        updateInstall();
    });
    for (const button of buttons) button.addEventListener("click", async () => {
        if (!prompt) return;
        const current = prompt;
        prompt = null;
        updateInstall();
        try { await current.prompt(); } catch (_) { /* manual instructions remain */ }
    });
    window.addEventListener("appinstalled", () => { prompt = null; updateInstall(); });
    if (standalone.addEventListener) standalone.addEventListener("change", updateInstall);
    connection();
    updateInstall();
    if (window.isSecureContext && "serviceWorker" in navigator) {
        const url = document.body.dataset.workerUrl;
        if (url) navigator.serviceWorker.register(url).catch(() => {
            // Normal online portal operation never depends on the worker.
        });
    }
})();
