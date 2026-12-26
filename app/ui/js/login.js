import {accountRequest} from './auth.js?v=20261220-users1';
const el=id=>document.getElementById('login-'+id);
el('form').addEventListener('submit',async e=>{
    e.preventDefault();if(el('submit').disabled)return;
    const username=el('username').value,password=el('password').value;
    el('password').value='';el('submit').disabled=true;el('status').textContent='در حال ورود...';
    try{
        const result=await accountRequest('/api/auth/login',{method:'POST',body:{username,password}},true);
        window.location.replace(result.user.role==='viewer'?'/dashboard':'/assistant');
    }catch(error){el('status').textContent=error.message;el('submit').disabled=false}
});
