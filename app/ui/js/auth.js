export const userMode = () => document.body?.dataset?.authMode === 'users';
export const credential = input => userMode() ? 'session' : input.value;
export function authHeaders(key, extra = {}) {
    return {...(userMode() ? {'x-reporter-request':'1'} : {'x-api-key':key}),...extra};
}
export async function authFetch(url, options = {}) {
    const response = await fetch(url,{...options,credentials:'same-origin',cache:'no-store'});
    if (response.status === 401 && userMode()) window.location.replace('/login');
    return response;
}
export async function accountRequest(path, {method='GET',body} = {}, login=false) {
    const options={method,credentials:'same-origin',cache:'no-store',headers:{'x-reporter-request':'1',...(body?{'Content-Type':'application/json'}:{})},...(body?{body:JSON.stringify(body)}:{})};
    const response=await (login?fetch(path,options):authFetch(path,options));
    let data;
    try{data=await response.json()}catch{data={}}
    if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'خطای سرویس: '+response.status);
    return data;
}
export function setupAccountMenu() {
    if(!userMode())return;
    const label=document.getElementById('account-label'), button=document.getElementById('account-logout');
    const names={admin:'مدیر سامانه',analyst:'کارشناس گزارش‌ساز',viewer:'مشاهده‌گر داشبورد'};
    if(label)label.textContent=document.body.dataset.displayName+' | '+(names[document.body.dataset.role]||'');
    if(button)button.addEventListener('click',async()=>{
        button.disabled=true;
        try{await accountRequest('/api/auth/logout',{method:'POST'});window.location.replace('/login')}
        catch(err){if(label)label.textContent=err.message;button.disabled=false}
    });
    // Avoid restoring a previously authenticated page from the back/forward cache.
    window.addEventListener('pageshow',event=>{if(event.persisted)window.location.reload()});
}
