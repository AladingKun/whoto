// Folders page: scan in the background and show how far it got
let SCANT=null;
async function scanPoll(){let j;try{j=await (await fetch('/api/folders/status')).json()}catch(e){return}
 const box=document.getElementById('scanjob');if(!box)return;
 if(j.state==='idle'){box.style.display='none';return}
 box.style.display='';box.className='scanjob '+j.state;box.querySelector('.sjtext').textContent=(j.state==='running'&&j.folders.length?j.folders.join(', ')+': ':'')+txt(j.text);
 box.querySelector('.prog i').style.width=(j.total?Math.round(100*j.done/j.total):(j.state==='running'?8:100))+'%';
 box.querySelector('.sjstop').style.display=j.state==='running'?'':'none';
 document.querySelectorAll('.fact button.pri,.addf button,[onclick^="scanFolders"]').forEach(b=>b.disabled=j.state==='running');
 clearTimeout(SCANT);if(j.state==='running')SCANT=setTimeout(scanPoll,1000);
 else if(box.dataset.was==='running'){refresh(j.text)}
 box.dataset.was=j.state}
async function scanFolders(list){const j=await apiq('/api/folders/scan',list?{folders:list}:{});if(j){document.getElementById('scanjob').dataset.was='running';scanPoll()}}
async function putBack(b){  // a backup to put back at the next start (null: cancel that)
 if(b&&!confirm('Put back the backup from '+b.dataset.time+'?\n\nEverything you did after it is replaced by the library as it was then. '+
  'The library as it is now is saved as a backup first, so you can come back to it.\n\nIt happens the next time Whoto starts.'))return;
 const j=await apiq('/api/backup/putback',b?{name:b.dataset.name}:{cancel:1});if(!j)return;
 refresh(j.msg)}
async function pickFolder(b){b.disabled=true;let j;try{j=await apiq('/api/folders/pick',{})}finally{b.disabled=false}
 if(j&&j.path){document.getElementById('newfolder').value=j.path;addFolder()}}
async function addFolder(){const i=document.getElementById('newfolder');if(!i.value.trim()){i.focus();return}
 const j=await apiq('/api/folders/scan',{path:i.value});if(!j)return;
 if(document.querySelector('.welcome')){refresh();jobsSoon();return}  // the first start: show step 2 with the scan's progress
 i.value='';document.getElementById('scanjob').dataset.was='running';scanPoll()}
async function stopScan(){await apiq('/api/folders/stop',{});scanPoll()}
function fullRescan(n,mins,finder){const m=document.createElement('div');m.className='pmodal';
 m.innerHTML=`<div class="pbox dbox"><div class="ptitle">Full rescan: read all ${n.toLocaleString()} photos again?</div>`+
  `<p>Every photo is read again with the <b>${esc(finder)}</b> face finder, also photos scanned before. It takes about ${mins} minutes; `+
  `you can keep using Whoto, and Stop keeps what's done.</p><ul>`+
  `<li><b>Faces of people you named, and faces you confirmed, keep their names</b>, also if the finder doesn't find them this time.</li>`+
  `<li>Faces you deleted can come back.</li><li>Faces not found again that nobody named go; new faces are added and sorted into groups at the end.</li></ul>`+
  `<p class="muted">A backup of the library is saved first (Folders, Backups). Undo can't undo a rescan.</p>`+
  `<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="pri dyes">Read all ${n.toLocaleString()} photos again</button></div></div>`;
 document.body.appendChild(m);const close=()=>m.remove();m.addEventListener('mousedown',e=>{if(e.target===m)close()});m.querySelector('.cno').onclick=close;
 m.querySelector('.dyes').onclick=async()=>{close();const j=await apiq('/api/folders/scan',{full:1,expect:n});if(j){document.getElementById('scanjob').dataset.was='running';scanPoll()}}}
function revealFolder(p){apiq('/api/folder/reveal',{path:p})}
function removeFolder(p,n){const m=document.createElement('div');m.className='pmodal';
 m.innerHTML=`<div class="pbox dbox"><div class="ptitle">Take this folder out of Whoto?</div><p><b>${esc(p)}</b></p>`+
  `<p>Its ${n.toLocaleString()} photos and all their faces leave the library, including names and confirmations of those faces. `+
  `<b>The files on disk aren't touched.</b> Adding the folder again later scans it from the start.</p>`+
  `<p class="muted">This can't be undone with ↶ Undo.</p><label>Type <b>remove</b> to confirm<input type="text" autocomplete="off" spellcheck="false"></label>`+
  `<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="dyes" disabled>Take out ${n.toLocaleString()} photos</button></div></div>`;
 document.body.appendChild(m);const inp=m.querySelector('input'),yes=m.querySelector('.dyes'),close=()=>m.remove();
 m.addEventListener('mousedown',e=>{if(e.target===m)close()});m.querySelector('.cno').onclick=close;
 inp.addEventListener('keydown',e=>{if(e.key==='Escape')close();if(e.key==='Enter'&&!yes.disabled)yes.click()});
 inp.addEventListener('input',()=>{yes.disabled=inp.value.trim().toLowerCase()!=='remove'});
 yes.onclick=async()=>{yes.disabled=true;yes.textContent='Saving a backup first… (about a minute)';const j=await apiq('/api/folders/remove',{path:p,expect:n});close();
  if(j){refresh(j.label)}};setTimeout(()=>inp.focus(),0)}
// a small window that asks for something typed; go(value) returns true to close it
function askBox(html,btn,o={}){const m=document.createElement('div');m.className='pmodal';
 m.innerHTML=`<div class="pbox dbox">${html}<input type="text" autocomplete="off" spellcheck="false" placeholder="${esc(o.hint||'')}">`+
  `<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="pri dyes${o.word?'':' okb'}">${btn}</button></div></div>`;
 document.body.appendChild(m);const inp=m.querySelector('input'),yes=m.querySelector('.dyes'),close=()=>m.remove();
 const ok=()=>o.word?inp.value.trim().toLowerCase()===o.word:!!inp.value.trim(),upd=()=>{yes.disabled=!ok()};upd();
 m.addEventListener('mousedown',e=>{if(e.target===m)close()});m.querySelector('.cno').onclick=close;inp.addEventListener('input',upd);
 inp.addEventListener('keydown',e=>{if(e.key==='Escape')close();if(e.key==='Enter'&&!yes.disabled)yes.click()});
 yes.onclick=async()=>{const t=yes.textContent;yes.disabled=true;yes.textContent='Saving a backup first… (about a minute)';
  if(await o.go(inp.value.trim()))close();else{yes.textContent=t;upd()}};setTimeout(()=>inp.focus(),0)}
// a folder that moved, or whose drive has another letter: its photos keep everything
function moveFolder(p){askBox(`<div class="ptitle">Where is this folder now?</div><p><b class="notr">${esc(p)}</b></p>`+
  `<p>Whoto checks that the photos are there, then changes where it looks for them. Names, confirmations and everything else stay.</p>`,'Move it',{hint:'F:\\Photos',
  go:async to=>{const j=await apiq('/api/folders/relocate',{path:p,to});if(!j)return false;try{sessionStorage.setItem('toast',j.label)}catch(e){}
   await apiq('/api/folders/scan',{folders:[j.path]});refresh();jobsSoon();return true}})}
// missing photos
async function missScan(b){b.disabled=true;const j=await apiq('/api/folders/scan',{});if(j)location.href='/folders';else b.disabled=false}
function forgetMissing(n,folder){askBox(`<div class="ptitle">Remove missing photos for good?</div>${folder?`<p><b class="notr">${esc(folder)}</b></p>`:''}`+
  `<p>${n.toLocaleString()} photos leave Whoto, with their faces, names and confirmations. If the files are on a drive that isn’t connected, connect it and scan again instead.</p>`+
  `<p class="muted">A backup is saved first. ↶ Undo can’t bring them back.</p><p>Type <b>remove</b> to confirm</p>`,'Remove for good',{word:'remove',
  go:async()=>{const j=await apiq('/api/missing/forget',{expect:n,folder});if(!j)return false;refresh(j.label);return true}})}
// Backups
async function backupNow(b){b.disabled=true;const t=b.innerHTML;b.textContent='Saving… (a minute)';const j=await apiq('/api/backup',{});b.disabled=false;b.innerHTML=t;
 if(j){refresh(j.label)}}
