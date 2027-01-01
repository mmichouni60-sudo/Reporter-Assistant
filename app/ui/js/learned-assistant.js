import {accountRequest,userMode} from './auth.js?v=20261220-users1';
import {node} from './tables.js';
import {exportControls} from './export.js?v=20270101-learned3';
import {createReportView} from './view-controls.js?v=20270101-learned2';

const el=id=>document.getElementById(id);
const period=r=>r.start+' تا '+r.end;
const calendarName=r=>r.encoding==='jalali_yyyymmdd'?'شمسی':'میلادی';

// Keep the old conversation and archives independent of this admin pilot.
export function learnedTable(report){
    const axes=report.group_columns||[];
    const columns=[],column_metadata=[];
    const add=(name,kind='unknown',unit=null,chart=true)=>{
        let key=name,i=2;
        while(columns.includes(key))key=name+' ('+(i++)+')';
        columns.push(key);column_metadata.push({name:key,kind,unit,chart});return key;
    };
    const groupNames=axes.length?axes.map(a=>add(a.label)):[add(report.group_label||'محدوده')];
    const monthly=report.time_group==='month';
    const days=monthly?add(axes.length?'روز تقویمی ماه':'روز در بازه','quantity','روز',false):null;
    const comparing=!!report.comparison_range;
    const suffix=report.unit?' ('+report.unit+')':'';
    const base=add(report.label+(comparing?' مبنا':'')+suffix,'quantity',report.unit||null);
    const current=comparing?add(report.label+' دوره دوم'+suffix,'quantity',report.unit||null):null;
    const delta=comparing?add('تغییر'+suffix,'quantity',report.unit||null,false):null;
    const growth=comparing?add('درصد رشد','percentage','%',false):null;
    const count=add(comparing?'ردیف مبنا':'ردیف مشمول','quantity','ردیف',false);
    const count2=comparing?add('ردیف دوره دوم','quantity','ردیف',false):null;
    const hasValue=report.calculation!=='count_rows';
    const nonnull=hasValue?add(comparing?'غیرتهی مبنا':'ردیف با مقدار غیرتهی','quantity','ردیف',false):null;
    const nonnull2=hasValue&&comparing?add('غیرتهی دوره دوم','quantity','ردیف',false):null;
    function value(group,related){
        return group.relation_status==='unmatched'?'بدون تطبیق در جدول مقصد'
            :group.value===null?(related?'مقدار دسته‌بندی تهی در مقصد':'بدون مقدار'):group.value;
    }
    const rows=report.rows.map(r=>{
        const o=Object.create(null);
        if(axes.length)axes.forEach((a,i)=>o[groupNames[i]]=value(r.groups[i],a.kind==='related'));
        else o[groupNames[0]]=report.group_label?value({value:r.group,relation_status:r.relation_status},!!report.related_table):'کل';
        if(days)o[days]=String(r.calendar_days);
        o[base]=r.value;o[count]=r.matched_rows;
        if(hasValue)o[nonnull]=r.non_null_rows;
        if(comparing){
            o[current]=r.comparison_value;o[delta]=r.change;o[growth]=r.growth_percent;
            o[count2]=r.comparison_matched_rows;
            if(hasValue)o[nonnull2]=r.comparison_non_null_rows;
        }
        return o;
    });
    return {title:report.label+' | '+(report.group_label?'به تفکیک '+report.group_label:'جمع کل'),
        chart:report.group_label?'table':'none',columns,column_metadata,rows,row_count:rows.length,truncated:false};
}

export function initLearned(){
    const panel=el('learned-panel');
    if(!panel||!userMode()||document.body.dataset.role!=='admin')return;
    panel.hidden=false;
    const select=el('learned-source'),refresh=el('learned-refresh'),form=el('learned-form'),q=el('learned-question');
    const send=el('learned-send'),message=el('learned-status'),review=el('learned-review'),output=el('learned-output');
    const historyLoad=el('learned-history-load'),historyMore=el('learned-history-more'),historyItems=el('learned-history-items'),historyStatus=el('learned-history-status');
    let busy=false,active=null,cursor=null;
    const option=(id,name)=>{const opt=node('option',name);opt.value=id;return opt};
    function controls(){
        select.disabled=refresh.disabled=q.disabled=busy;
        send.disabled=busy||!select.value;
        if(historyLoad)historyLoad.disabled=historyMore.disabled=busy;
    }
    function clear(){
        active=null;review.replaceChildren();output.replaceChildren();message.textContent='';
    }
    async function load(){
        if(busy)return;
        clear();busy=true;controls();
        try{
            const data=await accountRequest('/api/assistant/learned/sources');
            select.replaceChildren(option('','منبع را انتخاب کنید'),...data.sources.map(s=>option(s.id,s.name)));
            select.value='';
            message.textContent=data.sources.length?'منبع را انتخاب و سؤال را با بازه دقیق وارد کنید.':'منبع فعال با آزمون موفق و شاخص تأییدشده یافت نشد.';
        }catch(err){select.replaceChildren(option('','منبع در دسترس نیست'));select.value='';message.textContent=err.message}
        finally{busy=false;controls()}
    }
    function renderReport(raw,archived=false){
        const report=learnedTable(raw);
        const stamp=node('p',raw.source_name+' | '+raw.table+' | نسخه '+raw.catalog_version+' | '+calendarName(raw.date_range)+' '+period(raw.date_range)+' ('+raw.date_range.days+' روز)');
        output.replaceChildren(node('h3',report.title),stamp);
        const executed=raw.executed_at?new Intl.DateTimeFormat('fa-IR-u-ca-persian',{dateStyle:'short',timeStyle:'medium',timeZone:'Asia/Tehran'}).format(new Date(raw.executed_at*1000)):'نامشخص';
        output.append(node('p',(archived?'نسخه ذخیره‌شده؛ بدون اجرای دوباره | ':'')+'زمان اجرای گزارش: '+executed));
        if(raw.comparison_range){
            const d=raw.comparison_range;
            output.append(node('p','دوره دوم: '+period(d)+' ('+d.days+' روز)'));
            if(!d.equal_days||d.overlap)output.append(node('p',(!d.equal_days?'طول دوره‌ها برابر نیست. ':'')+(d.overlap?'دو دوره هم‌پوشانی دارند.':'')));
        }
        const warn=node('p','تازگی و کامل بودن داده‌های منبع تأیید نشده است.'+(raw.local_tls_test?' اتصال آزمایشی بدون اعتبارسنجی گواهی.':''));
        warn.className='warning';output.append(warn);
        const view=createReportView(report);
        const context=stamp.textContent+' | زمان اجرای گزارش: '+executed+(archived?' | نسخه ذخیره‌شده':'')+
            (raw.comparison_range?' | دوره دوم: '+period(raw.comparison_range)+' ('+raw.comparison_range.days+' روز)':'');
        output.append(exportControls(report,()=> 'session',output,()=>({...view.current(),source_context:context,
            data_freshness:{warning:warn.textContent+(raw.comparison_range?(!raw.comparison_range.equal_days?' طول دوره‌ها برابر نیست.':'')+(raw.comparison_range.overlap?' دو دوره هم‌پوشانی دارند.':''):'')}}),{path:'/api/assistant/learned/export/xlsx',filename:'learned-report.xlsx',learned:true}),view.controls,view.content);
        output.append(node('p','— یعنی مقدار قابل محاسبه وجود ندارد؛ شمارش ردیف‌ها وابسته به دانه‌بندی شاخص است. گروه‌های بدون تطبیق حذف نمی‌شوند.'));
        if(raw.time_group==='month'&&raw.group_columns?.length)output.append(node('p','روزهای ماه برای هر ترکیب تکرار می‌شوند؛ بین گروه‌ها جمع نکنید. ترکیب بدون فعالیت ساخته نمی‌شود.'));
        if(raw.comparison_range)output.append(node('p','رشد فقط برای مبنای مثبت و وجود مقدار عددی هر دو دوره محاسبه می‌شود.'));
        if(raw.calculation==='count_distinct')output.append(node('p','شمارش متمایز هر گروه مستقل است و الزاماً جمع‌پذیر نیست.'));
    }
    async function loadHistory(reset=true){
        if(busy||!historyItems||(!reset&&cursor===null))return;
        busy=true;controls();
        try{
            const data=await accountRequest('/api/assistant/learned/history?limit=25'+(reset?'':'&before_id='+cursor));
            if(reset)historyItems.replaceChildren();
            for(const item of data.items){
                const card=node('div');
                card.append(node('strong',item.title),node('p',item.question),
                    node('p',new Intl.DateTimeFormat('fa-IR-u-ca-persian',{dateStyle:'short',timeStyle:'medium',timeZone:'Asia/Tehran'}).format(new Date(item.created_at))+' | '+item.row_count+' ردیف'));
                const open=node('button','مشاهده گزارش ذخیره‌شده'),rerun=node('button','برنامه اجرای مجدد'),remove=node('button','حذف');
                open.type=rerun.type=remove.type='button';rerun.disabled=!item.can_rerun;
                open.addEventListener('click',async()=>{
                    if(busy)return;clear();busy=true;controls();
                    try{
                        const entry=await accountRequest('/api/assistant/learned/history/'+item.id+'/open',{method:'POST'});
                        renderReport(entry.report,true);message.textContent='گزارش ذخیره‌شده باز شد؛ داده دوباره خوانده نشد.';
                    }catch(err){message.textContent=err.message}finally{busy=false;controls()}
                });
                rerun.addEventListener('click',async()=>{
                    if(busy)return;clear();busy=true;controls();
                    try{
                        const result=await accountRequest('/api/assistant/learned/history/'+item.id+'/replan',{method:'POST'});
                        active=result.token;renderReview(result);message.textContent='برنامه ذخیره‌شده دوباره اعتبارسنجی شد؛ تاریخ‌ها ثابت‌اند. پس از بررسی تأیید کنید.';
                    }catch(err){message.textContent=err.message}finally{busy=false;controls()}
                });
                remove.addEventListener('click',async()=>{
                    if(busy||!window.confirm('این نسخه ذخیره‌شده حذف شود؟'))return;
                    busy=true;controls();
                    try{await accountRequest('/api/assistant/learned/history/'+item.id,{method:'DELETE'});card.remove();historyStatus.textContent='گزارش حذف شد.'}
                    catch(err){historyStatus.textContent=err.message}finally{busy=false;controls()}
                });
                card.append(open,rerun,remove);historyItems.append(card);
            }
            cursor=data.next_before_id;historyMore.hidden=cursor===null;
            historyStatus.textContent=data.items.length?'تاریخچه به‌روز شد.':'گزارشی در این صفحه وجود ندارد.';
        }catch(err){historyStatus.textContent=err.message}finally{busy=false;controls()}
    }
    function renderReview(data){
        const r=data.review;
        review.append(node('h3','بررسی برنامه پیشنهادی'),
            node('p',r.source+(r.table?' | '+r.table:'')+' | نسخه کاتالوگ '+r.catalog_version+' | '+r.metric+' ('+r.unit+')'),
            node('p','دانه‌بندی: '+r.grain),node('p','محاسبه: '+r.formula));
        if(r.conditions.length)review.append(node('p','شرط‌های ثابت شاخص: '+r.conditions.join('؛ ')));
        if(r.null_policy)review.append(node('p',r.null_policy));
        if(r.planning_model==='saved_plan')review.append(node('p','برنامه ذخیره‌شده با دانش فعلی اعتبارسنجی شد؛ سؤال برای AI ارسال نشد.'));
        if(r.planning_model==='local_dictionary')review.append(node('p','برنامه با تطبیق محلی دانش تأییدشده تهیه شد؛ این سؤال برای AI ارسال نشد.'));
        review.append(node('p','تفکیک: '+(r.groupings.map(a=>a.label+' — '+a.path).join(' | ')||'بدون تفکیک')),
            node('p','تقویم '+calendarName(r.calendar)+': '+r.calendar.label+' | '+r.calendar.path+' | '+r.calendar.pairs.map(p=>p.source+' → '+p.target).join('، ')),
            node('p',r.ranges.map((d,i)=>(r.ranges.length===2?(i===0?'مبنا: ':'دوره دوم: '):'بازه: ')+period(d)).join(' | ')));
        const w=node('p','فقط همین شاخص، تفکیک‌ها و بازه‌ها اجرا می‌شوند؛ اگر شرط موردنظر در برنامه نیست، اجرا نکنید. اعتبار برنامه ۵ دقیقه است.');
        w.className='warning';review.append(w);
        if(r.local_tls){const tls=node('p','اتصال آزمایشی محلی بدون اعتبارسنجی گواهی؛ مناسب بهره‌برداری نیست.');tls.className='warning';review.append(tls)}
        const confirm=node('button','تأیید و اجرای گزارش');confirm.type='button';
        const cancel=node('button','انصراف');cancel.type='button';
        cancel.addEventListener('click',()=>{if(!busy)clear()});
        confirm.addEventListener('click',async()=>{
            if(busy||active!==data.token)return;
            busy=true;controls();confirm.disabled=cancel.disabled=true;output.replaceChildren();
            message.textContent='در حال اجرای گزارش از منبع داده...';
            try{
                const result=await accountRequest('/api/assistant/learned/run',{method:'POST',body:{token:data.token}});
                if(result.status!=='ok')throw Error('گزارش قابل ارائه نیست.');
                renderReport(result.report);
                message.textContent='گزارش از دانش تأییدشده اجرا شد.'+
                    (result.history_storage?.status==='saved'?' در تاریخچه منابع نیز ذخیره شد.':' تاریخچه ذخیره نشد.');
            }catch(err){message.textContent=err.message}
            finally{active=null;busy=false;controls();confirm.disabled=true;cancel.disabled=false}
        });
        review.append(confirm,cancel);
    }
    form.addEventListener('submit',async e=>{
        e.preventDefault();
        if(busy)return;
        const question=q.value.trim(),source_id=select.value;
        if(!source_id||question.length<5){message.textContent='منبع و سؤال را وارد کنید.';return}
        clear();busy=true;controls();message.textContent='در حال انتخاب شاخص و تفکیک از دانش تأییدشده...';
        try{
            const result=await accountRequest('/api/assistant/learned/plan',{method:'POST',body:{source_id,question}});
            if(result.status==='needs_confirmation'){active=result.token;renderReview(result);message.textContent='برنامه پیشنهادی را بررسی کنید.'}
            else {
                message.textContent=result.message||'برنامه قابل اجرا یافت نشد.';
                if(result.options?.length){
                    const details=node('details'),summary=node('summary','عنوان‌های قابل استفاده در این منبع');
                    details.append(summary);details.open=true;
                    for(const item of result.options){
                        details.append(node('h4',item.metric),
                            node('p','تفکیک‌ها: '+(item.groupings.join(' | ')||'بدون تفکیک')),
                            node('p','تقویم: '+item.calendars.join(' | ')));
                    }
                    review.append(details);
                }
            }
        }catch(err){message.textContent=err.message}
        finally{busy=false;controls()}
    });
    q.addEventListener('input',clear);select.addEventListener('change',()=>{clear();controls()});
    refresh.addEventListener('click',load);
    historyLoad?.addEventListener('click',()=>loadHistory(true));
    historyMore?.addEventListener('click',()=>loadHistory(false));
    controls();
    void load();
}
initLearned();
