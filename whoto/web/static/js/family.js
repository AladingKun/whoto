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
  l.e.addEventListener('click',()=>location.href='/photos?who='+l.a.id+'&who='+l.b.id)}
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
   w.map(([m,t])=>'<a class="pmr" href="/photos?who='+n.id+'&who='+m.id+'">'+(m.cover?'<img src="/face/'+m.cover+'.jpg">':'')+'<span>'+esc(m.name)+'</span><span class="muted">'+t.toLocaleString()+'</span></a>').join('')};
 draw();requestAnimationFrame(fit);addEventListener('resize',fit)}
