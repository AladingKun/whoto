// one photo: look again, more closely, for faces the scan missed
async function findFaces(phid,btn){const lbl=btn&&btn.innerHTML;if(btn){btn.disabled=true;btn.textContent='Looking…'}
 const j=await apiq('/api/photo/'+phid+'/findfaces',{});if(btn){btn.disabled=false;btn.innerHTML=lbl}
 if(!j)return;if(j.n)afterAdd(j.label);else ntoast(j.label,6000)}
// add a face by hand: drag a box around it on the photo, then say who it is
function drawFace(st){if(!st||st.querySelector('.drawlayer'))return;
 const L=document.createElement('div');L.className='drawlayer';L.innerHTML='<div class="drawhint">Drag a box around the face · Esc to cancel</div>';st.appendChild(L);
 let sx=0,sy=0,box=null;
 const pos=e=>{const r=st.getBoundingClientRect();return [Math.min(1,Math.max(0,(e.clientX-r.left)/r.width)),Math.min(1,Math.max(0,(e.clientY-r.top)/r.height))]};
 const key=e=>{if(e.key==='Escape'){e.stopImmediatePropagation();end()}},end=()=>{L.remove();removeEventListener('keydown',key,true)};
 addEventListener('keydown',key,true);
 for(const t of ['click','dblclick','contextmenu'])L.addEventListener(t,e=>{e.stopPropagation();if(t!=='click')e.preventDefault()});
 L.addEventListener('pointerdown',e=>{if(e.button!==0)return;e.preventDefault();e.stopPropagation();[sx,sy]=pos(e);
  L.querySelectorAll('.box').forEach(b=>b.remove());box=document.createElement('div');box.className='box drawing';L.appendChild(box);L.setPointerCapture(e.pointerId)});
 L.addEventListener('pointermove',e=>{if(!box)return;const [x,y]=pos(e);
  Object.assign(box.style,{left:Math.min(sx,x)*100+'%',top:Math.min(sy,y)*100+'%',width:Math.abs(x-sx)*100+'%',height:Math.abs(y-sy)*100+'%'})});
 L.addEventListener('pointerup',async e=>{if(!box)return;const [x,y]=pos(e);box=null;
  if(Math.abs(x-sx)<0.008||Math.abs(y-sy)<0.008){L.querySelectorAll('.box').forEach(b=>b.remove());return}
  const p=await pickPerson('Who is this?');if(!p){L.querySelectorAll('.box').forEach(b=>b.remove());return}
  const ph=st.id==='vstage'?VL[VI].dataset.view:st.dataset.id;end();
  const j=await apiq('/api/photo/'+ph+'/addface',{box:[sx,sy,x,y],name:p.name});if(j)afterAdd(j.label)})}
