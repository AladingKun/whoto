// ---- Places
const OSM='https://tile.openstreetmap.org/{z}/{x}/{y}.png',OSMC='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>';
async function placesPoll(){let j;try{j=await (await fetch('/api/places/status')).json()}catch(e){return}
 const box=document.getElementById('pljob');if(!box)return;
 box.querySelector('.sjtext').textContent=j.text||'Reading where photos were taken …';
 box.querySelector('.prog i').style.width=(j.total?Math.round(100*j.done/j.total):4)+'%';
 if(j.state==='running')setTimeout(placesPoll,1500);else if(j.state==='done')location.reload();
 else{box.querySelector('.sjstop').style.display='none';if(j.state==='error')box.querySelector('.sjtext').textContent=j.text}}
// the map pictures come from OpenStreetMap; with no internet, the offline map setting (or ?offline=1), a plain map drawn here instead
function mapBase(map,onOff){const t=L.tileLayer(OSM,{maxZoom:19,attribution:OSMC});let ok=false,off=false;
 const go=()=>{if(off||ok)return;off=true;map.removeLayer(t);offlineBase(map);if(onOff)onOff()};
 t.on('tileload',()=>{ok=true});t.on('tileerror',go);
 if(window.MAPOFF||navigator.onLine===false||/[?&]offline=1/.test(location.search))go();else{t.addTo(map);setTimeout(go,8000)}}
const he=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
async function offlineBase(map){const el=map.getContainer(),th=document.documentElement.dataset.theme,
 dark=th?th==='dark':matchMedia('(prefers-color-scheme:dark)').matches;
 el.classList.add('moff');el.style.background=dark?'#15171c':'#d4e3ef';
 map.attributionControl.addAttribution('Offline map: Natural Earth, GeoNames');
 map.createPane('land').style.zIndex=250;const lp=map.createPane('lbls');lp.style.zIndex=450;lp.style.pointerEvents='none';
 let W;try{W=await (await fetch('/lib/world.json')).json()}catch(e){return}
 L.geoJSON(W,{pane:'land',interactive:false,renderer:L.canvas({pane:'land'}),
  style:{color:dark?'#4a4e57':'#b9b5aa',weight:0.8,fillColor:dark?'#2a2d33':'#f2f0ea',fillOpacity:1}}).addTo(map);
 const C=W.features.map(f=>f.properties).filter(p=>p.x!=null).sort((a,b)=>a.r-b.r),lg=L.layerGroup().addTo(map);let seq=0;
 async function labels(){const my=++seq,z=map.getZoom(),b=map.getBounds().pad(0.05);let all=[];
  if(z<=5)for(const p of C)if(p.r<=z+2&&b.contains([p.y,p.x]))all.push([p.n,p.y,p.x,1]);
  if(z>=5){try{const t=await (await fetch('/api/towns?s='+b.getSouth()+'&w='+b.getWest()+'&n='+b.getNorth()+'&e='+b.getEast())).json();
   if(my!==seq)return;all=all.concat(t.map(x=>[x[0],x[1],x[2],0]))}catch(e){}}
  lg.clearLayers();const used=[];
  for(const [n,la,lo,c] of all){const q=map.latLngToContainerPoint([la,lo]),w=n.length*7+16;
   if(used.some(u=>Math.abs(u.x-q.x)<(u.w+w)/2&&Math.abs(u.y-q.y)<18))continue;used.push({x:q.x,y:q.y,w});
   lg.addLayer(L.marker([la,lo],{pane:'lbls',interactive:false,keyboard:false,
    icon:L.divIcon({className:'mlbl'+(c?' mc':''),html:'<span>'+he(n)+'</span>',iconSize:[0,0]})}))}}
 map.on('moveend',labels);labels()}
function miniMap(lat,lon,id){const el=document.getElementById('mini');if(!window.L){el.remove();return}
 const m=L.map(el,{maxZoom:19,zoomControl:false,dragging:false,scrollWheelZoom:false,doubleClickZoom:false,boxZoom:false,keyboard:false,touchZoom:false}).setView([lat,lon],12);
 mapBase(m,()=>m.setView([lat,lon],5));
 L.circleMarker([lat,lon],{radius:8,color:'#fff',weight:3,fillColor:'#2f6fed',fillOpacity:1}).addTo(m);
 m.on('click',()=>{location.href='/places?photo='+id})}
function placesMap(){const D=window.PLACESDATA,grid=document.getElementById('mphotos'),lbl=document.getElementById('mvis'),btn=document.getElementById('mmore');
 let vis=D.pts,shown=0;
 function more(){const add=vis.slice(shown,shown+120);
  grid.insertAdjacentHTML('beforeend',add.map(p=>'<a href="/photo/'+p[0]+'" data-view="'+p[0]+'"><img loading="lazy" src="/thumb/'+p[0]+'.jpg"></a>').join(''));
  shown+=add.length;btn.style.display=shown<vis.length?'':'none'}
 function show(list,what){vis=list;shown=0;grid.innerHTML='';
  lbl.textContent=list.length?list.length.toLocaleString()+' photo'+(list.length>1?'s':'')+' '+what:'No photos here. Zoom out or move the map.';more()}
 btn.onclick=more;
 if(!window.L||!L.markerClusterGroup){document.getElementById('map').innerHTML='<p class="muted" style="padding:20px">The map could not be loaded: Whoto downloads it once, when there is internet. The photos with a location are below.</p>';
  show(D.pts,'with a location');return}
 const map=L.map('map',{worldCopyJump:true,maxZoom:19,maxBounds:[[-85,-540],[85,540]],maxBoundsViscosity:1});
 const minZ=()=>{const h=map.getContainer().clientHeight;if(h)map.setMinZoom(Math.max(1,Math.ceil(Math.log2(h/256))))};minZ();map.on('resize',minZ);
 mapBase(map);
 const pin=(id,n)=>L.divIcon({className:'mpin',html:'<img src="/thumb/'+id+'.jpg" alt="">'+(n>1?'<b>'+n.toLocaleString()+'</b>':''),iconSize:[50,50],iconAnchor:[25,25]});
 const cl=L.markerClusterGroup({showCoverageOnHover:false,maxClusterRadius:70,chunkedLoading:true,spiderfyDistanceMultiplier:2.4,
  iconCreateFunction:c=>{let b=null;for(const m of c.getAllChildMarkers())if(!b||m.k<b.k)b=m;return pin(b.pid,c.getChildCount())}});  // the newest photo shows
 cl.addLayers(D.pts.map((p,k)=>{const m=L.marker([p[1],p[2]],{icon:pin(p[0],1),title:''});m.pid=p[0];m.k=k;
  m.on('click',()=>{const a=grid.querySelector('[data-view="'+p[0]+'"]');if(a)a.click();else location.href='/photo/'+p[0]});return m}));
 map.addLayer(cl);
 function inView(){const b=map.getBounds(),w=b.getWest(),e=b.getEast(),s=b.getSouth(),n=b.getNorth();
  return D.pts.filter(p=>{if(p[1]<s||p[1]>n)return false;if(e-w>=360)return true;let x=p[2];while(x<w)x+=360;while(x>w+360)x-=360;return x<=e})}
 map.on('moveend',()=>show(inView(),'in this part of the map'));
 const el=document.getElementById('map'),fit=()=>{if(D.focus)map.setView(D.focus,16);else if(D.box)map.fitBounds([[D.box[0],D.box[1]],[D.box[2],D.box[3]]],{maxZoom:14,padding:[30,30]});else map.fitBounds(L.latLngBounds(D.pts.map(p=>[p[1],p[2]])),{maxZoom:13,padding:[30,30]})};
 if(el.clientWidth)fit();else{map.setView([20,0],2);const ro=new ResizeObserver(()=>{if(el.clientWidth){ro.disconnect();map.invalidateSize();minZ();fit()}});ro.observe(el)}}  // not laid out yet: fit once it is
