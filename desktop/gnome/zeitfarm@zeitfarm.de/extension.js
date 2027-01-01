// SPDX-License-Identifier: GPL-3.0-or-later
import Clutter from 'gi://Clutter';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';
import Pango from 'gi://Pango';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const messages = {
    de: {
        empty: ['Deine Bildschirmzeit ist für jetzt vorbei.', 'Sobald du neues Zeitguthaben bekommst, kannst du weitermachen.', '0 min'],
        time_up: ['Die Zeit an diesem Rechner ist vorbei.', 'Frag deine Eltern, wenn du mehr Zeit brauchst.', ''],
        no_grant: ['An diesem Rechner ist gerade keine Zeit frei.', 'Versuche es gleich noch einmal oder frag deine Eltern.', ''],
        paused: ['Deine Bildschirmzeit macht gerade Pause.', 'Deine Familie kann sie wieder freigeben.', ''],
        downtime: ['Deine tägliche Auszeit hat begonnen.', 'Dein restliches Guthaben bleibt erhalten.', ''],
        pending: ['Dein Zeitguthaben wird aktualisiert.', 'Bitte versuche es gleich noch einmal.', ''],
        unauthorised: ['Dieser Rechner ist gerade nicht freigegeben.', 'Bitte frage deine Eltern.', ''],
        unavailable: ['Zeitfarm kann deine Zeit gerade nicht prüfen.', 'Wir versuchen es weiter. Warte kurz, bevor du dich erneut anmeldest.', ''],
        eligible: ['Bildschirmzeit ist wieder verfügbar.', 'Entsperre deine Sitzung wie gewohnt. Zeitfarm prüft deine Freigabe.', ''],
    },
    en: {
        empty: ['Your screen time is up for now.', 'You can continue when you receive more time.', '0 min'],
        time_up: ['Time on this computer is up.', 'Ask a parent if you need more time.', ''],
        no_grant: ['No time is available on this computer right now.', 'Try again shortly or ask a parent.', ''],
        paused: ['Your screen time is paused.', 'Your family can enable it again.', ''],
        downtime: ['Your daily downtime has started.', 'Your remaining screen time is preserved.', ''],
        pending: ['Your time account is being updated.', 'Please try again in a moment.', ''],
        unauthorised: ['This computer is not currently authorised.', 'Please ask a parent.', ''],
        unavailable: ['Zeitfarm cannot check your time right now.', 'We’ll keep trying. Wait a moment before signing in again.', ''],
        eligible: ['Screen time is available again.', 'Unlock normally. Zeitfarm will check your permission.', ''],
    },
};

export default class Zeitfarm extends Extension {
    enable() {
        this._epoch = (this._epoch ?? 0) + 1;
        this._busy = false;
        this._cards = new Map();
        this._detailUntil = 0;
        this._modeChanged = Main.sessionMode.connect('updated', () => {
            this._clear();
            this._refresh();
        });
        this._timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 1, () => {
            this._refresh();
            return GLib.SOURCE_CONTINUE;
        });
        this._refresh();
    }

    async _refresh() {
        if (this._busy)
            return;
        const epoch = this._epoch;
        if (!['user', 'unlock-dialog'].includes(Main.sessionMode.currentMode)) {
            this._clear();
            return;
        }
        this._busy = true;
        try {
            // Resolve our numeric UID via the current process, not a mutable
            // environment variable. Only the root daemon writes this file.
            const credentials = new Gio.Credentials();
            const file = Gio.File.new_for_path('/run/zeitfarm-display/' + credentials.get_unix_user() + '.json');
            const data = await new Promise((resolve, reject) => {
                file.load_contents_async(null, (obj, result) => {
                    try {
                        const [, bytes] = obj.load_contents_finish(result);
                        resolve(JSON.parse(new TextDecoder().decode(bytes)));
                    } catch (error) {
                        reject(error);
                    }
                });
            });
            if (epoch !== this._epoch)
                return;
            if (
                !['user', 'unlock-dialog'].includes(Main.sessionMode.currentMode) ||
                data.version !== 1 || !Number.isFinite(data.expires) ||
                data.expires <= Date.now() / 1000) {
                this._clear();
                return;
            }
            const locale = GLib.get_language_names()[0] ?? 'en';
            if (Main.sessionMode.currentMode === 'user') {
                this._panel(data, locale.startsWith('de'));
                return;
            }
            this._lockScreen(data, locale.startsWith('de'));
        } catch (_error) {
            if (epoch === this._epoch)
                this._clear();
        } finally {
            if (epoch === this._epoch)
                this._busy = false;
        }
    }

    _lockScreen(data, de) {
        this._removePanel();
        const text = messages[de ? 'de' : 'en'][data.state];
        const shield = Main.screenShield;
        const dialog = shield?._dialog;
        if (!Array.isArray(text) || !dialog) {
            this._clear();
            return;
        }

        // LockSession may immediately fade to black. Ask GNOME to show the
        // locked screen once per new denial, as a lock notification would.
        // Never wake for an ordinary lock, an idle refresh or a credit hint.
        const now = Date.now() / 1000;
        const allowed = data.state === 'eligible';
        if (allowed)
            this._detailUntil = 0;
        if (!allowed && shield.locked && shield.active && Number.isFinite(data.lock_time) &&
            data.lock_time !== this._shown && now >= data.lock_time && now - data.lock_time < 10) {
            this._shown = data.lock_time;
            this._detailUntil = now + 10;
            if (shield._shortLightbox?.visible && shield._becameActiveId)
                dialog.emit('wake-up-screen');
        }
        const left = Math.max(0, Math.ceil(this._detailUntil - now));
        const expanded = left > 0 && left <= 10;
        const status = de ? 'Bildschirm gesperrt' : 'Screen locked';
        const brand = allowed ? 'Zeitfarm' : ['Zeitfarm', status, text[2]].filter(Boolean).join('  ·  ');
        const footer = expanded
            ? (de ? 'Details schließen in ' : 'Details close in ') + left + ' s'
            : '';

        // GNOME 48 crossfades between two distinct containers. Attach only
        // non-interactive labels. Leave the password prompt and focus alone.
        this._card('clock', dialog._clock, [brand, text[0], expanded || allowed ? text[1] : '', footer]);
        this._card('prompt', dialog._promptBox, [brand, text[0], expanded ? text[1] : '', footer]);
    }

    _card(name, parent, lines) {
        let card = this._cards.get(name);
        if (card && card.parent !== parent) {
            card.box.destroy();
            card = null;
        }
        if (!parent?.insert_child_at_index)
            return;
        if (!card) {
            const box = new St.BoxLayout({
                orientation: Clutter.Orientation.VERTICAL,
                x_align: Clutter.ActorAlign.CENTER,
                style_class: 'zeitfarm-lock-card',
            });
            const labels = ['brand', 'title', 'body', 'footer'].map(part => {
                const label = new St.Label({
                    style_class: 'zeitfarm-lock-' + part,
                    x_align: Clutter.ActorAlign.CENTER,
                });
                label.clutter_text.line_wrap = true;
                label.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;
                label.clutter_text.line_alignment = Pango.Alignment.CENTER;
                box.add_child(label);
                return label;
            });
            card = {box, labels, parent};
            this._cards.set(name, card);
            // GNOME can destroy the dialog between two asynchronous reads.
            box.connect('destroy', () => this._cards.delete(name));
            parent.insert_child_at_index(box, name === 'prompt' ? 0 : -1);
        }
        lines.forEach((value, i) => {
            card.labels[i].text = value;
            card.labels[i].visible = value !== '';
        });
    }

    _panel(data, de) {
        if (data.state !== 'active' || !Number.isFinite(data.until)) {
            this._clear();
            return;
        }
        if (this._cards.size)
            this._clear();
        if (!this._button) {
            this._button = new PanelMenu.Button(0.5, 'Zeitfarm');
            this._time = new St.Label({y_align: Clutter.ActorAlign.CENTER});
            this._button.add_child(this._time);
            this._detail = new PopupMenu.PopupMenuItem('', {reactive: false});
            this._pause = new PopupMenu.PopupMenuItem('', {reactive: false});
            this._button.menu.addMenuItem(this._detail);
            this._button.menu.addMenuItem(this._pause);
            Main.panel.addToStatusArea(this.uuid, this._button);
        }
        const now = Date.now() / 1000;
        const pause = Number.isFinite(data.pause_at);
        const limit = data.unlimited ? Infinity : data.until;
        const seconds = Math.max(0, Math.ceil((pause ? Math.min(limit, data.pause_at) : limit) - now));
        const duration = s => s === Infinity ? '∞' : s < 300
            ? Math.floor(s / 60) + 'm ' + String(s % 60).padStart(2, '0') + 's'
            : s < 3600 ? Math.ceil(s / 60) + 'm'
            : Math.floor(Math.ceil(s / 60) / 60) + 'h ' + Math.ceil(s / 60) % 60 + 'm';
        this._time.text = (data.manual_pause ? 'Ⅱ ' : '◷ ') + duration(seconds);
        this._detail.label.text = (de ? 'Zeitguthaben  ' : 'Screen time  ') +
            duration(Math.max(0, Math.ceil(limit - now)));
        this._pause.visible = pause;
        if (pause)
            this._pause.label.text = (data.manual_pause ? 'Pause ' : (de ? 'Auszeit ab ' : 'Downtime from ')) +
                GLib.DateTime.new_from_unix_local(Math.round(data.pause_at)).format('%H:%M');
    }

    _removePanel() {
        this._button?.destroy();
        this._button = this._time = this._detail = this._pause = null;
    }

    _clear() {
        this._removePanel();
        for (const {box} of this._cards.values())
            box.destroy();
        this._cards.clear();
        this._detailUntil = 0;
    }

    disable() {
        this._epoch++;
        Main.sessionMode.disconnect(this._modeChanged);
        if (this._timer)
            GLib.source_remove(this._timer);
        this._timer = 0;
        this._clear();
    }
}
