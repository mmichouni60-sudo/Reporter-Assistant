// Exercise the actual history panel with simulated HTTP and DOM.
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {createHistoryPanel} from '../../app/ui/js/history.js';

class Element {
    constructor() { this.children = []; this.listeners = {}; }
    addEventListener(name, fn) { this.listeners[name] = fn; }
    async fire(name) { await this.listeners[name]?.({preventDefault() {}}); }
    append(...children) { children.forEach(child => {child.parent = this; this.children.push(child);}); }
    replaceChildren(...children) { this.children = []; this.append(...children); }
    remove() { this.parent.children = this.parent.children.filter(child => child !== this); }
    get childElementCount() { return this.children.length; }
}
const row = {id: 7, question: 'فروش سال ۱۴۰۵', title: 'فروش خالص', created_at: '2026-12-17T16:00:00+00:00', row_count: 1};
function panel(responses) {
    const els = Object.fromEntries(['saved-reports', 'saved-status', 'saved-load', 'saved-more', 'saved-view'].map(id => [id, new Element()]));
    let key = 'test-key', confirmed = true;
    const calls = [], opened = [];
    globalThis.document = {getElementById: id => els[id], createElement: () => new Element()};
    globalThis.window = {confirm: () => confirmed};
    globalThis.fetch = async (url, options) => {
        calls.push({url, method: options.method, key: options.headers['x-api-key'], body: options.body ? JSON.parse(options.body) : null});
        const next = responses.shift();
        assert.ok(next, 'response expected');
        return typeof next === 'function' ? next() : {ok: true, json: async () => next};
    };
    const history = createHistoryPanel(() => key, snapshot => opened.push(snapshot));
    return {els, calls, opened, history, setKey: k => key = k, setConfirmed: v => confirmed = v};
}

test('load, next page, reopen stored snapshot and confirmed deletion', async () => {
    const snapshot = {...row, report: {status: 'ok', rows: [{Net_Sales_IRR: '123'}]}};
    const {els, calls, opened, setConfirmed} = panel([
        {items: [row], next_before_id: 7},
        {items: [{...row, id: 6}], next_before_id: null},
        snapshot, {},
    ]);
    await els['saved-load'].fire('click');
    assert.equal(els['saved-more'].hidden, false);
    await els['saved-more'].fire('click');
    assert.equal(els['saved-reports'].children.length, 2);
    assert.equal(els['saved-more'].hidden, true);
    await els['saved-reports'].children[0].children[0].fire('click');
    assert.deepEqual(opened, [snapshot]);
    setConfirmed(false);
    await els['saved-reports'].children[0].children[2].fire('click');
    assert.equal(calls.length, 3);
    setConfirmed(true);
    await els['saved-reports'].children[0].children[2].fire('click');
    assert.equal(els['saved-reports'].children.length, 1);
    assert.deepEqual(calls.map(c => [c.method, c.url]), [
        ['GET', '/api/reports/history?limit=25'],
        ['GET', '/api/reports/history?limit=25&before_id=7'],
        ['POST', '/api/reports/history/7/open'], ['DELETE', '/api/reports/history/7'],
    ]);
    assert.ok(calls.every(c => c.key === 'test-key'));
});

test('no key, reset, and stale response after key change', async () => {
    let release;
    const {els, calls, setKey, history} = panel([
        () => new Promise(resolve => {release = resolve;}),
    ]);
    setKey('');
    await els['saved-load'].fire('click');
    assert.equal(calls.length, 0);
    setKey('old-key');
    const pending = els['saved-load'].fire('click');
    setKey('new-key');
    history.reset();
    release({ok: true, json: async () => ({items: [row], next_before_id: null})});
    await pending;
    assert.equal(els['saved-reports'].children.length, 0);
    assert.equal(els['saved-load'].disabled, false);
});

test('refresh loaded archive, but do not request archive before first load', async () => {
    const {els, calls, history} = panel([
        {items: [], next_before_id: null}, {items: [row], next_before_id: null},
    ]);
    await history.refreshIfLoaded();
    assert.equal(calls.length, 0);
    await els['saved-load'].fire('click');
    assert.match(els['saved-status'].textContent, /هنوز/);
    await history.refreshIfLoaded();
    assert.equal(calls.length, 2);
    assert.equal(els['saved-reports'].children.length, 1);
});

test('cancelling new-conversation selection ignores delayed archived response', async () => {
    let release;
    const {els, opened, history} = panel([
        {items: [row], next_before_id: null},
        () => new Promise(resolve => {release = resolve;}),
    ]);
    await els['saved-load'].fire('click');
    const pending = els['saved-reports'].children[0].children[0].fire('click');
    assert.equal(history.isOpening(), true);
    history.cancelOpen();
    assert.equal(history.isOpening(), false);
    release({ok: true, json: async () => ({...row, report: {status: 'ok'}})});
    await pending;
    assert.deepEqual(opened, []);
    assert.equal(els['saved-reports'].children.length, 1);
});

test('favorite toggles, filtered list and removing favorite without deleting report', async () => {
    const {els, calls} = panel([
        {items: [{...row, favorite: false}], next_before_id: null},
        {favorite: true},
        {items: [{...row, favorite: true}], next_before_id: null},
        {favorite: false},
    ]);
    await els['saved-load'].fire('click');
    await els['saved-reports'].children[0].children[3].fire('click');
    assert.match(els['saved-reports'].children[0].children[3].textContent, /حذف از منتخب/);
    els['saved-view'].value = 'favorites';
    await els['saved-view'].fire('change');
    await els['saved-reports'].children[0].children[3].fire('click');
    assert.equal(els['saved-reports'].children.length, 0);
    assert.deepEqual(calls.map(c => [c.method, c.url, c.body]), [
        ['GET', '/api/reports/history?limit=25', null],
        ['PUT', '/api/reports/history/7/favorite', {favorite: true}],
        ['GET', '/api/reports/history?limit=25&view=favorites', null],
        ['PUT', '/api/reports/history/7/favorite', {favorite: false}],
    ]);
});

test('rerun a structured report and refresh popular counts; legacy report has no rerun button', async () => {
    const newResult = {question: row.question, report: {status: 'ok', rows: [{Net_Sales_IRR: '456'}]}};
    const {els, calls, opened} = panel([
        {items: [{...row, can_rerun: true, usage_count: 2}, {...row, id: 8, can_rerun: false}], next_before_id: null},
        newResult,
        {items: [{...row, can_rerun: true, usage_count: 3}], next_before_id: null},
    ]);
    els['saved-view'].value = 'popular';
    await els['saved-view'].fire('change');
    assert.equal(els['saved-reports'].children[1].children[4].hidden, true);
    await els['saved-reports'].children[0].children[4].fire('click');
    assert.deepEqual(opened, [newResult]);
    assert.match(els['saved-reports'].children[0].children[1].textContent, /۳ استفاده/);
    assert.deepEqual(calls.map(c => [c.method, c.url]), [
        ['GET', '/api/reports/history?limit=25&view=popular'],
        ['POST', '/api/reports/history/7/rerun'],
        ['GET', '/api/reports/history?limit=25&view=popular'],
    ]);
});
