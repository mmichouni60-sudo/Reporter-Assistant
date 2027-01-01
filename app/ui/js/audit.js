import {accountRequest, setupAccountMenu} from './auth.js?v=20261220-users1';
const actions = {login:'ورود',logout:'خروج',password_change:'تغییر رمز',user_list:'فهرست کاربران',user_create:'ایجاد کاربر',user_update:'ویرایش کاربر',user_reset:'بازنشانی رمز کاربر',report_run:'اجرای گزارش',report_rerun:'اجرای مجدد گزارش',report_list:'فهرست گزارش‌ها',report_read:'خواندن گزارش',report_open:'بازکردن گزارش',report_delete:'حذف گزارش',report_favorite:'تغییر منتخب',dashboard:'داشبورد',monthly_sales:'فروش ماهانه',export_xlsx:'خروجی Excel',diagnostics:'عیب‌یابی',audit_read:'مشاهده رویدادها',source_list:'فهرست منابع داده',source_create:'ثبت منبع داده',source_update:'ویرایش منبع داده',source_test:'آزمون منبع داده',catalog_list:'فهرست نسخه‌های کاتالوگ',catalog_scan:'اسکن ساختار دیتابیس',catalog_read:'مشاهده کاتالوگ',relationship_list:'فهرست روابط',relationship_generate:'تولید پیشنهادهای رابطه',relationship_manual:'ثبت رابطه دستی',relationship_validate:'اعتبارسنجی رابطه',relationship_decide:'تصمیم مدیر درباره رابطه',semantic_generate:'تولید پیشنهادهای معنایی',semantic_read:'مشاهده دانش معنایی',semantic_edit:'ویرایش دانش معنایی',semantic_decide:'تصمیم مدیر درباره دانش معنایی',metric_list:'مشاهده شاخص‌ها',metric_create:'ثبت شاخص',metric_edit:'ویرایش شاخص',metric_decide:'تصمیم مدیر درباره شاخص',metric_preview:'پیش‌نمایش زنده شاخص',learned_sources:'منابع گفت‌وگوی یادگرفته‌شده',learned_plan:'برنامه‌ریزی گزارش یادگرفته‌شده',learned_run:'اجرای گزارش یادگرفته‌شده',learned_history_list:'فهرست تاریخچه منابع',learned_history_open:'بازکردن گزارش منابع',learned_history_replan:'برنامه اجرای مجدد منابع',learned_history_delete:'حذف گزارش منابع',learned_export_xlsx:'خروجی Excel منابع'};
const outcomes = {success:'موفق',denied:'رد دسترسی / ورود',invalid:'درخواست نامعتبر',not_found:'یافت نشد',rate_limited:'محدودیت درخواست',clarification:'نیاز به توضیح',error:'خطا'};
const roles = {admin:'مدیر',analyst:'کارشناس',viewer:'مشاهده‌گر',legacy:'حالت قدیمی'};
const el = id => document.getElementById(id);
const date = new Intl.DateTimeFormat('fa-IR-u-ca-persian',{dateStyle:'short',timeStyle:'medium',timeZone:'Asia/Tehran'});
function fill(id, entries){for(const [value,name] of Object.entries(entries)){const o=document.createElement('option');o.value=value;o.textContent=name;el(id).append(o)}}
function cell(row,value){const td=document.createElement('td');td.textContent=value??'—';row.append(td)}
function render(items){for(const event of items){const row=document.createElement('tr');for(const value of [date.format(new Date(event.occurred_at*1000)),event.username,roles[event.role],actions[event.action],outcomes[event.outcome],event.http_status,event.client_ip,event.target_id,event.duration_ms,event.request_id])cell(row,value);el('audit-rows').append(row)}}
let cursor=null, filters=null, busy=false;
async function load(reset){
    if(busy)return;
    busy=true;el('audit-load').disabled=true;el('audit-more').disabled=true;
    try{
        const query=reset?new URLSearchParams({limit:'50'}):new URLSearchParams(filters);
        if(reset){for(const field of ['username','action','outcome']){const value=el('audit-'+field).value.trim();if(value)query.set(field,value)}}
        else if(cursor!==null)query.set('before_id',String(cursor));else return;
        const data=await accountRequest('/api/audit?'+query);
        if(reset){el('audit-rows').replaceChildren();filters=query;}
        render(data.events);cursor=data.next_before_id;
        el('audit-more').hidden=cursor===null;
        el('audit-status').textContent=data.events.length===0?'رویدادی برای این فیلتر یافت نشد.':'فهرست رویدادها به‌روز شد.';
        el('audit-retention').textContent='نگهداری حداکثر '+data.retention_days+' روز یا '+data.max_rows.toLocaleString('fa-IR')+' رویداد (هر کدام زودتر). زمان رخداد به وقت تهران.';
    }catch(error){el('audit-status').textContent=error.message}
    finally{busy=false;el('audit-load').disabled=false;el('audit-more').disabled=false}
}
setupAccountMenu();fill('audit-action',actions);fill('audit-outcome',outcomes);
el('audit-filter').addEventListener('submit',event=>{event.preventDefault();load(true)});
el('audit-more').addEventListener('click',()=>load(false));
load(true);
