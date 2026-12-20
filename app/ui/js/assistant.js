import {credential,userMode,setupAccountMenu} from './auth.js?v=20261220-users1';
import {exportControls} from './export.js?v=20261220-users1';
import {ask} from './api.js?v=20261220-users1';
import {node} from './tables.js';
import {createReportView} from './view-controls.js?v=20261218-view1';
import {showFreshness} from './freshness.js';
import {createHistoryPanel, savedDate} from './history.js?v=20261220-users1';

const el = id => document.getElementById(id);
const followUp = el('follow-up');
setupAccountMenu();
let previous = [], reports = [], sequence = 0, activeKey = null, lastReceived = null, busy = false;

// Each new page starts a fresh, related conversation. Browsers can otherwise
// restore a previously unchecked checkbox even though HTML defaults to checked.
followUp.checked = true;

function updateMemoryStatus() {
    const count = reports.filter(report => report.state != null).length;
    const n = new Intl.NumberFormat('fa-IR');
    let message = followUp.checked
        ? 'حافظه فعال — ' + n.format(count) + ' گزارش آماده برای ادامه'
        : 'حافظه غیرفعال — سؤال بعدی مستقل اجرا می‌شود.';
    if (lastReceived != null && followUp.checked) {
        message += ' | دریافت‌شده در آخرین درخواست: ' + n.format(lastReceived);
    }
    el('memory-status').textContent = message;
}

function resetContext() {
    previous = [];
    reports = [];
    lastReceived = null;
    updateMemoryStatus();
}

function reset() {
    resetContext();
    el('history').replaceChildren();
    el('report-nav').replaceChildren();
}

followUp.addEventListener('change', updateMemoryStatus);
el('key').addEventListener('input', () => {
    archive.reset();
    reset();
    activeKey = null;
});
el('clear').addEventListener('click', () => {
    archive.cancelOpen();
    reset();
    el('freshness').textContent = 'تاریخ آخرین فروش پس از دریافت گزارش نمایش داده می‌شود.';
});
updateMemoryStatus();

function renderReport(q, r, archivedAt = null) {
    const a = node('article'), question = node('p', q);
    question.className = 'question';
    a.append(question);
    if (r.status === 'ok') {
        a.append(node('h2', r.title));
        if (archivedAt) {
            a.append(node('p', 'نسخه ذخیره‌شده در ' + savedDate(archivedAt) + ' — اطلاعات و هشدارهای مربوط به زمان تهیه گزارش'));
        } else if (r.history_storage?.status === 'saved') {
            a.append(node('p', 'در تاریخچه دائمی ذخیره شد.'));
        } else if (r.history_storage?.status === 'unavailable') {
            const warning = node('p', 'گزارش اجرا شد، اما ذخیره در تاریخچه دائمی ناموفق بود.');
            warning.className = 'warning';
            a.append(warning);
        }
        if (r.planning_model) {
            const model = node('p', 'مدل برنامه‌ریزی اولیه: ' + r.planning_model);
            model.className = 'model-info';
            a.append(model);
        }
        const view = createReportView(r);
        a.append(exportControls(r, () => credential(el('key')), a, view.current));
        const fresh = node('p');
        showFreshness(fresh, r.data_freshness);
        a.append(fresh);
        if (!archivedAt) showFreshness(el('freshness'), r.data_freshness);
        a.append(view.controls, view.content);
        const details = node('details');
        details.append(node('summary', 'مشاهده SQL'), node('pre', r.sql || ''));
        a.append(details);
    } else {
        a.append(node('p', r.message || 'پاسخ قابل ارائه نیست.'));
    }
    a.id = 'report-' + (++sequence);
    el('history').prepend(a);
    const link = node('button', q);
    link.type = 'button';
    link.className = 'history-link';
    link.addEventListener('click', () => a.scrollIntoView({behavior: 'smooth'}));
    el('report-nav').prepend(link);
    return a;
}

function contextEntry(question, report) {
    return {
        question,
        title: report.title.slice(0, 1000),
        ...(report.report_state ? {state: report.report_state} : {}),
    };
}

const archive = createHistoryPanel(() => credential(el('key')), (snapshot, key) => {
    // Successful authenticated selection anchors the next related question.
    // Start from this report rather than mixing it with unrelated earlier reports.
    if (activeKey !== key) {
        reset();
        activeKey = key;
    } else {
        resetContext();
    }
    const article = renderReport(snapshot.question, snapshot.report, snapshot.created_at);
    if (snapshot.report.status === 'ok' && followUp.checked) {
        previous = [snapshot.question];
        reports = [contextEntry(snapshot.question, snapshot.report)];
        updateMemoryStatus();
        el('status').textContent = snapshot.report.report_state
            ? (snapshot.created_at ? 'گزارش ذخیره‌شده مبنای سؤال مرتبط بعدی است.' : 'گزارش دوباره اجرا شد و مبنای سؤال مرتبط بعدی است.')
            : 'این گزارش پارامتر ساختاریافته ندارد؛ برای ادامه دقیق، گزارش اصلی را دوباره اجرا کنید.';
    } else {
        el('status').textContent = snapshot.created_at ? 'گزارش فقط برای مشاهده باز شد؛ حافظه مکالمه غیرفعال است.' : 'گزارش دوباره اجرا شد؛ حافظه مکالمه غیرفعال است.';
    }
    article.scrollIntoView({behavior: 'smooth'});
    return el('status').textContent;
}, () => !busy);

el('ask').addEventListener('submit', async e => {
    e.preventDefault();
    if (busy) return;
    if (archive.isOpening()) {
        el('status').textContent = 'ابتدا منتظر باز شدن گزارش ذخیره‌شده بمانید.';
        return;
    }
    const q = el('question').value.trim(), key = credential(el('key'));
    if (q.length < 5 || !key) {
        el('status').textContent = userMode()?'سؤال را وارد کنید.':'سؤال و کلید API را وارد کنید.';
        return;
    }
    if (activeKey !== key) {
        reset();
        activeKey = key;
    }
    // Capture the intended mode before disabling the controls.
    const related = followUp.checked;
    if (!related) resetContext();
    busy = true;
    const controls = ['key', 'follow-up', 'send', 'clear', 'question'].map(el);
    controls.forEach(control => control.disabled = true);
    try {
        el('status').textContent = 'در حال پردازش...';
        const expectedStructured = reports.filter(report => report.state != null).length;
        const r = await ask(q, key, previous, reports);
        const received = r.memory_context?.received_structured_reports;
        lastReceived = Number.isInteger(received) ? received : null;
        // Keep only successful reports. A clarification does not erase a report.
        if (r.status === 'ok') {
            reports = [...reports, contextEntry(q, r)].slice(-3);
        }
        if (r.status === 'ok' || r.status === 'needs_clarification') {
            previous = [...previous, q].slice(-3);
        }
        updateMemoryStatus();
        renderReport(q, r);
        if (r.history_storage?.status === 'saved') void archive.refreshIfLoaded();
        el('question').value = '';
        if (related && lastReceived !== null && lastReceived !== expectedStructured) {
            el('status').textContent = 'حافظه ارسالی و دریافتی یکسان نیست؛ صفحه را با Ctrl+F5 تازه کنید.';
        } else if (related && lastReceived === null) {
            el('status').textContent = 'پاسخ دریافت شد؛ نسخه سرور برای بررسی حافظه قابل تشخیص نیست. سرور را مجدداً اجرا کنید.';
        } else {
            el('status').textContent = 'پاسخ دریافت شد.';
        }
    } catch (err) {
        el('status').textContent = err.message;
    } finally {
        busy = false;
        controls.forEach(control => control.disabled = false);
    }
});
