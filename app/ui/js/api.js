import {authFetch,authHeaders,userMode} from './auth.js?v=20261220-users1';
export async function ask(question,key,previous_questions=[],previous_reports=[]){
 const response=await authFetch('/api/assistant/ask',{method:'POST',headers:authHeaders(key,{'Content-Type':'application/json'}),body:JSON.stringify({question,previous_questions,previous_reports}),cache:'no-store'});
 if(!response.ok){
  let detail;try{detail=(await response.json()).detail}catch{}
  const safe=typeof detail==='string'&&detail.length<=300&&/[\u0600-\u06ff]/.test(detail);
  throw new Error(response.status===401?(userMode()?'نشست کاربری معتبر نیست.':'کلید API سامانه نامعتبر است.'):safe?detail:'خطای سرویس: '+response.status);
 }
 return response.json();
}

