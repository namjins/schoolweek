const $ = s => document.querySelector(s);
let data = null, sample = false, selectedStudent = null, selectedCourse = '', activeFilter = 'all', selectedPeriod = 'current', showOlder = false, managed = false, canvasOrigin = 'https://canvas.instructure.com';
let renderedTimeSignature = '';
let refreshRevision = 0, manualRefresh = false, connectionTimer, checkingConnection = false, checkConnectionAgain = false, localUnavailable = false, accountSession = '';
let hideRequest = null;
const selectedAssignments = new Map();
let hiddenByStudent = {}, parentConfigured = false, hiddenAvailable = false, hiddenVersion = 0, pendingHide = null, maxHideKeys = 0;
const hiddenKeys = () => new Set(hiddenByStudent[selectedStudent] || []);
const assignmentKey = a => JSON.stringify([String(a.course_id ?? a.course ?? ''),String(a.id || a.name)]);
const escapeHTML = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const upcomingStatus = d => {
  const hours = (new Date(d).getTime() - Date.now()) / 3600000;
  return hours <= 24 ? {style:'due-red', label:'Due within 24 hours'} : hours <= 72 ? {style:'due-yellow', label:'Due within 3 days'} : {style:'due-green', label:'Due later'};
};
const dateText = d => d ? new Date(d).toLocaleString(undefined, {month:'short',day:'numeric',year:'numeric',hour:'numeric',minute:'2-digit'}) : 'No due date';
const savedStatus = a => a.stale_since ? `Saved on ${dateText(a.stale_since)}` : '';
const hasZeroScore = a => typeof a.score === 'number' && Number.isFinite(a.score) && a.score === 0;
const hasLowScore = a => typeof a.score === 'number' && Number.isFinite(a.score) && a.score !== 0 && typeof a.points_possible === 'number' && Number.isFinite(a.points_possible) && a.points_possible > 0 && a.score / a.points_possible < 0.85;
const visibleFlags = a => ({zero: !a.missing && hasZeroScore(a), low: hasLowScore(a), late: !!a.late && !(a.missing && hasZeroScore(a))});
function category(a) {
  const submitted = !!a.submitted_at || ['submitted','graded','pending_review'].includes(a.state);
  const types = Array.isArray(a.submission_types) ? a.submission_types : [];
  if (a.missing) return 'missing';
  if (hasZeroScore(a)) return 'zero';
  if (hasLowScore(a)) return 'low';
  if (a.late) return 'late';
  if (!submitted && a.due && new Date(a.due) < new Date() && !types.includes('none')) return 'missing';
  if (!submitted && a.due && new Date(a.due) >= new Date() && !types.includes('none')) return 'upcoming';
  return null;
}
const timeSignature = children => JSON.stringify(children.map(child => [child.assignments.map(a => [category(a), category(a)==='upcoming' ? upcomingStatus(a.due).label : '']), (child.courses || []).map(c => [isLikelyOlder(c, child.assignments), (c.periods || []).map(p => [Date.now() >= new Date(p.start).getTime(), Date.now() > new Date(p.end).getTime()])])]));
const periodKey = p => `${p.start}|${p.end}`;
function periodsFor(child){
  const now=Date.now(), periods=new Map();
  for(const course of child.courses || []) for(const p of course.periods || []){
    const key=periodKey(p);
    if(!periods.has(key) && (key===selectedPeriod || new Date(p.end).getTime()<now || new Date(p.start).getTime()>now))periods.set(key,p);
  }
  return [...periods.values()].sort((a,b)=>new Date(b.end)-new Date(a.end));
}
function assignmentInPeriod(a, child){
  const type=category(a);
  if(!['missing','late','zero','low'].includes(type))return true;
  const course=(child.courses||[]).find(c=>String(c.id)===String(a.course_id));
  const periods=course?.periods||[];
  const period=periods.find(p=>String(p.id)===String(a.period_id));
  if(selectedPeriod==='unknown')return !period;
  if(!period)return false;
  if(selectedPeriod==='current'){
    const now=Date.now();return new Date(period.start).getTime()<=now && now<=new Date(period.end).getTime();
  }
  return periodKey(period)===selectedPeriod;
}
function configurePeriods(child){
  const now=Date.now();
  const otherPeriods=periodsFor(child).map(p=>{
    const start=new Date(p.start), end=new Date(p.end);
    const timing=start.getTime()>now ? `starts ${start.toLocaleDateString()}` : end.getTime()<now ? `ended ${end.toLocaleDateString()}` : 'current';
    return {value:periodKey(p),label:`${p.title} (${timing})`};
  });
  const options=[{value:'current',label:'Current grading period'},...otherPeriods,{value:'unknown',label:'Period unknown'}];
  if(!options.some(o=>o.value===selectedPeriod))selectedPeriod='current';
  $('#periodSelect').innerHTML=options.map(o=>`<option value="${escapeHTML(o.value)}">${escapeHTML(o.label)}</option>`).join('');
  $('#periodSelect').value=selectedPeriod;
  const unknown=child.assignments.filter(a=>['missing','late','zero','low'].includes(category(a)) && !(child.courses||[]).find(c=>String(c.id)===String(a.course_id))?.periods?.some(p=>String(p.id)===String(a.period_id))).length;
  const noCurrent=(child.courses||[]).filter(c=>!(c.periods||[]).some(p=>new Date(p.start).getTime()<=Date.now()&&Date.now()<=new Date(p.end).getTime())).length;
  const messages=[];
  if(unknown) messages.push(`${unknown} missing, late, zero-score, or low-score assignment${unknown===1?' has':'s have'} an unknown period. Select “Period unknown” to review.`);
  if(noCurrent)messages.push(`Canvas did not provide a current grading period for ${noCurrent} class${noCurrent===1?'':'es'}.`);
  $('#periodWarning').hidden=!messages.length;$('#periodWarning').textContent=messages.join(' ');
}
// A conservative date-based estimate: an undated course stays visible.
function isLikelyOlder(course, assignments, now=Date.now()){
  const dates=[...(course.periods||[]).map(p=>p.end), ...assignments.filter(a=>String(a.course_id || a.course)===String(course.id)).map(a=>a.due)]
    .filter(Boolean).map(d=>Date.parse(d)).filter(Number.isFinite);
  return dates.length>0 && Math.max(...dates)<now-180*86400000;
}
function render(){
  if(managed && !sample && !hiddenAvailable){
    selectedAssignments.clear();
    $('#kids').replaceChildren();
    $('#studentChoices').replaceChildren();
    $('#printHandout').replaceChildren();
    $('#selectionFooter').hidden=true;
    document.body.classList.remove('has-selection');
    if($('#hideModal').open)closeHide();
    $('#managedNotice').hidden=true;
    showManagedStatus('settings','Assignments will appear when Schoolweek can read the hidden assignment settings. Try again, or check the PIN recovery instructions.');
    return;
  }
  renderedTimeSignature=timeSignature(data.children);
  $('#welcome').hidden=true; $('#managedStatus').hidden=true;
  const selected = data.children.find(child => String(child.id ?? child.name) === selectedStudent);
  if (!selected && selectedStudent!==null){
    selectedStudent=null;
    selectedAssignments.clear();
    $('#kids').replaceChildren();
    $('#printHandout').replaceChildren();
    $('#selectionFooter').hidden=true;
    document.body.classList.remove('has-selection');
    if($('#hideModal').open)closeHide();
  }
  document.body.classList.toggle('viewing-student',!!selected);
  $('#studentPicker').hidden=!!selected; $('#dashboard').hidden=!selected;
  $('#connection').textContent=sample?'●  Sample data':'●  Connected to Canvas'; $('#connection').classList.toggle('live',!sample);
  if (!selected) {
    const focusedStudent=document.activeElement?.closest('.student-choice')?.dataset.student;
    $('#pickerWarnings').hidden=!data.warnings.length;
    $('#pickerWarnings').innerHTML=data.warnings.map(escapeHTML).join('<br>');
    $('#noStudents').hidden=!!data.children.length;
    $('#pickerRefresh').hidden=sample;
    $('#studentChoices').innerHTML=data.children.map(child=>`<button class="student-choice" data-student="${escapeHTML(child.id ?? child.name)}"><span class="avatar">${escapeHTML(child.name.slice(0,1).toUpperCase())}</span><span><strong>${escapeHTML(child.name)}</strong><small>View assignments</small></span></button>`).join('');
    const choices=[...document.querySelectorAll('.student-choice')];
    choices.forEach(button=>button.onclick=()=>{selectedStudent=button.dataset.student;selectedAssignments.clear();selectedCourse='';selectedPeriod='current';showOlder=false;activeFilter='all';$('#searchAssignments').value='';render()});
    if(focusedStudent!==undefined)(choices.find(button=>button.dataset.student===focusedStudent) || choices[0] || $('#pickerRefresh')).focus({preventScroll:true});
    return;
  }
  const focused = document.activeElement;
  const focusedRow = focused?.closest('.row');
  const focusedKey = focusedRow?.querySelector('.assignment-select')?.dataset.key;
  const focusedFilter = focused?.closest('.metric')?.dataset.filter;
  $('#connection').textContent=sample?'●  Sample data':'●  Connected to Canvas'; $('#connection').classList.toggle('live',!sample);
  $('#studentTitle').textContent=selected.name + '’s schoolwork';
  $('#updated').textContent=sample?'SAMPLE DATA':data.fetched_at?'Last refreshed '+new Date(data.fetched_at).toLocaleString([],{month:'short',day:'numeric',year:'numeric',hour:'numeric',minute:'2-digit'}):'Refresh time unavailable';
  $('#refresh').hidden=sample;
  const available=new Map(selected.assignments.map(a=>[assignmentKey(a),a]));
  for(const key of selectedAssignments.keys()){if(available.has(key) && hiddenKeys().has(key)===(activeFilter==='hidden'))selectedAssignments.set(key,available.get(key));else selectedAssignments.delete(key)}
  const allCourses=selected.courses || [];
  const olderIds=new Set(allCourses.filter(course=>isLikelyOlder(course,selected.assignments)).map(course=>String(course.id)));
  const visibleCourses=allCourses.filter(course=>showOlder || !olderIds.has(String(course.id)));
  const visibleChild={...selected,courses:visibleCourses,assignments:selected.assignments.filter(a=>showOlder || !olderIds.has(String(a.course_id || a.course)))};
  $('#showOlder').checked=showOlder;
  $('#olderCourseNote').textContent=olderIds.size ? `${olderIds.size} likely older course${olderIds.size===1?'':'s'} ${showOlder?'shown':'hidden'} (based on dates).` : '';
  configurePeriods(visibleChild);
  const hidden = hiddenKeys();
  const counts={missing:0,zero:0,low:0,late:0,upcoming:0,hidden:0};
  for(const child of [visibleChild]) for(const a of child.assignments){const c=category(a);if(assignmentInPeriod(a,visibleChild)){if(hidden.has(assignmentKey(a))){counts.hidden++;continue}if(!c)continue;counts[c]++;const flags=visibleFlags(a);if(flags.zero&&c!=='zero')counts.zero++;if(flags.low&&c!=='low')counts.low++;if(flags.late&&c!=='late')counts.late++}}
  $('#summary').innerHTML=[['missing','Missing / overdue'],['zero','Zero score'],['low','Low score'],['late','Late in Canvas'],['upcoming','Upcoming'],['hidden','Hidden']].map(([key,label])=>`<button class="metric" type="button" data-filter="${key}" aria-pressed="${activeFilter===key}"><div><span>${label}</span><strong>${counts[key]}</strong></div></button>`).join('');
  document.querySelectorAll('.metric').forEach(button=>button.onclick=()=>{const next=activeFilter===button.dataset.filter?'all':button.dataset.filter;if((activeFilter==='hidden') !== (next==='hidden')){selectedAssignments.clear();activeFilter=next;render()}else{activeFilter=next;applyFilters()}});
  $('#warnings').hidden=!data.warnings.length; $('#warnings').innerHTML=data.warnings.map(escapeHTML).join('<br>');
  $('#kids').innerHTML=[visibleChild].map((child,index)=>{
    const courses = child.courses || [...new Set(child.assignments.map(a => a.course))].map(name=>({name, id:name, teachers:[]}));
    const sections = courses.map((course, courseIndex)=>{
      const assignments=child.assignments.filter(a=>String(a.course_id || a.course)===String(course.id) && assignmentInPeriod(a,child));
      const teacherLinks=(course.teachers||[]).map(t=>{
        const email=String(t.email||'');
        if (/^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/.test(email)) return `<a href="mailto:${encodeURIComponent(email)}?subject=${encodeURIComponent(course.name)}">Email ${escapeHTML(t.name)}</a>`;
        return `<span>${escapeHTML(t.name)}</span>`;
      }).join(' · ');
      const contact=sample ? `${teacherLinks}${teacherLinks?' · ':''}<span>Contact available when connected</span>` : `${teacherLinks}${teacherLinks?' · ':''}<a href="${escapeHTML(canvasOrigin)}/conversations" target="_blank" rel="noopener" aria-label="Contact teacher in Canvas (opens in a new tab)">Contact</a>`;
      const groups=[['missing','Missing or overdue'],['zero','Zero score · review'],['low','Low score · under 85%'],['late','Late in Canvas'],['upcoming','Upcoming'],['hidden','Hidden · no longer needs attention']].map(([key,label])=>{
        const rows=assignments.filter(a=>key==='hidden' ? !category(a) && hidden.has(assignmentKey(a)) : category(a)===key).sort((a,b)=>new Date(a.due||0)-new Date(b.due||0));
        if(!rows.length)return '';
        return `<div class="group status-group status-${key}"><p class="group-title" data-label="${escapeHTML(label)}">${label} · ${rows.length}</p>${rows.map(a=>{
          let url='';try {const u=new URL(a.url);if(u.protocol==='https:'&&u.origin===canvasOrigin)url=u.href}catch{}
          const dueStatus=key==='upcoming'?upcomingStatus(a.due):null;
          const lateSubmitted=!!a.submitted_at || ['submitted','pending_review'].includes(a.state);
          const flags=visibleFlags(a), lateFlag=flags.late;
          const statuses=[];
          if(key==='missing')statuses.push({type:'missing',label:a.missing?'Missing in Canvas':'Past due · no submission recorded'});
          if(flags.zero)statuses.push({type:'zero',label:a.points_possible != null ? `Score: 0 / ${a.points_possible}` : 'Score: 0'});
          if(flags.low)statuses.push({type:'low',label:`Low score: ${a.score} / ${a.points_possible} (under 85%)`});
          if(lateFlag)statuses.push({type:'late',label:lateSubmitted?'Submitted late':'Marked late in Canvas'});
          if(a.grade_matches_current_submission===false && (flags.zero||flags.low))statuses.push({type:'score-stale',label:'Score is from an earlier submission'});
          if(a.stale_since)statuses.push({type:'score-stale',label:savedStatus(a)});
          if(dueStatus)statuses.push({type:'upcoming '+dueStatus.style,label:dueStatus.label});
          const filters=[key,...(flags.zero?['zero']:[]),...(flags.low?['low']:[]),...(lateFlag?['late']:[])].join(' ');
          return `<div class="row status-row row-${key}" data-hidden="${hidden.has(assignmentKey(a))}" data-category="${filters}"><input type="checkbox" class="assignment-select" data-key="${escapeHTML(assignmentKey(a))}" aria-label="Select ${escapeHTML(a.name)}" ${selectedAssignments.has(assignmentKey(a))?'checked':''}><div class="detail"><div class="row-statuses">${statuses.map(status=>`<span class="badge ${status.type}">${escapeHTML(status.label)}</span>`).join('')}</div>${url?`<a href="${escapeHTML(url)}" target="_blank" rel="noopener">${escapeHTML(a.name)}</a>`:`<strong>${escapeHTML(a.name)}</strong>`}<small>${a.due?'Due '+escapeHTML(dateText(a.due)):'No due date'}</small></div></div>`;
        }).join('')}</div>`;
      }).join('');
      return `<section class="course" id="class-${courseIndex}" data-course-key="${escapeHTML(String(course.id))}"><div class="course-head"><strong>${escapeHTML(course.name)}</strong><div class="teacher">${contact}</div></div>${groups}<p class="empty course-empty" hidden>No assignments to show for this class.</p></section>`;
    }).join('');
    return `<article class="kid" data-child="${index}">${sections}</article>`;
  }).join('');
  const courseSections=[...document.querySelectorAll('.course')];
  if(!courseSections.some(c=>c.dataset.courseKey===selectedCourse))selectedCourse='';
  $('#classSelect').innerHTML='<option value="">Choose a class</option>'+courseSections.map(c=>`<option value="${escapeHTML(c.dataset.courseKey)}">${escapeHTML(c.querySelector('.course-head strong').textContent)}</option>`).join('');
  $('#classSelect').value=selectedCourse;
  $('#classNav').hidden=!courseSections.length;
  document.querySelectorAll('.assignment-select').forEach(box=>box.addEventListener('change',()=>{const a=available.get(box.dataset.key);if(box.checked && a)selectedAssignments.set(box.dataset.key,a);else selectedAssignments.delete(box.dataset.key);updateSelection()}));
  applyFilters();
  if (focusedKey) {
    const box = visibleSelectionBoxes().find(box => box.dataset.key === focusedKey);
    const control = focused.matches('a') ? box?.closest('.row').querySelector('a') || box : box;
    (control || $('#searchAssignments')).focus({preventScroll:true});
  } else if (focusedFilter) {
    document.querySelector(`.metric[data-filter="${focusedFilter}"]`)?.focus({preventScroll:true});
  }
}
function applyFilters(){
  const query=$('#searchAssignments').value.trim().toLocaleLowerCase();
  let visible=0, visibleClasses=0;
  document.querySelectorAll('.metric').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.filter===activeFilter)));
  document.querySelectorAll('.course').forEach(course=>{
    const courseName=course.querySelector('.course-head strong').textContent.toLocaleLowerCase();
    let courseVisible=0;
    course.querySelectorAll('.group').forEach(group=>{
      let groupVisible=0;
      group.querySelectorAll('.row').forEach(row=>{
        const isHidden=row.dataset.hidden==='true';
        const matchCategory=activeFilter==='hidden'?isHidden:!isHidden&&(activeFilter==='all'||row.dataset.category.split(' ').includes(activeFilter));
        const matchText=!query||courseName.includes(query)||row.querySelector('.detail').textContent.toLocaleLowerCase().includes(query);
        row.hidden=!(matchCategory&&matchText);
        if(!row.hidden){groupVisible++;courseVisible++;visible++}
      });
      group.hidden=groupVisible===0;
      const title=group.querySelector('.group-title');if(title)title.textContent=`${title.dataset.label} · ${groupVisible}`;
    });
    const requestedBySearch=!!query && courseName.includes(query);
    const requestedByDropdown=course.dataset.courseKey===selectedCourse && (!query || requestedBySearch);
    course.hidden=courseVisible===0 && !requestedBySearch && !requestedByDropdown;
    course.querySelector('.course-empty').hidden=courseVisible>0;
    if(!course.hidden)visibleClasses++;
  });
  const filtering=activeFilter!=='all'||!!query;
  $('#noResults').hidden=visible>0||visibleClasses>0;
  $('#noResults').textContent=filtering?'No assignments match your search or filter. Try another search or choose Show all.':'No assignments to show right now.';
  $('#resultCount').textContent=filtering?`${visible} assignment${visible===1?'':'s'} shown`:'';
  updateSelection();
}
function visibleSelectionBoxes(){
  return [...document.querySelectorAll('.course:not([hidden]) .group:not([hidden]) .row:not([hidden]) .assignment-select')];
}
function printStatus(a){
  const labels=[];const type=category(a);
  if(a.missing)labels.push('Missing in Canvas');
  else if(type==='missing')labels.push('Past due · no submission recorded');
  const flags=visibleFlags(a);
  if(flags.zero)labels.push(a.points_possible != null ? `Score 0 / ${a.points_possible}` : 'Score 0');
  if(flags.low)labels.push(`Low score ${a.score} / ${a.points_possible}`);
  if(flags.late)labels.push((!!a.submitted_at||['submitted','pending_review'].includes(a.state))?'Submitted late':'Marked late in Canvas');
  if(a.grade_matches_current_submission===false && (flags.zero||flags.low))labels.push('Score from an earlier submission');
  if(type==='upcoming')labels.push('Upcoming');
  if(a.stale_since)labels.push(savedStatus(a));
  return labels.join(' · ');
}
function updateSelection(){
  const boxes=visibleSelectionBoxes(), checked=boxes.filter(box=>box.checked).length;
  const selectAll=$('#selectAllShown');selectAll.disabled=!boxes.length;selectAll.checked=boxes.length>0 && checked===boxes.length;selectAll.indeterminate=checked>0 && checked<boxes.length;
  const count=selectedAssignments.size;
  const overHideLimit=hiddenAvailable && count>maxHideKeys;
  $('#selectionCount').textContent=`${count} selected${count!==checked?' · some not shown':''}${overHideLimit?` · Select up to ${maxHideKeys} to hide or unhide at once`:''}`;
  $('#selectionFooter').hidden=count===0;document.body.classList.toggle('has-selection',count>0);$('#printSelected').disabled=count===0;$('#hideSelected').disabled=count===0 || sample || !hiddenAvailable || overHideLimit || !!hideRequest;$('#hideSelected').textContent=activeFilter==='hidden'?'Unhide selected':'Hide selected';$('#hideSelected').classList.toggle('danger',activeFilter!=='hidden');
  const student=data?.children.find(child=>String(child.id ?? child.name)===selectedStudent);
  const grouped=new Map();
  for(const a of selectedAssignments.values()){
    const key=String(a.course_id ?? a.course ?? '');
    if(!grouped.has(key))grouped.set(key,{name:a.course||'Course',items:[]});
    grouped.get(key).items.push(a);
  }
  const classes=[...grouped.values()].sort((a,b)=>a.name.localeCompare(b.name));
  $('#printHandout').innerHTML=`<header class="handout-header"><p class="handout-kicker">SCHOOLWORK CHECKLIST</p><h1>${escapeHTML(student?.name||'Student')}’s to-do list</h1><p>Prepared ${escapeHTML(new Date().toLocaleDateString())} · ${count} assignment${count===1?'':'s'}</p><p>Check the box when you have completed the work.</p></header>${classes.map(c=>`<section class="handout-course"><h2>${escapeHTML(c.name)}</h2>${c.items.sort((a,b)=>a.due&&b.due?new Date(a.due)-new Date(b.due):a.due?-1:b.due?1:0).map(a=>`<div class="handout-item"><span class="handout-checkbox"></span><div><strong>${escapeHTML(a.name)}</strong><p>${a.due?'Due '+escapeHTML(dateText(a.due)):'No due date'}${printStatus(a)?' · '+escapeHTML(printStatus(a)):''}</p></div></div>`).join('')}</section>`).join('')}`;
}
$('#selectAllShown').addEventListener('change',e=>{
  const student=data?.children.find(child=>String(child.id ?? child.name)===selectedStudent);
  const lookup=new Map((student?.assignments||[]).map(a=>[assignmentKey(a),a]));
  for(const box of visibleSelectionBoxes()){box.checked=e.target.checked;const a=lookup.get(box.dataset.key);if(box.checked && a)selectedAssignments.set(box.dataset.key,a);else selectedAssignments.delete(box.dataset.key)}
  updateSelection();
});
$('#printSelected').addEventListener('click',()=>{if(selectedAssignments.size){updateSelection();window.print()}});
async function fetchLocalJSON(path, options={}, controller=new AbortController(), timeoutMs=10000){
  const timeout=setTimeout(()=>controller.abort(),timeoutMs);
  try{
    const response=await fetch(path,{...options,signal:controller.signal});
    const result=await response.json();
    if(!response.ok){
      const error=Error(result?.error || 'Local request failed');
      error.status=response.status;
      throw error;
    }
    return result;
  }finally{
    clearTimeout(timeout);
  }
}
async function loadHidden(isCurrent){
  const version=hiddenVersion;
  try{
    const result=await fetchLocalJSON('/api/hidden');
    if(version!==hiddenVersion || !isCurrent())return;
    if(!result.hidden || typeof result.hidden!=='object' || Array.isArray(result.hidden) ||
       !Object.values(result.hidden).every(Array.isArray) || !Number.isInteger(result.max_keys) || result.max_keys<=0){
      hiddenAvailable=false;
      return;
    }
    hiddenByStudent=result.hidden;parentConfigured=!!result.configured;maxHideKeys=result.max_keys;hiddenAvailable=true;
  }
  catch{if(version===hiddenVersion && isCurrent())hiddenAvailable=false;}
}
$('#hideSelected').onclick=()=>{
  const action=activeFilter==='hidden'?'unhide':'hide', count=selectedAssignments.size;
  pendingHide={student:selectedStudent,keys:[...selectedAssignments.keys()],action};
  $('#hideTitle').textContent=`${action==='hide'?'Hide':'Unhide'} selected assignments?`;
  $('#hideDescription').textContent=`${count} selected assignment${count===1?'':'s'} will be ${action==='hide'?'hidden from the regular dashboard':'unhidden; work still needing attention will return to the regular dashboard'}. Selections may include items outside the current view.`;
  $('#hideConfirm').textContent=action==='hide'?'Confirm hide':'Confirm unhide';$('#hideConfirm').classList.toggle('danger',action==='hide');
  $('#hideError').textContent=parentConfigured?'':'Set a dashboard PIN on the host computer first. See the setup instructions.';
  $('#parentPassword').value='';$('#hideModal').showModal();
};
function closeHide(){hideRequest?.abort();$('#hideModal').close()}
$('#hideModal').addEventListener('close',()=>{$('#parentPassword').value='';pendingHide=null});
$('#hideModal').addEventListener('cancel',()=>hideRequest?.abort());
$('#hideCancel').onclick=closeHide;$('#hideCancelTop').onclick=closeHide;
$('#hideForm').onsubmit=async e=>{
  e.preventDefault();
  if(hideRequest || !pendingHide)return;
  const pin=$('#parentPassword'), button=$('#hideConfirm'), request=pendingHide;
  if([...pin.value].length!==4){
    $('#hideError').textContent='Enter your four-character PIN.';
    pin.focus();
    return;
  }
  const controller=hideRequest=new AbortController();
  const session=accountSession;
  button.disabled=true;$('#hideError').textContent='';
  const body=JSON.stringify({...request,password:pin.value});
  pin.value='';
  try{
    const result=await fetchLocalJSON('/api/hidden',{method:'POST',headers:{'Content-Type':'application/json'},body},controller);
    if(accountSession!==session)return;
    hiddenVersion++;hiddenByStudent=result.hidden;selectedAssignments.clear();
    $('#hideModal').close();
  }catch(error){
    if(accountSession!==session)return;
    const version=++hiddenVersion;
    await loadHidden(()=>version===hiddenVersion);
    if(pendingHide===request && $('#hideModal').open){
      $('#hideError').textContent=controller.signal.aborted?'Schoolweek did not get a reply. Check the Hidden filter before trying again.':error.message;
      pin.focus();
    }
    if(accountSession===session && !$('#hideModal').open && controller.signal.aborted){
      $('#managedNotice').textContent='The request was interrupted. Check the Hidden filter to see whether it went through.';
      $('#managedNotice').hidden=false;
    }
  }finally{
    hideRequest=null;
    button.disabled=false;
    if(data)render();
  }
};

$('#classSelect').addEventListener('change',e=>{selectedCourse=e.target.value;if(selectedCourse)$('#searchAssignments').value='';applyFilters();const course=[...document.querySelectorAll('.course')].find(c=>c.dataset.courseKey===selectedCourse);if(course&&!course.hidden)course.scrollIntoView({block:'start',behavior:'smooth'})});
$('#showOlder').addEventListener('change', e=>{showOlder=e.target.checked;render()});
$('#periodSelect').addEventListener('change', e=>{selectedPeriod=e.target.value;render()});
$('#searchAssignments').addEventListener('input',applyFilters);
document.addEventListener('click',e=>{const options=$('#dashboardOptions');if(options.open && !options.contains(e.target))options.open=false});
document.addEventListener('keydown',e=>{if(e.key==='Escape' && $('#dashboardOptions').open){const detail=$('.period-details');if(detail.open)detail.open=false;else{$('#dashboardOptions').open=false;$('#dashboardOptions summary').focus()}}});
$('#showAll').onclick=()=>{const wasHidden=activeFilter==='hidden';activeFilter='all';selectedCourse='';$('#classSelect').value='';$('#searchAssignments').value='';if(wasHidden){selectedAssignments.clear();render()}else applyFilters()};
async function load(newToken){
  if(manualRefresh)return;
  manualRefresh=true;
  refreshRevision++;
  const controller=new AbortController();
  $('#submit').disabled=true; $('#submit').textContent='Connecting…'; $('#error').textContent='';
  try{
    const options=newToken?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:newToken})}:{method:'POST'};
    await fetchLocalJSON(newToken?'/api/dashboard':'/api/refresh',options,controller,30000);
    if($('#modal').open)$('#modal').close();
  }catch(error){
    if(controller.signal.aborted || error.status===409){
      if($('#modal').open)$('#modal').close();
      $('#managedNotice').textContent='Canvas may still be refreshing. Schoolweek will check for updates.';
      $('#managedNotice').hidden=false;
    }else if(managed){
      if(data){$('#managedNotice').textContent='Refresh failed. '+error.message;$('#managedNotice').hidden=false;}
      else showManagedStatus('error',error.message);
    }else{$('#error').textContent=error.message;if(!$('#modal').open)$('#modal').showModal();}
  }finally{
    manualRefresh=false;refreshRevision++;$('#submit').disabled=false;$('#submit').textContent='Connect account';
    checkConnection();
  }
}
$('#connectOpen').onclick=$('#connectStart').onclick=()=>$('#modal').showModal();$('#close').onclick=()=>$('#modal').close();$('#connectForm').onsubmit=e=>{e.preventDefault();const token=$('#token').value.trim();$('#token').value='';load(token)};$('#refresh').onclick=()=>load();$('#pickerRefresh').onclick=()=>load();function returnToPicker(){$('#dashboardOptions').open=false;selectedAssignments.clear();selectedStudent=null;selectedCourse='';activeFilter='all';$('#searchAssignments').value='';document.body.classList.remove('has-selection');$('#selectionFooter').hidden=true;$('#printHandout').replaceChildren();render();window.scrollTo({top:0})}
$('#switchStudent').onclick=returnToPicker;
$('#brandHome').addEventListener('click',e=>{if(data && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey && e.button===0){e.preventDefault();returnToPicker()}});
$('#demo').onclick=()=>{
  selectedAssignments.clear();selectedStudent=null;selectedCourse='';selectedPeriod='current';showOlder=false;activeFilter='all';$('#searchAssignments').value='';
  const due=days=>new Date(Date.now()+days*86400000).toISOString();
  const course=(name,teacher)=>({id:name,name,teachers:[{name:teacher,email:''}]});
  const item=(name,course,days,extra={})=>({name,course,course_id:course,period_id:'current',due:due(days),state:'unsubmitted',submission_types:['online_upload'],...extra});
  const current={id:'current',title:'Current term',start:due(-30),end:due(30)}, previous={id:'previous',title:'Previous term',start:due(-100),end:due(-31)};
  data={warnings:['Sample data. Canvas links and hiding are unavailable in the demo.'],children:[
    {name:'Sample Student A',courses:[course('Math 7','Sample teacher'),course('Life Science','Sample teacher'),course('English Language Arts','Sample teacher'),course('Social Studies','Sample teacher')],assignments:[
      item('Ratios and proportions practice','Math 7',-4,{missing:true,score:0,points_possible:20}),
      item('Unit 3 corrections','Math 7',-1),
      item('Fractions review quiz','Math 7',0.35),
      item('Ecosystems lab report','Life Science',-3,{state:'submitted',submitted_at:due(-1),late:true}),
      item('Food webs worksheet','Life Science',2),
      item('Cell structure quiz','Life Science',-6,{state:'graded',score:16,points_possible:20}),
      item('Reading response: chapter 5','English Language Arts',-5,{state:'graded',score:0,points_possible:25}),
      item('Reading response: chapter 6','English Language Arts',1.5),
      item('Personal narrative draft','English Language Arts',6),
      item('Map skills: ancient civilizations','Social Studies',-2,{missing:true}),
      item('Geography vocabulary review','Social Studies',5),
      item('Previous term project','Math 7',-40,{missing:true,period_id:'previous'})
    ]},
    {name:'Sample Student B',courses:[course('Mathematics','Sample teacher'),course('Earth Science','Sample teacher'),course('Language Arts','Sample teacher')],assignments:[
      item('Integer operations practice','Mathematics',-2,{missing:true}),
      item('Weather observation journal','Earth Science',-3,{state:'graded',submitted_at:due(-1),late:true,score:7,points_possible:10}),
      item('Rock cycle worksheet','Earth Science',0.5),
      item('Independent reading log','Language Arts',3),
      item('Book review outline','Language Arts',7)
    ]}
  ]};
  for(const child of data.children)for(const c of child.courses)c.periods=[current,previous];
  sample=true;render();
};
function showManagedStatus(status,message){
  $('#welcome').hidden=true;$('#studentPicker').hidden=true;$('#dashboard').hidden=true;$('#managedStatus').hidden=false;
  $('#managedStatusTitle').textContent=status==='settings'?'Could not load hidden assignment settings':status==='loading'?'Connecting to Canvas…':'Could not connect to Canvas';
  $('#managedStatusText').textContent=status==='loading'?'The dashboard is loading assignments. This can take a few minutes.':(message||'Check the token, Canvas access, and network; then retry.');
  $('#managedRetry').hidden=status==='loading';
  $('#connection').textContent=status==='settings'?'●  Settings unavailable':status==='loading'?'●  Connecting':'●  Connection failed';
}
$('#managedRetry').onclick=()=>{
  if(localUnavailable || (data && managed && !hiddenAvailable))return checkConnection();
  showManagedStatus('loading');
  return load();
};
function clearAccountView(session){
  accountSession=session;
  data=null;sample=false;selectedStudent=null;selectedCourse='';selectedPeriod='current';activeFilter='all';showOlder=false;
  selectedAssignments.clear();
  $('#searchAssignments').value='';
  $('#dashboard').hidden=true;$('#studentPicker').hidden=true;
  $('#kids').replaceChildren();$('#studentChoices').replaceChildren();$('#printHandout').replaceChildren();
  if($('#hideModal').open)closeHide();
  hiddenVersion++;hiddenByStudent={};hiddenAvailable=false;
}
async function checkConnection(){
  if(checkingConnection){checkConnectionAgain=true;return;}
  checkingConnection=true;
  clearTimeout(connectionTimer);
  const revision=refreshRevision;
  const isCurrent=()=>revision===refreshRevision;
  let delay=30000;
  try{
    const result=await fetchLocalJSON('/api/dashboard');
    localUnavailable=false;
    if(!isCurrent())return;
    managed=!!result.managed;$('#connectOpen').hidden=managed;
    try{const origin=new URL(result.canvas_origin);if(origin.protocol==='https:'){canvasOrigin=origin.origin;$('#canvasSettings').href=canvasOrigin+'/profile/settings'}}catch{}
    if(result.connected){
      if(accountSession!==result.account_session){
        clearAccountView(result.account_session);
      }
      const before=JSON.stringify(hiddenByStudent), wasAvailable=hiddenAvailable, previousLimit=maxHideKeys;
      if(managed)await loadHidden(isCurrent);
      if(!isCurrent())return;
      const changed=wasAvailable!==hiddenAvailable || maxHideKeys!==previousLimit || before!==JSON.stringify(hiddenByStudent) || !data || sample || data.fetched_at!==result.data.fetched_at || data.view_revision!==result.data.view_revision;
      if(changed){data=result.data;sample=false;render()}
      if(managed && !hiddenAvailable)return;
      const notices=[];
      if(result.status==='loading')notices.push('Refreshing from Canvas; showing the last successful sync.');
      if(result.status==='error')notices.push('The latest refresh failed. Showing the last successful sync. '+result.error);
      if(result.cache_warning)notices.push(result.cache_warning);
      $('#managedNotice').textContent=notices.join(' ');$('#managedNotice').hidden=!notices.length;
    }else{
      if(data && !sample)clearAccountView('');
      if(managed)showManagedStatus(result.status,result.error);
      else if(!sample){$('#managedStatus').hidden=true;$('#welcome').hidden=false;}
    }
    if(result.status==='loading'&&!result.connected)delay=2000;
  }catch{
    localUnavailable=true;
    if(!isCurrent())return;
    if(data && !sample){$('#managedNotice').textContent='Dashboard connection interrupted. Showing the last successful sync.';$('#managedNotice').hidden=false}else showManagedStatus('error','The local dashboard is unavailable. Check whether it is running.');
  }finally{
    checkingConnection=false;
    connectionTimer=setTimeout(checkConnection,checkConnectionAgain?0:delay);
    checkConnectionAgain=false;
  }
}
setInterval(()=>{
  if(data && !$('#dashboard').hidden &&
     renderedTimeSignature!==timeSignature(data.children))render();
},30000);
if(location.protocol==='file:'){$('#connectOpen').hidden=true;$('#demo').click()}else checkConnection();
