import test from 'node:test';
import assert from 'node:assert/strict';
import {sprintRows,sprintShades,sprintAverages} from '../src/run/static/session_detail.js';
import {sessionName} from '../src/run/static/format.js';
import {sessionComparison} from '../src/run/static/ui_state.js';

const lap={start_s:100,end_s:108.4,duration_s:8.4,distance_m:60,intensity:'active',recorded_distance:true};
const work={...lap,role:'work',distance_m:64};
test('only the top three sprint results and ties are shaded, darkest for first',()=>{
 assert.deepEqual(sprintShades([8,8.5,9,9,10,NaN],true),[.5,.35,.2,.2,0,0]);
 assert.deepEqual(sprintShades([28,30,30,29]),[0,.5,.5,.2]);
 assert.deepEqual(sprintShades([8,8,null]),[.5,.5,0]);
});
const samples=Array.from({length:15},(_,i)=>({
 elapsed_s:100+i,chain_id:1,valid_duration_s:1,distance_increment_m:7,
 speed_mps:i<7?5:i<=11?8:11,
}));

test('sprint speed and acceleration use distance independently of Garmin speed',()=>{
 const [row]=sprintRows([work,{role:'recovery'}],[lap],samples,[{start_s:100,duration_s:8+4/7}]);
 assert.equal(row.distance,60);
 assert.equal(row.duration,8.4);
 assert.equal(row.average,60*3.6/8.4);
 assert.equal(row.estimatedTime,8+4/7);
 assert.equal(row.estimatedAverage,60*3.6/(8+4/7));
 assert.equal(row.values[0].y,0);
 assert.deepEqual(row.values.at(-1),{x:9,y:63});
 assert.ok(!('peak' in row));
 assert.ok(Math.abs(row.three-25.2)<1e-10);
 assert.ok(Math.abs(row.split20-20/7)<1e-10);
 assert.ok(Math.abs(row.accelerationIndex-100)<1e-10);
 assert.equal(row.five,25.2);
});

test('best speeds use complete rolling windows and exclude recovery',()=>{
 const increments=[0,2,4,6,8,9,10,7,5,4,15,15,15];
 const [row]=sprintRows([work],[lap],samples.map((p,i)=>({...p,distance_increment_m:increments[i]})));
 assert.equal(row.three,27*3.6/3);
 assert.equal(row.five,40*3.6/5);
 assert.equal(row.split20,4);
 assert.ok(Math.abs(row.accelerationIndex-100*5/9)<1e-10);
});

test('a short or interrupted sprint has no 20 m split and missing values do not lower averages',()=>{
 for(const row of [sprintRows([work],[{...lap,distance_m:18}],samples)[0],
                   sprintRows([work],[lap],samples.slice(0,3))[0]]){
  assert.equal(row.split20,null);
  assert.equal(row.accelerationIndex,null);
 }
 const [row]=sprintRows([work],[lap],samples.slice(0,3).map(p=>({...p,distance_increment_m:10})));
 assert.ok(row.split20>0);
 assert.equal(row.accelerationIndex,null);
 assert.deepEqual(sprintAverages([{split20:3.1,three:28},{split20:3.3,three:30},{split20:null}]),
  {split20:3.2,three:29,accelerationIndex:null,estimatedAverage:null});
});

test('sprints never bridge a missing sample or pause',()=>{
 for(const data of [samples.filter((_,i)=>i!==4), samples.map((p,i)=>({...p,chain_id:i<4?1:2}))]){
  const [row]=sprintRows([work],[],data);
  assert.equal(row.values.length,4);
  assert.equal(row.five,null);
  assert.equal(row.estimatedTime,null);
  assert.equal(row.estimatedAverage,null);
  assert.equal(row.recorded,false);
 }
});

test('sprint title and comparison use complete estimates only',()=>{
 const run={category:'sprint',status:'ok',session_id:'a',description:'6 x 60 m @ 2:26/km',
  work_s:52.396,work_distance_m:360,sprint_estimates:Array.from({length:6},()=>({distance_m:60,duration_s:8.1}))};
 assert.equal(sessionName(run),'6 x 60 m @ 2:15/km');
 const point=sessionComparison(run,[run]).values[0];
 assert.ok(Math.abs(point.y-48.6)<1e-8&&Math.abs(point.x-135)<1e-8);
 run.sprint_estimates[0].duration_s=null;
 assert.equal(sessionName(run),run.description);
 assert.equal(sessionComparison(run,[run]).values[0].y,run.work_s);
});
