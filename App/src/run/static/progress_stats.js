export function previousYearDate(day){
 const date=new Date(day+'T00:00:00Z'),month=date.getUTCMonth();
 date.setUTCFullYear(date.getUTCFullYear()-1);
 if(date.getUTCMonth()!==month)date.setUTCDate(0);
 return date.toISOString().slice(0,10);
}
export function paceComparison(days,hr){
 const latest=days.at(-1);
 if(!latest)return {value:null,change:null};
 const previous=days.find(d=>d.date===previousYearDate(latest.date));
 const value=latest.paces[String(hr)]?.seconds_per_km;
 const before=previous?.paces[String(hr)]?.seconds_per_km;
 const valid=Number.isFinite(value)&&value>0;
 return {value:valid?value:null,change:valid&&Number.isFinite(before)&&before>0?(before-value)/before*100:null};
}

export function personalRecords(efforts,sessions=[],maximumSpeed=null){
 const records=[[400,'400 m'],[1000,'1 km'],[3000,'3 km'],[5000,'5 km'],[10000,'10 km'],[21097.5,'Half marathon'],[42195,'Marathon']].map(([target,label])=>{
  const candidates=efforts.filter(e=>e.target_unit==='distance'&&e.target_value===target&&Number.isFinite(e.duration_s)&&e.duration_s>0);
  const ranking=candidates.sort((a,b)=>a.duration_s-b.duration_s||a.date.localeCompare(b.date)).slice(0,5)
   .map(e=>({...e,pace_s_per_km:e.duration_s*1000/target}));
  return {label,ranking,record:ranking[0]??null,pace:ranking[0]?.pace_s_per_km??null};
 });
 const runs=sessions.filter(s=>s.status==='ok'&&Number.isFinite(s.distance_m)&&s.distance_m>0&&Number.isFinite(s.timer_s)&&s.timer_s>0)
  .sort((a,b)=>b.distance_m-a.distance_m||a.date.localeCompare(b.date)).slice(0,5)
  .map(s=>({...s,duration_s:s.timer_s,pace_s_per_km:s.timer_s*1000/s.distance_m}));
 const longest=runs[0]??null;
 records.push({label:'Longest run',ranking:runs,record:longest,distance:longest?.distance_m??null,pace:longest?.pace_s_per_km??null});
 records.unshift({label:'Maximum speed',ranking:maximumSpeed?.ranking??(maximumSpeed?[maximumSpeed]:[]),record:maximumSpeed,speed:maximumSpeed?maximumSpeed.speed_mps*3.6:null,pace:maximumSpeed?.pace_s_per_km??null});
 return records;
}

export const MIN_DYNAMICS_SEGMENT_DAYS=7;
export function hideShortIslands(values,minDays=MIN_DYNAMICS_SEGMENT_DAYS){
 const result=values.map(p=>({...p}));
 let start=null;
 for(let i=0;i<values.length;i++){
  if(Number.isFinite(values[i].y)){start??=i;continue}
  if(start!==null){
   const days=(values[i-1].x-values[start].x)/86400000+1;
   if(start>0&&days<minDays)for(let j=start;j<i;j++)result[j].y=null;
   start=null;
  }
 }
 return result;
}

export function cadenceComparison(days){
 const latest=days.at(-1),beforeDate=latest?previousYearDate(latest.date):'';
 const previous=days.find(day=>day.date===beforeDate);
 const value=latest?.paces?.['390']?.cadence_spm,before=previous?.paces?.['390']?.cadence_spm;
 const valid=Number.isFinite(value)&&value>0;
 return {value:valid?value:null,before:before??null,date:latest?.date??'',beforeDate,
  change:valid&&Number.isFinite(before)&&before>0?(value-before)/before*100:null};
}
