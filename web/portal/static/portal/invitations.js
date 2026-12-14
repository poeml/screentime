/* Only local link handling. Never send the fragment in a URL. */
(() => {
    "use strict";
    const preview = document.querySelector("[data-invite-preview]");
    if (preview && /^#[A-Za-z0-9_-]{43}$/.test(location.hash)) {
        preview.elements.token.value = location.hash.slice(1);
        history.replaceState(null, "", location.pathname + location.search);
        preview.hidden = false;
    }
    const link = document.querySelector("[data-invite-link]");
    if (!link) return;
    const copy = document.querySelector("[data-invite-copy]");
    const share = document.querySelector("[data-invite-share]");
    const status = document.querySelector("[data-invite-status]");
    const de = document.documentElement.lang === "de";
    if (navigator.clipboard?.writeText) {
        copy.hidden = false;
        copy.addEventListener("click", async () => {
            try {
                await navigator.clipboard.writeText(link.value);
                status.textContent = de ? "Link kopiert." : "Link copied.";
            } catch (_) {
                link.select();
                status.textContent = de ? "Bitte den Link manuell kopieren." : "Please copy the link manually.";
            }
        });
    }
    if (navigator.share) {
        share.hidden = false;
        share.addEventListener("click", async () => {
            try { await navigator.share({text: link.value}); } catch (_) {}
        });
    }
})();
