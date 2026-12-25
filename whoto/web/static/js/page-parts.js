// Calendar and Places: ?person=1,2,3 picks people (only the photos they're all in), up to WHO_MAX
const WHO_MAX=5;
function whoIds(p){return (new URL(location.href).searchParams.get(p)||'').split(',').filter(x=>/^[0-9]+$/.test(x)).map(Number)}
function whoGo(p,ids){const u=new URL(location.href);if(ids.length)u.searchParams.set(p,ids.join(','));else u.searchParams.delete(p);
 ['who','page','show','start','box','photo'].forEach(k=>u.searchParams.delete(k));location.href=u.toString().replace(/%2C/g,',')}
function whoDel(b){whoGo(b.dataset.param,whoIds(b.dataset.param).filter(x=>x!==+b.dataset.id))}
onPage(()=>{document.querySelectorAll('.whoin').forEach(t=>{if(t._on)return;t._on=1;const p=t.dataset.param,ids=whoIds(p);
 acAttach(t,{allowNew:false,onPick:x=>{if(ids.length>=WHO_MAX){ntoast('Up to '+WHO_MAX+' people at once',2500);t.value=''}
  else if(!ids.includes(x.id))whoGo(p,[...ids,x.id]);else t.value=''},onCancel:()=>{t.value='';t.blur()}});
 t.addEventListener('keydown',e=>{if(e.key==='Backspace'&&!t.value&&ids.length)whoGo(p,ids.slice(0,-1))})})});
const SVG_CAL='<svg class="ic" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>';
const SVG_PIN='<svg class="ic" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 10c0 5-5.5 10.2-7.4 11.8a1 1 0 0 1-1.2 0C9.5 20.2 4 15 4 10a8 8 0 0 1 16 0"/><circle cx="12" cy="10" r="3"/></svg>';
// ---- Search by what's in the photo: turning it on, and how far it got
async function lookStart(b){b.disabled=true;await apiq('/api/look/start',{});refresh();jobsSoon()}
async function lookStop(b){b.disabled=true;await apiq('/api/look/stop',{})}
async function lookPoll(again){const box=document.querySelector('[data-look=running]');if(!box||box._on&&!again)return;box._on=1;let j;try{j=await (await fetch('/api/look/status')).json()}catch(e){return}
 if(j.state!=='running'){refresh();return}
 box.querySelector('.lookt').textContent=j.text;box.querySelector('.lookbar i').style.width=(j.total?100*j.done/j.total:0).toFixed(1)+'%';setTimeout(()=>lookPoll(1),1500)}
onPage(()=>lookPoll());
const SVG_FIND='<svg class="ic" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/></svg>';
async function findMore(q){try{return await (await fetch('/api/search?q='+encodeURIComponent(q))).json()}catch(e){return []}}
// Jump to a year: on this page just scroll there, otherwise open its page (which lands on it)
function jumpTo(sel){const h=sel.value.split('#')[1],el=h&&document.getElementById(h);
 if(el){el.scrollIntoView({block:'start'});history.replaceState(null,'','#'+h)}else location.href=sel.value}
// Load as you scroll: photo grids and People fetch the next batch near the bottom (and ↑ Show earlier when
// opened in the middle). The grid is the element just before its pager.
let INF=null;
// In Whoto's own window there's no browser around the page: its keys work here, and a link that would open a new tab opens
// in the window (← goes back). Links to other sites open in the browser.
function ownWindow(){document.addEventListener('click',e=>{const a=e.target.closest('a[target=_blank]');if(a&&a.origin===location.origin)a.removeAttribute('target')},true);
 addEventListener('keydown',e=>{const k=e.key;if(k==='F5'||((e.ctrlKey||e.metaKey)&&k.toLowerCase()==='r')){e.preventDefault();location.reload()}
  else if(e.altKey&&k==='ArrowLeft'){e.preventDefault();history.back()}else if(e.altKey&&k==='ArrowRight'){e.preventDefault();history.forward()}})}
function setCookie(k,v){document.cookie=k+'='+v+';path=/;max-age=315360000;samesite=lax'}
addEventListener('click',async e=>{const b=e.target.closest('.seg[data-set] button');if(!b||b.classList.contains('on'))return;
 const s=b.closest('.seg').dataset.set,v=b.dataset.v;
 if(s==='lang'||s==='theme'){setCookie(s,v);location.reload();return}
 const r=await apiq('/api/settings',{[s]:v});if(r){b.parentNode.querySelectorAll('button').forEach(x=>x.classList.toggle('on',x===b));ntoast(r.label,1500);if(s==='device')devCheck()}});
// Settings › Graphics card: what Whoto runs on (the first check takes a few seconds)
async function devCheck(again){const box=document.getElementById('devst');if(!box)return;
 if(again)box.innerHTML='<span class="muted">Checking your graphics card …</span>';
 const j=again?await apiq('/api/device/again',{}):await (await fetch('/api/device'+(box.dataset.offer?'?offer=1':''))).json();if(j)devShow(j)}
function devShow(j){const box=document.getElementById('devst');if(!box)return;box.innerHTML=j.html;clearTimeout(devShow.t);if(box.querySelector('[data-nv=running]'))devShow.t=setTimeout(()=>devCheck(),1500)}
async function nvGo(what){const j=await apiq('/api/nvidia/'+what,{});if(j)devShow(j);jobsSoon()}
// ---- relations (a person's page)
function relInit(){const t=document.querySelector('.relpage .relwho');if(!t||t._ac)return;t._ac=1;
 acAttach(t,{allowNew:false,onPick:async x=>{const r=await apiq('/api/relations',{pid:+t.dataset.pid,other:x.id,role:document.querySelector('.relpage .relrole').value});
  if(r)refresh();else t.value=''},onCancel:()=>{t.value='';t.blur()}})}
async function relNo(a,b,base){const r=await apiq('/api/relations/reject',{a,b,base});if(r)refresh()}
async function relDel(a,b,base){const r=await apiq('/api/relations/delete',{a,b,base});if(r)refresh()}
