import {accountRequest, setupAccountMenu} from './auth.js?v=20261220-users1';
import {node} from './tables.js';
setupAccountMenu();
const el=id=>document.getElementById(id);
const fields=['name','server','port','database','username','schemas'];
const date=new Intl.DateTimeFormat('fa-IR-u-ca-persian',{dateStyle:'short',timeStyle:'short',timeZone:'Asia/Tehran'});
let selected=null,busy=false,keyReady=false,allowTls=false;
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
    const list=el('source-list');list.replaceChildren();
    for(const source of result.sources){
        const tr=node('tr'),actions=node('td'),editButton=node('button','ویرایش'),test=node('button','آزمون اتصال');
        editButton.type=test.type='button';test.disabled=!source.enabled;
        editButton.addEventListener('click',()=>edit(source));
        test.addEventListener('click',()=>run(async()=>{
            const checked=await accountRequest('/api/data-sources/'+encodeURIComponent(source.id)+'/test',{method:'POST'});
            await refresh();
            return checked.last_test_status==='connected'?'اتصال موفق بود.':'اتصال ناموفق؛ سرور، پورت، حساب SQL و گواهی TLS را بررسی کنید.';
        }));
        actions.append(editButton,test);
        const tested=source.last_test_status?(source.last_test_status==='connected'?'موفق':'ناموفق')+' | '+date.format(new Date(source.last_test_at*1000)):'آزمون نشده';
        for(const value of [source.name,source.server+':'+source.port,source.database,source.schemas.join(', '),source.enabled?'فعال':'غیرفعال',tested])tr.append(node('td',value));
        tr.append(actions);list.append(tr);
    }
}
async function run(action){
    if(busy)return;busy=true;el('save').disabled=true;el('refresh').disabled=true;el('source-status').textContent='در حال پردازش...';
    try{el('source-status').textContent=await action()||'فهرست به‌روز شد.'}
    catch(err){el('source-status').textContent=err.message}
    finally{busy=false;el('save').disabled=!keyReady;el('refresh').disabled=false}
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
void run(refresh);
