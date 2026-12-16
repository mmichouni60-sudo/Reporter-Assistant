export async function ask(question,key,previous_questions=[],previous_reports=[]){
 const response=await fetch('/api/assistant/ask',{method:'POST',headers:{'Content-Type':'application/json','x-api-key':key},body:JSON.stringify({question,previous_questions,previous_reports}),cache:'no-store'});
 if(!response.ok){
  let detail;try{detail=(await response.json()).detail}catch{}
  const safe=typeof detail==='string'&&detail.length<=300&&/[\u0600-\u06ff]/.test(detail);
  throw new Error(response.status===401?'کلید API سامانه نامعتبر است.':safe?detail:'خطای سرویس: '+response.status);
 }
 return response.json();
}
