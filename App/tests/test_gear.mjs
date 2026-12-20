import test from 'node:test';
import assert from 'node:assert/strict';
import {assignmentChanges} from '../src/run/static/gear.js';
import {readRoute} from '../src/run/static/ui_state.js';

test('filtered selections preserve untouched and hidden assignments',()=>{
 const original=new Set(['1','2','3']),selected=new Set(original);
 selected.delete('2');selected.add('4');
 assert.deepEqual(assignmentChanges(original,selected,'shoe'),{'2':null,'4':'shoe'});
 assert.deepEqual(assignmentChanges(original,original,'shoe'),{});
});
test('gear is a routable view',()=>assert.equal(readRoute('#view=gear').view,'gear'));
