import assert from 'node:assert/strict';
import {test} from 'node:test';
import {filterReport, parseDecimal, compareDecimal} from '../../app/ui/js/report-view.js';
import {createReportView} from '../../app/ui/js/view-controls.js';
import {exportControls} from '../../app/ui/js/export.js';

const sample = () => ({
    title: 'فروش', chart: 'bar', columns: ['Product_Group', 'Net_Sales_IRR', 'GrowthPercent'],
    column_metadata: [{name:'Net_Sales_IRR', kind:'amount', unit:'IRR'}, {name:'GrowthPercent', kind:'percentage', unit:'%'}],
    rows: [
        {Product_Group:'ابزار', Net_Sales_IRR:'9007199254740993.000001', GrowthPercent:'10.25'},
        {Product_Group:'تاسیسات', Net_Sales_IRR:'9007199254740993.000002', GrowthPercent:'-2.5'},
        {Product_Group:'كالاهای فصلي', Net_Sales_IRR:'5.00', GrowthPercent:null},
        {Product_Group:'کالای فصلی', Net_Sales_IRR:'-0.1', GrowthPercent:'0'},
    ],
    truncated: true, report_state: {mode:'annual'},
});
const groups = r => r.rows.map(v => v.Product_Group);

test('decimal sorting preserves exact precision, negative numbers, and nulls last', () => {
    const r = sample();
    assert.deepEqual(groups(filterReport(r, {sortColumn:'Net_Sales_IRR', direction:'desc'}).report), ['تاسیسات','ابزار','كالاهای فصلي','کالای فصلی']);
    assert.deepEqual(groups(filterReport(r, {sortColumn:'GrowthPercent', direction:'asc'}).report), ['تاسیسات','کالای فصلی','ابزار','كالاهای فصلي']);
    assert.deepEqual(groups(filterReport(r, {sortColumn:'GrowthPercent', direction:'desc'}).report), ['ابزار','کالای فصلی','تاسیسات','كالاهای فصلي']);
    assert.equal(compareDecimal(parseDecimal('−۱٬۲۳۴٫۵۰'), parseDecimal('-1234.5')), 0);
    assert.equal(compareDecimal(parseDecimal('1e-7'), parseDecimal('0.0000001')), 0);
    assert.equal(compareDecimal(parseDecimal('-0'), parseDecimal('0.000')), 0);
    assert.equal(parseDecimal('1,2'), null);
});
test('search supports Persian/Arabic normalization, exact match and all columns', () => {
    const r = sample();
    assert.deepEqual(groups(filterReport(r, {search:'کالاهای فصلی', searchColumn:'Product_Group',match:'exact'}).report), ['كالاهای فصلي']);
    assert.deepEqual(groups(filterReport(r, {search:'فصلی'}).report), ['كالاهای فصلي','کالای فصلی']);
    assert.deepEqual(groups(filterReport(r, {search:'۱۰٫۲۵'}).report), ['ابزار']);
});
test('combined search, inclusive range and sort preserve source snapshot', () => {
    const r = sample(), before = JSON.stringify(r);
    const v = filterReport(r, {search:'فصلی', numericColumn:'Net_Sales_IRR', min:'-۰٫۱',max:'۵',sortColumn:'Net_Sales_IRR',direction:'asc'});
    assert.deepEqual(groups(v.report), ['کالای فصلی','كالاهای فصلي']);
    assert.equal(v.report.source_row_count, 4);
    assert.equal(v.report.row_count, 2);
    assert.equal(v.report.truncated, true);
    assert.match(v.report.view_description, /مرتب‌سازی/);
    assert.equal(JSON.stringify(r), before);
    assert.deepEqual(groups(filterReport(r).report), groups(r));
    assert.equal(filterReport(r).active, false);
});
test('invalid range and columns are rejected; true empty results remain empty', () => {
    const r = sample();
    for (const options of [{numericColumn:'Net_Sales_IRR',min:'غلط'}, {numericColumn:'GrowthPercent',min:'2',max:'1'}, {numericColumn:'Product_Group',min:'1'}, {sortColumn:'not_found'}])
        assert.throws(() => filterReport(r, options));
    assert.equal(filterReport(r, {numericColumn:'Net_Sales_IRR',min:'999999999999999999999'}).report.rows.length,0);
    assert.equal(filterReport({...r,chart:'line'}, {sortColumn:'GrowthPercent'}).report.chart,'bar');
    assert.equal(filterReport({...r,chart:'line'}).report.chart,'line');
});

class Element {
    constructor(tag, ns = '') { this.tag=tag; this.namespaceURI=ns; this.children=[]; this.listeners={}; this.style={}; this.value=''; this.textContent=''; this.disabled=false; this.hidden=false; this.attrs={}; this.classList={add(){},remove(){}}; }
    append(...children){this.children.push(...children)}
    replaceChildren(...children){this.children=children}
    addEventListener(name,fn){this.listeners[name]=fn}
    setAttribute(k,v){this.attrs[k]=v}
    get childElementCount(){return this.children.length}
    async fire(name){await this.listeners[name]?.({preventDefault(){}})}
    click(){}
}
function dom(){
    globalThis.document={createElement:tag=>new Element(tag),createElementNS:(ns,tag)=>new Element(tag,ns)};
}
function descendants(e,tag){return [ ...(e.tag===tag?[e]:[]), ...e.children.flatMap(c=>descendants(c,tag)) ]}
test('interactive controls update table and chart, isolate views, retain last valid view, and reset', async () => {
    dom();
    const report=sample(), a=createReportView(report), b=createReportView(report);
    const grid=a.controls.children[0], control=i=>grid.children[i].children[1];
    const search=control(2), numeric=control(3), min=control(4), max=control(5), sort=control(6);
    search.value='فصلی'; await search.fire('input');
    assert.equal(a.current().rows.length,2);
    assert.equal(b.current().rows.length,4);
    assert.equal(descendants(a.content,'tbody')[0].children.length,2);
    // One chart for valid amounts; the percentage chart has a null and is omitted.
    assert.equal(descendants(a.content,'rect').length,2);
    numeric.value='Net_Sales_IRR'; await numeric.fire('change');
    min.value='0'; await min.fire('input');
    assert.equal(a.current().rows.length,1);
    max.value='bad'; await max.fire('input');
    assert.equal(a.current().rows.length,1);
    assert.match(a.controls.children[1].textContent,/معتبر قبلی/);
    max.value='۵'; await max.fire('input');
    sort.value='Net_Sales_IRR'; await sort.fire('change');
    assert.equal(a.controls.children[1].textContent,'');
    assert.match(a.content.children[0].textContent,/محدود شده/);
    await grid.children.at(-1).fire('click');
    assert.deepEqual(a.current().rows,report.rows);
    assert.equal(a.current().view_description,undefined);
});
test('Excel uses exactly the current view at click time, including source warning metadata', async () => {
    dom();
    const original=sample(), view=createReportView(original);
    const grid=view.controls.children[0], search=grid.children[2].children[1];
    const requests=[];
    globalThis.fetch=async (url,options)=>{
        requests.push({url, body:JSON.parse(options.body),key:options.headers['x-api-key']});
        return {ok:true,blob:async()=>new Blob(['sample'])};
    };
    const exportUI=exportControls(original,()=> 'test-key',new Element('article'),view.current);
    search.value='ابزار'; await search.fire('input');
    await exportUI.children[0].fire('click');
    assert.equal(requests[0].url,'/api/reports/export/xlsx');
    assert.equal(requests[0].key,'test-key');
    assert.deepEqual(groups(requests[0].body),['ابزار']);
    assert.equal(requests[0].body.source_row_count,4);
    assert.equal(requests[0].body.truncated,true);
    await grid.children.at(-1).fire('click');
    await exportUI.children[0].fire('click');
    assert.equal(requests[1].body.rows.length,4);
    assert.equal(requests[1].body.view_description,undefined);
});
