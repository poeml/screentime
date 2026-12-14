// SPDX-License-Identifier: GPL-3.0-or-later
// Experimental, local-only UI. Never modify native authentication or gestures.
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import {ExtensionState} from 'resource:///org/gnome/shell/misc/extensionUtils.js';

const NORMAL = 'zeitfarm@zeitfarm.de';
const STRINGS = {
    de: {
        title: 'Zeitfarm – lokaler Test',
        intro: 'Zusätzliche Bildschirmzeit anfragen (Simulation)',
        reason: 'Begründung (freiwillig, max. 200 Zeichen)',
        send: 'Testanfrage absenden', cancel: 'Zurückziehen',
        approve: 'Genehmigung simulieren', deny: 'Ablehnung simulieren',
        pending: 'Testanfrage offen', approved: 'Genehmigung simuliert',
        denied: 'Ablehnung simuliert', reset: 'Neuer Test',
        local: 'Keine Übertragung. Keine echte Freigabe.',
        minutes: n => n + ' min', count: n => n + '/200 Zeichen',
    },
    en: {
        title: 'Zeitfarm – local test',
        intro: 'Request additional screen time (simulation)',
        reason: 'Reason (optional, max. 200 characters)',
        send: 'Submit test request', cancel: 'Withdraw',
        approve: 'Simulate approval', deny: 'Simulate refusal',
        pending: 'Test request pending', approved: 'Approval simulated',
        denied: 'Refusal simulated', reset: 'New test',
        local: 'Nothing is sent. No actual permission granted.',
        minutes: n => n + ' min', count: n => n + '/200 characters',
    },
};

export default class ZeitfarmExperiment extends Extension {
    enable() {
        this._text = STRINGS[(GLib.get_language_names()[0] ?? 'en').startsWith('de') ? 'de' : 'en'];
        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 250, () => {
            this._refresh();
            return GLib.SOURCE_CONTINUE;
        });
        this._modeSignal = Main.sessionMode.connect('updated', () => this._refresh());
        this._refresh();
    }

    _clockPage(dialog) {
        // GNOME 48 internals. Fail closed if the expected structure changes.
        return Main.sessionMode.currentMode === 'unlock-dialog' &&
            dialog && dialog._clock && dialog._promptBox &&
            dialog._activePage === dialog._clock &&
            dialog._clock.visible && !dialog._promptBox.visible &&
            typeof dialog._clock.add_child === 'function';
    }

    _refresh() {
        try {
            const dialog = Main.screenShield?._dialog;
            // Do not display both extensions simultaneously.
            if (Main.extensionManager.lookup(NORMAL)?.state === ExtensionState.ACTIVE ||
                !this._clockPage(dialog)) {
                this._clear();
                return;
            }
            if (this._dialog === dialog && this._box?.get_parent() === dialog._clock)
                return;
            this._clear();
            this._dialog = dialog;
            this._clock = dialog._clock;
            this._prompt = dialog._promptBox;
            this._box = new St.BoxLayout({
                orientation: Clutter.Orientation.VERTICAL,
                style_class: 'zeitfarm-experiment-card',
            });
            this._box.connect('destroy', () => {
                this._box = null;
                this._entry = null;
                this._form = null;
                this._result = null;
                this._buttons = null;
            });
            // Clear immediately when GNOME begins showing authentication.
            this._promptSignal = this._prompt.connect('notify::visible', () => {
                if (this._prompt?.visible)
                    this._clear();
            });
            this._clockSignal = this._clock.connect('notify::visible', () => {
                if (!this._clock?.visible)
                    this._clear();
            });
            this._dialogSignal = dialog.connect('destroy', () => {
                // Children may already be destroyed. Do not retain references.
                this._clear(true);
            });
            this._build();
            this._clock.add_child(this._box);
        } catch (_error) {
            // Do not log entered text, password events, or stack traces
            // containing input. Disable this UI for the rest of the session.
            this._clear();
            this._stop();
            console.warn('Zeitfarm experimental UI stopped; native lock screen unchanged');
        }
    }

    _label(parent, text, style = '') {
        const label = new St.Label({text, style_class: style});
        label.clutter_text.line_wrap = true;
        parent.add_child(label);
        return label;
    }

    _button(parent, text, callback) {
        const button = new St.Button({
            label: text, style_class: 'button zeitfarm-experiment-button',
            reactive: true, can_focus: true,
            x_expand: true,
        });
        button.connect('clicked', () => {
            if (this._clockPage(this._dialog) && this._box)
                callback();
        });
        parent.add_child(button);
        return button;
    }

    _build() {
        const t = this._text;
        this._label(this._box, t.title, 'zeitfarm-experiment-title');
        this._label(this._box, t.local, 'zeitfarm-experiment-note');
        this._form = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL,
            style_class: 'zeitfarm-experiment-form'});
        this._box.add_child(this._form);
        this._label(this._form, t.intro);
        const row = new St.BoxLayout({style_class: 'zeitfarm-experiment-row'});
        this._form.add_child(row);
        this._minutes = 15;
        this._buttons = [5, 15, 30].map(n => {
            const button = this._button(row, t.minutes(n), () => this._select(n));
            button.set_accessible_name(t.minutes(n));
            return [n, button];
        });
        this._select(15);
        this._label(this._form, t.reason);
        this._entry = new St.Entry({hint_text: t.reason, can_focus: true,
            reactive: true, style_class: 'zeitfarm-experiment-entry'});
        this._entry.set_accessible_name(t.reason);
        const input = this._entry.clutter_text;
        input.set_max_length(200);
        input.set_single_line_mode(true);
        this._form.add_child(this._entry);
        const count = this._label(this._form, t.count(0), 'zeitfarm-experiment-note');
        input.connect('text-changed', () => {
            count.text = t.count(Array.from(input.get_text()).length);
        });
        // Intentionally no global key handlers, grabs, focus forcing,
        // event filters, authentication hooks or custom Enter/Escape handlers.
        this._button(this._form, t.send, () => {
            const n = this._minutes;
            // Discard the text immediately. Do not retain a submitted reason.
            this._entry.set_text('');
            this._form.hide();
            this._showResult(t.pending + ' · ' + t.minutes(n), true);
        });
        this._result = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL,
            style_class: 'zeitfarm-experiment-form', visible: false});
        this._box.add_child(this._result);
    }

    _select(minutes) {
        this._minutes = minutes;
        for (const [n, button] of this._buttons) {
            if (n === minutes)
                button.add_style_pseudo_class('checked');
            else
                button.remove_style_pseudo_class('checked');
        }
    }

    _showResult(text, pending = false) {
        if (!this._result)
            return;
        const t = this._text;
        this._result.destroy_all_children();
        this._result.show();
        this._label(this._result, text);
        if (pending) {
            this._button(this._result, t.approve, () => this._showResult(t.approved));
            this._button(this._result, t.deny, () => this._showResult(t.denied));
        }
        this._button(this._result, pending ? t.cancel : t.reset, () => {
            this._result.destroy_all_children();
            this._result.hide();
            this._select(15);
            this._form.show();
        });
    }

    _clear(destroying = false) {
        const box = this._box;
        const connections = [[this._prompt, this._promptSignal],
            [this._clock, this._clockSignal], [this._dialog, this._dialogSignal]];
        this._prompt = this._clock = this._dialog = null;
        this._promptSignal = this._clockSignal = this._dialogSignal = 0;
        for (const [obj, id] of connections) {
            if (obj && id) {
                try { obj.disconnect(id); } catch (_) { /* already destroyed */ }
            }
        }
        if (box && !destroying)
            box.destroy();
        this._box = this._entry = this._form = this._result = this._buttons = null;
    }

    _stop() {
        if (this._timer)
            GLib.source_remove(this._timer);
        this._timer = 0;
        if (this._modeSignal)
            Main.sessionMode.disconnect(this._modeSignal);
        this._modeSignal = 0;
    }

    disable() {
        this._stop();
        this._clear();
    }
}
