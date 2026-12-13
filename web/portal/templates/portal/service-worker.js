{% autoescape off %}/* Zeitfarm: network-only worker. No Cache Storage, no offline write queue. */
"use strict";
self.addEventListener("install", event => event.waitUntil(self.skipWaiting()));
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", event => {
    const req = event.request;
    if (req.method !== "GET" || req.mode !== "navigate") return;
    const url = new URL(req.url);
    const scope = new URL(self.registration.scope);
    if (url.origin !== scope.origin || !url.pathname.startsWith(scope.pathname)) return;
    const path = url.pathname.slice(scope.pathname.length);
    if (path.startsWith("admin/") || path.startsWith("api/")) return;
    event.respondWith(fetch(req, {cache: "no-store"}).catch(() => {
        // Fixed public text only, not a previous authenticated page.
        const title = "Zeitfarm · Offline";
        return new Response('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light dark"><title>' + title + '</title><style>body{font:1rem system-ui;max-width:28rem;margin:4rem auto;padding:1rem}a{display:inline-block;padding:.8rem;border:1px solid;border-radius:.5rem}</style><h1>' + title + '</h1><p lang="de">Keine Verbindung zum Server. Zeitkonten können nicht angezeigt und Buchungen nicht bestätigt werden.</p><p>No server connection. Time accounts cannot be displayed and bookings cannot be confirmed.</p><a href="{% url 'dashboard' %}">Erneut versuchen / Try again</a></html>', {
            status: 503,
            headers: {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store"}
        });
    }));
});
{% endautoescape %}