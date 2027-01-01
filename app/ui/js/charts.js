import {node} from './tables.js';
import {metadata,label,display} from './format.js';
export function chart(r){
 if(!['bar','line','table'].includes(r.chart)||!r.rows?.length||!r.columns?.length)return null;
 const numeric=r.columns.filter(c=>['amount','quantity','percentage'].includes(metadata(r,c).kind));
 const metrics=numeric.filter(c=>metadata(r,c).chart!==false);
 const dimensions=r.columns.filter(c=>!numeric.includes(c));
 if(dimensions.length!==1||!metrics.length)return null;
 const x=dimensions[0],wrap=node('div'),groups=new Map();
 for(const c of metrics){const m=metadata(r,c),key=m.kind+'|'+m.unit;if(!groups.has(key))groups.set(key,[]);groups.get(key).push(c)}
 for(const cols of groups.values()){
  if(cols.some(c=>r.rows.some(v=>v[c]==null||v[c]===''||!Number.isFinite(Number(v[c])))))continue;
  const values=cols.flatMap(c=>r.rows.map(v=>Number(v[c]))),lo=Math.min(0,...values),hi=Math.max(0,...values),range=hi-lo||1,w=Math.max(750,140+r.rows.length*Math.max(115,cols.length*35)),h=290;
  const colors=['#2563eb','#d97706','#059669','#9333ea','#64748b'],legend=node('div');legend.className='chart-legend';
  cols.forEach((c,j)=>{const s=node('span',label(r,c));s.style.borderColor=colors[j%colors.length];legend.append(s)});wrap.append(legend);
  const scroll=node('div');scroll.className='scroll';const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.setAttribute('viewBox',`0 0 ${w} ${h}`);svg.style.minWidth=w+'px';svg.setAttribute('role','img');svg.setAttribute('aria-label',r.title||'نمودار گزارش');
  const add=(tag,attrs,text)=>{const e=document.createElementNS(svg.namespaceURI,tag);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,v);if(text!==undefined)e.textContent=text;svg.append(e);return e};
  const py=v=>25+(hi-v)/range*200,step=(w-170)/r.rows.length,px=i=>140+step*(i+.5),nf=new Intl.NumberFormat('fa-IR',{notation:'compact',maximumFractionDigits:1});
  for(let i=0;i<=4;i++){const v=lo+range*i/4,y=py(v);add('line',{x1:140,x2:w-30,y1:y,y2:y,stroke:'#e2e8f0'});add('text',{x:130,y:y+4,'text-anchor':'end',direction:'ltr','font-size':11,fill:'#334155'},nf.format(v))}
  add('line',{x1:140,x2:w-30,y1:py(0),y2:py(0),stroke:'#64748b'});
  cols.forEach((c,j)=>{const color=colors[j%colors.length],bw=step*.75/cols.length;if(r.chart==='line')add('polyline',{points:r.rows.map((v,i)=>px(i)+','+py(Number(v[c]))).join(' '),fill:'none',stroke:color,'stroke-width':2});r.rows.forEach((v,i)=>{const n=Number(v[c]),mark=r.chart==='line'?add('circle',{cx:px(i),cy:py(n),r:4,fill:color}):add('rect',{x:px(i)-step*.375+j*bw,y:Math.min(py(0),py(n)),width:bw*.9,height:Math.abs(py(n)-py(0)),fill:color});const t=document.createElementNS(svg.namespaceURI,'title');t.textContent=label(r,c)+': '+display(r,c,v[c]);mark.append(t)})});
  r.rows.forEach((v,i)=>add('text',{x:px(i),y:260,'text-anchor':'middle','font-size':11,fill:'#334155'},String(v[x]??'—').slice(0,20)));scroll.append(svg);wrap.append(scroll)
 }
 return wrap.childElementCount?wrap:null
}

