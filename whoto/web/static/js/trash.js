// ---- Trash (trash.py): photos wait there before they're deleted from disk
const TRP=()=>location.pathname==='/trash';
// into Trash: hidden at once, and Undo brings them back
async function trAdd(ids){ids=ids.map(Number);const j=await apiq('/api/trash/add',{ids});if(!j)return;const s=new Set(ids.map(String)),els=[...document.querySelectorAll('.photos>[data-view]')].filter(e=>s.has(e.dataset.view));
 if(VI>=0){VMETA=true;const at=VI;VL=VL.filter(e=>!s.has(e.dataset.view));dropEls(els);undoShow(j.label);utoast(j.label);if(!VL.length)return vclose();VI=Math.min(at,VL.length-1);vshow();return}
 if(document.getElementById('ptrash')){try{sessionStorage.setItem('toast',j.label)}catch(e){}const n=document.getElementById('pnext');if(n&&!n.disabled&&n.offsetParent)n.click();else if(history.length>1)history.back();else location.href='/photos';return}
 psClear();dropEls(els);await new Promise(r=>setTimeout(r,MOTION()?220:0));await refresh();utoast(j.label)}
// out of Trash. ids null: all of them
async function trBack(ids,expect){const j=await apiq('/api/trash/restore',ids?{ids:ids.map(Number)}:{expect});if(!j)return;psClear();if(VI>=0)vclose(true);await refresh();utoast(j.label)}
// from Trash off the disk: says what will happen first
async function trDelete(ids,expect){const what=ids?{ids:ids.map(Number)}:{expect},c=await apiq('/api/trash/check',what);if(!c)return;const N=n=>n.toLocaleString()+' photo'+(n===1?'':'s'),size=c.bytes>=1e9?(c.bytes/1e9).toFixed(1)+' GB':Math.max(1,Math.round(c.bytes/1e6))+' MB',bin=c.n-c.nobin;
 const m=document.createElement('div');m.className='pmodal';m.innerHTML='<div class="pbox dbox" role="alertdialog" aria-label="Delete from disk"><div class="ptitle">Delete '+N(c.n)+' from your disk?</div>'+
  (bin?'<p>'+(c.nobin?'To the Recycle Bin: '+N(bin)+'.':'They go to the Recycle Bin.')+' <span>You can get them back from there until it’s emptied.</span></p>':'')+
  (c.stars?'<p class="trfav"><b>'+(c.stars===1?'1 of these photos is in your Favourites.':c.stars.toLocaleString()+' of these photos are in your Favourites.')+'</b></p>':'')+(c.inalbums?'<p class="trfav"><b>'+(c.inalbums===1?'1 of these photos is in an album.':c.inalbums.toLocaleString()+' of these photos are in albums.')+'</b></p>':'')+(c.favs?'<p class="trfav"><b>'+N(c.favs)+' with your favourites:</b> <span class="notr">'+c.who.map(esc).join(', ')+'</span></p>':'')+
  (c.nobin?'<label class="trnb"><input type="checkbox"><span><b>Also delete '+N(c.nobin)+' for good.</b> <span>There’s no Recycle Bin on their drive, so this can’t be undone:</span> <span class="notr">'+c.drives.map(esc).join(', ')+'</span></span></label>':'')+
  '<p class="muted">Whoto forgets these photos too, with their names and faces. Undo can’t bring them back.</p><div class="bar" style="margin:14px 0 0;justify-content:flex-end"><span class="muted notr" style="margin-right:auto">'+size+'</span><button class="cno">Cancel</button><button class="dyes"></button></div></div>';
 document.body.append(m);const yes=m.querySelector('.dyes'),no=m.querySelector('.cno'),tick=m.querySelector('.trnb input'),count=()=>bin+(tick&&tick.checked?c.nobin:0),upd=()=>{yes.disabled=!count();yes.textContent=count()?'Delete '+N(count()):'Delete'};upd();if(tick)tick.onchange=upd;
 const close=()=>{m.remove();removeEventListener('keydown',key,true)},key=e=>{if(e.key==='Escape'){e.stopImmediatePropagation();close()}};addEventListener('keydown',key,true);m.addEventListener('mousedown',e=>{if(e.target===m)close()});no.onclick=close;
 yes.onclick=async()=>{yes.disabled=true;const j=await apiq('/api/trash/delete',{...what,expect:c.n,forever:!!(tick&&tick.checked)});close();if(!j)return;psClear();if(VI>=0)vclose(true);await refresh();jobsSoon()};no.focus()}
let TRT=0;async function trPoll(){clearTimeout(TRT);const b=document.getElementById('trjob');if(!b)return;let j;try{j=await(await fetch('/api/trash/status')).json()}catch(e){TRT=setTimeout(trPoll,1500);return}
 if(j.state!=='running'){await refresh();ntoast(j.text,6000);return}b.querySelector('.sjtext').textContent=j.text;b.querySelector('.prog i').style.width=(j.total?100*j.done/j.total:0)+'%';TRT=setTimeout(trPoll,500)}
// the Delete key: the selected photos, or the one that's open (picked faces come first: viewer.js, photo-page.js)
document.addEventListener('keydown',e=>{if(e.key!=='Delete'||e.ctrlKey||e.metaKey||e.altKey||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||document.querySelector('.pmodal,#fmenu'))return;
 if(VI>=0){if(fselIds(vel('vstage')).length)return;const id=VL[VI].dataset.view;e.preventDefault();TRP()?trDelete([id]):trAdd([id])}
 else if(PSEL.size){e.preventDefault();TRP()?trDelete([...PSEL]):trAdd([...PSEL])}
 else{const st=document.querySelector('.stage[data-zoom]');if(st&&document.getElementById('ptrash')&&!fselIds(st).length){e.preventDefault();trAdd([st.dataset.id])}}});
