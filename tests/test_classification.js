const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const text = fs.readFileSync('static/app.js', 'utf8');
const source = text.slice(text.indexOf('const hasZeroScore'), text.indexOf('const periodKey'));
const {hasLowScore, hasZeroScore, category} = vm.runInNewContext(source + ';({hasLowScore,hasZeroScore,category})');
for (const [score, points, low] of [[0,100,false],[84.99,100,true],[85,100,false],[100,100,false],[1,0,false],[null,100,false],[1,null,false]]) {
  assert.strictEqual(hasLowScore({score, points_possible:points}), low);
}
assert.strictEqual(hasZeroScore({score:null}), false);
assert.strictEqual(category({score:0, missing:false, state:'graded'}), 'zero');
assert.strictEqual(category({score:0, missing:true, state:'graded'}), 'missing');
assert.strictEqual(category({score:10, points_possible:20, late:true, state:'graded'}), 'low');
assert.strictEqual(category({late:true, state:'graded'}), 'late');
assert.strictEqual(category({state:'graded', due:'2000-01-01', submission_types:['on_paper']}), null);
assert.strictEqual(category({state:'unsubmitted', due:'2000-01-01', submission_types:null}), 'missing');
assert.strictEqual(category({state:'unsubmitted', due:'not-a-date'}), null);
console.log('Assignment classification checks passed');
const olderSource = text.slice(text.indexOf('function isLikelyOlder('), text.indexOf('function render(){'));
const isLikelyOlder = vm.runInNewContext(olderSource+';isLikelyOlder');
const now = Date.parse('2026-12-03T12:00:00Z');
const course = {id:'1', periods:[]};
assert.strictEqual(isLikelyOlder(course, [], now), false);
assert.strictEqual(isLikelyOlder(course, [{course_id:'1',due:'2024-09-01T00:00:00Z'}], now), true);
assert.strictEqual(isLikelyOlder(course, [{course_id:'1',due:'2024-09-01T00:00:00Z'},{course_id:'1',due:'2026-11-01T00:00:00Z'}], now), false);
assert.strictEqual(isLikelyOlder({id:'1', periods:[{end:'2026-12-20T00:00:00Z'}]}, [{course_id:'1',due:'2024-09-01T00:00:00Z'}], now), false);
assert.strictEqual(isLikelyOlder(course, [{course_id:'1',due:'invalid'}], now), false);
console.log('Older-course date checks passed');
