/* Progressive enhancement only. No account data or credentials in storage. */
(() => {
    "use strict";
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
