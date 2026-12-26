// ---- photo viewer: click a photo; arrow keys / swipe to move, F = favourite, N = names on faces, Esc = close
let VL=[],VI=-1,VFACES=true,VTX=null;
function vel(id){return document.getElementById(id)}
function vbuild(){if(vel('viewer'))return;const o=document.createElement('div');o.id='viewer';
 o.innerHTML='<div class="vtop"><span id="vcount"></span><span id="vdate"></span><span id="vfile" class="vfile"></span><span class="sp"></span>'+
 '<span id="vzoom"></span><span id="vselbar" class="fselbar"></span><button id="vstar" class="vstar" onclick="favTog(this,VL[VI].dataset.view)">★</button><button id="valb" class="valb" title="Add to album (B)" onclick="albPick([VL[VI].dataset.view])">'+SVG_ALB+'</button><button id="vtrash" onclick="TRP()?trBack([VL[VI].dataset.view]):trAdd([VL[VI].dataset.view])"></button><button title="Change when and where it was taken, or add a caption (E)" onclick="metaEdit([VL[VI].dataset.view])">Edit</button><button id="vfbtn" title="Show names on faces (N)">Faces</button><a id="vopen" class="btn" title="Open the photo page">Details</a><details class="more vmore"><summary class="btn" title="More">⋯</summary><div class="menu"><button title="Look at this photo again, more closely, for faces the scan missed" onclick="findFaces(VL[VI].dataset.view,this)">Find faces</button><button title="Drag a box around a face Whoto missed (A)" onclick="drawFace(vel(\'vstage\'))">Add face</button><button id="vdel" class="danger" title="Click faces to pick some, or delete every face (for photos of people you don\'t know). The photo stays; Undo brings them back" onclick="fdel(VL[VI].dataset.view)">Delete all faces</button><button id="vreveal" title="Open the folder with this photo selected (O)" onclick="reveal(VL[VI].dataset.view,this)">Show in folder</button></div></details><button title="Close (Esc)" onclick="vclose()">✕</button></div>'+
 '<button class="varrow l" title="Previous (←)" onclick="vstep(-1)">‹</button><div class="vwrap"><div class="vstage" id="vstage" data-zoom><img id="vimg" alt="" draggable="false"><div id="vboxes"></div></div></div>'+
 '<button class="varrow r" title="Next (→)" onclick="vstep(1)">›</button>';
 document.body.appendChild(o);vel('vstar').hidden=vel('valb').hidden=TRP();vel('vtrash').textContent=TRP()?'Restore':'Move to Trash';vel('vtrash').classList.toggle('danger',!TRP());vel('vtrash').title=TRP()?'Take it out of Trash':'Hide it from Whoto. The file stays until you delete it in Trash (Delete key)';vel('vfbtn').onclick=()=>{VFACES=!VFACES;vfaces()};
 o.addEventListener('click',e=>{if(e.target.classList.contains('vwrap'))vclose()});
 // the controls fade when nothing moves for a while, and come back at once
 let qt=0;const wake=()=>{o.classList.remove('quiet');clearTimeout(qt);qt=setTimeout(()=>o.classList.add('quiet'),3500)};for(const e of['pointermove','pointerdown','wheel'])o.addEventListener(e,wake,{passive:true});addEventListener('keydown',e=>{if(VI>=0&&e.key==='Tab')wake()});wake();
 o.addEventListener('touchstart',e=>{VTX=e.touches[0].clientX},{passive:true});
 o.addEventListener('touchend',e=>{if(VTX===null||zget(vel('vstage')).s>1)return;const dx=e.changedTouches[0].clientX-VTX;VTX=null;if(Math.abs(dx)>50)vstep(dx<0?1:-1)})}
function vopen(i){VL=[...document.querySelectorAll('[data-view]')];if(!VL.length)return;vbuild();VI=Math.max(0,Math.min(i,VL.length-1));
 vel('viewer').classList.add('on');document.body.style.overflow='hidden';vshow()}
function vclose(){const o=vel('viewer');if(o)o.classList.remove('on');document.body.style.overflow='';if(FSEL)fselMode(false);
 const cur=VI>=0&&VL[VI]&&VL[VI].isConnected?VL[VI]:null;VI=-1;
 if(VDIRTY){VDIRTY=false;const ed=[...VED];VED.clear();vrefresh(ed)}  // faces changed in the viewer: the page follows
 if(VMETA){VMETA=false;refresh()}
 if(cur)vspot(cur)}
// after the viewer changed faces: on this page, faces that went (deleted, moved to someone else) and photos the
// person is no longer in fade out where they are; nothing else moves
async function vrefresh(ids){const seg=location.pathname.split('/'),pid=seg[1]==='p'&&/^[0-9]+$/.test(seg[2]||'')?+seg[2]:null,uns=location.pathname==='/unsorted';
 const gone=[];
 for(const id of ids){let j;try{j=await (await fetch('/api/photo/'+id)).json()}catch(e){continue}
  const fs=new Map((j.faces||[]).map(f=>[f.id,f]));
  for(const a of document.querySelectorAll('.face [data-view="'+id+'"]')){const c=a.closest('.face'),f=fs.get(+c.dataset.id);
   if(!f||(pid&&f.pid!==pid)||(uns&&f.pid!=null))gone.push(c)}
  if(pid&&!(j.faces||[]).some(f=>f.pid===pid))for(const a of document.querySelectorAll('[data-view="'+id+'"]'))if(!a.closest('.face'))gone.push(a)}
 dropEls(gone)}
// the photo you were on: on screen (if it isn't), outlined for a moment
function vspot(el){const r=el.getBoundingClientRect(),hh=galHh();
 if(r.top<hh||r.bottom>innerHeight)el.scrollIntoView({block:'center'});
 el.classList.remove('vback');void el.offsetWidth;el.classList.add('vback');setTimeout(()=>el.classList.remove('vback'),1600)}

function vfaces(){vel('vboxes').style.display=VFACES?'':'none';vel('vfbtn').classList.toggle('pri',VFACES)}
function vshow(){const id=VL[VI].dataset.view;const img=vel('vimg');
 // hide the old photo at once: otherwise it stays on screen (with the new photo's face boxes) until the new one loads
 img.style.visibility='hidden';vel('vstage').classList.add('loading');vel('vstage').classList.remove('failed');zreset(vel('vstage'),true);
 img.onload=()=>{if(VL[VI]&&VL[VI].dataset.view===id){img.style.visibility='';vel('vstage').classList.remove('loading')}};
 img.onerror=()=>{if(VL[VI]&&VL[VI].dataset.view===id){vel('vstage').classList.remove('loading');vel('vstage').classList.add('failed')}};
 img.removeAttribute('src');img.src='/img/'+id+'.jpg';vel('vopen').href='/photo/'+id;
 vel('vcount').textContent=(VI+1)+' / '+VL.length;vel('vdate').textContent='';vel('vfile').textContent='';vel('vboxes').innerHTML='';vfaces();
 vel('vdel').style.display='none';fselUpd();favBtn(vel('vstar'),!!VL[VI].querySelector('.pstar.on'));vboxes(id);
 for(const k of [VI+1,VI-1,VI+2])if(VL[k])new Image().src='/img/'+VL[k].dataset.view+'.jpg'}  // ready before you get there
// the face boxes: click = open that person, right-click = name / confirm / remove / delete the face
// a face box's colour: named and confirmed (green), named by a guess (amber), a group without a name (white),
// in no group (white, dashed)
function boxKind(pid,named,conf){return !pid?'none':!named?'unnamed':conf?'named':'guess'}
const BOXTIP={named:'Named, confirmed by you',guess:'Named by Whoto’s guess: confirm it if it’s right',unnamed:'A group without a name',none:'Not in any group yet'};
function vboxes(id){fetch('/api/photo/'+id).then(r=>r.json()).then(j=>{if(VL[VI]&&VL[VI].dataset.view!==id)return;favBtn(vel('vstar'),!!j.favorite);{const a=j.albums||[],b=vel('valb');b.classList.toggle('on',!!a.length);b.title=a.length?a.map(x=>x[1]).join('\n'):'Add to album (B)'}
  vel('vdate').textContent=[j.about?txt(j.about):j.taken||'',j.place,j.caption&&'“'+j.caption+'”'].filter(Boolean).join(' · ');vel('vdate').title=j.caption||'';vel('vfile').textContent=j.file;vel('vfile').title=j.path;
  const del=vel('vdel');del.style.display=j.faces.length?'':'none';
  del.textContent=j.faces.length>1?'Delete all '+j.faces.length+' faces':'Delete the face';
  const b=vel('vboxes');b.innerHTML='';for(const f of j.faces){const a=document.createElement('a');a.className='box '+boxKind(f.pid,f.pid&&f.name!=='Unnamed',f.conf);
   a.style.cssText=`left:${f.x1*100}%;top:${f.y1*100}%;width:${(f.x2-f.x1)*100}%;height:${(f.y2-f.y1)*100}%`;
   a.href=f.pid?'/p/'+f.pid:'/unsorted';a.title=BOXTIP[boxKind(f.pid,f.pid&&f.name!=='Unnamed',f.conf)]+' · click to select · right-click for options';
   Object.assign(a.dataset,{fid:f.id,pid:f.pid||'',name:f.pid&&f.name!=='Unnamed'?f.name:'',conf:f.conf?'1':'0'});
   const s=document.createElement('span');s.textContent=(f.name||'?')+(f.conf?' ✓':'');a.appendChild(s);b.appendChild(a)}
  fselUpd()})}
function vstep(d){const j=VI+d;if(j>=0&&j<VL.length){VI=j;vshow();return}
 if(INF&&INF.can(d)){const cur=VL[VI];INF.more(d).then(()=>{VL=[...document.querySelectorAll('[data-view]')];VI=VL.indexOf(cur);
  const k=VI+d;if(VI>=0&&k>=0&&k<VL.length){VI=k;vshow()}});return}
 const pg=document.querySelector('[data-pg="'+(d>0?'next':'prev')+'"]');
 if(pg)location.href=pg.href+'&view='+(d>0?'first':'last')}
document.addEventListener('click',e=>{const a=e.target.closest('[data-view]');if(!a||e.target.closest('.trb')||e.ctrlKey||e.metaKey||e.shiftKey||e.button)return;
 e.preventDefault();e.stopPropagation();vopen([...document.querySelectorAll('[data-view]')].indexOf(a))},true);
document.addEventListener('keydown',e=>{if(VI<0||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||document.querySelector('.pmodal'))return;
 if(e.key==='ArrowRight'){vstep(1);e.preventDefault()}else if(e.key==='ArrowLeft'){vstep(-1);e.preventDefault()}
 else if(e.key==='Escape'){if(FSEL||fselIds(vel('vstage')).length)fselMode(false);else vclose()}
 else if((e.key==='e'||e.key==='E')&&!e.ctrlKey&&!e.metaKey){e.preventDefault();metaEdit([VL[VI].dataset.view])}
 else if((e.key==='b'||e.key==='B')&&!e.ctrlKey&&!e.metaKey&&!TRP()){e.preventDefault();albPick([VL[VI].dataset.view])}
 else if((e.key==='n'||e.key==='N')&&!e.ctrlKey&&!e.metaKey){VFACES=!VFACES;vfaces()}
 else if((e.key==='a'||e.key==='A')&&!e.ctrlKey&&!e.metaKey)drawFace(vel('vstage'))
 else if((e.key==='o'||e.key==='O')&&!e.ctrlKey&&!e.metaKey)reveal(VL[VI].dataset.view,vel('vreveal'))
 else if(e.key==='Delete'&&fselIds(vel('vstage')).length)fselDel(false)
 else if((e.key==='+'||e.key==='=')&&!e.ctrlKey)zstep(vel('vstage'),1.5);else if(e.key==='-'&&!e.ctrlKey)zstep(vel('vstage'),1/1.5)
 else if(e.key==='0'&&!e.ctrlKey)zreset(vel('vstage'))});
