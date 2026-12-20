import {esc,categoryColor,sessionName,number} from './format.js';

export const filterRoutes=(rows,from,to)=>rows.filter(r=>(!from||r.date>=from)&&(!to||r.date<=to));
export function segmentDistance(p,a,b){const dx=b.x-a.x,dy=b.y-a.y,l=dx*dx+dy*dy,t=l?Math.max(0,Math.min(1,((p.x-a.x)*dx+(p.y-a.y)*dy)/l)):0;return Math.hypot(p.x-a.x-t*dx,p.y-a.y-t*dy)}
async function get(path,signal){const r=await fetch(new URL('.'+path,import.meta.url),{signal});const d=await r.json();if(!r.ok)throw Error(d.error||'Unable to load routes.');return d}
const ROUTE_OPACITY=.8;
const WHEEL_PIXELS_PER_ZOOM_LEVEL=100/6;
const OVERVIEW_WHEEL_SENSITIVITY=.7;
const countries=new Intl.DisplayNames(['en'],{type:'region'});
let config;
async function base(host,{wheelSensitivity=1}={}){
 config??=get('/api/map-config').catch(e=>{config=null;throw e});
 const settings=await config;
 if(!host.isConnected)return;
 const L=window.L,map=L.map(host,{preferCanvas:true,scrollWheelZoom:true,touchZoom:true,zoomSnap:.25,zoomDelta:.5,wheelPxPerZoomLevel:WHEEL_PIXELS_PER_ZOOM_LEVEL/wheelSensitivity}).setView([48.86,2.35],6);
 const notice=L.control({position:'bottomleft'});notice.onAdd=()=>{const el=L.DomUtil.create('div','map-notice');el.hidden=true;return el};notice.addTo(map);
 L.tileLayer(settings.tile_url,{attribution:settings.attribution,maxZoom:19,referrerPolicy:'strict-origin-when-cross-origin'}).on('tileerror',()=>{notice.getContainer().hidden=false;notice.getContainer().textContent='Map background unavailable.'}).on('tileload',()=>notice.getContainer().hidden=true).addTo(map);
 const resize=new ResizeObserver(()=>{if(host.isConnected)map.invalidateSize({pan:false})});resize.observe(host);map.on('unload',()=>resize.disconnect());
 return map;
}
async function geometries(rows,signal,detail=false){
 const result={};
 for(let i=0;i<rows.length;i+=40){const part=rows.slice(i,i+40);Object.assign(result,await get('/api/routes?keys='+part.map(r=>r.key).join(',')+(detail?'&detail=1':''),signal))}
 return result;
}
function fit(map,rows){const bounds=rows.filter(r=>r.bounds).map(r=>r.bounds).flat();if(bounds.length)map.fitBounds(bounds,{padding:[28,28],maxZoom:16})}
export function createRouteMap(root,{onOpen}){
 let map,layer,rows=[],geometry={},names={},controller,highlight,tooltip,version=0,loadedFilter=null,mode='standard',dimmed=false;
 const q=s=>root.querySelector(s);
 function dim(active){if(active===dimmed)return;dimmed=active;layer?.eachLayer(path=>path.setStyle({opacity:active?.25:ROUTE_OPACITY}))}
 function setMode(value){mode=value==='focus'?'focus':'standard';q('.route-map').classList.toggle('map-focus',mode==='focus');q('[data-map-style]').value=mode;dim(mode==='focus'&&!!highlight)}
 function saveFilters(){const params=new URLSearchParams({view:'map'});for(const key of ['from','to'])if(q('[data-map-'+key+']').value)params.set(key,q('[data-map-'+key+']').value);if(mode==='focus')params.set('mode','focus');history.replaceState(history.state,'','#'+params)}
 function info(r){return esc(sessionName(r,names))}
 function candidates(latlng){
  const p=map.latLngToLayerPoint(latlng),radius=7,result=[];
  for(const r of rows){const a=map.latLngToLayerPoint(r.bounds[0]),b=map.latLngToLayerPoint(r.bounds[1]);if(p.x<Math.min(a.x,b.x)-radius||p.x>Math.max(a.x,b.x)+radius||p.y<Math.min(a.y,b.y)-radius||p.y>Math.max(a.y,b.y)+radius)continue;
   const segments=geometry[r.key]||[];let found=false;
   for(const segment of segments){for(let i=1;i<segment.length;i++)if(segmentDistance(p,map.latLngToLayerPoint(segment[i-1]),map.latLngToLayerPoint(segment[i]))<=radius){found=true;break}if(found)break}
   if(found)result.push(r);
  }
  return result.sort((a,b)=>b.date.localeCompare(a.date));
 }
 async function show(eventNames,generation){
  if(root.dataset.generation!==generation){loadedFilter=null;root.dataset.generation=generation}
  names=eventNames;
  if(!map){
   root.innerHTML='<div class="map-workspace"><div class="map-controls"><div class="map-filters"><label>From<input data-map-from type="date"></label><label>To<input data-map-to type="date"></label><button data-clear>Clear filters</button><label class="map-style">Map style<select data-map-style aria-label="Map style"><option value="focus">Focus</option><option value="standard" selected>Standard</option></select></label></div><p class="map-status" role="status"></p></div><div class="route-map map-overview"></div></div><article class="city-ranking"><h2>Cities</h2><div data-cities role="status"></div><small>Boundaries: <a href="https://geo.api.gouv.fr/">API Découpage administratif</a> / <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a></small></article>';
   map=await base(q('.route-map'),{wheelSensitivity:OVERVIEW_WHEEL_SENSITIVITY});if(!map)return;
   layer=window.L.layerGroup().addTo(map);
   const change=()=>{saveFilters();load(true)};
   q('[data-map-style]').onchange=e=>{setMode(e.target.value);saveFilters()};
   for(const key of ['from','to'])q('[data-map-'+key+']').onchange=change;
   q('[data-clear]').onclick=()=>{q('[data-map-from]').value='';q('[data-map-to]').value='';change()};
   let frame=null,mouse;
   map.on('mousemove',e=>{mouse=e;if(frame)return;frame=requestAnimationFrame(()=>{frame=null;const hits=candidates(mouse.latlng);dim(mode==='focus'&&hits.length>0);if(highlight)map.removeLayer(highlight);highlight=null;if(tooltip){map.removeLayer(tooltip);tooltip=null}if(hits.length){const r=hits[0];highlight=window.L.polyline(geometry[r.key],{color:categoryColor(r.category),weight:4,interactive:false}).addTo(map);tooltip=window.L.tooltip({direction:'top',className:'route-tooltip'}).setLatLng(mouse.latlng).setContent(info(r)).addTo(map)}})});
   map.on('mouseout',()=>{dim(false);if(tooltip){map.removeLayer(tooltip);tooltip=null}if(highlight)map.removeLayer(highlight);highlight=null});
   map.on('click',e=>{if(tooltip){map.removeLayer(tooltip);tooltip=null}const hits=candidates(e.latlng);if(hits.length===1)onOpen(hits[0].session_id);else if(hits.length){const el=document.createElement('div');el.className='map-route-options';for(const r of hits){const b=document.createElement('button');b.innerHTML=info(r);b.onclick=()=>onOpen(r.session_id);el.append(b)}window.L.popup({maxWidth:Math.max(180,Math.min(620,map.getSize().x-48)),minWidth:Math.min(320,map.getSize().x-48)}).setLatLng(e.latlng).setContent(el).openOn(map)}});
  }
  const params=new URLSearchParams(location.hash.slice(1));for(const key of ['from','to'])q('[data-map-'+key+']').value=params.get(key)||'';
  setMode(params.get('mode'));map.invalidateSize({pan:false});await load(false);
 }
 async function load(force){
  const from=q('[data-map-from]').value,to=q('[data-map-to]').value;
  if(from&&to&&from>to){q('.map-status').textContent='From must be before To.';return}
  const filter=from+'|'+to;if(!force&&filter===loadedFilter)return;
  const id=++version;controller?.abort();controller=new AbortController();q('.map-status').textContent='Loading routes…';q('[data-cities]').textContent='Loading cities…';
  try{const index=await get('/api/routes?'+new URLSearchParams({from,to}),controller.signal),available=index.filter(r=>r.bounds);const geo=await geometries(available,controller.signal);if(id!==version)return;
   rows=available;geometry=geo;layer.clearLayers();dimmed=false;if(highlight)map.removeLayer(highlight);highlight=null;map.closePopup();if(tooltip){map.removeLayer(tooltip);tooltip=null}
   for(const r of rows)window.L.polyline(geometry[r.key],{color:categoryColor(r.category),weight:2.5,opacity:ROUTE_OPACITY,interactive:false}).addTo(layer);
   q('.map-status').textContent=rows.length?'':'No routes in this period.';fit(map,rows);loadedFilter=filter;loadCities(from,to,id,controller.signal);
  }catch(e){if(e.name!=='AbortError'&&id===version)q('.map-status').textContent=e.message}
 }
 async function loadCities(from,to,id,signal){
  try{const result=await get('/api/cities?'+new URLSearchParams({from,to}),signal);if(id!==version)return;
   q('[data-cities]').innerHTML=result.cities.length?`<div class="table-wrap"><table><thead><tr><th>City</th><th>Country</th><th>Runs</th><th>Distance</th></tr></thead><tbody>${result.cities.map(c=>`<tr><td>${esc(c.city)}</td><td>${esc(c.country?countries.of(c.country):'—')}</td><td>${c.runs}</td><td>${number(c.distance_m/1000,1)} km</td></tr>`).join('')}</tbody></table></div>`:'<p>No cities in this period.</p>';
   if(result.incomplete_routes)q('[data-cities]').insertAdjacentHTML('beforeend',`<p class="muted">${result.incomplete_routes} routes partly outside available boundaries</p>`);
  }catch(e){if(e.name!=='AbortError'&&id===version){q('[data-cities]').textContent='Unable to load cities. ';const retry=document.createElement('button');retry.textContent='Retry';retry.onclick=()=>loadCities(from,to,id,signal);q('[data-cities]').append(retry)}}
 }
 return {show};
}

let disposeSession=()=>{};
export function attachRouteMap(host,sid,session){
 disposeSession();let sessionMap;disposeSession=()=>{observer.disconnect();sessionMap?.remove()};
 const observer=new IntersectionObserver(async entries=>{
  if(!entries.some(e=>e.isIntersecting))return;observer.disconnect();host.textContent='Loading route…';
  try{const rows=await get('/api/routes?session='+encodeURIComponent(sid)),row=rows.find(r=>r.bounds);if(!host.isConnected)return;if(!row){host.textContent='No GPS data';return}
   const geo=await geometries([row],undefined,true);if(!host.isConnected)return;host.textContent='';host.classList.add('route-map');const map=await base(host);if(!map)return;sessionMap=map;
   window.L.polyline(geo[row.key],{color:categoryColor(session.category),weight:2.5,opacity:ROUTE_OPACITY}).addTo(map);fit(map,[row]);
   const start=geo[row.key][0][0],end=geo[row.key].at(-1).at(-1);
   window.L.circleMarker(start,{radius:7,color:'#fff',weight:2,fillColor:categoryColor(session.category),fillOpacity:1}).bindTooltip('Start').addTo(map);
   window.L.circleMarker(end,{radius:3,color:'#193b35',weight:2,fillColor:'#fff',fillOpacity:1}).bindTooltip('Finish').addTo(map);
   const control=window.L.control({position:'topright'});control.onAdd=()=>{const b=window.L.DomUtil.create('button','map-fit');b.textContent='Fit route';b.onclick=e=>{e.stopPropagation();fit(map,[row])};window.L.DomEvent.disableClickPropagation(b);return b};control.addTo(map);
  }catch(e){if(host.isConnected)host.textContent='Unable to load route.'}
 });observer.observe(host);
}
