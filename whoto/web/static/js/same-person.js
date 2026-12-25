// ---- picking groups (Unnamed people), and further down Same person?
function gupd(){const s=[...document.querySelectorAll('.gcard.sel')],n=s.length;const c=document.getElementById('gselc');
 const nf=s.reduce((a,e)=>a+(+e.dataset.nf||0),0);
 if(c)c.textContent=n?n+' selected'+(nf?' · '+nf.toLocaleString()+' faces':''):'';document.querySelectorAll('[data-needg]').forEach(b=>b.disabled=!n);
 document.querySelectorAll('.bar.sticky').forEach(b=>b.classList.toggle('hassel',n>0))}
let LASTG=null;
function gtog(el,ev){if(ev&&ev.shiftKey&&LASTG&&LASTG.isConnected){const all=[...document.querySelectorAll('.gcard')];let a=all.indexOf(LASTG),b=all.indexOf(el);
  if(a>b)[a,b]=[b,a];const want=LASTG.classList.contains('sel');for(let i=a;i<=b;i++)all[i].classList.toggle('sel',want);document.getSelection().removeAllRanges()}
 else el.classList.toggle('sel');LASTG=el;gupd()}
function gall(q){document.querySelectorAll('.gcard').forEach(e=>e.classList.toggle('sel',!!q&&e.matches(q)));gupd()}
document.addEventListener('keydown',e=>{if(!((e.ctrlKey||e.metaKey)&&!e.shiftKey&&e.key.toLowerCase()==='z')||e.target.tagName==='INPUT')return;
 if(VI>=0){e.preventDefault();undoQ()}else if(document.getElementById('undo')){e.preventDefault();undo()}});
addEventListener('DOMContentLoaded',()=>{let m=null;try{m=sessionStorage.getItem('toast');sessionStorage.removeItem('toast')}catch(e){}
 if(m){toast(m);setTimeout(()=>{document.getElementById('toast').style.display='none'},3000)}});
function ask(q,def){const v=prompt(q,def||'');return v&&v.trim()?v.trim():null}
// ---- Same person? (review.py): one person at a time, everyone there's a question about, until you stop. Every group starts as Not sure; only
// Same and Different are sent. Where you are is kept in this browser: who's to come, choices not applied yet, what was done.
const SVKEY='wreview';let SV=null,SVD=null,SVBUSY=false,SVLIVE=false,SVCUR=0;
function svLoad(lib){let v=null;try{v=JSON.parse(localStorage.getItem(SVKEY))}catch(e){}if(!v||v.lib!==lib||!Array.isArray(v.hist))v={lib,ids:null,at:0,hist:[],draft:{},seen:[],ended:false};return v}
function svSave(){try{localStorage.setItem(SVKEY,JSON.stringify(SV))}catch(e){}}
function svFresh(v){Object.assign(v,{ids:null,at:0,hist:[],ended:false})}
const svOpen=v=>!!(v.ids&&!v.ended&&v.at<v.ids.length&&(v.at||v.hist.length||Object.keys(v.draft).length));
const svGo=()=>{const id=SV.ids[SV.at];history.replaceState(null,'','/suggest'+(id?'?for='+id:''));return refresh(null,{top:true})};
function svInit(){const el=document.getElementById('sv');if(!el)return;SVD=JSON.parse(document.getElementById('svd').textContent);SV=svLoad(SVD.lib);
 if(!SVLIVE&&SV.ended)svFresh(SV);
 // people there's a question about since the last time (or left out by an older version's short rounds)
 if(!SVLIVE&&SV.ids)SV.ids.push(...SVD.people.filter(i=>!SV.ids.includes(i)&&!SV.seen.includes(i)));SVLIVE=true;
 // an answer taken back somewhere else
 for(let h;(h=SV.hist[SV.hist.length-1])&&h.step&&(!SVD.step||parseInt(SVD.step)<parseInt(h.step));){SV.hist.pop();SV.draft[h.id]=h.was;SV.at=Math.max(0,SV.ids.indexOf(h.id))}
 if(!SV.ids){let l=SVD.people.filter(i=>!SV.seen.includes(i));if(!l.length){SV.seen=[];l=SVD.people}SV.ids=[...l];SV.at=0}
 // people who are gone since (merged, renamed into someone, nothing left to ask)
 while(SV.at<SV.ids.length&&(!SVD.people.includes(SV.ids[SV.at])||(SVD.asked===SV.ids[SV.at]&&SVD.target!==SV.ids[SV.at])))SV.ids.splice(SV.at,1);
 svSave();if(!SV.ids.length&&!SV.hist.length){el.classList.remove('svwait');return}
 if(SV.at>=SV.ids.length)return svEnd(el);if(SVD.target!==SV.ids[SV.at])return svGo();
 const d=SV.draft[SVD.target];if(d)for(const k in d)if(!SVD.groups[k])delete d[k];el.classList.remove('svwait');KEYS.sv=svKeys;SVCUR=0;
 el.querySelector('.svpos').textContent='Person '+(SV.at+1)+' of '+SV.ids.length;el.querySelector('.svprog i').style.width=100*SV.at/SV.ids.length+'%';svPaint();svRing(0,true)}
const svDec=()=>SV.draft[SVD.target]||(SV.draft[SVD.target]={}),svCards=()=>[...document.querySelectorAll('.scd')];
const svCount=()=>{const v=Object.values(svDec()),n=svCards().length,y=v.filter(x=>x==='same').length,o=v.filter(x=>x==='diff').length;return[y,o,n-y-o]};
function svPaint(){const D=svDec();document.querySelectorAll('.scd,.svbox').forEach(c=>{const v=D[c.dataset.gid]||'';c.dataset.is=v;c.querySelectorAll('.svd [data-d]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.d===v))});
 const[y,n,u]=svCount(),go=document.getElementById('svgo'),h=SV.hist[SV.hist.length-1];go.disabled=!(y+n)||SVBUSY;go.querySelector('span').textContent=y+n?'Apply '+(y+n)+' answer'+(y+n>1?'s':''):'Apply';
 document.querySelector('.svsum').textContent=y+' to merge · '+n+' different · '+u+' not sure';document.getElementById('svback').hidden=!h}
function svSet(g,v){const D=svDec();if(v)D[g]=v;else delete D[g];svSave();svPaint()}
function svAll(what){for(const c of svCards()){const g=c.dataset.gid,v=svDec()[g];if(what===null)delete svDec()[g];else if(what==='likely'){if(c.classList.contains('likely'))svDec()[g]='same'}else if(!v)svDec()[g]='diff'}svSave();svPaint()}
function svRing(i,still){const l=svCards();if(!l.length)return;SVCUR=Math.max(0,Math.min(l.length-1,i));l.forEach((c,k)=>c.classList.toggle('cur',k===SVCUR));if(!still){l[SVCUR].focus({preventScroll:true});l[SVCUR].scrollIntoView({block:'nearest',behavior:MOTION()?'smooth':'auto'})}}
async function svApply(){if(SVBUSY)return;const D=svDec(),ids=v=>Object.keys(D).filter(k=>D[k]===v).map(Number),yes=ids('same'),no=ids('diff');if(!yes.length&&!no.length)return;
 SVBUSY=true;svPaint();let j=null;const id=SVD.target,later=svCount()[2];
 try{const r=await fetch('/api/suggest/batch',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({target:id,yes,no})});j=await r.json()}catch(e){j={error:'Whoto isn’t running'}}
 SVBUSY=false;if(j.error){toast(j.error);svPaint();if(j.error.startsWith('These groups changed'))refresh();return}  // what you chose stays
 PEOPLE=null;const was={...D};delete SV.draft[id];SV.hist.push({id,yes:yes.length,no:no.length,later,step:j.step,was});SV.at++;SV.seen=[...SV.seen.filter(x=>x!==id),id];svSave();
 if(yes.length)await flyInto(svCards().filter(c=>was[c.dataset.gid]==='same').map(c=>c.querySelector('img')),document.querySelector('.svrefs img'));
 await svGo();ntoast(j.label,2500)}
// the choices made so far aren't sent and not lost: they're there when this person comes again
function svSkip(){if(SVBUSY)return;const id=SVD.target,n=svCount();SV.hist.push({id,skip:true,yes:0,no:0,later:n[0]+n[1]+n[2]});SV.at++;SV.seen=[...SV.seen.filter(x=>x!==id),id];svSave();svGo();if(n[0]+n[1])ntoast('Skipped. Your choices here are kept for next time.',3000)}
// back to the person before, with the choices as they were. Returns false if the last thing done wasn't here
function svUndo(){const h=SV&&SV.hist[SV.hist.length-1];if(!h||SVBUSY)return false;const u=document.getElementById('undo');if(!h.skip&&(!u||u.dataset.step!==h.step))return false;
 (async()=>{SVBUSY=true;const j=h.skip?{}:await apiq('/api/undo').catch(()=>null);SVBUSY=false;if(!j)return;SV.hist.pop();if(h.was)SV.draft[h.id]=h.was;SV.seen=SV.seen.filter(x=>x!==h.id);
  if(!SV.ids.includes(h.id))SV.ids.splice(SV.at,0,h.id);SV.at=SV.ids.indexOf(h.id);SV.ended=false;svSave();await svGo();if(j.msg)ntoast(j.msg,2500)})();return true}
// stop: says what was done, and it carries on from here the next time
function svStop(){if(SVBUSY)return;if(!SV.hist.length){location.href='/todo';return}history.replaceState(null,'','/suggest');svSum(document.getElementById('sv'),true)}
function svEnd(el){SV.ended=true;svSave();history.replaceState(null,'','/suggest');svSum(el,false)}
function svSum(el,more){delete KEYS.sv;const s=k=>SV.hist.reduce((a,h)=>a+h[k],0),done=SV.hist.filter(h=>!h.skip).length,sk=SV.hist.length-done,row=(n,a,b)=>n?'<p>'+n.toLocaleString()+' '+(n===1?a:b)+'</p>':'';
 el.classList.remove('svwait');el.innerHTML='<div class="svend"><div class="svok">✓</div><h1>'+(more?'Done for now':'You’ve been through everyone')+'</h1>'+row(done,'person answered','people answered')+row(sk,'person skipped','people skipped')+row(s('yes'),'group merged','groups merged')+row(s('no'),'group marked different','groups marked different')+row(s('later'),'group left for later','groups left for later')+
  (more?'<p class="muted">Next time it carries on from here.</p>':'')+'<div class="bar"><a class="btn'+(more?' pri':'')+'" href="/todo">Back to To do</a>'+(more?'<button onclick="svGo()">Carry on</button>':SVD.people.length?'<button onclick="svMore()">Go through the open ones again</button>':'')+(SV.hist.length?'<button onclick="svUndo()">Back one step</button>':'')+'</div></div>'}
function svMore(){svFresh(SV);svSave();history.replaceState(null,'','/suggest');refresh(null,{top:true})}
function svKeys(e){if(/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey||VI>=0||document.querySelector('.pmodal,details.more[open]'))return;const k=e.key.toLowerCase(),c=svCards()[SVCUR];if(!c)return;
 if(k==='enter'&&e.target.closest('a,.svbar button:not(#svgo),.svtop button,summary,header'))return;if(k===' '&&e.target.closest('.svd button,.svbar,.svtop,header,summary'))return;
 const mark=v=>()=>{svSet(c.dataset.gid,v);if(v)svRing(SVCUR+1)};
 const f={arrowright:()=>svRing(SVCUR+1),arrowleft:()=>svRing(SVCUR-1),y:mark('same'),n:mark('diff'),u:mark(''),' ':()=>svLook(+c.dataset.gid,0),enter:svApply,s:svSkip,l:()=>svAll('likely')}[k];if(f){e.preventDefault();f()}}
document.addEventListener('click',e=>{const b=e.target.closest('.svd [data-d]');if(!b)return;const c=b.closest('.scd,.svbox');svSet(c.dataset.gid,b.dataset.d);if(c.classList.contains('scd'))svRing(svCards().indexOf(c),true)});
// look closer: the group on the right, the person on the left, from about the same time. gid null: only the person
function svLook(gid,i){const R=SVD.refs,G=gid?SVD.groups[gid]:null,from=document.activeElement,m=document.createElement('div');m.className='pmodal';let r=G?0:i,g=i,own=!G,whole=false;
 const pane=(k,t)=>'<div class="svp" data-p="'+k+'"><div class="svcap">'+t+'</div><button type="button" class="svview" title="Show the whole photo"><img class="lo" alt=""><img class="hi" alt=""><i></i></button><div class="svnav"><button type="button" data-go="-1" aria-label="Before">‹</button><span class="muted"></span><button type="button" data-go="1" aria-label="Next">›</button></div></div>';
 const nm=document.querySelector('.svname b');m.innerHTML='<div class="pbox svbox" role="dialog" aria-label="Look closer" data-gid="'+(gid||'')+'"><button type="button" class="x svx" aria-label="Close">×</button><div class="svps">'+pane('r',nm.outerHTML)+(G?pane('g','<b>This group</b>'):'')+'</div><div class="bar svlb"><button type="button" class="svw">Whole photo</button><span class="sp"></span>'+
  (G?'<div class="svd"><button type="button" data-d="same"><i>✓</i>Same</button><button type="button" data-d="diff"><i>✕</i>Different</button><button type="button" data-d=""><i>?</i>Not sure</button></div>':'')+'</div></div>';
 document.body.append(m);const day=x=>x[2]?Date.parse(x[2].length===10?x[2]:x[2].slice(0,4)+'-07-01'):NaN,near=()=>{const t=day(G[g]);if(isNaN(t))return;let b=null;R.forEach((x,k)=>{const d=Math.abs(day(x)-t);if(!isNaN(d)&&(b===null||d<b)){b=d;r=k}})};
 const fit=(v,x)=>{const h=v.querySelector('.hi'),W=h.naturalWidth,H=h.naturalHeight,S=v.clientWidth,T=v.clientHeight,b=v.querySelector('i');if(!W)return;const bw=(x[5]-x[3])*W,bh=(x[6]-x[4])*H,z=whole?Math.min(S/W,T/H):Math.min(S,T)/(Math.max(bw,bh)*1.7);
   const X=whole?(S-W*z)/2:S/2-(x[3]*W+bw/2)*z,Y=whole?(T-H*z)/2:T/2-(x[4]*H+bh/2)*z;v.classList.toggle('whole',whole);Object.assign(h.style,{width:W*z+'px',height:H*z+'px',left:X+'px',top:Y+'px'});Object.assign(b.style,{display:whole?'block':'none',left:X+x[3]*W*z+'px',top:Y+x[4]*H*z+'px',width:bw*z+'px',height:bh*z+'px'})};
 const draw=k=>{const p=m.querySelector('[data-p='+k+']'),l=k==='r'?R:G,n=k==='r'?r:g,x=l[n],v=p.querySelector('.svview'),h=v.querySelector('.hi');v.querySelector('.lo').src='/face/'+x[0]+'.jpg';const src='/img/'+x[1]+'.jpg';
  if(h.getAttribute('src')!==src){h.style.opacity=0;h.onload=()=>{fit(v,x);h.style.opacity=1};h.src=src}else if(h.complete)fit(v,x);
  p.querySelector('.svnav span').innerHTML=(n+1)+' / '+l.length+(x[2]?' · <span class="notr">'+new Date(x[2].length===10?x[2]+'T12:00':x[2].slice(0,4)+'-07-01T12:00').toLocaleDateString(document.documentElement.lang||'en',x[2].length===10?{year:'numeric',month:'short',day:'numeric'}:{year:'numeric'})+'</span>':' · no date')};
 const all=()=>{if(G)draw('g');draw('r');m.querySelector('.svw').textContent=whole?'Only the face':'Whole photo';if(G)svPaint()},step=(k,n)=>{if(k==='r'){r=(r+n+R.length)%R.length;own=true}else{g=(g+n+G.length)%G.length;if(!own)near()}all()};
 const close=()=>{m.remove();removeEventListener('resize',all);if(from&&from.isConnected)from.focus({preventScroll:true})};
 m.onclick=e=>{const b=e.target.closest('[data-go]');if(e.target===m||e.target.closest('.svx'))close();else if(b)step(b.closest('.svp').dataset.p,+b.dataset.go);else if(e.target.closest('.svview,.svw')){whole=!whole;all()}};
 m.onkeydown=e=>{const k=e.key.toLowerCase(),f={escape:close,arrowright:()=>step(G?'g':'r',1),arrowleft:()=>step(G?'g':'r',-1),arrowup:()=>step('r',-1),arrowdown:()=>step('r',1),...(G?{y:()=>svSet(gid,'same'),n:()=>svSet(gid,'diff'),u:()=>svSet(gid,'')}:{})}[k];
  if(f){e.preventDefault();e.stopPropagation();f()}else if(k==='tab'){const l=[...m.querySelectorAll('button')],a=document.activeElement;if(e.shiftKey&&a===l[0]){e.preventDefault();l[l.length-1].focus()}else if(!e.shiftKey&&a===l[l.length-1]){e.preventDefault();l[0].focus()}}};
 addEventListener('resize',all);if(G)near();all();m.querySelector('.svw').focus()}
