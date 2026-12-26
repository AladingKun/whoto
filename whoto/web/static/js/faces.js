const sel=new Set();
// click = select or unselect a face; shift-click = do the same to every face from the last one clicked
let LASTF=null;
function fset(el,on){const id=+el.dataset.id;if(on)sel.add(id);else sel.delete(id);el.classList.toggle('sel',on)}
function tog(el,ev){const on=!el.classList.contains('sel');
 if(ev&&ev.shiftKey&&LASTF&&LASTF.isConnected){const all=[...document.querySelectorAll('.face')];let a=all.indexOf(LASTF),b=all.indexOf(el);
  if(a>b)[a,b]=[b,a];const want=LASTF.classList.contains('sel');for(let i=a;i<=b;i++)fset(all[i],want);document.getSelection().removeAllRanges()}
 else fset(el,on);LASTF=el;upd()}
function selAll(){document.querySelectorAll('.face').forEach(e=>{sel.add(+e.dataset.id);e.classList.add('sel')});upd()}
function selNone(){sel.clear();document.querySelectorAll('.face.sel').forEach(e=>e.classList.remove('sel'));upd()}
function confirmPage(pid,who){const ids=[...document.querySelectorAll('.face:not(.sel)')].filter(e=>!e.dataset.conf).map(e=>+e.dataset.id);
 if(!ids.length){toast('Everything on this page is already confirmed');return}
 if(confirm('Confirm '+ids.length+' faces on this page as '+who+'?'+(sel.size?' The '+sel.size+' selected faces are left as they are.':'')))
  api('/api/faces/confirm',{ids:ids,person:pid},true)}  // back at the top: confirmed faces moved to the end, the next ones fill the page
// header height, for the bars that stick under it; "How this works" stays open or closed as you left it
addEventListener('DOMContentLoaded',()=>{const h=document.querySelector('header'),set=()=>document.documentElement.style.setProperty('--hh',h.offsetHeight+'px');
 if(h){set();addEventListener('resize',set)}});
onPage(()=>{document.querySelectorAll('details.help').forEach(d=>{if(d._on)return;d._on=1;try{if(localStorage.getItem('help')==='1')d.open=true}catch(e){}
  d.addEventListener('toggle',()=>{try{localStorage.setItem('help',d.open?'1':'0')}catch(e){}})})});
// "Show N per page": remembered (cookie), back to page 1
function setPer(kind,n){document.cookie='per_'+kind+'='+n+';path=/;max-age=31536000;SameSite=Lax';
 const u=new URL(location.href);u.searchParams.delete('page');u.searchParams.delete('view');location.href=u}
function upd(){document.querySelectorAll('[data-needsel]').forEach(b=>b.disabled=!sel.size);
 document.querySelectorAll('.bar.sticky').forEach(b=>b.classList.toggle('hassel',sel.size>0));const c=document.getElementById('selc');if(c)c.textContent=sel.size?sel.size+' selected':''}
function toast(t){const e=document.getElementById('toast');e.textContent=t;e.style.display='block'}
// a person's page: the page you came from (another tab of the same person doesn't count), to go back to if the person goes
const PID_=(()=>{const p=location.pathname.split('/');return p[1]==='p'&&/^[0-9]+$/.test(p[2]||'')?p[2]:null})();
if(PID_)try{const r=document.referrer?new URL(document.referrer):null;
 if(r&&r.origin===location.origin){const rp=r.pathname.split('/');if(!(rp[1]==='p'&&rp[2]===PID_))sessionStorage.setItem('pback'+PID_,r.pathname+r.search)}}catch(e){}
function goAway(to){let b=null;if(to==='/'&&PID_)try{b=sessionStorage.getItem('pback'+PID_)}catch(e){}
 location.replace(b||to)}  // replace: Back doesn't lead to the page of someone who's gone
// send a change, then show the page as it is now, without loading it again. go: a page to go to, or true: to the top
async function api(url,body,go,show){const w=setTimeout(()=>toast('Working…'),show?1200:350);let j;
 try{[j]=await Promise.all([fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})}).then(r=>r.json()),show])}
 catch(e){j={error:'Whoto isn’t running'}}clearTimeout(w);
 setStep(j);if(j.error){fuseEnd();if(j.stale){refresh();ntoast(j.error,6000)}else toast(j.error);return}PEOPLE=null;
 if(go===true)go=null;else if(go||j.go){if(j.msg)try{sessionStorage.setItem('toast',j.msg)}catch(e){}goAway(go||j.go);return}
 if(/faces\/confirm$/.test(url)&&body.ids)await okPop(body.ids);
 refresh(j.msg,{top:arguments[2]===true,back:url==='/api/undo'})}
// what the Undo button says is what happens. On Same person? and Faces to check, their last answer comes back with its choices
function undo(){if(document.getElementById('sv')&&svUndo(true)||document.getElementById('ck')&&ckUndo(true))return;api('/api/undo',undoStep())}
// a green ✓ on the faces just confirmed, before they leave the list
async function okPop(ids){const s=new Set(ids.map(String)),els=[...document.querySelectorAll('.face[data-id]')].filter(e=>s.has(e.dataset.id));
 if(!els.length)return;els.forEach(e=>{e.classList.remove('sel');e.classList.add('okd')});await new Promise(r=>setTimeout(r,MOTION()?420:120))}
function delRow(ids){if(confirm('Delete '+ids.length+' face'+(ids.length>1?'s':'')+' in this photo from Whoto? The photo stays. (Undo can bring them back.)'))api('/api/faces/delete',{ids:ids})}
function delSel(){if(confirm('Delete '+sel.size+' face'+(sel.size>1?'s':'')+' from Whoto? They won\'t be used for grouping, and '+
 'rescanning won\'t bring them back. (Undo can.)'))selAct('/api/faces/delete',{ids:[...sel]})}
function esc(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
