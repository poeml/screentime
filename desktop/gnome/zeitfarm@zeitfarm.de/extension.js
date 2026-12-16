// SPDX-License-Identifier: GPL-3.0-or-later
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const messages = {
    de: {
        empty: ['Deine Bildschirmzeit ist für jetzt vorbei.', 'Sobald du neues Zeitguthaben bekommst, kannst du weitermachen.', '0 min'],
        paused: ['Deine Bildschirmzeit macht gerade Pause.', 'Deine Familie kann sie wieder freigeben.', ''],
        downtime: ['Deine tägliche Auszeit hat begonnen.', 'Dein restliches Guthaben bleibt erhalten.', ''],
        pending: ['Dein Zeitguthaben wird aktualisiert.', 'Bitte versuche es gleich noch einmal.', ''],
        unauthorised: ['Dieser Rechner ist gerade nicht freigegeben.', 'Bitte frage deine Eltern.', ''],
        unavailable: ['Zeitfarm kann gerade keine Bildschirmzeit bestätigen.', 'Bitte versuche es später erneut oder frage deine Eltern.', ''],
        eligible: ['Bildschirmzeit ist wieder verfügbar.', 'Entsperre deine Sitzung wie gewohnt. Zeitfarm prüft deine Freigabe.', ''],
    },
    en: {
        empty: ['Your screen time is up for now.', 'You can continue when you receive more time.', '0 min'],
        paused: ['Your screen time is paused.', 'Your family can enable it again.', ''],
        downtime: ['Your daily downtime has started.', 'Your remaining screen time is preserved.', ''],
        pending: ['Your time account is being updated.', 'Please try again in a moment.', ''],
        unauthorised: ['This computer is not currently authorised.', 'Please ask a parent.', ''],
        unavailable: ['Zeitfarm cannot confirm screen time right now.', 'Please try again later or ask a parent.', ''],
        eligible: ['Screen time is available again.', 'Unlock normally. Zeitfarm will check your permission.', ''],
    },
};

export default class Zeitfarm extends Extension {
    enable() {
        this._epoch = (this._epoch ?? 0) + 1;
        this._busy = false;
        this._timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 2, () => {
            this._refresh();
            return GLib.SOURCE_CONTINUE;
        });
        this._refresh();
    }

    async _refresh() {
        if (this._busy)
            return;
        const epoch = this._epoch;
        if (Main.sessionMode.currentMode !== 'unlock-dialog') {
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
            if (Main.sessionMode.currentMode !== 'unlock-dialog' ||
                data.version !== 1 || typeof data.expires !== 'number' ||
                data.expires <= Date.now() / 1000) {
                this._clear();
                return;
            }
            const locale = GLib.get_language_names()[0] ?? 'en';
            const text = messages[locale.startsWith('de') ? 'de' : 'en'][data.state];
            // GNOME 48 internal interface. Never replace or suppress its
            // authentication dialog, clock, switch-user button or shield.
            const clock = Main.screenShield?._dialog?._clock;
            if (!text || !clock || typeof clock.add_child !== 'function') {
                this._clear();
                return;
            }
            if (this._box?.get_parent() !== clock)
                this._clear();
            if (!this._box) {
                this._box = new St.BoxLayout({vertical: true, style_class: 'zeitfarm-lock-card'});
                this._labels = ['zeitfarm-lock-brand', 'zeitfarm-lock-title', 'zeitfarm-lock-body', 'zeitfarm-lock-time']
                    .map(style_class => {
                        const label = new St.Label({style_class});
                        label.clutter_text.line_wrap = true;
                        this._box.add_child(label);
                        return label;
                    });
                clock.add_child(this._box);
            }
            ['Zeitfarm', ...text].forEach((value, i) => {
                this._labels[i].text = value;
                this._labels[i].visible = value !== '';
            });
        } catch (_error) {
            if (epoch === this._epoch)
                this._clear();
        } finally {
            if (epoch === this._epoch)
                this._busy = false;
        }
    }

    _clear() {
        this._box?.destroy();
        this._box = null;
        this._labels = null;
    }

    disable() {
        this._epoch++;
        if (this._timer)
            GLib.source_remove(this._timer);
        this._timer = 0;
        this._clear();
    }
}
