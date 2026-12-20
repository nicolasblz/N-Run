import test from 'node:test';
import assert from 'node:assert/strict';
import {runningFacts,cityFacts} from '../src/run/static/runner_card.js';

const run=(id,date,distance=1000,extra={})=>({session_id:id,date,status:'ok',distance_m:distance,...extra});

test('streak counts each day once and crosses year boundaries',()=>{
 const rows=[run('a','2025-12-30'),run('b','2025-12-31'),run('c','2026-01-01'),run('d','2026-01-01'),run('e','2026-01-03'),run('bad','2026-01-02',1000,{status:'error'})];
 const result=runningFacts(rows);
 assert.deepEqual(result.streak,{days:3,start:'2025-12-30',end:'2026-01-01'});
 assert.deepEqual(result.rankings.streak.map(s=>s.days),[3,1]);
 assert.deepEqual(runningFacts([]).streak,null);
});

test('weeks start Monday and distance is summed before rounding',()=>{
 const rows=[run('sun','2026-01-04',1000.4),run('mon','2026-01-05',1200.2),run('tue','2026-01-06',1500.2)];
 rows.push({...rows[1]});
 const result=runningFacts(rows);
 assert.equal(result.week.start,'2026-01-05');
 assert.equal(result.week.distance,2700.4);
 assert.equal(result.month.start,'2026-01');
 assert.equal(result.month.distance,3700.8);
});

test('most elevation selects known numeric gain and ties keep earliest date',()=>{
 const result=runningFacts([run('b','2026-02-02',1000,{ascent_m:500}),run('a','2026-02-01',1000,{ascent_m:500}),run('c','2026-03-01',1000,{ascent_m:null})]);
 assert.equal(result.elevation.session_id,'a');
 assert.equal(runningFacts([]).elevation,null);
});

test('start hour uses configured timezone and daylight saving time',()=>{
 const rows=[run('winter','2026-01-01',1000,{start_utc:'2026-01-01T22:30:00Z'}),run('summer','2026-07-01',1000,{start_utc:'2026-07-01T21:30:00Z'}),run('missing','2026-02-01')];
 const result=runningFacts(rows,'Europe/Paris');
 assert.equal(result.hours[23],2);assert.equal(result.hours.reduce((a,b)=>a+b),2);
 assert.equal(result.hours.length,24);
});

test('most visited city uses run count rather than distance and unique city IDs',()=>{
 const a={id:'a',city:'Sampletown',country:'FR',runs:10,distance_m:10000};
 const b={id:'b',city:'Paris',country:'FR',runs:5,distance_m:100000};
 const facts=cityFacts({cities:[b,a,a]});
 assert.equal(facts.mostVisited.id,'a');assert.equal(facts.count,2);
 assert.deepEqual(facts.ranking,[a,b]);
 assert.equal(cityFacts(undefined).count,null);
 assert.equal(cityFacts({cities:[]}).count,0);
});


test('runner stats share record cards and use concise formatted details',async()=>{
 const {renderRunningFacts}=await import('../src/run/static/runner_card.js');
 const host={innerHTML:'',querySelector:()=>null},hours={innerHTML:''};
 const previous=globalThis.document;
 globalThis.document={querySelector:()=>hours};
 try{
  renderRunningFacts(host,{sessions:[run('a','2026-01-01',12345,{title:'Sampletown - Footing',ascent_m:400})],timeZone:'UTC',cities:{minimum_metres:200,cities:[{id:'fr',city:'Paris',country:'FR',runs:10,distance_m:123456}]}});
  assert.equal((host.innerHTML.match(/class="card record-card"/g)??[]).length,6);
  assert.equal((host.innerHTML.match(/role="tooltip"/g)??[]).length,5);
  assert.ok(host.innerHTML.includes('12.3 km'));
  assert.ok(host.innerHTML.includes('123.5 km'));
  assert.ok(host.innerHTML.includes('<small>2026-01-01</small><small>Sampletown</small>'));
  assert.ok(host.innerHTML.includes('<span>400 m</span><span>2026-01-01</span><span>Sampletown</span>'));
  assert.match(host.innerHTML,/<a class="card record-card" href="#view=history&amp;from=2026-01-01&amp;to=2026-01-01"><span class="record-name">Longest running streak/);
  assert.ok(!host.innerHTML.includes('At least'));
  assert.ok(!host.innerHTML.includes('FR -'));
 }finally{if(previous===undefined)delete globalThis.document;else globalThis.document=previous}
});
