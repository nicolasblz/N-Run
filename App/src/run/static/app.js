import {mountShell} from './shell.js';
import {renderRunningFacts,recordTooltip,bindRecordRankings} from './runner_card.js';
import {rankingCards} from './score_rankings.js';
import {renderSessionMeasurements} from './session_detail.js';
import {createRouteMap,attachRouteMap} from './maps.js';
import {createGear} from './gear.js';
import {createPlanning} from './planning.js';
import {menuOrder,esc,number as num,pace,duration,category,categoryText,categoryParts,categoryColor,km,heartRateColors,paceColors,sessionName,sessionCity} from './format.js';
import {plot,pie} from './charts.js';
import {paceComparison,personalRecords,previousYearDate,hideShortIslands,cadenceComparison} from './progress_stats.js';
import {readRoute,filterRuns,logMetrics,logMetricValue,syncStatus,periods,sessionsInPeriod,recentDays,localDateKey,sessionComparison} from './ui_state.js';

mountShell();
const $=s=>document.querySelector(s);
bindRecordRankings($('#runner-card'));
function dismissPopovers(target){
 document.querySelectorAll('#category-filter[open],.stat-comparison[open]').forEach(panel=>{if(!target||!panel.contains(target))panel.open=false});
 document.querySelectorAll('.plot .tooltip:not([hidden])').forEach(tip=>{
  const host=tip.closest('.plot').parentElement;
  if(!target||!host.contains(target)){tip.hidden=true;host.dispatchEvent(new Event('dismiss-popover'))}
 });
}
document.addEventListener('pointerdown',event=>dismissPopovers(event.target),true);
document.addEventListener('keydown',event=>{if(event.key==='Escape')dismissPopovers(null)},true);
let datasetVersion=0;
let runnerCities,runnerCitiesRequest,runnerCitiesError=false;
let data,progressData,progressRequest,efforts,effortsRequest,maximumSpeed,maximumSpeedRequest,logScroll=0;
const details=new Map();
let eventNames={};
async function api(path,options={}){
 const version=datasetVersion,controller=new AbortController(),timer=setTimeout(()=>controller.abort(),60000);
 try{const r=await fetch(new URL('.'+path,import.meta.url),{...options,signal:controller.signal}),d=await r.json();if(!r.ok)throw Error(d.error||r.statusText);if(version!==datasetVersion)throw Error('Dataset updated. Reload the page.');return d}
 catch(e){if(e.name==='AbortError')throw Error('Loading timed out. Please retry.');throw e}
 finally{clearTimeout(timer)}
}
function table(headers,rows,rowColors=[]){return `<table><thead><tr>${headers.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map((r,i)=>`<tr${rowColors[i]?` style="--row-color:${rowColors[i]}"`:''}>${r.map(v=>`<td>${v??'—'}</td>`).join('')}</tr>`).join('')}</tbody></table>`}
function link(s){return `<a href="#session=${encodeURIComponent(s.session_id)}" class="run" data-session="${esc(s.session_id)}">${esc(sessionName(s,eventNames))}</a>`}
function loadProgress(){
 if(progressData)return Promise.resolve(progressData);
 progressRequest??=api('/api/progress').then(d=>progressData=d).finally(()=>{progressRequest=null});
 return progressRequest;
}
function renderPaceStats(){
 $('#pace-stats').innerHTML=[160,190].map(hr=>{
  const {value,change}=paceComparison(progressData?.cardiac??data?.pace_summary??[],hr);
  const rounded=change==null?null:Math.round(change*10)/10;
  const days=progressData?.cardiac??data?.pace_summary??[],latest=days.at(-1),beforeDate=latest?previousYearDate(latest.date):'',before=days.find(d=>d.date===beforeDate);
  const trend=rounded==null?'':`<details class="stat-comparison"><summary class="pace-change ${rounded>0?'improved':rounded<0?'declined':'unchanged'}" aria-label="Year-over-year change at ${hr} bpm">${rounded>0?'↑ ':rounded<0?'↓ ':''}${num(Math.abs(rounded),1)}% <span class="change-period">vs. 1 year ago</span></summary><div>${esc(beforeDate)}: ${pace(before?.paces[String(hr)]?.seconds_per_km)}<br>${esc(latest?.date)}: ${pace(value)}</div></details>`;
  return `<div class="card">Pace at ${hr} bpm<div class="pace-stat-value"><strong>${pace(value)}</strong>${trend}</div></div>`;
 }).join('');
 const cadence=cadenceComparison(progressData?.running_dynamics??[]);
 const rounded=cadence.change==null?null:Math.round(cadence.change*10)/10;
 const display=value=>value==null?'—':num(value,1)+' spm';
 const trend=rounded==null?'':`<details class="stat-comparison"><summary class="pace-change unchanged" aria-label="Year-over-year cadence change">${rounded>0?'↑ ':rounded<0?'↓ ':''}${num(Math.abs(rounded),1)}% <span class="change-period">vs. 1 year ago</span></summary><div>${esc(cadence.beforeDate)}: ${display(cadence.before)}<br>${esc(cadence.date)}: ${display(cadence.value)}</div></details>`;
 $('#pace-stats').insertAdjacentHTML('beforeend',`<div class="card">Cadence at 6:30/km<div class="pace-stat-value"><strong>${display(cadence.value)}</strong>${trend}</div></div>`);
}
const planning=createPlanning($('#planning-content'),{request:api,onOpen:id=>navigate('#session='+encodeURIComponent(id))});
const gear=createGear($('#gear-content'),{request:api});
const routeMap=createRouteMap($('#map-content'),{onOpen:id=>navigate('#session='+encodeURIComponent(id))});
const logSortKeys=['date','description','city','category','distance_m','timer_s','pace_s_per_km','avg_heart_rate_bpm'];
let routeVersion=0,currentURL='',sort='date',direction='desc',logMetric='hr_score';
function saveScroll(){history.replaceState({...history.state,scroll:scrollY,logScroll:$('#log').scrollTop},'',location.href)}
async function view(id,weatherOnly=false){
 document.querySelectorAll('main>section').forEach(s=>s.hidden=s.id!==id);
 const progressTab=readRoute(location.hash).progressTab;
 $('#progress-subnav').hidden=id!=='progress';
 document.querySelector('nav [data-view="progress"]').setAttribute('aria-expanded',String(id==='progress'));
 $('#progress-cardiac').hidden=progressTab!=='cardiac';
 $('#progress-dynamics').hidden=progressTab!=='dynamics';
 document.querySelectorAll('[data-progress-tab]').forEach(button=>{
  const active=id==='progress'&&button.dataset.progressTab===progressTab;
  button.classList.toggle('selected',active);button.setAttribute('aria-current',active?'page':'false');
 });
 document.querySelectorAll('[data-view]').forEach(b=>{b.classList.toggle('selected',b.dataset.view===id);b.setAttribute('aria-current',b.dataset.view===id?'page':'false')});
 if(id==='map')await routeMap.show(eventNames,String(datasetVersion));
 if(id==='gear')await gear.show(data.sessions,eventNames);
 if(id==='planning')await planning.show(data.sessions,eventNames);
 if(id==='overview'&&!progressData)loadProgress().then(()=>renderPaceStats()).catch(()=>{});
 if(id==='progress')await progress(weatherOnly);
 if(id==='runner-card')loadRecords();
}
function navigate(hash){saveScroll();history.pushState({from:location.hash||'#view=overview'},'',hash);renderRoute(true)}
async function renderRoute(focus=false,weatherOnly=false){
 if(!data)return;
 if(currentURL===location.href&&!focus)return;currentURL=location.href;
 const version=++routeVersion,r=readRoute(location.hash);
 try{
 if(r.view==='history'){
  for(const [id,key] of [['search','q'],['category','category'],['from','from'],['to','to']])$('#'+id).value=r.params.get(key)||'';
  const metric=r.params.get('metric'),sortKey=r.params.get('sort');
  logMetric=logMetrics.has(metric)?metric:'hr_score';
  sort=logSortKeys.includes(sortKey)||sortKey===logMetric?sortKey:'date';
  direction=r.params.get('direction')==='asc'?'asc':'desc';
  log();$('#log').scrollTop=history.state?.logScroll??0;
 }
 if(r.view==='detail')await detail(r.session,version);else await view(r.view,weatherOnly);
 if(version!==routeVersion)return;
 window.scrollTo(0,history.state?.scroll??0);
 if(focus){const h=$('#'+r.view+' h1');if(h){h.tabIndex=-1;h.focus({preventScroll:true})}}
 }catch(e){if(version===routeVersion)$('#error').textContent=e.message}
}
window.addEventListener('popstate',()=>renderRoute(true));
window.addEventListener('hashchange',()=>renderRoute());
document.querySelectorAll('nav button').forEach(button=>button.onclick=()=>{
 if(button.dataset.view==='progress'){
  const submenu=$('#progress-subnav');
  submenu.hidden=!submenu.hidden;
  button.setAttribute('aria-expanded',String(!submenu.hidden));
  return;
 }
 navigate(button.dataset.progressTab?'#view=progress&tab='+button.dataset.progressTab:'#view='+button.dataset.view);
});
$('#back').onclick=()=>{if(history.state?.from)history.back();else navigate('#view=history')};
$('#progress-retry').onclick=()=>view('progress');
document.addEventListener('click',e=>{const a=e.target.closest('[data-session],a[href^="#view="]');if(!a||e.button!==0||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey)return;e.preventDefault();navigate(a.getAttribute('href'))});
function syncCategoryMenu(){
 const value=$('#category').value;
 $('#category-caption').textContent=value?categoryText(value):'All categories';
 $('#category-menu').querySelectorAll('[data-category]').forEach(button=>button.setAttribute('aria-checked',String(button.dataset.category===value)));
}
function renderCategoryMenu(runs){
 const option=(value,label,parent)=>`<button type="button" role="menuitemradio" aria-checked="false" data-category="${esc(value)}" class="${parent?'category-parent':'category-child'}">${esc(label)}</button>`;
 let html=option('','All categories',true);
 for(const root of menuOrder(new Set(runs.map(s=>s.category.split('/')[0])),c=>categoryParts(c)[0])){
  html+=option(root,categoryParts(root)[0],true);
  for(const sub of menuOrder(new Set(runs.filter(s=>s.category.startsWith(root+'/')).map(s=>s.category)),c=>categoryParts(c).at(-1)))html+=option(sub,categoryParts(sub).at(-1),false);
 }
 const menu=$('#category-menu'),panel=$('#category-filter'),summary=panel.querySelector('summary');
 menu.innerHTML=html;
 menu.onclick=event=>{
  const button=event.target.closest('[data-category]');if(!button)return;
  $('#category').value=button.dataset.category;panel.open=false;updateFilters();summary.focus();
 };
 panel.onkeydown=event=>{
  if(event.key==='Escape'){panel.open=false;summary.focus();return}
  if(!['ArrowDown','ArrowUp','Home','End'].includes(event.key))return;
  event.preventDefault();panel.open=true;
  const buttons=[...menu.querySelectorAll('button')],current=buttons.indexOf(document.activeElement);
  const index=event.key==='Home'?0:event.key==='End'?buttons.length-1:current<0?(event.key==='ArrowUp'?buttons.length-1:0):(current+(event.key==='ArrowUp'?-1:1)+buttons.length)%buttons.length;
  buttons[index]?.focus();
 };
 panel.onfocusout=event=>{if(!panel.contains(event.relatedTarget))panel.open=false};
 syncCategoryMenu();
}
function clampLogNames(){
 for(const el of document.querySelectorAll('#log a.run,#log-mobile a.run')){
  if(!el.getClientRects().length)continue;
  const full=el.dataset.fullName??el.textContent;el.dataset.fullName=full;el.title=full;el.setAttribute('aria-label',full);el.textContent=full;
  const limit=parseFloat(getComputedStyle(el).lineHeight)*2+.5;
  if(el.scrollHeight<=limit)continue;
  const words=full.trim().split(/\s+/);let low=0,high=words.length;
  while(low<high){const mid=Math.ceil((low+high)/2);el.textContent=words.slice(0,mid).join(' ')+' ...';if(el.scrollHeight<=limit)low=mid;else high=mid-1}
  el.textContent=low?words.slice(0,low).join(' ')+' ...':'...';
 }
 fitLogHeight();
}
function fitLogHeight(){
 const host=$('#log');if(!host.getClientRects().length||matchMedia('(max-width:700px)').matches)return;
 const top=host.getBoundingClientRect().top,available=$('#history').getBoundingClientRect().bottom-top;
 const scrollbar=host.offsetHeight-host.clientHeight;
 const bottoms=[...host.querySelectorAll('tbody tr')].map(row=>row.getBoundingClientRect().bottom-top+host.scrollTop);
 const last=bottoms.filter(bottom=>bottom<=available-scrollbar+.5).at(-1);
 host.style.maxHeight=(last?last+scrollbar:available)+'px';
}
window.addEventListener('resize',()=>{cancelAnimationFrame(clampFrame);clampFrame=requestAnimationFrame(clampLogNames)});
const logWidths=new WeakMap();let clampFrame;
const logNameObserver=new ResizeObserver(entries=>{
 if(entries.some(({target,contentRect})=>{const changed=logWidths.get(target)!==contentRect.width;logWidths.set(target,contentRect.width);return changed&&contentRect.width>0})){
  cancelAnimationFrame(clampFrame);clampFrame=requestAnimationFrame(clampLogNames);
 }
});
for(const id of ['log','log-mobile'])logNameObserver.observe($('#'+id));
function sortLogBy(key){
 direction=sort===key&&direction==='desc'?'asc':'desc';
 sort=key;
 updateFilters();
}
function renderLogMetricControls(selector){
 const host=$(selector),[label]=logMetrics.get(logMetric),active=sort===logMetric;
 const arrow=active?(direction==='asc'?'↑':'↓'):'↕';
 const nextDirection=active&&direction==='desc'?'ascending':'descending';
 const options=menuOrder(logMetrics,([key,[name]])=>name).map(([key,[name]])=>`<option value="${esc(key)}"${key===logMetric?' selected':''}>${esc(name)}</option>`).join('');
 host.innerHTML=`<div class="log-metric-controls"><select aria-label="Extra training log metric">${options}</select><button class="log-metric-sort" type="button" data-active="${active}" aria-label="Sort by ${esc(label)} ${nextDirection}" title="Sort by ${esc(label)} ${nextDirection}">${arrow}</button></div>`;
 host.querySelector('select').onchange=event=>{
  if(active)sort=event.target.value;
  logMetric=event.target.value;
  updateFilters();
  $(selector+' select')?.focus({preventScroll:true});
 };
 host.querySelector('button').onclick=()=>{
  sortLogBy(logMetric);
  $(selector+' button')?.focus({preventScroll:true});
 };
}
function log(){
 const q=$('#search').value.toLowerCase(),cat=$('#category').value,from=$('#from').value,to=$('#to').value;
 syncCategoryMenu();
 const runs=filterRuns(data.sessions.map(s=>({
  ...s,display_name:sessionName(s,eventNames),city:sessionCity(s),
  endurance_score:data.endurance_scores?.[s.session_id]??null,
  endurance_progress_score:data.endurance_progress_scores?.[s.session_id]??null,
  hr_score:data.hr_scores?.[s.session_id]??null,
  cardiac_drift:data.cardiac_drifts?.[s.session_id]?.percent??null,
  hr_progress_score:data.hr_progress_scores?.[s.session_id]??null,
  performance_score:data.performance_scores?.[s.session_id]??null,
  performance_progress_score:data.performance_progress_scores?.[s.session_id]??null,
 })),{q,category:cat,from,to,sort,direction});
 const active=!!(q||cat||from||to);$('#clear-filters').hidden=!active;
 $('#filter-error').textContent=from&&to&&from>to?'From must be before To.':'';
 const mobile=matchMedia('(max-width:700px)').matches;
 if(!mobile){
 $('#log-mobile').replaceChildren();
 $('#log-mobile-metric').replaceChildren();
 $('#log').innerHTML=table(['Date','Run','City','Category','Distance','Time','Pace','HR',logMetrics.get(logMetric)[0]],runs.map(s=>[esc(s.date),link(s)+(s.recovery_label?`<div class="muted">${esc(s.recovery_label)}</div>`:''),esc(s.city),category(s.category,{dot:false}),km(s.distance_m),duration(s.timer_s),pace(s.pace_s_per_km),num(s.avg_heart_rate_bpm),logMetricValue(s,logMetric)]),runs.map(s=>categoryColor(s.category)));
 $('#log').querySelectorAll('th').forEach((th,i)=>{
  const key=logSortKeys[i]??logMetric,active=sort===key;
  th.setAttribute('scope','col');
  if(active)th.setAttribute('aria-sort',direction==='asc'?'ascending':'descending');
  if(i===logSortKeys.length)return;
  th.innerHTML=`<button type="button">${th.textContent}${active?(direction==='asc'?' ↑':' ↓'):''}</button>`;
  th.firstChild.onclick=()=>{
   sortLogBy(key);
   $(`#log th:nth-child(${i+1}) button`)?.focus({preventScroll:true});
  };
 });
 renderLogMetricControls('#log th:last-child');
 }else{
 $('#log').replaceChildren();
 renderLogMetricControls('#log-mobile-metric');
 const [label]=logMetrics.get(logMetric);
 $('#log-mobile').innerHTML=runs.map(s=>`<article class="mobile-run" style="--row-color:${categoryColor(s.category)}"><div class="row-meta"><time>${esc(s.date)}</time>${category(s.category,{dot:false,subcategoryFirst:true})}</div>${link(s)}${s.recovery_label?`<div class="muted">${esc(s.recovery_label)}</div>`:''}<div class="run-measures"><span>${km(s.distance_m)}</span><span>${duration(s.timer_s)}</span><span>${pace(s.pace_s_per_km)}</span>${s.city?`<span class="run-city">${esc(s.city)}</span>`:''}</div><div class="log-mobile-value"><span>${esc(label)}</span><strong>${logMetricValue(s,logMetric)}</strong></div></article>`).join('');
 }
 $('#log-empty').hidden=!!runs.length;$('#log').hidden=!runs.length;
 clampLogNames();
}
matchMedia('(max-width:700px)').addEventListener('change',()=>{if(data)log()});
function updateFilters(){
 const p=new URLSearchParams({view:'history'});for(const [id,key] of [['search','q'],['category','category'],['from','from'],['to','to']])if($('#'+id).value)p.set(key,$('#'+id).value);
 p.set('metric',logMetric);p.set('sort',sort);p.set('direction',direction);history.replaceState(history.state,'','#'+p);currentURL=location.href;log();
}
function clearFilters(){for(const id of ['search','category','from','to'])$('#'+id).value='';updateFilters()}
function sessionCategory(type){
 return `<div class="session-category" style="--row-color:${categoryColor(type)}"><span class="mix-band" aria-hidden="true"></span>${category(type,{dot:false})}</div>`;
}
async function detail(id,version=routeVersion){
 await view('detail');$('#detail-content').innerHTML='<p>Loading…</p>';
 const origin=readRoute(history.state?.from||'#view=history').view;
 $('#back').textContent=origin==='overview'?'← Back to overview':origin==='progress'?'← Back to progress':origin==='planning'?'← Back to planning':origin==='map'?'← Back to map':origin==='gear'?'← Back to gear':origin==='runner-card'?'← Back to Run Card':'← Back to training log';
 if(!details.has(id))details.set(id,await api('/api/session/'+encodeURIComponent(id)));
 if(version!==routeVersion)return;
 const detailData=details.get(id),s=detailData.session;
 const weather=['temperature_c','relative_humidity_pct'].filter(key=>Number.isFinite(s[key]));
 $('#detail-content').innerHTML=`
 <div class="session-heading">
  <time datetime="${esc(s.date)}">${esc(s.date)}</time>
  <div class="session-heading-title">
   ${sessionCategory(s.category)}
   <h1>${esc(sessionName(s,eventNames))}</h1>
   ${s.recovery_label?`<p>${esc(s.recovery_label)}</p>`:''}
  </div>
  ${weather.length?`<dl class="session-weather">${weather.map(key=>
   `<div class="card"><dt>${logMetrics.get(key)[0]}</dt><dd>${logMetricValue(s,key)}</dd></div>`
  ).join('')}</dl>`:''}
 </div>
 <div class="cards session-cards">
  <div class="card">Distance<strong>${km(s.distance_m)}</strong></div>
  <div class="card">Time<strong>${duration(s.timer_s)}</strong></div>
  <div class="card">Average pace<strong>${pace(s.pace_s_per_km)}</strong></div>
  <div class="card session-heart-rate"><div>Heart rate<strong>${num(detailData.recorded_summary?.avg_heart_rate_bpm??s.avg_heart_rate_bpm)} bpm</strong></div><div class="session-heart-rate-drift"${detailData.cardiac_drift?` title="${num(detailData.cardiac_drift.session_coverage*100)}% of retained effort time matched"`:''}><span>Cardiac drift</span><strong>${detailData.cardiac_drift?((detailData.cardiac_drift.percent>0?'+':'')+detailData.cardiac_drift.percent.toFixed(1)+'%'):'—'}</strong>${Number.isFinite(detailData.cardiac_drift?.session_coverage)?`<small>${num(detailData.cardiac_drift.session_coverage*100)}% matched</small>`:''}</div></div>
 </div>
 <div class="cards session-score-cards">
  ${[
   ['Performance','performance',s.performance_score,s.performance_progress_score],
   ['HR','hr',s.hr_score,s.hr_progress_score],
   ['Endurance','endurance',s.endurance_score,s.endurance_progress_score],
  ].map(([label,family,score,progress])=>`<div class="card score-panel score-${family}">
   <div class="score-panel-title">${label} score</div>
   <div class="score-panel-value">${num(score)}<span>/ 100</span></div>
   <div class="score-panel-track" aria-hidden="true"><span style="width:${Number.isFinite(score)?Math.max(0,Math.min(100,score)):0}%"></span></div>
   <div class="score-panel-progress"><span>${label} progress score</span><strong>${num(progress)}</strong></div>
  </div>`).join('')}
 </div>
 `;
 const shoes=document.createElement('div');shoes.className='session-shoes';$('#detail-content').append(shoes);gear.attach(shoes,id,detailData.recorded_laps);
 const comparison=sessionComparison(s,data.sessions,data.event_efforts,eventNames);
 const route=document.createElement('article');
 route.innerHTML='<h2>Route</h2><div class="session-route"></div>';
 if(comparison.values.length){
  const panels=document.createElement('div');
  panels.className='session-analysis';
  const card=document.createElement('article');
  const hasCurrent=comparison.values.some(point=>point.highlighted);
  const parts=categoryParts(s.category);
  const comparisonType=s.category.startsWith('performance/')?'races and tests':
   s.category.startsWith('specific/')?parts.join(' '):parts.at(-1)+' sessions';
  card.innerHTML=`<h2>Effort intensity &amp; duration</h2>
   <p class="session-comparison-note" style="--comparison-color:${comparison.color}">Compared only with <span>${esc(comparisonType)}</span></p>
   <div class="session-comparison"></div>`+
   (hasCurrent?'':'<p class="muted">No comparable effort in this session.</p>');
  panels.append(card,route);
  $('#detail-content').append(panels);
  plot(card.querySelector('.session-comparison'),[{...comparison,opacity:.72}],{
   scatter:true,xPace:true,reverseX:true,yDuration:true,xLabel:'Average pace (min/km)',yLabel:comparison.label,
   xStep:10,yStep:s.category==='sprint'?10:5*60,
   showLegend:false,onSelect:point=>{if(point.session_id!==id)navigate('#session='+encodeURIComponent(point.session_id))}
  });
 }else $('#detail-content').append(route);
 attachRouteMap(route.querySelector('.session-route'),id,s);
 renderSessionMeasurements($('#detail-content'),detailData);

}
async function fetchEfforts(){
 if(efforts)return efforts;
 effortsRequest??=api('/api/efforts').then(d=>efforts=d).finally(()=>{effortsRequest=null});
 return effortsRequest;
}
function renderRecords(){
 $('#record-stats').innerHTML=personalRecords(efforts??[],data.sessions,maximumSpeed).map(({label,ranking,record,pace:recordPace,distance:recordDistance,speed:recordSpeed})=>{
  const value=recordSpeed!=null?num(recordSpeed,1)+' km/h':recordDistance!=null?km(recordDistance):label==='Maximum speed'?(maximumSpeed===undefined?'…':'—'):efforts?duration(record?.duration_s):'…';
  const tip=recordTooltip(ranking.map(r=>[
   recordSpeed!=null?num(r.speed_mps*3.6,1)+' km/h':recordDistance!=null?km(r.distance_m):duration(r.duration_s),
   pace(r.pace_s_per_km),r.date
  ]));
  const content=`<span class="record-name">${label}</span><strong>${value}</strong><div class="record-meta"><small>${pace(recordPace)}</small>${record?`<time datetime="${esc(record.date)}">${esc(record.date)}</time>`:''}</div>${tip}`;
  return record?`<a class="card record-card" href="#session=${encodeURIComponent(record.session_id)}" data-session="${esc(record.session_id)}" aria-label="${esc(label+' record: '+value+', '+record.date)}">${content}</a>`:`<div class="card record-card">${content}</div>`;
 }).join('');
}
function renderRunnerFacts(){
 renderRunningFacts($('#runner-facts'),{sessions:data.sessions,timeZone:data.timezone??'UTC',cities:runnerCities,cityError:runnerCitiesError,onRetryCities:loadRunnerCities});
}
async function loadRunnerCities(){
 if(runnerCities!==undefined)return;
 const version=datasetVersion;
 runnerCitiesError=false;
 renderRunnerFacts();
 try{
  runnerCitiesRequest??=api('/api/cities').then(value=>runnerCities=value).finally(()=>{runnerCitiesRequest=null});
  await runnerCitiesRequest;
 }catch(error){if(version===datasetVersion)runnerCitiesError=true}
 if(data&&version===datasetVersion)renderRunnerFacts();
}
async function loadRecords(){
 const maxHr=data.max_heart_rate_bpm;
 $('#runner-max-hr').textContent=maxHr==null?'—':num(maxHr)+' bpm';
 renderRecords();
 renderRunnerFacts();
 loadRunnerCities();
 try{
  if(maximumSpeed===undefined)maximumSpeedRequest??=api('/api/maximum-speed').then(value=>maximumSpeed=value).finally(()=>{maximumSpeedRequest=null});
  await Promise.all([fetchEfforts().then(()=>renderRecords()),maximumSpeed===undefined?maximumSpeedRequest:Promise.resolve(maximumSpeed)]);renderRecords();
 }catch(e){$('#record-stats').innerHTML='<button class="card" id="retry-records">Retry loading records</button>';$('#retry-records').onclick=loadRecords}
}
async function progress(weatherOnly=false){
 if(!progressData){
  const status=$('#progress-status'),retry=$('#progress-retry');
  status.hidden=false;status.textContent='Loading…';retry.hidden=true;for(const id of ['hr-chart','inverse-chart','cadence-chart','stride-length-chart','vertical-oscillation-chart','vertical-ratio-chart','ground-contact-chart'])$('#'+id).innerHTML='<div class="chart-loading" aria-label="Loading chart"></div>';
  try{await loadProgress();renderPaceStats();status.hidden=true;$('#error').textContent=''}
  catch(e){status.textContent='Unable to load progress: '+e.message;retry.hidden=false;return}
 }
 if(readRoute(location.hash).view!=='progress')return;
 if(readRoute(location.hash).progressTab==='dynamics'){
 const dynamics=[
  ['cadence','cadence_spm','Cadence','spm',1,1],
  ['stride-length','step_length_m','Stride length','m',2,1],
  ['vertical-oscillation','vertical_oscillation_mm','Vertical oscillation','cm',1,.1],
  ['vertical-ratio','vertical_ratio_pct','Vertical ratio','%',1,1],
  ['ground-contact','contact_time_ms','Ground contact time','ms',0,1],
 ];
 for(const [id,key,label,unit,digits,scale] of dynamics){
  const series=[[240,'#38008e'],[300,'#6300cb'],[390,'#b77ae0']].map(([target,color])=>({
   label:pace(target),color,bridgeGaps:true,
   values:hideShortIslands((progressData.running_dynamics??[]).map(day=>({x:Date.parse(day.date),y:day.paces?.[target]?.[key]==null?null:day.paces[target][key]*scale}))),
  }));
  plot($('#'+id+'-chart'),series,{smooth:true,unit,yDigits:digits,timeRange:true,endLabels:true,selectSeries:true,selectLabel:'Pace curve',formatValue:v=>num(v,digits)+(unit==='%'?'':' ')+unit});
 }
  return;
 }
 const settings=progressData.settings;
 const targets=settings.targets_bpm.map(String).reverse();
 plot($('#hr-chart'),targets.map(k=>({label:k+' bpm',color:heartRateColors[k],bridgeGaps:true,values:progressData.cardiac.map(d=>({x:Date.parse(d.date),y:d.paces[k]?.seconds_per_km??null,note:d.paces[k]?.extrapolated?'Extrapolated':''}))})),{smooth:true,temperatures:progressData.temperatures,paceAxis:true,endLabels:true,selectSeries:true,selectLabel:'Heart rate curve',timeRange:true,onSelect:p=>openInspection(p,'pace')});
 plot($('#inverse-chart'),settings.targets_pace.map(k=>({label:pace(k),color:paceColors[k],bridgeGaps:true,values:progressData.cardiac.map(d=>({x:Date.parse(d.date),y:d.heart_rates[String(k)],note:d.heart_rate_extrapolated[String(k)]?'Extrapolated':''}))})),{smooth:true,temperatures:progressData.temperatures,unit:'bpm',endLabels:true,selectSeries:true,selectLabel:'Pace curve',timeRange:true,onSelect:p=>openInspection(p,'hr')});
 const last=progressData.cardiac.at(-1);
 $('#hr-latest').innerHTML=last?table(['HR',`${settings.history_days}-day pace`],targets.map(k=>[k+' bpm',pace(last.paces[k]?.seconds_per_km)])):'';
 $('#inverse-latest').innerHTML=last?table(['Pace',`${settings.history_days}-day HR`],[...settings.targets_pace].sort((a,b)=>a-b).map(k=>[pace(k),last.heart_rates[String(k)]==null?'—':num(last.heart_rates[String(k)])+' bpm'])):'';
 const now=new Date(),today=[now.getFullYear(),String(now.getMonth()+1).padStart(2,'0'),String(now.getDate()).padStart(2,'0')].join('-');
 const picker=$('#model-date');picker.min=progressData.cardiac[0]?.date||'';picker.max=today;picker.value||=today;
 picker.onchange=updateInspection;
 document.querySelectorAll('[name="model-metric"]').forEach(input=>input.onchange=picker.onchange);
 $('#model-form').onsubmit=event=>{event.preventDefault();updateInspection()};
 if(!weatherOnly||$('#model-form').getAttribute('aria-busy')==='true')updateInspection();
}
function openInspection(point,metric){$('#model-date').value=new Date(point.x).toISOString().slice(0,10);document.querySelector(`[name="model-metric"][value="${metric}"]`).checked=true;updateInspection();$('#model-details').scrollIntoView({block:'start',behavior:'smooth'})}
let inspectionRequest=0;
function updateInspection(){inspectionRequest++;$('#model-result').hidden=true;$('#model-chart').replaceChildren();$('#model-support').textContent='';$('#model-form').setAttribute('aria-busy','false');if($('#model-form').checkValidity())inspectModel()}
async function inspectModel(){
 const request=++inspectionRequest;
 const hr=document.querySelector('[name="model-metric"]:checked').value==='hr';
 $('#model-form').setAttribute('aria-busy','true');$('#model-result').hidden=false;$('#model-chart').replaceChildren();$('#model-support').textContent='Loading…';
 try{
 const d=await api('/api/progress/inspect?date='+encodeURIComponent($('#model-date').value));
 if(request!==inspectionRequest)return;
 $('#model-support').textContent=`${d.support_days} training days | ${num(d.support_minutes)} usable minutes`+(d.reason?' | '+d.reason.replaceAll('_',' '):'');
 const point=w=>hr?{x:w.pace_s_per_km,y:w.heart_rate_bpm}:{x:w.heart_rate_bpm,y:w.pace_s_per_km};
  const curve=d.curve;
  if(!curve.length){$('#model-chart').innerHTML='<p>No supported estimate.</p>';return}
 plot($('#model-chart'),[{label:'Observed',scatter:true,color:'#9acced',opacity:.6,radius:2,values:d.observations.map(w=>({...point(w),description:w.date+' | '+w.session_id}))},{label:'Fitted',color:hr?paceColors[255]:'#153f73',values:curve.map(point)}],hr?{smooth:true,unit:'bpm',xPace:true}:{smooth:true,paceAxis:true,xUnit:'bpm'});
 }catch(e){if(request===inspectionRequest)$('#model-support').textContent='Unable to load estimate. Try again.'}
 finally{if(request===inspectionRequest)$('#model-form').setAttribute('aria-busy','false')}
}
let mixPeriod='All';
function renderTrainingMix(){
 const categories=new Map(),groups=new Map();
 for(const s of sessionsInPeriod(data.sessions,mixPeriod))categories.set(s.category,(categories.get(s.category)||0)+1);
 for(const [c,n] of categories){const root=c.split('/')[0];groups.set(root,(groups.get(root)||0)+n)}
 const ordered=[...groups].sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0]));
 const children=[...categories].sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0])).map(([c,n])=>({label:categoryText(c),html:category(c,{subcategoryFirst:true,dot:false}),color:categoryColor(c),count:n}));
 pie($('#mix'),ordered.map(([c,n])=>({label:categoryParts(c)[0],color:categoryColor(c),count:n})),children);
 const controls=$('#mix-period');
 controls.innerHTML=periods.map(r=>`<button type="button" data-period="${r}" aria-pressed="${mixPeriod===r}">${r}</button>`).join('');
 controls.onclick=event=>{const button=event.target.closest('[data-period]');if(!button)return;mixPeriod=button.dataset.period;renderTrainingMix();controls.querySelector(`[data-period="${mixPeriod}"]`).focus()};
}
function renderScoreRankings(){
 $('#score-rankings').innerHTML=rankingCards({
  sessions:data.sessions,eventNames,
  scoreMaps:{performance:data.performance_scores,hr:data.hr_scores,endurance:data.endurance_scores},
 });
}
function renderRecentDays(){
 const today=localDateKey(),weekday=new Intl.DateTimeFormat('en-GB',{weekday:'short',timeZone:'UTC'}),dateLabel=new Intl.DateTimeFormat('en-GB',{day:'numeric',month:'short',timeZone:'UTC'});
 $('#latest').innerHTML=`<ol class="recent-days">${recentDays(data.sessions,today).map(day=>`<li class="recent-day"><time datetime="${day.date}"><strong>${day.date===today?'Today':weekday.format(new Date(day.date))}</strong><span>${dateLabel.format(new Date(day.date))}</span></time><div class="recent-day-sessions">${day.sessions.map(s=>`<div class="recent-session" style="--row-color:${categoryColor(s.category)}"><span class="mix-band" aria-hidden="true"></span><div>${link(s)}${s.recovery_label?`<div class="muted">${esc(s.recovery_label)}</div>`:''}</div></div>`).join('')}</div></li>`).join('')}</ol>`;
}
async function init(weatherOnly=false){try{
 const [dashboard,names]=await Promise.all([api('/api/dashboard'),api('/api/events')]);data=dashboard;eventNames=names;const good=data.sessions.filter(s=>s.status==='ok');
 $('#overview-empty').hidden=good.length>0;
 $('#totals').innerHTML=[['Runs recorded',good.length],['Total distance',num(good.reduce((a,s)=>a+s.distance_m,0)/1000)+' km'],['Total time',num(good.reduce((a,s)=>a+s.timer_s,0)/3600)+' h']].map(([l,v])=>`<div class="card">${l}<strong>${v}</strong></div>`).join('');
 plot($('#volume'),[{label:'Weekly distance',color:'#6300cb',opacity:.5,width:1.7,tooltipMode:'nearest',values:data.overview.weekly.map(w=>({x:Date.parse(w.date),y:w.distance_m/1000,note:w.partial?'Incomplete week':''}))},{label:`${data.recent_history_days}-day trend`,color:'#6300cb',opacity:1,width:2.6,values:data.overview.trend.map(w=>({x:Date.parse(w.date),y:w.km_per_week}))}],{unit:'km/week',zero:true,timeRange:true});
 renderTrainingMix();renderRecentDays();renderScoreRankings();
 renderCategoryMenu(good);
 ['search','category','from','to'].forEach(id=>$('#'+id).oninput=updateFilters);$('#clear-filters').onclick=clearFilters;$('#empty-clear').onclick=clearFilters;log();
 renderPaceStats();await renderRoute(false,weatherOnly);
 }catch(e){$('#error').textContent='Unable to load training data: '+e.message}}
init();

let lastJobId=null,syncPolling=false,observedRunning=false,syncTimer;
async function pollSync(){
 if(syncPolling)return;syncPolling=true;
 try{
  const s=await api('/api/sync/status'),running=s.status==='running';
  document.querySelectorAll('[data-sync]').forEach(b=>b.disabled=running||s.sync_api_version!==1);
  $('#sync-panel').setAttribute('aria-busy',String(running));
  $('#sync-status').textContent=syncStatus(s);
  if(running)observedRunning=true;
  if(s.status==='complete'&&s.process_result&&(lastJobId!==s.id||observedRunning)){
   const hadJob=observedRunning||lastJobId!==null;lastJobId=s.id;observedRunning=false;
   if(hadJob){
    const weatherOnly=Boolean(s.weather_result);
    datasetVersion++;inspectionRequest++;data=undefined;progressData=undefined;progressRequest=undefined;
    if(!weatherOnly||!efforts){efforts=undefined;effortsRequest=undefined;maximumSpeed=undefined;maximumSpeedRequest=undefined;runnerCities=undefined;runnerCitiesRequest=undefined;runnerCitiesError=false}
    details.clear();currentURL='';await init(weatherOnly)
   }
  }else if(s.id)lastJobId=s.id;
 }catch(e){$('#sync-status').textContent='Unable to load synchronization status.'}
 finally{syncPolling=false;clearTimeout(syncTimer);syncTimer=setTimeout(pollSync,document.hidden?30000:observedRunning?2000:15000)}
}
document.querySelectorAll('[data-sync]').forEach(b=>b.onclick=async()=>{
 document.querySelectorAll('[data-sync]').forEach(button=>button.disabled=true);
 $('#sync-status').textContent='Starting';
 try{const r=await fetch(new URL('./api/sync/'+b.dataset.sync,import.meta.url),{method:'POST'}),s=await r.json();if(!r.ok)throw Error(r.status===404?'Restart the site to enable synchronization.':s.error||'Unable to start synchronization.');lastJobId='pending';await pollSync()}
 catch(e){$('#sync-status').textContent=e.message;document.querySelectorAll('[data-sync]').forEach(button=>button.disabled=false)}
});
pollSync();
document.addEventListener('visibilitychange',()=>{if(!document.hidden)pollSync()});
