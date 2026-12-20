import {menuOrder,esc,categoryParts,categoryColor,sessionName} from './format.js';

export function monthKey(date){return date.slice(0,7)}
export function shiftMonth(month,offset){const [y,m]=month.split('-').map(Number);return new Date(Date.UTC(y,m-1+offset,1)).toISOString().slice(0,7)}
export function monthDates(month){const [y,m]=month.split('-').map(Number),n=new Date(Date.UTC(y,m,0)).getUTCDate();return Array.from({length:n},(_,i)=>`${month}-${String(i+1).padStart(2,'0')}`)}

export function createPlanning(root,{request,onOpen}){
 let state,runs=[],names={},mounted=false,scroll=0,initial=true,busy=false,deletePending=false,editing=null,original='',monthStart,months=[];
 const actualDays=new Map(),plannedDays=new Map();
 const info=new Map();
 const cells=new Map(),weekday=new Intl.DateTimeFormat('en-GB',{weekday:'short',timeZone:'UTC'}),monthLabel=new Intl.DateTimeFormat('en-GB',{month:'long',year:'numeric',timeZone:'UTC'});
 const q=s=>root.querySelector(s);
 function updateClearButton(){
  q('[data-clear-plans]').disabled=!state.sessions.some(s=>s.date<=state.today);
  q('[data-clear-all]').disabled=!state.sessions.length;
 }
 function categories(){
  const selected=q('[name=category]').value,sub=q('[name=subcategory]');
  const values=state.categories.filter(c=>c.startsWith(selected+'/'));
  sub.innerHTML=menuOrder(values,c=>categoryParts(c).at(-1)).map(c=>`<option value="${esc(c)}">${esc(categoryParts(c).at(-1))}</option>`).join('');
  if(values.length)sub.value=values[0];
  q('.plan-subcategory').hidden=!values.length;
 }
 function current(){return {id:editing.id,date:q('[name=date]').value,category:q('[name=subcategory]').value||q('[name=category]').value,title:q('[name=title]').value.trim()}}
 function close(){if(busy)return;if(JSON.stringify(current())!==original){q('.plan-discard').hidden=false;return}q('dialog').close()}
 function open(day,row=null){
  if(day<state.today)return;
  editing=row?{...row}:{id:crypto.randomUUID(),date:day,category:state.categories[0],title:''};
  deletePending=false;q('[data-delete]').textContent='Delete';q('.plan-discard').hidden=true;
  const form=q('form');form.reset();q('[name=date]').min=state.today;q('[name=date]').max=state.last_date;
  q('[name=date]').value=editing.date;
  q('[name=category]').innerHTML=menuOrder(new Set(state.categories.map(c=>c.split('/')[0])),c=>categoryParts(c)[0]).map(c=>`<option value="${esc(c)}">${esc(categoryParts(c)[0])}</option>`).join('');
  q('[name=category]').value=editing.category.split('/')[0];categories();
  if(editing.category.includes('/'))q('[name=subcategory]').value=editing.category;
  q('[name=title]').value=editing.title;q('[data-delete]').hidden=!row;
  q('.plan-form-error').textContent='';original=JSON.stringify(current());
  q('dialog').showModal();q('[name=title]').focus();
 }
 function dayContents(day){
  const actual=actualDays.get(day)??[],planned=plannedDays.get(day)??[];
  const card=(s,planned)=>{
   const key=(planned?'p:':'a:')+(planned?s.id:s.session_id),readonly=planned&&day<state.today;
   info.set(key,{...s,planned,date:day});
   return `<${readonly?'div':'button'} ${readonly?'tabindex="0"':`type="button" data-${planned?'planned':'actual'}="${esc(planned?s.id:s.session_id)}"`} data-info="${esc(key)}" aria-label="${esc(planned?s.title:sessionName(s,names))}" class="plan-session${planned?' is-planned':''}" style="--row-color:${categoryColor(s.category)}"><span class="mix-band" aria-hidden="true"></span><span class="plan-session-title">${esc(categoryParts(s.category)[0])}</span></${readonly?'div':'button'}>`;
  };
  return `${day>=state.today?`<button type="button" class="plan-add" data-add="${day}" aria-label="Add session on ${day}"></button>`:''}<time datetime="${day}"><strong>${Number(day.slice(-2))}</strong><span>${weekday.format(new Date(day))}</span></time><div class="plan-sessions">${actual.map(s=>card(s,false)).join('')}${planned.map(s=>card(s,true)).join('')}</div>`;
 }
 function refreshDays(only=null){
  plannedDays.clear();for(const s of state.sessions){if(!plannedDays.has(s.date))plannedDays.set(s.date,[]);plannedDays.get(s.date).push(s)}
  for(const [day,cell] of cells)if(!only||only.has(day))cell.innerHTML=dayContents(day);
  updateClearButton();
 }
 function position(){const viewport=q('.planning-scroll'),step=q('.planning-grid').scrollWidth/months.length;viewport.scrollLeft=scroll||0;if(initial){const current=months.indexOf(monthKey(state.today));viewport.scrollLeft=Math.max(0,current-(matchMedia('(max-width:700px)').matches?0:3))*step;initial=false} }
 function render(){
  const dates=[state.today,...runs.filter(s=>s.status==='ok').map(s=>s.date),...state.sessions.map(s=>s.date)].filter(Boolean).sort();
  monthStart=monthKey(dates[0]);const end=monthKey(state.last_date);months=[];
  for(let m=monthStart;m<=end;m=shiftMonth(m,1))months.push(m);
  const grid=q('.planning-grid');grid.style.setProperty('--months',months.length);cells.clear();
  grid.innerHTML=months.map(month=>`<h2 class="planning-month">${monthLabel.format(new Date(month+'-01'))}</h2>${Array.from({length:31},(_,i)=>{const day=monthDates(month)[i];return day?`<div class="planning-day${day===state.today?' is-today':''}${day<state.today?' is-past':''}" data-date="${day}" role="group" aria-label="${day}"></div>`:'<div class="planning-padding" aria-hidden="true"></div>'}).join('')}`).join('');
  grid.querySelectorAll('[data-date]').forEach(cell=>cells.set(cell.dataset.date,cell));refreshDays();position();
 }
 async function persist(action){
  if(busy)return;
  if(action==='save'&&!q('form').reportValidity())return;
  if(action==='delete'&&!deletePending){deletePending=true;q('[data-delete]').textContent='Confirm delete';return;}
  busy=true;q('form').setAttribute('aria-busy','true');q('dialog').querySelectorAll('button,input,select').forEach(el=>el.disabled=true);q('.plan-form-error').textContent=action==='delete'?'Deleting…':'Saving…';
  try{
   const row=action==='delete'?editing:current();
   state=await request('/api/planning',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,session:row,revision:state.revision})});
   refreshDays(new Set([editing.date,row.date]));q('dialog').close();
  }catch(error){q('.plan-form-error').textContent=error.message}
  finally{busy=false;q('form').setAttribute('aria-busy','false');q('dialog').querySelectorAll('button,input,select').forEach(el=>el.disabled=false)}
 }
 function mountClearPlans(){
  const button=document.createElement('button');
  button.type='button';
  button.dataset.clearPlans='';
  button.textContent='Clear through today';
  button.disabled=true;
  const toolbar=document.createElement('div');
  toolbar.className='planning-toolbar';
  const allButton=document.createElement('button');
  allButton.type='button';
  allButton.dataset.clearAll='';
  allButton.textContent='Clear all';
  allButton.disabled=true;
  toolbar.append(button,allButton);
  root.prepend(toolbar);

  const confirmation=document.createElement('dialog');
  confirmation.className='planning-dialog';
  confirmation.setAttribute('aria-labelledby','clear-plans-title');
  confirmation.innerHTML=`<h2 id="clear-plans-title">Clear through today?</h2>
   <p data-clear-summary></p>
   <p data-clear-error role="alert"></p>
   <div class="plan-form-actions">
    <button type="button" data-clear-cancel autofocus>Cancel</button>
    <button type="button" data-clear-confirm>Delete planned sessions</button>
   </div>`;
  root.append(confirmation);
  const summary=confirmation.querySelector('[data-clear-summary]');
  const error=confirmation.querySelector('[data-clear-error]');
  const cancel=confirmation.querySelector('[data-clear-cancel]');
  const confirm=confirmation.querySelector('[data-clear-confirm]');
  let action, cutoff, revision, count;
  function openClear(all){
   action=all?'delete_all':'delete_through_today';
   cutoff=state.today;
   revision=state.revision;
   count=all?state.sessions.length:state.sessions.filter(session=>session.date<=cutoff).length;
   if(!count)return;
   confirmation.querySelector('h2').textContent=all?'Clear all planned sessions?':'Clear through today?';
   summary.textContent=all?`Delete all ${count} planned ${count===1?'session':'sessions'}?`:`Delete ${count} planned ${count===1?'session':'sessions'} dated ${cutoff} or earlier?`;
   confirm.textContent=all?'Clear all':'Delete planned sessions';
   error.textContent='';
   confirmation.showModal();
  }
  button.onclick=()=>openClear(false);
  allButton.onclick=()=>openClear(true);
  cancel.onclick=()=>confirmation.close();
  confirmation.oncancel=event=>{if(busy)event.preventDefault()};
  confirm.onclick=async()=>{
   if(busy)return;
   busy=cancel.disabled=confirm.disabled=true;
   error.textContent='';
   try{
    state=await request('/api/planning',{method:'POST',headers:{'Content-Type':'application/json'},
     body:JSON.stringify({action,revision,...(action==='delete_through_today'?{through_date:cutoff}:{})})});
    render();
    confirmation.close();
    q('.planning-status').textContent=`Deleted ${count} planned ${count===1?'session':'sessions'}.`;
   }catch(failure){error.textContent=failure.message}
   finally{busy=cancel.disabled=confirm.disabled=false}
  };
 }
 function mount(){
  root.innerHTML=`<div class="planning-scroll" tabindex="0" aria-label="Monthly training calendar"><div class="planning-grid"></div></div><span class="planning-status" role="status"></span><div class="planning-tooltip" role="tooltip" hidden></div><dialog class="planning-dialog" aria-labelledby="planned-title"><form><h2 id="planned-title">Planned session</h2><label>Date<input type="date" name="date" required></label><label>Category<select name="category" required></select></label><label class="plan-subcategory">Subcategory<select name="subcategory"></select></label><label>Title<input name="title" maxlength="240" required autocomplete="off"></label><p class="plan-form-error" role="status"></p><div class="plan-discard" hidden><p>Discard unsaved changes?</p><button type="button" data-discard>Discard changes</button> <button type="button" data-keep>Keep editing</button></div><div class="plan-form-actions"><button type="button" data-delete>Delete</button><button type="button" data-cancel>Cancel</button><button type="submit">Save</button></div></form></dialog>`;
  q('[name=category]').onchange=categories;q('[data-cancel]').onclick=close;
  q('[data-discard]').onclick=()=>{if(!busy)q('dialog').close()};q('[data-keep]').onclick=()=>q('.plan-discard').hidden=true;
  q('dialog').oncancel=event=>{event.preventDefault();close()};
  q('form').onsubmit=event=>{event.preventDefault();persist('save')};q('[data-delete]').onclick=()=>persist('delete');
  mountClearPlans();
  const tip=q('.planning-tooltip');
  function hideTip(){tip.hidden=true}
  function showTip(event){
   const target=event.target.closest('[data-info]');if(!target){hideTip();return}
   const s=info.get(target.dataset.info);if(!s)return;
   tip.innerHTML=`<strong>${esc(s.date)}${s.planned?' - Planned':''}</strong><div>${esc(categoryParts(s.category).join(' - '))}</div><div>${esc(s.planned?s.title:sessionName(s,names))}</div>${s.recovery_label?`<div>${esc(s.recovery_label)}</div>`:''}`;
   tip.hidden=false;
   const box=target.getBoundingClientRect(),x=event.clientX??box.left,y=event.clientY??box.bottom;
   tip.style.left=Math.max(8,Math.min(innerWidth-tip.offsetWidth-8,x+12))+'px';
   tip.style.top=Math.max(8,Math.min(innerHeight-tip.offsetHeight-8,y+12))+'px';
  }
  q('.planning-grid').onpointerover=showTip;q('.planning-grid').onpointermove=showTip;
  q('.planning-grid').onpointerleave=hideTip;q('.planning-grid').addEventListener('focusin',showTip);q('.planning-grid').addEventListener('focusout',hideTip);
  q('.planning-scroll').onscroll=()=>{scroll=q('.planning-scroll').scrollLeft;hideTip()};
  document.addEventListener('pointerdown',hideTip,true);document.addEventListener('keydown',event=>{if(event.key==='Escape')hideTip()},true);
  window.addEventListener('scroll',hideTip,{passive:true});
  root.onclick=event=>{
   const actual=event.target.closest('[data-actual]'),planned=event.target.closest('[data-planned]'),add=event.target.closest('[data-add]');
   if(actual)onOpen(actual.dataset.actual);
   else if(planned){const row=state.sessions.find(s=>s.id===planned.dataset.planned);if(row)open(row.date,row)}
   else if(add)open(add.dataset.add);
  };
  window.addEventListener('beforeunload',event=>{if(q('dialog').open&&(busy||JSON.stringify(current())!==original)){event.preventDefault();event.returnValue=''}});
  mounted=true;
 }
 return {async show(sessions,eventNames){
  if(!mounted)mount();runs=sessions;names=eventNames;actualDays.clear();
  for(const s of runs){if(s.status!=='ok')continue;if(!actualDays.has(s.date))actualDays.set(s.date,[]);actualDays.get(s.date).push(s)}
  q('.planning-status').textContent='Loading…';
  try{state=await request('/api/planning');render();q('.planning-status').textContent=''}catch(error){q('.planning-status').textContent=error.message}
 }};
}
