import {authFetch,authHeaders,userMode} from './auth.js?v=20261220-users1';
import {node} from './tables.js';

export function savedDate(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? 'نامشخص' :
        new Intl.DateTimeFormat('fa-IR-u-ca-persian', {dateStyle: 'short', timeStyle: 'short'}).format(date);
}

async function request(key, path = '', method = 'GET', body = null) {
    const response = await authFetch('/api/reports/history' + path, {
        method, headers: authHeaders(key, body ? {'Content-Type': 'application/json'} : {}),
        ...(body ? {body: JSON.stringify(body)} : {}), cache: 'no-store',
    });
    if (!response.ok) {
        const messages = {401: (userMode()?'نشست کاربری معتبر نیست.':'کلید API سامانه نامعتبر است.'), 404: 'گزارش ذخیره‌شده یافت نشد.', 409: 'این گزارش پارامتر معتبر برای اجرای مجدد ندارد.'};
        throw Error(messages[response.status] || 'تاریخچه گزارش‌ها در دسترس نیست.');
    }
    return method === 'DELETE' ? null : response.json();
}

// The caller chooses how to resume conversation from a selected snapshot.
export function createHistoryPanel(getKey, onOpen, canOpen = () => true) {
    const el = id => document.getElementById(id);
    const list = el('saved-reports'), status = el('saved-status'),
        load = el('saved-load'), more = el('saved-more'), view = el('saved-view');
    let generation = 0, loaded = false, busy = false, opening = false, before = null;

    function reset() {
        generation++;
        loaded = false;
        busy = opening = false;
        before = null;
        view.value = 'all';
        list.replaceChildren();
        status.textContent = userMode()?'«بارگذاری تاریخچه» را بزنید.':'کلید API را وارد کنید و «بارگذاری تاریخچه» را بزنید.';
        load.disabled = more.disabled = view.disabled = false;
        more.hidden = true;
    }

    async function run(operation, selecting = false) {
        if (busy) return;
        const key = getKey();
        if (!key) {
            status.textContent = 'ابتدا کلید API را وارد کنید.';
            return;
        }
        const token = ++generation;
        const current = () => token === generation && key === getKey();
        busy = true;
        opening = selecting;
        load.disabled = more.disabled = view.disabled = true;
        status.textContent = 'در حال پردازش...';
        try {
            await operation(key, current);
        } catch (err) {
            if (current()) status.textContent = err.message;
        } finally {
            if (current()) {
                busy = opening = false;
                load.disabled = more.disabled = view.disabled = false;
            }
        }
    }

    function entry(item) {
        const wrap = node('div'), open = node('button', item.title || item.question),
            date = node('div'), favorite = node('button'), rerun = node('button', 'اجرای مجدد همان بازه'),
            remove = node('button', 'حذف');
        const n = new Intl.NumberFormat('fa-IR');
        function updateMeta() {
            date.textContent = savedDate(item.created_at) + ' | ' + n.format(item.row_count) + ' ردیف | ' +
                n.format(item.usage_count || 0) + ' استفاده';
            favorite.textContent = item.favorite ? '★ حذف از منتخب' : '☆ افزودن به منتخب';
        }
        updateMeta();
        wrap.className = 'saved-report-item';
        open.type = favorite.type = rerun.type = remove.type = 'button';
        open.className = 'history-link';
        open.title = item.question;
        favorite.className = 'saved-action';
        rerun.className = 'saved-action';
        remove.className = 'saved-delete';
        rerun.title = 'اجرای مجدد پارامترهای گزارش با داده فعلی، بدون تغییر تاریخ‌های ذخیره‌شده';
        rerun.hidden = !item.can_rerun;
        open.addEventListener('click', () => {
            if (!canOpen()) {
                status.textContent = 'ابتدا منتظر پایان سؤال جاری بمانید.';
                return;
            }
            return run(async (key, current) => {
                const snapshot = await request(key, '/' + encodeURIComponent(item.id) + '/open', 'POST');
                if (!current()) return;
                if (Number.isInteger(snapshot.usage_count)) item.usage_count = snapshot.usage_count;
                updateMeta();
                const message = onOpen(snapshot, key);
                if (view.value === 'popular') await loadPage(key, current);
                if (current()) status.textContent = typeof message === 'string' ? message : 'نسخه ذخیره‌شده باز شد.';
            }, true);
        });
        favorite.addEventListener('click', () => run(async (key, current) => {
            const result = await request(key, '/' + encodeURIComponent(item.id) + '/favorite', 'PUT', {favorite: !item.favorite});
            if (!current()) return;
            item.favorite = result.favorite;
            updateMeta();
            if (view.value === 'favorites' && !item.favorite) wrap.remove();
            status.textContent = item.favorite ? 'گزارش به منتخب‌ها اضافه شد.' : 'گزارش از منتخب‌ها حذف شد.';
        }));
        rerun.addEventListener('click', () => {
            if (!canOpen()) {
                status.textContent = 'ابتدا منتظر پایان سؤال جاری بمانید.';
                return;
            }
            if (!item.can_rerun) return;
            return run(async (key, current) => {
                const result = await request(key, '/' + encodeURIComponent(item.id) + '/rerun', 'POST');
                if (!current()) return;
                if (result.report.status !== 'ok') {
                    status.textContent = result.report.message || 'اجرای مجدد گزارش ناموفق بود.';
                    return;
                }
                const message = onOpen(result, key);
                await loadPage(key, current);
                if (current()) status.textContent = typeof message === 'string' ? message : 'گزارش مجدداً اجرا شد.';
            }, true);
        });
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
        wrap.append(open, date, remove, favorite, rerun);
        return wrap;
    }

    async function loadPage(key, current, append = false) {
        const mode = view.value || 'all';
        const result = await request(key, '?limit=25' + (mode === 'all' ? '' : '&view=' + mode) +
            (append && before != null ? '&before_id=' + before : ''));
        if (!current()) return;
        if (!append) list.replaceChildren();
        for (const item of result.items) list.append(entry(item));
        loaded = true;
        before = result.next_before_id;
        more.hidden = before == null;
        status.textContent = list.childElementCount ? '' :
            mode === 'favorites' ? 'هنوز گزارشی انتخاب نشده است.' :
            mode === 'popular' ? 'هنوز گزارشی باز یا مجدداً اجرا نشده است.' : 'هنوز گزارشی ذخیره نشده است.';
    }

    function fetchPage(append = false) {
        return run((key, current) => loadPage(key, current, append));
    }

    load.addEventListener('click', () => fetchPage());
    view.addEventListener('change', () => {
        if (busy) return;
        before = null;
        loaded = false;
        list.replaceChildren();
        more.hidden = true;
        return fetchPage();
    });
    more.addEventListener('click', () => { if (before != null) return fetchPage(true); });
    reset();
    function cancelOpen() {
        if (!opening) return;
        generation++;
        busy = opening = false;
        load.disabled = more.disabled = view.disabled = false;
        status.textContent = 'باز کردن گزارش لغو شد.';
    }
    return {reset, cancelOpen, isOpening: () => opening,
        refreshIfLoaded: () => { if (loaded) return fetchPage(); }};
}
