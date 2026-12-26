// ---- what every page needs. The files in this folder are put together, in the order in shared.py, into one script.
// onPage(f): f runs when the page is there, and again each time it was updated in place (so f must not mind running twice)
const PAGE=[];function onPage(f){PAGE.push(f)}
addEventListener('DOMContentLoaded',()=>PAGE.forEach(f=>f()));
// the keys of this page (calendar arrows, Review's screens' letters): one of each kind at a time
let KEYS={};
document.addEventListener('keydown',e=>{for(const k in KEYS)KEYS[k](e)});
const MOTION=()=>!matchMedia('(prefers-reduced-motion: reduce)').matches;
// things with a number get an id, so an updated page keeps the ones that stay (their pictures don't blink)
function keyed(root){for(const[q,a]of[['.face[data-id]','id'],['.pcw[data-pid]','pid'],['.gcard[data-gid]','gid'],['.photos>a[data-view]','view']])
 root.querySelectorAll(q).forEach(e=>{if(!e.id)e.id='k-'+a+e.dataset[a]})}
// pages that build themselves with a script (maps, the family tree, Possible mistakes) load again instead
const BUILT=/placesPoll|peopleMap|familyTree|ftWho|checkInit|bulkInit/;
const AGAIN=/^(scanPoll|placesMap|svInit|trPoll|clPoll|clCount|devCheck|calKeys|todoKeys|relInit|todoCounts|photoNav)\b/;  // scripts in the page that run again after an update
let REFRESH=0;
// show the page as it is now, without loading it again: only what changed is touched, and you stay where you are.
// msg: shown for a moment. o.top: go to the top. o.to: a function that scrolls to where you want to be. o.url: get this
// page instead. o.still: no motion. o.back: light up what came back (Undo). o.hold: keep this element where it is
async function refresh(msg,o={}){const my=++REFRESH,main=document.querySelector('main');let doc;
 const full=()=>{if(msg)try{sessionStorage.setItem('toast',msg)}catch(e){}if(o.top){try{history.scrollRestoration='manual';history.replaceState(null,'',location.href)}catch(e){}scrollTo(0,0)}location.reload()};
 if(!main||[...main.querySelectorAll('script')].some(s=>BUILT.test(s.textContent)))return full();
 try{const r=await fetch(o.url||location.href,{cache:'no-store'});if(r.status===404&&PID_){if(msg)try{sessionStorage.setItem('toast',msg)}catch(e){}return goAway('/')}
  if(!r.ok||r.redirected)return full();doc=new DOMParser().parseFromString(await r.text(),'text/html')}catch(e){return full()}
 if(my!==REFRESH)return;const nm=doc.querySelector('main');if(!nm)return full();
 const small=m=>[...m.querySelectorAll('script')].map(s=>s.textContent).filter(t=>t.includes('miniMap')).join();if(small(main)!==small(nm))return full();  // the photo is somewhere else now
 const came=[],swap=()=>{const hh=galHh();
  let at=null,top=0;if(!o.top){at=o.hold?document.querySelector(o.hold):[...main.querySelectorAll('[id^="k-"]')].find(e=>{const r=e.getBoundingClientRect();return r.bottom>hh&&!e.classList.contains('okd')&&nm.querySelector('#'+e.id)});
   if(at)top=at.getBoundingClientRect().top}
  if(INF)INF.end();main.querySelectorAll('.okd').forEach(e=>e.classList.remove('okd'));
  Idiomorph.morph(main,nm.innerHTML,{morphStyle:'innerHTML',callbacks:{
   beforeNodeMorphed:n=>!(n.nodeType===1&&n.matches('.leaflet-container,#devst,#scanjob')),
   beforeAttributeUpdated:(a,n)=>!(a==='open'&&n.tagName==='DETAILS'),
   afterNodeAdded:n=>{if(n.nodeType===1&&n.id.startsWith('k-'))came.push(n)}}});
  for(const q of['#undo','.sfoot','.side nav']){const a=document.querySelector(q),b=doc.querySelector(q);if(a&&b)a.replaceWith(document.importNode(b,true))}
  document.title=(window.I18N&&I18N.tr(doc.title))||doc.title;
  sel.clear();LASTF=LASTG=null;KEYS={};PEOPLE=null;upd();if(document.getElementById('gselc'))gupd();
  for(const s of doc.querySelectorAll('main script')){const t=s.textContent.trim();if(AGAIN.test(t))new Function(t)()}
  PAGE.forEach(f=>f());psMark();
  if(o.top)scrollTo({top:0,behavior:'instant'});else if(o.to)o.to();
  else{const e=o.hold?document.querySelector(o.hold):at&&document.getElementById(at.id);if(e)scrollTo({top:scrollY+e.getBoundingClientRect().top-top,behavior:'instant'})}
  if(o.back)for(const e of came.slice(0,200)){e.classList.add('cameback');setTimeout(()=>e.classList.remove('cameback'),1400)}};
 keyed(main);keyed(nm);fuseEnd();
 if(!o.still&&document.startViewTransition&&MOTION()&&!document.hidden)try{const t=document.startViewTransition(swap);t.ready.catch(()=>{});t.finished.catch(()=>{});await t.updateCallbackDone}catch(e){console.error(e)}  // (a faster next one skips this one's motion)
else swap();
 if(msg)ntoast(msg,3000)}
// the narrow menu: kept in this browser. Its icons say what they are when you point at them
try{if(localStorage.getItem('navmini')==='1')document.documentElement.classList.add('mini');if(localStorage.getItem('albfold')==='1')document.documentElement.classList.add('albfold')}catch(e){}
function navMini(){const on=document.documentElement.classList.toggle('mini');try{localStorage.setItem('navmini',on?'1':'0')}catch(e){}dispatchEvent(new Event('resize'))}
document.addEventListener('pointerover',e=>{const a=e.target.closest&&e.target.closest('.side nav a');if(a)a.title=a.offsetWidth<60?a.textContent:''});
