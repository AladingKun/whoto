// ---- the photo page: arrows (and the arrow keys) through the photos of the page you came from
document.addEventListener('click',e=>{const a=e.target.closest('a[href^="/photo/"]');if(!a||location.pathname.startsWith('/photo/'))return;
 const ids=[...document.querySelectorAll('[data-view]')].map(x=>x.dataset.view);
 try{if(ids.length)sessionStorage.setItem('plist',JSON.stringify(ids));else sessionStorage.removeItem('plist')}catch(err){}},true);
function photoNav(id){for(const c of document.querySelectorAll('.pstrip a.cur')){const s=c.parentNode;s.scrollLeft=c.offsetLeft-s.offsetLeft-(s.clientWidth-c.offsetWidth)/2}
 let L=[];try{L=JSON.parse(sessionStorage.getItem('plist')||'[]')}catch(e){}
 const i=L.indexOf(String(id));if(i<0||L.length<2)return;
 const go=k=>{if(L[k])location.replace('/photo/'+L[k])};
 document.getElementById('pnav').hidden=false;document.getElementById('ppos').textContent=(i+1).toLocaleString()+' / '+L.length.toLocaleString();
 const pv=document.getElementById('pprev'),nx=document.getElementById('pnext');pv.disabled=i===0;nx.disabled=i===L.length-1;
 pv.onclick=()=>go(i-1);nx.onclick=()=>go(i+1);
 if(L[i+1])new Image().src='/img/'+L[i+1]+'.jpg';
 KEYS.photo=e=>{if(VI>=0||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey)return;
  if(e.key==='ArrowLeft')go(i-1);else if(e.key==='ArrowRight')go(i+1)}}
function ppHover(e,on){const r=e.target.closest('.pperson');if(!r)return;
 const b=document.querySelector('.stage .box[data-fid="'+r.dataset.fid+'"]');if(b)b.classList.toggle('hl',on)}
document.addEventListener('mouseover',e=>ppHover(e,true));document.addEventListener('mouseout',e=>ppHover(e,false));
async function delPhotoFaces(id){const r=await apiq('/api/faces/delete',{photo:+id});if(r)afterFace(r.label)}
// ---- select faces in a photo: click a face (again to unselect). The Delete button then deletes just those;
// right-click: keep the selected ones and delete the rest. Esc clears.
let FSEL=false;
function fstage(){return VI>=0?vel('vstage'):document.querySelector('.stage[data-zoom]')}
function fselIds(st){return st?[...st.querySelectorAll('.box.picked[data-fid]')].map(b=>+b.dataset.fid):[]}
function fdelLabel(all,n){return n?'Delete '+(n===1?'the selected face':'the '+n+' selected faces'):(all>1?'Delete all '+all+' faces':'Delete the face')}
function fselUpd(){const st=fstage(),bar=document.getElementById(VI>=0?'vselbar':'fselbar');
 const all=st?st.querySelectorAll('.box[data-fid]').length:0,n=fselIds(st).length;
 if(bar){bar.innerHTML=n?`<span>${n} of ${all} selected</span><button class="pri" id="fsacc" disabled>✓ Accept Whoto’s names</button><button onclick="fselName()">Name them…</button>`:'';
  if(n)fselNames(st)}
 if(VI>=0){const v=vel('vdel');if(v&&all)v.textContent=fdelLabel(all,n)}
 else{const p=document.getElementById('pdelb');if(p){p.querySelector('b').textContent=fdelLabel(all,n);
  p.querySelector('span').textContent=n?'Removes the faces you picked from Whoto. Undo can bring them back.':p.dataset.all}}}
// what Whoto would call the selected faces: the Accept button says how many it can name, and who
async function fselNames(st){const ids=fselIds(st);let w={};
 try{w=await (await fetch('/api/faces/names',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ids})})).json()}catch(e){return}
 const b=document.getElementById('fsacc');if(!b||fselIds(st).join()!==ids.join())return;
 const todo=ids.filter(f=>w[f]&&w[f].kind!=='named'),sug=todo.filter(f=>w[f].kind==='suggest').length;
 const who=[...new Set(todo.map(f=>w[f].name))];
 b.disabled=!todo.length;b.textContent=todo.length?`✓ Accept Whoto’s names (${todo.length})`:'✓ Accept Whoto’s names';
 b.title=todo.length?who.join(', ')+(sug?` · ${sug} suggested by Whoto (no name yet)`:''):'Whoto has no name to give these (or they’re confirmed already)';
 b.onclick=async()=>{b.disabled=true;const r=await apiq('/api/faces/accept',{ids});if(r){fselClear();afterFace(r.label)}else b.disabled=false}}
async function fselName(){const st=fstage(),ids=fselIds(st);if(!ids.length)return;
 const p=await pickPerson(ids.length===1?'Who is this?':'Who are these '+ids.length+' faces?');if(!p)return;
 const r=await apiq('/api/faces/assign',{ids,name:p.name});if(r){fselClear();afterFace(r.label)}}
function fselMode(){fselClear()}
function fselClear(){const st=fstage();if(st)st.querySelectorAll('.box.picked').forEach(b=>b.classList.remove('picked'));fselUpd()}
function fdel(ph){if(fselIds(fstage()).length)fselDel(false);else delPhotoFaces(ph)}
async function fselDel(keep){const st=fstage(),ids=fselIds(st);if(!ids.length)return;
 const ph=st.id==='vstage'?VL[VI].dataset.view:st.dataset.id;
 const r=await apiq('/api/faces/delete',keep?{photo:+ph,keep:ids}:{ids:ids});if(r)afterFace(r.label)}
document.addEventListener('click',e=>{const b=e.target.closest('[data-zoom] .box[data-fid]');if(!b||e.button)return;
 e.preventDefault();e.stopPropagation();b.classList.toggle('picked');fselUpd()});
document.addEventListener('keydown',e=>{if(VI>=0||e.target.tagName==='INPUT'||!fstage())return;
 if(e.key==='Escape'&&fselIds(fstage()).length)fselClear();else if(e.key==='Delete'&&fselIds(fstage()).length)fselDel(false)});
