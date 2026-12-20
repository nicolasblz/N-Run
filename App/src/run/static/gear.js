import {menuOrder,esc,category,categoryParts,categoryColor,sessionName,km,number,elapsedTime} from './format.js';

export function assignmentChanges(original,selected,shoe){
 const changes={};
 for(const id of new Set([...original,...selected]))if(original.has(id)!==selected.has(id))changes[id]=selected.has(id)?shoe:null;
 return changes;
}

export function createGear(root,{request}){
 let state,runs=[],names={},busy=false;
 const label=s=>`${s.brand} ${s.model}`;
 const q=s=>root.querySelector(s);
 const post=async body=>{
  const result=await request('/api/gear',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...body,revision:state.revision})});
  state=result;return result;
 };
 async function commit(body,dialog){
  if(busy)return;busy=true;
  dialog.querySelectorAll('button').forEach(b=>b.disabled=true);
  try{await post(body);dialog.close();render()}
  catch(e){dialog.querySelector('[role=alert]').textContent=e.message}
  finally{busy=false;dialog.querySelectorAll('button').forEach(b=>b.disabled=false)}
 }
 function render(){
  root.innerHTML=`<div class="gear-toolbar"><div class="gear-actions"><button data-references>Reference shoes</button><button data-add>Add shoes</button></div></div><p data-gear-error role="alert"></p><div class="gear-grid">${state.shoes.length?state.shoes.map(s=>{
   const limit=s.limit_km??1000;
   const initial=Math.min(s.initial_km,limit);
   const logged=Math.min(s.logged_km,limit-initial);
   return `<article class="gear-card" data-shoe="${esc(s.id)}">
   <div class="gear-heading"><div><h2>${esc(label(s))}</h2>${s.first_run_date?`<small>First run <time datetime="${esc(s.first_run_date)}">${esc(s.first_run_date)}</time></small>`:''}</div><strong>${number(s.initial_km+s.logged_km)} km</strong></div>
   <div class="gear-meter" role="img" aria-label="${esc(number(s.initial_km)+' km initial, '+number(s.logged_km)+' km logged, limit '+number(limit)+' km')}"><span class="gear-initial" style="width:${100*initial/limit}%"></span><span class="gear-logged" style="width:${100*logged/limit}%"></span></div>
   <div class="gear-limit">${number(limit)} km</div>
   <div class="gear-breakdown"><span><i class="gear-initial"></i>Initial ${number(s.initial_km)} km</span><span><i class="gear-logged"></i>Logged ${number(s.logged_km)} km</span></div>
   <div class="gear-actions"><button data-manage>Manage activities</button><button data-edit>Edit</button></div></article>`}).join(''):'<p>No shoes yet.</p>'}</div>
   <dialog class="planning-dialog gear-dialog"><div data-dialog-content></div></dialog>`;
  q('[data-add]').onclick=()=>edit();
  q('[data-references]').onclick=references;
  root.querySelectorAll('[data-shoe]').forEach(el=>{
   const s=state.shoes.find(s=>s.id===el.dataset.shoe);
   el.querySelector('[data-edit]').onclick=()=>edit(s);el.querySelector('[data-manage]').onclick=()=>manage(s);
  });
 }
 function dialog(content,wide=false){
  const d=q('dialog');d.querySelector('[data-dialog-content]').innerHTML=content+'<p role="alert"></p>';
  d.classList.toggle('gear-wide',wide);
  d.oncancel=e=>{if(busy)e.preventDefault()};d.showModal();return d;
 }
 function references(){
  const shoes=state.shoes;
  const d=dialog(`<h2>Reference shoes</h2><form>${state.categories.map(c=>`<label>${esc(categoryParts(c).join(' - '))}<select data-subtype="${esc(c)}">${shoeOptions(shoes,state.references[c])}</select></label>`).join('')}<div class="gear-actions"><button type="submit">Save</button><button type="button" data-cancel>Cancel</button></div></form>`);
  d.querySelector('[data-cancel]').onclick=()=>d.close();
  d.querySelector('form').onsubmit=e=>{e.preventDefault();const references={};d.querySelectorAll('[data-subtype]').forEach(input=>{if(input.value)references[input.dataset.subtype]=input.value});commit({action:'references',references},d)};
 }
 function edit(existing){
  const s=existing||{id:crypto.randomUUID(),brand:'',model:'',initial_km:0,limit_km:1000};
  const d=dialog(`<h2>${existing?'Edit shoes':'Add shoes'}</h2><form><label>Brand<input name="brand" required maxlength="120" value="${esc(s.brand)}"></label><label>Model<input name="model" required maxlength="120" value="${esc(s.model)}"></label><label>Initial mileage (km)<input name="initial_km" type="number" min="0" step="any" required value="${s.initial_km}"></label><label>Mileage limit (km)<input name="limit_km" type="number" min="0.01" step="any" required value="${s.limit_km??1000}"></label><div class="gear-actions"><button type="submit">Save</button><button type="button" data-cancel>Cancel</button>${existing?'<button type="button" data-delete>Delete</button>':''}</div></form>`);
  d.querySelector('[data-cancel]').onclick=()=>d.close();
  d.querySelector('form').onsubmit=e=>{e.preventDefault();const f=e.target;commit({action:'save',shoe:{id:s.id,brand:f.elements.brand.value,model:f.elements.model.value,initial_km:Number(f.elements.initial_km.value),limit_km:Number(f.elements.limit_km.value)}},d)};
  const del=d.querySelector('[data-delete]');if(del)del.onclick=()=>{
   if(del.dataset.confirm==='yes')commit({action:'delete',id:s.id,confirmed:true},d);
   else{del.dataset.confirm='yes';del.textContent='Confirm delete';d.querySelector('[role=alert]').textContent='Remove these shoes and their assignments? Activities will be kept.'}
  };
 }
 function manage(s){
  const custom = aid => Boolean(state.lap_assignments?.[aid]);
  const original=new Set(Object.entries(state.assignments).filter(([id,shoe])=>shoe===s.id&&!custom(id)).map(([id])=>id)),selected=new Set(original);
  const cats=menuOrder(new Set(runs.map(r=>r.category?.split('/')[0]||'other')),c=>categoryParts(c)[0]);
  const d=dialog(`<h2>${esc(label(s))}</h2>
   <div class="gear-manage-body">
    <div class="gear-filters">
     <input data-search aria-label="Search activities" placeholder="Search activities">
     <label>From<input data-from type="date"></label>
     <label>To<input data-to type="date"></label>
     <select data-category aria-label="Category"><option value="">All categories</option>${cats.map(c=>`<option value="${esc(c)}">${esc(categoryParts(c)[0])}</option>`).join('')}</select>
     <label class="gear-check"><input data-unassigned type="checkbox"> Without shoes</label>
    </div>
    <div class="gear-selection"><button data-select>Select filtered</button><button data-clear>Deselect filtered</button><span data-count role="status"></span></div>
    <div class="table-wrap gear-activities"></div>
   </div>
   <div class="gear-actions gear-manage-footer"><button data-save>Save</button><button data-cancel>Cancel</button></div>`,true);
  let visible=[];
  const updateCount=()=>{
   const replacements=[...selected].filter(custom).length;
   d.querySelector('[data-count]').textContent=`${visible.length} filtered - ${selected.size} selected${replacements?` - ${replacements} custom to replace`:''}`;
  };
  const draw=()=>{
   const text=d.querySelector('[data-search]').value.toLowerCase(),from=d.querySelector('[data-from]').value,to=d.querySelector('[data-to]').value,cat=d.querySelector('[data-category]').value,none=d.querySelector('[data-unassigned]').checked;
   visible=runs.filter(r=>{
    const aid=state.activity_ids[r.session_id];
    return aid&&(!text||(sessionName(r,names)+' '+r.date).toLowerCase().includes(text))&&(!from||r.date>=from)&&(!to||r.date<=to)&&(!cat||r.category===cat||r.category?.startsWith(cat+'/'))&&(!none||(!state.assignments[aid]&&!custom(aid)));
   });
   updateCount();
   d.querySelector('.gear-activities').innerHTML=visible.length?`<table><thead><tr><th></th><th>Date</th><th>Run</th><th>Category</th><th>Distance</th><th>Shoes</th></tr></thead><tbody>${visible.map(r=>{
    const aid=state.activity_ids[r.session_id],assigned=state.shoes.find(s=>s.id===state.assignments[aid]);
    const checkbox = `<input type="checkbox" data-activity="${esc(aid)}" aria-label="Select ${esc(r.date+' '+sessionName(r,names))}" ${selected.has(aid)?'checked':''}>`;
    return `<tr><td>${checkbox}</td><td>${esc(r.date)}</td><td>${esc(sessionName(r,names))}</td><td><span class="gear-category" style="--row-color:${categoryColor(r.category)}">${category(r.category,{dot:false})}</span></td><td>${km(r.distance_m)}</td><td>${custom(aid)?'Custom':assigned?esc(label(assigned)):'None'}</td></tr>`;
   }).join('')}</tbody></table>`:'<p>No matching activities.</p>';
   d.querySelectorAll('[data-activity]').forEach(input=>input.onchange=()=>{input.checked?selected.add(input.dataset.activity):selected.delete(input.dataset.activity);updateCount()});
  };
  d.querySelectorAll('.gear-filters input,.gear-filters select').forEach(input=>input.oninput=draw);
  d.querySelector('[data-select]').onclick=()=>{visible.forEach(r=>selected.add(state.activity_ids[r.session_id]));draw()};
  d.querySelector('[data-clear]').onclick=()=>{visible.forEach(r=>selected.delete(state.activity_ids[r.session_id]));draw()};
  d.querySelector('[data-cancel]').onclick=()=>d.close();
  d.querySelector('[data-save]').onclick=()=>commit({action:'assign',changes:assignmentChanges(original,selected,s.id)},d);
  draw();
 }
 async function show(sessions,eventNames){
  runs=sessions.filter(s=>s.status==='ok').slice().sort((a,b)=>b.date.localeCompare(a.date));names=eventNames;
  root.innerHTML='<p role="status">Loading…</p>';
  try{state=await request('/api/gear');render()}catch(e){root.innerHTML=`<p role="alert">${esc(e.message)}</p><button data-retry>Retry</button>`;q('[data-retry]').onclick=()=>show(sessions,eventNames)}
 }
 function shoeOptions(shoes, selected){
  return [`<option value="">None</option>`, ...menuOrder(shoes,label).map(s=>
   `<option value="${esc(s.id)}"${s.id===selected?' selected':''}>${esc(label(s))}</option>`
  )].join('');
 }
 function editLapShoes(dialog, snapshot, aid, laps, onSave){
  const overrides = snapshot.lap_assignments?.[aid] ?? {};
  dialog.innerHTML = `<h2>Shoes by lap</h2>
   <form>
    <label>Default shoes <select name="default_shoe">${shoeOptions(snapshot.shoes,snapshot.assignments[aid])}</select></label>
    <div class="table-wrap lap-shoe-list"><table>
     <thead><tr><th>Lap</th><th>Time</th><th>Distance</th><th>Shoes</th></tr></thead>
     <tbody>${laps.map(lap=>{
      const saved=overrides[lap.lap_number];
      return `<tr><th scope="row">${lap.lap_number}</th><td>${elapsedTime(lap.duration_s)}</td><td>${km(lap.distance_m)}</td>
       <td><select data-lap="${lap.lap_number}" aria-label="Shoes for lap ${lap.lap_number}">
        <option value="default">Use default</option>${shoeOptions(snapshot.shoes,saved?.shoe_id)}
       </select></td></tr>`;
     }).join('')}</tbody>
    </table></div>
    <div class="gear-actions"><button type="submit">Save</button><button type="button" data-cancel>Cancel</button></div>
    <p role="alert"></p>
   </form>`;
  for (const select of dialog.querySelectorAll('[data-lap]')) {
   const saved=overrides[select.dataset.lap];
   select.value=saved ? saved.shoe_id??'' : 'default';
  }
  const form = dialog.querySelector('form');
  const submit = form.querySelector('[type=submit]');
  const cancel = form.querySelector('[data-cancel]');
  cancel.onclick = () => dialog.close();
  dialog.oncancel = event => {if (submit.disabled) event.preventDefault()};
  form.onsubmit = async event => {
   event.preventDefault();
   const choices = Object.fromEntries([...form.querySelectorAll('[data-lap]')]
    .filter(select=>select.value!=='default').map(select=>[select.dataset.lap,select.value||null]));
   submit.disabled = cancel.disabled = true;
   try {
    await request('/api/gear',{method:'POST',headers:{'Content-Type':'application/json'},
     body:JSON.stringify({action:'assign_laps',revision:snapshot.revision,activity_id:aid,
      default_shoe_id:form.elements.default_shoe.value||null,laps:choices})});
    dialog.close();
    await onSave();
   } catch(error) {
    form.querySelector('[role=alert]').textContent = error.message;
   } finally {
    submit.disabled = cancel.disabled = false;
   }
  };
  dialog.showModal();
 }
 async function attach(host,sid,recordedLaps=[]){
  const reload=()=>attach(host,sid,recordedLaps);
  try{
   const snapshot=await request('/api/gear');if(!host.isConnected)return;state=snapshot;
   const aid=state.activity_ids[sid];if(!aid)return;
   const current=state.assignments[aid];
   const custom=Boolean(snapshot.lap_assignments?.[aid]);
   const laps=recordedLaps.filter(lap=>lap.recorded_distance&&lap.distance_m>0);
   host.innerHTML=`${custom?'<span>Shoes <strong>Custom</strong></span>':`<label>Shoes <select aria-label="Shoes">${shoeOptions(snapshot.shoes,current)}</select></label>`}
    ${laps.length&&snapshot.shoes.length?'<button type="button" data-lap-shoes>Shoes by lap</button><dialog class="planning-dialog gear-dialog lap-shoe-dialog"></dialog>':''}
    <span role="status"></span><button data-retry hidden>Reload</button>`;
   const lapButton=host.querySelector('[data-lap-shoes]');
   if(lapButton)lapButton.onclick=()=>editLapShoes(host.querySelector('dialog'),snapshot,aid,laps,reload);
   const select=host.querySelector('select');
   if(select)select.onchange=async()=>{select.disabled=true;if(lapButton)lapButton.disabled=true;host.querySelector('[role=status]').textContent='Saving…';try{
    await request('/api/gear',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'assign',revision:snapshot.revision,changes:{[aid]:select.value||null}})});
    await reload();
   }catch(e){host.querySelector('[role=status]').textContent=e.message;host.querySelector('[data-retry]').hidden=false}finally{select.disabled=false;if(lapButton)lapButton.disabled=false}};
   host.querySelector('[data-retry]').onclick=reload;
  }catch(e){if(host.isConnected){host.innerHTML=`<span role="alert">${esc(e.message)}</span><button>Reload shoes</button>`;host.querySelector('button').onclick=reload}}
 }
 return {show,attach};
}
