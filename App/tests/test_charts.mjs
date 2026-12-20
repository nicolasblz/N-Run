import test from 'node:test';
import assert from 'node:assert/strict';
import {menuOrder,duration,pace,km,sessionName,elapsedTime,sessionCity} from '../src/run/static/format.js';
import {bounds,scaleY,inspectRows,monthYear,weatherLabel,linePath,gapPath} from '../src/run/static/charts.js';
import {endLabelLayout,seriesExtrema,verticalOrder} from '../src/run/static/charts.js';
import {paceComparison,previousYearDate,hideShortIslands,cadenceComparison} from '../src/run/static/progress_stats.js';
import {nearestPoint} from '../src/run/static/charts.js';
import {readRoute,filterRuns,logMetricValue,rangeStart,periods,sessionsInPeriod,recentDays,localDateKey} from '../src/run/static/ui_state.js';

test('menus sort displayed labels naturally without changing source order or values',()=>{
 const choices = [[1,'Zone 10'],[2,'zone 2'],[3,'\u00c9asy'],[4,'Focus']];
 assert.deepEqual(menuOrder(choices,entry=>entry[1]).map(entry=>entry[0]),[3,4,2,1]);
 assert.equal(choices[0][0],1);
});

test('progress tooltip weather handles either measure, both, or neither',()=>{
 assert.equal(weatherLabel({temperature_c:26,relative_humidity_pct:77.6}),'26 °C - 78% RH');
 assert.equal(weatherLabel({relative_humidity_pct:0}),'0% RH');
 assert.equal(weatherLabel({temperature_c:26}),'26 °C');
 assert.equal(weatherLabel({temperature_c:null,relative_humidity_pct:null}),'');
 assert.equal(weatherLabel(undefined),'');
});

test('training log shows rounded humidity and sorts by its unrounded value',()=>{
 const runs=[0,8,77.55,null,77.52].map((relative_humidity_pct,i)=>({
  session_id:String(i),status:'ok',relative_humidity_pct,
 }));
 assert.equal(logMetricValue(runs[0],'relative_humidity_pct'),'0%');
 assert.equal(logMetricValue(runs[2],'relative_humidity_pct'),'78%');
 assert.equal(logMetricValue(runs[3],'relative_humidity_pct'),'—');
 assert.deepEqual(filterRuns(runs,{sort:'relative_humidity_pct',direction:'asc'}).map(r=>r.session_id),['0','1','4','2','3']);
 assert.deepEqual(filterRuns(runs,{sort:'relative_humidity_pct',direction:'desc'}).map(r=>r.session_id),['2','4','1','0','3']);
});
test('elapsed chart times use MM:SS with correct rounding',()=>{
 assert.equal(elapsedTime(153),'02:33');
 assert.equal(elapsedTime(59.6),'01:00');
 assert.equal(elapsedTime(3600),'01:00:00');
 assert.equal(elapsedTime(3599.6),'01:00:00');
 assert.equal(elapsedTime(7533),'02:05:33');
 assert.equal(elapsedTime(0),'00:00');
 assert.equal(elapsedTime(null),'—');
});

test('scatter selects the closest point in two dimensions and rejects distant clicks',()=>{
 const points=[{x:2,y:20},{x:2,y:80},{x:3,y:null}];
 assert.equal(nearestPoint(points,2,78,x=>x,y=>y),points[1]);
 assert.equal(nearestPoint(points,50,50,x=>x,y=>y),null);
});
test('routes restore direct sessions and category filters include descendants',()=>{
 assert.equal(readRoute('#session=240201_1').session,'240201_1');
 assert.equal(readRoute('#view=progress').view,'progress');
 assert.equal(readRoute('#view=runner-card').view,'runner-card');
 assert.equal(readRoute('#view=missing').view,'overview');
 const runs=[{session_id:'a',status:'ok',date:'2026-01-02',category:'easy/base',description:'A',distance_m:5000},{session_id:'b',status:'ok',date:'2026-01-03',category:'speed',description:'B',distance_m:8000}];
 assert.deepEqual(filterRuns(runs,{category:'easy'}).map(s=>s.session_id),['a']);
 assert.deepEqual(filterRuns(runs,{from:'2026-02-01',to:'2026-01-01'}),[]);
 assert.deepEqual(filterRuns(runs,{sort:'distance_m',direction:'asc'}).map(s=>s.session_id),['a','b']);
 assert.equal(new Date(rangeStart(Date.parse('2026-05-31'),'3M')).toISOString().slice(0,10),'2026-03-03');
 assert.equal(rangeStart(Date.now(),'All'),-Infinity);
});

test('overview periods include exactly 30, 90, or 365 days, through today',()=>{
 assert.deepEqual(periods,['1M','3M','1Y','All']);
 const today='2026-11-14',end=Date.parse(today);
 const runs=Array.from({length:400},(_,i)=>({session_id:String(i),status:'ok',date:new Date(end-i*86400000).toISOString().slice(0,10)}));
 runs.push({session_id:'future',status:'ok',date:'2026-11-15'},{session_id:'error',status:'error',date:today});
 for(const [period,count] of [['1M',30],['3M',90],['1Y',365],['All',400]]){
  const selected=sessionsInPeriod(runs,period,today);
  assert.equal(selected.length,count);
  assert.equal(selected[0].date,today);
 }
});

test('extra training log metrics sort numerically with missing values last',()=>{
 const runs=[
  {session_id:'zero',hr_score:0},
  {session_id:'missing',hr_score:null},
  {session_id:'high',hr_score:102},
  {session_id:'low',hr_score:9},
 ].map(run=>({...run,status:'ok',category:'speed'}));
 assert.deepEqual(filterRuns(runs,{sort:'hr_score',direction:'asc'}).map(s=>s.session_id),['zero','low','high','missing']);
 assert.deepEqual(filterRuns(runs,{sort:'hr_score',direction:'desc'}).map(s=>s.session_id),['high','low','zero','missing']);
 assert.equal(logMetricValue(runs[0],'hr_score'),'0');
 assert.equal(logMetricValue(runs[1],'hr_score'),'—');
 assert.equal(logMetricValue({avg_vertical_oscillation_mm:82},'avg_vertical_oscillation_mm'),'8.2 cm');
});

test('recent days retain empty days, multiple sessions and calendar boundaries',()=>{
 const runs=[
  {session_id:'later',status:'ok',date:'2026-03-01',start_utc:'2026-03-01T18:00:00Z'},
  {session_id:'earlier',status:'ok',date:'2026-03-01',start_utc:'2026-03-01T08:00:00Z'},
  {session_id:'old',status:'ok',date:'2026-02-19'},
  {session_id:'future',status:'ok',date:'2026-03-02'},
  {session_id:'error',status:'error',date:'2026-02-28'},
 ];
 const days=recentDays(runs,'2026-03-01');
 assert.equal(days.length,10);
 assert.equal(days[0].date,'2026-03-01');
 assert.equal(days.at(-1).date,'2026-02-20');
 assert.deepEqual(days[0].sessions.map(s=>s.session_id),['earlier','later']);
 assert.ok(days.slice(1).every(d=>d.sessions.length===0));
 assert.equal(recentDays([],'2024-03-01')[1].date,'2024-02-29');
 assert.equal(recentDays([],'2026-01-01')[1].date,'2025-12-31');
 assert.equal(localDateKey(new Date(2026,10,14,0,1)),'2026-11-14');
});

test('menu and tooltip order follows the vertical axis with missing values last',()=>{
 const values=[null,170,150,190,undefined];
 assert.deepEqual(values.slice().sort((a,b)=>verticalOrder(a,b)),[190,170,150,null,undefined]);
 assert.deepEqual([390,null,255,300].sort((a,b)=>verticalOrder(a,b,true)),[255,300,390,null]);
 assert.equal(verticalOrder(null,NaN),0);
});

test('series extrema ignore gaps and include the whole supported history',()=>{
 assert.deepEqual(seriesExtrema({values:[{y:null},{y:350},{y:280},{y:NaN},{y:320}]}),{min:280,max:350});
 assert.equal(seriesExtrema({values:[{y:null}]}),null);
 assert.deepEqual(seriesExtrema({values:[{y:160},{y:160}]}),{min:160,max:160});
});
test('pace comparison uses the same date one year earlier and faster pace improves',()=>{
 const day=(date,value)=>({date,paces:{160:value==null?null:{seconds_per_km:value}}});
 assert.deepEqual(paceComparison([day('2025-02-01',400),day('2026-02-01',360)],160),{value:360,change:10});
 assert.deepEqual(paceComparison([day('2025-01-31',400),day('2026-02-01',360)],160),{value:360,change:null});
 assert.deepEqual(paceComparison([day('2025-02-01',360),day('2026-02-01',396)],160),{value:396,change:-10});
 assert.deepEqual(paceComparison([day('2025-02-01',360),day('2026-02-01',null)],160),{value:null,change:null});
 assert.deepEqual(paceComparison([],160),{value:null,change:null});
 assert.deepEqual(paceComparison([day('2025-02-01',null),day('2026-02-01',360)],160),{value:360,change:null});
});

test('end labels remain readable when curves converge or leave the bounds',()=>{
 const labels=endLabelLayout([{i:0,y:400},{i:1,y:220},{i:2,y:220},{i:3,y:-10}]);
 assert.ok(labels[0].y>=20);assert.ok(labels.at(-1).y<=230);
 assert.ok(labels.slice(1).every((p,i)=>p.y-labels[i].y>=18));
 assert.equal(new Set(labels.map(p=>p.i)).size,4);
 assert.deepEqual(endLabelLayout([]),[]);
});

test('duration carries before splitting',()=>{
 assert.equal(duration(59.6),'1:00');assert.equal(duration(3599.6),'1:00:00');
 assert.equal(pace(239.6),'4:00/km');assert.equal(km(null),'—');
});
test('physical bounds are nonnegative',()=>{
 assert.equal(bounds([0,10])[0],0);assert.equal(bounds([50,100],true)[0],0);
});
test('faster pace is higher; higher HR is higher',()=>{
 assert.ok(scaleY(210,200,400,true)<scaleY(360,200,400,true));
 assert.ok(scaleY(190,140,200)<scaleY(150,140,200));
});
test('tooltip shares one day and never borrows a different date',()=>{
 const result=inspectRows([{label:'Weekly',values:[{x:1,y:30},{x:8,y:40}]},{label:'Trend',values:[{x:1,y:10},{x:2,y:11}]}],2);
 assert.equal(result.x,2);
 assert.deepEqual(result.rows.map(r=>r.p.y),[null,11]);
 assert.ok(result.rows.every(r=>r.p.x===2));
});
test('weekly tooltip uses the observation closest to the pointer',()=>{
 const series=[{tooltipMode:'nearest',values:[{x:1,y:30},{x:8,y:40}]},{values:[{x:4,y:10},{x:5,y:11}]}];
 assert.equal(inspectRows(series,4.6).rows[0].p.y,40);
 assert.equal(inspectRows(series,2).rows[0].p.y,30);
 assert.equal(inspectRows(series,100).rows[0].p.y,40);
});
test('calendar axis displays month and year',()=>{
 assert.equal(monthYear(Date.parse('2026-01-31')),'01/2026');
 assert.equal(monthYear(Date.parse('2025-11-01')),'11/2025');
});


test('heat levels have exact boundaries and missing data stays uncolored',async()=>{
 const {heatOpacity,heatBands}=await import('../src/run/static/charts.js');
 for(const [value,opacity] of [[null,0],[undefined,0],[19.9,0],[20,.07],[24.9,.07],[25,.18],[29.9,.18],[30,.35]])assert.equal(heatOpacity(value),opacity);
 const day=Date.parse('2026-07-01');
 const bands=heatBands([{date:'2026-07-01',temperature_c:26},{date:'2026-07-03',temperature_c:31}],day-86400000,day+3*86400000);
 assert.equal(bands.length,2);assert.equal(bands[0].right-bands[0].left,86400000);
 assert.ok(bands[0].right<bands[1].left);
 assert.equal(heatBands([{date:'2026-07-01',temperature_c:26}],day+86400000,day+3*86400000).length,0);
});


test('personal records use the fastest eligible continuous effort at each exact distance',async()=>{
 const {personalRecords}=await import('../src/run/static/progress_stats.js');
 const effort=(target,time,id)=>({target_unit:'distance',target_value:target,duration_s:time,session_id:id,date:'2026-01-01'});
 const rows=[effort(400,60,'sprint'),effort(1000,190,'kilometer'),effort(5000,1300,'slow'),effort(5000,1200,'fast'),effort(10000,0,'invalid'),effort(42195,12300,'marathon'),{...effort(5000,10,'time'),target_unit:'time'}];
 const records=personalRecords(rows);
 assert.equal(records.length,9);
 const byLabel=Object.fromEntries(records.map(r=>[r.label,r]));
 assert.equal(byLabel['5 km'].record.session_id,'fast');assert.equal(byLabel['5 km'].pace,240);
 assert.equal(byLabel['400 m'].record.session_id,'sprint');assert.equal(byLabel['400 m'].pace,150);
 assert.equal(byLabel['1 km'].record.session_id,'kilometer');assert.equal(byLabel['1 km'].pace,190);
 assert.equal(byLabel['3 km'].record,null);
 assert.equal(byLabel['10 km'].record,null);assert.equal(byLabel['Half marathon'].pace,null);assert.equal(byLabel.Marathon.record.session_id,'marathon');
 assert.equal(byLabel['Longest run'].record,null);
 assert.equal(rows.length,7);
});


test('sync summary is shown only after activity imports with actual downloads',async()=>{
 const {syncSummary}=await import('../src/run/static/ui_state.js');
 const date='2026-11-13T21:18:31Z';
 const state={action:'sync-activities',status:'complete',last_success_utc:date,import_result:{downloaded:4}};
 assert.equal(syncSummary(state),`Last sync: ${new Date(date).toLocaleString('en-GB')} - 4 new activities`);
 assert.equal(syncSummary({...state,import_result:{downloaded:1}}),`Last sync: ${new Date(date).toLocaleString('en-GB')} - 1 new activity`);
 for(const variant of [{...state,action:'sync-temperatures'},{...state,status:'running'},{...state,status:'error'},{...state,import_result:{downloaded:0}},{...state,last_success_utc:'invalid'},{}])assert.equal(syncSummary(variant),'');
});


test('sync status reports a short live stage and explains outdated servers',async()=>{
 const {syncStatus}=await import('../src/run/static/ui_state.js');
 assert.equal(syncStatus({status:'idle'}),'Restart the site to enable synchronization.');
 assert.equal(syncStatus({sync_api_version:1,status:'idle'}),'');
 assert.equal(syncStatus({sync_api_version:1,status:'running',stage:'Connecting to Garmin'}),'Connecting to Garmin');
 assert.equal(syncStatus({sync_api_version:1,status:'running',stage:'Listing activities',completed:50}),'Checking activities - 50');
 assert.equal(syncStatus({sync_api_version:1,status:'running',stage:'Downloading activities',completed:12,total:245}),'Downloading activities - 12/245');
 for(const [stage,completed,total] of [['Describing activities',10,245],['Classifying activities',1,2],['Building analytical tables',10,245],['Validating analytical tables',1,5],['Calculating progress',120,445],['Calculating records',10,245],['Publishing results',1,3]]){
  assert.equal(syncStatus({sync_api_version:1,status:'running',stage,completed,total}),`${stage} - ${completed}/${total}`);
 }
 assert.equal(syncStatus({sync_api_version:1,status:'running',stage:'Calculating progress',completed:null,total:null}),'Calculating progress');
 assert.equal(syncStatus({sync_api_version:1,status:'complete',action:'sync-activities',import_result:{downloaded:0}}),'No new activities');
 assert.equal(syncStatus({sync_api_version:1,status:'complete',action:'sync-temperatures',temperature_result:{requested:4,missing:['a','b']}}),'Weather - 2 updated - 2 pending');
 assert.equal(syncStatus({sync_api_version:1,status:'complete',action:'sync-weather',weather_result:{updated:3,missing:['a','b']}}),'Weather - 3 updated - 2 pending');
});

test('year comparisons clamp leap day to February 28',()=>{
 assert.equal(previousYearDate('2024-02-29'),'2023-02-28');
 assert.equal(previousYearDate('2025-03-01'),'2024-03-01');
});


test('event names replace display labels while normalized descriptions remain searchable',()=>{
 const session={session_id:'race',status:'ok',date:'2024-05-12',category:'performance/race',description:'10.00 km @ 5:00/km | 50:00'};
 assert.equal(sessionName(session,{race:"Spring's Run"}),"Spring's Run");
 assert.equal(sessionName(session,{}),session.description);
 const runs=[{...session,display_name:sessionName(session,{race:"Spring's Run"})}];
 assert.equal(filterRuns(runs,{q:'spring'}).length,1);
 assert.equal(filterRuns(runs,{q:'5:00'}).length,1);
});

 test('planning month dates handle leap years and year transitions',async()=>{
 const {monthDates,shiftMonth}=await import('../src/run/static/planning.js');
 assert.equal(monthDates('2024-02').length,29);
 assert.equal(monthDates('2025-02').length,28);
 assert.equal(monthDates('2026-04').length,30);
 assert.equal(monthDates('2026-01').length,31);
 assert.equal(shiftMonth('2026-11',6),'2027-05');
 assert.equal(shiftMonth('2026-01',-1),'2025-12');
 assert.equal(readRoute('#view=planning').view,'planning');
 });

test('session cities use recorded place prefixes and preserve accented names',()=>{
 assert.equal(sessionCity({title:'La Garenne-Colombes - EF'}),'La Garenne-Colombes');
 assert.equal(sessionCity({title:'Hem Course à pied'}),'Hem');
 assert.equal(sessionCity({title:'Long run - 90 min'}),'');
 assert.equal(sessionCity({title:'Running'}),'');
 assert.equal(sessionCity({title:'Workout',city:'Paris'}),'Paris');
});


test('large series bounds do not exceed the JavaScript argument limit',()=>{
 const values=Array.from({length:300000},(_,i)=>i%600);
 assert.deepEqual(bounds(values),bounds([0,599]));
});


test('score rankings keep zero, exclude missing scores and sort ties by date',async()=>{
 const {topScoredRuns}=await import('../src/run/static/ui_state.js');
 const sessions=['a','b','c','d'].map((id,i)=>({session_id:id,status:'ok',date:`2026-01-0${i+1}`}));
 assert.deepEqual(topScoredRuns(sessions,{a:0,b:100,c:100,d:null}).map(s=>s.session_id),['c','b','a']);
 assert.deepEqual(topScoredRuns([],{}),[]);
});

test('compact chart coordinates retain the same domain without squeezing labels',()=>{
 assert.equal(scaleY(0,0,100,false,115),135);
 assert.equal(scaleY(100,0,100,false,115),20);
 assert.equal(scaleY(50,0,100,false,115),77.5);
 assert.equal(scaleY(100,0,100,true,115),135);
 assert.equal(scaleY(0,0,100),230);
});

test('smooth paths interpolate recorded values and never bridge missing data',()=>{
 const points=[{x:0,y:0},{x:1,y:100},{x:2,y:10},{x:3,y:20},{x:4,y:null},{x:5,y:30},{x:6,y:40}];
 const original=JSON.stringify(points),path=linePath(points,x=>x,y=>y,true);
 assert.equal((path.match(/M/g)||[]).length,2);
 assert.equal((path.match(/C/g)||[]).length,3);
 assert.match(path,/ 1,100 /);
 assert.match(path,/ 2,10 /);
 assert.match(path,/ 3,20 /);
 assert.match(path,/M5,30 L6,40 /);
 assert.equal(JSON.stringify(points),original);
 let previous=points[0];
 for(const match of path.matchAll(/C([^CML]+)/g)){
  const [x1,y1,x2,y2,x3,y3]=match[1].trim().split(/[ ,]+/).map(Number);
  for(let i=0;i<=100;i++){
   const t=i/100,u=1-t;
   const y=u**3*previous.y+3*u*u*t*y1+3*u*t*t*y2+t**3*y3;
   assert.ok(y>=Math.min(previous.y,y3)-1e-9&&y<=Math.max(previous.y,y3)+1e-9);
  }
  previous={x:x3,y:y3};
 }
});

test('linear paths remain the default and repeated x values are safe',()=>{
 assert.equal(linePath([{x:0,y:0},{x:1,y:1},{x:2,y:0}],x=>x,y=>y),'M0,0 L1,1 L2,0 ');
 const duplicate=linePath([{x:0,y:0},{x:0,y:1},{x:1,y:2}],x=>x,y=>y,true);
 assert.equal(duplicate,'M0,0 L0,1 L1,2 ');
 const descending=linePath([{x:3,y:10},{x:2,y:5},{x:1,y:0}],x=>x,y=>y,true);
 assert.match(descending,/C/);
 assert.doesNotMatch(descending,/NaN|Infinity/);
});


test('axis margins scale with measurements rather than a fixed unit',()=>{
 const meters=bounds([.87,1.02]),centimeters=bounds([87,102]);
 assert.ok(meters[0]>.85&&meters[1]<1.04);
 meters.forEach((value,i)=>assert.ok(Math.abs(value*100-centimeters[i])<1e-10));
 for(const values of [[.9,.9],[175,175],[0,0]]){
  const [lo,hi]=bounds(values);
  assert.ok(Number.isFinite(lo)&&Number.isFinite(hi)&&lo<hi);
  assert.ok(lo>=0);
 }
 assert.equal(bounds([.87,1.02],true)[0],0);
 assert.deepEqual(bounds([.87,1.02],false,.1),[.8,1.1]);
});


test('runner card chooses the best 3 km and longest successful run by distance',async()=>{
 const {personalRecords}=await import('../src/run/static/progress_stats.js');
 const efforts=[{target_unit:'distance',target_value:3000,duration_s:700,session_id:'fast',date:'2026-01-01'}];
 const sessions=[{status:'ok',distance_m:32000,timer_s:12000,date:'2026-01-01',session_id:'slow'},
 {status:'ok',distance_m:42570,timer_s:12377,date:'2026-10-25',session_id:'marathon'},
 {status:'error',distance_m:100000,timer_s:15000,session_id:'bad'}];
 const records=personalRecords(efforts,sessions);
 assert.equal(records.find(r=>r.label==='3 km').record.session_id,'fast');
 const longest=records.find(r=>r.label==='Longest run');
 assert.equal(longest.record.session_id,'marathon');assert.equal(longest.distance,42570);
 assert.equal(longest.record.duration_s,12377);assert.equal(sessions[1].duration_s,undefined);
});


test('maximum speed record is expressed in km/h and pace',async()=>{
 const {personalRecords}=await import('../src/run/static/progress_stats.js');
 const speed={session_id:'sprint',speed_mps:7,pace_s_per_km:1000/7,duration_s:10};
 const entry=personalRecords([],[],speed).find(r=>r.label==='Maximum speed');
 assert.equal(entry.speed,25.2);assert.equal(entry.pace,1000/7);assert.equal(entry.record.session_id,'sprint');
 assert.equal(personalRecords([],[],speed)[0].label,'Maximum speed');
});

test('dotted bridges connect only bounded missing stretches with straight lines',()=>{
 const values=[{x:0,y:null},{x:1,y:10},{x:2,y:null},{x:3,y:null},{x:4,y:16},{x:5,y:17},{x:6,y:null}];
 assert.equal(gapPath(values,x=>x,y=>y),'M1,10 L4,16 ');
 assert.equal(gapPath(values,x=>x,y=>y,2,3),'M2,12 L3,14 ');
 assert.equal(gapPath([{x:0,y:null}],x=>x,y=>y),'');
 assert.equal(gapPath([{x:0,y:1},{x:1,y:2}],x=>x,y=>y),'');
});

test('dynamics hide short bounded islands but preserve established and ongoing segments',()=>{
 const raw=[10,null,20,20,20,20,20,null,30,30,30,30,30,30,30,null,40,40];
 const values=raw.map((y,i)=>({x:i*86400000,y}));
 const filtered=hideShortIslands(values);
 assert.deepEqual(filtered.map(p=>p.y),[10,null,null,null,null,null,null,null,30,30,30,30,30,30,30,null,40,40]);
 assert.deepEqual(values.map(p=>p.y),raw);
 assert.equal(gapPath(filtered,x=>x,y=>y).match(/M/g).length,2);
});

test('overview cadence uses the latest fixed-pace estimate and exact previous year',()=>{
 const days=[{date:'2025-12-11',paces:{390:{cadence_spm:160}}},{date:'2026-12-11',paces:{390:{cadence_spm:176}}}];
 assert.equal(cadenceComparison(days).value,176);
 assert.equal(cadenceComparison(days).change,10);
 assert.equal(cadenceComparison(days.slice(1)).change,null);
 assert.equal(cadenceComparison([...days,{date:'2026-12-12',paces:{390:{cadence_spm:null}}}]).value,null);
 assert.equal(cadenceComparison([]).value,null);
});
