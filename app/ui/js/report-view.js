import {metadata, label, display} from './format.js';

const numericKinds = new Set(['amount', 'quantity', 'percentage']);
export const isNumeric = (report, column) => numericKinds.has(metadata(report, column).kind)
    || ['jyear', 'jmonthn', 'j_day', 'dateid', 'miladidatekey'].includes(column.toLowerCase());

export function normalizeText(value) {
    return String(value ?? '').normalize('NFKC')
        .replace(/[۰-۹]/g, c => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(c)))
        .replace(/[٠-٩]/g, c => String('٠١٢٣٤٥٦٧٨٩'.indexOf(c)))
        .replace(/[يى]/g, 'ی').replace(/ك/g, 'ک').replace(/[\u200c\u200d]/g, ' ')
        .replace(/\s+/g, ' ').trim().toLowerCase();
}

// Compare SQL decimal strings without Number conversion or loss of rial precision.
// Keep the accepted form bounded; scientific notation is used by some JSON numbers.
export function parseDecimal(value) {
    if (value == null || typeof value === 'boolean') return null;
    const s = normalizeText(value).replace(/٫/g, '.').replace(/−/g, '-');
    const match = /^([+-]?)(\d{1,100}|\d{1,3}(?:[,٬]\d{3}){1,32})(?:\.(\d{0,100}))?(?:e([+-]?\d{1,3}))?$/.exec(s);
    if (!match) return null;
    const whole = match[2].replace(/[,٬]/g, ''), fraction = match[3] || '';
    const exponent = Number(match[4] || 0);
    if (Math.abs(exponent) > 400) return null;
    let digits = whole + fraction;
    const point = whole.length + exponent;
    let integer, decimal;
    if (point <= 0) { integer = '0'; decimal = '0'.repeat(-point) + digits; }
    else if (point >= digits.length) { integer = digits + '0'.repeat(point - digits.length); decimal = ''; }
    else { integer = digits.slice(0, point); decimal = digits.slice(point); }
    integer = integer.replace(/^0+(?=\d)/, '');
    decimal = decimal.replace(/0+$/, '');
    const sign = integer === '0' && !decimal ? 0 : match[1] === '-' ? -1 : 1;
    return {sign, integer, decimal};
}

export function compareDecimal(a, b) {
    if (a.sign !== b.sign) return Math.sign(a.sign - b.sign);
    if (!a.sign) return 0;
    const width = Math.max(a.decimal.length, b.decimal.length);
    const ad = a.decimal.padEnd(width, '0'), bd = b.decimal.padEnd(width, '0');
    const absolute = Math.sign(a.integer.length - b.integer.length)
        || (a.integer === b.integer ? 0 : a.integer < b.integer ? -1 : 1)
        || (ad === bd ? 0 : ad < bd ? -1 : 1);
    return absolute === 0 ? 0 : absolute * a.sign;
}

const collator = new Intl.Collator('fa-IR', {numeric: true, sensitivity: 'base'});
const blank = v => v == null || String(v).trim() === '';
export const defaultView = () => ({
    search: '', searchColumn: '', match: 'contains',
    numericColumn: '', min: '', max: '', sortColumn: '', direction: 'desc',
});

export function filterReport(report, options = {}) {
    const view = {...defaultView(), ...options};
    const columns = report.columns || [], source = report.rows || [];
    const includes = c => columns.includes(c);
    if ((view.searchColumn && !includes(view.searchColumn))
        || (view.numericColumn && (!includes(view.numericColumn) || !isNumeric(report, view.numericColumn)))
        || (view.sortColumn && !includes(view.sortColumn))
        || !['contains', 'exact'].includes(view.match)
        || !['asc', 'desc'].includes(view.direction)) throw Error('ستون یا نوع فیلتر نامعتبر است.');
    const lower = view.numericColumn && view.min.trim() ? parseDecimal(view.min) : null;
    const upper = view.numericColumn && view.max.trim() ? parseDecimal(view.max) : null;
    if (view.numericColumn && ((view.min.trim() && !lower) || (view.max.trim() && !upper)))
        throw Error('حداقل و حداکثر باید عدد معتبر باشند.');
    if (lower && upper && compareDecimal(lower, upper) > 0) throw Error('حداقل نباید از حداکثر بیشتر باشد.');
    const search = normalizeText(view.search);
    const searchColumns = view.searchColumn ? [view.searchColumn] : columns;
    const rows = source.filter(row => {
        if (search && !searchColumns.some(c => {
            const values = [normalizeText(row[c]), normalizeText(display(report, c, row[c]))];
            return values.some(v => view.match === 'exact' ? v === search : v.includes(search));
        })) return false;
        if (lower || upper) {
            const value = parseDecimal(row[view.numericColumn]);
            if (!value || (lower && compareDecimal(value, lower) < 0) || (upper && compareDecimal(value, upper) > 0)) return false;
        }
        return true;
    });
    const sort = view.sortColumn;
    if (sort) {
        const numeric = isNumeric(report, sort);
        const dir = view.direction === 'asc' ? 1 : -1;
        rows.sort((a, b) => {
            const x = numeric ? parseDecimal(a[sort]) : blank(a[sort]) ? null : normalizeText(a[sort]);
            const y = numeric ? parseDecimal(b[sort]) : blank(b[sort]) ? null : normalizeText(b[sort]);
            // Missing/invalid values always come last, regardless of direction.
            if (x == null || y == null) return x == null ? y == null ? 0 : 1 : -1;
            return dir * (numeric ? compareDecimal(x, y) : collator.compare(x, y));
        });
    }
    const parts = [];
    if (search) parts.push((view.searchColumn ? label(report, view.searchColumn) : 'همه ستون‌ها') + (view.match === 'exact' ? ' برابر ' : ' شامل ') + view.search.trim());
    if (lower || upper) parts.push(label(report, view.numericColumn) + (lower ? ' از ' + view.min.trim() : '') + (upper ? ' تا ' + view.max.trim() : ''));
    if (sort) parts.push('مرتب‌سازی ' + label(report, sort) + (view.direction === 'asc' ? ' صعودی' : ' نزولی'));
    return {
        report: {...report, rows, row_count: rows.length,
            chart: sort && report.chart === 'line' ? 'bar' : report.chart,
            ...(parts.length ? {view_description: parts.join(' | ').slice(0, 1000), source_row_count: source.length} : {}),
        },
        active: parts.length > 0,
    };
}
