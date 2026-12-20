const menuCollator = new Intl.Collator('en', { sensitivity: 'base', numeric: true });
export function menuOrder(items, label) {
  return [...items].sort((a, b) => menuCollator.compare(label(a), label(b)));
}

export const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export const number=(v,n=0)=>v==null?'—':Number(v).toFixed(n);
export function duration(v){if(v==null)return '—';const t=Math.round(v),h=Math.floor(t/3600),m=Math.floor(t/60)%60,s=t%60;return `${h?h+':':''}${h?String(m).padStart(2,'0'):m}:${String(s).padStart(2,'0')}`}
export const pace=v=>v==null?'—':duration(v)+'/km';
export function elapsedTime(seconds){
 if(!Number.isFinite(seconds)||seconds<0)return '—';
 const total=Math.round(seconds);
 if(total>=3600)return `${String(Math.floor(total/3600)).padStart(2,'0')}:${String(Math.floor(total/60)%60).padStart(2,'0')}:${String(total%60).padStart(2,'0')}`;
 return `${String(Math.floor(total/60)).padStart(2,'0')}:${String(total%60).padStart(2,'0')}`;
}
const names={easy:'Easy',easy_run:'Easy run',base:'Base',warm_up:'Warm-up',activation:'Activation',long:'Long',steady:'Steady',intervals:'Intervals',speed:'Speed',sprint:'Sprint',threshold:'Threshold',specific:'Specific','5k':'5 km','10k':'10 km',half_marathon:'Half marathon',marathon:'Marathon',performance:'Performance',race:'Race',test:'Test',other:'Other'};
export const categoryParts=c=>(c||'other').split('/').map(p=>names[p]||p);
export const categoryColors=Object.freeze({specific:'#1746C9',easy:'#85CCF0',speed:'#7C3AED',sprint:'#F4C600',threshold:'#ED8500',long:'#168044',performance:'#D32244',other:'#7B8491'});
export const categoryColor=c=>categoryColors[(c||'other').split('/')[0]]||categoryColors.other;
export function category(c,{subcategoryFirst=false,dot=true}={}){
 const parts=categoryParts(c);if(subcategoryFirst&&parts.length>1)parts.reverse();
 return `<span class="category-label">${dot?`<span class="category-dot" style="background:${categoryColor(c)}" aria-hidden="true"></span>`:''}<span>${parts.map((p,i)=>`<span class="category-${i}">${esc(p)}</span>`).join('')}</span></span>`;
}
export const categoryText=c=>categoryParts(c).join(' - ');
export const km=v=>v==null?'—':number(v/1000,2)+' km';
export function estimatedWork(session){
 const rows=session.sprint_estimates;
 if(session.category!=='sprint'||!rows?.length||rows.some(r=>!(r.duration_s>0&&r.distance_m>0)))return null;
 return {duration_s:rows.reduce((s,r)=>s+r.duration_s,0),distance_m:rows.reduce((s,r)=>s+r.distance_m,0)};
}
export function sessionName(session,eventNames={}){
 if(eventNames[session.session_id])return eventNames[session.session_id];
 const name=session.description||session.title||session.session_id;
 const work=estimatedWork(session);
 if(!work)return name;
 const label=pace(1000*work.duration_s/work.distance_m);
 return / @ \d+:\d+\/km$/.test(name)?name.replace(/ @ \d+:\d+\/km$/,' @ '+label):name+' @ '+label;
}
export function sessionCity(session){
 if(session.city)return session.city;
 const title=(session.title??'').trim(),prefix=title.includes(' - ')?title.split(' - ')[0]:title.replace(/\s+(?:Course à pied|Running)$/iu,'');
 if(prefix===title&&!title.match(/\s+(?:Course à pied|Running)$/iu))return '';
 if(/\d|@|\b(?:easy|long run|threshold|tempo|workout|running|treadmill|course à pied)\b/iu.test(prefix))return '';
 return prefix;
}

export const heartRateColors=Object.freeze({150:"#ff8a80",160:"#ff6259",170:"#fa3838",180:"#e5192e",190:"#b50925"});
export const paceColors=Object.freeze({255:"#38008e",300:"#6300cb",360:"#9952d5",390:"#b77ae0"});
