import test from 'node:test';
import assert from 'node:assert/strict';
import {filterRoutes,segmentDistance} from '../src/run/static/maps.js';
import {readRoute} from '../src/run/static/ui_state.js';
test('map dates are inclusive and route is restored',()=>{
 assert.deepEqual(filterRoutes([{date:'2026-01-01'},{date:'2026-01-02'},{date:'2026-01-03'}],'2026-01-01','2026-01-02').map(r=>r.date),['2026-01-01','2026-01-02']);
 assert.equal(readRoute('#view=map&from=2026-01-01').view,'map');
});
test('hit tests select overlapping paths and ignore distant points',()=>{
 const p={x:5,y:1},a={x:0,y:0},b={x:10,y:0};
 assert.equal(segmentDistance(p,a,b),1);
 assert.ok(segmentDistance({x:20,y:20},a,b)>7);
});
