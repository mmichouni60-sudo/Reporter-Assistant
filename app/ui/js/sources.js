import {accountRequest, setupAccountMenu} from './auth.js?v=20261220-users1';
import {node} from './tables.js';
setupAccountMenu();
const el=id=>document.getElementById(id);
const fields=['name','server','port','database','username','schemas'];
const date=new Intl.DateTimeFormat('fa-IR-u-ca-persian',{dateStyle:'short',timeStyle:'short',timeZone:'Asia/Tehran'});
let selected=null,busy=false,keyReady=false,allowTls=false;
let catalogSource=null,catalogSnapshots=[],catalogOffset=0,catalogFilters={};
let relationOffset=0,relationFilters={};
let semanticObjectNo=null,semanticTarget=null;
let metricObjectNo=null,metricData=null,metricTarget=null;
const pageSize=50;
function reset(){
    selected=null;el('source-form').reset();el('password').required=true;el('password').placeholder='';
    el('form-title').textContent='ثبت منبع داده جدید';el('save').textContent='ثبت منبع';el('cancel').hidden=true;
}
function edit(source){
    if(busy)return;
    selected=source.id;
    for(const field of fields)el(field).value=field==='schemas'?source.schemas.join(', '):source[field];
    el('enabled').checked=source.enabled;el('trust').checked=source.trust_server_certificate;
    el('password').value='';el('password').required=false;el('password').placeholder='خالی = بدون تغییر';
    el('form-title').textContent='ویرایش منبع: '+source.name;el('save').textContent='ذخیره تغییرات';el('cancel').hidden=false;
    el('source-form').scrollIntoView({block:'nearest'});
}
async function refresh(){
    const result=await accountRequest('/api/data-sources');
    keyReady=result.key_initialized;allowTls=result.allow_untrusted_tls;
    el('current-source').textContent=result.current.configured?result.current.server+' | '+result.current.database:'تنظیمات اتصال فعلی کامل نیست.';
    el('source-key').textContent=keyReady?'کلید رمزگذاری منابع موجود است.':'کلید رمزگذاری آماده نیست؛ مدیر نصب باید دستور init-key را روی سرور اجرا کند.';
    el('tls-option').hidden=!allowTls;
    catalogSource=null;el('catalog-section').hidden=true;el('relation-section').hidden=true;hideSemantics();hideMetrics();
    const list=el('source-list');list.replaceChildren();
    for(const source of result.sources){
        const tr=node('tr'),actions=node('td'),editButton=node('button','ویرایش'),test=node('button','آزمون اتصال'),catalog=node('button','کاتالوگ');
        editButton.type=test.type=catalog.type='button';test.disabled=!source.enabled;
        editButton.addEventListener('click',()=>edit(source));
        test.addEventListener('click',()=>run(async()=>{
            const checked=await accountRequest('/api/data-sources/'+encodeURIComponent(source.id)+'/test',{method:'POST'});
            await refresh();
            return checked.last_test_status==='connected'?'اتصال موفق بود.':'اتصال ناموفق؛ سرور، پورت، حساب SQL و گواهی TLS را بررسی کنید.';
        }));
        catalog.addEventListener('click',()=>run(()=>openCatalog(source),el('catalog-status')));
        actions.append(editButton,test,catalog);
        const tested=source.last_test_status?(source.last_test_status==='connected'?'موفق':'ناموفق')+' | '+date.format(new Date(source.last_test_at*1000)):'آزمون نشده';
        for(const value of [source.name,source.server+':'+source.port,source.database,source.schemas.join(', '),source.enabled?'فعال':'غیرفعال',tested])tr.append(node('td',value));
        tr.append(actions);list.append(tr);
    }
}
async function run(action,status=el('source-status')){
    if(busy)return;busy=true;el('save').disabled=true;el('refresh').disabled=true;status.textContent='در حال پردازش...';
    for(const id of ['catalog-version','catalog-schema','catalog-kind','catalog-query','catalog-filter-submit','relation-origin','relation-decision','relation-query','relation-filter-submit'])el(id).disabled=true;
    try{status.textContent=await action()||'فهرست به‌روز شد.'}
    catch(err){status.textContent=err.message}
    finally{busy=false;el('save').disabled=!keyReady;el('refresh').disabled=false;
        for(const id of ['catalog-version','catalog-schema','catalog-kind','catalog-query','catalog-filter-submit','relation-origin','relation-decision','relation-query','relation-filter-submit'])el(id).disabled=false}
}
el('refresh').addEventListener('click',()=>run(refresh));
el('cancel').addEventListener('click',()=>{if(!busy)reset()});
el('source-form').addEventListener('submit',e=>{
    e.preventDefault();
    return run(async()=>{
        const body=Object.fromEntries(fields.map(f=>[f,el(f).value]));
        body.port=Number(body.port);body.schemas=body.schemas.split(/[,،]/).map(s=>s.trim()).filter(Boolean);
        body.enabled=el('enabled').checked;body.trust_server_certificate=allowTls&&el('trust').checked;
        body.password=el('password').value||null;el('password').value='';
        await accountRequest('/api/data-sources'+(selected?'/'+encodeURIComponent(selected):''),{method:selected?'PUT':'POST',body});
        reset();await refresh();return 'منبع ثبت شد. برای بررسی، آزمون اتصال را اجرا کنید.';
    });
});
const catalogBase=()=>'/api/data-sources/'+encodeURIComponent(catalogSource.id)+'/catalog';
const versionPath=()=>catalogBase()+'/'+encodeURIComponent(el('catalog-version').value);
const formattedDate=value=>date.format(new Date(value*1000));
function option(value,label){const item=node('option',label);item.value=value;return item}
function textRow(parent,text){parent.append(node('p',text))}
async function openCatalog(source){
    catalogSource=source;el('catalog-source-name').textContent=source.name;
    el('catalog-section').hidden=false;el('catalog-content').hidden=true;el('catalog-detail').hidden=true;el('relation-section').hidden=true;hideSemantics();hideMetrics();
    const canScan=source.enabled&&keyReady&&source.last_test_status==='connected'&&(!source.trust_server_certificate||allowTls);
    el('catalog-scan').disabled=!canScan;
    el('catalog-scan-hint').textContent=canScan?'برای ایجاد یا به‌روزرسانی کاتالوگ اسکن را اجرا کنید.':'برای اسکن، منبع فعال، کلید موجود، آزمون اتصال موفق و سیاست TLS معتبر لازم است.';
    el('catalog-section').scrollIntoView({block:'start'});
    return loadVersions();
}
async function loadVersions(preferred){
    const data=await accountRequest(catalogBase());
    catalogSnapshots=data.snapshots;
    const versions=el('catalog-version');versions.replaceChildren();
    for(const s of catalogSnapshots)versions.append(option(s.id,'نسخه '+s.version+' | '+formattedDate(s.checked_at)+(s.stale?' | تنظیمات قدیمی':'')));
    el('catalog-content').hidden=!catalogSnapshots.length;
    if(!catalogSnapshots.length)return 'هنوز اسکن ذخیره نشده است.';
    versions.value=catalogSnapshots.some(s=>s.id===preferred)?preferred:catalogSnapshots[0].id;
    await selectVersion();
    return 'کاتالوگ آماده مشاهده است.';
}
function showSummary(s){
    el('catalog-summary').textContent='جداول: '+s.table_count.toLocaleString('fa-IR')+' | Viewها: '+s.view_count.toLocaleString('fa-IR')+' | ستون‌ها: '+s.column_count.toLocaleString('fa-IR')+' | کلید اصلی: '+s.primary_key_count.toLocaleString('fa-IR')+' | کلید یکتا: '+s.unique_key_count.toLocaleString('fa-IR')+' | کلید خارجی: '+s.foreign_key_count.toLocaleString('fa-IR')+' | آخرین بررسی: '+formattedDate(s.checked_at);
    const warnings=[];
    if(s.stale)warnings.push('این نسخه مربوط به تنظیمات قدیمی منبع است. برای استفاده آینده اسکن مجدد لازم است.');
    if(s.unresolved_schemas.length)warnings.push('Schema یافت‌نشده یا غیرقابل‌مشاهده: '+s.unresolved_schemas.join(', '));
    if(!s.object_count)warnings.push('هیچ جدول یا View قابل مشاهده‌ای یافت نشد؛ مجوز و Schemaها را بررسی کنید.');
    el('catalog-warning').textContent=warnings.join(' | ');
}
async function selectVersion(){
    el('relation-section').hidden=true;hideSemantics();hideMetrics();el('semantic-generation-status').textContent='';
    const s=catalogSnapshots.find(s=>s.id===el('catalog-version').value);
    if(!s)return;
    const schemas=el('catalog-schema');schemas.replaceChildren(option('','همه'));
    for(const schema of s.resolved_schemas)schemas.append(option(schema,schema));
    schemas.value='';el('catalog-kind').value='';el('catalog-query').value='';
    catalogOffset=0;catalogFilters={};
    showSummary(s);el('semantic-generate').disabled=s.stale||!catalogSource.enabled||s.id!==catalogSnapshots[0]?.id;await loadObjects();
}
async function loadObjects(){
    hideSemantics();hideMetrics();el('catalog-detail').hidden=true;el('catalog-objects').replaceChildren();
    el('catalog-prev').disabled=el('catalog-next').disabled=true;el('catalog-pagination').textContent='';
    const params=new URLSearchParams({...catalogFilters,offset:String(catalogOffset),limit:String(pageSize)});
    const data=await accountRequest(versionPath()+'/objects?'+params);
    showSummary(data.snapshot);
    const list=el('catalog-objects');list.replaceChildren();
    for(const o of data.objects){
        const tr=node('tr'),actions=node('td'),detail=node('button','ستون‌ها و کلیدها');detail.type='button';
        detail.addEventListener('click',()=>run(()=>showDetail(o.object_no),el('catalog-status')));
        const semantic=node('button','دانش معنایی');semantic.type='button';
        semantic.addEventListener('click',()=>run(()=>openSemantic(o.object_no),el('semantic-status')));
        actions.append(detail,semantic);
        if(o.kind==='table'){
            const metrics=node('button','شاخص‌ها و قواعد');metrics.type='button';
            metrics.addEventListener('click',()=>run(()=>openMetrics(o.object_no),el('metric-status')));
            actions.append(metrics);
        }
        for(const v of [o.schema_name,o.object_name,o.kind==='table'?'جدول':'View',o.column_count,o.key_count,o.fk_count])tr.append(node('td',v));
        tr.append(actions);list.append(tr);
    }
    const start=data.total?catalogOffset+1:0,end=Math.min(catalogOffset+data.objects.length,data.total);
    el('catalog-pagination').textContent=start.toLocaleString('fa-IR')+' تا '+end.toLocaleString('fa-IR')+' از '+data.total.toLocaleString('fa-IR');
    el('catalog-prev').disabled=catalogOffset===0;el('catalog-next').disabled=end>=data.total;
}
async function showDetail(objectNo){
    const {object:o}=await accountRequest(versionPath()+'/objects/'+objectNo);
    el('catalog-object-name').textContent=o.schema+'.'+o.name;
    const columns=el('catalog-columns');columns.replaceChildren();
    for(const c of o.columns){
        const row=node('tr');
        for(const v of [c.ordinal,c.name,c.type_schema+'.'+c.type,c.max_length_bytes===-1?'MAX':c.max_length_bytes,
            c.precision,c.scale,c.nullable?'بله':'خیر',c.identity?'بله':'خیر',c.computed?'بله':'خیر'])row.append(node('td',v));
        columns.append(row);
    }
    const keys=el('catalog-keys'),fks=el('catalog-fks');keys.replaceChildren();fks.replaceChildren();
    for(const k of o.keys)textRow(keys,k.kind+' | '+k.name+' | '+k.columns.map(c=>c.name).join(', '));
    if(!o.keys.length)textRow(keys,'کلید PK یا UQ ثبت‌شده‌ای مشاهده نشد.');
    for(const fk of o.foreign_keys)textRow(fks,fk.name+' | '+fk.target_schema+'.'+fk.target_name+' | '+
        fk.columns.map(c=>c.source+' → '+c.target).join('، ')+(fk.disabled?' | غیرفعال':'')+(fk.not_trusted?' | تأییدنشده توسط SQL':''));
    if(!o.foreign_keys.length)textRow(fks,'کلید خارجی ثبت‌شده داخل محدوده مشاهده نشد.');
    el('catalog-detail').hidden=false;el('catalog-detail').scrollIntoView({block:'start'});
    return 'جزئیات شیء نمایش داده شد.';
}
el('catalog-scan').addEventListener('click',()=>run(async()=>{
    const result=await accountRequest(catalogBase()+'/scan',{method:'POST'});
    await loadVersions(result.snapshot.id);
    return result.unchanged?'ساختار تغییر نکرد؛ زمان بررسی به‌روزرسانی شد.':'نسخه جدید کاتالوگ ذخیره شد.';
},el('catalog-status')));
el('catalog-version').addEventListener('change',()=>run(selectVersion,el('catalog-status')));
el('catalog-filter').addEventListener('submit',e=>{
    e.preventDefault();return run(async()=>{
        catalogFilters=Object.fromEntries(['schema','kind','query'].map(k=>[k,el('catalog-'+k).value]).filter(([,v])=>v));
        catalogOffset=0;await loadObjects();
    },el('catalog-status'));
});
el('catalog-prev').addEventListener('click',()=>run(async()=>{catalogOffset=Math.max(0,catalogOffset-pageSize);await loadObjects()},el('catalog-status')));
el('catalog-next').addEventListener('click',()=>run(async()=>{catalogOffset+=pageSize;await loadObjects()},el('catalog-status')));
const relationBase=()=>versionPath()+'/relationships';
const relationOrigins={declared:'رسمی',suggested:'پیشنهادی',manual:'دستی'};
const relationDecisions={pending:'در انتظار بررسی',approved:'تأیید مدیر',rejected:'ردشده'};
async function openRelations(query=""){
    hideSemantics();hideMetrics();el('relation-section').hidden=false;el('relation-title').textContent=catalogSource.name+'، نسخه '+catalogSnapshots.find(s=>s.id===el('catalog-version').value)?.version;
    el('relation-origin').value='';el('relation-decision').value='';el('relation-query').value=query;
    relationOffset=0;relationFilters=query?{query}:{};
    for(const id of ['from','to','source-cols','target-cols'])el('relation-manual-'+id).value='';
    el('relation-section').scrollIntoView({block:'start'});
    await loadRelations();
}
function validationText(r){
    const v=r.validation;
    if(!v)return 'آزمون نشده';
    if(v.status==='error')return 'خطای اجرا | '+formattedDate(r.validated_at);
    const label=v.status==='sample_passed'?'نمونه موفق':v.status==='sample_failed'?'نمونه ناموفق':'نمونه ناکافی';
    return label+' | کل: '+v.sampled_rows+' | NULL: '+v.null_rows+' | بدون تطابق: '+v.missing_rows+' | یک تطابق: '+v.matched_once_rows+' | چند تطابق: '+v.multiple_rows+' | '+formattedDate(r.validated_at);
}
async function loadRelations(){
    const body=el('relation-rows');body.replaceChildren();
    el('relation-prev').disabled=el('relation-next').disabled=true;el('relation-pagination').textContent='';
    const data=await accountRequest(relationBase()+'?'+new URLSearchParams({...relationFilters,offset:String(relationOffset),limit:String(pageSize)}));
    el('relation-generate').disabled=!data.current;el('relation-manual-form').hidden=!data.current;
    const c=data.counts,d=data.decisions;
    el('relation-summary').textContent='رسمی: '+(c.declared||0)+' | پیشنهادی: '+(c.suggested||0)+' | دستی: '+(c.manual||0)+' | تأیید مدیر: '+(d.approved||0)+' | ردشده: '+(d.rejected||0);
    const warnings=[];
    if(!data.current)warnings.push('نسخه تاریخی یا منبع غیرفعال؛ فقط قابل مشاهده است.');
    if(!data.generation)warnings.push('هنوز شناسایی روابط اجرا نشده است.');
    if(data.generation?.truncated)warnings.push('تعداد گزینه‌های پیشنهادی محدود شده است؛ رابطه‌های دیگر را دستی ثبت کنید.');
    el('relation-warning').textContent=warnings.join(' | ');
    const canValidate=data.current&&keyReady&&catalogSource.last_test_status==='connected'&&(!catalogSource.trust_server_certificate||allowTls);
    for(const r of data.relationships){
        const tr=node('tr'),actions=node('td');
        const sourceCell=node('td'),targetCell=node('td');
        sourceCell.append(node('strong',r.source_name),node('p',r.pairs.map(p=>p.source).join('، ')));
        targetCell.append(node('strong',r.target_name),node('p',r.pairs.map(p=>p.target).join('، ')));
        const score=relationOrigins[r.origin]+(r.origin==='suggested'?' | '+r.score:'');
        tr.append(sourceCell,targetCell,node('td',score),node('td',r.reasons.join(' | ')),node('td',validationText(r)),node('td',relationDecisions[r.decision]));
        function add(label,disabled,fn){const b=node('button',label);b.type='button';b.disabled=disabled;b.addEventListener('click',()=>run(fn,el('relation-status')));actions.append(b)}
        const path=relationBase()+'/'+encodeURIComponent(r.id);
        add('آزمون نمونه',!canValidate||r.source_kind!=='table'||r.target_kind!=='table'||r.pairs.length>4,async()=>{
            let v;
            try{v=await accountRequest(path+'/validate',{method:'POST'})}
            catch(error){try{await loadRelations()}catch{}throw error}
            await loadRelations();
            return v.status==='sample_passed'?'نمونه موفق؛ برای ثبت دانش تأیید مدیر لازم است.':'نمونه ناموفق یا ناکافی؛ تعداد تطابق‌ها را بررسی کنید.';
        });
        const decide=async decision=>{
            await accountRequest(path+'/decision',{method:'PUT',body:{decision,expected_revision:r.revision}});
            await loadRelations();return 'تصمیم ذخیره شد.';
        };
        add('تأیید',!data.current||r.decision==='approved'||r.validation?.status!=='sample_passed',()=>decide('approved'));
        add('رد',!data.current||r.decision==='rejected',()=>decide('rejected'));
        add('بازگشت به بررسی',!data.current||r.decision==='pending',()=>decide('pending'));
        tr.append(actions);body.append(tr);
    }
    const start=data.total?relationOffset+1:0,end=Math.min(relationOffset+data.relationships.length,data.total);
    el('relation-pagination').textContent=start+' تا '+end+' از '+data.total;
    el('relation-prev').disabled=relationOffset===0;el('relation-next').disabled=end>=data.total;
}
el('relation-open').addEventListener('click',()=>run(openRelations,el('relation-status')));
el('relation-generate').addEventListener('click',()=>run(async()=>{
    const result=await accountRequest(relationBase()+'/generate',{method:'POST'});
    relationOffset=0;await loadRelations();return result.added+' رابطه جدید ذخیره شد؛ هیچ پیشنهادی خودکار تأیید نشده است.';
},el('relation-status')));
el('relation-filter').addEventListener('submit',e=>{e.preventDefault();return run(async()=>{
    relationFilters=Object.fromEntries(['origin','decision','query'].map(k=>[k,el('relation-'+k).value]).filter(([,v])=>v));
    relationOffset=0;await loadRelations();
},el('relation-status'))});
el('relation-prev').addEventListener('click',()=>run(async()=>{relationOffset=Math.max(0,relationOffset-pageSize);await loadRelations()},el('relation-status')));
el('relation-next').addEventListener('click',()=>run(async()=>{relationOffset+=pageSize;await loadRelations()},el('relation-status')));
el('relation-manual-form').addEventListener('submit',e=>{e.preventDefault();return run(async()=>{
    const from=el('relation-manual-source-cols').value.split(/[,،]/).map(s=>s.trim());
    const to=el('relation-manual-target-cols').value.split(/[,،]/).map(s=>s.trim());
    if(from.length!==to.length||!from.length||from.length>4||from.some(s=>!s)||to.some(s=>!s))throw Error('۱ تا ۴ جفت ستون متناظر وارد کنید.');
    const body={source_name:el('relation-manual-from').value.trim(),target_name:el('relation-manual-to').value.trim(),pairs:from.map((source,i)=>({source,target:to[i]}))};
    const result=await accountRequest(relationBase()+'/manual',{method:'POST',body});
    relationOffset=0;relationFilters={origin:'manual'};el('relation-origin').value='manual';el('relation-decision').value='';el('relation-query').value='';
    await loadRelations();return result.created?'رابطه دستی ثبت شد؛ آزمون نمونه لازم است.':'این رابطه قبلاً ثبت شده است؛ فیلتر را به همه تغییر دهید.';
},el('relation-status'))});
const tableRoles={fact:'جدول رویدادها / تراکنش‌ها',dimension:'جدول اطلاعات توصیفی',lookup:'جدول مرجع / فهرست کدها',bridge:'جدول واسط ارتباط',other:'کاربرد نامشخص'};
const tableRoleHelp={fact:'مانند فروش، خرید یا گردش انبار؛ معنی هر ردیف را مشخص کنید.',dimension:'مانند کالا، مشتری یا تاریخ؛ برای دسته‌بندی گزارش.',lookup:'فهرست کدها و عنوان‌های معتبر.',bridge:'برای مرتبط کردن موجودیت‌ها؛ کاردینالیتی باید بررسی شود.',other:'مدیر باید کاربرد واقعی جدول را تعیین کند.'};
const columnRoles={identifier:'شناسه / کد',reference:'کلید اتصال به جدول دیگر',date:'تاریخ واقعی',date_key:'کلید اتصال به تقویم',jalali_day:'روز شمسی (عدد YYYYMMDD)',gregorian_day:'روز میلادی (تاریخ یا عدد YYYYMMDD)',amount:'مبلغ پولی',quantity:'مقدار قابل اندازه‌گیری',unit:'واحد اندازه‌گیری',status:'وضعیت / مرحله',flag:'شرط بله / خیر',category:'گروه‌بندی',description:'نام یا توضیح',percentage:'درصد',rate:'نرخ یا ضریب',unit_price:'مبلغ به ازای یک واحد',other:'کاربرد نامشخص'};
const columnRoleHelp={identifier:'برای شناسایی؛ جمع عددی معنی ندارد.',reference:'برای اتصال؛ مسیر رابطه باید تأیید شود.',date:'برای فیلتر زمانی؛ تقویم باید مشخص شود.',date_key:'شناسه تاریخ است، نه مقدار قابل جمع.',jalali_day:'فقط ستون عدد صحیح روز شمسی مانند 14050922؛ با کلید اتصال اشتباه نشود.',gregorian_day:'روز میلادی واقعی در نوع تاریخ SQL یا عدد صحیح مانند 20261213؛ نه شناسه ترتیبی.',amount:'واحد پول و فرمول تجمیع باید تعریف شود.',quantity:'واحد و قواعد جمع باید تعریف شود.',unit:'مانند عدد، کیلوگرم یا متر.',status:'کد وضعیت؛ معنی کدها را مشخص کنید.',flag:'معنی صفر و یک یا مقادیر دیگر را تعیین کنید.',category:'برای فیلتر یا دسته‌بندی نتایج.',description:'برای نمایش و جست‌وجو، نه جمع عددی.',percentage:'مقیاس درصد و روش محاسبه را مشخص کنید.',rate:'نرخ تبدیل یا ضریب؛ مستقیماً جمع نشود.',unit_price:'قیمت واحد؛ مستقیماً جمع نشود.',other:'معنی و کاربرد واقعی هنوز مشخص نیست.'};
function semanticRoleHelp(){
    const roles=semanticTarget?.ordinal===0?tableRoleHelp:columnRoleHelp;
    el('semantic-role-help').textContent=roles[el('semantic-role').value]||'';
}
el('semantic-role').addEventListener('change',semanticRoleHelp);
function hideSemantics(){
    semanticObjectNo=null;semanticTarget=null;el('semantic-section').hidden=true;el('semantic-form').hidden=true;
}
const semanticBase=()=>versionPath()+'/objects/'+semanticObjectNo+'/semantics';
function editSemantic(target){
    if(busy)return;
    semanticTarget=target;
    const saved=target.semantic,table=target.ordinal===0;
    el('semantic-edit-title').textContent='ویرایش '+target.name;
    const roles=table?tableRoles:columnRoles;
    el('semantic-role').replaceChildren(...Object.entries(roles).map(([v,t])=>option(v,t)));
    el('semantic-role').value=saved?.role||'other';semanticRoleHelp();
    el('semantic-label').value=saved?.label||target.name.slice(0,150);
    el('semantic-aliases').value=saved?.aliases.join(', ')||'';
    el('semantic-unit').value=saved?.unit||'';el('semantic-grain').value=saved?.grain||'';
    el('semantic-description').value=saved?.description||'';
    el('semantic-unit-label').hidden=table;el('semantic-grain-label').hidden=!table;
    el('semantic-form').hidden=false;el('semantic-form').scrollIntoView({block:'start'});
}
async function openSemantic(no){
    hideMetrics();el('relation-section').hidden=true;semanticObjectNo=no;el('semantic-section').hidden=false;
    await loadSemantic();el('semantic-section').scrollIntoView({block:'start'});
}
async function loadSemantic(){
    semanticTarget=null;el('semantic-form').hidden=true;el('semantic-rows').replaceChildren();
    const data=await accountRequest(semanticBase());
    el('semantic-title').textContent=data.name+' | نسخه '+data.snapshot.version;
    el('semantic-metrics').hidden=data.kind!=='table';
    el('semantic-summary').textContent='کل نسخه — در انتظار بررسی: '+(data.counts.pending||0)+' | تأیید: '+(data.counts.approved||0)+' | رد: '+(data.counts.rejected||0);
    el('semantic-warning').textContent=data.current?'':'نسخه قدیمی یا منبع غیرفعال؛ فقط قابل مشاهده است.';
    const targets=[{ordinal:0,name:data.name,type:data.kind==='table'?'جدول':'نما',semantic:data.table},...data.columns];
    for(const target of targets){
        const tr=node('tr'),actions=node('td'),s=target.semantic,table=target.ordinal===0;
        const roles=table?tableRoles:columnRoles,help=table?tableRoleHelp:columnRoleHelp;
        const technical=node('td'),technicalName=node('span',target.name),physical=node('small',target.type);
        technicalName.dir='ltr';technicalName.className='semantic-technical';physical.className='semantic-secondary';
        technical.append(technicalName,physical);
        const title=node('td'),name=node('strong',s?s.label:'نیازمند تعریف');title.append(name);
        const use=node('td');use.append(node('span',s?roles[s.role]||'کاربرد نامشخص':'نامشخص'));
        if(s){const explanation=node('small',help[s.role]||'');explanation.className='semantic-secondary';use.append(explanation)}
        const details=node('td');
        if(s?.description)details.append(node('p',s.description));
        if(s?.aliases.length)details.append(node('p','مترادف: '+s.aliases.join('، ')));
        if(s?.reason){const disclosure=node('details');disclosure.append(node('summary','دلیل تعریف'),node('p',s.reason));details.append(disclosure)}
        if(!s)details.append(node('span','—'));
        const state=node('td');
        state.append(node('span',s?relationDecisions[s.decision]:'تعریف نشده'));
        if(s){const origin=node('small',s.origin==='suggested'?'پیشنهاد سامانه':'تعریف دستی');origin.className='semantic-secondary';state.append(origin)}
        tr.append(technical,title,use,node('td',s?.unit||s?.grain||'—'),details,state);
        const add=(name,disabled,fn)=>{const b=node('button',name);b.type='button';b.disabled=disabled;b.addEventListener('click',fn);actions.append(b)};
        if(data.current)add('ویرایش',false,()=>editSemantic(target));
        const decide=decision=>run(async()=>{
            await accountRequest(semanticBase()+'/'+target.ordinal+'/decision',{method:'PUT',body:{decision,expected_revision:s.revision}});
            await loadSemantic();return 'تصمیم ذخیره شد.';
        },el('semantic-status'));
        if(s&&data.current){
            if(s.decision!=='approved')add('تأیید',false,()=>decide('approved'));
            if(s.decision!=='rejected')add('رد',false,()=>decide('rejected'));
            if(s.decision!=='pending')add('بازگشت به بررسی',false,()=>decide('pending'));
        }
        if(!data.current)actions.append(node('span','فقط مشاهده'));
        tr.append(actions);el('semantic-rows').append(tr);
    }
}
el('semantic-metrics').addEventListener('click',()=>run(()=>openMetrics(semanticObjectNo),el('metric-status')));
el('semantic-generate').addEventListener('click',()=>run(async()=>{
    const result=await accountRequest(versionPath()+'/semantics/generate',{method:'POST'});
    if(semanticObjectNo!==null)await loadSemantic();
    return result.added+' پیشنهاد جدید | '+(result.updated||0)+' پیشنهاد بررسی‌نشده به‌روزرسانی شد | '+(result.preserved||0)+' تعریف دستی یا تصمیم قبلی محفوظ ماند | کل: '+result.total+'؛ هیچ پیشنهاد خودکار تأیید نشده است.'+(result.truncated?' سقف پیشنهادها تکمیل شده؛ موارد دیگر را دستی تعریف کنید.':'');
},el('semantic-generation-status')));
el('semantic-cancel').addEventListener('click',()=>{if(!busy){semanticTarget=null;el('semantic-form').hidden=true}});
el('semantic-form').addEventListener('submit',e=>{e.preventDefault();return run(async()=>{
    if(!semanticTarget)return;
    const target=semanticTarget,table=target.ordinal===0;
    const body={label:el('semantic-label').value.trim(),role:el('semantic-role').value,description:el('semantic-description').value.trim(),
        aliases:el('semantic-aliases').value.split(/[,،]/).map(s=>s.trim()).filter(Boolean),unit:table?'':el('semantic-unit').value.trim(),
        grain:table?el('semantic-grain').value.trim():'',expected_revision:target.semantic?.revision||0};
    await accountRequest(semanticBase()+'/'+target.ordinal,{method:'PUT',body});
    await loadSemantic();return 'تعریف ذخیره شد؛ برای استفاده آینده تأیید مدیر لازم است.';
},el('semantic-status'))});
const metricCalcs={sum:'جمع',signed_sum:'جمع مثبت منهای گروه منفی',count_rows:'شمارش ردیف',count_distinct:'شمارش شناسه‌های متمایز'};
function hideMetrics(){
    metricObjectNo=null;metricData=null;metricTarget=null;el('metric-section').hidden=true;el('metric-form').hidden=true;
}
const metricsBase=()=>versionPath()+'/objects/'+metricObjectNo+'/metrics';
function columnOption(c){
    const s=c.semantic;
    return (s?.label||c.name)+' ('+c.name+') — '+(s?.decision==='approved'?'تأییدشده':s?'در انتظار تأیید':'تعریف نشده');
}
function metricOptions(id,columns,selected=''){
    const select=el(id);select.replaceChildren(option('','انتخاب ستون'),...columns.map(c=>option(String(c.ordinal),columnOption(c))));
    select.value=columns.some(c=>String(c.ordinal)===String(selected))?String(selected):'';
}
function metricCalculation(){
    const calculation=el('metric-calculation').value,isSum=['sum','signed_sum'].includes(calculation),signed=calculation==='signed_sum',value=calculation!=='count_rows';
    el('metric-value-label').hidden=!value;el('metric-value').required=value;
    metricOptions('metric-value',metricData.columns.filter(c=>calculation==='count_distinct'?c.can_distinct:c.can_sum),el('metric-value').value);
    el('metric-sign-fields').hidden=!signed;
    for(const id of ['metric-sign-column','metric-positive','metric-negative'])el(id).required=signed;
    el('metric-confirm-label').hidden=!isSum;
    el('metric-confirm-text').textContent=signed?'تأیید می‌کنم مقادیر هر دو گروه با واحد یکسان و قابل جمع‌اند و مقادیر گروه منفی باید از گروه مثبت کسر شوند (مثلاً مبلغ برگشت با علامت مثبت ثبت شده است).':'تأیید می‌کنم مقادیر مشمول این شاخص جمع‌پذیر و با واحد یکسان‌اند.';
    if(!isSum)el('metric-confirm').checked=false;
}
function metricForm(target=null){
    if(!metricData?.current)return;
    metricTarget=target;
    el('metric-form-title').textContent=target?'ویرایش شاخص: '+target.label:'تعریف شاخص جدید';
    el('metric-label').value=target?.label||'';el('metric-aliases').value=target?.aliases.join(', ')||'';
    el('metric-description').value=target?.description||'';
    el('metric-calculation').value=target?.calculation||'sum';el('metric-confirm').checked=target?.aggregation_confirmed||false;
    metricOptions('metric-value',metricData.columns,target?.value_column);
    metricOptions('metric-sign-column',metricData.columns.filter(c=>c.can_sign),target?.sign?.column);
    el('metric-positive').value=target?.sign?.positive.join(', ')||'';el('metric-negative').value=target?.sign?.negative.join(', ')||'';
    for(let i=1;i<=4;i++){
        const condition=target?.conditions[i-1];
        metricOptions('metric-condition-'+i,metricData.columns.filter(c=>c.can_filter),condition?.column);
        el('metric-values-'+i).value=condition?.values.join(', ')||'';
    }
    metricCalculation();
    el('metric-form').hidden=false;el('metric-form').scrollIntoView({block:'start'});
}
async function openMetrics(no){
    hideSemantics();el('relation-section').hidden=true;metricObjectNo=no;
    el('metric-section').hidden=false;await loadMetrics();el('metric-section').scrollIntoView({block:'start'});
}
async function loadMetrics(){
    metricTarget=null;el('metric-form').hidden=true;el('metric-rows').replaceChildren();
    metricData=null;
    const data=await accountRequest(metricsBase());metricData=data;
    el('metric-title').textContent=data.name+' | نسخه '+data.snapshot.version;
    el('metric-new').hidden=!data.current||data.kind!=='table';
    el('metric-table-status').textContent=!data.current?'نسخه تاریخی یا منبع غیرفعال؛ فقط قابل مشاهده است.':
        data.table?.decision==='approved'&&data.table.role==='fact'&&data.table.grain?'مفهوم هر ردیف: '+data.table.grain:'برای تأیید شاخص، نقش جدول رویداد و مفهوم هر ردیف را در دانش معنایی تأیید کنید. ذخیره پیش‌نویس ممکن است.';
    const list=el('metric-rows');
    if(!data.metrics.length)list.append(node('p','هنوز شاخصی برای این جدول تعریف نشده است.'));
    for(const m of data.metrics){
        const item=node('article');item.className='metric-item';
        item.append(node('h3',m.label));
        const status=m.usable?'تأیید مدیر؛ آماده استفاده در پیش‌نمایش زنده':m.decision==='approved'?'تأیید قبلی معتبر نیست؛ بازبینی لازم است':relationDecisions[m.decision];
        item.append(node('p',status+' | '+metricCalcs[m.calculation]+(m.unit?' | واحد: '+m.unit:'')));
        item.append(node('strong',m.preview.formula));
        if(m.preview.filters.length)item.append(node('p','شروط: '+m.preview.filters.join(' و ')));
        else item.append(node('p','شروط اضافی: ندارد'));
        const nullInfo=node('p',m.preview.null_policy);nullInfo.className='hint';item.append(nullInfo);
        if(m.description)item.append(node('p',m.description));
        if(m.aliases.length)item.append(node('p','مترادف: '+m.aliases.join('، ')));
        if(m.issues.length){
            const issues=node('ul');for(const issue of m.issues)issues.append(node('li',issue));issues.className='warning';item.append(issues);
        }
        if(data.current){
            const actions=node('div');
            function add(label,fn,disabled=false){const b=node('button',label);b.type='button';b.disabled=disabled;b.addEventListener('click',fn);actions.append(b)}
            const decide=decision=>run(async()=>{
                await accountRequest(metricsBase()+'/'+encodeURIComponent(m.id)+'/decision',{method:'PUT',body:{decision,expected_revision:m.revision,expected_context:decision==='approved'?m.review_context:null}});
                await loadMetrics();return 'تصمیم ذخیره شد.';
            },el('metric-status'));
            add('ویرایش',()=>{if(!busy)metricForm(m)});
            if(!m.usable)add('تأیید / تأیید مجدد',()=>decide('approved'),!m.ready);
            if(m.decision!=='rejected')add('رد',()=>decide('rejected'));
            if(m.decision!=='pending')add('بازگشت به بررسی',()=>decide('pending'));
            item.append(actions);
        }
        if(m.usable&&data.current)item.append(previewPanel(m,data));
        list.append(item);
    }
}
function exactNumber(value){
    if(value===null)return '—';
    const [integer,fraction]=String(value).split('.');
    return (integer.replace(/\B(?=(\d{3})+(?!\d))/g,'٬')+(fraction===undefined?'':'٫'+fraction))
        .replace(/[0-9]/g,d=>'۰۱۲۳۴۵۶۷۸۹'[Number(d)]);
}
function relatedDiagnosticPanel(data){
    const details=node('details');details.className='metric-related-diagnostics';
    details.open=!(data.related_groups||[]).length;
    details.append(node('summary','چرا گزینه تفکیک از جدول مرتبط نمایش داده نمی‌شود؟'));
    const help=node('p','نام فنی جدول و در صورت نیاز نام ستون مقصد را وارد کنید. بررسی فقط از روی کاتالوگ و تأییدهای ثبت‌شده است؛ هیچ گزارش عملیاتی اجرا نمی‌شود.');
    help.className='hint';details.append(help);
    const fields=node('div');fields.className='metric-diagnostic-fields';
    const targetLabel=node('label','نام جدول مقصد (Schema.Table)'),target=node('input');
    target.type='text';target.maxLength=257;target.dir='ltr';target.placeholder='Schema.Table';
    targetLabel.append(target);
    const columnLabel=node('label','نام ستون مقصد (اختیاری)'),column=node('input');
    column.type='text';column.maxLength=128;column.dir='ltr';column.placeholder='ColumnName';
    columnLabel.append(column);
    const check=node('button','بررسی علت');check.type='button';
    const refresh=node('button','بازخوانی گزینه‌های تفکیک');refresh.type='button';refresh.className='secondary';
    fields.append(targetLabel,columnLabel,check,refresh);details.append(fields);
    const status=node('p');status.setAttribute?.('role','status');
    const findings=node('div');details.append(status,findings);
    function render(result){
        findings.replaceChildren();
        if(!result)return;
        if(result.message)findings.append(node('p',result.message));
        if(result.truncated)findings.append(node('p','فقط '+result.items.length+' مسیر از '+result.total+' مسیر نمایش داده شده؛ نام دقیق جدول مقصد را جست‌وجو کنید.'));
        for(const [index,item] of result.items.entries()){
            const itemBox=node('details');itemBox.open=Boolean(result.target)||index===0;
            const valid=item.columns.some(c=>c.eligible);
            const summary=node('summary',(valid?'آماده انتخاب':'نیازمند بررسی')+' | '+item.target);itemBox.append(summary);
            const path=(item.pairs||[]).map(p=>p.source+' → '+p.target).join('، ');
            const direction=item.direction==='outgoing'?'مبدأ شاخص → مقصد':item.direction==='incoming'?'معکوس (مقصد → جدول شاخص)':'رابطه ثبت نشده';
            itemBox.append(node('p','مسیر: '+direction+(path?' | '+path:'')));
            const review=item.decision?relationDecisions[item.decision]||item.decision:'ثبت نشده';
            const validation=item.validation==='sample_passed'?'موفق':item.validation?'ناموفق یا نامعین':'انجام نشده';
            itemBox.append(node('p','وضعیت رابطه: '+review+' | آزمون نمونه: '+validation));
            itemBox.append(node('p','نقش جدول: '+(tableRoles[item.table_role]||'تعریف نشده')+' | وضعیت: '+(relationDecisions[item.table_decision]||'تعریف نشده')+' | مفهوم هر ردیف: '+(item.grain||'ثبت نشده')));
            if(item.issues.length){
                const list=node('ul');for(const issue of item.issues)list.append(node('li',issue));list.className='warning';itemBox.append(list);
            }
            if(item.column_not_found)itemBox.append(node('p','ستون موردنظر در جدول این نسخه پیدا نشد.'));
            else if(!item.columns.length)itemBox.append(node('p','ستون دارای نقش گروه‌بندی/وضعیت/پرچم تعریف نشده است. نام فنی ستون موردنظر را بالا وارد کنید.'));
            for(const c of item.columns){
                const box=node('div');box.className='metric-diagnostic-column';
                box.append(node('strong',c.name+' | '+c.type+' ('+c.max_length_bytes+' بایت)'));
                box.append(node('p','نقش: '+(columnRoles[c.semantic_role]||'تعریف نشده')+' | تأیید: '+(relationDecisions[c.semantic_decision]||'تعریف نشده')));
                if(c.eligible)box.append(node('p','آماده انتخاب؛ اگر فهرست قدیمی است گزینه‌ها را بازخوانی کنید.'));
                else if(c.issues.length){const list=node('ul');for(const issue of c.issues)list.append(node('li',issue));list.className='warning';box.append(list)}
                else box.append(node('p','ستون آماده است؛ ابتدا موانع رابطه یا جدول بالا را رفع کنید.'));
                itemBox.append(box);
            }
            if(item.columns_truncated)itemBox.append(node('p','ستون‌های بیشتری وجود دارد؛ نام دقیق ستون را وارد کنید.'));
            const semantic=node('button','دانش معنایی جدول مقصد');semantic.type='button';
            semantic.addEventListener('click',()=>run(()=>openSemantic(item.target_object_no),el('semantic-status')));
            itemBox.append(semantic);
            const relations=node('button','روابط جداول');relations.type='button';
            relations.addEventListener('click',()=>run(async()=>{
                await openRelations(item.target);return 'روابط مربوط به جدول مقصد';
            },el('relation-status')));
            itemBox.append(relations);findings.append(itemBox);
        }
    }
    render(data.related_diagnostics);
    check.addEventListener('click',()=>run(async()=>{
        const params=new URLSearchParams();
        if(target.value.trim())params.set('related_target',target.value.trim());
        if(column.value.trim())params.set('related_column',column.value.trim());
        findings.replaceChildren();check.disabled=true;
        try{
            const fresh=await accountRequest(metricsBase()+'?'+params);
            render(fresh.related_diagnostics);return 'بررسی انجام شد.';
        }finally{check.disabled=false}
    },status));
    refresh.addEventListener('click',()=>run(async()=>{await loadMetrics();return 'گزینه‌های تفکیک به‌روز شد.'},el('metric-status')));
    return details;
}
function previewPanel(metric,data){
    const panel=node('div');panel.className='metric-preview';
    panel.append(node('h4','پیش‌نمایش زنده گزارش'));
    const hint=node('p','ردیف‌های مشمول شاخص؛ تا سه تفکیک از جدول اصلی، ابعاد تأییدشده یا ماه تقویم. فیلتر تاریخ اختیاری است؛ تازگی و کامل بودن داده‌ها تأیید نشده است.');hint.className='hint';panel.append(hint);
    const label=node('label','تفکیک گزارش'),group=node('select');
    // Only server-approved low-cardinality roles are offered. The server independently rechecks.
    const all=node('option','بدون تفکیک (جمع کل / تعداد کل)');all.value='';group.append(all);
    const groups=data.columns.filter(c=>c.can_group);
    for(const c of groups){const opt=node('option',c.semantic.label+' ('+c.name+')');opt.value=String(c.ordinal);group.append(opt)}
    const related=data.related_groups||[];
    for(const r of related){
        const path=r.pairs.map(p=>p.source+' → '+p.target).join('، ');
        const opt=node('option','جدول مرتبط: '+r.title+' — '+r.table+'.'+r.column_name+' | '+path);
        opt.value=r.relation_id+':'+r.column;group.append(opt);
    }
    label.append(group);const groupBox=node('div');groupBox.className='metric-groupings';groupBox.append(label);panel.append(groupBox);
    const calendarBox=node('div');calendarBox.className='metric-calendar';
    const calendarLabel=node('label','محدوده تاریخ'),calendar=node('select');
    calendar.append(option('','بدون محدودیت تاریخ'));
    const calendars=data.calendar_options||[];
    if(calendars.length)group.append(option('calendar-month','ماه تقویم (بر اساس تاریخ انتخابی)'));
    const extraGroups=[];
    for(const title of ['تفکیک دوم (اختیاری)','تفکیک سوم (اختیاری)']){
        const fieldLabel=node('label',title),field=node('select');
        field.append(option('','بدون تفکیک اضافی'));
        for(const item of Array.from(group.children).slice(1))field.append(option(item.value,item.textContent));
        field.disabled=true;fieldLabel.append(field);groupBox.append(fieldLabel);extraGroups.push(field);
    }
    const [group2,group3]=extraGroups;
    const multiHint=node('p','تا سه تفکیک مستقل؛ حداکثر ۵۰۰ ترکیب در پیش‌نمایش چندتفکیکی.');
    multiHint.className='hint';groupBox.append(multiHint);
    const selectedGroups=()=>[group.value,group2.value,group3.value].filter(Boolean);
    function groupingSpec(value){
        if(value==='calendar-month')return {kind:'month'};
        const local=groups.find(c=>String(c.ordinal)===value);
        if(local)return {kind:'column',column:local.ordinal,revision:local.semantic.revision};
        const r=related.find(r=>r.relation_id+':'+r.column===value);
        if(r)return {kind:'related',relation_id:r.relation_id,column:r.column,expected_context:r.expected_context};
        throw Error('گزینه تفکیک معتبر نیست؛ فهرست را بازخوانی کنید.');
    }
    for(const c of calendars){
        const path=c.pairs.map(p=>p.source+' → '+p.target).join('، ');
        const kind=c.encoding==='jalali_yyyymmdd'?'شمسی':'میلادی';
        calendar.append(option(c.relation_id+':'+c.column,kind+' | '+c.title+' — '+c.table+'.'+c.column_name+' | '+path));
    }
    calendarLabel.append(calendar);calendarBox.append(calendarLabel);
    const startLabel=node('label','از تاریخ (شامل)'),endLabel=node('label','تا تاریخ (شامل)');
    const start=node('input'),end=node('input');
    for(const field of [start,end]){field.type='text';field.maxLength=10;field.dir='ltr';field.inputMode='numeric';field.disabled=true;}
    startLabel.append(start);endLabel.append(end);calendarBox.append(startLabel,endLabel);
    const compareLabel=node('label','مقایسه دو دوره زمانی'),compare=node('input');
    compare.type='checkbox';compare.disabled=true;compareLabel.className='inline-check';
    compareLabel.append(compare);calendarBox.append(compareLabel);
    const compareStartLabel=node('label','از تاریخ دوره دوم (شامل)'),compareEndLabel=node('label','تا تاریخ دوره دوم (شامل)');
    const compareStart=node('input'),compareEnd=node('input');
    for(const field of [compareStart,compareEnd]){field.type='text';field.maxLength=10;field.dir='ltr';field.inputMode='numeric';field.disabled=true;}
    compareStartLabel.append(compareStart);compareEndLabel.append(compareEnd);
    compareStartLabel.hidden=compareEndLabel.hidden=true;
    calendarBox.append(compareStartLabel,compareEndLabel);
    const compareHint=node('p','بازه اول مبنا و بازه دوم مقایسه است. هر دو در همان تقویم محاسبه می‌شوند؛ مقایسه فقط برای تفکیک‌های غیرماهانه فعال است.');
    compareHint.className='hint';compareHint.hidden=true;calendarBox.append(compareHint);
    const calendarHint=node('p',calendars.length?'بازه حداکثر ۳۶۶۰ روز؛ ابتدا و انتها باید در تقویم موجود باشند.':'برای فعال شدن فیلتر تاریخ، رابطه مستقیم تقویم، نقش و دانه‌بندی جدول مقصد و ستون روز شمسی یا میلادی را تأیید کنید.');
    calendarHint.className='hint';calendarBox.append(calendarHint);
    if(data.calendar_options_truncated)calendarHint.textContent+=' فهرست به ۲۰۰ گزینه محدود است.';
    panel.append(calendarBox);

    const relationHint=node('p',related.length?'در تفکیک مرتبط، کلیدهای تکراریِ مؤثر موجب توقف و کلیدهای بدون تطبیق جداگانه نمایش داده می‌شوند.':'برای تفکیک مرتبط، رابطه مستقیم با آزمون و تأیید مدیر، نقش و دانه‌بندی جدول بُعد/مرجع و دانش معنایی ستون دسته‌بندی مقصد را تأیید کنید.');
    relationHint.className='hint';
    if(data.related_groups_truncated)relationHint.textContent+=' فهرست به ۲۰۰ گزینه محدود است.';
    const button=node('button','اجرای آزمایشی گزارش');button.type='button';
    const available=keyReady&&catalogSource.last_test_status==='connected'&&(!catalogSource.trust_server_certificate||allowTls);
    button.disabled=!available;
    const message=node('p');message.setAttribute?.('role','status');
    if(!available)message.textContent='ابتدا اتصال منبع و تنظیم گواهی را بررسی کنید.';
    const output=node('div');output.className='metric-preview-result';
    panel.append(button,message,output,relationHint,relatedDiagnosticPanel(data));
    const clearResult=()=>{output.replaceChildren();if(available)message.textContent=''};
    function updateGroupingControls(){
        if(!group.value){group2.value=group3.value='';}
        group2.disabled=!group.value;
        if(!group2.value)group3.value='';
        group3.disabled=!group.value||!group2.value;
    }
    function updateComparison(){
        const enabled=!!calendar.value&&!selectedGroups().includes('calendar-month');
        compare.disabled=!enabled;
        if(!enabled)compare.checked=false;
        const show=enabled&&compare.checked;
        compareStartLabel.hidden=compareEndLabel.hidden=compareHint.hidden=!show;
        compareStart.disabled=compareEnd.disabled=!show;
    }
    for(const field of [group,...extraGroups])field.addEventListener('change',()=>{updateGroupingControls();updateComparison();clearResult()});
    compare.addEventListener('change',()=>{updateComparison();clearResult()});
    calendar.addEventListener('change',()=>{
        const chosen=calendars.find(c=>c.relation_id+':'+c.column===calendar.value);
        start.disabled=end.disabled=!chosen;
        start.value=end.value='';
        start.placeholder=chosen?.encoding==='jalali_yyyymmdd'?'1405/01/01':'2026/01/01';
        end.placeholder=chosen?.encoding==='jalali_yyyymmdd'?'1405/09/22':'2026/12/31';
        compareStart.value=compareEnd.value='';
        compare.checked=false;
        compareStart.placeholder=start.placeholder;compareEnd.placeholder=end.placeholder;
        updateComparison();clearResult();
    });
    for(const field of [start,end,compareStart,compareEnd])field.addEventListener('input',clearResult);
    button.addEventListener('click',()=>run(async()=>{
        output.replaceChildren();button.disabled=true;group.disabled=group2.disabled=group3.disabled=true;calendar.disabled=true;start.disabled=end.disabled=compare.disabled=compareStart.disabled=compareEnd.disabled=true;
        const selected=groups.find(c=>String(c.ordinal)===group.value);
        const linked=related.find(r=>r.relation_id+':'+r.column===group.value);
        try{
            const body={expected_revision:metric.revision,expected_context:metric.review_context};
            const selections=selectedGroups();
            if(new Set(selections).size!==selections.length)throw Error('تفکیک تکراری مجاز نیست.');
            if(selections.length>1){
                body.groupings=selections.map(groupingSpec);
            }else{
                body.group_column=selected?.ordinal??null;body.group_revision=selected?.semantic.revision??null;
                if(linked)body.related_group={relation_id:linked.relation_id,column:linked.column,expected_context:linked.expected_context};
            }
            const chosen=calendars.find(c=>c.relation_id+':'+c.column===calendar.value);
            if(chosen){
                if(!start.value.trim()||!end.value.trim())throw Error('ابتدا و انتهای بازه تاریخ را وارد کنید.');
                body.date_range={relation_id:chosen.relation_id,column:chosen.column,expected_context:chosen.expected_context,start:start.value.trim(),end:end.value.trim()};
            }
            if(selections.includes('calendar-month')){
                if(!chosen)throw Error('برای تفکیک ماهانه، ابتدا تقویم و بازه تاریخ را انتخاب کنید.');
                if(selections.length===1)body.time_group='month';
            }
            if(compare.checked){
                if(!chosen||!compareStart.value.trim()||!compareEnd.value.trim())throw Error('تاریخ ابتدا و انتهای دوره دوم را وارد کنید.');
                body.comparison_range={start:compareStart.value.trim(),end:compareEnd.value.trim()};
            }
            const result=await accountRequest(metricsBase()+'/'+encodeURIComponent(metric.id)+'/preview',{method:'POST',body});
            output.append(node('h4',result.label+' | '+(result.group_label?'به تفکیک '+result.group_label:'کل ردیف‌های مشمول')));
            const stamp=node('p',result.source_name+' | '+result.table+(result.related_table?' ← '+result.related_table:'')+' | نسخه '+result.catalog_version+' | '+date.format(new Date(result.executed_at*1000)));
            stamp.className='hint';output.append(stamp);
            if(result.related_pairs?.length){const link=node('p','رابطه: '+result.related_pairs.map(p=>p.source+' → '+p.target).join('، '));link.className='hint';output.append(link);}
            const axes=result.group_columns||[];
            for(const axis of axes){
                const link=node('p','تفکیک '+axis.label+': '+axis.table+'.'+axis.column_name+(axis.pairs?.length?' | '+axis.pairs.map(p=>p.source+' → '+p.target).join('، '):''));
                link.className='hint';output.append(link);
            }
            if(result.date_range){
                const d=result.date_range;
                const period=node('p',(result.comparison_range?'دوره مبنا ':'دوره ')+(d.encoding==='jalali_yyyymmdd'?'شمسی':'میلادی')+': '+d.start+' تا '+d.end+' | '+d.days.toLocaleString('fa-IR')+' روز | '+d.table+'.'+d.column_name+' | '+d.pairs.map(p=>p.source+' → '+p.target).join('، '));
                period.className='hint';output.append(period);
            }
            if(result.comparison_range){
                const d=result.comparison_range;
                const period=node('p','دوره دوم: '+d.start+' تا '+d.end+' | '+d.days.toLocaleString('fa-IR')+' روز');
                period.className='hint';output.append(period);
                if(!d.equal_days||d.overlap){
                    const warning=node('p',[!d.equal_days?'طول دو دوره برابر نیست؛ مقادیر کل بدون تعدیل تعداد روز مقایسه شده‌اند.':'',d.overlap?'دو دوره هم‌پوشانی دارند؛ ردیف مشترک در هر دوره جداگانه محاسبه شده است.':''].filter(Boolean).join(' '));
                    warning.className='warning';output.append(warning);
                }
            }
            if(result.local_tls_test){const warning=node('p','اتصال آزمایشی محلی بدون اعتبارسنجی گواهی؛ مناسب بهره‌برداری نیست.');warning.className='warning';output.append(warning)}
            const scroll=node('div');scroll.className='scroll';const table=node('table'),head=node('thead'),hr=node('tr'),tbody=node('tbody');
            const hasValue=result.calculation!=='count_rows';
            const comparing=!!result.comparison_range,monthly=result.time_group==='month';
            const unit=result.unit?' ('+result.unit+')':'';
            const groupTitles=axes.length?axes.map(a=>axes.filter(b=>b.label===a.label).length>1?a.label+' ('+a.table+'.'+a.column_name+(a.pairs?.length?' | '+a.pairs.map(p=>p.source+' → '+p.target).join('، '):'')+')':a.label):[result.group_label||'محدوده'];
            const titles=comparing?[...groupTitles,result.label+' مبنا'+unit,result.label+' دوره دوم'+unit,
                'تغییر'+unit,'رشد (%)','ردیف مبنا','ردیف دوره دوم',...(hasValue?['غیرتهی مبنا','غیرتهی دوره دوم']:[])]
                :[...groupTitles,...(monthly?[axes.length?'روز تقویمی ماه':'روز در بازه']:[]),result.label+unit,'ردیف مشمول',...(hasValue?['ردیف با مقدار غیرتهی']:[])];
            for(const title of titles){
                const th=node('th',title);th.scope='col';hr.append(th);
            }
            head.append(hr);
            for(const r of result.rows){
                const tr=node('tr');
                if(axes.length){
                    for(let i=0;i<axes.length;i++){
                        const cell=r.groups[i],a=axes[i];
                        tr.append(node('td',cell.relation_status==='unmatched'?'بدون تطبیق در جدول مقصد':cell.value===null?(a.kind==='related'?'مقدار دسته‌بندی تهی در مقصد':'بدون مقدار'):cell.value));
                    }
                }else tr.append(node('td',r.relation_status==='unmatched'?'بدون تطبیق در جدول مقصد':result.group_label?(r.group===null?(result.related_table?'مقدار دسته‌بندی تهی در مقصد':'بدون مقدار'):r.group):'کل'));
                const values=comparing?[r.value,r.comparison_value,r.change,r.growth_percent,r.matched_rows,r.comparison_matched_rows,
                    ...(hasValue?[r.non_null_rows,r.comparison_non_null_rows]:[])]
                    :[...(monthly?[String(r.calendar_days)]:[]),r.value,r.matched_rows,...(hasValue?[r.non_null_rows]:[])];
                for(const v of values){const td=node('td',exactNumber(v));td.className='numeric';tr.append(td)}
                tbody.append(tr);
            }
            table.append(head,tbody);scroll.append(table);output.append(scroll);
            if(!result.rows.length)output.append(node('p','هیچ ردیف مشمولی یافت نشد.'));
            output.append(node('p','— در ستون شاخص به معنی نبود مقدار قابل جمع است، نه صفر؛ شمارش ردیف‌ها به معنی تعداد فاکتور نیست مگر دانه‌بندی همین باشد.'));
            if(result.related_table){
                const missing=result.rows.find(r=>r.relation_status==='unmatched');
                output.append(node('p',missing?'تعداد ردیف‌های بدون تطبیق در مقصد: '+exactNumber(missing.matched_rows)+(comparing?' (مبنا)، '+exactNumber(missing.comparison_matched_rows)+' (دوره دوم)':'')+'؛ این ردیف‌ها از گزارش حذف نشده‌اند.':'همه ردیف‌های مشمول دارای تطبیق در مقصد هستند؛ برای این گزارش کلید تکراری مؤثر مشاهده نشد.'));
            }
            if(comparing)output.append(node('p','تغییر = دوره دوم منهای مبنا؛ درصد رشد فقط برای مقدار مبنای مثبت و نتیجه عددی هر دو دوره محاسبه می‌شود.'));
            if(axes.length){
                output.append(node('p','تفکیک‌ها به صورت ترکیب‌های واقعی ردیف‌های مشمول نمایش داده شده‌اند. ردیف بدون تطبیق برای هر بُعد جداست و حذف نشده است.'));
                if(monthly)output.append(node('p','ترکیب‌های ماه و سایر بُعدها فقط در صورت وجود ردیف مشمول نمایش داده می‌شوند. روز تقویمی ماه برای هر ترکیب تکرار می‌شود و نباید بین گروه‌ها جمع شود.'));
            }else if(monthly)output.append(node('p','همه ماه‌های تقویم در بازه، حتی ماه بدون ردیف، نمایش داده می‌شوند؛ تعداد روز هر ماه فقط بخش واقع‌شده در بازه است.'));
            if(result.group_label&&result.calculation==='count_distinct')output.append(node('p','شمارش متمایز در هر گروه مستقل است؛ جمع شمارش گروه‌ها ممکن است از شمارش متمایز کل بیشتر باشد.'));
            return 'نتیجه مستقیماً از منبع داده خوانده شد.';
        }finally{button.disabled=!available;group.disabled=false;calendar.disabled=false;start.disabled=end.disabled=!calendar.value;updateGroupingControls();updateComparison()}
    },message));
    return panel;
}
function metricValues(id,ordinal){
    const c=metricData.columns.find(c=>c.ordinal===ordinal);
    const values=el(id).value.split(/[,،]/).map(s=>s.trim());
    if(values.some(s=>!s))throw Error('مقادیر شرط یا جهت را کامل و با ویرگول جدا کنید.');
    if(c?.can_sign)return values.map(v=>v.replace(/[۰-۹٠-٩]/g,d=>String('۰۱۲۳۴۵۶۷۸۹'.includes(d)?'۰۱۲۳۴۵۶۷۸۹'.indexOf(d):'٠١٢٣٤٥٦٧٨٩'.indexOf(d))));
    return values;
}
el('metric-new').addEventListener('click',()=>{if(!busy)metricForm()});
el('metric-semantic').addEventListener('click',()=>run(()=>openSemantic(metricObjectNo),el('semantic-status')));
el('metric-calculation').addEventListener('change',()=>{if(metricData)metricCalculation()});
el('metric-cancel').addEventListener('click',()=>{if(!busy){metricTarget=null;el('metric-form').hidden=true}});
el('metric-form').addEventListener('submit',e=>{e.preventDefault();return run(async()=>{
    if(!metricData?.current)return;
    const calculation=el('metric-calculation').value,conditions=[];
    for(let i=1;i<=4;i++){
        const column=Number(el('metric-condition-'+i).value),raw=el('metric-values-'+i).value.trim();
        if(!column&&!raw)continue;
        if(!column||!raw)throw Error('ستون و مقادیر هر شرط را با هم تعیین کنید.');
        conditions.push({column,values:metricValues('metric-values-'+i,column)});
    }
    let sign=null;
    if(calculation==='signed_sum'){
        const column=Number(el('metric-sign-column').value);
        if(!column)throw Error('ستون جهت افزایش و کاهش را انتخاب کنید.');
        sign={column,positive:metricValues('metric-positive',column),negative:metricValues('metric-negative',column)};
    }
    const body={label:el('metric-label').value.trim(),description:el('metric-description').value.trim(),
        aliases:el('metric-aliases').value.split(/[,،]/).map(s=>s.trim()).filter(Boolean),calculation,
        value_column:calculation==='count_rows'?null:Number(el('metric-value').value),conditions,sign,
        aggregation_confirmed:['sum','signed_sum'].includes(calculation)&&el('metric-confirm').checked,
        expected_revision:metricTarget?.revision||0};
    const endpoint=metricsBase()+(metricTarget?'/'+encodeURIComponent(metricTarget.id):'');
    await accountRequest(endpoint,{method:metricTarget?'PUT':'POST',body});
    await loadMetrics();return 'شاخص ذخیره شد؛ برای استفاده آینده تأیید مدیر لازم است.';
},el('metric-status'))});
void run(refresh);
