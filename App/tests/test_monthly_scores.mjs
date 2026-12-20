import test from 'node:test';
import assert from 'node:assert/strict';
import {monthlyScoreRankings,rankingCards} from '../src/run/static/score_rankings.js';

const sessions=['01','05','10','15','20'].map((day,i)=>({session_id:String(i),status:'ok',date:'2026-01-'+day}));
const scores={0:10,1:20,2:30,3:40,4:50};

test('monthly percentiles and HR mean use distinct scored days',()=>{
 const result=monthlyScoreRankings(sessions,{performance:scores,hr:scores,endurance:scores});
 assert.equal(result.performance[0].score,43);
 assert.equal(result.endurance[0].score,43);
 assert.equal(result.hr[0].score,30);
 assert.equal(result.hr[0].days,5);
 const duplicate={...sessions[0],session_id:'extra'};
 const repeated=monthlyScoreRankings([...sessions,duplicate],{performance:{...scores,extra:50},hr:{...scores,extra:50}});
 assert.equal(repeated.performance[0].days,5);
 assert.equal(repeated.hr[0].score,34);
});

test('five valid days spanning fourteen days are required per score family',()=>{
 assert.equal(monthlyScoreRankings(sessions.slice(0,4),{hr:scores}).hr.length,0);
 const short=sessions.map((s,i)=>({...s,date:'2026-01-0'+(i+1)}));
 assert.equal(monthlyScoreRankings(short,{hr:scores}).hr.length,0);
 assert.equal(monthlyScoreRankings(sessions,{hr:{...scores,4:null}}).hr.length,0);
 assert.equal(monthlyScoreRankings(sessions.map(s=>({...s,status:'error'})),{hr:scores}).hr.length,0);
 assert.equal(monthlyScoreRankings(sessions,{hr:{0:0,1:0,2:0,3:0,4:0}}).hr[0].score,0);
});

test('monthly ranking prefers higher scores and the latest month for exact ties',()=>{
 const feb=sessions.map(s=>({...s,session_id:'f'+s.session_id,date:s.date.replace('-01-','-02-')}));
 const febScores=Object.fromEntries(feb.map(s=>[s.session_id,80]));
 const result=monthlyScoreRankings([...sessions,...feb],{hr:{...scores,...febScores}});
 assert.equal(result.hr[0].month,'2026-02');
 const tied=monthlyScoreRankings([...sessions,...feb],{hr:Object.fromEntries([...sessions,...feb].map(s=>[s.session_id,80]))});
 assert.equal(tied.hr[0].month,'2026-02');
 const html=rankingCards({sessions,scoreMaps:{hr:scores}});
 assert.match(html,/class="score-best-month-label">Best month<\/span><span class="score-best-month-value">January 2026<\/span>/);
 assert.doesNotMatch(html,/title=/);
});
