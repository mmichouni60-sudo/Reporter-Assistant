import assert from 'node:assert/strict';
import {test} from 'node:test';
import {monthlyReport,sortGroups,groupReport,comparisonChart} from '../../app/ui/js/dashboard-model.js';
const metric=(net, count=1)=>({net_sales:net, gross_sales:net, return_amount:'0',return_rate_percent:net===null?null:'0.00',line_count:count});
const comp=(a,b,g='10.00',change='1')=>({current:metric(a,a===null?0:1),previous:metric(b,b===null?0:1),growth_percent:g,change_amount:change});
const scope=(name,id,a,b,g,change)=>({name,id,...comp(a,b,g,change),monthly:[{month:1,...comp(a,b,g,change)},{month:2,...comp(null,null,null,null)}]});
const data=()=>({year:1405,currency:'IRR',periods:{current:{start:14050101,end:14050215,days:46},previous:{start:14040101,end:14040215,days:46},equal_days:true},
    data_freshness:{latest_confirmed_sales_date:'2026-05-05',sales_age_days:2,etl_status:'unknown',warning:'کامل بودن داده تأیید نشده است.'},
    overview:scope(undefined,undefined,'9007199254740994','100','5','9007199254740894'),
    groups:[scope('ابزار','1','9007199254740993.000001','5','99','1'),scope('تاسیسات','2','9007199254740993.000002','10','-1','-2'),scope('فاقد گروه کالا','3',null,'10',null,null)]});
test('dashboard sort uses decimal comparison, leaves missing last and does not mutate rows',()=>{
    const p=data(),original=JSON.stringify(p);
    assert.deepEqual(sortGroups(p.groups,'current','desc').map(g=>g.id),['2','1','3']);
    assert.deepEqual(sortGroups(p.groups,'growth_percent','asc').map(g=>g.id),['2','1','3']);
    assert.deepEqual(groupReport(p,'growth_percent','desc').rows.map(r=>r.Product_Group),['ابزار','تاسیسات','فاقد گروه کالا']);
    assert.equal(JSON.stringify(p),original);
});
test('monthly report retains missing amounts in table and export but the chart has no missing bar',()=>{
    const p=data(),r=monthlyReport(p,p.groups[0]);
    assert.match(r.title,/ابزار/);assert.match(r.title,/1405\/02\/15/);
    assert.equal(r.rows[1].Current_Net_Sales_IRR,null);
    assert.equal(comparisonChart(r,'ماه').rows[1].Current_Net_Sales_IRR,'0');
    assert.equal(r.rows[1].Current_Net_Sales_IRR,null);
});
class Element{
    constructor(tag='div',ns=''){this.tag=tag;this.namespaceURI=ns;this.children=[];this.listeners={};this.style={};this.value='';this.textContent='';this.disabled=false;this.hidden=false;this.attrs={}}
    append(...children){this.children.push(...children)}
    replaceChildren(...children){this.children=children}
    addEventListener(name,fn){this.listeners[name]=fn}
    setAttribute(k,v){this.attrs[k]=v}
    get childElementCount(){return this.children.length}
    async fire(name){await this.listeners[name]?.({preventDefault(){}})}
    click(){}
}
let n=0;
async function fixture(responses){
    const ids=['year','key','submit','load','message','result','print','period','comparison','freshness','group','scope-label','kpis','monthly-chart','monthly-table','group-chart','group-table','sort','direction','groups-export','monthly-export'];
    const elements=Object.fromEntries(ids.map(id=>[id,new Element()]));
    const requests=[];
    globalThis.document={getElementById:id=>elements[id.replace('dashboard-','')],createElement:tag=>new Element(tag),createElementNS:(ns,tag)=>new Element(tag,ns)};
    globalThis.fetch=async (url,options)=>{
        requests.push({url,options});
        if(url.includes('/export/'))return {ok:true,blob:async()=>new Blob(['xlsx'])};
        const response=responses.shift();assert.ok(response);
        return {ok:response.status===200,status:response.status,json:async()=>response.body};
    };
    await import('../../app/ui/js/dashboard.js?test='+ ++n);
    elements.key.value='key';
    return {elements,requests};
}
test('load dashboard, switch group and rank groups locally, export selected monthly rows',async()=>{
    const p=data(),{elements:e,requests}=await fixture([{status:200,body:p}]);
    await e.load.fire('submit');
    assert.equal(requests[0].url,'/api/reports/dashboard');
    assert.equal(requests[0].options.headers['x-api-key'],'key');
    assert.equal(e.result.hidden,false);
    assert.equal(e.kpis.children.length,6);
    assert.match(e.period.textContent,/۱۴۰۵/);
    e.group.value='2';await e.group.fire('change');
    assert.match(e['scope-label'].textContent,/تاسیسات/);
    assert.match(e.kpis.children[0].children[1].textContent,/۹٬۰۰۷٬۱۹۹٬۲۵۴٬۷۴۰٬۹۹۳/);
    e.sort.value='growth_percent';e.direction.value='asc';await e.sort.fire('change');
    assert.equal(requests.length,1);
    await e['monthly-export'].fire('click');
    assert.equal(requests[1].url,'/api/reports/export/xlsx');
    assert.match(JSON.parse(requests[1].options.body).title,/تاسیسات/);
    await e['groups-export'].fire('click');
    const exported=JSON.parse(requests[2].options.body);
    assert.equal(exported.rows.length,3);
    assert.equal(exported.rows[0].Product_Group,'تاسیسات');
    e.key.value='other';await e.key.fire('input');
    assert.equal(e.result.hidden,true);
    assert.equal(e.kpis.children.length,0);
});
test('failed dashboard request clears previous results and shows safe status',async()=>{
    const {elements:e,requests}=await fixture([{status:200,body:data()},{status:503,body:{detail:'داده در دسترس نیست'}}]);
    await e.load.fire('submit');
    e.year.value='1404';await e.load.fire('submit');
    assert.equal(requests[1].url,'/api/reports/dashboard?year=1404');
    assert.equal(e.result.hidden,true);
    assert.match(e.message.textContent,/داده در دسترس نیست/);
    assert.equal(e.submit.disabled,false);
});
