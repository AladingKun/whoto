// ---- change when and where photos were taken, and their caption (meta.py). ids: one photo, or many at once
async function metaEdit(ids,at){ids=ids.map(Number);const j=await apiq('/api/meta/get',{ids});if(!j||!j.photos.length)return;const one=j.n===1,p=j.photos[0],N=j.n.toLocaleString();
 const o=(v,t,s)=>'<option value="'+v+'"'+(s?' selected':'')+'>'+t+'</option>';
 const[m,close]=fBox('<div class="ptitle">'+(one?'Edit this photo':'Edit '+N+' photos')+'</div>'+
  '<fieldset><legend>When</legend><div class="mrow"><select class="mk">'+(one?'':o('','Don’t change',1))+o('set','Date and time',one&&!p.prec)+o('month','Only the month is known',p.prec==='month')+o('year','Only the year is known',p.prec==='year')+o('shift','Move by …')+'</select>'+
   '<span class="mset"><input type="date" class="md" min="1800-01-01" max="2099-12-31"><input type="time" class="mt" step="1"></span><span class="mmon"><input type="month" class="mm" min="1800-01" max="2099-12"></span><span class="myr"><input type="number" class="my" min="1800" max="2099" placeholder="1998"></span>'+
   '<span class="mshift"><select class="ms">'+o('1','forward')+o('-1','back')+'</select><label><input type="number" class="sd" min="0" placeholder="0"> <span>days</span></label><label><input type="number" class="sh" min="0" placeholder="0"> <span>hours</span></label><label><input type="number" class="sm_" min="0" placeholder="0"> <span>minutes</span></label></span></div><div class="mprev muted"></div></fieldset>'+
  '<fieldset><legend>Where</legend><div class="mrow"><input type="text" class="mp" autocomplete="off" spellcheck="false" placeholder="'+(one?'Find a town, or type 48.85, 2.35':'Don’t change')+'"><button type="button" class="mmap">On the map</button><button type="button" class="mno">No place</button></div>'+
   '<div class="mnear"></div><div class="plist mpl"></div><div class="mmapbox" hidden></div></fieldset>'+
  '<fieldset><legend>Caption</legend><textarea class="mc" rows="2" maxlength="2000" placeholder="'+(one?'What the photo is about. Search finds it':'Don’t change')+'"></textarea></fieldset>'+
  '<label class="mw"><input type="checkbox"> <span>Write it into the photo '+(one?'file':'files')+' too, so other programs see it</span></label><p class="muted mwt"></p>'+
  '<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="pri msave">Save</button></div>','mbox');
 m.addEventListener('keydown',e=>{e.stopPropagation()});  // not the viewer's keys
 const g=c=>m.querySelector(c),k=g('.mk'),pad=n=>String(n).padStart(2,'0');let place;  // undefined: as it is, false: none
 const t=p.taken||'';if(one){g('.md').value=t.slice(0,10);g('.mt').value=t.slice(11,19);g('.mm').value=t.slice(0,7);g('.my').value=t.slice(0,4);g('.mp').value=p.place||(p.lat!=null?p.lat+', '+p.lon:'');g('.mc').value=p.caption||''}
 const shift=()=>(+g('.ms').value)*((+g('.sd').value||0)*86400+(+g('.sh').value||0)*3600+(+g('.sm_').value||0)*60);
 const date=()=>{const v=k.value;if(v==='set')return g('.md').value?{set:g('.md').value+' '+(g('.mt').value||'12:00'),prec:''}:null;if(v==='month')return g('.mm').value?{set:g('.mm').value,prec:'month'}:null;
  if(v==='year')return g('.my').value?{set:g('.my').value,prec:'year'}:null;if(v==='shift')return shift()?{shift:shift()}:null;return null};
 const same=d=>one&&d&&d.set&&d.prec===(p.prec||'')&&(d.prec==='year'?t.slice(0,4)===d.set:d.prec==='month'?t.slice(0,7)===d.set:t===(d.set.length===16?d.set+':00':d.set));
 const show=x=>x.slice(0,16),moved=(x,s)=>{const d=new Date(x.replace(' ','T')+'Z');if(isNaN(d))return x;return new Date(+d+s*1000).toISOString().slice(0,19).replace('T',' ')};
 const upd=()=>{const v=k.value;for(const[c,w]of[['.mset','set'],['.mmon','month'],['.myr','year'],['.mshift','shift']])g(c).style.display=v===w?'':'none';
  const d=date();g('.mprev').innerHTML=d&&d.shift?j.photos.slice(0,3).map(q=>'<div class="notr">'+esc(show(q.taken||''))+' → <b>'+esc(show(moved(q.taken||'',d.shift)))+'</b></div>').join('')+(j.n>3?'<div>…</div>':''):''};
 k.onchange=upd;m.addEventListener('input',upd);upd();
 // where
 const inp=g('.mp'),list=g('.mpl');let q=0,T=0,map=null,pin=null;
 const pick=(name,lat,lon)=>{place={name,lat,lon};inp.value=name;list.innerHTML='';if(map){const l=[lat,lon];pin?pin.setLatLng(l):pin=L.marker(l,{icon:L.divIcon({className:'mpin',iconSize:[18,18]})}).addTo(map);if(!map.getBounds().contains(l))map.setView(l,Math.max(map.getZoom(),9))}};
 inp.addEventListener('input',()=>{clearTimeout(T);const v=inp.value.trim(),my=++q;place=undefined;if(!v){list.innerHTML='';return}T=setTimeout(async()=>{let l=[];try{l=await(await fetch('/api/places/find?q='+encodeURIComponent(v))).json()}catch(e){}if(my!==q)return;
  list.innerHTML=l.length?'':'<p class="muted">No place with that name.</p>';l.forEach((x,i)=>{const b=document.createElement('button');b.type='button';b.className=i?'':'on';b.innerHTML='<b class="notr">'+esc(x[0])+'</b>'+(x[3]?'<span class="muted">'+x[3].toLocaleString()+' photos</span>':'');b.onclick=()=>pick(x[0],x[1],x[2]);list.appendChild(b)})},200)});
 inp.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();const b=list.querySelector('button');if(b)b.click()}});
 g('.mno').onclick=()=>{place=false;inp.value='';list.innerHTML='';inp.placeholder=txt('No place');if(pin){pin.remove();pin=null}};
 if(j.near){const b=document.createElement('button');b.type='button';b.innerHTML='<img alt="" src="/thumb/'+j.near.id+'.jpg?s=s"><span>'+(j.near.min?(j.near.before?'As the photo '+j.near.min+' minutes before':'As the photo '+j.near.min+' minutes after'):'As the photo of the same minute')+'</span> <b class="notr">'+esc(j.near.place)+'</b>';b.onclick=()=>pick(j.near.place||j.near.lat+', '+j.near.lon,j.near.lat,j.near.lon);g('.mnear').append(b)}
 g('.mmap').onclick=async()=>{const box=g('.mmapbox');if(!box.hidden){box.hidden=true;return}box.hidden=false;try{await leaflet()}catch(e){box.hidden=true;LEAF=null;toast('The map couldn’t be loaded');return}if(map){map.invalidateSize();return}
  const s=place||(p.lat!=null?p:j.near)||null;map=L.map(box).setView(s?[s.lat,s.lon]:[25,10],s?11:2);mapBase(map);if(s&&s!==j.near)pin=L.marker([s.lat,s.lon],{icon:L.divIcon({className:'mpin',iconSize:[18,18]})}).addTo(map);
  map.on('click',async e=>{const la=+e.latlng.lat.toFixed(6),lo=+e.latlng.wrap().lng.toFixed(6),my=++q;pick(la+', '+lo,la,lo);try{const n=(await(await fetch('/api/places/name?lat='+la+'&lon='+lo)).json()).name;if(n&&my===q&&place){place.name=n;inp.value=n}}catch(e){}})};
 const w=g('.mw input');try{w.checked=localStorage.getItem('metaWrite')==='1'}catch(e){}
 const wt=()=>{g('.mwt').textContent=w.checked?'Only these details change; the picture stays the same to the last bit. Whoto keeps what it needs to put the file back.'+(j.tool?'':' Whoto downloads ExifTool for this, once ('+j.mb+' MB).'):'Your photo files aren’t touched.'};w.onchange=wt;wt();
 g('.cno').onclick=close;const save=async()=>{const b={ids,write:w.checked},d=date(),c=g('.mc').value.trim();if(d&&!same(d))b.date=d;if(place!==undefined&&(place||!one||p.lat!=null))b.place=place;
  if(one?c!==(p.caption||''):!!c)b.caption=c;if(inp.value.trim()&&place===undefined&&(!one||inp.value.trim()!==(p.place||(p.lat!=null?p.lat+', '+p.lon:'')))){toast('Pick a place from the list, or on the map');return}
  if(!b.date&&b.place===undefined&&b.caption===undefined){close();return}
  try{localStorage.setItem('metaWrite',w.checked?'1':'0')}catch(e){}g('.msave').disabled=true;const r=await apiq('/api/meta/set',b);if(!r){g('.msave').disabled=false;return}
  close();undoShow(r.label);if(b.write)jobsSoon();if(VI>=0){vboxes(VL[VI].dataset.view);VMETA=true;toast(r.label)}else refresh(r.label)};
 g('.msave').onclick=save;m.addEventListener('keydown',e=>{if(e.key==='Enter'&&(e.ctrlKey||e.metaKey))save()});
 (at==='place'?inp:one&&k.value==='set'?g('.md'):k).focus()}
let VMETA=false;  // details changed in the viewer: the page follows when it closes
let LEAF=null;function leaflet(){if(window.L)return Promise.resolve();return LEAF=LEAF||new Promise((ok,no)=>{const c=document.createElement('link');c.rel='stylesheet';c.href='/lib/leaflet.css';document.head.append(c);const s=document.createElement('script');s.src='/lib/leaflet.js';s.onload=ok;s.onerror=()=>no(new Error('leaflet'));document.head.append(s)})}
async function metaReset(ids){const j=await apiq('/api/meta/reset',{ids});if(j){undoShow(j.label);refresh(j.label)}}
// into the photo files: ask first
async function metaWrite(ids,n){const i=await apiq('/api/meta/get',{ids:ids||[]}),[m,close]=fBox('<div class="ptitle">Write into '+n.toLocaleString()+' photo file'+(n===1?'':'s')+'?</div><p>Only the date, place and caption change. The picture stays the same to the last bit, and the file keeps its own date.</p>'+
  '<p>Whoto keeps what it needs to put every file back exactly as it was.</p><p class="muted">A backup of your photos is still a good idea before changing many files.</p>'+(i&&!i.tool?'<p class="muted">Whoto downloads ExifTool for this, once ('+i.mb+' MB).</p>':'')+
  '<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="pri mgo">Write</button></div>');
 m.querySelector('.cno').onclick=close;const b=m.querySelector('.mgo');b.focus();b.onclick=async()=>{close();if(await apiq('/api/meta/write',ids?{ids}:{})){jobsSoon();metaPoll()}}}
async function metaPoll(){for(;;){await new Promise(r=>setTimeout(r,700));let j;try{j=await(await fetch('/api/jobs')).json()}catch(e){return}if(!j.jobs.some(x=>x.k==='meta')){const e=j.ended.meta;if(location.pathname==='/edits')refresh(e&&e.text);return}}}
