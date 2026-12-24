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
    catalogSource=null;el('catalog-section').hidden=true;el('relation-section').hidden=true;hideSemantics();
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
    el('catalog-section').hidden=false;el('catalog-content').hidden=true;el('catalog-detail').hidden=true;el('relation-section').hidden=true;hideSemantics();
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
    el('relation-section').hidden=true;hideSemantics();el('semantic-generation-status').textContent='';
    const s=catalogSnapshots.find(s=>s.id===el('catalog-version').value);
    if(!s)return;
    const schemas=el('catalog-schema');schemas.replaceChildren(option('','همه'));
    for(const schema of s.resolved_schemas)schemas.append(option(schema,schema));
    schemas.value='';el('catalog-kind').value='';el('catalog-query').value='';
    catalogOffset=0;catalogFilters={};
    showSummary(s);el('semantic-generate').disabled=s.stale||!catalogSource.enabled||s.id!==catalogSnapshots[0]?.id;await loadObjects();
}
async function loadObjects(){
    hideSemantics();el('catalog-detail').hidden=true;el('catalog-objects').replaceChildren();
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
async function openRelations(){
    hideSemantics();el('relation-section').hidden=false;el('relation-title').textContent=catalogSource.name+'، نسخه '+catalogSnapshots.find(s=>s.id===el('catalog-version').value)?.version;
    el('relation-origin').value='';el('relation-decision').value='';el('relation-query').value='';
    relationOffset=0;relationFilters={};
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
const tableRoles={fact:'رویداد / Fact',dimension:'بُعد',lookup:'مرجع',bridge:'واسط',other:'سایر / نامشخص'};
const columnRoles={identifier:'شناسه',reference:'کلید ارجاع',date:'تاریخ',date_key:'کلید تاریخ',amount:'مبلغ / قیمت',quantity:'مقدار / تعداد',unit:'واحد',status:'وضعیت',flag:'نشانگر',category:'طبقه‌بندی',description:'توصیفی',percentage:'درصد',other:'سایر / نامشخص'};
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
    el('semantic-role').value=saved?.role||'other';
    el('semantic-label').value=saved?.label||target.name.slice(0,150);
    el('semantic-aliases').value=saved?.aliases.join(', ')||'';
    el('semantic-unit').value=saved?.unit||'';el('semantic-grain').value=saved?.grain||'';
    el('semantic-description').value=saved?.description||'';
    el('semantic-unit-label').hidden=table;el('semantic-grain-label').hidden=!table;
    el('semantic-form').hidden=false;el('semantic-form').scrollIntoView({block:'start'});
}
async function openSemantic(no){
    el('relation-section').hidden=true;semanticObjectNo=no;el('semantic-section').hidden=false;
    await loadSemantic();el('semantic-section').scrollIntoView({block:'start'});
}
async function loadSemantic(){
    semanticTarget=null;el('semantic-form').hidden=true;el('semantic-rows').replaceChildren();
    const data=await accountRequest(semanticBase());
    el('semantic-title').textContent=data.name+' | نسخه '+data.snapshot.version;
    el('semantic-summary').textContent='کل نسخه — در انتظار بررسی: '+(data.counts.pending||0)+' | تأیید: '+(data.counts.approved||0)+' | رد: '+(data.counts.rejected||0);
    el('semantic-warning').textContent=data.current?'':'نسخه قدیمی یا منبع غیرفعال؛ فقط قابل مشاهده است.';
    const targets=[{ordinal:0,name:data.name,type:data.kind,semantic:data.table},...data.columns];
    for(const target of targets){
        const tr=node('tr'),actions=node('td'),s=target.semantic,role=(target.ordinal===0?tableRoles:columnRoles)[s?.role];
        for(const v of [target.name,target.type,s?s.label+' | '+role:'تعریف نشده',s?.unit||s?.grain||'—',
            s?[s.description,s.aliases.join('، '),s.reason].filter(Boolean).join(' | '):'—',
            s?(s.origin==='suggested'?'پیشنهادی':'دستی')+' | '+relationDecisions[s.decision]:'—'])tr.append(node('td',v));
        const add=(name,disabled,fn)=>{const b=node('button',name);b.type='button';b.disabled=disabled;b.addEventListener('click',fn);actions.append(b)};
        add('ویرایش',!data.current,()=>editSemantic(target));
        const decide=decision=>run(async()=>{
            await accountRequest(semanticBase()+'/'+target.ordinal+'/decision',{method:'PUT',body:{decision,expected_revision:s.revision}});
            await loadSemantic();return 'تصمیم ذخیره شد.';
        },el('semantic-status'));
        if(s){
            add('تأیید',!data.current||s.decision==='approved',()=>decide('approved'));
            add('رد',!data.current||s.decision==='rejected',()=>decide('rejected'));
            add('بازگشت به بررسی',!data.current||s.decision==='pending',()=>decide('pending'));
        }
        tr.append(actions);el('semantic-rows').append(tr);
    }
}
el('semantic-generate').addEventListener('click',()=>run(async()=>{
    const result=await accountRequest(versionPath()+'/semantics/generate',{method:'POST'});
    if(semanticObjectNo!==null)await loadSemantic();
    return result.added+' پیشنهاد جدید | کل: '+result.total+'؛ هیچ پیشنهاد خودکار تأیید نشده است.'+(result.truncated?' سقف پیشنهادها تکمیل شده؛ موارد دیگر را دستی تعریف کنید.':'');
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
void run(refresh);
