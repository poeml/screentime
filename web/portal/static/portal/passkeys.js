/* WebAuthn browser interface. Nothing is stored in localStorage. */
(() => {
    "use strict";
    if (!window.isSecureContext || !window.PublicKeyCredential || !navigator.credentials) return;
    const forms = document.querySelectorAll("form[data-passkey]");
    if (!forms.length) return;
    const from64 = value => Uint8Array.from(atob(value.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(value.length / 4) * 4, "=")), c => c.charCodeAt(0));
    const to64 = value => btoa(Array.from(new Uint8Array(value), c => String.fromCharCode(c)).join("")).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    function convert(options) {
        const key = options.publicKey;
        key.challenge = from64(key.challenge);
        if (key.user) key.user.id = from64(key.user.id);
        for (const list of [key.excludeCredentials, key.allowCredentials]) {
            if (list) for (const item of list) item.id = from64(item.id);
        }
        return options;
    }
    function serialize(credential) {
        const response = credential.response;
        const output = {clientDataJSON: to64(response.clientDataJSON)};
        if (response.attestationObject) output.attestationObject = to64(response.attestationObject);
        if (response.authenticatorData) {
            output.authenticatorData = to64(response.authenticatorData);
            output.signature = to64(response.signature);
            output.userHandle = response.userHandle === null ? null : to64(response.userHandle);
        }
        return {id: credential.id, rawId: to64(credential.rawId), type: credential.type, response: output};
    }
    async function post(url, token, body) {
        const response = await fetch(url, {method: "POST", credentials: "same-origin", cache: "no-store",
            redirect: "error", headers: {"Content-Type": "application/json", "X-CSRFToken": token},
            body: JSON.stringify(body)});
        const result = await response.json();
        if (!response.ok) {
            window.ZeitfarmSession?.rejected(result);
            throw new Error(result.error || "");
        }
        return result;
    }
    for (const element of document.querySelectorAll("[data-passkey-unavailable]")) element.hidden = true;
    for (const form of forms) {
        form.hidden = false;
        form.addEventListener("submit", async event => {
            event.preventDefault();
            const button = form.querySelector("button");
            const status = form.querySelector("[data-passkey-status]");
            if (button.disabled) return;
            button.disabled = true;
            status.textContent = "";
            const token = form.elements.csrfmiddlewaretoken.value;
            const registration = form.dataset.passkey === "register";
            const unlocking = form.dataset.passkey === "unlock";
            try {
                const data = registration ? {password: form.elements.password.value} : unlocking ? {child: form.elements.child.value} : {};
                const started = await post(form.dataset.start, token, data);
                if (registration) form.elements.password.value = "";
                const options = convert(started.options);
                const credential = registration ? await navigator.credentials.create(options) : await navigator.credentials.get(options);
                if (!credential) throw new Error("");
                const finish = {challenge_id: started.challenge_id, credential: serialize(credential)};
                if (registration) finish.name = form.elements.name.value;
                else {
                    finish.next = form.elements.next.value;
                    if (!unlocking) finish.remember = document.querySelector('input[name="remember"]')?.checked === true;
                }
                const result = await post(form.dataset.finish, token, finish);
                if (!result.ok || !result.redirect) throw new Error("");
                window.location.assign(result.redirect);
            } catch (_) {
                status.textContent = document.documentElement.lang === "de"
                    ? "Passkey-Vorgang nicht abgeschlossen. Erneut versuchen oder Passwort verwenden."
                    : "Passkey operation not completed. Try again or use your password.";
                if (registration) form.elements.password.value = "";
            } finally { button.disabled = false; }
        });
    }
})();
