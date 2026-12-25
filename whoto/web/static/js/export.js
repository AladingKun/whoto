// Export: one folder per person (or just a list), or chosen photos (photos: their numbers) into one folder
function exportDlg(pids,who,photos){const m=document.createElement('div');m.className='pmodal';let busy=false,last='';
 try{last=localStorage.getItem('exportPath')||''}catch(e){}
 m.innerHTML=`<div class="pbox ebox"><div class="ptitle">${photos?"Copy "+esc(who)+" to a folder":"Export "+esc(who)}</div><p class="muted ecount">Counting…</p>`+
  `<label class="elbl">Folder to put them in<input type="text" class="epath" placeholder="for example D:&#92;${photos?"Best photos":"People"}" autocomplete="off" spellcheck="false"></label>`+
  `<div class="emodes"><label><input type="radio" name="em" value="copy" checked><span><b>Copy the photos</b><i>${photos?'Takes as much space as the photos.':'A folder per person with copies of their photos. Takes as much space as the photos.'}</i></span></label>`+
  `<label><input type="radio" name="em" value="hardlink"><span><b>Link the photos (no extra space)</b><i>Looks the same as copies but takes no space. Only works on the same drive as your photos.</i></span></label>`+
  `<label${photos?' hidden':''}><input type="radio" name="em" value="csv"><span><b>Just a list</b><i>people.csv: every person and their photos, to open in Excel.</i></span></label></div>`+
  `<p class="muted" style="font-size:13px;margin:6px 0 0">Your photos aren't moved or changed. ${photos?'':"Exporting again only adds what's new."}</p>`+
  `<div class="ejob" style="display:none"><div class="sjtext"></div><div class="prog"><i></i></div></div>`+
  `<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Close</button><button class="ereveal" style="display:none">Show in folder</button>`+
  `<button class="estop" style="display:none">Stop</button><button class="pri eyes">${photos?'Copy':'Export'}</button></div></div>`;
 document.body.appendChild(m);const q=x=>m.querySelector(x);q('.epath').value=last;
 const close=()=>{m.remove();removeEventListener('keydown',key,true)},key=e=>{if(e.key==='Escape'&&!busy){e.stopImmediatePropagation();close()}};
 addEventListener('keydown',key,true);m.addEventListener('mousedown',e=>{if(e.target===m&&!busy)close()});q('.cno').onclick=close;
 if(photos)q('.ecount').remove();else fetch('/api/export/count'+(pids?'?persons='+pids.join(','):'')).then(r=>r.json()).then(c=>{q('.ecount').textContent=
  c.people.toLocaleString()+(c.people===1?' person':' people')+' · '+c.photos.toLocaleString()+(c.people>1?' photos in all (a photo of 3 people goes in all 3 folders)':' photos')+' · '+(c.bytes/1e9).toFixed(1)+' GB as copies'});
 q('.epath').addEventListener('keydown',e=>{if(e.key==='Enter')q('.eyes').click()});
 const poll=async()=>{let j;try{j=await (await fetch('/api/export/status')).json()}catch(e){setTimeout(poll,1500);return}
  q('.ejob').style.display='';const t=q('.ejob .sjtext');t.textContent=j.text;t.classList.toggle('warn',j.state==='error');
  q('.ejob .prog i').style.width=(j.total?Math.round(100*j.done/j.total):(j.state==='running'?3:100))+'%';
  if(j.state==='running'){setTimeout(poll,700);return}
  busy=false;q('.estop').style.display='none';const y=q('.eyes');y.style.display='';y.disabled=false;y.textContent=photos?'Copy again':'Export again';
  if(j.state!=='error')q('.ereveal').style.display=''};
 q('.estop').onclick=()=>apiq('/api/export/stop',{});q('.ereveal').onclick=()=>apiq('/api/export/reveal',{});
 q('.eyes').onclick=async()=>{const path=q('.epath').value.trim();if(!path){q('.epath').focus();return}
  const y=q('.eyes');y.disabled=true;const j=await apiq('/api/export',{path,mode:q('input[name=em]:checked').value,persons:pids,photos});
  if(!j){y.disabled=false;return}try{localStorage.setItem('exportPath',path)}catch(e){}
  busy=true;y.style.display='none';q('.estop').style.display='';q('.ereveal').style.display='none';poll()};
 setTimeout(()=>q('.epath').focus(),0)}
