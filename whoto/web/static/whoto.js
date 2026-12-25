
// ---- People cards: ★, name, hide right on the card, without reloading (the card moves or goes)
function undoShow(label){const b=document.getElementById('undo');if(!b||!label)return;b.hidden=false;b.title='Undo: '+label+' (Ctrl+Z)';
 const l=b.querySelector('.ulbl');if(l)l.textContent=label}
const SECN={fav:'★ Favourites',named:'Named',unnamed:'Not named yet'};
function secCount(grid,sec,d){const h=grid.querySelector(':scope>.gsec[data-sec="'+sec+'"] .gn');
 if(h)h.textContent=Math.max(0,+h.textContent.replace(/[^0-9]/g,'')+d).toLocaleString()}
function secTidy(grid,sec){const h=grid.querySelector(':scope>.gsec[data-sec="'+sec+'"]');if(!h)return;const n=h.nextElementSibling;
 if(!n||n.classList.contains('gsec'))h.remove()}
function cardMove(card,sec,where){const grid=card.parentNode,old=card.dataset.sec;if(old===sec)return;
 secCount(grid,old,-1);card.remove();secTidy(grid,old);
 let h=grid.querySelector(':scope>.gsec[data-sec="'+sec+'"]');
 if(!h){h=document.createElement('div');h.className='gsec';h.dataset.sec=sec;h.innerHTML='<button class="gfold" aria-expanded="true" title="Fold this group" onclick="secFold(this)"><i></i>'+SECN[sec]+' <span class="muted gn">0</span></button>';
  const order=['fav','named','unnamed'],after=order.slice(order.indexOf(sec)+1).map(s=>grid.querySelector(':scope>.gsec[data-sec="'+s+'"]')).find(x=>x);
  if(after)grid.insertBefore(h,after);else grid.appendChild(h)}
 if(h.classList.contains('folded')){secCount(grid,sec,1);return}  // into a folded group: only its number changes
 if(where==='start')h.after(card);else{let last=h,n=h.nextElementSibling;while(n&&!n.classList.contains('gsec')){last=n;n=n.nextElementSibling}last.after(card)}
 card.dataset.sec=sec;secCount(grid,sec,1);card.classList.add('flash');setTimeout(()=>card.classList.remove('flash'),1500)}
// fold or show a group on People: remembered (cookie); the server then sends only its heading
function secFold(b){const h=b.closest('.gsec'),hid=new URLSearchParams(location.search).get('hidden'),k='people_fold'+(hid?'_hidden':''),
  m=document.cookie.match(new RegExp('(?:^|; )'+k+'=([^;]*)')),s=new Set((m?m[1]:'').split('.').filter(Boolean)),sec=h.dataset.sec;
 if(s.has(sec))s.delete(sec);else s.add(sec);setCookie(k,[...s].join('.'));
 try{sessionStorage.setItem('foldat',sec+' '+Math.round(h.getBoundingClientRect().top)+(b.matches(':focus-visible')?' key':''))}catch(e){}
 const u=new URL(location.href);u.searchParams.delete('page');u.searchParams.delete('start');u.hash='';location.replace(u)}
addEventListener('DOMContentLoaded',()=>{let v=null;try{v=sessionStorage.getItem('foldat');sessionStorage.removeItem('foldat')}catch(e){}
 if(!v)return;const[sec,top,kb]=v.split(' '),h=document.querySelector('.gsec[data-sec="'+sec+'"]');if(!h)return;  // the heading stays where it was clicked
 history.scrollRestoration='manual';scrollTo({top:scrollY+h.getBoundingClientRect().top-top,behavior:'instant'});const f=h.querySelector('.gfold');if(f&&kb)f.focus({preventScroll:true})  // folded with the keyboard: carry on from there
})
async function yearOut(id,out){if(await apiq('/api/person/'+id+'/yearout',{out}))location.reload()}
function cardGone(card){const grid=card.parentNode,sec=card.dataset.sec;card.classList.add('gone');
 setTimeout(()=>{card.remove();secCount(grid,sec,-1);secTidy(grid,sec);if(INF&&INF.check)INF.check()},250)}
async function favToggle(id,b){const on=!b.classList.contains('on');if(!await apiq('/api/person/'+id+'/fav',{fav:on?1:0}))return;
 b.classList.toggle('on',on);
 if(b.classList.contains('favb')){b.title=on?'Favourite: shown first on the People page. Click to remove':'Make a favourite: shown first on the People page';
  ntoast(on?'Added to favourites: shown first on People':'Removed from favourites',2500);return}
 b.title=on?'Favourite: shown first. Click to remove':'Make a favourite: shown first';
 const card=b.closest('.pcw[data-pid]');if(card)cardMove(card,on?'fav':'named',on?'end':'start');
 ntoast(on?'Added to favourites: now under ★ Favourites':'Removed from favourites',2500)}
async function cardHide(id,b,h){const card=b.closest('.pcw[data-pid]');const j=await apiq('/api/person/'+id+'/hide',{hidden:h});if(!j)return;
 undoShow(j.label);ntoast(j.label+(h?': it’s under Hidden now':': it’s in People again')+'. Ctrl+Z undoes it.',3500);if(card)cardGone(card)}
function cardRename(id,b){const card=b.closest('.pcw[data-pid]'),a=card.querySelector('.pcard'),n=a.querySelector('.n');
 if(card.querySelector('input.rn'))return;const old=card.dataset.name||'';
 const inp=document.createElement('input');inp.className='rn';inp.value=old;inp.placeholder='Type a name';inp.autocomplete='off';inp.spellcheck=false;
 n.style.display='none';n.after(inp);card.classList.add('editing');
 inp.addEventListener('click',e=>{e.preventDefault();e.stopPropagation()});
 let busy=false,closed=false;
 const close=()=>{if(closed)return;closed=true;inp.remove();box.remove();n.style.display='';card.classList.remove('editing')};
 const save=async v=>{if(busy||closed)return;v=(v==null?inp.value:v).trim();if(v===old){close();return}busy=true;
  if(!v&&!confirm('Remove the name “'+old+'”? The group stays, without a name.')){busy=false;inp.focus();return}
  const ex=v&&(await people()).find(p=>p.id!==id&&p.name.toLowerCase()===v.toLowerCase());
  if(ex&&!confirm('“'+ex.name+'” is already a person ('+ex.n.toLocaleString()+' photos). Merge this group into '+ex.name+'?')){busy=false;inp.focus();return}
  const j=await apiq('/api/person/'+id+'/rename',{name:ex?ex.name:v});close();if(!j)return;undoShow(j.label);ntoast(j.label+'. Ctrl+Z undoes it.',3500);
  if(ex){cardGone(card);return}
  card.dataset.name=v;n.textContent=v||'Add a name';a.classList.toggle('unnamed',!v);
  card.querySelector('.ren').title=v?'Rename':'Give a name';const f=card.querySelector('.fav');
  if(v&&!old){f.hidden=false;cardMove(card,'named','start')}
  else if(!v&&old){f.hidden=true;f.classList.remove('on');cardMove(card,'unnamed','start')}
  else{card.classList.add('flash');setTimeout(()=>card.classList.remove('flash'),1500)}};
 const box=acAttach(inp,{allowNew:true,exclude:id,onPick:p=>save(p.name),onCancel:close});
 inp.addEventListener('keydown',e=>{if(e.key==='Enter'&&!inp.value.trim()){e.preventDefault();save('')}});
 inp.addEventListener('blur',()=>setTimeout(()=>{if(document.activeElement!==inp)save()},200));
 inp.focus();inp.select()}
// Calendar and Places: ?person=1,2,3 picks people (only the photos they're all in), up to WHO_MAX
const WHO_MAX=5;
function whoIds(p){return (new URL(location.href).searchParams.get(p)||'').split(',').filter(x=>/^[0-9]+$/.test(x)).map(Number)}
function whoGo(p,ids){const u=new URL(location.href);if(ids.length)u.searchParams.set(p,ids.join(','));else u.searchParams.delete(p);
 ['who','page','show','start','box','photo'].forEach(k=>u.searchParams.delete(k));location.href=u.toString().replace(/%2C/g,',')}
function whoDel(b){whoGo(b.dataset.param,whoIds(b.dataset.param).filter(x=>x!==+b.dataset.id))}
addEventListener('DOMContentLoaded',()=>{document.querySelectorAll('.whoin').forEach(t=>{const p=t.dataset.param,ids=whoIds(p);
 acAttach(t,{allowNew:false,onPick:x=>{if(ids.length>=WHO_MAX){ntoast('Up to '+WHO_MAX+' people at once',2500);t.value=''}
  else if(!ids.includes(x.id))whoGo(p,[...ids,x.id]);else t.value=''},onCancel:()=>{t.value='';t.blur()}});
 t.addEventListener('keydown',e=>{if(e.key==='Backspace'&&!t.value&&ids.length)whoGo(p,ids.slice(0,-1))})})});
const SVG_CAL='<svg class="ic" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>';
const SVG_PIN='<svg class="ic" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 10c0 5-5.5 10.2-7.4 11.8a1 1 0 0 1-1.2 0C9.5 20.2 4 15 4 10a8 8 0 0 1 16 0"/><circle cx="12" cy="10" r="3"/></svg>';
// ---- Search by what's in the photo: turning it on, and how far it got
async function lookStart(b){b.disabled=true;await apiq('/api/look/start',{});location.reload()}
async function lookStop(b){b.disabled=true;await apiq('/api/look/stop',{})}
async function lookPoll(){const box=document.querySelector('[data-look=running]');if(!box)return;let j;try{j=await (await fetch('/api/look/status')).json()}catch(e){return}
 if(j.state!=='running'){location.reload();return}
 box.querySelector('.lookt').textContent=j.text;box.querySelector('.lookbar i').style.width=(j.total?100*j.done/j.total:0).toFixed(1)+'%';setTimeout(lookPoll,1500)}
addEventListener('DOMContentLoaded',lookPoll);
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
async function nvGo(what){const j=await apiq('/api/nvidia/'+what,{});if(j)devShow(j)}
// ---- relations (a person's page)
function relInit(){const t=document.querySelector('.relpage .relwho');if(!t||t._ac)return;t._ac=1;
 acAttach(t,{allowNew:false,onPick:async x=>{const r=await apiq('/api/relations',{pid:+t.dataset.pid,other:x.id,role:document.querySelector('.relpage .relrole').value});
  if(r)location.reload();else t.value=''},onCancel:()=>{t.value='';t.blur()}})}
async function relNo(a,b,base){const r=await apiq('/api/relations/reject',{a,b,base});if(r)location.reload()}
async function relDel(a,b,base){const r=await apiq('/api/relations/delete',{a,b,base});if(r)location.reload()}
// ---- People map: bubbles pushed apart, lines pulling together; laid out here, then drag, zoom, click
// ---- Family tree, around one person. Each person's children are laid out under them, so every couple sits over its
// own children (a spouse's own parents go above the spouse). Cards: photo, name, how they're related to the person
// in the middle; soft lines with rounded corners; the generations named down the left.
function familyTree(D){const svg=document.getElementById('pmap'),side=document.getElementById('pmside'),NS='http://www.w3.org/2000/svg';
 const CW=116,CH=142,GX=20,GB=44,RY=215,PR=31,RC=12;
 const N0=D.nodes.map(([id,name,n,cover,fam,lv,role])=>({id,name,n,cover,fam,lv,role:role||'',x:null}));const by=Object.fromEntries(N0.map(n=>[n.id,n]));
 const LA=D.links.map(([a,b,base,ra,rb,au])=>({a:by[a],b:by[b],base,ra,rb,au}));
 const put=(m,k,v)=>{if(!m.has(k))m.set(k,new Set());m.get(k).add(v)},get=(m,k)=>[...(m.get(k)||[])];
 // around one person: the people of the level picked on the slider (see ftLevel)
 const me=D.focus&&by[D.focus],keep=me&&D.deg?ftLevel(LA,me,D.deg):new Set(N0);
 const N=N0.filter(n=>keep.has(n)),L=LA.filter(l=>keep.has(l.a)&&keep.has(l.b));
 const par=new Map(),kid=new Map(),sp=new Map(),sib=new Map();
 const ex=new Map();
 for(const l of L){if(l.base==='parent'){put(par,l.b,l.a);put(kid,l.a,l.b)}else if(l.base==='spouse'){put(sp,l.a,l.b);put(sp,l.b,l.a)}
  else if(l.base==='exspouse'){put(ex,l.a,l.b);put(ex,l.b,l.a)}
  else if(/^(sibling|halfsibling|stepsibling)$/.test(l.base)){put(sib,l.a,l.b);put(sib,l.b,l.a)}}  // not sibling-in-law
 // blocks: a person (and spouse) over their children's blocks
 const claimed=new Set(),ord=(a,b)=>b.n-a.n;
 // someone who married into a family that is also on the tree goes at an end of their siblings, so that family
 // (their spouse's parents and siblings) has room on the outside
 const jm=new Map(),joins=c=>{if(jm.has(c))return jm.get(c);jm.set(c,false);  // they, or anyone below them
  const v=get(sp,c).some(s=>get(par,s).length>0)||get(kid,c).some(k=>k.lv>c.lv&&joins(k));jm.set(c,v);return v};
 // a block: a person and their partners shown (one on each side: partner, person, partner), over their children
 // partners: spouses first, then the other parent of one of their children (not set as a couple, with no spouse of
 // their own shown), so a child's two parents are always side by side
 const cop=p=>{const o=new Set();for(const c of get(kid,p))for(const q of get(par,c))if(q!==p&&!get(sp,q).length)o.add(q);return[...o]};
 // then an ex (when they have no new spouse shown: else they go with the new one)
 const mk=p=>{const sps=[...new Set([...get(sp,p).sort(ord),...get(ex,p).filter(q=>!get(sp,q).length).sort(ord),...cop(p).sort(ord)])]
   .filter(x=>!claimed.has(x)&&x.lv===p.lv).slice(0,2);for(const x of sps)claimed.add(x);
  const mem=sps.length===2?[sps[1],p,sps[0]]:[p,...sps];
  let ks=[];for(const m of mem)for(const c of get(kid,m).sort(ord))if(!claimed.has(c)&&!ks.includes(c)&&c.lv>p.lv)ks.push(c);
  const out=ks.filter(joins),rest=ks.filter(c=>!joins(c));
  if(out.length)ks=(out.length>1?[out[0]]:[]).concat(rest,out.slice(out.length>1?2:0),out.length>1?[out[1]]:[]);
  for(const c of ks)claimed.add(c);const ch=ks.map(mk);
  const own=mem.length*CW+(mem.length-1)*GX,cw=ch.reduce((t,b)=>t+b.w,0)+Math.max(0,ch.length-1)*GB;return{p,mem,ch,own,cw,w:Math.max(own,cw)}};
 const owner=new Map();  // person -> the block they were placed in (its left edge and width, children included)
 const place=(b,x0)=>{b.x0=x0;let x=x0+(b.w-b.own)/2+CW/2;for(const m of b.mem){m.x=x;x+=CW+GX;owner.set(m,b)}let c=x0+(b.w-b.cw)/2;
  // each child under the parent(s) they belong to: children of a couple under the couple, a child of only one of
  // them (a half-sibling) on that parent's outer side
  const at=k=>{const is=get(par,k.p).map(q=>b.mem.indexOf(q)).filter(i=>i>=0);return is.length?is.reduce((t,i)=>t+i,0)/is.length:(b.mem.length-1)/2};
  const kids=b.ch.map((k,i)=>({k,i,v:at(k)})).sort((u,w)=>(u.v-w.v)||(u.i-w.i)).map(o=>o.k);
  kids.forEach((k,i)=>{if(k.mem.length===2&&i===0&&kids.length>1)k.mem.reverse();  // a spouse who married in: on the outer side
   place(k,c);c+=k.w+GB})};
 // 1. the family of the person in the middle: their ancestors' trees (or their own, if no parents are shown)
 const anc=new Set();if(me){let fr=[me];while(fr.length){const nx=[];for(const n of fr)for(const p of get(par,n))if(!anc.has(p)){anc.add(p);nx.push(p)}fr=nx}}
 const roots=N.filter(n=>!get(par,n).length).sort((a,b)=>(anc.has(b)-anc.has(a))||(a.lv-b.lv)||(b.n-a.n));
 const right=()=>Math.max(0,...N.filter(n=>n.x!=null).map(n=>n.x+CW/2));
 const placeRoot=r=>{claimed.add(r);const b=mk(r);place(b,N.some(n=>n.x!=null)?right()+GB*1.6:0)};
 // 2. in-laws, one generation at a time outwards: someone not placed yet with a child already on the tree goes over
 // that child; their other children go beyond that child's whole branch (everyone below them), where there's room
 const below=ks=>{const seen=new Set(),fr=[...ks];while(fr.length){const n=fr.pop();if(seen.has(n))continue;seen.add(n);
   for(const s of get(sp,n))if(s.x!=null&&s.lv===n.lv)fr.push(s);for(const c of get(kid,n))if(c.x!=null&&c.lv>n.lv)fr.push(c)}return seen};
 const attach=()=>{for(;;){const cand=N.filter(n=>!claimed.has(n)&&get(kid,n).some(c=>c.x!=null));if(!cand.length)return;
   const u=cand.sort((a,b)=>(b.lv-a.lv)||(b.n-a.n))[0];claimed.add(u);const b=mk(u);
   const placedKids=[...new Set(b.mem.flatMap(m=>get(kid,m)).filter(c=>c.x!=null))];
   const br=below(placedKids),xs0=[...br].map(n=>n.x),lo=Math.min(...xs0)-CW/2,hi=Math.max(...xs0)+CW/2;
   const others=N.filter(n=>n.x!=null&&!br.has(n)&&n.lv>=Math.min(...placedKids.map(k=>k.lv)));
   const left=others.some(n=>n.x>hi)&&!others.some(n=>n.x<lo);
   let c=left?lo-GB-b.cw:hi+GB;for(const ch of b.ch){place(ch,c);c+=ch.w+GB}
   const xs=[...placedKids.map(q=>q.x),...b.ch.flatMap(ch=>ch.mem.map(m=>m.x))];let cx=(Math.min(...xs)+Math.max(...xs))/2;
   const row=N.filter(n=>n.x!=null&&n.lv===u.lv&&!b.mem.includes(n)).map(n=>n.x);  // not in among others in their row
   if(row.length){const hit=row.some(x=>Math.abs(x-cx)<(b.own+CW)/2+GX);
    if(hit)cx=left?Math.min(...row)-CW-GB-(b.own-CW)/2:Math.max(...row)+CW+GB+(b.own-CW)/2}
   let x=cx-(b.own-CW)/2;for(const m of b.mem){m.x=x;x+=CW+GX;owner.set(m,b)}}};
 // one ancestor's tree first; the other sides then go over their own child (step 2), not out at the end
 for(const r of roots)if(!claimed.has(r)&&(anc.has(r)||r===me)){placeRoot(r);attach()}
 attach();
 // 3. other families, and people only joined by a sibling (next to that sibling); their in-laws as above
 for(const r of roots){if(claimed.has(r))continue;const placedSib=get(sib,r).find(c=>c.x!=null);
  if(placedSib&&!get(kid,r).length&&!get(sp,r).length){claimed.add(r);r.x=placedSib.x+CW+GX}else placeRoot(r);attach()}
 for(const n of N)if(n.x==null)n.x=right()+GB+CW/2;
 // no overlaps: in each row, push cards right where they'd overlap
 const lvs=[...new Set(N.map(n=>n.lv))].sort((a,b)=>a-b),top=lvs[0];
 for(const v of lvs){const row=N.filter(n=>n.lv===v).sort((a,b)=>a.x-b.x);for(let i=1;i<row.length;i++){const need=row[i-1].x+CW+GX;if(row[i].x<need)row[i].x=need}}
 for(const n of N)n.y=(n.lv-top)*RY;
 const el=(t,a,p)=>{const e=document.createElementNS(NS,t);for(const k in a)e.setAttribute(k,a[k]);if(p)p.appendChild(e);return e};
 const defs=el('defs',{},svg),g=el('g',{},svg),gg=el('g',{},g),gl=el('g',{},g),gn=el('g',{},g);
 const path=(d,cls)=>el('path',{d,class:cls},gl);
 // the generations, named from the person in the middle
 const GEN={'-3':'Great-grandparents’ generation','-2':'Grandparents’ generation','-1':'Parents’ generation','0':'Their generation',1:'Children’s generation',2:'Grandchildren’s generation',3:'Great-grandchildren’s generation'};
 const minX=Math.min(...N.map(n=>n.x))-CW/2;
 if(me)for(const v of lvs){const t=GEN[v-me.lv];if(!t)continue;const e=el('text',{x:minX-26,y:(v-top)*RY+4,'text-anchor':'end',class:'ftgen'},gg);e.textContent=t}
 // couples: a line between them, a knot in the middle
 for(const l of L)if(l.base==='spouse'){const[a,b]=l.a.x<l.b.x?[l.a,l.b]:[l.b,l.a];
  if(a.y===b.y){path(`M${a.x+CW/2} ${a.y}H${b.x-CW/2}`,'ftsp');el('circle',{cx:(a.x+b.x)/2,cy:a.y,r:4.5,class:'ftknot'},gl)}else path(`M${a.x} ${a.y}L${b.x} ${b.y}`,'ftsp')}
 // exes: a dashed couple line, no knot, side by side only (else nothing: they'd cross the tree)
 for(const l of L)if(l.base==='exspouse'&&l.a.y===l.b.y&&Math.abs(l.a.x-l.b.x)<CW+GX+1){const[a,b]=l.a.x<l.b.x?[l.a,l.b]:[l.b,l.a];
  const mx=(a.x+b.x)/2;path(`M${a.x+CW/2} ${a.y}H${b.x-CW/2}`,'ftsp ftex');path(`M${mx-6} ${a.y+7}L${mx-1} ${a.y-7}M${mx+1} ${a.y+7}L${mx+6} ${a.y-7}`,'ftsp ftexm')}
 // parents -> children: a trunk from the couple (or the one parent) down to a bar over their children
 const groups=new Map();
 for(const c of N){const ps=get(par,c);if(!ps.length)continue;const k=ps.map(p=>p.id).sort().join(',');if(!groups.has(k))groups.set(k,{ps,cs:[]});groups.get(k).cs.push(c)}
 for(const{ps,cs}of groups.values()){const py=Math.max(...ps.map(p=>p.y));
  const couple=ps.length===2&&ps[0].y===ps[1].y&&((sp.get(ps[0])||new Set()).has(ps[1])||(ex.get(ps[0])||new Set()).has(ps[1])&&Math.abs(ps[0].x-ps[1].x)<CW+GX+1);
  const ax=couple?(ps[0].x+ps[1].x)/2:ps.reduce((t,p)=>t+p.x,0)/ps.length,y0=couple?py:py+CH/2+(ps.length>1?14:0);  // two parents, not a couple: from their bracket
  if(ps.length>1&&!couple){const lo=Math.min(...ps.map(p=>p.x)),hi=Math.max(...ps.map(p=>p.x));
   path(`M${lo} ${py+CH/2}V${py+CH/2+14}H${hi}V${py+CH/2}`,'ftl')}
  const below=cs.filter(c=>c.y>py);if(!below.length){for(const c of cs)for(const p of ps)path(`M${p.x} ${p.y}L${c.x} ${c.y}`,'ftl');continue}
  const lone=ps.length===1&&get(sp,ps[0]).some(q=>q.x!=null&&q.y===ps[0].y&&Math.abs(q.x-ps[0].x)<CW+GX+1);  // one of a couple
  const cy=Math.min(...below.map(c=>c.y))-CH/2,mid=Math.max(y0+18,(py+CH/2+cy)/2)+(ps.length>1&&!couple?14:0)-(lone?16:0);
  let d=`M${ax} ${y0}V${mid}`;
  for(const c of below){const ty=c.y-CH/2;if(Math.abs(c.x-ax)<1){d+=`M${ax} ${mid}V${ty}`;continue}
   const sg=c.x>ax?1:-1,r=Math.min(RC,Math.abs(c.x-ax)/2,(ty-mid)/2);d+=`M${ax} ${mid}H${c.x-sg*r}Q${c.x} ${mid} ${c.x} ${mid+r}V${ty}`}
  path(d,'ftl')}
 // siblings with no parent shown: a bracket above them (dashed: half- or step-siblings)
 for(const l of L)if(/^(sibling|halfsibling|stepsibling)$/.test(l.base)){if(get(par,l.a).some(p=>get(par,l.b).includes(p)))continue;if(l.base==='sibling'&&l.au)continue;
  const[a,b]=l.a.x<l.b.x?[l.a,l.b]:[l.b,l.a],y=Math.min(a.y,b.y)-CH/2-18;
  path(`M${a.x} ${a.y-CH/2}V${y+RC}Q${a.x} ${y} ${a.x+RC} ${y}H${b.x-RC}Q${b.x} ${y} ${b.x} ${y+RC}V${b.y-CH/2}`,'ftl'+(l.base==='sibling'?'':' half'))}
 // cards
 const short=s=>s.length>9?s.slice(0,8)+'…':s;
 for(const n of N){const cp=el('clipPath',{id:'tc'+n.id},defs);el('circle',{cy:-CH/2+PR+14,r:PR},cp);
  n.e=el('g',{class:'ftn'+(n===me?' me':''),transform:'translate('+n.x+','+n.y+')'},gn);
  el('rect',{x:-CW/2,y:-CH/2,width:CW,height:CH,rx:16,class:'ftcard'},n.e);
  el('circle',{cy:-CH/2+PR+14,r:PR+2,class:'ftph'},n.e);
  if(n.cover)el('image',{href:'/face/'+n.cover+'.jpg',x:-PR,y:-CH/2+14,width:2*PR,height:2*PR,'clip-path':'url(#tc'+n.id+')',preserveAspectRatio:'xMidYMid slice'},n.e);
  const t=el('text',{y:-CH/2+2*PR+38,'text-anchor':'middle',class:'ftname'},n.e);t.textContent=short(n.name);
  const r=el('text',{y:-CH/2+2*PR+56,'text-anchor':'middle',class:'ftrole'},n.e);r.textContent=n===me?'':n.role;
  const tt=el('title',{},n.e);tt.textContent=n.name+(n.role&&n!==me?' · '+n.role:'')}
 let vx=0,vy=0,vs=1;const view=()=>g.setAttribute('transform','translate('+vx+','+vy+') scale('+vs+')');
 const fit=()=>{const Wd=svg.clientWidth||900,Hd=svg.clientHeight||600;const a=minX-(me?150:20),b=Math.min(...N.map(n=>n.y))-CH/2-30,
   c=Math.max(...N.map(n=>n.x))+CW/2+20,e=Math.max(...N.map(n=>n.y))+CH/2+20;vs=Math.min(Wd/(c-a),Hd/(e-b),1.15);vx=Wd/2-vs*(a+c)/2;vy=Hd/2-vs*(b+e)/2;view()};
 svg.addEventListener('wheel',e=>{e.preventDefault();const rr=svg.getBoundingClientRect(),mx=e.clientX-rr.left,my=e.clientY-rr.top,k=Math.exp(-e.deltaY*.0015);
  vx=mx-(mx-vx)*k;vy=my-(my-vy)*k;vs*=k;view()},{passive:false});
 let drag=null;svg.addEventListener('pointerdown',e=>{drag={x:e.clientX,y:e.clientY,vx,vy,m:false,n:e.target.closest('.ftn')};svg.setPointerCapture(e.pointerId)});
 svg.addEventListener('pointermove',e=>{if(!drag)return;const dx=e.clientX-drag.x,dy=e.clientY-drag.y;if(Math.abs(dx)+Math.abs(dy)>3)drag.m=true;
  if(drag.m){vx=drag.vx+dx;vy=drag.vy+dy;view()}});
 svg.addEventListener('pointerup',()=>{const d=drag;drag=null;if(d&&!d.m)pick(d.n?N.find(n=>n.e===d.n):null)});
 const pick=n=>{for(const m of N)m.e.classList.toggle('on',m===n);if(!n){side.hidden=true;return}
  const rs=LA.filter(l=>l.a===n||l.b===n).map(l=>l.a===n?[l.b,l.rb]:[l.a,l.ra]);
  side.hidden=false;side.innerHTML='<div class="pmh">'+(n.cover?'<img src="/face/'+n.cover+'.jpg">':'')+'<div><b>'+esc(n.name)+'</b><div class="muted">'+
   n.n.toLocaleString()+' photos</div></div></div>'+(n!==me?'<a class="btn pri" href="/peoplemap?view=tree&deg='+(D.deg||2)+'&focus='+n.id+'">Show '+esc(n.name)+'’s family</a>':'')+
   '<a class="btn" href="/p/'+n.id+'?tab=family">Open '+esc(n.name)+'</a><div class="tlbl pmw">Family</div>'+
   rs.map(([m,r])=>'<a class="pmr" href="/p/'+m.id+'?tab=family">'+(m.cover?'<img src="/face/'+m.cover+'.jpg">':'')+'<span>'+esc(m.name)+'</span><span class="muted">'+esc(r)+'</span></a>').join('')};
 requestAnimationFrame(fit);if(window.__ftFit)removeEventListener('resize',window.__ftFit);window.__ftFit=fit;addEventListener('resize',fit);
 // the level arrows: down a level / up a level; the middle says which level and how many people; a click redraws (no reload)
 const lv=document.getElementById('ftlvl');
 if(lv&&me){const go=k=>{if(k<1||k>4||k===D.deg)return;const u=new URL(location.href);u.searchParams.set('deg',k);history.replaceState(null,'',u);
    for(const a of document.querySelectorAll('.ftpicks a,.pmside a'))a.href=a.href.replace(/deg=[0-9]/,'deg='+k);
    const fresh=svg.cloneNode(false);svg.replaceWith(fresh);side.hidden=true;familyTree(Object.assign({},D,{deg:k}))};
  const dn=lv.querySelector('.ftdn'),up=lv.querySelector('.ftup'),k=D.deg;
  lv.querySelector('.ftname').textContent=FT_LEVELS[k];lv.querySelector('.ftn').textContent=ftLevel(LA,me,k).size+' people';
  lv.querySelectorAll('.ftpip').forEach((p,i)=>p.classList.toggle('on',i<k));
  dn.classList.toggle('off',k<=1);up.classList.toggle('off',k>=4);
  dn.title=k>1?'Show less: back to '+FT_LEVELS[k-1]:'This is the smallest';
  up.title=k<4?'Show more: '+FT_ADD[k+1]+' ('+ftLevel(LA,me,k+1).size+' people)':'This is the biggest';
  dn.onclick=e=>{e.preventDefault();go(k-1)};up.onclick=e=>{e.preventDefault();go(k+1)}}
 ftWho(D.deg)}
const FT_LEVELS=['','Close family','+ Grandparents','+ Aunts, uncles & cousins','+ In-laws'];
const FT_ADD=['','','add grandparents and grandchildren','add aunts, uncles, cousins, nieces and nephews','add in-laws and great-grandparents'];
// who is in a level of the family tree, around one person:
// 1 parents, spouse, siblings, children; 2 + grandparents, grandchildren; 3 + aunts and uncles, cousins, nieces and nephews;
// 4 + great-grandparents, a spouse's parents and siblings, children's, siblings' and aunts' and uncles' spouses.
// Also the other parent of a child shown, when they're the partner of someone shown (so couples are drawn as couples).
function ftLevel(LA,me,lv){const m={par:new Map(),kid:new Map(),sp:new Map(),sib:new Map(),ex:new Map()};
 const put=(k,a,b)=>{if(!m[k].has(a))m[k].set(a,new Set());m[k].get(a).add(b)};
 for(const l of LA){if(l.base==='parent'){put('par',l.b,l.a);put('kid',l.a,l.b)}else if(l.base==='spouse'){put('sp',l.a,l.b);put('sp',l.b,l.a)}
  else if(/^(sibling|halfsibling|stepsibling)$/.test(l.base)){put('sib',l.a,l.b);put('sib',l.b,l.a)}
  else if(l.base==='exspouse'){put('ex',l.a,l.b);put('ex',l.b,l.a)}}
 const f=(k,xs)=>{const o=new Set();for(const x of xs)for(const y of m[k].get(x)||[])o.add(y);return o};
 const S=new Set([me]),add=xs=>{for(const x of xs)S.add(x)},I=[me];
 const P=f('par',I),B=f('sib',I),SP=f('sp',I),C=f('kid',I);add(P);add(B);add(SP);add(C);add(f('ex',I));
 if(lv>=2){add(f('par',P));add(f('kid',C))}
 if(lv>=3){const AU=f('sib',P);add(AU);add(f('kid',AU));add(f('kid',B))}
 if(lv>=4){add(f('par',f('par',P)));add(f('par',SP));add(f('sib',SP));add(f('sp',C));add(f('sp',B));add(f('sp',f('sib',P)))}
 for(const x of [...S])for(const q of m.par.get(x)||[])if(!S.has(q)&&[...(m.sp.get(q)||[])].some(y=>S.has(y)))S.add(q);
 return S}
function ftWho(deg){const who=document.querySelector('.ftwho');if(!who||who._ac)return;who._ac=1;
 acAttach(who,{allowNew:false,onPick:x=>{location.href='/peoplemap?view=tree&deg='+(deg||2)+'&focus='+x.id},onCancel:()=>{who.value='';who.blur()}})}
function peopleMap(D){const svg=document.getElementById('pmap'),side=document.getElementById('pmside'),NS='http://www.w3.org/2000/svg';
 const COL=['#5b8dff','#f2994a','#27ae60','#eb5757','#9b51e0','#2d9cdb','#f2c94c','#e05fa8','#6fcf97','#bb6bd9'];
 const maxn=Math.max(...D.nodes.map(n=>n[2])),N=D.nodes.map(([id,name,n,cover,c],k)=>({id,name,n,cover,c,
  r:14+30*Math.sqrt(n/maxn),x:Math.cos(k*2.4)*(60+k*9),y:D.family?D.nodes[k][5]*170+Math.sin(k*2.4)*20:Math.sin(k*2.4)*(60+k*9),lv:D.nodes[k][5]||0,vx:0,vy:0}));
 if(D.family)for(const n of N)n.r=Math.max(18,n.r*.8);
 const by=Object.fromEntries(N.map(n=>[n.id,n])),maxt=Math.max(...D.links.map(l=>l[2]),1);
 const L=D.family?D.links.map(([a,b,base,ra,rb,au])=>({a:by[a],b:by[b],base,ra,rb,au,t:1,w:/^(spouse|sibling)$/.test(base)?.5:.3}))
  :D.links.map(([a,b,t,w])=>({a:by[a],b:by[b],t,w}));
 const step=al=>{for(let i=0;i<N.length;i++){const p=N[i];for(let j=i+1;j<N.length;j++){const q=N[j];let dx=q.x-p.x,dy=q.y-p.y,d2=dx*dx+dy*dy+.01;
   const d=Math.sqrt(d2),min=p.r+q.r+(D.family?46:14);let f=3600*al/d2;if(d<min)f+=(min-d)*.5*al;dx/=d;dy/=d;p.vx-=dx*f;p.vy-=dy*f;q.vx+=dx*f;q.vy+=dy*f}}
  for(const l of L){const dx=l.b.x-l.a.x,dy=l.b.y-l.a.y,d=Math.sqrt(dx*dx+dy*dy)+.01,want=l.a.r+l.b.r+55+150*(1-Math.min(1,l.w*2.2)),
   f=(d-want)*.04*al*(.3+l.w*3);l.a.vx+=dx/d*f;l.a.vy+=dy/d*f;l.b.vx-=dx/d*f;l.b.vy-=dy/d*f}
  if(D.family)for(const p of N)p.vy+=(p.lv*170-p.y)*.15*al;
  for(const p of N){p.vx-=p.x*.004*al;if(!D.family)p.vy-=p.y*.004*al;if(p.fix)continue;p.vx*=.6;p.vy*=.6;p.x+=p.vx;p.y+=p.vy}};
 for(let k=0;k<420;k++)step(Math.max(.05,1-k/420));
 const el=(t,a,p)=>{const e=document.createElementNS(NS,t);for(const k in a)e.setAttribute(k,a[k]);if(p)p.appendChild(e);return e};
 const defs=el('defs',{},svg),g=el('g',{},svg),gl=el('g',{},g),gn=el('g',{},g);
 for(const l of L){if(D.family){l.e=el('line',{class:'pml rel-'+l.base+(l.au?' auto':''),'stroke-width':l.au?2:3},gl);continue}
  l.e=el('line',{class:'pml','stroke-width':1+6*Math.sqrt(l.t/maxt)},gl);
  const tt=el('title',{},l.e);tt.textContent=l.a.name+' & '+l.b.name+': '+l.t.toLocaleString()+' photos together';
  l.e.addEventListener('click',()=>location.href='/together?ids='+l.a.id+','+l.b.id)}
 for(const n of N){const cp=el('clipPath',{id:'pc'+n.id},defs);el('circle',{r:n.r},cp);
  n.e=el('g',{class:'pmn'},gn);const col=n.c>=0?COL[n.c%COL.length]:'#9097a3';
  el('circle',{r:n.r+3,fill:col},n.e);
  if(n.cover)el('image',{href:'/face/'+n.cover+'.jpg',x:-n.r,y:-n.r,width:2*n.r,height:2*n.r,'clip-path':'url(#pc'+n.id+')',preserveAspectRatio:'xMidYMid slice'},n.e);
  const t=el('text',{y:n.r+15,'text-anchor':'middle',class:'pmt'},n.e);t.textContent=n.name;
  const tt=el('title',{},n.e);tt.textContent=n.name+': '+n.n.toLocaleString()+' photos'}
 const draw=()=>{for(const l of L){l.e.setAttribute('x1',l.a.x);l.e.setAttribute('y1',l.a.y);l.e.setAttribute('x2',l.b.x);l.e.setAttribute('y2',l.b.y)}
  for(const n of N)n.e.setAttribute('transform','translate('+n.x+','+n.y+')')};
 // view: fit everything, then wheel zooms and dragging the background pans
 let vx=0,vy=0,vs=1;const fit=()=>{const W=svg.clientWidth||900,H=svg.clientHeight||600;let a=1e9,b=1e9,c=-1e9,e=-1e9;
  for(const n of N){a=Math.min(a,n.x-n.r);b=Math.min(b,n.y-n.r);c=Math.max(c,n.x+n.r);e=Math.max(e,n.y+n.r+20)}
  vs=Math.min(W/(c-a+40),H/(e-b+40),1.6);vx=W/2-vs*(a+c)/2;vy=H/2-vs*(b+e)/2;view()};
 const view=()=>g.setAttribute('transform','translate('+vx+','+vy+') scale('+vs+')');
 svg.addEventListener('wheel',e=>{e.preventDefault();const r=svg.getBoundingClientRect(),mx=e.clientX-r.left,my=e.clientY-r.top,k=Math.exp(-e.deltaY*.0015);
  vx=mx-(mx-vx)*k;vy=my-(my-vy)*k;vs*=k;view()},{passive:false});
 let drag=null,moved=false;
 svg.addEventListener('pointerdown',e=>{const ne=e.target.closest('.pmn');const n=ne&&N.find(x=>x.e===ne);moved=false;
  drag={n,x:e.clientX,y:e.clientY,vx,vy};svg.setPointerCapture(e.pointerId)});
 svg.addEventListener('pointermove',e=>{if(!drag)return;const dx=e.clientX-drag.x,dy=e.clientY-drag.y;if(Math.abs(dx)+Math.abs(dy)>3)moved=true;
  if(drag.n){drag.n.x+=dx/vs;drag.n.y+=dy/vs;drag.n.fix=true;drag.x=e.clientX;drag.y=e.clientY;for(let k=0;k<3;k++)step(.15);draw()}
  else{vx=drag.vx+dx;vy=drag.vy+dy;view()}});
 svg.addEventListener('pointerup',e=>{const d=drag;drag=null;if(d&&d.n){d.n.fix=false;if(!moved)pick(d.n)}else if(d&&!moved)pick(null)});
 // click someone: who they're with most
 const pick=n=>{for(const m of N)m.e.classList.toggle('dim',!!n&&m!==n&&!L.some(l=>(l.a===n&&l.b===m)||(l.b===n&&l.a===m)));
  for(const l of L){l.e.classList.toggle('dim',!!n&&l.a!==n&&l.b!==n);l.e.classList.toggle('hl',!!n&&(l.a===n||l.b===n))}
  if(!n){side.hidden=true;return}
  if(D.family){const rs=L.filter(l=>l.a===n||l.b===n).map(l=>l.a===n?[l.b,l.rb]:[l.a,l.ra]);
   side.hidden=false;side.innerHTML='<div class="pmh">'+(n.cover?'<img src="/face/'+n.cover+'.jpg">':'')+'<div><b>'+esc(n.name)+'</b><div class="muted">'+
    n.n.toLocaleString()+' photos</div></div></div><a class="btn" href="/p/'+n.id+'">Open '+esc(n.name)+'</a><div class="tlbl pmw">Family</div>'+
    rs.map(([m,r])=>'<a class="pmr" href="/p/'+m.id+'">'+(m.cover?'<img src="/face/'+m.cover+'.jpg">':'')+'<span>'+esc(m.name)+'</span><span class="muted">'+esc(r)+'</span></a>').join('');return}
  const w=L.filter(l=>l.a===n||l.b===n).map(l=>[l.a===n?l.b:l.a,l.t]).sort((p,q)=>q[1]-p[1]);
  side.hidden=false;side.innerHTML='<div class="pmh">'+(n.cover?'<img src="/face/'+n.cover+'.jpg">':'')+'<div><b>'+esc(n.name)+'</b><div class="muted">'+
   n.n.toLocaleString()+' photos</div></div></div><a class="btn" href="/p/'+n.id+'">Open '+esc(n.name)+'</a><div class="tlbl pmw">Most often with</div>'+
   w.map(([m,t])=>'<a class="pmr" href="/together?ids='+n.id+','+m.id+'">'+(m.cover?'<img src="/face/'+m.cover+'.jpg">':'')+'<span>'+esc(m.name)+'</span><span class="muted">'+t.toLocaleString()+'</span></a>').join('')};
 draw();requestAnimationFrame(fit);addEventListener('resize',fit)}
function txt(s){return (window.I18N&&I18N.tr(s))||s}  // the shown text, as it reads once translated
function infInit(){const pg=document.querySelector('.pager[data-inf]'),grid=pg&&pg.previousElementSibling;if(!grid)return;
 let next=pg.querySelector('[data-pg="next"]'),prev=pg.querySelector('[data-pg="prev"]'),job=null,failed=false;
 const msg=pg.querySelector('.infmsg');pg.classList.add('infon');
 const up=document.createElement('button');up.className='btn infup';up.textContent='↑ Show earlier';grid.before(up);
 const heads=g=>[...g.querySelectorAll(':scope>.month,:scope>.gsec')];
 const show=()=>{up.style.display=prev?'':'none';msg.textContent=failed?'':next?'Loading more…':'';
  pg.classList.toggle('inffail',failed)};
 const load=(a,dir)=>{if(job)return job;if(!a)return Promise.resolve();
  let href=a.href;
  if(dir>0&&pg.dataset.offset!=null){const u=new URL(href);u.searchParams.delete('page');  // People: from the cards shown now
   u.searchParams.set('start',+pg.dataset.offset+grid.querySelectorAll(':scope>[data-pid]').length);href=u.toString()}
  job=(async()=>{try{const get=async h=>new DOMParser().parseFromString(await (await fetch(h)).text(),'text/html');
   const doc=await get(href);
   const npg=doc.querySelector('.pager[data-inf]'),ng=npg&&npg.previousElementSibling;if(!ng)throw 0;
   const kids=[...ng.children];
   // photos taken off this page since (dropEls): the next batches start that many later, so the end of the batch
   // before comes again first (the photos already here are skipped below)
   const pu=new URL(href),pn=+pu.searchParams.get('page'),extra=[];
   if(dir>0&&window.DROPPED>0&&pn>1&&pg.dataset.offset==null){pu.searchParams.set('page',pn-1);
    const pd=await get(pu.toString()),pgg=pd.querySelector('.pager[data-inf]'),pk=pgg&&pgg.previousElementSibling;
    if(pk)extra.push(...[...pk.children].filter(k=>k.dataset&&k.dataset.view));window.DROPPED=0}
   const key=h=>h.dataset.sec||txt(h.textContent);
   if(dir>0){const h=heads(ng)[0],last=heads(grid).pop();  // the same month (or section) going on: no second heading
    if(h&&last&&key(h)===key(last)&&kids.indexOf(h)<=1){kids.splice(kids.indexOf(h),1);
     const k0=kids[0];if(k0&&k0.classList.contains('yanchor'))kids.shift()}
    let added=0;
    for(const k of [...extra,...kids]){if(k.id&&document.getElementById(k.id))k.removeAttribute('id');
     if(k.dataset.pid&&grid.querySelector(':scope>[data-pid="'+k.dataset.pid+'"]'))continue;
     if(k.dataset.view&&grid.querySelector(':scope>[data-view="'+k.dataset.view+'"]'))continue;grid.appendChild(k);added++}
    next=added?npg.querySelector('[data-pg="next"]'):null}
   else{const h=heads(grid)[0],last=heads(ng).pop(),y0=window.scrollY,hh=document.documentElement.scrollHeight;
    if(h&&last&&txt(h.textContent)===txt(last.textContent)&&[...grid.children].indexOf(h)<=1){const a0=grid.firstElementChild;
     if(a0&&a0.classList.contains('yanchor')&&a0!==h)a0.remove();h.remove()}
    for(const k of kids)if(k.id){const old=document.getElementById(k.id);if(old)old.remove()}
    grid.prepend(...kids);window.scrollTo(0,y0+document.documentElement.scrollHeight-hh);
    prev=npg.querySelector('[data-pg="prev"]')}
   if(dir>0){const pn=pg.querySelector('[data-pg="next"]');if(pn&&next)pn.href=next.href}
  }catch(e){failed=true}job=null;show();setTimeout(check,50)})();show();return job};
 const check=()=>{if(failed||!next||job)return;if(pg.getBoundingClientRect().top<innerHeight+1500)load(next,1)};
 up.onclick=()=>load(prev,-1);addEventListener('scroll',check,{passive:true});addEventListener('resize',check);
 INF={can:d=>!failed&&!!(d>0?next:prev),more:d=>load(d>0?next:prev,d),check};show();check()}
addEventListener('DOMContentLoaded',infInit);
function calKeys(p,n){document.addEventListener('keydown',e=>{if((typeof VI!=='undefined'&&VI>=0)||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey||e.shiftKey)return;
 if(e.key==='ArrowLeft'&&p)location.href=p;else if(e.key==='ArrowRight'&&n)location.href=n})}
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
 if(h){set();addEventListener('resize',set)}
 document.querySelectorAll('details.help').forEach(d=>{try{if(localStorage.getItem('help')==='1')d.open=true}catch(e){}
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
async function api(url,body,go){toast('Working…');const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})});
 const j=await r.json();if(j.error){toast(j.error);return}
 if(j.msg)try{sessionStorage.setItem('toast',j.msg)}catch(e){}
 if(go===true){try{history.scrollRestoration='manual'}catch(e){}scrollTo(0,0);location.reload()}  // reload at the top
 else if(go||j.go)goAway(go||j.go);else location.reload()}
function undo(){api('/api/undo')}
function delRow(ids){if(confirm('Delete '+ids.length+' face'+(ids.length>1?'s':'')+' in this photo from Whoto? The photo stays. (Undo can bring them back.)'))api('/api/faces/delete',{ids:ids})}
function delSel(){if(confirm('Delete '+sel.size+' face'+(sel.size>1?'s':'')+' from Whoto? They won\'t be used for grouping, and '+
 'rescanning won\'t bring them back. (Undo can.)'))selAct('/api/faces/delete',{ids:[...sel]})}
function esc(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}

// ---- name suggestions: type part of a name, pick with ↑↓ + Enter or the mouse
let PEOPLE=null;
function people(){if(!PEOPLE)PEOPLE=fetch('/api/people').then(r=>r.json()).catch(()=>{PEOPLE=null;return []});return PEOPLE}
function acRank(n,q){n=n.toLowerCase();if(!q)return 5;if(n===q)return 0;if(n.startsWith(q))return 1;
 if(n.split(/[\s\-_.·,()]+/).some(w=>w.startsWith(q)))return 2;if(n.includes(q))return 3;
 let i=0;for(const ch of n){if(ch===q[i])i++;if(i===q.length)return 4}return -1}
function acMark(name,q){const i=q?name.toLowerCase().indexOf(q):-1;if(i<0)return esc(name);
 return esc(name.slice(0,i))+'<b>'+esc(name.slice(i,i+q.length))+'</b>'+esc(name.slice(i+q.length))}
// o: {onPick(person or {new:true,name}), onCancel, allowNew, exclude: person id}
function acAttach(inp,o){const box=document.createElement('div');box.className='ac';document.body.appendChild(box);let items=[],hi=-1,seq=0;
 const place=()=>{const r=inp.getBoundingClientRect();box.style.left=Math.max(8,Math.min(r.left,innerWidth-box.offsetWidth-8))+'px';
  box.style.top=(r.bottom+4)+'px';box.style.minWidth=Math.max(r.width,300)+'px'};
 const hl=()=>box.querySelectorAll('.aci').forEach((e,i)=>{e.classList.toggle('on',i===hi);if(i===hi)e.scrollIntoView({block:'nearest'})});
 const render=async()=>{const my=++seq;const all=await people();if(my!==seq||document.activeElement!==inp)return;
  const raw=inp.value.trim(),q=raw.toLowerCase();
  items=all.filter(p=>p.id!==o.exclude).map(p=>[acRank(p.name,q),p]).filter(x=>x[0]>=0)
   .sort((a,b)=>a[0]-b[0]||b[1].n-a[1].n).slice(0,q?(o.extra?8:12):8).map(x=>x[1]);
  if(o.extra&&raw){const ex=await o.extra(raw);if(my!==seq||document.activeElement!==inp)return;
   if(ex.length&&items.length&&acRank(items[0].name,q)>1)items=ex.concat(items);else items=items.concat(ex)}
  if(o.extra&&raw)items.push({search:true,url:'/search?q='+encodeURIComponent(raw),q:raw});
  if(o.allowNew&&raw&&!all.some(p=>p.name.toLowerCase()===q))items.push({new:true,name:raw});
  hi=items.length&&q?0:-1;
  box.innerHTML=items.map((p,i)=>p.search?`<div class="aci ext" data-i="${i}"><span class="acx">${SVG_FIND}</span><span class="acn"><span>Search photos for</span> <b class="notr">${esc(p.q)}</b></span></div>`:p.url?`<div class="aci ext" data-i="${i}"><span class="acx">${p.kind==='place'?SVG_PIN:SVG_CAL}</span>`+
   `<span class="acn">${esc(p.label)}</span><span class="acc">${p.n.toLocaleString()} photo${p.n>1?'s':''}</span></div>`:p.new?`<div class="aci new" data-i="${i}"><span class="acn">＋ New person “${esc(p.name)}”</span></div>`:
   `<div class="aci" data-i="${i}"><img src="/face/${p.cover}.jpg" alt=""><span class="acn">${acMark(p.name,q)}</span>`+
   `<span class="acc">${p.n.toLocaleString()} photo${p.n>1?'s':''}${p.hidden?' · hidden':''}</span></div>`).join('')
   ||`<div class="acnone">${q?(o.extra?'Nothing found for “':'No one named “')+esc(raw)+'”':'No named people yet'}</div>`;
  box.style.display='block';place();hl()};
 const pick=i=>{const p=items[i];if(!p)return;box.style.display='none';o.onPick(p)};
 inp.addEventListener('input',render);inp.addEventListener('focus',render);
 inp.addEventListener('blur',()=>setTimeout(()=>{if(document.activeElement!==inp)box.style.display='none'},150));
 inp.addEventListener('compositionend',render);  // typing with an input method (e.g. pinyin)
 inp.addEventListener('keydown',e=>{const open=box.style.display==='block';
  if(e.key==='ArrowDown'&&open){hi=Math.min(hi+1,items.length-1);hl();e.preventDefault()}
  else if(e.key==='ArrowUp'&&open){hi=Math.max(hi-1,0);hl();e.preventDefault()}
  else if(e.key==='Enter'){e.preventDefault();if(open&&hi>=0)pick(hi);else if(o.allowNew&&inp.value.trim())o.onPick({new:true,name:inp.value.trim()})}
  else if(e.key==='Escape'){e.stopPropagation();box.style.display='none';o.onCancel&&o.onCancel()}});
 box.addEventListener('mousedown',e=>{const it=e.target.closest('.aci');e.preventDefault();if(it)pick(+it.dataset.i)});
 addEventListener('scroll',()=>{if(box.style.display==='block')place()},true);addEventListener('resize',()=>{if(box.style.display==='block')place()});
 return box}
// a small window asking for a person; resolves to the person picked (or {new:true,name}), or null
function pickPerson(title,o={}){return new Promise(res=>{const m=document.createElement('div');m.className='pmodal';
 m.innerHTML=`<div class="pbox"><div class="ptitle">${esc(title)}</div><input type="text" placeholder="Type a name…" autocomplete="off" spellcheck="false">`+
  `<div class="muted phint">Type part of a name · ↑↓ to choose · Enter to pick · Esc to cancel</div></div>`;
 document.body.appendChild(m);const inp=m.querySelector('input');let box=null,done=false;
 const close=v=>{if(done)return;done=true;m.remove();if(box)box.remove();res(v)};
 box=acAttach(inp,{allowNew:o.allowNew!==false,exclude:o.exclude,onPick:close,onCancel:()=>close(null)});
 m.addEventListener('mousedown',e=>{if(e.target===m)close(null)});setTimeout(()=>inp.focus(),0)})}
// the name box at the top of a person's page
function titleAttach(inp){const pid=+inp.dataset.pid,orig=inp.value;let busy=false;
 const save=async v=>{v=v.trim();if(busy||v===orig)return;busy=true;
  const ex=v&&(await people()).find(p=>p.id!==pid&&p.name.toLowerCase()===v.toLowerCase());
  if(ex&&!confirm(`“${ex.name}” is already a person (${ex.n.toLocaleString()} photos). Merge this group into ${ex.name}?`)){inp.value=orig;busy=false;inp.blur();return}
  api('/api/person/'+pid+'/rename',{name:ex?ex.name:v})};
 acAttach(inp,{allowNew:true,exclude:pid,onPick:p=>{inp.value=p.name;save(p.name)},onCancel:()=>{inp.value=orig;inp.blur()}});
 inp.addEventListener('blur',()=>setTimeout(()=>{if(!busy&&document.activeElement!==inp)save(inp.value)},200))}
function photosWith(pid,who){pickPerson('Photos of '+who+' with…',{exclude:pid,allowNew:false}).then(p=>{if(p)location.href='/together?ids='+pid+','+p.id})}
// Together: add people one by one; the page shows the photos they're all in
addEventListener('DOMContentLoaded',()=>{const t=document.getElementById('tadd');if(!t)return;
 const go=ids=>{const u=new URL(t.dataset.go||location.href,location.origin);u.searchParams.set('ids',ids.join(','));u.searchParams.delete('page');u.searchParams.set('add','1');location.href=u};
 const ids=t.dataset.ids?t.dataset.ids.split(',').map(Number):[];
 acAttach(t,{allowNew:false,onPick:p=>{if(ids.length>=WHO_MAX){ntoast('Up to '+WHO_MAX+' people at once',2500);t.value=''}
  else if(!ids.includes(p.id))go([...ids,p.id]);else t.value=''},onCancel:()=>{t.value='';t.blur()}});
 t.addEventListener('keydown',e=>{if(e.key==='Backspace'&&!t.value&&ids.length)go(ids.slice(0,-1))});
 if((!ids.length&&!t.dataset.nofocus)||new URLSearchParams(location.search).get('add'))t.focus()});
addEventListener('DOMContentLoaded',()=>{const f=document.getElementById('find');
 if(f)acAttach(f,{allowNew:false,extra:findMore,onPick:p=>{location.href=p.url||'/p/'+p.id},onCancel:()=>{f.value='';f.blur()}});
 const nm=document.getElementById('nm');if(nm)titleAttach(nm)});
document.addEventListener('keydown',e=>{if(e.key==='/'&&!/INPUT|TEXTAREA/.test(e.target.tagName)&&VI<0){const f=document.getElementById('find');if(f){e.preventDefault();f.focus()}}});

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
  if(els.length&&g&&!g.querySelector('.face'))location.reload();else if(typeof INF!=='undefined'&&INF)INF.check()},200)}
async function selAct(url,body){const j=await apiq(url,body);if(!j)return;if(j.go){location.href=j.go;return}
 dropEls([...document.querySelectorAll('.face.sel')]);sel.clear();upd();setUndo(j.label);utoast(j.label||'Done')}
async function apiq(url,body){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})});
 const j=await r.json();if(j.error){toast(j.error);return null}PEOPLE=null;return j}
async function faceAct(a,fid,pid){let r=null;
 if(a==='open'){location.href='/p/'+pid;return}
 if(a==='name'){const p=await pickPerson('Who is this?',{exclude:pid});if(!p)return;r=await apiq('/api/faces/assign',{ids:[fid],name:p.name})}
 else if(a==='confirm')r=await apiq('/api/faces/confirm',{ids:[fid],person:pid});
 else if(a==='remove')r=await apiq('/api/faces/remove',{ids:[fid],person:pid});
 else if(a==='delete')r=await apiq('/api/faces/delete',{ids:[fid]});
 if(!r)return;
 if(VI<0&&a!=='confirm'){dropEls([...document.querySelectorAll('.face[data-id="'+fid+'"]')]);setUndo(r.label);utoast(r.label||'Done')}
 else afterFace(r.label||'Done')}
// in the viewer: redraw its boxes and offer Undo; on a page: reload it
function afterFace(msg){if(VI>=0){VDIRTY=true;VED.add(VL[VI].dataset.view);setUndo(msg);vboxes(VL[VI].dataset.view);utoast(msg)}
 else{try{sessionStorage.setItem('toast',msg)}catch(e){}location.reload()}}
function utoast(msg){const e=document.getElementById('toast');e.innerHTML=esc(msg)+' · <a href="#" onclick="undoQ();return false"><u>Undo</u></a>';
 e.style.display='block';clearTimeout(e._t);e._t=setTimeout(()=>{e.style.display='none'},7000)}
async function undoQ(){const j=await apiq('/api/undo');if(!j)return;
 if(VI>=0){vboxes(VL[VI].dataset.view);const e=document.getElementById('toast');e.textContent=j.msg;clearTimeout(e._t);e._t=setTimeout(()=>{e.style.display='none'},3000)}
 else{try{sessionStorage.setItem('toast',j.msg)}catch(e){}location.reload()}}
// ---- Same person?: pick the groups that are the person
function gupd(){const s=[...document.querySelectorAll('.gcard.sel')],n=s.length;const c=document.getElementById('gselc');
 const nf=s.reduce((a,e)=>a+(+e.dataset.nf||0),0);
 if(c)c.textContent=n?n+' selected'+(nf?' · '+nf.toLocaleString()+' faces':''):'';document.querySelectorAll('[data-needg]').forEach(b=>b.disabled=!n);
 document.querySelectorAll('.bar.sticky').forEach(b=>b.classList.toggle('hassel',n>0))}
let LASTG=null;
function gtog(el,ev){if(ev&&ev.shiftKey&&LASTG&&LASTG.isConnected){const all=[...document.querySelectorAll('.gcard')];let a=all.indexOf(LASTG),b=all.indexOf(el);
  if(a>b)[a,b]=[b,a];const want=LASTG.classList.contains('sel');for(let i=a;i<=b;i++)all[i].classList.toggle('sel',want);document.getSelection().removeAllRanges()}
 else el.classList.toggle('sel');LASTG=el;gupd()}
function gall(q){document.querySelectorAll('.gcard').forEach(e=>e.classList.toggle('sel',!!q&&e.matches(q)));gupd()}
function gsend(target,restNo){const all=[...document.querySelectorAll('.gcard')];
 const yes=all.filter(e=>e.classList.contains('sel')).map(e=>+e.dataset.gid);
 const no=restNo?all.filter(e=>!e.classList.contains('sel')).map(e=>+e.dataset.gid):[];
 if(!yes.length&&!confirm('None of these '+all.length+' groups are this person?'))return;
 api('/api/suggest/batch',{target:target,yes:yes,no:no})}
document.addEventListener('keydown',e=>{if(!((e.ctrlKey||e.metaKey)&&!e.shiftKey&&e.key.toLowerCase()==='z')||e.target.tagName==='INPUT')return;
 if(VI>=0){e.preventDefault();undoQ()}else if(document.getElementById('undo')){e.preventDefault();undo()}});
addEventListener('DOMContentLoaded',()=>{let m=null;try{m=sessionStorage.getItem('toast');sessionStorage.removeItem('toast')}catch(e){}
 if(m){toast(m);setTimeout(()=>{document.getElementById('toast').style.display='none'},3000)}});
function ask(q,def){const v=prompt(q,def||'');return v&&v.trim()?v.trim():null}

// ---- photo viewer: click a photo; arrow keys / swipe to move, F = faces, Esc = close
let VL=[],VI=-1,VFACES=true,VTX=null;
function vel(id){return document.getElementById(id)}
function vbuild(){if(vel('viewer'))return;const o=document.createElement('div');o.id='viewer';
 o.innerHTML='<div class="vtop"><span id="vcount"></span><span id="vdate"></span><span id="vfile" class="vfile"></span><span class="sp"></span>'+
 '<span id="vzoom"></span><span id="vselbar" class="fselbar"></span><button title="Look at this photo again, more closely, for faces the scan missed" onclick="findFaces(VL[VI].dataset.view,this)">Find faces</button><button title="Drag a box around a face Whoto missed (A)" onclick="drawFace(vel(\'vstage\'))">Add face</button><button id="vdel" class="danger" title="Click faces to pick some, or delete every face (for photos of people you don\'t know). Delete key; Undo brings them back" onclick="fdel(VL[VI].dataset.view)">Delete all faces</button>'+
 '<button id="vfbtn" title="Show names on faces (F)">Faces</button><button id="vreveal" title="Open the folder with this photo selected (O)" onclick="reveal(VL[VI].dataset.view,this)">Show in folder</button><a id="vopen" class="btn" title="Open the photo page">Details</a><button title="Close (Esc)" onclick="vclose()">✕</button></div>'+
 '<button class="varrow l" title="Previous (←)" onclick="vstep(-1)">‹</button><div class="vwrap"><div class="vstage" id="vstage" data-zoom><img id="vimg" alt="" draggable="false"><div id="vboxes"></div></div></div>'+
 '<button class="varrow r" title="Next (→)" onclick="vstep(1)">›</button>';
 document.body.appendChild(o);vel('vfbtn').onclick=()=>{VFACES=!VFACES;vfaces()};
 o.addEventListener('click',e=>{if(e.target.classList.contains('vwrap'))vclose()});
 o.addEventListener('touchstart',e=>{VTX=e.touches[0].clientX},{passive:true});
 o.addEventListener('touchend',e=>{if(VTX===null||zget(vel('vstage')).s>1)return;const dx=e.changedTouches[0].clientX-VTX;VTX=null;if(Math.abs(dx)>50)vstep(dx<0?1:-1)})}
function vopen(i){VL=[...document.querySelectorAll('[data-view]')];if(!VL.length)return;vbuild();VI=Math.max(0,Math.min(i,VL.length-1));
 vel('viewer').classList.add('on');document.body.style.overflow='hidden';vshow()}
function vclose(){const o=vel('viewer');if(o)o.classList.remove('on');document.body.style.overflow='';if(FSEL)fselMode(false);
 const cur=VI>=0&&VL[VI]&&VL[VI].isConnected?VL[VI]:null;VI=-1;
 if(VDIRTY){VDIRTY=false;const ed=[...VED];VED.clear();vrefresh(ed)}  // faces changed in the viewer: the page follows
 if(cur)vspot(cur)}
// after the viewer changed faces: on this page, faces that went (deleted, moved to someone else) and photos the
// person is no longer in fade out where they are; nothing else moves
async function vrefresh(ids){const seg=location.pathname.split('/'),pid=seg[1]==='p'&&/^[0-9]+$/.test(seg[2]||'')?+seg[2]:null,uns=location.pathname==='/unsorted';
 const gone=[];
 for(const id of ids){let j;try{j=await (await fetch('/api/photo/'+id)).json()}catch(e){continue}
  const fs=new Map((j.faces||[]).map(f=>[f.id,f]));
  for(const a of document.querySelectorAll('.face [data-view="'+id+'"]')){const c=a.closest('.face'),f=fs.get(+c.dataset.id);
   if(!f||(pid&&f.pid!==pid)||(uns&&f.pid!=null))gone.push(c)}
  if(pid&&!(j.faces||[]).some(f=>f.pid===pid))for(const a of document.querySelectorAll('[data-view="'+id+'"]'))if(!a.closest('.face'))gone.push(a)}
 dropEls(gone)}
// the photo you were on: on screen (if it isn't), outlined for a moment
function vspot(el){const r=el.getBoundingClientRect(),hh=parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--hh'))||0;
 if(r.top<hh||r.bottom>innerHeight)el.scrollIntoView({block:'center'});
 el.classList.remove('vback');void el.offsetWidth;el.classList.add('vback');setTimeout(()=>el.classList.remove('vback'),1600)}

function vfaces(){vel('vboxes').style.display=VFACES?'':'none';vel('vfbtn').classList.toggle('pri',VFACES)}
function vshow(){const id=VL[VI].dataset.view;const img=vel('vimg');
 // hide the old photo at once: otherwise it stays on screen (with the new photo's face boxes) until the new one loads
 img.style.visibility='hidden';vel('vstage').classList.add('loading');vel('vstage').classList.remove('failed');zreset(vel('vstage'),true);
 img.onload=()=>{if(VL[VI]&&VL[VI].dataset.view===id){img.style.visibility='';vel('vstage').classList.remove('loading')}};
 img.onerror=()=>{if(VL[VI]&&VL[VI].dataset.view===id){vel('vstage').classList.remove('loading');vel('vstage').classList.add('failed')}};
 img.removeAttribute('src');img.src='/img/'+id+'.jpg';vel('vopen').href='/photo/'+id;
 vel('vcount').textContent=(VI+1)+' / '+VL.length;vel('vdate').textContent='';vel('vfile').textContent='';vel('vboxes').innerHTML='';vfaces();
 vel('vdel').style.display='none';fselUpd();vboxes(id);
 for(const k of [VI+1,VI-1,VI+2])if(VL[k])new Image().src='/img/'+VL[k].dataset.view+'.jpg'}  // ready before you get there
// the face boxes: click = open that person, right-click = name / confirm / remove / delete the face
// a face box's colour: named and confirmed (green), named by a guess (amber), a group without a name (white),
// in no group (white, dashed)
function boxKind(pid,named,conf){return !pid?'none':!named?'unnamed':conf?'named':'guess'}
const BOXTIP={named:'Named, confirmed by you',guess:'Named by Whoto’s guess: confirm it if it’s right',unnamed:'A group without a name',none:'Not in any group yet'};
function vboxes(id){fetch('/api/photo/'+id).then(r=>r.json()).then(j=>{if(VL[VI]&&VL[VI].dataset.view!==id)return;
  vel('vdate').textContent=(j.taken||'')+(j.place?' · '+j.place:'');vel('vfile').textContent=j.file;vel('vfile').title=j.path;
  const del=vel('vdel');del.style.display=j.faces.length?'':'none';
  del.textContent=j.faces.length>1?'Delete all '+j.faces.length+' faces':'Delete the face';
  const b=vel('vboxes');b.innerHTML='';for(const f of j.faces){const a=document.createElement('a');a.className='box '+boxKind(f.pid,f.pid&&f.name!=='Unnamed',f.conf);
   a.style.cssText=`left:${f.x1*100}%;top:${f.y1*100}%;width:${(f.x2-f.x1)*100}%;height:${(f.y2-f.y1)*100}%`;
   a.href=f.pid?'/p/'+f.pid:'/unsorted';a.title=BOXTIP[boxKind(f.pid,f.pid&&f.name!=='Unnamed',f.conf)]+' · click to select · right-click for options';
   Object.assign(a.dataset,{fid:f.id,pid:f.pid||'',name:f.pid&&f.name!=='Unnamed'?f.name:'',conf:f.conf?'1':'0'});
   const s=document.createElement('span');s.textContent=(f.name||'?')+(f.conf?' ✓':'');a.appendChild(s);b.appendChild(a)}
  fselUpd()})}
function vstep(d){const j=VI+d;if(j>=0&&j<VL.length){VI=j;vshow();return}
 if(INF&&INF.can(d)){const cur=VL[VI];INF.more(d).then(()=>{VL=[...document.querySelectorAll('[data-view]')];VI=VL.indexOf(cur);
  const k=VI+d;if(VI>=0&&k>=0&&k<VL.length){VI=k;vshow()}});return}
 const pg=document.querySelector('[data-pg="'+(d>0?'next':'prev')+'"]');
 if(pg)location.href=pg.href+'&view='+(d>0?'first':'last')}
document.addEventListener('click',e=>{const a=e.target.closest('[data-view]');if(!a||e.ctrlKey||e.metaKey||e.shiftKey||e.button)return;
 e.preventDefault();e.stopPropagation();vopen([...document.querySelectorAll('[data-view]')].indexOf(a))},true);
document.addEventListener('keydown',e=>{if(VI<0||e.target.tagName==='INPUT')return;
 if(e.key==='ArrowRight'){vstep(1);e.preventDefault()}else if(e.key==='ArrowLeft'){vstep(-1);e.preventDefault()}
 else if(e.key==='Escape'){if(FSEL||fselIds(vel('vstage')).length)fselMode(false);else vclose()}
 else if(e.key==='f'||e.key==='F'){VFACES=!VFACES;vfaces()}
 else if((e.key==='a'||e.key==='A')&&!e.ctrlKey&&!e.metaKey)drawFace(vel('vstage'))
 else if((e.key==='o'||e.key==='O')&&!e.ctrlKey&&!e.metaKey)reveal(VL[VI].dataset.view,vel('vreveal'))
 else if(e.key==='Delete'&&fselIds(vel('vstage')).length)fselDel(false)
 else if(e.key==='Delete'&&vel('vdel').style.display!=='none')delPhotoFaces(VL[VI].dataset.view)
 else if((e.key==='+'||e.key==='=')&&!e.ctrlKey)zstep(vel('vstage'),1.5);else if(e.key==='-'&&!e.ctrlKey)zstep(vel('vstage'),1/1.5)
 else if(e.key==='0'&&!e.ctrlKey)zreset(vel('vstage'))});
// remove every face in a photo (strangers): they aren't used for grouping and don't come back on a rescan
// a group's picture: ✎ shows their clearest faces to pick from; right-click a face: "Use as … picture"
async function setCover(pid,fid,img){const j=await apiq('/api/person/'+pid+'/cover',{face:fid});if(!j)return false;
 (img?[img]:document.querySelectorAll('#pcover')).forEach(e=>e.src='/face/'+fid+'.jpg');
 const t=document.getElementById('toast');t.textContent=j.label;t.style.display='block';clearTimeout(t._t);t._t=setTimeout(()=>{t.style.display='none'},2500);return true}
async function coverPick(pid,el){const img=el.parentNode.querySelector('img');let off=0;
 const m=document.createElement('div');m.className='pmodal';
 m.innerHTML='<div class="pbox cbox"><div class="ptitle">Pick a picture</div><div class="cpick"></div>'+
  '<div class="bar" style="margin:12px 0 0"><span class="muted cinfo"></span><span class="sp" style="flex:1"></span><button class="cmore">More faces</button><button class="ccancel">Cancel</button></div></div>';
 document.body.appendChild(m);const grid=m.querySelector('.cpick'),close=()=>{m.remove();removeEventListener('keydown',key,true)};
 const key=e=>{if(e.key==='Escape'){e.stopImmediatePropagation();close()}};addEventListener('keydown',key,true);
 m.addEventListener('mousedown',e=>{if(e.target===m)close()});m.querySelector('.ccancel').onclick=close;
 const load=async()=>{const j=await (await fetch('/api/person/'+pid+'/faces?n=24&offset='+off)).json();
  m.querySelector('.ptitle').textContent='Pick a picture for '+(j.name==='a group'?'this group':j.name);
  if(!j.ids.length&&off){off=0;return load()}  // past the end: start again from the clearest
  const cur=parseInt(img.src.split('/face/')[1]);
  grid.innerHTML=j.ids.map(i=>`<img src="/face/${i}.jpg" data-f="${i}" class="${i===cur?'cur':''}" title="Use this face">`).join('');
  m.querySelector('.cinfo').textContent=j.total>24?`Faces ${off+1}–${off+j.ids.length} of ${j.total.toLocaleString()} (clearest first)`:'';
  m.querySelector('.cmore').style.display=j.total>24?'':'none'};
 m.querySelector('.cmore').onclick=()=>{off+=24;load()};
 grid.addEventListener('click',async e=>{const f=e.target.closest('[data-f]');if(f&&await setCover(pid,+f.dataset.f,img))close()});
 load()}
// right-click a face on Review faces: use it as the picture
document.addEventListener('contextmenu',e=>{const f=e.target.closest('.faces[data-pid] .face[data-id]');if(!f)return;e.preventDefault();fmenuClose();
 const m=document.createElement('div');m.id='fmenu';m.className='fmenu';m.innerHTML='<div class="fmi" data-a="cover">Use as their picture</div>';
 document.body.appendChild(m);m.style.left=Math.min(e.clientX,innerWidth-m.offsetWidth-8)+'px';m.style.top=Math.min(e.clientY,innerHeight-m.offsetHeight-8)+'px';
 m.addEventListener('click',()=>{fmenuClose();setCover(+f.closest('.faces').dataset.pid,+f.dataset.id)})});
// deleting every face of a group (strangers) is a big step: it always asks first, and goes ahead only on the
// red button (Cancel has the keyboard focus, so a stray Enter cancels)
function delConfirm(title,n,payload,after){const m=document.createElement('div');m.className='pmodal';
 m.innerHTML=`<div class="pbox dbox"><div class="ptitle">${esc(title)}</div>`+
  `<p>These faces are removed from Whoto: they disappear from People, aren't used for grouping, and rescanning `+
  `the photos doesn't bring them back. <b>Your photos are not touched.</b></p>`+
  `<p class="muted">Only for strangers or groups that aren't real people. To keep the faces but drop the group, use <b>Break up group</b> instead. `+
  `↶ Undo can bring them back.</p>`+
  `<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button>`+
  `<button class="dyes">Delete ${n.toLocaleString()} face${n===1?'':'s'}</button></div></div>`;
 document.body.appendChild(m);const yes=m.querySelector('.dyes'),no=m.querySelector('.cno');
 const close=()=>{m.remove();removeEventListener('keydown',key,true)},key=e=>{if(e.key==='Escape'){e.stopImmediatePropagation();close()}};
 addEventListener('keydown',key,true);m.addEventListener('mousedown',e=>{if(e.target===m)close()});no.onclick=close;
 yes.onclick=async()=>{yes.disabled=true;no.disabled=true;yes.textContent='Deleting…';const j=await apiq('/api/faces/delete',Object.assign({expect:n},payload));
  if(!j){close();return}try{sessionStorage.setItem('toast',j.label)}catch(e){}if(j.go)goAway(j.go);else location.reload()};
 setTimeout(()=>no.focus(),0)}
function delGroup(pid,who,n){delConfirm('Delete all '+n.toLocaleString()+' faces of '+who+'?',n,{person:pid})}
// To do: the two counts that take a moment are filled in after the page shows
// Check guesses: one at a time; answers go to the server in order (so Undo takes back the last one); the next
// batch loads in the background while you answer
let CK=null;
function checkInit(person){CK={person,q:[],skip:new Set(),done:new Set(),hist:[],total:0,chain:Promise.resolve(),loading:null};
 try{for(const x of JSON.parse(sessionStorage.getItem('ckskip')||'[]'))CK.skip.add(x)}catch(e){}
 ckLoad().then(ckShow);
 document.addEventListener('keydown',e=>{if(!CK||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey||document.querySelector('.pmodal,.pbox'))return;
  const a={y:'yes',n:'no',s:'else',arrowright:'skip',' ':'skip',z:'undo',backspace:'undo'}[e.key.toLowerCase()];if(a){e.preventDefault();ckAct(a)}})}
function ckLoad(){if(CK.loading)return CK.loading;
 const ex=[...CK.skip,...CK.done,...CK.q.map(x=>x.fid)];
 CK.loading=fetch('/api/check',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({person:CK.person,skip:ex,n:30})})
  .then(r=>r.json()).then(j=>{const have=new Set(CK.q.map(x=>x.fid));for(const it of j.items)if(!have.has(it.fid)&&!CK.done.has(it.fid))CK.q.push(it);
   CK.total=j.total;for(const it of CK.q.slice(0,4)){new Image().src='/thumb/'+it.photo+'.jpg'}}).catch(()=>{}).finally(()=>{CK.loading=null;if(!document.querySelector('.ckcard'))ckShow()});
 return CK.loading}
function ckShow(){const el=document.getElementById('ck'),it=CK.q[0];if(CK.q.length<10)ckLoad();
 const left=CK.q.length+Math.max(CK.total-0,0);
 if(!it){el.innerHTML=CK.loading?'<p class="muted">Loading…</p>':'<div class="ftask"><h2 class="fh2">All checked ✓</h2><p class="muted">No guesses left'
   +(CK.skip.size?' (except the '+CK.skip.size.toLocaleString()+' you skipped: <a href="#" onclick="ckUnskip();return false">show them again</a>)':'')+'. '
   +'<a href="/todo">Back to To do</a></p></div>';return}
 const b=it.box,bx=`left:${b[0]*100}%;top:${b[1]*100}%;width:${(b[2]-b[0])*100}%;height:${(b[3]-b[1])*100}%`;
 el.innerHTML=`<div class="ckcard"><div class="ckq">${esc('Is this '+it.name+'?')}</div>
  <div class="ckrow"><div class="ckface"><img src="/face/${it.fid}.jpg" alt=""></div>
  <a class="ckph" href="/photo/${it.photo}" target="_blank" title="Open the photo (new tab)"><img src="/thumb/${it.photo}.jpg" alt=""><i style="${bx}"></i></a></div>
  <div class="ckrefs"><span class="muted">${esc(it.name)}:</span>${it.refs.map(f=>`<img src="/face/${f}.jpg" alt="">`).join('')}</div>
  <div class="ckbtns"><button class="ckyes" onclick="ckAct('yes')"><kbd>Y</kbd>Yes</button><button class="ckno" onclick="ckAct('no')"><kbd>N</kbd>No</button>
  <button onclick="ckAct('else')"><kbd>S</kbd>Someone else…</button><button onclick="ckAct('skip')"><kbd>→</kbd>Skip</button>
  <button onclick="ckAct('undo')"${CK.hist.length?'':' disabled'}><kbd>Z</kbd>Undo</button></div>
  <div class="muted cknum">${(CK.q.length+CK.total).toLocaleString()} left</div></div>`}
function ckSave(){try{sessionStorage.setItem('ckskip',JSON.stringify([...CK.skip].slice(-5000)))}catch(e){}}
function ckUnskip(){CK.skip.clear();ckSave();ckLoad().then(ckShow)}
async function ckAct(a){const it=CK.q[0];
 if(a==='undo'){const h=CK.hist.pop();if(!h)return;
  if(h.skip){CK.skip.delete(h.it.fid);ckSave()}else{CK.chain=CK.chain.then(()=>apiq('/api/undo')).then(j=>{if(!j)return;ntoast(j.msg||'Undone',1500);
   const u=document.getElementById('undo');if(j.next)setUndo(j.next);else if(u)u.hidden=true})}
  CK.done.delete(h.it.fid);CK.q.unshift(h.it);ckShow();return}
 if(!it)return;
 if(a==='skip'){CK.skip.add(it.fid);ckSave();CK.q.shift();CK.hist.push({it,skip:true});ckShow();return}
 let url,body;
 if(a==='yes'){url='/api/faces/confirm';body={ids:[it.fid],person:it.pid}}
 else if(a==='no'){url='/api/faces/remove';body={ids:[it.fid],person:it.pid}}
 else{const p=await pickPerson('Who is it?',{exclude:it.pid});if(!p||CK.q[0]!==it)return;url='/api/faces/assign';body={ids:[it.fid],name:p.name}}
 CK.q.shift();CK.done.add(it.fid);CK.hist.push({it});ckShow();
 CK.chain=CK.chain.then(()=>apiq(url,body)).then(j=>{if(!j){CK.hist=CK.hist.filter(h=>h.it!==it);CK.done.delete(it.fid);CK.q.unshift(it);ckShow();return}
  setUndo(j.label);ntoast(j.label,1400)})}
// Check guesses in bulk: 30 of one person's surest guesses; click the wrong ones, confirm the rest
let BK=null;
async function bulkInit(person){BK={person,items:[],done:new Set(),people:[]};
 try{BK.people=await (await fetch('/api/check/people')).json()}catch(e){}
 if(!BK.person&&BK.people.length)BK.person=BK.people[0][0];bulkPeople();bulkLoad()}
function bulkPeople(){const el=document.getElementById('bkp');
 el.innerHTML='<span class="tlbl">Whose</span>'+BK.people.slice(0,16).map(([id,n,c])=>`<a class="chip${id===BK.person?' on':''}" href="#" onclick="bulkPick(${id});return false">${esc(n)} <span class="muted">${c.toLocaleString()}</span></a>`).join('')}
function bulkPick(id){BK.person=id;const u=new URL(location.href);u.searchParams.set('person',id);history.replaceState(null,'',u);bulkPeople();bulkLoad()}
async function bulkLoad(){const el=document.getElementById('bk');el.innerHTML='<p class="muted">Loading…</p>';
 if(!BK.person){el.innerHTML='<div class="ftask"><h2 class="fh2">All checked ✓</h2><p class="muted">No guesses left. <a href="/todo">Back to To do</a></p></div>';return}
 let j;try{j=await (await fetch('/api/check',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({person:BK.person,sure:1,n:30,skip:[...BK.done]})})).json()}catch(e){el.innerHTML='<p class="muted">Whoto isn’t running.</p>';return}
 BK.items=j.items;
 if(!j.items.length){const nx=BK.people.find(p=>p[0]!==BK.person&&p[2]>0);BK.people=BK.people.filter(p=>p[0]!==BK.person);
  if(nx){bulkPick(nx[0])}else{BK.person=null;bulkPeople();bulkLoad()}return}
 const nm=j.items[0].name;
 el.innerHTML=`<div class="ckcard bkcard"><div class="ckq">${esc(nm)}</div><div class="ckrefs bkrefs"><span class="muted">${esc(nm)}, confirmed:</span>${j.items[0].refs.map(f=>`<img src="/face/${f}.jpg" alt="">`).join('')}</div>
  <div class="bkgrid">${j.items.map(it=>`<div class="bkf" data-fid="${it.fid}" onclick="this.classList.toggle('wrong');bulkCount()" title="Click if this isn’t ${esc(nm)}">
   <img src="/face/${it.fid}.jpg" alt=""><a href="/photo/${it.photo}" target="_blank" onclick="event.stopPropagation()" title="Open the photo (new tab)">↗</a><b>✕</b></div>`).join('')}</div>
  <div class="ckbtns"><button class="ckyes" id="bkgo" onclick="bulkGo()"></button><button onclick="bulkSkip()">Skip these</button></div>
  <div class="muted cknum">${(j.total+j.items.length).toLocaleString()} guesses of ${esc(nm)} left</div></div>`;
 bulkCount()}
function bulkCount(){const w=document.querySelectorAll('.bkf.wrong').length,n=document.querySelectorAll('.bkf').length;
 document.getElementById('bkgo').textContent=w?`Confirm ${n-w}, take off ${w}`:`Confirm all ${n}`}
async function bulkGo(){const fs=[...document.querySelectorAll('.bkf')],no=fs.filter(f=>f.classList.contains('wrong')).map(f=>+f.dataset.fid),yes=fs.filter(f=>!f.classList.contains('wrong')).map(f=>+f.dataset.fid);
 const btn=document.getElementById('bkgo');btn.disabled=true;
 const j=await apiq('/api/faces/review',{person:BK.person,yes,no});if(!j){btn.disabled=false;return}
 for(const f of [...yes,...no])BK.done.add(f);setUndo(j.label);ntoast(j.label,1800);
 const p=BK.people.find(p=>p[0]===BK.person);if(p)p[2]=Math.max(0,p[2]-yes.length-no.length);bulkPeople();bulkLoad()}
function bulkSkip(){for(const f of document.querySelectorAll('.bkf'))BK.done.add(+f.dataset.fid);bulkLoad()}
async function newSeen(b){const n=b.closest('.newnote');n.remove();try{await fetch('/api/autoscan/seen',{method:'POST'})}catch(e){}}
async function todoCounts(){let j;try{j=await (await fetch('/api/todo/counts')).json()}catch(e){return}
 const set=(k,n)=>{const t=document.getElementById('t-'+k);if(!t)return;t.querySelector('.tnum').textContent=n.toLocaleString();t.classList.toggle('done',!n)};
 set('q',j.questions);set('check',j.check);
 const t=document.getElementById('t-check');if(!t)return;
 if(j.people.length){
  const l=document.createElement('div');l.className='tpeople';
  l.innerHTML=j.people.map(([id,n,c])=>`<a href="/check?person=${id}" title="Check only ${esc(n)}’s">${esc(n)} <span class="muted">${c.toLocaleString()}</span></a>`).join('');
  t.querySelector('.ttext').appendChild(l)}}
function updateGroups(){if(confirm('Update groups now?\n\nEvery face you haven\'t confirmed is sorted again. Your names and confirmed faces are kept.\nUndo can\'t go back past this step. It can take a minute.'))
 regroup('/todo')}
// Update groups: runs in the background (20 s to a minute); a box shows its steps, then go to `go`
async function regroup(go){const j=await apiq('/api/recluster',{});if(!j)return;
 const m=document.createElement('div');m.className='pmodal';
 m.innerHTML='<div class="pbox dbox"><div class="ptitle">Updating groups …</div><p class="muted rgtext" style="min-height:2.6em"></p>'+
  '<div class="prog" style="width:100%"><i class="rgbar" style="width:6%"></i></div></div>';
 document.body.appendChild(m);const t=m.querySelector('.rgtext'),bar=m.querySelector('.rgbar');let w=6;
 for(;;){await new Promise(r=>setTimeout(r,700));let s;try{s=await (await fetch('/api/folders/status')).json()}catch(e){continue}
  t.textContent=s.text.replace(/^Updating groups · /,'');w=Math.min(95,w+(95-w)*0.04);bar.style.width=w+'%';
  if(s.state!=='running'){try{sessionStorage.setItem('toast',s.text)}catch(e){}if(s.state==='error'){m.remove();toast(s.text);return}
   location.href=go;return}}}
// ⋯ More menu: close it when clicking elsewhere
document.addEventListener('click',e=>{document.querySelectorAll('details.more[open]').forEach(m=>{if(!m.contains(e.target)||e.target.closest('.menu button'))m.open=false})});
// a message that goes away by itself (no Undo: for steps the Undo button doesn't cover)
function ntoast(msg,ms){const e=document.getElementById('toast');e.textContent=msg;e.style.display='block';clearTimeout(e._t);e._t=setTimeout(()=>{e.style.display='none'},ms||4500)}
function afterAdd(msg){if(VI>=0){VDIRTY=true;VED.add(VL[VI].dataset.view);vboxes(VL[VI].dataset.view);ntoast(msg)}else{try{sessionStorage.setItem('toast',msg)}catch(e){}location.reload()}}
// one photo: look again, more closely, for faces the scan missed
async function findFaces(phid,btn){const lbl=btn&&btn.innerHTML;if(btn){btn.disabled=true;btn.textContent='Looking…'}
 const j=await apiq('/api/photo/'+phid+'/findfaces',{});if(btn){btn.disabled=false;btn.innerHTML=lbl}
 if(!j)return;if(j.n)afterAdd(j.label);else ntoast(j.label,6000)}
// add a face by hand: drag a box around it on the photo, then say who it is
function drawFace(st){if(!st||st.querySelector('.drawlayer'))return;
 const L=document.createElement('div');L.className='drawlayer';L.innerHTML='<div class="drawhint">Drag a box around the face · Esc to cancel</div>';st.appendChild(L);
 let sx=0,sy=0,box=null;
 const pos=e=>{const r=st.getBoundingClientRect();return [Math.min(1,Math.max(0,(e.clientX-r.left)/r.width)),Math.min(1,Math.max(0,(e.clientY-r.top)/r.height))]};
 const key=e=>{if(e.key==='Escape'){e.stopImmediatePropagation();end()}},end=()=>{L.remove();removeEventListener('keydown',key,true)};
 addEventListener('keydown',key,true);
 for(const t of ['click','dblclick','contextmenu'])L.addEventListener(t,e=>{e.stopPropagation();if(t!=='click')e.preventDefault()});
 L.addEventListener('pointerdown',e=>{if(e.button!==0)return;e.preventDefault();e.stopPropagation();[sx,sy]=pos(e);
  L.querySelectorAll('.box').forEach(b=>b.remove());box=document.createElement('div');box.className='box drawing';L.appendChild(box);L.setPointerCapture(e.pointerId)});
 L.addEventListener('pointermove',e=>{if(!box)return;const [x,y]=pos(e);
  Object.assign(box.style,{left:Math.min(sx,x)*100+'%',top:Math.min(sy,y)*100+'%',width:Math.abs(x-sx)*100+'%',height:Math.abs(y-sy)*100+'%'})});
 L.addEventListener('pointerup',async e=>{if(!box)return;const [x,y]=pos(e);box=null;
  if(Math.abs(x-sx)<0.008||Math.abs(y-sy)<0.008){L.querySelectorAll('.box').forEach(b=>b.remove());return}
  const p=await pickPerson('Who is this?');if(!p){L.querySelectorAll('.box').forEach(b=>b.remove());return}
  const ph=st.id==='vstage'?VL[VI].dataset.view:st.dataset.id;end();
  const j=await apiq('/api/photo/'+ph+'/addface',{box:[sx,sy,x,y],name:p.name});if(j)afterAdd(j.label)})}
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
 else if(box.dataset.was==='running'){try{sessionStorage.setItem('toast',j.text)}catch(e){}location.reload()}
 box.dataset.was=j.state}
async function scanFolders(list){const j=await apiq('/api/folders/scan',list?{folders:list}:{});if(j){document.getElementById('scanjob').dataset.was='running';scanPoll()}}
async function putBack(b){  // a backup to put back at the next start (null: cancel that)
 if(b&&!confirm('Put back the backup from '+b.dataset.time+'?\n\nEverything you did after it is replaced by the library as it was then. '+
  'The library as it is now is saved as a backup first, so you can come back to it.\n\nIt happens the next time Whoto starts.'))return;
 const j=await apiq('/api/backup/putback',b?{name:b.dataset.name}:{cancel:1});if(!j)return;
 try{sessionStorage.setItem('toast',j.msg)}catch(e){}location.reload()}
async function pickFolder(b){b.disabled=true;let j;try{j=await apiq('/api/folders/pick',{})}finally{b.disabled=false}
 if(j&&j.path){document.getElementById('newfolder').value=j.path;addFolder()}}
async function addFolder(){const i=document.getElementById('newfolder');if(!i.value.trim()){i.focus();return}
 const j=await apiq('/api/folders/scan',{path:i.value});if(!j)return;
 if(document.querySelector('.welcome')){location.reload();return}  // the first start: show step 2 with the scan's progress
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
  if(j){try{sessionStorage.setItem('toast',j.label)}catch(e){}location.reload()}};setTimeout(()=>inp.focus(),0)}
// a small window that asks for something typed; go(value) returns true to close it
function askBox(html,btn,o={}){const m=document.createElement('div');m.className='pmodal';
 m.innerHTML=`<div class="pbox dbox">${html}<input type="text" autocomplete="off" spellcheck="false" placeholder="${esc(o.hint||'')}">`+
  `<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="pri dyes">${btn}</button></div></div>`;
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
   await apiq('/api/folders/scan',{folders:[j.path]});location.reload();return true}})}
// missing photos
async function missScan(b){b.disabled=true;const j=await apiq('/api/folders/scan',{});if(j)location.href='/folders';else b.disabled=false}
function forgetMissing(n,folder){askBox(`<div class="ptitle">Remove missing photos for good?</div>${folder?`<p><b class="notr">${esc(folder)}</b></p>`:''}`+
  `<p>${n.toLocaleString()} photos leave Whoto, with their faces, names and confirmations. If the files are on a drive that isn’t connected, connect it and scan again instead.</p>`+
  `<p class="muted">A backup is saved first. ↶ Undo can’t bring them back.</p><p>Type <b>remove</b> to confirm</p>`,'Remove for good',{word:'remove',
  go:async()=>{const j=await apiq('/api/missing/forget',{expect:n,folder});if(!j)return false;try{sessionStorage.setItem('toast',j.label)}catch(e){}location.reload();return true}})}
// Clean up strangers: the selected groups
function selGroups(){return [...document.querySelectorAll('.gcard.sel')]}
function delGroups(){const g=selGroups();if(!g.length)return;const n=g.reduce((a,e)=>a+ +e.dataset.nf,0);
 delConfirm('Delete all '+n.toLocaleString()+' faces of '+g.length+' group'+(g.length>1?'s':'')+'?',n,{persons:g.map(e=>+e.dataset.gid)})}
// To do screens: one key per button (shown on it). Not while typing, in a dialog, or with the photo viewer open.
function todoKeys(map){document.addEventListener('keydown',e=>{
 if(/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey||document.querySelector('.pmodal')||
  (typeof VI!=='undefined'&&VI>=0))return;
 const k=e.key.toLowerCase(),f=map[k]||(map.num&&/^[1-9]$/.test(k)?()=>map.num(+k):null);if(f){e.preventDefault();f()}})}
function qkey(sel){const b=document.querySelector('.qlist .qcard '+sel);if(b)b.click()}  // pairs: the first question
async function hideAll(b){const ids=JSON.parse(b.dataset.ids),nf=+b.dataset.nf;
 if(!confirm('Hide all '+ids.length.toLocaleString()+' groups in this list ('+nf.toLocaleString()+' faces), on every page?\n\n'+
  'They leave People and go to Hidden, where you can bring any of them back. Their faces aren\'t deleted. ↶ Undo takes this back.'))return;
 const j=await apiq('/api/persons/hide',{ids});if(j){try{sessionStorage.setItem('toast',j.label)}catch(e){}location.reload()}}
async function hideGroups(){const g=selGroups();if(!g.length)return;const j=await apiq('/api/persons/hide',{ids:g.map(e=>+e.dataset.gid)});
 if(j){try{sessionStorage.setItem('toast',j.label)}catch(e){}location.reload()}}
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
 document.addEventListener('keydown',e=>{if(VI>=0||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey)return;
  if(e.key==='ArrowLeft')go(i-1);else if(e.key==='ArrowRight')go(i+1)})}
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

// ---- zoom: scroll (or pinch) on a photo to zoom where the pointer is, drag to move around,
// double-click to zoom in there or back out. Zoomed in far enough, the full-size photo is loaded.
function zget(st){return st._z||(st._z={s:1,x:0,y:0,full:false})}
function zclamp(st){const z=zget(st),w=st.offsetWidth,h=st.offsetHeight;  // the photo always covers its own place
 z.x=Math.min(0,Math.max(w*(1-z.s),z.x));z.y=Math.min(0,Math.max(h*(1-z.s),z.y))}
function zapply(st){const z=zget(st);zclamp(st);st.style.transform=z.s>1?`translate(${z.x}px,${z.y}px) scale(${z.s})`:'';
 st.style.setProperty('--vz',z.s);st.classList.toggle('zoomed',z.s>1);
 if(st.id==='vstage')vel('vzoom').textContent=z.s>1?Math.round(z.s*100)+'% · drag to move · 0 or double-click: fit':'';
 if(z.s>1.3&&!z.full)zfull(st)}
function zto(st,s,cx,cy){const z=zget(st);s=Math.max(1,Math.min(12,s));const r=st.getBoundingClientRect();
 const u=(cx-r.left)/z.s,v=(cy-r.top)/z.s;z.x+=(z.s-s)*u;z.y+=(z.s-s)*v;z.s=s;zapply(st)}
function zstep(st,k){const r=st.parentElement.getBoundingClientRect();zto(st,zget(st).s*k,r.left+r.width/2,r.top+r.height/2)}
function zreset(st,newPhoto){if(!st)return;const z=zget(st);z.s=1;z.x=z.y=0;
 if(newPhoto){z.full=false;const im=st.querySelector('img');im.style.width=im.style.height=''}zapply(st)}
function zfull(st){const z=zget(st),im=st.querySelector('img');if(!im.src||im.src.includes('full=1'))return;z.full=true;
 const want=im.src.split('?')[0]+'?full=1',big=new Image();
 big.onload=()=>{if(im.src.split('?')[0]!==want.split('?')[0]||!im.complete)return;
  if(big.naturalWidth<=im.naturalWidth)return;  // the photo isn't any bigger than what's shown
  im.style.width=im.offsetWidth+'px';im.style.height=im.offsetHeight+'px';im.src=want};big.src=want}
let ZDRAG=0;
document.addEventListener('wheel',e=>{let st=e.target.closest('[data-zoom]');if(!st&&VI>=0&&e.target.closest('#viewer .vwrap'))st=vel('vstage');
 if(!st||!st.querySelector('img').complete)return;e.preventDefault();
 zto(st,zget(st).s*Math.exp(-e.deltaY*(e.deltaMode===1?0.06:0.002)),e.clientX,e.clientY)},{passive:false});
document.addEventListener('dblclick',e=>{const st=e.target.closest('[data-zoom]');if(!st||e.target.closest('.box'))return;
 e.preventDefault();if(zget(st).s>1)zreset(st);else zto(st,3,e.clientX,e.clientY)});
document.addEventListener('pointerdown',e=>{const st=e.target.closest('[data-zoom]');if(!st||e.button!==0||zget(st).s<=1)return;
 const z=zget(st),x0=e.clientX,y0=e.clientY,ox=z.x,oy=z.y;let moved=false;e.preventDefault();
 const mv=ev=>{if(!moved&&Math.hypot(ev.clientX-x0,ev.clientY-y0)<4)return;moved=true;st.classList.add('drag');
  z.x=ox+ev.clientX-x0;z.y=oy+ev.clientY-y0;zapply(st)};
 const up=()=>{removeEventListener('pointermove',mv);removeEventListener('pointerup',up);st.classList.remove('drag');if(moved)ZDRAG=Date.now()};
 addEventListener('pointermove',mv);addEventListener('pointerup',up)});
document.addEventListener('dragstart',e=>{if(e.target.closest&&e.target.closest('[data-zoom]'))e.preventDefault()});
// a drag isn't a click (don't open the face under the pointer, don't close the viewer)
document.addEventListener('click',e=>{if(Date.now()-ZDRAG<300){e.preventDefault();e.stopImmediatePropagation()}},true);
// open the photo's folder (File Explorer) with the photo selected; the button says how it went
async function reveal(id,btn){const t=btn.textContent;btn.disabled=true;let j;
 try{j=await (await fetch('/api/photo/'+id+'/reveal',{method:'POST'})).json()}catch(e){j={error:'Whoto isn\'t running'}}
 btn.textContent=j.error?'✕ '+j.error:'Opened ✓';btn.title=j.error||btn.title;
 setTimeout(()=>{btn.textContent=t;btn.disabled=false},j.error?4000:1500)}
addEventListener('DOMContentLoaded',()=>{const v=new URLSearchParams(location.search).get('view');
 if(v){const n=document.querySelectorAll('[data-view]').length;if(n)vopen(v==='last'?n-1:0)}});

// Backups
async function backupNow(b){b.disabled=true;const t=b.innerHTML;b.textContent='Saving… (a minute)';const j=await apiq('/api/backup',{});b.disabled=false;b.innerHTML=t;
 if(j){try{sessionStorage.setItem('toast',j.label)}catch(e){}location.reload()}}
// Duplicate photos
// ---- Places
const OSM='https://tile.openstreetmap.org/{z}/{x}/{y}.png',OSMC='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>';
async function placesPoll(){let j;try{j=await (await fetch('/api/places/status')).json()}catch(e){return}
 const box=document.getElementById('pljob');if(!box)return;
 box.querySelector('.sjtext').textContent=j.text||'Reading where photos were taken …';
 box.querySelector('.prog i').style.width=(j.total?Math.round(100*j.done/j.total):4)+'%';
 if(j.state==='running')setTimeout(placesPoll,1500);else if(j.state==='done')location.reload();
 else{box.querySelector('.sjstop').style.display='none';if(j.state==='error')box.querySelector('.sjtext').textContent=j.text}}
// the map pictures come from OpenStreetMap; with no internet, the offline map setting (or ?offline=1), a plain map drawn here instead
function mapBase(map,onOff){const t=L.tileLayer(OSM,{maxZoom:19,attribution:OSMC});let ok=false,off=false;
 const go=()=>{if(off||ok)return;off=true;map.removeLayer(t);offlineBase(map);if(onOff)onOff()};
 t.on('tileload',()=>{ok=true});t.on('tileerror',go);
 if(window.MAPOFF||navigator.onLine===false||/[?&]offline=1/.test(location.search))go();else{t.addTo(map);setTimeout(go,8000)}}
const he=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
async function offlineBase(map){const el=map.getContainer(),th=document.documentElement.dataset.theme,
 dark=th?th==='dark':matchMedia('(prefers-color-scheme:dark)').matches;
 el.classList.add('moff');el.style.background=dark?'#15171c':'#d4e3ef';
 map.attributionControl.addAttribution('Offline map: Natural Earth, GeoNames');
 map.createPane('land').style.zIndex=250;const lp=map.createPane('lbls');lp.style.zIndex=450;lp.style.pointerEvents='none';
 let W;try{W=await (await fetch('/lib/world.json')).json()}catch(e){return}
 L.geoJSON(W,{pane:'land',interactive:false,renderer:L.canvas({pane:'land'}),
  style:{color:dark?'#4a4e57':'#b9b5aa',weight:0.8,fillColor:dark?'#2a2d33':'#f2f0ea',fillOpacity:1}}).addTo(map);
 const C=W.features.map(f=>f.properties).filter(p=>p.x!=null).sort((a,b)=>a.r-b.r),lg=L.layerGroup().addTo(map);let seq=0;
 async function labels(){const my=++seq,z=map.getZoom(),b=map.getBounds().pad(0.05);let all=[];
  if(z<=5)for(const p of C)if(p.r<=z+2&&b.contains([p.y,p.x]))all.push([p.n,p.y,p.x,1]);
  if(z>=5){try{const t=await (await fetch('/api/towns?s='+b.getSouth()+'&w='+b.getWest()+'&n='+b.getNorth()+'&e='+b.getEast())).json();
   if(my!==seq)return;all=all.concat(t.map(x=>[x[0],x[1],x[2],0]))}catch(e){}}
  lg.clearLayers();const used=[];
  for(const [n,la,lo,c] of all){const q=map.latLngToContainerPoint([la,lo]),w=n.length*7+16;
   if(used.some(u=>Math.abs(u.x-q.x)<(u.w+w)/2&&Math.abs(u.y-q.y)<18))continue;used.push({x:q.x,y:q.y,w});
   lg.addLayer(L.marker([la,lo],{pane:'lbls',interactive:false,keyboard:false,
    icon:L.divIcon({className:'mlbl'+(c?' mc':''),html:'<span>'+he(n)+'</span>',iconSize:[0,0]})}))}}
 map.on('moveend',labels);labels()}
function miniMap(lat,lon,id){const el=document.getElementById('mini');if(!window.L){el.remove();return}
 const m=L.map(el,{maxZoom:19,zoomControl:false,dragging:false,scrollWheelZoom:false,doubleClickZoom:false,boxZoom:false,keyboard:false,touchZoom:false}).setView([lat,lon],12);
 mapBase(m,()=>m.setView([lat,lon],5));
 L.circleMarker([lat,lon],{radius:8,color:'#fff',weight:3,fillColor:'#2f6fed',fillOpacity:1}).addTo(m);
 m.on('click',()=>{location.href='/places?photo='+id})}
function placesMap(){const D=window.PLACESDATA,grid=document.getElementById('mphotos'),lbl=document.getElementById('mvis'),btn=document.getElementById('mmore');
 let vis=D.pts,shown=0;
 function more(){const add=vis.slice(shown,shown+120);
  grid.insertAdjacentHTML('beforeend',add.map(p=>'<a href="/photo/'+p[0]+'" data-view="'+p[0]+'"><img loading="lazy" src="/thumb/'+p[0]+'.jpg"></a>').join(''));
  shown+=add.length;btn.style.display=shown<vis.length?'':'none'}
 function show(list,what){vis=list;shown=0;grid.innerHTML='';
  lbl.textContent=list.length?list.length.toLocaleString()+' photo'+(list.length>1?'s':'')+' '+what:'No photos here. Zoom out or move the map.';more()}
 btn.onclick=more;
 if(!window.L||!L.markerClusterGroup){document.getElementById('map').innerHTML='<p class="muted" style="padding:20px">The map could not be loaded: Whoto downloads it once, when there is internet. The photos with a location are below.</p>';
  show(D.pts,'with a location');return}
 const map=L.map('map',{worldCopyJump:true,maxZoom:19,maxBounds:[[-85,-540],[85,540]],maxBoundsViscosity:1});
 const minZ=()=>{const h=map.getContainer().clientHeight;if(h)map.setMinZoom(Math.max(1,Math.ceil(Math.log2(h/256))))};minZ();map.on('resize',minZ);
 mapBase(map);
 const pin=(id,n)=>L.divIcon({className:'mpin',html:'<img src="/thumb/'+id+'.jpg" alt="">'+(n>1?'<b>'+n.toLocaleString()+'</b>':''),iconSize:[50,50],iconAnchor:[25,25]});
 const cl=L.markerClusterGroup({showCoverageOnHover:false,maxClusterRadius:70,chunkedLoading:true,spiderfyDistanceMultiplier:2.4,
  iconCreateFunction:c=>{let b=null;for(const m of c.getAllChildMarkers())if(!b||m.k<b.k)b=m;return pin(b.pid,c.getChildCount())}});  // the newest photo shows
 cl.addLayers(D.pts.map((p,k)=>{const m=L.marker([p[1],p[2]],{icon:pin(p[0],1),title:''});m.pid=p[0];m.k=k;
  m.on('click',()=>{const a=grid.querySelector('[data-view="'+p[0]+'"]');if(a)a.click();else location.href='/photo/'+p[0]});return m}));
 map.addLayer(cl);
 function inView(){const b=map.getBounds(),w=b.getWest(),e=b.getEast(),s=b.getSouth(),n=b.getNorth();
  return D.pts.filter(p=>{if(p[1]<s||p[1]>n)return false;if(e-w>=360)return true;let x=p[2];while(x<w)x+=360;while(x>w+360)x-=360;return x<=e})}
 map.on('moveend',()=>show(inView(),'in this part of the map'));
 const el=document.getElementById('map'),fit=()=>{if(D.focus)map.setView(D.focus,16);else if(D.box)map.fitBounds([[D.box[0],D.box[1]],[D.box[2],D.box[3]]],{maxZoom:14,padding:[30,30]});else map.fitBounds(L.latLngBounds(D.pts.map(p=>[p[1],p[2]])),{maxZoom:13,padding:[30,30]})};
 if(el.clientWidth)fit();else{map.setView([20,0],2);const ro=new ResizeObserver(()=>{if(el.clientWidth){ro.disconnect();map.invalidateSize();minZ();fit()}});ro.observe(el)}}  // not laid out yet: fit once it is
async function copiesPoll(){let j;try{j=await (await fetch('/api/copies/status')).json()}catch(e){return}
 const box=document.getElementById('cpjob');if(!box)return;
 box.querySelector('.sjtext').textContent=j.text||'Looking for copies …';
 box.querySelector('.prog i').style.width=(j.total?Math.round(100*j.done/j.total):4)+'%';
 if(j.state==='running')setTimeout(copiesPoll,1000);else if(j.state==='done')location.reload();else box.querySelector('.sjstop').style.display='none'}
async function todoCopies(){let j;try{j=await (await fetch('/api/copies/count')).json()}catch(e){return}
 const t=document.getElementById('t-copies');if(!t)return;
 if(j.n==null){setTimeout(todoCopies,2500);return}
 t.querySelector('.tnum').textContent=j.n.toLocaleString();t.classList.toggle('done',!j.n)}
function ckeep(r){r.closest('.cset').querySelectorAll('.ctile').forEach(t=>{const k=t.dataset.id===r.value;t.classList.toggle('keep',k);
 const w=t.querySelector('.cwhat');w.textContent=k?'Keep this one':w.dataset.what})}
function csetGone(s){s.remove();if(!document.querySelector('.cset'))location.reload()}
async function leaveOut(sets){sets=sets.filter(s=>s.querySelector('input:checked'));if(!sets.length)return;
 const body=sets.map(s=>{const k=+s.querySelector('input:checked').value;return {keep:k,drop:[...s.querySelectorAll('.ctile')].map(t=>+t.dataset.id).filter(i=>i!==k)}});
 const n=body.reduce((a,s)=>a+s.drop.length,0);
 if(sets.length>1&&!confirm('Leave out '+n.toLocaleString()+' copies?\n\nIn each set the photo marked Keep stays, and names move to it. The copies leave Whoto and later scans skip them. Your files are not touched.\n\nUndo can bring them back.'))return;
 if(sets.length>1)toast('Leaving out copies… (saves a backup first, can take a minute)');
 const j=await apiq('/api/copies/leaveout',{sets:body});if(!j)return;
 if(sets.length>1){try{sessionStorage.setItem('toast',j.label)}catch(e){}location.reload();return}
 ntoast(j.label);csetGone(sets[0])}
async function notCopies(s){const j=await apiq('/api/copies/notcopies',{photos:[...s.querySelectorAll('.ctile')].map(t=>+t.dataset.id)});if(j){ntoast(j.label);csetGone(s)}}
async function unleave(b){const r=b.closest('.frow');const j=await apiq('/api/copies/bringback',{path:r.dataset.path});if(j){ntoast(j.label);r.remove()}}
// Export: one folder per person (or just a list)
function exportDlg(pids,who){const m=document.createElement('div');m.className='pmodal';let busy=false,last='';
 try{last=localStorage.getItem('exportPath')||''}catch(e){}
 m.innerHTML=`<div class="pbox ebox"><div class="ptitle">Export ${esc(who)}</div><p class="muted ecount">Counting…</p>`+
  `<label class="elbl">Folder to put them in<input type="text" class="epath" placeholder="for example D:&#92;People" autocomplete="off" spellcheck="false"></label>`+
  `<div class="emodes"><label><input type="radio" name="em" value="copy" checked><span><b>Copy the photos</b><i>A folder per person with copies of their photos. Takes as much space as the photos.</i></span></label>`+
  `<label><input type="radio" name="em" value="hardlink"><span><b>Link the photos (no extra space)</b><i>Looks the same as copies but takes no space. Only works on the same drive as your photos.</i></span></label>`+
  `<label><input type="radio" name="em" value="csv"><span><b>Just a list</b><i>people.csv: every person and their photos, to open in Excel.</i></span></label></div>`+
  `<p class="muted" style="font-size:13px;margin:6px 0 0">Your photos aren't moved or changed. Exporting again only adds what's new.</p>`+
  `<div class="ejob" style="display:none"><div class="sjtext"></div><div class="prog"><i></i></div></div>`+
  `<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Close</button><button class="ereveal" style="display:none">Show in folder</button>`+
  `<button class="estop" style="display:none">Stop</button><button class="pri eyes">Export</button></div></div>`;
 document.body.appendChild(m);const q=x=>m.querySelector(x);q('.epath').value=last;
 const close=()=>{m.remove();removeEventListener('keydown',key,true)},key=e=>{if(e.key==='Escape'&&!busy){e.stopImmediatePropagation();close()}};
 addEventListener('keydown',key,true);m.addEventListener('mousedown',e=>{if(e.target===m&&!busy)close()});q('.cno').onclick=close;
 fetch('/api/export/count'+(pids?'?persons='+pids.join(','):'')).then(r=>r.json()).then(c=>{q('.ecount').textContent=
  c.people.toLocaleString()+(c.people===1?' person':' people')+' · '+c.photos.toLocaleString()+(c.people>1?' photos in all (a photo of 3 people goes in all 3 folders)':' photos')+' · '+(c.bytes/1e9).toFixed(1)+' GB as copies'});
 q('.epath').addEventListener('keydown',e=>{if(e.key==='Enter')q('.eyes').click()});
 const poll=async()=>{let j;try{j=await (await fetch('/api/export/status')).json()}catch(e){setTimeout(poll,1500);return}
  q('.ejob').style.display='';const t=q('.ejob .sjtext');t.textContent=j.text;t.classList.toggle('warn',j.state==='error');
  q('.ejob .prog i').style.width=(j.total?Math.round(100*j.done/j.total):(j.state==='running'?3:100))+'%';
  if(j.state==='running'){setTimeout(poll,700);return}
  busy=false;q('.estop').style.display='none';const y=q('.eyes');y.style.display='';y.disabled=false;y.textContent='Export again';
  if(j.state!=='error')q('.ereveal').style.display=''};
 q('.estop').onclick=()=>apiq('/api/export/stop',{});q('.ereveal').onclick=()=>apiq('/api/export/reveal',{});
 q('.eyes').onclick=async()=>{const path=q('.epath').value.trim();if(!path){q('.epath').focus();return}
  const y=q('.eyes');y.disabled=true;const j=await apiq('/api/export',{path,mode:q('input[name=em]:checked').value,persons:pids});
  if(!j){y.disabled=false;return}try{localStorage.setItem('exportPath',path)}catch(e){}
  busy=true;y.style.display='none';q('.estop').style.display='';q('.ereveal').style.display='none';poll()};
 setTimeout(()=>q('.epath').focus(),0)}
