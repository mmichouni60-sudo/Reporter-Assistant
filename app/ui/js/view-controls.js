import {node, table} from './tables.js';
import {chart} from './charts.js?v=20270101-learned2';
import {label, digits} from './format.js';
import {defaultView, filterReport, isNumeric} from './report-view.js?v=20261218-view1';

function select(choices, value) {
    const control = node('select');
    for (const [key, name] of choices) {
        const option = node('option', name); option.value = key; control.append(option);
    }
    control.value = value;
    return control;
}

function textInput(placeholder, length) {
    const input = node('input');
    input.type = 'text'; input.placeholder = placeholder; input.maxLength = length;
    return input;
}

function field(title, control) {
    const wrapper = node('label');
    wrapper.append(node('span', title), control);
    return wrapper;
}

// A fresh view for each rendered article (including an archived snapshot).
// Only visible rows change; original result and conversation state are immutable.
export function createReportView(report) {
    const controls = node('div'), content = node('div'), summary = node('p'), warning = node('p');
    controls.className = 'report-view-controls'; content.className = 'report-view-content';
    summary.className = 'report-view-summary'; summary.setAttribute('role', 'status');
    warning.className = 'warning report-view-warning'; warning.setAttribute('role', 'alert');
    let current = filterReport(report);
    const columns = report.columns || [];
    function render() {
        const r = current.report, c = chart(r);
        summary.textContent = 'نمایش ' + digits(r.rows.length) + ' از ' + digits((report.rows || []).length) + ' ردیف گزارش'
            + (report.truncated ? ' — نتیجه اولیه محدود شده است؛ فیلتر فقط روی ردیف‌های دریافت‌شده اعمال می‌شود.' : '')
            + (current.active ? ' | ' + r.view_description : '');
        const items = [summary];
        if (c) items.push(c);
        if (!r.rows.length) items.push(node('p', 'ردیفی برای نمایش وجود ندارد.'));
        items.push(table(r));
        content.replaceChildren(...items);
    }
    if (columns.length && report.rows?.length) {
        const columnChoices = columns.map(c => [c, label(report, c)]);
        const numericChoices = columnChoices.filter(([c]) => isNumeric(report, c));
        const values = defaultView();
        const inputs = {
            searchColumn: select([['', 'همه ستون‌ها'], ...columnChoices], values.searchColumn),
            match: select([['contains', 'شامل'], ['exact', 'برابر']], values.match),
            search: textInput('جست‌وجو در گزارش', 150),
            numericColumn: select([['', 'بدون فیلتر عددی'], ...numericChoices], ''),
            min: textInput('حداقل', 80), max: textInput('حداکثر', 80),
            sortColumn: select([['', 'ترتیب اولیه'], ...columnChoices], ''),
            direction: select([['desc', 'نزولی'], ['asc', 'صعودی']], 'desc'),
        };
        inputs.min.inputMode = inputs.max.inputMode = 'decimal';
        const reset = node('button', 'پاک کردن فیلتر و مرتب‌سازی'); reset.type = 'button';
        const groups = [
            field('ستون جست‌وجو', inputs.searchColumn), field('نوع جست‌وجو', inputs.match), field('عبارت', inputs.search),
            ...(numericChoices.length ? [field('ستون عددی', inputs.numericColumn), field('از (شامل)', inputs.min), field('تا (شامل)', inputs.max)] : []),
            field('مرتب‌سازی بر اساس', inputs.sortColumn), field('جهت', inputs.direction), reset,
        ];
        const grid = node('div'); grid.className = 'report-view-grid'; grid.append(...groups);
        controls.append(grid, warning);
        function update() {
            inputs.min.disabled = inputs.max.disabled = !inputs.numericColumn.value;
            inputs.direction.disabled = !inputs.sortColumn.value;
            try {
                current = filterReport(report, Object.fromEntries(Object.entries(inputs).map(([k, v]) => [k, v.value])));
                warning.textContent = '';
                render();
            } catch (error) {
                warning.textContent = error.message + ' نمای معتبر قبلی حفظ شده است.';
            }
        }
        for (const [key, input] of Object.entries(inputs)) {
            input.addEventListener(['search', 'min', 'max'].includes(key) ? 'input' : 'change', update);
        }
        reset.addEventListener('click', () => {
            for (const [key, value] of Object.entries(defaultView())) inputs[key].value = value;
            update();
        });
        update();
    } else {
        controls.hidden = true;
        render();
    }
    return {controls, content, current: () => current.report};
}
