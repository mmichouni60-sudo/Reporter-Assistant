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
    setAttribute() {}
    async fire(name) { await this.listeners[name]?.({preventDefault() {}}); }
}
let sequence = 0;
const annual = year => ({mode: 'annual', bounds: [year * 10000 + 101, year * 10000 + 922], dimension: 'گروه کالا'});
const compare = {mode: 'ytd', bounds: [14040101, 14040922, 14050101, 14050922], dimension: 'گروه کالا'};

async function fixture(responses, archiveResponses = []) {
    const elements = Object.fromEntries(['key', 'question', 'follow-up', 'ask', 'clear', 'send', 'status', 'memory-status', 'history', 'report-nav', 'freshness', 'saved-reports', 'saved-status', 'saved-load', 'saved-more', 'saved-view'].map(id => [id, new Element()]));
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
    assert.match(html, /assistant\.js\?v=20261220-users1/);
    assert.match(html, /id="follow-up"[^>]*checked/);
    assert.match(html, /id="memory-status"/);
});


const archived = {id: 123, question: 'فروش خالص سال ۱۴۰۵ به تفکیک گروه کالا', title: 'فروش سال ۱۴۰۵', created_at: '2026-12-17T16:00:00+00:00', row_count: 0};
const archivePage = {items: [archived], next_before_id: null};
const archiveSnapshot = {...archived, report: {status: 'ok', title: archived.title, rows: [], columns: [], report_state: annual(1405)}};

async function openSaved(elements) {
    await elements['saved-load'].fire('click');
    await elements['saved-reports'].children[0].children[0].fire('click');
}

test('reopened report in a new browser session is the basis of the next question', async () => {
    const {elements, requests, send} = await fixture([
        {report_state: annual(1404)}, {report_state: compare},
    ], [archivePage, archiveSnapshot]);
    await openSaved(elements);
    assert.equal(elements.history.children.length, 1);
    assert.match(elements.history.children[0].children[2].textContent, /نسخه ذخیره‌شده/);
    assert.match(elements['memory-status'].textContent, /۱ گزارش آماده/);
    assert.match(elements['saved-status'].textContent, /مبنای سؤال مرتبط/);
    await send('همین گزارش را برای سال ۱۴۰۴ بده.');
    assert.deepEqual(requests[0].previous_reports, [{
        question: archived.question, title: archived.title, state: annual(1405),
    }]);
    // The first submission must not reset the authenticated archived reference.
    assert.equal(elements.history.children.length, 2);
    await send('حالا این دو سال را با هم مقایسه کن.');
    assert.deepEqual(requests[1].previous_reports.map(r => r.state), [annual(1405), annual(1404)]);
});

test('opening archive replaces unrelated conversation context', async () => {
    const {elements, requests, send} = await fixture([
        {report_state: annual(1403)}, {report_state: annual(1404)},
    ], [archivePage, archiveSnapshot]);
    await send('گزارش نخست');
    await openSaved(elements);
    await send('همین گزارش را برای سال ۱۴۰۴ بده.');
    assert.deepEqual(requests[1].previous_reports.map(r => r.state), [annual(1405)]);
    assert.deepEqual(requests[1].previous_questions, [archived.question]);
});

test('opening archive while memory is disabled is view only', async () => {
    const {elements, requests, send} = await fixture([{report_state: annual(1404)}], [archivePage, archiveSnapshot]);
    elements['follow-up'].checked = false;
    await elements['follow-up'].fire('change');
    await openSaved(elements);
    assert.match(elements['saved-status'].textContent, /فقط برای مشاهده/);
    await send('گزارش مستقل');
    assert.deepEqual(requests[0].previous_reports, []);
});

test('new conversation clears restored context without deleting archive', async () => {
    const {elements, requests, send} = await fixture([{report_state: annual(1404)}], [archivePage, archiveSnapshot]);
    await openSaved(elements);
    await elements.clear.fire('click');
    await send('گزارش مستقل');
    assert.deepEqual(requests[0].previous_reports, []);
    assert.equal(elements['saved-reports'].children.length, 1);
});

test('changing API key clears restored context and archive list', async () => {
    const {elements, requests, send} = await fixture([{report_state: annual(1404)}], [archivePage, archiveSnapshot]);
    await openSaved(elements);
    elements.key.value = 'new-test-key';
    await elements.key.fire('input');
    await send('گزارش مستقل');
    assert.deepEqual(requests[0].previous_reports, []);
    assert.equal(elements['saved-reports'].children.length, 0);
});

test('legacy snapshot without structured state gives explicit warning, not invented state', async () => {
    const {elements, requests, send} = await fixture([{status: 'needs_clarification'}], [
        archivePage, {...archiveSnapshot, report: {...archiveSnapshot.report, report_state: null}},
    ]);
    await openSaved(elements);
    assert.match(elements['saved-status'].textContent, /پارامتر ساختاریافته ندارد/);
    await send('همین گزارش را برای سال ۱۴۰۴ بده.');
    assert.deepEqual(requests[0].previous_reports, [{question: archived.question, title: archived.title}]);
});

test('fresh replay result becomes the next related report without treating it as old snapshot', async () => {
    const replayState = {...annual(1405), dimension: 'کالا'};
    const replaySource = {...archived, can_rerun: true};
    const replay = {question: archived.question, report: {
        status: 'ok', title: 'نتیجه تازه', rows: [], columns: [], report_state: replayState,
        history_storage: {status: 'saved', id: 456},
    }};
    const {elements, requests, send} = await fixture([{report_state: annual(1404)}], [
        {items: [replaySource], next_before_id: null}, replay,
        {items: [replaySource], next_before_id: null},
    ]);
    await elements['saved-load'].fire('click');
    await elements['saved-reports'].children[0].children[4].fire('click');
    assert.match(elements.history.children[0].children[2].textContent, /تاریخچه دائمی ذخیره شد/);
    await send('همین گزارش را برای سال ۱۴۰۴ بده.');
    assert.deepEqual(requests[0].previous_reports.map(r => r.state), [replayState]);
});

test('filter on reopened report changes only its display, not follow-up state', async () => {
    const source = {...archiveSnapshot, report: {...archiveSnapshot.report,
        columns: ['Product_Group'], rows: [{Product_Group:'ابزار'}, {Product_Group:'تاسیسات'}]}};
    const {elements, requests, send} = await fixture([{report_state: annual(1404)}], [archivePage, source]);
    await openSaved(elements);
    const article = elements.history.children[0];
    const controls = article.children.find(c => c.className === 'report-view-controls');
    const search = controls.children[0].children[2].children[1];
    search.value = 'ابزار';
    await search.fire('input');
    const content = article.children.find(c => c.className === 'report-view-content');
    assert.match(content.children[0].textContent, /۱ از ۲/);
    assert.equal(source.report.rows.length,2);
    await send('همین گزارش را برای سال ۱۴۰۴ بده.');
    assert.deepEqual(requests[0].previous_reports.map(r => r.state), [annual(1405)]);
});
