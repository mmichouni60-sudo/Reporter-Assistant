import {authFetch,authHeaders} from './auth.js?v=20261220-users1';
import {node} from './tables.js';
export function exportControls(report,key,article,current=()=>report,{path="/api/reports/export/xlsx",filename="report.xlsx",learned=false}={}){
 const wrap=node('div'),excel=node('button','خروجی Excel (نمای جدول)'),pdf=node('button','چاپ / ذخیره PDF'),status=node('span');
 excel.type=pdf.type='button';
 excel.addEventListener('click',async()=>{excel.disabled=true;try{const response=await authFetch(path,{method:'POST',headers:authHeaders(key(),{'Content-Type':'application/json'}),body:JSON.stringify(current())});if(!response.ok)throw Error('خطای خروجی: '+response.status);const url=URL.createObjectURL(await response.blob()),a=node('a');a.href=url;a.download=filename;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);status.textContent='فایل آماده شد.'}catch(e){status.textContent=e.message}finally{excel.disabled=false}});
 pdf.addEventListener('click',()=>{article.classList.add('print-report');if(learned)document.body.classList.add('print-learned');try{window.print()}finally{article.classList.remove('print-report');if(learned)document.body.classList.remove('print-learned')}});
 wrap.className='export-controls';wrap.append(excel,pdf,status);return wrap
}

