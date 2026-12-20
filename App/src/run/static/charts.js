import {rangeStart,periods} from './ui_state.js';
import {menuOrder,esc,number,pace,categoryColor,elapsedTime} from './format.js';
const observers=new WeakMap();
const dismissers=new WeakMap();
export const colors=['#2b6d4f','#729e38','#bd7534','#478ea0','#9952d5','#c45469','#333c54'];
function extent(values){
 let min=Infinity,max=-Infinity;
 for(const value of values){min=Math.min(min,value);max=Math.max(max,value)}
 return [min,max];
}
export function bounds(values,zero=false,step=0){
 const [min,max]=extent(values),pad=Math.max((max-min)*.08,Math.max(Math.abs(min),Math.abs(max))*.01)||1;
 const low=zero?0:Math.max(0,min-pad),high=max+pad;
 return step?[Math.floor(low/step)*step,Math.ceil(high/step)*step]:[low,high];
}
function gridTicks(min,max,step,pixels,labelGap){
 const first=Math.round(min/step),last=Math.round(max/step);
 const stride=Math.max(1,Math.ceil((last-first)*labelGap/pixels));
 return Array.from({length:last-first+1},(_,i)=>{
  const index=first+i;
  return {value:index*step,labeled:index%stride===0};
 });
}
export function scaleY(v,min,max,paceAxis=false,height=210){const fraction=(v-min)/(max-min);return 20+(paceAxis?fraction:1-fraction)*height}
export function monthYear(x){const date=new Date(x);return `${String(date.getUTCMonth()+1).padStart(2,'0')}/${date.getUTCFullYear()}`}
export function endLabelLayout(items,min=20,max=230,gap=18){
 const result=items.map(item=>({...item,y:Math.max(min,Math.min(max,item.y))})).sort((a,b)=>a.y-b.y);
 for(let i=1;i<result.length;i++)result[i].y=Math.max(result[i].y,result[i-1].y+gap);
 if(result.length)result.at(-1).y=Math.min(max,result.at(-1).y);
 for(let i=result.length-2;i>=0;i--)result[i].y=Math.min(result[i].y,result[i+1].y-gap);
 return result;
}
export function inspectRows(series,x){
 const points=series.flatMap(s=>s.values);
 const selected=points.reduce((a,b)=>Math.abs(b.x-x)<Math.abs(a.x-x)?b:a).x;
 return {x:selected,rows:series.map(s=>{
  const valid=s.tooltipMode==='nearest'?s.values.filter(p=>p.y!=null):[];
  const p=valid.length?valid.reduce((a,b)=>Math.abs(b.x-x)<Math.abs(a.x-x)?b:a):s.values.find(p=>p.x===selected);
  return {s,p:p??{x:selected,y:null}};
 })};
}
export function seriesExtrema(series){const values=series.values.map(p=>p.y).filter(Number.isFinite);if(!values.length)return null;const [min,max]=extent(values);return {min,max}}
export function verticalOrder(a,b,paceAxis=false){if(!Number.isFinite(a))return Number.isFinite(b)?1:0;if(!Number.isFinite(b))return -1;return paceAxis?a-b:b-a}
export function nearestPoint(points,x,y,X,Y,radius=18){let best=null,distance=radius*radius;for(const p of points){if(!Number.isFinite(p.y))continue;const d=(X(p.x)-x)**2+(Y(p.y)-y)**2;if(d<=distance){best=p;distance=d}}return best}
export const heatLevels=[{min:20,opacity:.07},{min:25,opacity:.18},{min:30,opacity:.35}];
export function heatOpacity(value){return Number.isFinite(value)?heatLevels.findLast(level=>value>=level.min)?.opacity??0:0}
export function heatBands(temperatures,x0,x1){return temperatures.flatMap(d=>{const x=Date.parse(d.date),opacity=heatOpacity(d.temperature_c),left=Math.max(x0,x-43200000),right=Math.min(x1,x+43200000);return opacity&&right>left?[{...d,left,right,opacity}]:[]})}
export function weatherLabel(weather){
 const values=[];
 if(Number.isFinite(weather?.temperature_c)){
  const temperature=Math.round(weather.temperature_c*10)/10;
  values.push(number(temperature,Number.isInteger(temperature)?0:1)+' °C');
 }
 if(Number.isFinite(weather?.relative_humidity_pct))values.push(number(weather.relative_humidity_pct)+'% RH');
 return values.join(' - ');
}
export function gapPath(values,X,Y,start=-Infinity,end=Infinity){
 let previous=null,gap=false,path='';
 for(const point of values){
  if(!Number.isFinite(point.x)||!Number.isFinite(point.y)){gap=true;continue}
  if(previous&&gap&&point.x>previous.x){
   const left=Math.max(start,previous.x),right=Math.min(end,point.x);
   const value=x=>previous.y+(point.y-previous.y)*(x-previous.x)/(point.x-previous.x);
   if(right>left)path+=`M${X(left)},${Y(value(left))} L${X(right)},${Y(value(right))} `;
  }
  previous=point;gap=false;
 }
 return path;
}
export function linePath(values,X,Y,smooth=false){
 let path='',segment=[];
 function flush(){
  if(!segment.length)return;
  path+=`M${segment[0].x},${segment[0].y} `;
  const widths=segment.slice(1).map((p,i)=>p.x-segment[i].x);
  if(!smooth||segment.length<3||!(widths.every(w=>w>0)||widths.every(w=>w<0))){
   path+=segment.slice(1).map(p=>`L${p.x},${p.y} `).join('');segment=[];return;
  }
  const deltas=widths.map((w,i)=>(segment[i+1].y-segment[i].y)/w);
  const slopes=segment.map((_,i)=>i===0?deltas[0]:i===segment.length-1?deltas.at(-1):deltas[i-1]*deltas[i]<=0?0:(deltas[i-1]+deltas[i])/2);
  deltas.forEach((slope,i)=>{
   if(slope===0){slopes[i]=slopes[i+1]=0;return}
   const magnitude=Math.hypot(slopes[i]/slope,slopes[i+1]/slope);
   if(magnitude>3){const factor=3/magnitude;slopes[i]*=factor;slopes[i+1]*=factor}
  });
  for(let i=0;i<segment.length-1;i++){
   const a=segment[i],b=segment[i+1],step=widths[i]/3;
   path+=`C${a.x+step},${a.y+slopes[i]*step} ${b.x-step},${b.y-slopes[i+1]*step} ${b.x},${b.y} `;
  }
  segment=[];
 }
 for(const point of values){
  if(point.y==null||!Number.isFinite(point.x)||!Number.isFinite(point.y)){flush();continue}
  segment.push({x:X(point.x),y:Y(point.y)});
 }
 flush();return path;
}

export function plot(el,series,{temperatures=null,paceAxis=false,unit='',elapsed=false,scatter=false,onSelect=null,zero=false,xUnit='',xPace=false,endLabels=false,selectSeries=false,selectLabel='Curve',timeRange=false,region=null,showLegend=true,reverseX=false,yDuration=false,xLabel='',yLabel='',xStep=0,yStep=0,yDomain=null,referenceY=null,formatValue=null,yDigits=0,height=null,showXAxis=true,smooth=false}={}){
 const hidden=new Set(JSON.parse(el.dataset.hiddenSeries||'[]'));let activeIndex=0,period=periods.includes(el.dataset.period)?el.dataset.period:'All',pinned=false,selected=selectSeries?(el.dataset.selectedSeries??''):'';
 function draw(){
  const single=selected!=='';
  const end=extent(series.flatMap(s=>s.values.map(p=>p.x)))[1],start=timeRange?rangeStart(end,period):-Infinity;
  const drawn=series.map(s=>({...s,values:s.values.filter(p=>p.x>=start)}));
  const visible=drawn.filter((_,i)=>single?i===Number(selected):!hidden.has(i)),all=visible.flatMap(s=>s.values.filter(p=>p.y!=null));
  const ordered=selectSeries?menuOrder(series.map((s,i)=>({s,i})),entry=>entry.s.label):[];
  const selection=selectSeries?`<div class="chart-controls"><select aria-label="${esc(selectLabel)}"><option value="">All curves</option>${ordered.map(({s,i})=>`<option value="${i}"${selected===String(i)?' selected':''}>${esc(s.label)}</option>`).join('')}</select></div>`:'';
  const menu=`<div class="plot-controls">${timeRange?`<div class="range-controls" aria-label="Chart period">${periods.map(r=>`<button type="button" data-range="${r}" aria-pressed="${period===r}">${r}</button>`).join('')}</div>`:''}${selection}</div>`;
  function bindMenu(){el.querySelectorAll('[data-range]').forEach(b=>b.onclick=()=>{period=b.dataset.range;el.dataset.period=period;draw();el.querySelector(`[data-range="${period}"]`).focus()});const menu=el.querySelector('.chart-controls select');if(menu)menu.onchange=()=>{selected=menu.value;el.dataset.selectedSeries=selected;if(selected==='')hidden.clear();el.dataset.hiddenSeries=JSON.stringify([...hidden]);draw();el.querySelector('.chart-controls select').focus()}}
  const historyValues=visible.flatMap(s=>series.find(original=>original.label===s.label)?.values??[]).map(p=>p.y).filter(Number.isFinite);
  const hasHeat=temperatures?.some(d=>Date.parse(d.date)>=start&&heatOpacity(d.temperature_c)>0);
  if(!visible.some(s=>s.values.length)||(!all.length&&!(single&&seriesExtrema(series[Number(selected)]))&&!(hasHeat&&historyValues.length))){el.innerHTML=menu+'<p>No supported observations.</p>';bindMenu();return}
  const extrema=single?seriesExtrema(series[Number(selected)]):null;
  const xs=visible.flatMap(s=>s.values.map(p=>p.x)),[lo,hi]=yDomain??bounds([...(all.length?all.map(p=>p.y):historyValues),...(extrema?Object.values(extrema):[])],zero,yStep);
  const [x0,x1]=reverseX||xStep?bounds(xs,false,xStep):extent(xs),range=x1-x0||1;
  const verticalSpace=!showXAxis?35:xLabel?82:65;
  const W=Math.max(280,el.clientWidth),H=height??(xLabel?292:275),PH=height==null?210:Math.max(80,H-verticalSpace),bottom=20+PH,left=yLabel?76:50,right=single?114:endLabels?80:28,PW=W-left-right;
  const X=v=>left+(reverseX?(x1-v):(v-x0))/range*PW,Y=v=>scaleY(v,lo,hi,paceAxis,PH);
  const fmt=v=>v==null?'—':formatValue?formatValue(v):paceAxis?pace(v):yDuration?elapsedTime(v):number(v,unit==='bpm'?0:1)+(unit?' '+unit:'');
  const dateFmt=x=>xPace?pace(x):xUnit?number(x,0)+' '+xUnit:elapsed?elapsedTime(x):new Date(x).toISOString().slice(0,10);
  let html=menu+'<div class="plot"><svg viewBox="0 0 '+W+' '+H+'" tabindex="0" role="'+(endLabels?'group':'img')+'" aria-label="Interactive chart. Use arrow keys to inspect values.">';
  if(temperatures)for(const d of heatBands(temperatures,x0,x1))html+=`<rect data-temperature="${d.temperature_c}" x="${X(d.left)}" y="20" width="${X(d.right)-X(d.left)}" height="${PH}" fill="#c93232" fill-opacity="${d.opacity}" pointer-events="none"/>`;
  const gridStroke='stroke="#496659" stroke-opacity=".16"';
  const yTicks=yStep?gridTicks(lo,hi,yStep,PH,19):Array.from({length:5},(_,i)=>({value:lo+(hi-lo)*i/4,labeled:true}));
  for(const {value,labeled} of yTicks){
   const y=Y(value);
   html+=`<path d="M${left} ${y}H${W-right}" ${yStep?gridStroke:'stroke="#e1e8dc"'}/>`;
   if(labeled){
    const label=yDuration?elapsedTime(value):paceAxis?pace(value).replace('/km',''):number(value,yDigits);
    html+=`<text x="${left-8}" y="${y+4}" text-anchor="end">${esc(label)}</text>`;
   }
  }
  if(Number.isFinite(referenceY)&&referenceY>=lo&&referenceY<=hi)html+=`<path d="M${left} ${Y(referenceY)}H${W-right}" stroke="#516478" stroke-width="1.5" stroke-dasharray="6 5"/>`;
  const xCount=W<500?3:5;
  const xTicks=xStep?gridTicks(x0,x1,xStep,PW,39):Array.from({length:xCount},(_,i)=>{
   const fraction=i/(xCount-1);
   return {value:x0+range*(reverseX?1-fraction:fraction),labeled:true};
  });
  for(const {value,labeled} of showXAxis?xTicks:[]){
   const x=X(value);
   if(xStep)html+=`<path d="M${x} 20V${bottom}" ${gridStroke}/>`;
   if(labeled){
    const label=xPace&&xLabel?pace(value).replace('/km',''):elapsed||xUnit||xPace?dateFmt(value):monthYear(value);
    html+=`<text x="${x}" y="${bottom+32}" text-anchor="middle">${esc(label)}</text>`;
   }
  }
  if(xLabel&&showXAxis)html+=`<text x="${left+PW/2}" y="${bottom+53}" text-anchor="middle">${esc(xLabel)}</text>`;
  if(yLabel)html+=`<text x="0" y="0" transform="translate(13 ${20+PH/2}) rotate(-90)" text-anchor="middle">${esc(yLabel)}</text>`;
  let extremaMarkup='';
  if(single&&extrema){
   const color=visible[0].color||colors[Number(selected)%colors.length],edge=W-right;
   const entries=Object.entries(extrema).filter(([name])=>name==='min'||extrema.min!==extrema.max).map(([name,value])=>({name,value,y:Y(value)}));
   for(const {name,value,y} of endLabelLayout(entries,38,bottom-18,42)){
    const actualY=Y(value),label=extrema.min===extrema.max?'MIN / MAX':name.toUpperCase();
    const formatted=fmt(value),boxWidth=Math.ceil(Math.max(label.length*6.2,formatted.length*7.2)+20);
    extremaMarkup+=`<g data-extremum="${name}" pointer-events="none"><title>${name==='min'?'Minimum':'Maximum'}: ${esc(formatted)}</title><path d="M${left} ${actualY}H${edge}L${edge+10} ${y}" fill="none" stroke="${color}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" stroke-opacity="1"/><rect x="${edge+10}" y="${y-18}" width="${boxWidth}" height="36" rx="6" fill="#fffef9" stroke="${color}" stroke-width="1"/><text x="${edge+20}" y="${y-4}" style="fill:${color};font-size:9px;font-weight:650;letter-spacing:.8px">${label}</text><text x="${edge+20}" y="${y+11}" style="fill:${color};font-size:12px;font-weight:700">${esc(formatted)}</text></g>`;
   }
  }
  drawn.forEach((s,k)=>{
   if(!visible.includes(s))return;
   if(s.scatter??scatter){
    for(const p of s.values){if(p.y==null)continue;html+=`<circle class="plot-point${p.highlighted?' is-current':''}" cx="${X(p.x)}" cy="${Y(p.y)}" r="${p.highlighted?6:s.radius??4}" fill="${p.color||s.color||colors[k%colors.length]}" fill-opacity="${p.highlighted?1:s.opacity??1}"${p.highlighted?' stroke="var(--ink)" stroke-width="1.5"':''}/>`}
   }else{
    if(s.bridgeGaps){
     const gaps=gapPath(series[k].values,X,Y,x0,x1);
     html+=`<path d="${gaps}" fill="none" stroke="${s.color||colors[k%colors.length]}" stroke-opacity=".65" stroke-width="1.5" stroke-dasharray="5 5" pointer-events="none"/>`;
    }
    const path=linePath(s.values,X,Y,s.smooth??smooth);
    html+=`<path d="${path}" fill="none" stroke="${s.color||colors[k%colors.length]}" stroke-opacity="${s.opacity??1}" stroke-linecap="round" stroke-linejoin="round" stroke-width="${single?2.6:s.width??2}"/>`;
   }
  });

  html+=extremaMarkup;

  if(endLabels&&!single){const labels=endLabelLayout(drawn.flatMap((s,i)=>{const p=s.values.findLast(p=>p.y!=null);return p?[{i,p,y:Y(p.y)}]:[]}),20,bottom);for(const {i,p,y} of labels){const s=series[i],color=s.color||colors[i%colors.length],opacity=hidden.has(i)?.3:(s.opacity??1),x=W-right+10;html+=`<g data-series="${i}" role="button" tabindex="0" aria-pressed="${!hidden.has(i)}" aria-label="${esc(s.label)}" style="cursor:pointer;opacity:${opacity}"><title>${esc(s.label)}</title><rect x="${x-3}" y="${y-10}" width="78" height="20" fill="transparent"/><text x="${x}" y="${y+4}" style="fill:${color};font-weight:700;filter:brightness(.75);${hidden.has(i)?'text-decoration:line-through':''}">${esc(s.label)}</text></g>`}}
  if(region)html+=`<rect x="${X(region.start)}" y="20" width="${Math.max(1,X(region.end)-X(region.start))}" height="${PH}" fill="#6300cb" opacity=".14" pointer-events="none"/>`;
  html+='<g data-hover="true" pointer-events="none"></g></svg><div class="tooltip chart-tooltip" role="status" hidden></div></div>';
  if(!endLabels&&showLegend)html+='<div class="chart-legend">'+series.map((s,i)=>`<button type="button" data-series="${i}" aria-pressed="${!hidden.has(i)}" style="color:${s.color||colors[i%colors.length]};--series-opacity:${s.opacity??1}">${esc(s.label)}</button>`).join('')+'</div>';
  if(temperatures)html+='<div class="weather-legend">'+heatLevels.map(l=>`<span><i style="background:rgba(201,50,50,${l.opacity})"></i>${l.min===30?'≥30':l.min+'–'+(l.min+5)} °C</span>`).join('')+'<a href="https://open-meteo.com/" target="_blank" rel="noopener">Weather: Open-Meteo / Copernicus</a></div>';
  el.innerHTML=html;bindMenu();const svg=el.querySelector('svg'),tip=el.querySelector('.tooltip');
  const domain=[...new Set(visible.flatMap(s=>s.values.map(p=>p.x)))].sort((a,b)=>a-b),markers=svg.querySelector('[data-hover]');
  function positionTooltip(clientX,clientY){const box=tip.getBoundingClientRect(),margin=12;tip.style.left=Math.max(margin,Math.min(clientX+16,window.innerWidth-box.width-margin))+'px';const top=clientY+16+box.height<=window.innerHeight-margin?clientY+16:clientY-box.height-16;tip.style.top=Math.max(margin,top)+'px'}
  function inspect(x,picked=null){
   const selected=picked?{x:picked.x,rows:visible.filter(s=>s.values.includes(picked)).map(s=>({s,p:picked}))}:inspectRows(visible,x),rows=selected.rows.sort((a,b)=>verticalOrder(a.p.y,b.p.y,paceAxis));
   const lines=picked?.tooltipLines;
   const body=lines?lines.map(line=>`<div>${esc(line)}</div>`).join(''):rows.map(({s,p})=>`<strong>${(s.tooltipLabel??s.label)?esc(s.tooltipLabel??s.label)+': ':''}${esc(fmt(p.rawValue??p.y))}</strong>${p.description?'<br>'+esc(p.description):''}${p.duration_s!=null?'<br>'+esc(p.timeLabel||''):''}${p.note?'<br>'+esc(p.note):''}`).join('<hr>');
   const date=esc(picked?.date??dateFmt(selected.x));
   const heading=`<div${lines?'':' class="tooltip-date"'}>${date}</div>`;
   tip.innerHTML=`<div class="tooltip-header${lines?' tooltip-session-header':''}">${heading}<button type="button" class="tooltip-close" aria-label="Close tooltip">×</button></div>`+body;
   tip.hidden=false;tip.querySelector('button').onclick=()=>{pinned=false;tip.hidden=true;markers.innerHTML=''};
   const weather=weatherLabel(temperatures?.find(d=>Date.parse(d.date)===selected.x));
   if(weather){const entry=document.createElement('div');entry.className='tooltip-weather';entry.textContent=weather;tip.append(entry)}
   markers.innerHTML=rows.filter(({p})=>p.y!=null).map(({s,p})=>`<circle cx="${X(p.x)}" cy="${Y(p.y)}" r="5" fill="${p.color||s.color||colors[visible.indexOf(s)%colors.length]}" stroke="#fffef9" stroke-width="2"/>`).join('');
   const rect=svg.getBoundingClientRect(),first=rows.find(({p})=>p.y!=null)?.p;positionTooltip(rect.left+X(selected.x)/W*rect.width,rect.top+(first?Y(first.y):20+PH/2)/H*rect.height);return rows;
  }
  function pointer(e,activate=false){const r=svg.getBoundingClientRect(),px=(e.clientX-r.left)/r.width*W,py=(e.clientY-r.top)/r.height*H,fraction=(px-left)/PW,x=x0+(reverseX?1-fraction:fraction)*range;const scatterPoints=visible.filter(s=>s.scatter??scatter).flatMap(s=>s.values),picked=scatterPoints.length?nearestPoint(scatterPoints,px,py,X,Y):null;if(scatterPoints.length&&!picked){tip.hidden=true;markers.innerHTML='';return}const rows=inspect(x,picked);positionTooltip(e.clientX,e.clientY);if(activate&&onSelect){const p=picked??rows.find(r=>r.p.y!=null)?.p;if(p)onSelect(p)}}
  let frame;svg.onpointermove=e=>{if(pinned||e.pointerType==='touch')return;cancelAnimationFrame(frame);frame=requestAnimationFrame(()=>pointer(e))};svg.onpointerleave=()=>{if(!pinned){tip.hidden=true;markers.innerHTML=''}};svg.onblur=()=>{if(!pinned){tip.hidden=true;markers.innerHTML=''}};svg.onclick=e=>{if(e.pointerType==='touch'){pinned=true;pointer(e,Boolean(onSelect&&scatter));return}pointer(e,true)};
  if(dismissers.has(el))el.removeEventListener('dismiss-popover',dismissers.get(el));
  const dismiss=()=>{cancelAnimationFrame(frame);pinned=false;tip.hidden=true;markers.innerHTML=''};
  dismissers.set(el,dismiss);el.addEventListener('dismiss-popover',dismiss);
  svg.onkeydown=e=>{if(e.key==='Escape'){pinned=false;tip.hidden=true;markers.innerHTML='';return}if(!['ArrowLeft','ArrowRight','Enter'].includes(e.key))return;e.preventDefault();pinned=true;const candidates=visible.flatMap(s=>s.values).filter(p=>p.y!=null);activeIndex=Math.max(0,Math.min((scatter?candidates.length:domain.length)-1,activeIndex+(e.key==='ArrowLeft'?-1:e.key==='ArrowRight'?1:0)));const point=scatter?candidates[activeIndex]:null;const rows=inspect(domain[activeIndex],point);if(e.key==='Enter'&&onSelect&&rows[0]?.p.y!=null)onSelect(rows[0].p)};
  el.querySelectorAll('[data-series]').forEach(b=>{const toggle=()=>{const i=Number(b.dataset.series);if(hidden.has(i))hidden.delete(i);else if(series.some((s,j)=>j!==i&&!hidden.has(j)&&s.values.some(p=>p.y!=null)))hidden.add(i);el.dataset.hiddenSeries=JSON.stringify([...hidden]);draw();el.querySelector(`[data-series="${i}"]`)?.focus()};b.onclick=e=>{e.stopPropagation();toggle()};if(b.tagName.toLowerCase()==='g')b.onkeydown=e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();e.stopPropagation();toggle()}}});
 }
 draw();const previous=observers.get(el);if(previous)previous.disconnect();let lastWidth=el.clientWidth;const observer=new ResizeObserver(()=>{if(el.clientWidth>0&&Math.abs(el.clientWidth-lastWidth)>1){lastWidth=el.clientWidth;draw()}});observer.observe(el);observers.set(el,observer);
}
export function pie(el,items,details=[]){
 const sliceColor=item=>item.color||categoryColor('other');const total=items.reduce((n,x)=>n+x.count,0);if(!total){el.textContent='No sessions';return}let angle=-Math.PI/2;
 let svg='<svg viewBox="0 0 440 260" role="img" aria-label="Sessions by category">';items.forEach((item,i)=>{const next=angle+item.count/total*2*Math.PI,x=130+105*Math.cos(angle),y=125+105*Math.sin(angle),xx=130+105*Math.cos(next),yy=125+105*Math.sin(next);let d=items.length===1?'M130 20 A105 105 0 1 1 129.999 20Z':`M130 125L${x} ${y}A105 105 0 ${next-angle>Math.PI?1:0} 1 ${xx} ${yy}Z`;svg+=`<path data-slice="${i}" d="${d}" fill="${sliceColor(items[i])}" stroke="#fffef9" stroke-width="2" stroke-linejoin="round"/>`;angle=next});
 el.innerHTML='<div class="plot pie-plot">'+svg+'</svg><div class="tooltip" role="status" hidden></div><div class="pie-legend">'+items.map((x,i)=>`<button data-slice="${i}"><span class="category-dot" style="background:${sliceColor(x)}" aria-hidden="true"></span>${esc(x.label)}</button>`).join('')+'</div></div>';
 const tip=el.querySelector('.tooltip');el.querySelectorAll('[data-slice]').forEach(node=>{const show=()=>{const x=items[Number(node.dataset.slice)];tip.innerHTML=`${esc(x.label)}<br>${x.count} sessions - ${number(x.count/total*100,1)}%`;tip.hidden=false};node.onpointerenter=show;node.onclick=show;node.onfocus=show;node.onpointerleave=()=>tip.hidden=true;node.onblur=()=>tip.hidden=true});
 if(details.length){const list=document.createElement('div');list.className='mix-details';list.innerHTML=details.map(x=>`<div class="mix-item"><span class="mix-band" style="background:${x.color||categoryColor('other')}" aria-hidden="true"></span><div>${x.html}</div><span class="mix-count">${x.count}</span></div>`).join('');el.append(list)}
}
