import {esc,number,pace,km,elapsedTime} from './format.js';
import {plot,colors} from './charts.js';

const metricRows=[[
 ['Elevation gain','ascent_m','m',0,1],['Elevation loss','descent_m','m',0,1],
 ['Average power','avg_power_w','W',0,1],['Average cadence','avg_cadence_spm','spm',0,1],
],[
 ['Average stride length','avg_step_length_m','m',2,1],
 ['Average vertical oscillation','avg_vertical_oscillation_mm','cm',1,.1],
 ['Average vertical ratio','avg_vertical_ratio_pct','%',1,1],
 ['Average ground contact time','avg_contact_time_ms','ms',0,1],
]];
const value=(row,key,unit,digits=0,scale=1)=>row[key]==null?'—':`${number(row[key]*scale,digits)}${unit?' '+unit:''}`;
function ratingGauge(label,raw,max,digits=1){
 const valid=Number.isFinite(raw)&&raw>=0&&raw<=max;
 return `<div class="rating-gauge"><dt>${label}</dt><dd>${valid?number(raw,digits):'—'}</dd><div class="rating-track" ${valid?`role="meter" aria-label="${label}" aria-valuemin="0" aria-valuemax="${max}" aria-valuenow="${raw}"`:'aria-hidden="true"'}>${valid?`<span style="width:${raw/max*100}%"></span>`:''}</div><div class="rating-scale" aria-hidden="true"><span>0</span><span>${max}</span></div></div>`;
}
const sprintTime=seconds=>seconds==null?'—':number(Math.round(seconds*100+1e-9)/100,2);
// Sprint traces start at zero and stop at the first missing one-second sample.
function bestSpeed(values,seconds){
 let best=null;
 for(let i=seconds;i<values.length;i++){
  const speed=(values[i].y-values[i-seconds].y)*3.6/seconds;
  best=Math.max(best??0,speed);
 }
 return best;
}

export function sprintRows(intervals,laps,samples,estimates=[]){
 const byTime=new Map(samples.map(p=>[p.elapsed_s,p]));
 const starts=new Map(laps.filter(l=>l.intensity==='active').map(l=>[l.start_s,l]));
 return intervals.filter(r=>r.role==='work').map((work,i)=>{
  const lap=starts.get(work.start_s);
  const recorded=lap?.recorded_distance===true && Math.abs(lap.end_s-work.end_s)<1;
  const source=recorded?lap:work;
  const {start_s:start,end_s:end,duration_s:duration,distance_m:distance}=source;
  const first=byTime.get(start),speeds=[],values=[];
  // Include the sample bracketing the end of a fractional lap.
  const estimatedTime=estimates.find(r=>r.start_s===start)?.duration_s??null;
  let metres=0;
  if(first?.chain_id!=null){
   for(let x=0;x<=Math.ceil(end-start);x++){
    const p=byTime.get(start+x);
    if(!p||p.chain_id!==first.chain_id)break;
    if(x){
     if(p.valid_duration_s!==1||!Number.isFinite(p.distance_increment_m)||p.distance_increment_m<0)break;
     metres+=p.distance_increment_m;
     speeds.push({x,y:p.distance_increment_m*3.6});
    }
    values.push({x,y:metres});
   }
  }
  const three=bestSpeed(values,3);
  const crossing=distance>=20?values.findIndex(p=>p.y>=20):-1;
  let split20=null;
  if(crossing>0){
   const before=values[crossing-1],after=values[crossing];
   split20=before.x+(20-before.y)/(after.y-before.y);
  }
  const accelerationIndex=split20>0&&three>0?100*(20*3.6/split20)/three:null;
  return {label:'Sprint '+(i+1),color:colors[i%colors.length],values,recorded,distance,duration,
   estimatedTime,estimatedAverage:estimatedTime>0?distance*3.6/estimatedTime:null,
   average:duration>0?distance*3.6/duration:null,
   split20,accelerationIndex,three,five:bestSpeed(values,5),speeds};
 });
}

// Compare the displayed values so equal times and speeds get the same shade.
export function sprintShades(values,lowerIsBetter=false){
 const top=values.filter(Number.isFinite).sort((a,b)=>lowerIsBetter?a-b:b-a).slice(0,3);
 const shades=[.5,.35,.2];
 return values.map(v=>shades[top.indexOf(v)]??0);
}

function sprintCells(rows){
 const cells=rows.map(()=>[]);
 for(const key of ['estimatedTime','duration','estimatedAverage','average','three','five','split20','accelerationIndex']){
  const fullTime=key==='estimatedTime'||key==='duration';
  const time=fullTime||key==='split20';
  const garmin=key==='duration'||key==='average';
  const labels=rows.map(r=>{
   const v=garmin&&!r.recorded?null:r[key];
   return time?sprintTime(v):number(v,1);
  });
  const values=labels.map(Number);
  // Only rank times across repetitions of the same distance.
  const groups=new Map();
  rows.forEach((r,i)=>{
   const group=fullTime?r.distance:null;
   if(!groups.has(group))groups.set(group,[]);
   groups.get(group).push(i);
  });
  for(const indices of groups.values()){
   const shades=sprintShades(indices.map(i=>values[i]),time);
   indices.forEach((i,j)=>cells[i].push(`<td style="--sprint-shade:${shades[j] * 100}%">${labels[i]}</td>`));
  }
 }
 return cells.map(row=>row.join(''));
}

export function sprintAverages(rows){
 const metrics=['split20','accelerationIndex','estimatedAverage','three'];
 return Object.fromEntries(metrics.map(key=>{
  const valid=rows.map(r=>r[key]).filter(Number.isFinite);
  return [key,valid.length?valid.reduce((sum,v)=>sum+v,0)/valid.length:null];
 }));
}

function renderSprints(root,rows){
 if(!rows.length)return;
 const card=document.createElement('article');
 card.className='sprint-analysis';
 const target=rows.every(r=>r.distance===rows[0].distance)?rows[0].distance:null;
 const cells=sprintCells(rows);
 card.innerHTML=`<div class="lap-toolbar"><h2>Sprint analysis</h2>
  <div role="group" aria-label="Sprint metric"><button type="button" aria-pressed="true">Distance</button><button type="button" aria-pressed="false">Speed</button></div></div>
  <div class="sprint-chart"></div>
  <div class="table-wrap"><table><thead><tr><th>Sprint</th><th>Distance<br>(m)</th><th>Estimated time<br>(s)</th><th>Garmin time<br>(s)</th><th>Estimated avg<br>(km/h)</th><th>Garmin avg<br>(km/h)</th><th>Best 3 s<br>(km/h)</th><th>Best 5 s<br>(km/h)</th><th>20 m split<br>(s)</th><th>Acceleration<br>index (%)</th></tr></thead>
  <tbody>${rows.map((r,i)=>`<tr><th scope="row"><span style="color:${r.color}">●</span> ${i+1}</th><td>${number(r.distance,Number.isInteger(r.distance)?0:1)}</td>${cells[i]}</tr>`).join('')}</tbody></table></div>
  `;
 const metrics=document.createElement('article');
 const averages=sprintAverages(rows);
 const fields=[
  ['Average estimated speed','estimatedAverage','km/h',1],
  ['Average best 3 s speed','three','km/h',1],
  ['Average 20 m split','split20','s',2],
  ['Average acceleration index','accelerationIndex','%',1],
 ];
 metrics.innerHTML=`<h2>Sprint metrics</h2><dl class="running-metrics">${fields.map(([label,key,unit,digits])=>
  `<div><dt>${label}</dt><dd>${value(averages,key,unit,digits)}</dd></div>`).join('')}</dl>`;
 root.append(card,metrics);
 const host=card.querySelector('.sprint-chart'),buttons=card.querySelectorAll('.lap-toolbar button');
 function draw(speed){
  buttons.forEach((b,i)=>b.setAttribute('aria-pressed',String(i===Number(speed))));
  const series=rows.map(r=>({label:r.label,color:r.color,values:speed?r.speeds:r.values}));
  plot(host,series,{zero:true,xUnit:'s',xStep:1,yStep:speed?5:10,unit:speed?'km/h':'m',
   yLabel:speed?'Speed (km/h)':'Distance (m)',referenceY:speed?null:target,height:350});
 }
 buttons.forEach((b,i)=>b.onclick=()=>draw(i===1));
 draw(false);
}

function runningTrace(card,host,values,intervals,sprint){
 const work=intervals.filter(r=>r.role==='work');
 const start=work[0]?.start_s-30,end=work.at(-1)?.end_s+30;
 const block=values.filter(p=>p.x>=start&&p.x<=end);
 const header=document.createElement('div');
 header.className='lap-toolbar';
 header.innerHTML=`<h2>Pace &amp; speed</h2><div role="group" aria-label="Trace metric"><button type="button">Pace</button><button type="button">Speed</button></div>
  <div role="group" aria-label="Trace range"><button type="button">All</button><button type="button">Intervals</button></div>`;
 card.replaceChildren(header,host);
 const buttons=header.querySelectorAll('button');
 buttons[3].disabled=!block.length;
 let speed=sprint,focused=sprint&&!!block.length,selection=null;
 function draw(region){
  selection=region;
  if(region&&(region.end<=start||region.start>=end))focused=false;
  const label=speed?'Speed':'Pace';
  buttons.forEach((b,i)=>b.setAttribute('aria-pressed',String([!speed,speed,!focused,focused][i])));
  const trace=focused?block:values;
  // Keep slow recovery samples in the tooltip without stretching the pace axis.
  // Keep a slow start or isolated stops from setting the scale for an entire run.
  const paces=speed?[]:trace.filter(p=>p.y>0).map(p=>1000/p.y).sort((a,b)=>a-b);
  const slow=paces[Math.floor(paces.length*.995)];
  const paceLimit=18*60;
  const cap=slow==null?Infinity:Math.min(slow+30,paces[0]<paceLimit?paceLimit:Infinity);
  let low=Infinity,high=-Infinity;
  const points=trace.map(({x,y})=>{
   if(y==null||(!speed&&y<=0))return {x,y:null};
   const value=speed?y*3.6:Math.min(cap,1000/y);
   low=Math.min(low,value);high=Math.max(high,value);
   return {x,y:value,rawValue:!speed&&1000/y>cap?1000/y:undefined,
    note:!speed&&1000/y>cap?'Outside chart range':undefined};
  });
  const span=high-low;
  plot(host,[{label,values:points,color:'#6300cb',width:1.8}],{
   elapsed:true,showLegend:false,zero:speed&&sprint,paceAxis:!speed,
   unit:speed?'km/h':'',yLabel:speed?'Speed (km/h)':'Pace (min/km)',height:340,
   yStep:speed?(span>18?5:span>8?2:1):(span>600?180:span>240?60:span>90?30:10),
   yDomain:!speed&&high===paceLimit?[0,paceLimit]:null,
   region:focused&&region?{start:Math.max(start,region.start),end:Math.min(end,region.end)}:region
  });
 }
 buttons.forEach((b,i)=>b.onclick=()=>{
  if(i<2)speed=i===1;
  else focused=i===3;
  draw(selection);
 });
 return draw;
}

export function renderSessionMeasurements(root,{session,recorded_summary={},recorded_groups,recorded_laps=[],intervals=[],samples=[]}){
 if(session.category==='sprint')renderSprints(root,sprintRows(intervals,recorded_laps,samples,session.sprint_estimates));
 const summary={...session,...recorded_summary};
 const stats=document.createElement('article');stats.innerHTML=`<h2>Running metrics</h2>${metricRows.map(row=>`<dl class="running-metrics" style="--metric-columns:4">${row.map(([label,key,unit,digits,scale])=>`<div><dt>${label}</dt><dd>${value(summary,key,unit,digits,scale)}</dd></div>`).join('')}</dl>`).join('')}<dl class="session-gauges">${ratingGauge('Aerobic TE',session.aerobic_effect,5)}${ratingGauge('Anaerobic TE',session.anaerobic_effect,5)}${ratingGauge('Effort',session.workout_rpe==null?null:session.workout_rpe/10,10)}${ratingGauge('Feeling',session.workout_feel,100,0)}</dl>`;root.append(stats);
 const charts=document.createElement('div');charts.className='session-traces';root.append(charts);
 const configs=[['Pace','speed_mps','',true,'#6300cb'],['Heart rate','heart_rate_bpm','bpm',false,'#d32244'],['Elevation','altitude_m','m',false,'#168044'],['Cadence','cadence_spm','spm',false,'#2677ac']];
 const plots=configs.map(([label,key,unit,invert,color])=>{
  const card=document.createElement('article'),host=document.createElement('div');card.innerHTML=`<h2>${label}</h2>`;card.append(host);charts.append(card);
  let previous=null;const values=[];
  for(const p of samples){
   if(p.chain_id==null||p.chain_id!==previous)values.push({x:p.elapsed_s,y:null});
   values.push({x:p.elapsed_s,y:p.chain_id==null?null:p[key]??null});
   previous=p.chain_id;
  }
  if(invert)return runningTrace(card,host,values,intervals,session.category==='sprint');
  return region=>plot(host,[{label,values,color,width:1.8}],{unit,paceAxis:invert,elapsed:true,showLegend:false,region});
 });
 const draw=region=>plots.forEach(render=>render(region));
 const laps=document.createElement('article');laps.className='session-laps';root.append(laps);
 laps.innerHTML='<div class="lap-toolbar"><h2>Circuits</h2><div role="group" aria-label="Circuit source"><button data-mode="recorded" aria-pressed="true">Recorded laps</button><button data-mode="detected" aria-pressed="false">Detected intervals</button></div></div><div class="table-wrap lap-table"></div>';
 let mode='recorded',selected=null;const expanded=new Set();
 const host=laps.querySelector('.table-wrap');
 function render(){
  laps.querySelectorAll('[data-mode]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.mode===mode)));
  const source=mode==='recorded'?(recorded_groups??recorded_laps):intervals;
  const rows=source.flatMap(r=>[{r,child:false},...(expanded.has(r.lap_number)&&mode==='recorded'?(r.children??[]).map(r=>({r,child:true})):[])]);
  if(!rows.length){host.innerHTML=`<p>No ${mode==='recorded'?'recorded laps':'detected intervals'} available.</p>`;return}
  const headers=[mode==='recorded'?'Lap':'Interval','Time','Distance','Pace','Avg HR (bpm)','Max HR (bpm)','Elevation gain (m)','Elevation loss (m)','Cadence (spm)','Stride length (m)','Vertical oscillation (cm)','Vertical ratio (%)','Ground contact time (ms)'];
  const widths=[150,85,100,100,110,110,145,145,120,135,175,145,185];
  const left=host.scrollLeft,top=host.scrollTop;
  host.innerHTML=`<table><colgroup>${widths.map(w=>`<col style="width:${w}px">`).join('')}</colgroup><thead><tr>${headers.map(h=>`<th>${h}</th>`).join('')}</tr></thead><tbody>${rows.map(({r,child},i)=>{
   const group=mode==='recorded'&&r.children?.length>1,key=mode+':'+(r.lap_number??i)+':'+child;
   return `<tr class="${child?'lap-child ':''}${group?'lap-group ':''}${key===selected?'active-interval':''}"><th scope="row"><button data-index="${i}" ${group?`aria-expanded="${expanded.has(r.lap_number)}"`:''}>${group?'<span class="lap-chevron" aria-hidden="true"></span>':''}${mode==='recorded'?r.lap_number:esc((r.role||'interval').replaceAll('_',' '))+(r.repetition_index?' '+r.repetition_index:'')}</button></th>${[
    session.category==='sprint'&&(r.intensity==='active'||r.role==='work')?sprintTime(r.duration_s)+' s':elapsedTime(r.duration_s),
    km(r.distance_m),pace(r.pace_s_per_km),number(r.avg_heart_rate_bpm),number(r.max_heart_rate_bpm),number(r.ascent_m),number(r.descent_m),number(r.avg_cadence_spm),number(r.avg_step_length_m,2),r.avg_vertical_oscillation_mm==null?'—':number(r.avg_vertical_oscillation_mm/10,1),number(r.avg_vertical_ratio_pct,1),number(r.avg_contact_time_ms),
   ].map(v=>`<td>${esc(v)}</td>`).join('')}</tr>`;
  }).join('')}</tbody></table>`;
  host.scrollLeft=left;host.scrollTop=top;
  host.querySelectorAll('tbody tr').forEach((tr,i)=>{
   const {r,child}=rows[i],button=tr.querySelector('button');
   function select(){selected=mode+':'+(r.lap_number??i)+':'+child;draw({start:r.start_s,end:r.end_s});if(mode==='recorded'&&r.children?.length>1){if(expanded.has(r.lap_number))expanded.delete(r.lap_number);else expanded.add(r.lap_number)}render()}
   tr.onclick=select;button.onclick=e=>{e.stopPropagation();select();host.querySelectorAll('tbody tr')[i]?.querySelector('button').focus({preventScroll:true})};
  });
 }
 laps.querySelectorAll('[data-mode]').forEach(b=>b.onclick=()=>{mode=b.dataset.mode;selected=null;draw(null);render()});draw(null);render();
}
