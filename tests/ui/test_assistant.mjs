// Dependency-free integration tests exercising the actual assistant UI and API
// request body against a simulated HTTP service. Run: node --test tests/ui/*.mjs
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';

class Element {
    constructor() {
        this.value = '';
        this.checked = false;
        this.disabled = false;
        this.children = [];
        this.listeners = {};
        this.textContent = '';
    }
    addEventListener(name, fn) { this.listeners[name] = fn; }
    append(...children) { this.children.push(...children); }
    prepend(child) { this.children.unshift(child); }
    replaceChildren(...children) { this.children = children; }
    scrollIntoView() {}
    async fire(name) { await this.listeners[name]?.({preventDefault() {}}); }
}
let sequence = 0;
const annual = year => ({mode: 'annual', bounds: [year * 10000 + 101, year * 10000 + 922], dimension: 'گروه کالا'});
const compare = {mode: 'ytd', bounds: [14040101, 14040922, 14050101, 14050922], dimension: 'گروه کالا'};

async function fixture(responses, archiveResponses = []) {
    const elements = Object.fromEntries(['key', 'question', 'follow-up', 'ask', 'clear', 'send', 'status', 'memory-status', 'history', 'report-nav', 'freshness', 'saved-reports', 'saved-status', 'saved-load', 'saved-more'].map(id => [id, new Element()]));
    const requests = [];
    globalThis.document = {
        getElementById: id => elements[id],
        createElement: () => new Element(),
    };
    globalThis.fetch = async (url, options) => {
        if (url.startsWith('/api/reports/history')) {
            const next = archiveResponses.shift();
            assert.ok(next, 'archive response required');
            return {ok: true, json: async () => next};
        }
        assert.equal(url, '/api/assistant/ask');
        const body = JSON.parse(options.body);
        requests.push(body);
        const next = responses.shift();
        assert.ok(next, 'mock response is required');
        const defaultContext = {received_structured_reports: body.previous_reports.filter(report => report.state).length};
        return {ok: true, json: async () => ({
            status: 'ok', title: 'گزارش آزمایشی', columns: [], rows: [],
            memory_context: defaultContext, ...next,
        })};
    };
    await import('../../app/ui/js/assistant.js?test=' + ++sequence);
    elements.key.value = 'test-key';
    async function send(q) {
        elements.question.value = q;
        await elements.ask.fire('submit');
    }
    return {elements, requests, send};
}

test('six messages carry actual successful report state through JSON API', async () => {
    const states = [annual(1405), annual(1404), compare, {...compare, group: 'ابزار'},
        {...compare, group: 'ابزار', dimension: 'کالا'},
        {...compare, group: 'ابزار', dimension: 'کالا', ranking: 'رشد', limit: 10}];
    const {elements, requests, send} = await fixture(states.map(report_state => ({report_state})));
    assert.equal(elements['follow-up'].checked, true);
    const questions = [
        'مبلغ فروش خالص سال ۱۴۰۵ به تفکیک گروه کالا چقدر است؟',
        'همین گزارش را برای سال ۱۴۰۴ بده.',
        'حالا این دو سال را با هم مقایسه کن و درصد رشد را نمایش بده.',
        'فقط گروه ابزار را نمایش بده.',
        'همین گزارش را به تفکیک کالا نمایش بده.',
        'فقط ۱۰ کالای دارای بیشترین درصد رشد را نمایش بده.',
    ];
    for (const q of questions) await send(q);
    for (let i = 0; i < requests.length; i++) {
        assert.deepEqual(requests[i].previous_reports.map(r => r.state), states.slice(Math.max(0, i - 3), i));
        assert.deepEqual(requests[i].previous_questions, questions.slice(Math.max(0, i - 3), i));
        assert.ok(requests[i].previous_reports.every(r => !('rows' in r) && !('sql' in r)));
    }
    assert.equal(elements.history.children.length, 6);
    assert.equal(elements.status.textContent, 'پاسخ دریافت شد.');
});

test('independent question starts new context, new conversation and key change clear it', async () => {
    const {elements, requests, send} = await fixture([
        {report_state: annual(1405)}, {report_state: annual(1404)},
        {report_state: annual(1405)}, {report_state: annual(1404)}, {report_state: annual(1405)},
    ]);
    await send('گزارش نخست');
    elements['follow-up'].checked = false;
    await elements['follow-up'].fire('change');
    assert.match(elements['memory-status'].textContent, /غیرفعال/);
    await send('گزارش مستقل');
    assert.deepEqual(requests[1].previous_reports, []);
    elements['follow-up'].checked = true;
    await send('گزارش مرتبط');
    assert.deepEqual(requests[2].previous_reports.map(r => r.state), [annual(1404)]);
    await elements.clear.fire('click');
    await send('گفتگوی جدید');
    assert.deepEqual(requests[3].previous_reports, []);
    elements.key.value = 'other-key';
    await elements.key.fire('input');
    await send('گزارش کلید جدید');
    assert.deepEqual(requests[4].previous_reports, []);
});

test('clarification keeps the last successful state; count mismatch is visible', async () => {
    const {elements, requests, send} = await fixture([
        {report_state: annual(1405)},
        {status: 'needs_clarification', message: 'توضیح لازم است'},
        {report_state: annual(1404), memory_context: {received_structured_reports: 0}},
    ]);
    await send('گزارش نخست');
    await send('سؤال نامشخص');
    await send('گزارش بعدی');
    assert.deepEqual(requests[2].previous_reports.map(r => r.state), [annual(1405)]);
    assert.match(elements.status.textContent, /یکسان نیست/);
});

test('legacy server reports missing diagnostic visibly', async () => {
    const {elements, send} = await fixture([{report_state: annual(1405), memory_context: undefined}]);
    await send('گزارش نخست');
    assert.match(elements.status.textContent, /نسخه سرور/);
});

test('HTML loads a versioned entry point with editable memory switch', () => {
    const html = readFileSync(new URL('../../app/ui/assistant.html', import.meta.url), 'utf8');
    assert.match(html, /assistant\.js\?v=20261217-history1/);
    assert.match(html, /id="follow-up"[^>]*checked/);
    assert.match(html, /id="memory-status"/);
});


test('opening an archived report does not replace conversation context', async () => {
    const archived = {id: 123, question: 'گزارش قدیمی', title: 'فروش سال ۱۴۰۳', created_at: '2026-12-17T16:00:00+00:00', row_count: 0};
    const {elements, requests, send} = await fixture([
        {report_state: annual(1405)}, {report_state: annual(1404)},
    ], [
        {items: [archived], next_before_id: null},
        {...archived, report: {status: 'ok', title: archived.title, rows: [], columns: [], report_state: annual(1403)}},
    ]);
    await send('گزارش نخست');
    await elements['saved-load'].fire('click');
    await elements['saved-reports'].children[0].children[0].fire('click');
    assert.equal(elements.history.children.length, 2);
    assert.match(elements.history.children[0].children[2].textContent, /نسخه ذخیره‌شده/);
    await send('همین گزارش برای سال ۱۴۰۴');
    assert.deepEqual(requests[1].previous_reports.map(r => r.state), [annual(1405)]);
});
