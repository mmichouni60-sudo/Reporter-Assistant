import {node} from './tables.js';

export function savedDate(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? 'نامشخص' :
        new Intl.DateTimeFormat('fa-IR-u-ca-persian', {dateStyle: 'short', timeStyle: 'short'}).format(date);
}

async function request(key, path = '', method = 'GET') {
    const response = await fetch('/api/reports/history' + path, {
        method, headers: {'x-api-key': key}, cache: 'no-store',
    });
    if (!response.ok) {
        const messages = {401: 'کلید API سامانه نامعتبر است.', 404: 'گزارش ذخیره‌شده یافت نشد.'};
        throw Error(messages[response.status] || 'تاریخچه گزارش‌ها در دسترس نیست.');
    }
    return method === 'DELETE' ? null : response.json();
}

// Persistent history is separate from the temporary conversation context.
export function createHistoryPanel(getKey, onOpen) {
    const el = id => document.getElementById(id);
    const list = el('saved-reports'), status = el('saved-status'),
        load = el('saved-load'), more = el('saved-more');
    let generation = 0, loaded = false, busy = false, before = null;

    function reset() {
        generation++;
        loaded = false;
        busy = false;
        before = null;
        list.replaceChildren();
        status.textContent = 'کلید API را وارد کنید و «بارگذاری تاریخچه» را بزنید.';
        load.disabled = more.disabled = false;
        more.hidden = true;
    }

    async function run(operation) {
        if (busy) return;
        const key = getKey();
        if (!key) {
            status.textContent = 'ابتدا کلید API را وارد کنید.';
            return;
        }
        const token = ++generation;
        const current = () => token === generation && key === getKey();
        busy = true;
        load.disabled = more.disabled = true;
        status.textContent = 'در حال پردازش...';
        try {
            await operation(key, current);
        } catch (err) {
            if (current()) status.textContent = err.message;
        } finally {
            if (current()) {
                busy = false;
                load.disabled = more.disabled = false;
            }
        }
    }

    function entry(item) {
        const wrap = node('div'), open = node('button', item.question),
            date = node('div', savedDate(item.created_at) + ' | ' + new Intl.NumberFormat('fa-IR').format(item.row_count) + ' ردیف');
        wrap.className = 'saved-report-item';
        open.type = 'button';
        open.className = 'history-link';
        open.title = item.title;
        open.addEventListener('click', () => run(async (key, current) => {
            const snapshot = await request(key, '/' + encodeURIComponent(item.id));
            if (!current()) return;
            onOpen(snapshot);
            status.textContent = 'نسخه ذخیره‌شده باز شد.';
        }));
        const remove = node('button', 'حذف');
        remove.type = 'button';
        remove.className = 'saved-delete';
        remove.addEventListener('click', () => {
            if (busy || !window.confirm('این گزارش از تاریخچه دائمی حذف شود؟')) return;
            return run(async (key, current) => {
                await request(key, '/' + encodeURIComponent(item.id), 'DELETE');
                if (!current()) return;
                wrap.remove();
                status.textContent = 'گزارش از تاریخچه حذف شد.';
            });
        });
        date.className = 'saved-report-date';
        wrap.append(open, date, remove);
        return wrap;
    }

    function fetchPage(append = false) {
        return run(async (key, current) => {
            const result = await request(key, '?limit=25' + (append && before != null ? '&before_id=' + before : ''));
            if (!current()) return;
            if (!append) list.replaceChildren();
            for (const item of result.items) list.append(entry(item));
            loaded = true;
            before = result.next_before_id;
            more.hidden = before == null;
            status.textContent = list.childElementCount ? '' : 'هنوز گزارشی ذخیره نشده است.';
        });
    }

    load.addEventListener('click', () => fetchPage());
    more.addEventListener('click', () => { if (before != null) return fetchPage(true); });
    reset();
    return {reset, refreshIfLoaded: () => { if (loaded) return fetchPage(); }};
}
