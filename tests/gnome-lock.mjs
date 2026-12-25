// SPDX-License-Identifier: GPL-3.0-or-later
// node tests/gnome-lock.mjs — exercise the actual extension with GNOME stand-ins.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';

class Actor {
    children = [];
    clutter_text = {};
    add_child(child) { this.insert_child_at_index(child, -1); }
    insert_child_at_index(child, i) {
        this.children.splice(i < 0 ? this.children.length : i, 0, child);
        child.parent = this;
    }
    connect(signal, fn) { this[signal + 'Handler'] = fn; }
    destroy() {
        for (const child of [...this.children])
            child.destroy();
        if (this.parent)
            this.parent.children.splice(this.parent.children.indexOf(this), 1);
        this.destroyHandler?.();
    }
}

let now = 1000, wakes = 0, state, changed;
const dialog = {
    _clock: new Actor(),
    _promptBox: new Actor(),
    emit(signal) { assert.equal(signal, 'wake-up-screen'); wakes++; },
};
const password = new Actor();
dialog._promptBox.add_child(password);
const Main = {
    sessionMode: {
        currentMode: 'unlock-dialog',
        connect(_, callback) { changed = callback; return 42; },
        disconnect(id) { assert.equal(id, 42); },
    },
    screenShield: {active: true, locked: true, _dialog: dialog,
        _shortLightbox: {visible: true}, _becameActiveId: 1},
};
const modulePath = new URL('../desktop/gnome/zeitfarm@zeitfarm.de/extension.js', import.meta.url);
const code = readFileSync(modulePath, 'utf8').replace(/^import .*$/gm, '')
    .replace('export default class', 'class');
const extension = runInNewContext(code + '\nnew Zeitfarm()', {
    Main, Extension: class {}, TextDecoder,
    GLib: {timeout_add_seconds: () => 1, source_remove() {}, get_language_names: () => ['de']},
    Clutter: {Orientation: {}, ActorAlign: {}}, St: {BoxLayout: Actor, Label: Actor},
    Pango: {EllipsizeMode: {}, Alignment: {}}, Date: {now: () => now * 1000},
    Gio: {
        Credentials: class { get_unix_user() { return 1001; } },
        File: {new_for_path: path => ({
            load_contents_async(_, cb) { cb(this); },
            load_contents_finish() {
                assert.equal(path, '/run/zeitfarm-display/1001.json');
                return [true, new TextEncoder().encode(JSON.stringify(state))];
            },
        })},
    },
});
const flush = () => new Promise(resolve => setImmediate(resolve));
const labels = parent => parent.children[0].children.filter(x => x.visible).map(x => x.text).join(' ');
state = {version: 1, state: 'paused', expires: 1020, lock_time: 1000};
extension.enable();
await flush();
assert.equal(wakes, 1);
for (const parent of [dialog._clock, dialog._promptBox]) {
    assert.match(labels(parent), /Pause/);
    assert.match(labels(parent), /10 s/);
}
assert.equal(dialog._promptBox.children[1], password);
now += 4;
await extension._refresh();
assert.equal(wakes, 1);
assert.match(labels(dialog._promptBox), /6 s/);
now += 6;
await extension._refresh();
assert.match(labels(dialog._clock), /Pause/);
assert.doesNotMatch(labels(dialog._clock), /Details/);
dialog._clock.destroy();
dialog._clock = new Actor();
await extension._refresh();
assert.match(labels(dialog._clock), /Pause/);
assert.equal(wakes, 1);
state.lock_time = now;
state.state = 'unavailable';
await extension._refresh();
assert.equal(wakes, 2);
assert.match(labels(dialog._promptBox), /nicht prüfen/);
state.state = 'eligible';
await extension._refresh();
assert.doesNotMatch(labels(dialog._promptBox), /Details|gesperrt/);
assert.match(labels(dialog._clock), /verfügbar/);
assert.equal(wakes, 2);
now = state.expires;
await extension._refresh();
assert.equal(dialog._clock.children.length, 0);
assert.deepEqual(dialog._promptBox.children, [password]);
state = {version: 1, state: 'downtime', expires: 1040};
await extension._refresh();
assert.match(labels(dialog._promptBox), /Auszeit/);
assert.equal(wakes, 2);
Main.sessionMode.currentMode = 'user';
changed();
await flush();
assert.deepEqual(dialog._promptBox.children, [password]);
Main.sessionMode.currentMode = 'unlock-dialog';
changed();
extension.disable();
await flush();
assert.equal(dialog._clock.children.length, 0);
console.log('GNOME lock and password views, countdown, wake, credit, expiry and cleanup passed');
