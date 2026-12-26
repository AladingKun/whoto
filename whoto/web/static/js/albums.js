// ---- albums (web/albums.py): making and changing them, the window that puts photos into them, and choosing photos for one
const SVG_ALB='<svg class="ic" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="8" width="18" height="13" rx="2"/><path d="M5.5 4.8h13M8 1.8h8"/></svg>';
const NPH=n=>n.toLocaleString()+' photo'+(n===1?'':'s');
// the album this page is: {album, name, kind, pinned, n, about}, or null
const ALBP=()=>{const h=document.querySelector('.albh');return h?h.dataset:null},ALBM=()=>{const a=ALBP();return a&&a.kind==='manual'?a:null};
const albGo=(a,label)=>{try{if(label)sessionStorage.setItem('toast',label)}catch(e){}location.href=a?'/album/'+a:'/albums'};
// its name and description: a new one (ids: photos to start with), or to change one (a: its card or page)
function albForm(a,ids,smart){const[m,close]=fBox('<div class="ptitle">'+(a?'Name and description':smart?'Save as smart album':'Create album')+'</div>'+(smart?'<p class="albr"><span>'+smart.words.map(w=>'<b>'+w+'</b>').join(' · ')+'</span></p><p class="muted">'+NPH(smart.n)+' now. New photos that fit come in by themselves.</p>':'')+(ids&&ids.length?'<p class="muted">With '+NPH(ids.length)+'</p>':'')+
  '<label>Name<input type="text" class="aname" maxlength="120" autocomplete="off" spellcheck="false" placeholder="For example “Family holidays”"></label><label>Description (optional)<textarea class="aabout" rows="3" maxlength="2000"></textarea></label>'+
  (a?'':'<label class="acheck"><input type="checkbox" class="apin"><span>Pin it to the menu</span></label>')+'<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="pri ayes">'+(a?'Save':'Create')+'</button></div>','plain');
 const q=x=>m.querySelector(x),name=q('.aname'),yes=q('.ayes'),upd=()=>{yes.disabled=!name.value.trim()};if(a){name.value=a.name;q('.aabout').value=a.about||''}if(smart)name.value=[...m.querySelectorAll('.albr b')].map(x=>x.textContent).join(' · ').slice(0,120);upd();name.oninput=upd;q('.cno').onclick=close;
 name.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing&&!yes.disabled)yes.click()};
 yes.onclick=async()=>{yes.disabled=true;const b={name:name.value,description:q('.aabout').value};let j;
  if(a){j=await apiq('/api/albums/'+a.album+'/rename',b);if(!j)return upd();close();return refresh(j.label||'')}
  j=await apiq('/api/albums/create',{...b,pinned:q('.apin').checked,...(smart?{conditions:smart.c}:{}),...(ids&&ids.length?{ids}:{})});if(!j)return upd();close();
  if(!ids||!ids.length)return albGo(j.id);
  albDone(j,[{id:j.id,name:j.name}],ids.length)};
 setTimeout(()=>{name.focus();if(smart)name.select()},0)}
const albNew=()=>albForm();
// a smart album: the filters that are on now, as conditions ([[name, value]], as in the address)
const smartNow=()=>{const l=[...new URL(location.href).searchParams].filter(x=>!['as','sort','page','view','start','album','photo'].includes(x[0])),c=document.querySelector('.fchips'),of=c&&c.dataset.of;return of?[['who',of],...l.filter(x=>x[0]!=='who'||x[1]!==of)]:l};
async function smartSave(){const c=smartNow(),j=await apiq('/api/albums/conditions',{conditions:c});if(!j)return;albForm(null,null,{c,...j})}
function smartEdit(b){const a=b.closest('main').querySelector('.albh').dataset;try{sessionStorage.setItem('albadd',JSON.stringify({id:a.album,name:a.name,smart:1}))}catch(e){return}location.href=a.where}
// photos are in: say where, with a link and Undo. to: [{id, name}]
async function albDone(j,to,n){if(VI>=0){VMETA=true;setUndo(j.label);vboxes(VL[VI].dataset.view)}else{psClear();await refresh(null,{hold:true})}
 const e=document.getElementById('toast'),k=j.n||0,say=!k?(n===1?'It’s already there':'They’re all there already'):null,one=to.length===1?to[0]:null;
 const t=k===1?'Added a photo to {x}':'Added {n} photos to {x}',txt=t.replace('{n}',k.toLocaleString());
 e.innerHTML=(say?'<span>'+say+'</span>':one?'<span data-t="'+t+'" data-n="'+k.toLocaleString()+'" data-x="'+esc(one.name)+'">'+esc(txt.replace('{x}',one.name))+'</span>':'<span>'+esc(j.label)+'</span>')+
  ' · <a href="'+(one?'/album/'+one.id:'/albums')+'"><u>'+(one?'View album':'View albums')+'</u></a>'+(say?'':' · <a href="#" onclick="undoQ();return false"><u>Undo</u></a>');
 e.style.display='block';clearTimeout(e._t);e._t=setTimeout(()=>{e.style.display='none'},8000)}
// which albums? The ones changed last come first; an album that has the photos already says so
async function albPick(ids){ids=[...new Set(ids.map(Number))];vel('toast').style.display='none';let l;try{l=await(await fetch('/api/albums')).json()}catch(e){return toast('Whoto isn’t running')}
 l=l.filter(a=>a.kind==='manual');if(!l.length)return albForm(null,ids);
 const has=(await apiq('/api/photos/marks',{ids})||{}).albums||{},N=ids.length;
 const[m,close]=fBox('<div class="ptitle">'+(N===1?'Add this photo to an album':'Add '+N.toLocaleString()+' photos to an album')+'</div><input type="search" class="aq" placeholder="Search albums" aria-label="Search albums" autocomplete="off" spellcheck="false"><button type="button" class="arow anew"><span class="apic">＋</span><b>Create new album</b></button><div class="alist">'+
  l.map(a=>{const h=has[a.id]||0,all=h>=N;return '<label class="arow'+(all?' all':'')+'" data-q="'+esc(a.name.toLowerCase())+'"><span class="apic">'+(a.cover?'<img loading="lazy" alt="" src="/thumb/'+a.cover+'.jpg">':SVG_ALB)+'</span><span class="at"><b class="notr">'+esc(a.name)+'</b><span class="muted">'+(all?(N===1?'Already in it':'All of them are in it'):h?h.toLocaleString()+(h===1?' of them is in it':' of them are in it'):NPH(a.n))+'</span></span><input type="checkbox" value="'+a.id+'"'+(all?' checked disabled':'')+'></label>'}).join('')+
  '</div><p class="muted anone" hidden>No album with that name.</p><div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="pri ayes" disabled>Add</button></div>','plain');
 const q=m.querySelector('.aq'),yes=m.querySelector('.ayes'),on=()=>[...m.querySelectorAll('.alist input:checked:not(:disabled)')].map(x=>+x.value);
 m.querySelector('.alist').onchange=()=>{const k=on().length;yes.disabled=!k;yes.textContent=k>1?'Add to '+k+' albums':'Add'};
 q.oninput=()=>{const t=q.value.trim().toLowerCase();let k=0;m.querySelectorAll('.alist .arow').forEach(r=>{r.hidden=!r.dataset.q.includes(t);k+=!r.hidden});m.querySelector('.anone').hidden=!!k};
 q.onkeydown=e=>{if(e.key!=='Enter')return;const r=[...m.querySelectorAll('.alist .arow:not([hidden]):not(.all) input')];if(on().length)yes.click();else if(r.length===1){r[0].click();yes.click()}};
 m.querySelector('.cno').onclick=close;m.querySelector('.anew').onclick=()=>{close();albForm(null,ids)};
 yes.onclick=async()=>{const to=on();yes.disabled=true;const j=await apiq('/api/albums/add',{albums:to,ids});if(!j){yes.disabled=false;return}close();albDone(j,l.filter(a=>to.includes(a.id)),N)};
 setTimeout(()=>q.focus(),0)}
// out of the album you're looking at: the photos stay in the library
async function albOut(ids){const a=ALBM();if(!a)return;ids=ids.map(Number);const j=await apiq('/api/albums/'+a.album+'/remove',{ids});if(!j)return;const s=new Set(ids.map(String)),els=[...document.querySelectorAll('.photos>[data-view]')].filter(e=>s.has(e.dataset.view));
 psClear();dropEls(els);await new Promise(r=>setTimeout(r,MOTION()?220:0));await refresh();utoast(j.label)}
async function albCover(id){const a=ALBP(),j=await apiq('/api/albums/'+a.album+'/cover',{photo:id});if(j){setUndo(j.label);utoast(j.label)}}
async function albCovers(a){let l,now;try{l=await(await fetch('/api/albums/'+a.album+'/photos')).json();now=((await(await fetch('/api/albums')).json()).find(x=>x.id===+a.album)||{}).cover}catch(e){return}
 const[m,close]=fBox('<div class="ptitle">Change cover</div><div class="acovs">'+l.slice(0,300).map(i=>'<button type="button" data-i="'+i+'"'+(i===now?' class="on" aria-current="true"':'')+' aria-label="Use as album cover"><img loading="lazy" alt="" src="/thumb/'+i+'.jpg"></button>').join('')+'</div><div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="aauto" style="margin-right:auto">Let Whoto choose</button><button class="cno">Cancel</button></div>','plain wide');
 const put=async i=>{const j=await apiq('/api/albums/'+a.album+'/cover',{photo:i});if(j){close();await refresh();utoast(j.label)}};
 m.querySelector('.cno').onclick=close;m.querySelector('.aauto').onclick=()=>put(null);m.querySelector('.acovs').onclick=e=>{const b=e.target.closest('[data-i]');if(b)put(+b.dataset.i)};const f=m.querySelector('[data-i].on')||m.querySelector('[data-i]');if(f)f.focus()}
function albDelete(a){const n=+a.n,[m,close]=fBox('<div class="ptitle" data-t="Delete “{x}”?" data-x="'+esc(a.name)+'">Delete “'+esc(a.name)+'”?</div><p>The album will be removed. '+(n===1?'Its photo stays in your library.':n?'All '+n.toLocaleString()+' photos stay in your library.':'No photo is deleted.')+'</p><div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="danger ayes">Delete album</button></div>');
 m.firstChild.setAttribute('role','alertdialog');m.querySelector('.cno').onclick=close;m.querySelector('.cno').focus();
 m.querySelector('.ayes').onclick=async()=>{const j=await apiq('/api/albums/'+a.album+'/delete',{});if(!j)return;close();if(ALBP())return albGo(null,j.label);await refresh();utoast(j.label)}}
// the ⋯ of an album, on its card and on its page
function albMenu(b){const a=b.closest('[data-album]').dataset,pin=a.pinned==='1',full=+a.n>0;
 fMenu(b,[['Name and description…',()=>albForm(a)],...(full?[['Change cover…',()=>albCovers(a)]]:[]),[pin?'Unpin from the menu':'Pin to the menu',async()=>{const j=await apiq('/api/albums/'+a.album+'/pin',{pinned:!pin});if(j){await refresh();utoast(j.label)}}],
  ...(full?[['Copy to a folder…',async()=>{const l=await(await fetch('/api/albums/'+a.album+'/photos')).json();exportDlg(null,a.name,l)}]]:[]),...(a.kind==='smart'?[...(ALBP()?[['Change conditions…',()=>smartEdit(document.querySelector('.albh'))]]:[]),['Turn into a regular album',async()=>{const j=await apiq('/api/albums/'+a.album+'/regular',{});if(j){await refresh();utoast(j.label)}}]]:[]),0,['Delete album…',()=>albDelete(a),1]]);
 const m=document.getElementById('fmenu');if(m)m.firstChild.focus()}
document.addEventListener('contextmenu',e=>{const c=e.target.closest('.alb');if(!c)return;e.preventDefault();albMenu({closest:()=>c,getBoundingClientRect:()=>({left:e.clientX,bottom:e.clientY,top:e.clientY})})});
function albFind(){const q=document.getElementById('albq').value.trim().toLowerCase();let n=0;document.querySelectorAll('.albsec').forEach(s=>{let k=0;s.querySelectorAll('.alb').forEach(c=>{c.hidden=!c.dataset.name.toLowerCase().includes(q);k+=!c.hidden});s.hidden=!k;n+=k});document.getElementById('albnone').hidden=!!n}
onPage(()=>{const q=document.getElementById('albq');if(q&&q.value)albFind()});
function navAlbums(){const on=document.documentElement.classList.toggle('albfold');try{localStorage.setItem('albfold',on?'1':'0')}catch(e){}}
// dragging photos onto an album in the menu puts them in; onto Albums: into which one is asked; onto ＋: a new one. Dragging a selected
// photo takes all that are selected. (A smart album fills itself, so nothing can be dropped there)
let PDRAG=null;const dropAt=e=>PDRAG&&e.target.closest?e.target.closest('.side a.pinned[data-kind="manual"],.side a[href="/albums"],.navalb button:not(.nfold)'):null;
const dropOn=t=>document.querySelectorAll('.dropon').forEach(x=>{if(x!==t)x.classList.remove('dropon')});
document.addEventListener('dragstart',e=>{const a=e.target.closest&&e.target.closest(SCELL);if(!a||!e.dataTransfer)return;const id=a.dataset.view;PDRAG=PSEL.has(id)?[...PSEL]:[id];
 const b=document.createElement('div');b.className='dragpic';const im=a.querySelector('img');if(im)b.append(im.cloneNode());const n=document.createElement('b');n.textContent=txt(NPH(PDRAG.length));b.append(n);document.body.append(b);e.dataTransfer.setDragImage(b,-12,-12);
 setTimeout(()=>{b.remove();if(PDRAG)document.body.classList.add('dragph')},0)});  // (changing the page right away would end the drag)
document.addEventListener('dragover',e=>{if(!PDRAG)return;const t=dropAt(e);dropOn(t);if(t){e.preventDefault();e.dataTransfer.dropEffect='copy';t.classList.add('dropon')}});
const dragEnd=()=>{PDRAG=null;document.body.classList.remove('dragph');dropOn()};document.addEventListener('dragend',dragEnd);
document.addEventListener('drop',async e=>{const t=dropAt(e);if(!t)return;e.preventDefault();const ids=PDRAG.map(Number);dragEnd();
 if(t.matches('button'))return albForm(null,ids);if(!t.matches('.pinned'))return albPick(ids);
 const rest=[...PSEL].filter(i=>!ids.includes(+i)),j=await apiq('/api/albums/add',{albums:[+t.dataset.album],ids});if(!j)return;
 await albDone(j,[{id:+t.dataset.album,name:t.textContent.trim()}],ids.length);if(rest.length){rest.forEach(i=>PSEL.add(i));psShow()}});  // (what else is selected stays selected)
// choosing photos for an album (Add photos on its page): Photos opens, a click selects, and a bar at the bottom puts them in
let ADDTO=null;try{ADDTO=JSON.parse(sessionStorage.getItem('albadd')||'null')}catch(e){}
const albAdding=()=>!!ADDTO&&!ADDTO.smart&&!ALBP()&&!TRP()&&!!document.querySelector(PCELL);
function albFill(id,name){try{sessionStorage.setItem('albadd',JSON.stringify({id,name}));sessionStorage.removeItem('pseladd'+id)}catch(e){return}location.href='/photos'}
// the photos that are in it already: marked, and a click doesn't select them
let ALBHAS=null;const albHas=i=>!!ALBHAS&&ALBHAS.has(String(i))&&albAdding();
function albMark(){if(!ALBHAS)return;pcells().forEach(a=>{const on=albHas(a.dataset.view),t=a.querySelector(':scope>.inalbt');a.classList.toggle('inalb',on);if(on&&!t){const i=document.createElement('i');i.className='inalbt';i.textContent='Already in it';a.append(i)}else if(!on&&t)t.remove()})}
async function albHave(){if(!albAdding())return;const id=ADDTO.id;let l;try{const r=await fetch('/api/albums/'+id+'/photos',{cache:'no-store'});if(!r.ok)return;l=await r.json()}catch(e){return}
 if(!ADDTO||ADDTO.id!==id)return;ALBHAS=new Set(l.map(String));const n=PSEL.size;for(const i of ALBHAS)PSEL.delete(i);if(PSEL.size!==n)psShow();else albMark()}
onPage(albHave);
function albAddEnd(go,label){const a=ADDTO;psClear();ADDTO=null;try{sessionStorage.removeItem('albadd')}catch(e){}albMark();if(go)albGo(a.id,label);else albAddBar()}
function albAddBar(){let b=document.getElementById('addbar');const sm=ADDTO&&ADDTO.smart,on=sm?location.pathname==='/photos'&&!!document.querySelector('.fchips'):albAdding();document.body.classList.toggle('adding',on);if(!on){if(b)b.remove();return}
 if(!b){b=document.createElement('div');b.id='addbar';b.setAttribute('role','toolbar');if(sm){const t='Choose filters for “{x}”';b.innerHTML='<span class="abt"><span data-t="'+t+'" data-x="'+esc(ADDTO.name)+'">'+esc(t.replace('{x}',ADDTO.name))+'</span></span><button class="pri ayes">Save</button><button class="cno">Cancel</button>'}else b.innerHTML='<span class="abt"><span data-t="Choose photos for “{x}”" data-x="'+esc(ADDTO.name)+'">Choose photos for “'+esc(ADDTO.name)+'”</span></span><button class="pri ayes"></button><button class="cno">Cancel</button>';document.body.append(b);
  b.querySelector('.cno').onclick=()=>albAddEnd(true);
  b.querySelector('.ayes').onclick=sm?async()=>{const j=await apiq('/api/albums/'+ADDTO.id+'/conditions',{conditions:smartNow()});if(j)albAddEnd(true,j.label)}:async()=>{const ids=[...PSEL].map(Number),j=await apiq('/api/albums/add',{albums:[ADDTO.id],ids});if(j)albAddEnd(true,j.n?j.label:'They’re all there already')}}
 if(sm)return;const y=b.querySelector('.ayes');y.disabled=!PSEL.size;y.textContent=PSEL.size?'Add '+NPH(PSEL.size):'Add'}
onPage(albAddBar);
