import {accountRequest,setupAccountMenu} from './auth.js?v=20261220-users1';
import {node} from './tables.js';
setupAccountMenu();
const el=id=>document.getElementById(id),status=el('users-status');
const roles={admin:'مدیر سامانه',analyst:'کارشناس گزارش‌ساز',viewer:'مشاهده‌گر داشبورد'};
let selected=null,busy=false;
const buttons=['create-submit','edit-submit','reset-submit','users-refresh'].map(el);
function selectUser(user){
    selected=user.id;
    el('edit-username').textContent=user.username;el('edit-name').value=user.display_name;
    el('edit-role').value=user.role;el('edit-active').checked=user.active;
    el('reset-password').value='';el('edit-panel').hidden=false;
}
async function refresh(){
    const result=await accountRequest('/api/users');
    const summary=el('license-summary');
    if(summary && result.license){
        const license=result.license;
        summary.hidden=false;
        summary.textContent=license.mode==='licensed'
            ? 'لایسنس: '+license.customer+' | حساب‌های فعال: '+license.active_users+' از '+license.max_active_users
                +' | ظرفیت باقی‌مانده: '+license.available_users+' | اعتبار: '+(license.valid_until?license.valid_until+' (میلادی، UTC)':'دائمی')
                +(license.over_limit?' | بیش از سقف مجاز؛ اجرای گزارش متوقف است.':'')
            : 'حالت توسعه محلی (بدون لایسنس) | حساب‌های فعال: '+license.active_users;
    }
    const list=el('users-list');list.replaceChildren();
    for(const user of result.users){
        const tr=node('tr'),edit=node('button','ویرایش');edit.type='button';
        edit.addEventListener('click',()=>{if(!busy)selectUser(user)});
        const option=node('td');option.append(edit);
        tr.append(node('td',user.username),node('td',user.display_name),node('td',roles[user.role]),node('td',user.active?'فعال':'غیرفعال'),option);
        list.append(tr);
    }
    const current=result.users.find(u=>u.id===selected);
    if(current)selectUser(current);else{selected=null;el('edit-panel').hidden=true}
}
async function run(action){
    if(busy)return;
    busy=true;buttons.forEach(b=>b.disabled=true);status.textContent='در حال پردازش...';
    try{const message=await action();status.textContent=message||'فهرست به‌روز شد.'}
    catch(err){status.textContent=err.message}
    finally{busy=false;buttons.forEach(b=>b.disabled=false)}
}
el('users-refresh').addEventListener('click',()=>run(refresh));
el('user-create').addEventListener('submit',e=>{
    e.preventDefault();
    return run(async()=>{
        const body={username:el('create-username').value,display_name:el('create-name').value,password:el('create-password').value,role:el('create-role').value};
        el('create-password').value='';
        await accountRequest('/api/users',{method:'POST',body});
        el('create-username').value=el('create-name').value='';await refresh();return 'کاربر ایجاد شد.';
    });
});
el('user-edit').addEventListener('submit',e=>{
    e.preventDefault();if(!selected)return;
    return run(async()=>{
        await accountRequest('/api/users/'+encodeURIComponent(selected),{method:'PUT',body:{
            display_name:el('edit-name').value,role:el('edit-role').value,active:el('edit-active').checked}});
        await refresh();return 'مشخصات به‌روز شد.';
    });
});
el('user-reset').addEventListener('submit',e=>{
    e.preventDefault();if(!selected)return;
    return run(async()=>{
        const password=el('reset-password').value;el('reset-password').value='';
        await accountRequest('/api/users/'+encodeURIComponent(selected)+'/password',{method:'POST',body:{password}});
        return 'رمز جدید ثبت و نشست‌ها بسته شدند.';
    });
});
void run(refresh);
