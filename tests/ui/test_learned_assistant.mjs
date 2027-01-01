import assert from 'node:assert/strict';
import {test} from 'node:test';
class Element {
    constructor(){this.value='';this.textContent='';this.disabled=false;this.hidden=true;this.children=[];this.listeners={}}
    append(...children){this.children.push(...children)}
    replaceChildren(...children){this.children=children}
    addEventListener(name,fn){this.listeners[name]=fn}
    setAttribute(){}
    get childElementCount(){return this.children.length}
    async fire(name){return this.listeners[name]?.({preventDefault(){}})}
}
const ids=['learned-panel','learned-source','learned-refresh','learned-form','learned-question','learned-send','learned-status','learned-review','learned-output','learned-history-load','learned-history-more','learned-history-items','learned-history-status'];
const date_range={start:'1405/01/01',end:'1405/09/22',days:268,encoding:'jalali_yyyymmdd'};
const raw={label:'فروش خالص',group_label:'ماه، گروه کالا',calculation:'signed_sum',unit:'ریال',source_name:'DWH',table:'sale.Fact_Invoice',catalog_version:1,
    date_range,time_group:'month',group_columns:[{label:'ماه شمسی',kind:'month'},{label:'گروه کالا',kind:'related'}],
    rows:[{groups:[{value:'1405/01'},{value:'ابزار',relation_status:'matched'}],calendar_days:31,value:'9007199254740993.000001',matched_rows:'5',non_null_rows:'5'},
          {groups:[{value:'1405/02'},{value:null,relation_status:'unmatched'}],calendar_days:31,value:null,matched_rows:'1',non_null_rows:'0'}]};
test('admin learned conversation reviews a plan before executing and keeps exact numbers',async()=>{
    const els=Object.fromEntries(ids.map(id=>[id,new Element()]));
    const requests=[];
    globalThis.document={body:{dataset:{authMode:'users',role:'admin'}},getElementById:id=>els[id],createElement:()=>new Element()};
    globalThis.window={location:{replace(){}}};
    const review={source:'DWH',catalog_version:1,metric:'فروش خالص',unit:'ریال',grain:'خط فاکتور',
        formula:'جمع مبلغ منهای برگشت',conditions:['وضعیت ۲ و ۱۱'],
        groupings:[{label:'ماه شمسی',path:'تقویم'},{label:'گروه کالا',path:'کالا'}],
        calendar:{label:'تاریخ شمسی',encoding:'jalali_yyyymmdd',path:'تاریخ',pairs:[{source:'DateID',target:'ID'}]},
        ranges:[date_range],local_tls:true};
    let planCount=0;
    globalThis.fetch=async(url,opts)=>{
        const body=opts.body?JSON.parse(opts.body):null;
        requests.push({url,body});assert.equal(opts.headers['x-reporter-request'],'1');
        let data;
        if(url.endsWith('/sources'))data={sources:[{id:'source1',name:'DWH'}]};
        else if(url.endsWith('/plan')){planCount++;data=planCount===3?{status:'needs_clarification',message:'تاریخ را مشخص کنید.',options:[{metric:'فروش خالص',groupings:['سطح اول گروه‌بندی کالا'],calendars:['تاریخ شمسی']}]}:{status:'needs_confirmation',token:'token'+planCount,review}}
        else if(url.endsWith('/run'))data={status:'ok',report:raw};
        else throw Error(url);
        return {ok:true,json:async()=>data};
    };
    const {learnedTable}=await import('../../app/ui/js/learned-assistant.js?learned-test=1');
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(els['learned-panel'].hidden,false);
    const source=els['learned-source'],q=els['learned-question'],form=els['learned-form'],plan=els['learned-review'];
    assert.equal(source.children[1].textContent,'DWH');
    source.value='source1';await source.fire('change');
    q.value='فروش خالص دوره یادشده';await form.fire('submit');
    assert.deepEqual(requests[1].body,{source_id:'source1',question:q.value});
    assert.equal(requests.length,2);assert.match(plan.children[0].textContent,/بررسی برنامه/);
    const obsolete=plan.children.at(-2);
    q.value='سؤال جدید';await q.fire('input');await obsolete.fire('click');
    assert.equal(requests.length,2);assert.equal(plan.children.length,0);
    await form.fire('submit');
    const confirm=plan.children.at(-2);await confirm.fire('click');
    assert.deepEqual(requests.at(-1).body,{token:'token2'});assert.equal(requests.at(-1).url,'/api/assistant/learned/run');
    assert.equal(confirm.disabled,true);assert.match(els['learned-status'].textContent,/اجرا شد/);
    assert.ok(els['learned-output'].children.length>3);
    await confirm.fire('click');assert.equal(requests.length,4);
    const report=learnedTable(raw);
    assert.equal(report.rows[0]['فروش خالص (ریال)'],'9007199254740993.000001');
    assert.equal(report.rows[1]['گروه کالا'],'بدون تطبیق در جدول مقصد');
    assert.equal(report.rows[1]['فروش خالص (ریال)'],null);
    assert.equal(report.column_metadata.find(c=>c.name==='روز تقویمی ماه').chart,false);
    assert.equal(report.column_metadata.find(c=>c.name==='ردیف مشمول').chart,false);
    assert.equal(report.column_metadata.find(c=>c.name==='فروش خالص (ریال)').unit,'ریال');
    const total=learnedTable({...raw,group_label:null,time_group:null,group_columns:[],rows:[{value:'7',matched_rows:'10',non_null_rows:'10'}]});
    assert.equal(total.chart,'none');
    const grouped=learnedTable({...raw,group_label:'گروه کالا',time_group:null,group_columns:[],
        rows:[{group:'ابزار',value:'7',matched_rows:'10',non_null_rows:'10'}]});
    // Render a real chart in the DOM mock; only one measure gets a legend.
    els['learned-output'].style={};
    const originalCreate=document.createElement;
    document.createElement=()=>Object.assign(originalCreate(),{style:{}});
    document.createElementNS=(_ns,_tag)=>Object.assign(document.createElement(),{namespaceURI:'http://www.w3.org/2000/svg'});
    const {chart}=await import('../../app/ui/js/charts.js?v=20270101-learned2');
    const rendered=chart(grouped);
    assert.equal(rendered.children[0].children.length,1);
    assert.match(rendered.children[0].children[0].textContent,/فروش خالص/);
    assert.equal(chart(total),null);
    const {filterReport}=await import('../../app/ui/js/report-view.js?v=20261218-view1');
    assert.equal(filterReport(report,{numericColumn:'فروش خالص (ریال)',min:'9007199254740993.000001'}).report.rows.length,1);
    await form.fire('submit');assert.match(els['learned-status'].textContent,/تاریخ/);
    assert.equal(plan.children.length,1);
    assert.match(plan.children[0].children[2].textContent,/سطح اول گروه‌بندی کالا/);
});

test('analyst and legacy do not initialize pilot UI',async()=>{
    for(const [mode,role] of [['users','analyst'],['legacy','legacy']]){
        const els=Object.fromEntries(ids.map(id=>[id,new Element()]));
        globalThis.document={body:{dataset:{authMode:mode,role}},getElementById:id=>els[id],createElement:()=>new Element()};
        globalThis.fetch=async()=>{throw Error('unexpected request')};
        await import('../../app/ui/js/learned-assistant.js?role='+role);
        assert.equal(els['learned-panel'].hidden,true);
    }
});

test('learned history opens stored report and replays only after confirmation',async()=>{
    const els=Object.fromEntries(ids.map(id=>[id,new Element()]));
    const requests=[];
    globalThis.document={body:{dataset:{authMode:'users',role:'admin'}},getElementById:id=>els[id],createElement:()=>new Element()};
    globalThis.window={location:{replace(){}}};
    const item={id:4,title:'فروش خالص',question:'گزارش ذخیره‌شده',created_at:'2027-01-01T12:00:00+00:00',row_count:2,can_rerun:true};
    const review={source:'DWH',catalog_version:1,metric:'فروش خالص',unit:'ریال',grain:'خط فاکتور',formula:'جمع',conditions:[],
        groupings:[],calendar:{label:'تاریخ شمسی',encoding:'jalali_yyyymmdd',path:'تاریخ',pairs:[]},ranges:[date_range],planning_model:'saved_plan'};
    globalThis.fetch=async(url,opts)=>{
        requests.push({url,method:opts.method});
        let data;
        if(url.endsWith('/sources'))data={sources:[]};
        else if(url.includes('/history?'))data={items:[item],next_before_id:null};
        else if(url.endsWith('/4/open'))data={report:raw};
        else if(url.endsWith('/4/replan'))data={status:'needs_confirmation',token:'new-token',review};
        else if(url.endsWith('/run'))data={status:'ok',report:raw,history_storage:{status:'saved',id:5}};
        else throw Error(url);
        return {ok:true,json:async()=>data};
    };
    await import('../../app/ui/js/learned-assistant.js?archive-test=1');
    await new Promise(resolve=>setImmediate(resolve));
    await els['learned-history-load'].fire('click');
    const card=els['learned-history-items'].children[0];
    await card.children.at(-3).fire('click');
    assert.match(els['learned-status'].textContent,/دوباره خوانده نشد/);
    assert.equal(requests.filter(r=>r.url.endsWith('/run')).length,0);
    assert.match(els['learned-output'].children[2].textContent,/نسخه ذخیره‌شده/);
    await card.children.at(-2).fire('click');
    assert.equal(requests.at(-1).url,'/api/assistant/learned/history/4/replan');
    assert.equal(requests.filter(r=>r.url.endsWith('/run')).length,0);
    await els['learned-review'].children.at(-2).fire('click');
    assert.equal(requests.at(-1).url,'/api/assistant/learned/run');
    assert.match(els['learned-status'].textContent,/ذخیره شد/);
});
