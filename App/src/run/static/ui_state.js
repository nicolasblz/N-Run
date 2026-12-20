import {categoryColor,elapsedTime,number,pace,sessionName,estimatedWork} from './format.js';

const quantity=(unit,digits=0,scale=1)=>value=>number(value*scale,digits)+unit;
export const logMetrics=new Map([
 ['endurance_score',['Endurance score',number]],
 ['endurance_progress_score',['Endurance progress score',number]],
 ['hr_score',['HR score',number]],
 ['cardiac_drift',['Cardiac drift',value=>(value>0?'+':'')+number(value,1)+'%']],
 ['hr_progress_score',['HR progress score',number]],
 ['performance_score',['Performance score',number]],
 ['performance_progress_score',['Performance progress score',number]],
 ['max_heart_rate_bpm',['Max HR',quantity(' bpm')]],
 ['ascent_m',['Elevation gain',quantity(' m')]],
 ['descent_m',['Elevation loss',quantity(' m')]],
 ['avg_power_w',['Average power',quantity(' W')]],
 ['avg_cadence_spm',['Average cadence',quantity(' spm')]],
 ['avg_step_length_m',['Stride length',quantity(' m',2)]],
 ['avg_vertical_oscillation_mm',['Vertical oscillation',quantity(' cm',1,.1)]],
 ['avg_vertical_ratio_pct',['Vertical ratio',quantity('%',1)]],
 ['avg_contact_time_ms',['Ground contact time',quantity(' ms')]],
 ['avg_respiration_bpm',['Respiration rate',quantity(' br/min')]],
 ['aerobic_effect',['Aerobic TE',quantity('',1)]],
 ['anaerobic_effect',['Anaerobic TE',quantity('',1)]],
 ['training_load_peak',['Training load',number]],
 ['workout_rpe',['Effort',quantity('/10',1,.1)]],
 ['workout_feel',['Feeling',quantity('%')]],
 ['temperature_c',['Temperature',quantity(' °C',1)]],
 ['relative_humidity_pct',['Humidity',quantity('%')]],
]);
export function logMetricValue(session,key){
 const value=session[key];
 return Number.isFinite(value)?logMetrics.get(key)[1](value):'—';
}

export function readRoute(hash){
 const p=new URLSearchParams(hash.replace(/^#/,''));
 const session=p.get('session');
 return {progressTab:p.get('tab')==='dynamics'?'dynamics':'cardiac',view:session?'detail':['overview','history','planning','progress','gear','map','runner-card'].includes(p.get('view'))?p.get('view'):'overview',session,params:p};
}
export function filterRuns(sessions,{q='',category='',from='',to='',sort='date',direction='desc'}={}){
 if(from&&to&&from>to)return [];
 const sign=direction==='asc'?1:-1;
 return sessions.filter(s=>s.status==='ok'&&(!category||s.category===category||s.category.startsWith(category+'/'))&&(!from||s.date>=from)&&(!to||s.date<=to)&&`${s.display_name??''} ${s.description} ${s.title}`.toLowerCase().includes(q.toLowerCase()))
 .sort((a,b)=>{const x=sort==='description'?(a.display_name??a.description):a[sort],y=sort==='description'?(b.display_name??b.description):b[sort];if(x==null)return y==null?0:1;if(y==null)return -1;return sign*(typeof x==='number'?x-y:String(x).localeCompare(String(y)))||b.session_id.localeCompare(a.session_id)});
}
export function sessionComparison(session,sessions,eventEfforts={},eventNames={}){
 const type=session.category;
 if(!type||type==='other')return {values:[]};
 const event=type.startsWith('performance/');
 const continuous=(type.startsWith('easy/')&&type!=='easy/activation')||type==='long/steady';
 const label=event?'Effort time':continuous?'Run time':'Work time';
 const color=categoryColor(type);
 const values=[];
 for(const run of sessions){
  if(run.status!=='ok'||(event?!run.category?.startsWith('performance/'):run.category!==type))continue;
  const effort=event?eventEfforts[run.session_id]:estimatedWork(run);
  const wholeRun=continuous||run.category==='performance/race';
  const seconds=effort?effort.duration_s:wholeRun?run.timer_s:run.work_s;
  const distance=effort?effort.distance_m:wholeRun?run.distance_m:run.work_distance_m;
  if(!Number.isFinite(seconds)||seconds<=0||!Number.isFinite(distance)||distance<=0)continue;
  const averagePace=1000*seconds/distance;
  values.push({
   x:averagePace,y:seconds,date:run.date,session_id:run.session_id,
   tooltipLines:[sessionName(run,eventNames),'Average pace: '+pace(averagePace),`${label}: ${elapsedTime(seconds)}`],
   highlighted:run.session_id===session.session_id,
  });
 }
 values.sort((a,b)=>Number(a.highlighted)-Number(b.highlighted));
 return {label,color,values};
}

const periodDays={'1M':30,'3M':90,'1Y':365};
export const periods=[...Object.keys(periodDays),'All'];
export function rangeStart(end,range){
 const days=periodDays[range];
 return days?Math.floor(end/86400000)*86400000-(days-1)*86400000:-Infinity;
}
export function localDateKey(now=new Date()){
 return [now.getFullYear(),String(now.getMonth()+1).padStart(2,'0'),String(now.getDate()).padStart(2,'0')].join('-');
}
export function sessionsInPeriod(sessions,period,today=localDateKey()){
 const end=Date.parse(today),start=rangeStart(end,period);
 return sessions.filter(s=>s.status==='ok'&&Date.parse(s.date)>=start&&Date.parse(s.date)<=end);
}
export function recentDays(sessions,today=localDateKey(),count=10){
 const grouped=new Map();
 for(const s of sessionsInPeriod(sessions,'All',today)){
  if(!grouped.has(s.date))grouped.set(s.date,[]);
  grouped.get(s.date).push(s);
 }
 return Array.from({length:count},(_,i)=>{
  const date=new Date(Date.parse(today)-i*86400000).toISOString().slice(0,10);
  const runs=(grouped.get(date)??[]).sort((a,b)=>(a.start_utc??'').localeCompare(b.start_utc??'')||a.session_id.localeCompare(b.session_id));
  return {date,sessions:runs};
 });
}

export function syncSummary(state){
 const count=state.import_result?.downloaded;
 if(state.action!=='sync-activities'||state.status!=='complete'||!Number.isInteger(count)||count<=0)return '';
 const date=new Date(state.last_success_utc??state.finished_utc);
 if(!Number.isFinite(+date))return '';
 return `Last sync: ${date.toLocaleString('en-GB')} - ${count} new ${count===1?'activity':'activities'}`;
}

export function syncStatus(state){
 if(state.sync_api_version!==1)return 'Restart the site to enable synchronization.';
 if(state.status==='error')return state.error||'Synchronization failed. Retry.';
 if(state.status==='running'){
  const label=state.stage||'Starting';
  if(Number.isFinite(state.total)&&Number.isFinite(state.completed))return `${label} - ${state.completed}/${state.total}`;
  if(label==='Listing activities'&&Number.isFinite(state.completed))return `Checking activities - ${state.completed}`;
  return label;
 }
 if(state.status!=='complete')return '';
 if(state.weather_result||['sync-weather','sync-temperatures'].includes(state.action)){
  const pending=(state.weather_result??state.temperature_result)?.missing?.length??0;
  const updated=state.weather_result?.updated??Math.max(0,(state.temperature_result?.requested??0)-pending);
  return `Weather - ${updated} updated - ${pending} pending`;
 }
 return syncSummary(state)||'No new activities';
}

export function topScoredRuns(sessions,scores,limit=5){
 return sessions.filter(session=>session.status==='ok'&&Number.isFinite(scores?.[session.session_id]))
  .sort((a,b)=>scores[b.session_id]-scores[a.session_id]||b.date.localeCompare(a.date)||a.session_id.localeCompare(b.session_id))
  .slice(0,limit);
}
