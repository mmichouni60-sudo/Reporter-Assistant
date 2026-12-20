import {accountRequest,setupAccountMenu} from './auth.js?v=20261220-users1';
setupAccountMenu();
const el=id=>document.getElementById(id);
el('password-form').addEventListener('submit',async e=>{
    e.preventDefault();const button=el('password-submit'),status=el('password-status');
    if(button.disabled)return;
    const current_password=el('current-password').value,password=el('new-password').value;
    if(password!==el('confirm-password').value){status.textContent='تکرار رمز جدید یکسان نیست.';return}
    for(const id of ['current-password','new-password','confirm-password'])el(id).value='';
    button.disabled=true;
    try{await accountRequest('/api/auth/password',{method:'POST',body:{current_password,password}});window.location.replace('/login')}
    catch(err){status.textContent=err.message;button.disabled=false}
});
