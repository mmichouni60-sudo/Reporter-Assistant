import {accountRequest, setupAccountMenu} from './auth.js?v=20261220-users1';
import {node} from './tables.js';
setupAccountMenu();
const el=id=>document.getElementById(id);
const fields=['name','server','port','database','username','schemas'];
const date=new Intl.DateTimeFormat('fa-IR-u-ca-persian',{dateStyle:'short',timeStyle:'short',timeZone:'Asia/Tehran'});
let selected=null,busy=false,keyReady=false,allowTls=false;
let catalogSource=null,catalogSnapshots=[],catalogOffset=0,catalogFilters={};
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
    catalogSource=null;el('catalog-section').hidden=true;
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
    for(const id of ['catalog-version','catalog-schema','catalog-kind','catalog-query','catalog-filter-submit'])el(id).disabled=true;
    try{status.textContent=await action()||'فهرست به‌روز شد.'}
    catch(err){status.textContent=err.message}
    finally{busy=false;el('save').disabled=!keyReady;el('refresh').disabled=false;
        for(const id of ['catalog-version','catalog-schema','catalog-kind','catalog-query','catalog-filter-submit'])el(id).disabled=false}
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
    el('catalog-section').hidden=false;el('catalog-content').hidden=true;el('catalog-detail').hidden=true;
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
    const s=catalogSnapshots.find(s=>s.id===el('catalog-version').value);
    if(!s)return;
    const schemas=el('catalog-schema');schemas.replaceChildren(option('','همه'));
    for(const schema of s.resolved_schemas)schemas.append(option(schema,schema));
    schemas.value='';el('catalog-kind').value='';el('catalog-query').value='';
    catalogOffset=0;catalogFilters={};
    showSummary(s);await loadObjects();
}
async function loadObjects(){
    el('catalog-detail').hidden=true;el('catalog-objects').replaceChildren();
    el('catalog-prev').disabled=el('catalog-next').disabled=true;el('catalog-pagination').textContent='';
    const params=new URLSearchParams({...catalogFilters,offset:String(catalogOffset),limit:String(pageSize)});
    const data=await accountRequest(versionPath()+'/objects?'+params);
    showSummary(data.snapshot);
    const list=el('catalog-objects');list.replaceChildren();
    for(const o of data.objects){
        const tr=node('tr'),actions=node('td'),detail=node('button','ستون‌ها و کلیدها');detail.type='button';
        detail.addEventListener('click',()=>run(()=>showDetail(o.object_no),el('catalog-status')));
        actions.append(detail);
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
void run(refresh);
