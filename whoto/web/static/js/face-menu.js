// ---- right-click a face box (in the photo viewer or on a photo page)
let VDIRTY=false;const VED=new Set();  // photos whose faces were changed in the viewer
function fmenuClose(){const m=document.getElementById('fmenu');if(m){m.remove();return true}return false}
document.addEventListener('contextmenu',e=>{const b=e.target.closest('.box[data-fid]');fmenuClose();if(!b)return;e.preventDefault();
 const fid=+b.dataset.fid,pid=b.dataset.pid?+b.dataset.pid:null,name=b.dataset.name||'',who=name||'this group';
 const items=[[name?'Name this face… (not '+name+')':(pid?'Name this face…':'Who is this? Name this face…'),'name']];
 if(pid&&b.dataset.conf!=='1')items.push(['✓ Yes, this is '+who,'confirm']);
 if(pid)items.push(['Open '+who,'open'],['Use as '+(name?name+'\'s':'the group\'s')+' picture','cover'],['Remove from '+who,'remove']);
 items.push(['Delete this face','delete']);
 const st=b.closest('[data-zoom]'),nb=st?st.querySelectorAll('.box[data-fid]').length:0;
 const phid=st&&(st.id==='vstage'?(VI>=0&&VL[VI].dataset.view):st.dataset.id);
 const np=st?st.querySelectorAll('.box.picked[data-fid]').length:0;
 if(np){items.push(['✓ Accept Whoto’s names for the '+(np===1?'selected face':np+' selected faces'),'accsel'],['Name the '+(np===1?'selected face…':np+' selected faces…'),'namesel'],
   ['Delete the '+(np===1?'selected face':np+' selected faces'),'delsel']);if(nb>np)items.push(['Keep selected, delete the other '+(nb-np),'delkeep'])}
 if(nb>1&&phid&&!np)items.push(['Delete all '+nb+' faces in this photo','delall']);
 const m=document.createElement('div');m.id='fmenu';m.className='fmenu';
 m.innerHTML=items.map(([t,a])=>`<div class="fmi${a.startsWith('del')?' danger':''}" data-a="${a}">${esc(t)}</div>`).join('')+
  '<div class="fmhint">Naming confirms this face. Delete: not a face, or one Whoto shouldn\'t use.</div>';
 document.body.appendChild(m);
 m.style.left=Math.max(4,Math.min(e.clientX,innerWidth-m.offsetWidth-8))+'px';m.style.top=Math.max(4,Math.min(e.clientY,innerHeight-m.offsetHeight-8))+'px';
 m.addEventListener('click',ev=>{const it=ev.target.closest('.fmi');if(!it)return;fmenuClose();
  const a=it.dataset.a;if(a==='delall')delPhotoFaces(phid);else if(a==='pick'){b.classList.toggle('picked');fselUpd()}
  else if(a==='cover')setCover(pid,fid);else if(a==='delsel')fselDel(false);else if(a==='namesel')fselName();
  else if(a==='accsel'){const ids=fselIds(st);apiq('/api/faces/accept',{ids}).then(r=>{if(r){fselClear();afterFace(r.label)}})}else if(a==='delkeep')fselDel(true);else faceAct(a,fid,pid)})},true);
document.addEventListener('mousedown',e=>{if(!e.target.closest('#fmenu'))fmenuClose()});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&fmenuClose())e.stopImmediatePropagation()},true);
// face changes without reloading the page: the Undo button says what was done; cards fade out where they are
function setUndo(label){const b=document.getElementById('undo');if(!b||!label)return;b.hidden=false;b.title='Undo: '+label+' (Ctrl+Z)';
 const l=b.querySelector('.ulbl');if(l)l.textContent=label}
function dropEls(els){els=els.filter(e=>e&&e.isConnected);for(const e of els)e.classList.add('gone');
 window.DROPPED=(window.DROPPED||0)+els.filter(e=>e.dataset.view&&!e.closest('.face')).length;
 setTimeout(()=>{for(const e of els)e.remove();const g=document.querySelector('.faces');  // a page of faces emptied: the next ones
  if(els.length&&g&&!g.querySelector('.face'))refresh();else if(INF)INF.check()},200)}
async function selAct(url,body){const j=await apiq(url,body);if(!j)return;if(j.go){location.href=j.go;return}
 dropEls([...document.querySelectorAll('.face.sel')]);sel.clear();upd();setUndo(j.label);utoast(j.label||'Done')}
// (ask: some of the photos are your favourites; the same again with sure when you say yes)
async function apiq(url,body){let j;try{j=await(await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})})).json()}catch(e){j={error:'Whoto isn’t running'}}
 if(j.ask)return await askGo(j.ask)?apiq(url,{...body,sure:true}):null;
 setStep(j);if(j.error){if(j.stale){ntoast(j.error,6000);refresh()}else toast(j.error);return null}PEOPLE=null;return j}
// the newest change, as the server said: Undo sends it along, so it never takes back something done in another tab
function setStep(j){const u=document.getElementById('undo');if(u&&j&&typeof j.step==='string')u.dataset.step=j.step}
const undoStep=()=>{const u=document.getElementById('undo');return{step:u&&!u.hidden&&u.dataset.step||null}};
async function faceAct(a,fid,pid){let r=null;
 if(a==='open'){location.href='/p/'+pid;return}
 if(a==='name'){const p=await pickPerson('Who is this?',{exclude:pid});if(!p)return;r=await apiq('/api/faces/assign',{ids:[fid],name:p.name})}
 else if(a==='confirm'){r=await apiq('/api/faces/confirm',{ids:[fid],person:pid});if(r&&VI<0)await okPop([fid])}
 else if(a==='remove')r=await apiq('/api/faces/remove',{ids:[fid],person:pid});
 else if(a==='delete')r=await apiq('/api/faces/delete',{ids:[fid]});
 if(!r)return;
 if(VI<0&&a!=='confirm'){dropEls([...document.querySelectorAll('.face[data-id="'+fid+'"]')]);setUndo(r.label);utoast(r.label||'Done')}
 else afterFace(r.label||'Done')}
// in the viewer: redraw its boxes and offer Undo; on a page: reload it
function afterFace(msg){if(VI>=0){VDIRTY=true;VED.add(VL[VI].dataset.view);setUndo(msg);vboxes(VL[VI].dataset.view);utoast(msg)}
 else{refresh(msg)}}
function utoast(msg){const e=document.getElementById('toast');e.innerHTML=esc(msg)+' · <a href="#" onclick="undoQ();return false"><u>Undo</u></a>';
 e.style.display='block';clearTimeout(e._t);e._t=setTimeout(()=>{e.style.display='none'},7000)}
async function undoQ(){const j=await apiq('/api/undo',undoStep());if(!j)return;
 if(VI>=0){VMETA=true;vboxes(VL[VI].dataset.view);const e=document.getElementById('toast');e.textContent=j.msg;clearTimeout(e._t);e._t=setTimeout(()=>{e.style.display='none'},3000)}
 else refresh(j.msg,{back:true})}
