import {esc,number,sessionCity} from './format.js';

const DAY=86400000;
const dateValue=day=>Date.parse(day+'T00:00:00Z');
const dateKey=value=>new Date(value).toISOString().slice(0,10);

export function runningFacts(sessions,timeZone='UTC'){
 const runs=[...new Map(sessions.filter(s=>s.status==='ok').map(s=>[s.session_id,s])).values()]
  .filter(s=>Number.isFinite(dateValue(s.date))).sort((a,b)=>a.date.localeCompare(b.date));
 const days=[...new Set(runs.map(s=>s.date))];
 const streaks=[];
 for(const day of days){
  const current=streaks.at(-1);
  if(!current||dateValue(day)-dateValue(current.end)!==DAY)streaks.push({days:1,start:day,end:day});
  else {current.days++;current.end=day}
 }
 const weeks=new Map(),months=new Map();
 const elevations=[];
 const hours=Array(24).fill(0);
 const hourFormatter=new Intl.DateTimeFormat('en-GB',{timeZone,hour:'2-digit',hourCycle:'h23'});
 for(const run of runs){
  const day=new Date(dateValue(run.date));
  const monday=dateKey(day.getTime()-((day.getUTCDay()+6)%7)*DAY);
  const distance=Number.isFinite(run.distance_m)&&run.distance_m>0?run.distance_m:0;
  weeks.set(monday,(weeks.get(monday)??0)+distance);
  const month=run.date.slice(0,7);
  months.set(month,(months.get(month)??0)+distance);
  if(Number.isFinite(run.ascent_m)&&run.ascent_m>=0)elevations.push(run);
  const timestamp=Date.parse(run.start_utc);
  if(Number.isFinite(timestamp))hours[Number(hourFormatter.format(new Date(timestamp)))]++;
 }
 const periods=groups=>Array.from(groups,([start,distance])=>({start,distance}))
  .sort((a,b)=>b.distance-a.distance).slice(0,5);
 const rankings={
  streak:streaks.sort((a,b)=>b.days-a.days).slice(0,5),
  week:periods(weeks),month:periods(months),
  elevation:elevations.sort((a,b)=>b.ascent_m-a.ascent_m).slice(0,5)
 };
 return {rankings,hours,...Object.fromEntries(Object.entries(rankings).map(([key,rows])=>[key,rows[0]??null]))};
}

export function cityFacts(result){
 if(!result)return {mostVisited:null,count:null,ranking:[]};
 const cities=[...new Map(result.cities.map(city=>[city.id,city])).values()];
 cities.sort((a,b)=>b.runs-a.runs||b.distance_m-a.distance_m||a.city.localeCompare(b.city));
 return {mostVisited:cities[0]??null,count:cities.length,ranking:cities.slice(0,5)};
}

export function recordTooltip(rows){
 if(!rows.length)return '';
 return `<span class="record-ranking" style="--fields:${rows[0].length}" role="tooltip" hidden>${rows.map((row,i)=>
  `<span class="record-rank">${i+1}</span>${row.map(cell=>`<span>${esc(cell)}</span>`).join('')}`
 ).join('')}</span>`;
}

export function bindRecordRankings(root){
 let active=null;
 function hide(){
  if(active)active.hidden=true;
  active=null;
 }
 function show(event){
  const card=event.target.closest('.record-card');
  const tip=card?.querySelector('.record-ranking');
  if(!tip||tip===active)return;
  hide();
  active=tip;
  tip.hidden=false;
  const box=card.getBoundingClientRect(),width=tip.offsetWidth,height=tip.offsetHeight;
  const left=Math.max(8,Math.min(innerWidth-width-8,box.left+(box.width-width)/2));
  const top=box.bottom+height+14<=innerHeight?box.bottom+6:box.top-height-6;
  tip.style.left=left+'px';
  tip.style.top=Math.max(8,top)+'px';
 }
 root.addEventListener('pointerover',e=>{if(e.pointerType!=='touch')show(e)});
 root.addEventListener('focusin',e=>{if(e.target.matches(':focus-visible'))show(e)});
 root.addEventListener('pointerout',e=>{if(!e.target.closest('.record-card')?.contains(e.relatedTarget))hide()});
 root.addEventListener('focusout',hide);
 root.addEventListener('click',hide);
 root.addEventListener('keydown',e=>{if(e.key==='Escape')hide()});
 window.addEventListener('scroll',hide,{passive:true});
 window.addEventListener('resize',hide);
}

function fact(label,rows,empty='—',showRanking=true){
 const [value,detail,href]=rows[0]??[empty,'',''];
 const tag=href?'a':'div';
 const meta=[].concat(detail).map(part=>`<small>${esc(part)||'&nbsp;'}</small>`).join('');
 const tip=showRanking?recordTooltip(rows.map(([v,d,,extra])=>extra?[v,extra,d]:[v].concat(d))):'';
 return `<${tag} class="card record-card"${href?` href="${esc(href)}"`:''}><span class="record-name">${label}</span><strong>${esc(value)}</strong><div class="record-meta">${meta}</div>${tip}</${tag}>`;
}

export function renderRunningFacts(host,{sessions,timeZone,cities,cityError=false,onRetryCities}){
 const {rankings,hours}=runningFacts(sessions,timeZone);
 const {ranking,count}=cityFacts(cities);
 const cityValue=cities?number(count):cityError?'—':'…';
 const history=(from,to)=>'#view=history&from='+from+'&to='+to;
 const distance=m=>number(m/1000,1)+' km';
 const monthLabel=new Intl.DateTimeFormat('en-GB',{month:'long',year:'numeric',timeZone:'UTC'});
 const streaks=rankings.streak.map(r=>[r.days+(r.days===1?' day':' days'),r.start+' - '+r.end,history(r.start,r.end)]);
 const weeks=rankings.week.map(r=>{
  const end=dateKey(dateValue(r.start)+6*DAY);
  return [distance(r.distance),r.start+' - '+end,history(r.start,end)];
 });
 const months=rankings.month.map(r=>{
  const start=r.start+'-01',end=dateKey(Date.UTC(Number(r.start.slice(0,4)),Number(r.start.slice(5)),0));
  return [distance(r.distance),monthLabel.format(dateValue(start)),history(start,end)];
 });
 const climbs=rankings.elevation.map(r=>[number(r.ascent_m)+' m',[r.date,sessionCity(r)],'#session='+encodeURIComponent(r.session_id)]);
 const visits=ranking.map(r=>[r.city,distance(r.distance_m),'#view=map',r.runs+(r.runs===1?' run':' runs')]);
 host.innerHTML=`<div class="cards record-stats">
  ${fact('Longest running streak',streaks)}
  ${fact('Biggest week',weeks)}
  ${fact('Biggest month',months)}
  ${fact('Most elevation gain',climbs)}
  ${fact('Most visited city',visits,cities?'—':cityValue)}
  ${fact('Cities explored',[[cityValue,'','#view=map']],cityValue,false)}
 </div>${cityError?'<button type="button" class="runner-cities-retry">Retry cities</button>':''}`;
 host.querySelector('.runner-cities-retry')?.addEventListener('click',onRetryCities);
 renderStartHours(document.querySelector('#runner-hours'),hours);
}

export function renderStartHours(host,hours){
 const peak=Math.max(0,...hours),top=Math.max(1,Math.ceil(peak/5)*5);
 const total=hours.reduce((sum,value)=>sum+value,0);
 host.innerHTML=`<div class="runner-hour-axis"><span>${top}</span><span>${number(top/2)}</span><span>0</span></div><div class="runner-hour-bars" role="group" aria-label="Runs by local start hour">${hours.map((count,hour)=>{
  const label=String(hour).padStart(2,'0');
  const text=label+':00 - '+label+':59\n'+count+' runs - '+(total?number(count/total*100,1):'0')+'%';
  return `<button type="button" class="runner-hour" data-tooltip="${esc(text)}" aria-label="${esc(text.replace('\n',', '))}"><span class="runner-hour-fill${count===peak&&count?' peak':''}" style="height:${count/top*100}%"></span><span class="runner-hour-label">${label}</span></button>`;
 }).join('')}</div>`;
}
