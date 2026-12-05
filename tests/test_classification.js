const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const text = fs.readFileSync('static/app.js', 'utf8');
const source = text.slice(text.indexOf('const hasZeroScore'), text.indexOf('const periodKey'));
const {hasLowScore, hasZeroScore, category, visibleFlags} = vm.runInNewContext(source + ';({hasLowScore,hasZeroScore,category,visibleFlags})');
for (const [score, points, low] of [[0,100,false],[84.99,100,true],[85,100,false],[100,100,false],[1,0,false],[null,100,false],[1,null,false]]) {
  assert.strictEqual(hasLowScore({score, points_possible:points}), low);
}
assert.strictEqual(hasZeroScore({score:null}), false);
assert.strictEqual(category({score:0, missing:false, state:'graded'}), 'zero');
assert.strictEqual(category({score:0, missing:true, state:'graded'}), 'missing');
assert.strictEqual(visibleFlags({score:0, missing:true, late:true}).zero, false);
assert.strictEqual(visibleFlags({score:0, missing:true, late:true}).late, false);
assert.strictEqual(visibleFlags({score:0, missing:false, state:'graded'}).zero, true);
assert.strictEqual(visibleFlags({score:0, missing:false, late:true}).late, true);
assert.strictEqual(category({score:10, points_possible:20, late:true, state:'graded'}), 'low');
assert.strictEqual(category({late:true, state:'graded'}), 'late');
assert.strictEqual(category({state:'graded', due:'2000-01-01', submission_types:['on_paper']}), null);
assert.strictEqual(category({state:'unsubmitted', due:'2000-01-01', submission_types:null}), 'missing');
assert.strictEqual(category({state:'unsubmitted', due:'not-a-date'}), null);
const printSource = text.slice(text.indexOf('function printStatus('), text.indexOf('function updateSelection('));
const printStatus = vm.runInNewContext(source + '\n' + printSource + ';printStatus', {savedStatus: a=>a.stale_since});
assert.strictEqual(printStatus({score:0, points_possible:20, missing:true, late:true}), 'Missing in Canvas');
assert.strictEqual(printStatus({score:0, points_possible:20, missing:false, state:'graded'}), 'Score 0 / 20');
assert.match(printStatus({missing:true,stale_since:'2026-01-01'}), /2026-01-01/);
console.log('Assignment classification and print status checks passed');
const timeSource = text.slice(text.indexOf('const upcomingStatus'), text.indexOf('const periodKey'));
let nowTime = Date.parse('2026-12-03T12:00:00Z');
class ClockDate extends Date {
  constructor(...args) { super(...(args.length ? args : [nowTime])); }
  static now() { return nowTime; }
}
const olderSource = text.slice(text.indexOf('function isLikelyOlder('), text.indexOf('function render(){'));
const timeSignature = vm.runInNewContext(timeSource + olderSource + ';timeSignature', {Date: ClockDate});
const timed = [{assignments:[{due:'2026-12-04T12:30:00Z', state:'unsubmitted'}]}];
const before = timeSignature(timed);
nowTime += 60 * 60 * 1000;
const withinDay = timeSignature(timed);
assert.notStrictEqual(before, withinDay);
nowTime += 24 * 60 * 60 * 1000;
assert.notStrictEqual(withinDay, timeSignature(timed));
const periods = [{assignments:[], courses:[{periods:[{start:'2026-12-05T12:00:00Z',end:'2026-12-06T12:00:00Z'}]}]}];
const future = timeSignature(periods);
nowTime = Date.parse('2026-12-05T12:00:00Z');
const current = timeSignature(periods);
assert.notStrictEqual(future, current);
nowTime = Date.parse('2026-12-06T12:00:01Z');
assert.notStrictEqual(current, timeSignature(periods));
nowTime = Date.parse('2026-12-03T12:00:00Z');
const aging = [{assignments:[{course_id:'1', due:'2026-06-06T12:00:00Z', state:'graded'}], courses:[{id:'1', periods:[]}]}];
const recent = timeSignature(aging);
nowTime += 86400000;
assert.notStrictEqual(recent, timeSignature(aging));
console.log('Time-dependent dashboard status checks passed');
const periodSource = text.slice(text.indexOf('const periodKey'), text.indexOf('function configurePeriods('));
const grading = vm.runInNewContext(periodSource + ';({periodsFor,assignmentInPeriod})', {
  Date:ClockDate, category:()=> 'low', selectedPeriod:'2027-01-01T00:00:00Z|2027-02-01T00:00:00Z'
});
const futurePeriod = {id:'1', start:'2027-01-01T00:00:00Z', end:'2027-02-01T00:00:00Z'};
const gradedChild = {courses:[{id:'2', periods:[futurePeriod]}]};
assert.strictEqual(grading.periodsFor(gradedChild)[0], futurePeriod);
assert.ok(grading.assignmentInPeriod({course_id:'2', period_id:'1'}, gradedChild));
const isLikelyOlder = vm.runInNewContext(olderSource+';isLikelyOlder');
const now = Date.parse('2026-12-03T12:00:00Z');
const course = {id:'1', periods:[]};
assert.strictEqual(isLikelyOlder(course, [], now), false);
assert.strictEqual(isLikelyOlder(course, [{course_id:'1',due:'2024-09-01T00:00:00Z'}], now), true);
assert.strictEqual(isLikelyOlder(course, [{course_id:'1',due:'2024-09-01T00:00:00Z'},{course_id:'1',due:'2026-11-01T00:00:00Z'}], now), false);
assert.strictEqual(isLikelyOlder({id:'1', periods:[{end:'2026-12-20T00:00:00Z'}]}, [{course_id:'1',due:'2024-09-01T00:00:00Z'}], now), false);
assert.strictEqual(isLikelyOlder(course, [{course_id:'1',due:'invalid'}], now), false);
console.log('Older-course date checks passed');
const renderSource = text.slice(text.indexOf('function render(){'), text.indexOf('function applyFilters(){'));
const controls = {};
const focused = {closest: selector => selector === '.row' ? {querySelector: () => ({dataset:{key:'work'}})} : null, matches: () => false};
let restored = false;
const replacement = {dataset:{key:'work'}, focus: () => { restored = true; }};
vm.runInNewContext(renderSource + ';render()', {
  $: selector => controls[selector] ||= {classList:{toggle:()=>{}}},
  document:{activeElement:focused, body:{classList:{toggle:()=>{}}}, querySelectorAll:()=>[]},
  data:{children:[{id:'1', name:'Student', assignments:[], courses:[]}], warnings:[]},
  selectedStudent:'1', selectedCourse:'', managed:false, sample:false, showOlder:false, activeFilter:'all', selectedAssignments:new Map(),
  renderedTimeSignature:'', timeSignature:()=>'', escapeHTML: String, configurePeriods:()=>{}, hiddenKeys:()=>new Set(),
  applyFilters:()=>{}, visibleSelectionBoxes:()=>[replacement]
});
assert.ok(restored);
console.log('Dashboard redraw keeps assignment focus');
const pickerControls={};
const nextChoices=['other','focused'].map(student=>({dataset:{student},focus(){restored=this.dataset.student;}}));
const pickerContext = {
  $:selector=>pickerControls[selector] ||= {classList:{toggle(){}}, replaceChildren(){this.textContent='';}},
  document:{activeElement:{closest:()=>({dataset:{student:'focused'}})}, body:{classList:{toggle(){},remove(){}}}, querySelectorAll:()=>nextChoices},
  data:{children:[{id:'other',name:'Other'},{id:'focused',name:'Student'}],warnings:[]},
  selectedStudent:null, selectedAssignments:new Map(), managed:false, sample:false, renderedTimeSignature:'', timeSignature:()=>'', escapeHTML:String
};
const renderPicker = vm.runInNewContext(renderSource + ';render', pickerContext);
renderPicker();
assert.strictEqual(restored,'focused');
pickerContext.selectedStudent='removed';
pickerContext.selectedAssignments.set('old-work',{});
pickerContext.$('#printHandout').textContent='Old schoolwork';
renderPicker();
assert.strictEqual(pickerContext.selectedAssignments.size,0);
assert.strictEqual(pickerControls['#printHandout'].textContent,'');
const hiddenSettingsSource = text.slice(text.indexOf('async function loadHidden('), text.indexOf("$('#hideSelected').onclick="));
const blockedElements = {};
const blockedContext = {
  $: selector => blockedElements[selector] ||= {textContent:'Existing content', replaceChildren(){this.textContent='';}},
  document:{body:{classList:{remove(){}}}}, managed:true, sample:false, hiddenAvailable:true, hiddenVersion:0,
  selectedAssignments:new Map([['work',{}]]), showManagedStatus:status=>assert.strictEqual(status,'settings'),
  fetchLocalJSON:async()=>{throw Error('Could not open settings');}
};
vm.runInNewContext(hiddenSettingsSource + renderSource + ';loadHidden(()=>true).then(render)', blockedContext).then(()=>{
  assert.strictEqual(blockedContext.hiddenAvailable,false);
  assert.strictEqual(blockedContext.selectedAssignments.size,0);
  for(const selector of ['#kids','#studentChoices','#printHandout'])assert.strictEqual(blockedElements[selector].textContent,'');
}).catch(error=>{console.error(error);process.exitCode=1;});
const selectionSource = text.slice(text.indexOf('function updateSelection(){'), text.indexOf("$('#selectAllShown').addEventListener"));
const selectionControls = {};
const selectionContext = {
  selectedAssignments:new Map([['a',{course:'Math'}],['b',{course:'English'}]]),
  visibleSelectionBoxes:()=>[], maxHideKeys:1, hiddenAvailable:true, sample:false, activeFilter:'all', data:null, hideRequest:null,
  escapeHTML:String, printStatus:()=>'', document:{body:{classList:{toggle:()=>{}}}},
  $: selector => selectionControls[selector] ||= {classList:{toggle:()=>{}}}
};
vm.runInNewContext(selectionSource + ';updateSelection()', selectionContext);
assert.ok(selectionControls['#hideSelected'].disabled);
assert.ok(!selectionControls['#printSelected'].disabled);
assert.match(selectionControls['#selectionCount'].textContent, /Select up to 1/);
const connectionSource = text.slice(text.indexOf("$('#managedRetry').onclick="), text.indexOf('setInterval(()=>'));
const fetchSource = text.slice(text.indexOf('async function fetchLocalJSON('), text.indexOf('async function loadHidden('));
let retry, connectionError, deadline, stallBody = false, bodyStarted;
let status;
const elements = {};
const context = {
  fetch: async (path, {signal}) => {
    if (!status) throw Error('offline');
    return {ok:true, json: () => stallBody ? new Promise((resolve, reject)=>{
      signal.addEventListener('abort',()=>reject(Error('timeout')));
      bodyStarted();
    }) : Promise.resolve(status)};
  },
  managed: false, data: null, sample: false, accountSession: '', refreshRevision: 0, connectionTimer: null, checkingConnection: false, checkConnectionAgain: false, localUnavailable: false,
  $: selector => elements[selector] ||= {replaceChildren(){}}, URL, AbortController, maxHideKeys:500,
  load: () => { throw Error('Retry tried Canvas before reconnecting to the local server'); },
  showManagedStatus: (status, message) => { connectionError = [status, message]; },
  setTimeout: (callback, delay) => { if(delay===10000)deadline=callback;else retry=[callback,delay]; },
  clearTimeout: () => {}
};
const checkConnection = vm.runInNewContext(fetchSource + connectionSource + ';checkConnection', context);
checkConnection().then(async () => {
  assert.strictEqual(connectionError[0], 'error');
  assert.strictEqual(retry[0], checkConnection);
  assert.strictEqual(retry[1], 30000);
  status = {managed:false, connected:false, canvas_origin:'https://SCHOOL.example.edu:443'};
  await elements['#managedRetry'].onclick();
  assert.strictEqual(elements['#welcome'].hidden, false);
  assert.strictEqual(elements['#managedStatus'].hidden, true);
  assert.strictEqual(elements['#canvasSettings'].href, 'https://school.example.edu/profile/settings');
  stallBody = true;
  const reading = new Promise(resolve=>{bodyStarted=resolve;});
  const stalled = checkConnection();
  await reading;
  await checkConnection();
  deadline();
  await stalled;
  assert.strictEqual(context.checkingConnection, false);
  assert.strictEqual(retry[0], checkConnection);
  assert.strictEqual(retry[1], 0);
  stallBody = false;
  const old = {fetched_at:'2026-12-03T12:00:00Z'};
  const fresh = {fetched_at:'2026-12-03T12:01:00Z'};
  context.data = old;
  context.hiddenByStudent = {};
  context.hiddenAvailable = true;
  context.sample = false;
  status = {managed:true, connected:true, account_session:'', data:old, status:'error'};
  context.loadHidden = async () => { context.data = fresh; context.refreshRevision++; };
  await checkConnection();
  assert.strictEqual(context.data, fresh);
  assert.strictEqual(elements['#managedNotice'], undefined);
  Object.assign(context,{selectedStudent:'1', selectedCourse:'', selectedPeriod:'current', activeFilter:'all', showOlder:false,
    selectedAssignments:new Map([['old-work',{}]]), hiddenVersion:0, render(){}});
  status={managed:false,connected:true,account_session:'replacement',data:{children:[],fetched_at:'new'}};
  await retry[0]();
  assert.strictEqual(context.accountSession,'replacement');
  assert.strictEqual(context.selectedStudent,null);
  assert.strictEqual(context.selectedAssignments.size,0);
  status={managed:false,connected:false};
  await retry[0]();
  assert.strictEqual(context.data,null);

  const loadSource=text.slice(text.indexOf('async function load(newToken){'),text.indexOf("$('#connectOpen').onclick="));
  let requests=0, resolveRefresh, manualDeadline, manualPolls=0;
  const manualContext={
    ...context, manualRefresh:false, refreshRevision:0, accountSession:'', data:fresh, render:()=>{}, checkConnection:()=>{manualPolls++;},
    setTimeout:(callback,delay)=>{assert.strictEqual(delay,30000);manualDeadline=callback;},
    fetch:(path,{signal})=>{requests++;return new Promise((resolve,reject)=>{resolveRefresh=resolve;signal.addEventListener('abort',()=>reject(Error('timeout')));});}
  };
  const load=vm.runInNewContext(fetchSource+loadSource+';load',manualContext);
  const first=load();
  await load();
  assert.strictEqual(requests,1);
  manualContext.accountSession='newer-account';
  resolveRefresh({ok:true,json:async()=>({...old,account_session:'previous-account'})});
  await first;
  assert.strictEqual(manualContext.data,fresh);
  assert.strictEqual(manualContext.accountSession,'newer-account');
  const waiting=load();
  manualDeadline();
  await waiting;
  assert.strictEqual(manualContext.manualRefresh,false);
  assert.strictEqual(manualPolls,2);

  const hideSource=text.slice(text.indexOf('function closeHide(){'),text.indexOf("$('#classSelect').addEventListener"));
  const fields={};
  let sent, reconciled=0;
  const getField=selector=>fields[selector] ||= {open:true, close(){this.open=false;},addEventListener(){},focus(){}};
  getField('#parentPassword').value='a🔑bc';
  vm.runInNewContext(hideSource,{
    $:getField, AbortController, hideRequest:null, pendingHide:{action:'hide',keys:['work']}, hiddenVersion:0, accountSession:'', data:{},
    loadHidden:async()=>{reconciled++;}, render:()=>{},
    fetchLocalJSON:async (path,options,controller)=>{
      sent=JSON.parse(options.body).password;
      await new Promise((resolve,reject)=>controller.signal.addEventListener('abort',()=>reject(Error('interrupted'))));
    }
  });
  const hiding=fields['#hideForm'].onsubmit({preventDefault(){}});
  assert.strictEqual(sent,'a🔑bc');
  fields['#hideCancel'].onclick();
  await hiding;
  assert.strictEqual(fields['#hideModal'].open,false);
  assert.strictEqual(fields['#hideConfirm'].disabled,false);
  assert.strictEqual(reconciled,1);
  console.log('Connection retry, Canvas links, and delayed poll checks passed');
}).catch(error => { console.error(error); process.exitCode = 1; });
