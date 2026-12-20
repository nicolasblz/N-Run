import {esc,number as num,categoryColor,sessionName,sessionCity} from './format.js';
import {topScoredRuns} from './ui_state.js';

const families=[['performance','Performance'],['hr','HR'],['endurance','Endurance']];
const MINIMUM_DAYS=5;
const MINIMUM_SPAN_DAYS=14;

function quantile(values,fraction){
 const sorted=[...values].sort((a,b)=>a-b);
 const index=(sorted.length-1)*fraction,lower=Math.floor(index),weight=index-lower;
 return sorted[lower]*(1-weight)+sorted[Math.ceil(index)]*weight;
}

export function monthlyScoreRankings(sessions,scoreMaps){
 const results={};
 for(const [family] of families){
  const months=new Map();
  const scores=scoreMaps[family]??{};
  for(const session of sessions){
   const score=scores[session.session_id];
   if(session.status!=='ok'||!Number.isFinite(score)||score<0||score>100||!/^\d{4}-\d{2}-\d{2}$/.test(session.date)||!Number.isFinite(Date.parse(session.date)))continue;
   const month=session.date.slice(0,7);
   if(!months.has(month))months.set(month,new Map());
   const days=months.get(month);
   if(!days.has(session.date))days.set(session.date,[]);
   days.get(session.date).push(score);
  }
  const ranked=[];
  for(const [month,days] of months){
   const dates=[...days.keys()].sort();
   const span=(Date.parse(dates.at(-1))-Date.parse(dates[0]))/86400000;
   if(days.size<MINIMUM_DAYS||span<MINIMUM_SPAN_DAYS)continue;
   const values=[...days.values()].map(scores=>family==='hr'?quantile(scores,.5):Math.max(...scores));
   const score=family==='hr'?values.reduce((sum,value)=>sum+value,0)/values.length:.5*quantile(values,.75)+.5*quantile(values,.9);
   ranked.push({month,score,days:days.size,first:dates[0],last:dates.at(-1)});
  }
  results[family]=ranked.sort((a,b)=>b.score-a.score||b.month.localeCompare(a.month));
 }
 return results;
}

export function rankingCards({sessions=[],scoreMaps={},eventNames={}}={}){
 const months=monthlyScoreRankings(sessions,scoreMaps);
 return families.map(([key,label])=>{
  const ranks=scoreMaps[key]??{},runs=topScoredRuns(sessions,ranks);
  const ranking=runs.length?`<ol>${runs.map((run,index)=>`<li><a href="#session=${encodeURIComponent(run.session_id)}" data-session="${esc(run.session_id)}" style="--row-color:${categoryColor(run.category)}"><span class="ranking-position">${index+1}</span><span class="ranking-run"><time datetime="${esc(run.date)}">${esc(run.date)}${sessionCity(run)?` (${esc(sessionCity(run))})`:''}</time><span class="ranking-name">${esc(sessionName(run,eventNames))}</span></span><strong>${num(ranks[run.session_id])}</strong></a></li>`).join('')}</ol>`:'<p class="muted">No scored sessions</p>';
  const bestMonth=months[key][0];
  const monthLabel=bestMonth?new Intl.DateTimeFormat('en-GB',{month:'long',year:'numeric',timeZone:'UTC'}).format(new Date(bestMonth.month+'-01T00:00:00Z')):'';
  return `<article class="score-ranking score-${key}"><h2>${label}${monthLabel?`<span class="score-best-month"><span class="score-best-month-label">Best month</span><span class="score-best-month-value">${esc(monthLabel)}</span></span>`:''}</h2>${ranking}</article>`;
 }).join('');
}
