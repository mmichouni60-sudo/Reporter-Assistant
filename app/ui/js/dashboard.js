import {credential,userMode,authFetch,authHeaders,setupAccountMenu} from './auth.js?v=20261220-users1';
import {node,table} from './tables.js';
import {chart} from './charts.js';
import {decimal,digits} from './format.js';
import {showFreshness} from './freshness.js';
import {dateLabel,monthlyReport,groupReport,comparisonChart} from './dashboard-model.js?v=20261218-dashboard1';
const el=id=>document.getElementById('dashboard-'+id);
setupAccountMenu();
let payload=null, monthly=null, grouped=null, busy=false, generation=0;
const money=v=>v==null?'—':decimal(v);
const percent=v=>v==null?'—':decimal(v)+'٪';

function card(label,value,foot,kind='amount',highlight=false){
    const c=node('div');c.className='dashboard-kpi'+(highlight?' primary':'');
    const name=node('div',label);name.className='metric-name';
    const strong=node('strong',kind==='percent'?percent(value):money(value));
    if((kind==='percent'||kind==='change')&&value!=null){
        const n=Number(value);strong.className=n>0?'positive':n<0?'negative':'';
    }
    c.append(name,strong,node('small',foot));return c;
}
function currentScope(){
    return payload.groups.find(g=>g.id===el('group').value)||payload.overview;
}
function displayChart(target, report, dimension, limit=Infinity){
    const plotted=report.rows.slice(0,limit);
    const rendered=plotted.some(r=>r.Previous_Net_Sales_IRR!=null||r.Current_Net_Sales_IRR!=null) ? chart(comparisonChart(report,dimension,limit)) : null;
    target.replaceChildren();
    if(rendered){
        target.append(rendered);
        const caption=node('p','ستون بدون ارتفاع می‌تواند به معنی صفر یا نبود ردیف ثبت‌شده باشد؛ مقدار دقیق در جدول.');caption.className='dashboard-note';target.append(caption);
    }else target.append(node('p','داده‌ای برای رسم نمودار وجود ندارد.'));
}
function showScope(){
    if(!payload)return;
    const scope=currentScope(), a=scope.current,b=scope.previous;
    el('scope-label').textContent=scope.name?'نمای شاخص‌ها و روند ماهانه: '+scope.name:'نمای شاخص‌ها و روند ماهانه: همه گروه‌ها';
    el('kpis').replaceChildren(
        card('فروش خالص دوره جاری',a.net_sales,'ریال | '+digits(a.line_count)+' ردیف فروش و مرجوعی','amount',true),
        card('فروش خالص دوره مشابه قبل',b.net_sales,'ریال | '+digits(b.line_count)+' ردیف فروش و مرجوعی'),
        card('رشد نسبت به دوره مشابه',scope.growth_percent,'رشد فقط با مبنای مثبت','percent',true),
        card('تغییر مبلغ فروش',scope.change_amount,'ریال','change'),
        card('فروش ناخالص دوره جاری',a.gross_sales,'ریال'),
        card('مرجوعی دوره جاری',a.return_amount,'ریال | نسبت به فروش ناخالص: '+percent(a.return_rate_percent)),
    );
    monthly=monthlyReport(payload,scope);
    displayChart(el('monthly-chart'),monthly,'ماه');
    el('monthly-table').replaceChildren(table(monthly));
}
function showGroups(){
    if(!payload)return;
    grouped=groupReport(payload,el('sort').value,el('direction').value);
    const top=grouped.rows.length>10;
    const chartData={...grouped,rows:grouped.rows.slice(0,10)};
    displayChart(el('group-chart'),chartData,'Product_Group');
    const caption=node('p',digits(grouped.rows.length)+' گروه کالا'+(top?' | نمودار ۱۰ گروه نخست بر اساس ترتیب جدول':'')+
        (grouped.rows.length>200?' | خروجی Excel گروه‌ها برای بیش از ۲۰۰ گروه در این نسخه در دسترس نیست.':''));
    caption.className='dashboard-table-caption';
    el('group-table').replaceChildren(caption,table(grouped));
    el('groups-export').disabled=grouped.rows.length>200||busy;
}
function clear(){
    payload=monthly=grouped=null;
    el('result').hidden=true;el('print').hidden=true;
    for(const id of ['kpis','monthly-chart','monthly-table','group-chart','group-table'])el(id).replaceChildren();
    el('group').replaceChildren();el('period').textContent=el('comparison').textContent=el('freshness').textContent='';
}
function render(data){
    payload=data;
    const {current,previous,equal_days,leap_day_clamped}=data.periods;
    el('period').textContent='دوره جاری: '+digits(dateLabel(current.start))+' تا '+digits(dateLabel(current.end))+' ('+digits(current.days)+' روز)';
    el('comparison').textContent='دوره مشابه سال قبل: '+digits(dateLabel(previous.start))+' تا '+digits(dateLabel(previous.end))+' ('+digits(previous.days)+' روز)'
        + (!equal_days?' — تعداد روزهای دو بازه متفاوت است.':'')+(leap_day_clamped?' آخر اسفند بر اساس تقویم تنظیم شد.':'');
    showFreshness(el('freshness'),data.data_freshness);
    const all=node('option','همه گروه‌ها');all.value='';
    el('group').replaceChildren(all,...data.groups.map(g=>{const o=node('option',g.name);o.value=g.id;return o}));
    el('group').value='';el('sort').value='current';el('direction').value='desc';
    showScope();showGroups();
    el('result').hidden=false;el('print').hidden=false;
    const empty=data.overview.current.line_count===0&&data.overview.previous.line_count===0;
    el('message').textContent=empty?'در بازه‌های انتخابی ردیف فروش ثبت‌شده‌ای یافت نشد.':'داشبورد سال '+digits(data.year)+' دریافت شد.';
}
el('key').addEventListener('input',()=>{
    generation++;clear();el('message').textContent='برای مشاهده اطلاعات، دوباره داشبورد را دریافت کنید.';
});
el('group').addEventListener('change',showScope);
el('sort').addEventListener('change',showGroups);
el('direction').addEventListener('change',showGroups);
el('load').addEventListener('submit',async e=>{
    e.preventDefault();if(busy)return;
    const key=credential(el('key')), value=el('year').value.trim(), year=Number(value);
    if(!key||(value&&(!Number.isInteger(year)||year<1300||year>1600))){
        el('message').textContent=userMode()?'سال شمسی معتبر وارد کنید.':'سال شمسی معتبر و کلید API را وارد کنید.';return;
    }
    const token=++generation;busy=true;clear();
    const controls=['submit','key','year'].map(el);controls.forEach(c=>c.disabled=true);
    el('message').textContent='در حال دریافت اطلاعات فروش...';
    try{
        const response=await authFetch('/api/reports/dashboard'+(value?'?year='+year:''),{headers:authHeaders(key),cache:'no-store'});
        const body=await response.json();
        if(!response.ok)throw Error(response.status===401?(userMode()?'نشست کاربری معتبر نیست.':'کلید API معتبر نیست.'):typeof body.detail==='string'?body.detail:'دریافت داشبورد ناموفق بود.');
        if(token!==generation)return;
        render(body);
    }catch(error){
        if(token===generation){clear();el('message').textContent=error.message||'دریافت داشبورد ناموفق بود.'}
    }finally{
        busy=false;controls.forEach(c=>c.disabled=false);
        if(payload)el('groups-export').disabled=grouped.rows.length>200;
    }
});
async function exportTable(report,button){
    if(!report||report.rows.length>200||button.disabled)return;
    const token=generation;button.disabled=true;
    try{
        const response=await authFetch('/api/reports/export/xlsx',{method:'POST',headers:authHeaders(credential(el('key')),{'Content-Type':'application/json'}),body:JSON.stringify(report)});
        if(!response.ok)throw Error('خروجی Excel ناموفق بود.');
        const blob=await response.blob();
        if(token!==generation)return;
        const url=URL.createObjectURL(blob),a=node('a');
        a.href=url;a.download='dashboard.xlsx';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
        el('message').textContent='فایل Excel آماده شد.';
    }catch(error){if(token===generation)el('message').textContent=error.message}
    finally{button.disabled=button===el('groups-export')&&!!grouped&&grouped.rows.length>200}
}
el('monthly-export').addEventListener('click',()=>exportTable(monthly,el('monthly-export')));
el('groups-export').addEventListener('click',()=>exportTable(grouped,el('groups-export')));
el('print').addEventListener('click',()=>{if(payload)window.print()});
