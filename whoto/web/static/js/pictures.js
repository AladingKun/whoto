// remove every face in a photo (strangers): they aren't used for grouping and don't come back on a rescan
// a group's picture: ✎ shows their clearest faces to pick from; right-click a face: "Use as … picture"
async function setCover(pid,fid,img){const j=await apiq('/api/person/'+pid+'/cover',{face:fid});if(!j)return false;
 (img?[img]:document.querySelectorAll('#pcover')).forEach(e=>e.src='/face/'+fid+'.jpg');
 const t=document.getElementById('toast');t.textContent=j.label;t.style.display='block';clearTimeout(t._t);t._t=setTimeout(()=>{t.style.display='none'},2500);return true}
async function coverPick(pid,el){const img=el.parentNode.querySelector('img');let off=0;
 const m=document.createElement('div');m.className='pmodal';
 m.innerHTML='<div class="pbox cbox"><div class="ptitle">Pick a picture</div><div class="cpick"></div>'+
  '<div class="bar" style="margin:12px 0 0"><span class="muted cinfo"></span><span class="sp" style="flex:1"></span><button class="cmore">More faces</button><button class="ccancel">Cancel</button></div></div>';
 document.body.appendChild(m);const grid=m.querySelector('.cpick'),close=()=>{m.remove();removeEventListener('keydown',key,true)};
 const key=e=>{if(e.key==='Escape'){e.stopImmediatePropagation();close()}};addEventListener('keydown',key,true);
 m.addEventListener('mousedown',e=>{if(e.target===m)close()});m.querySelector('.ccancel').onclick=close;
 const load=async()=>{const j=await (await fetch('/api/person/'+pid+'/faces?n=24&offset='+off)).json();
  m.querySelector('.ptitle').textContent='Pick a picture for '+(j.name==='a group'?'this group':j.name);
  if(!j.ids.length&&off){off=0;return load()}  // past the end: start again from the clearest
  const cur=parseInt(img.src.split('/face/')[1]);
  grid.innerHTML=j.ids.map(i=>`<img src="/face/${i}.jpg" data-f="${i}" class="${i===cur?'cur':''}" title="Use this face">`).join('');
  m.querySelector('.cinfo').textContent=j.total>24?`Faces ${off+1}–${off+j.ids.length} of ${j.total.toLocaleString()} (clearest first)`:'';
  m.querySelector('.cmore').style.display=j.total>24?'':'none'};
 m.querySelector('.cmore').onclick=()=>{off+=24;load()};
 grid.addEventListener('click',async e=>{const f=e.target.closest('[data-f]');if(f&&await setCover(pid,+f.dataset.f,img))close()});
 load()}
// right-click a face on Review faces: use it as the picture
document.addEventListener('contextmenu',e=>{const f=e.target.closest('.faces[data-pid] .face[data-id]');if(!f)return;e.preventDefault();fmenuClose();
 const m=document.createElement('div');m.id='fmenu';m.className='fmenu';m.innerHTML='<div class="fmi" data-a="cover">Use as their picture</div>';
 document.body.appendChild(m);m.style.left=Math.min(e.clientX,innerWidth-m.offsetWidth-8)+'px';m.style.top=Math.min(e.clientY,innerHeight-m.offsetHeight-8)+'px';
 m.addEventListener('click',()=>{fmenuClose();setCover(+f.closest('.faces').dataset.pid,+f.dataset.id)})});
// deleting every face of a group (strangers) is a big step: it always asks first, and goes ahead only on the
// red button (Cancel has the keyboard focus, so a stray Enter cancels)
function delConfirm(title,n,payload,after){const m=document.createElement('div');m.className='pmodal';
 m.innerHTML=`<div class="pbox dbox"><div class="ptitle">${esc(title)}</div>`+
  `<p>These faces are removed from Whoto: they disappear from People, aren't used for grouping, and rescanning doesn't bring them back. Your photos are not touched.</p>`+
  `<p class="muted">Only for strangers or groups that aren't real people. To keep the faces but drop the group, use “Break up group” instead.</p>`+
  `<p class="muted">↶ Undo can bring them back, until the groups are updated or new photos are scanned.</p>`+
  `<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button>`+
  `<button class="dyes">Delete ${n.toLocaleString()} face${n===1?'':'s'}</button></div></div>`;
 document.body.appendChild(m);const yes=m.querySelector('.dyes'),no=m.querySelector('.cno');
 const close=()=>{m.remove();removeEventListener('keydown',key,true)},key=e=>{if(e.key==='Escape'){e.stopImmediatePropagation();close()}};
 addEventListener('keydown',key,true);m.addEventListener('mousedown',e=>{if(e.target===m)close()});no.onclick=close;
 yes.onclick=async()=>{yes.disabled=true;no.disabled=true;yes.textContent='Deleting…';const j=await apiq('/api/faces/delete',Object.assign({expect:n},payload));
  close();if(!j)return;if(j.go&&!payload.persons){try{sessionStorage.setItem('toast',j.label)}catch(e){}goAway(j.go)}else{undoShow(j.label);refresh(j.label)}};
 setTimeout(()=>no.focus(),0)}
function delGroup(pid,who,n){delConfirm('Delete all '+n.toLocaleString()+' faces of '+who+'?',n,{person:pid})}
