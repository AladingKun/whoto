// ---- Unnamed people: decide about groups without a name, one key each (todo.py). A key is for the groups you selected, or
// else for the one with the ring: the one you point at or went to with the arrow keys
function selGroups(){return [...document.querySelectorAll('.gcard.sel')]}
function delGroups(){const g=selGroups();if(!g.length)return;const n=g.reduce((a,e)=>a+ +e.dataset.nf,0);
 delConfirm('Delete all '+n.toLocaleString()+' faces of '+g.length+' group'+(g.length>1?'s':'')+'?',n,{persons:g.map(e=>+e.dataset.gid)})}
// To do screens: one key per button (shown on it). Not while typing, in a dialog, or with the photo viewer open.
function todoKeys(map){KEYS.todo=e=>{
 if(/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey||document.querySelector('.pmodal')||
  (typeof VI!=='undefined'&&VI>=0))return;
 const k=e.key.toLowerCase(),f=map[k]||(map.num&&/^[1-9]$/.test(k)?()=>map.num(+k):null);if(f){e.preventDefault();f()}}}
function qkey(sel){const b=document.querySelector('.qlist .qcard '+sel);if(b)b.click()}  // pairs: the first question
let GCUR=null,GPK=null;  // the group with the ring; the preview that is open
const gCards=()=>[...document.querySelectorAll('.sgrid .gcard:not(.gone)')],gCard=()=>document.querySelector('.sgrid .gcard[data-gid="'+GCUR+'"]:not(.gone)');
function gRing(e,see){document.querySelectorAll('.gcard.cur').forEach(x=>x.classList.remove('cur'));if(!e)return;GCUR=e.dataset.gid;e.classList.add('cur');
 if(see){const r=e.getBoundingClientRect(),b=document.querySelector('.gbar'),t=b?b.getBoundingClientRect().bottom+8:0;if(r.top<t)scrollBy({top:r.top-t});else if(r.bottom>innerHeight-10)scrollBy({top:r.bottom-innerHeight+10})}}
// the groups a key is for, and the one that gets the ring after them
function gFor(){const s=selGroups(),l=gCards(),e=s.length&&!GPK?s:gCard()?[gCard()]:[];if(!e.length)toast('Point at a group, or select some');
 const i=l.indexOf(e[e.length-1]),n=l.slice(i+1).find(x=>!e.includes(x))||l.slice(0,Math.max(0,i)).reverse().find(x=>!e.includes(x));return[e,n]}
let GBUSY=Promise.resolve();
function gDo(e,n,call){e.forEach(x=>{x.classList.remove('sel');x.classList.add('gone')});gupd();gRing(n,true);if(GPK){if(n)gPeek(n);else gUnpeek()}
 return GBUSY=GBUSY.then(async()=>{const j=await call();if(!j)e.forEach(x=>x.classList.remove('gone'));else{undoShow(j.label);await refresh(j.label)}})}
function gAct(w){const[e,n]=gFor();if(!e.length)return;const ids=e.map(x=>+x.dataset.gid);gDo(e,n,()=>w==='hide'?apiq('/api/persons/hide',{ids}):apiq('/api/persons/mark',{ids,mark:w}))}
async function gName(){const[e,n]=gFor();if(!e.length)return;if(e.length>1){toast('Select one group to name it');return}
 const p=await pickPerson('Who is this?');if(p)gDo(e,n,()=>apiq('/api/person/'+e[0].dataset.gid+'/rename',{name:p.name}))}
// "Looks like Anna?": yes
function gSame(c){const b=c&&c.querySelector('.glike');if(!b)return;gRing(c);const n=gCards()[gCards().indexOf(c)+1];gDo([c],n,()=>apiq('/api/person/'+c.dataset.gid+'/rename',{name:b.dataset.name}))}
function gMore(b){const D=JSON.parse(document.getElementById('gids').textContent),n=D.likely.length+D.rest.length,s=selGroups().length;
 fMenu(b,[...(s?[...(b.dataset.tab==='name'?[['I don’t know them after all',()=>gAct(0)]]:[]),['Delete their faces…',delGroups],0]:[]),['Hide all '+n.toLocaleString()+' in this list…',()=>gHideAll(D)]])}
// hide the whole list, all pages. If some of it doesn't look like strangers, the button at hand leaves those
function gHideAll(D){const a=D.likely.length,b=D.rest.length,n=a+b,N=x=>x.toLocaleString();const pages=document.querySelector('.pager .pgn');
 const[m,close]=fBox('<div class="ptitle">Hide '+N(n)+' group'+(n===1?'':'s')+'?</div>'+(pages?'<p>This is the whole list, also the pages you haven’t looked at.</p>':'')+
  (b?'<ul class="hl"><li>'+N(a)+' likely strangers</li><li>'+N(b)+' you may know, or left for later</li></ul>':'')+
  '<p class="muted">Nothing is deleted: you can bring them back under People › Hidden.</p><div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button>'+
  (b?'<button class="hall">Hide all '+N(n)+'</button>':'')+(a?'<button class="pri hlk">'+(b?'Hide the '+N(a)+' likely strangers':'Hide all '+N(n))+'</button>':'')+'</div>');
 const go=async(ids,e)=>{e.disabled=true;const j=await apiq('/api/persons/hide',{ids});close();if(j){undoShow(j.label);refresh(j.label,{top:true})}};
 m.querySelector('.cno').onclick=close;const h=m.querySelector('.hall'),l=m.querySelector('.hlk');if(h)h.onclick=()=>go([...D.likely,...D.rest],h);if(l)l.onclick=()=>go(D.likely,l);(l||m.querySelector('.cno')).focus()}
// ---- the preview: the whole photo with the face marked. Hold Space to look, or tap it to keep it open
async function gPeek(c){if(!c)return;gRing(c,true);const id=c.dataset.gid;let o=document.getElementById('gpeek');if(!o){o=document.createElement('div');o.id='gpeek';document.body.append(o);
  o.innerHTML='<div class="gpt"><b class="gpn"></b><span class="gpw"><span class="notr"></span><span class="gwhy"></span></span><button class="x" title="Close (Esc)">✕</button></div><div class="gps"><div class="gpi"><img alt=""><i></i></div></div><div class="gpr notr"></div>'+
   '<div class="gpk2"><span><kbd class="kb">←</kbd> <kbd class="kb">→</kbd> <span>photos of them</span></span><span><kbd class="kb">↑</kbd> <kbd class="kb">↓</kbd> <span>other groups</span></span><span><kbd class="kb">S</kbd> <span>Stranger</span></span><span><kbd class="kb">K</kbd> <span>I know them</span></span><span><kbd class="kb">N</kbd> <span>Name…</span></span><span><kbd class="kb">L</kbd> <span>Later</span></span></div>';
  o.addEventListener('click',e=>{if(e.target===o||e.target.closest('.x')||e.target.classList.contains('gps'))gUnpeek();const t=e.target.closest('[data-near]');if(t){gShow({id:t.dataset.near})}})}
 GPK={id,l:[],i:0};const my=GPK;let j;try{j=await(await fetch('/api/group/'+id+'/photos')).json()}catch(e){return}if(GPK!==my)return;my.l=j.photos;my.n=j.total;gStep(0)}
function gStep(d){if(!GPK||!GPK.l.length)return;GPK.i=(GPK.i+d+GPK.l.length)%GPK.l.length;gShow(GPK.l[GPK.i],true)}
async function gShow(p,mine){const o=document.getElementById('gpeek'),q=s=>o.querySelector(s),img=q('.gpi img'),b=q('.gpi i');GPK.at=p.id;b.style.display='none';img.style.visibility='hidden';
 img.onload=()=>{img.style.visibility='';if(p.box){const[x,y,X,Y]=p.box.map(v=>v*100);b.style.cssText='display:block;left:'+x+'%;top:'+y+'%;width:'+(X-x)+'%;height:'+(Y-y)+'%'}};img.src='/img/'+p.id+'.jpg';
 if(mine){q('.gpn').textContent=(GPK.i+1)+' / '+GPK.l.length;q('.gpw>span').textContent=[p.when&&txt(p.when),p.place,p.who.join(', ')].filter(Boolean).join('  ·  ');q('.gpr').innerHTML=''}
 o.querySelectorAll('.gpr img').forEach(x=>x.classList.toggle('on',x.dataset.near==p.id));if(!mine)return;o.classList.add('on');const cd=gCard();q('.gwhy').innerHTML=cd?cd.querySelector('.why').innerHTML+(cd.querySelector('.glike')?' · '+cd.querySelector('.glike').innerHTML:''):'';
 let l=[];try{l=await(await fetch('/api/photo/'+p.id+'/near')).json()}catch(e){}if(!GPK||GPK.at!==p.id)return;
 q('.gpr').innerHTML=l.map(i=>'<img alt="" data-near="'+i+'" class="'+(i===p.id?'on':'')+'" src="/thumb/'+i+'.jpg?s=s">').join('');const n=GPK.l[(GPK.i+1)%GPK.l.length];if(n)new Image().src='/img/'+n.id+'.jpg'}
function gUnpeek(){const o=document.getElementById('gpeek');GPK=null;if(o)o.remove()}
// ---- keys, the ring and the filter
let GSP=0;
document.addEventListener('keyup',e=>{if(e.key===' '&&GSP){if(GPK&&Date.now()-GSP>350)gUnpeek();GSP=0}});
function gKeys(e){if(/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey||document.querySelector('.pmodal,#fmenu')||VI>=0)return;
 const k=e.key.toLowerCase(),l=gCards(),c=gCard(),stop=()=>e.preventDefault();
 if(k===' '){stop();if(e.repeat)return;if(GPK)gUnpeek();else if(c||l[0]){GSP=Date.now();gPeek(c||l[0])}return}
 if(k==='escape'){if(GPK)gUnpeek();else gall(null);return}
 if(GPK&&(k==='arrowleft'||k==='arrowright')){stop();gStep(k==='arrowleft'?-1:1);return}
 if(k.startsWith('arrow')){stop();if(!c){gRing(l[0],true);return}const i=l.indexOf(c),cols=GPK?1:l.filter(x=>x.offsetTop===l[0].offsetTop).length,n=l[i+{arrowleft:-1,arrowright:1,arrowup:-cols,arrowdown:cols}[k]];if(n){gRing(n,true);if(GPK)gPeek(n)}return}
 if(e.repeat)return;
 const f={s:()=>gAct('hide'),k:()=>{if(document.querySelector('[onclick="gAct(1)"]'))gAct(1)},l:()=>gAct(2),n:gName,y:()=>gSame(gCard()),a:()=>{if(!GPK)gall('.gcard')},c:()=>gall(null)}[k];if(f){stop();f()}}
onPage(()=>{if(!document.querySelector('.nfilt')){return}KEYS.groups=gKeys;const c=gCard();if(c)gRing(c)});
let GMX=0,GMY=0;document.addEventListener('mousemove',e=>{if(GPK||(e.clientX===GMX&&e.clientY===GMY))return;GMX=e.clientX;GMY=e.clientY;const c=e.target.closest&&e.target.closest('.sgrid .gcard:not(.gone)');if(c&&c.dataset.gid!==GCUR)gRing(c)});
let GFT=0;function gFilt(){const u=new URL(location.href);for(const i of document.querySelectorAll('.nfilt [name],.pfilt [name]')){const v=i.value.trim();if(v)u.searchParams.set(i.name,v);else u.searchParams.delete(i.name)}
 u.searchParams.delete('page');history.replaceState(null,'',u);clearTimeout(GFT);GFT=setTimeout(()=>refresh(),document.querySelector('.pfilt')?0:260)}
document.addEventListener('input',e=>{if(e.target.closest&&e.target.closest('.nfilt,.pfilt'))gFilt()});
