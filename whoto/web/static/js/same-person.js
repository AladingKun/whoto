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
// Same and Different are sent, and only by Apply. Where you are is kept in this browser: who's to come, choices not applied yet, what was done.
const SVKEY='wreview';let SV=null,SVD=null,SVBUSY=false,SVLIVE=false,SVCUR=0,SVKEPT=true;
function svLoad(lib){let v=null;try{v=JSON.parse(localStorage.getItem(SVKEY))}catch(e){}if(!v||v.lib!==lib||!Array.isArray(v.hist))v={lib,ids:null,at:0,hist:[],draft:{},seen:[],ended:false};v.sig=v.sig||{};return v}
function svSave(){try{localStorage.setItem(SVKEY,JSON.stringify(SV));SVKEPT=true}catch(e){SVKEPT=false}}
function svFresh(v){Object.assign(v,{ids:null,at:0,hist:[],mile:0,ended:false})}
const svOpen=v=>!!(v.ids&&!v.ended&&v.at<v.ids.length&&(v.at||v.hist.length||Object.values(v.draft).some(d=>Object.keys(d).length)));
const svGo=()=>{const id=SV.ids[SV.at];history.replaceState(null,'','/suggest'+(id?'?for='+id:''));return refresh(null,{top:true})};
// after the page is there (its script runs before the end of it)
const onceUp=f=>document.readyState==='loading'?addEventListener('DOMContentLoaded',f,{once:true}):f();
function svInit(){const el=document.getElementById('sv');if(!el)return;SVD=JSON.parse(document.getElementById('svd').textContent);SV=svLoad(SVD.lib);
 if(!SVLIVE&&SV.ended)svFresh(SV);
 // people there's a question about since the last time (or left out by an older version's short rounds)
 if(!SVLIVE&&SV.ids)SV.ids.push(...SVD.people.filter(i=>!SV.ids.includes(i)&&!SV.seen.includes(i)));SVLIVE=true;
 // answers taken back somewhere else (the Undo button, another tab): their choices are there again
 const steps=new Set(SVD.steps);for(let i=SV.hist.length-1;i>=0;i--){const h=SV.hist[i];if(h.epoch!==SVD.epoch)h.step=null;if(!h.step||steps.has(h.step)||SVD.steps.length&&parseInt(h.step)<parseInt(SVD.steps[0]))continue;
  SV.hist.splice(i,1);SV.draft[h.id]=h.was;SV.seen=SV.seen.filter(x=>x!==h.id);if(SV.ids){if(!SV.ids.includes(h.id))SV.ids.splice(SV.at,0,h.id);SV.at=SV.ids.indexOf(h.id)}SV.ended=false}
 if(!SV.ids){let l=SVD.people.filter(i=>!SV.seen.includes(i));if(!l.length){SV.seen=[];l=SVD.people}SV.ids=[...l];SV.at=0}
 // people who are gone since (merged, renamed into someone, nothing left to ask)
 while(SV.at<SV.ids.length&&(!SVD.people.includes(SV.ids[SV.at])||(SVD.asked===SV.ids[SV.at]&&SVD.target!==SV.ids[SV.at])))SV.ids.splice(SV.at,1);
 svSave();if(!SV.ids.length&&!SV.hist.length){el.classList.remove('svwait');return}
 if(SV.at>=SV.ids.length)return svEnd(el);if(SVD.target!==SV.ids[SV.at])return svGo();
 // a choice about a group that's gone, or has other faces now (an update of the groups), isn't a choice about this group
 const d=SV.draft[SVD.target];let lost=0;if(d)for(const k in d)if(!SVD.groups[k]||SV.sig[k]&&SV.sig[k]!==SVD.sigs[k]){delete d[k];lost++}if(lost)svSave();
 el.classList.remove('svwait');KEYS.sv=svKeys;SVCUR=0;
 el.querySelector('.svpos').textContent='Person '+(SV.at+1)+' of '+SV.ids.length;el.querySelector('.svprog i').style.width=100*SV.at/SV.ids.length+'%';svPaint();svRing(0,true);
 if(lost)onceUp(()=>ntoast(lost===1?'1 choice was cleared: that group changed since.':lost+' choices were cleared: those groups changed since.',6000))}
const svDec=()=>SV.draft[SVD.target]||(SV.draft[SVD.target]={}),svCards=()=>[...document.querySelectorAll('.scd')];
const svCount=()=>{const v=Object.values(svDec()),n=svCards().length,y=v.filter(x=>x==='same').length,o=v.filter(x=>x==='diff').length;return[y,o,n-y-o]};
function svPaint(){const D=svDec(),l=svCards();document.querySelectorAll('.scd,.svbox').forEach(c=>{const v=D[c.dataset.gid]||'';c.dataset.is=v;c.querySelectorAll('.svd [data-d]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.d===v))});
 const[y,n,u]=svCount(),go=document.getElementById('svgo'),bk=document.getElementById('svback'),h=SV.hist[SV.hist.length-1],t=document.getElementById('undo');if(!go)return;go.disabled=!(y+n)||SVBUSY;document.getElementById('svskip').disabled=SVBUSY;
 document.querySelector('.svsum').innerHTML=(y+n?[[y,'to merge'],[n,'different'],[u,'for later']].filter(x=>x[0]).map(x=>'<span>'+x[0]+' '+x[1]+'</span>').join(' · '):'<span>Choose a match, or skip this person</span>')+(SVKEPT?'':' · <span class="ckerr">Can’t be kept for later: apply before you leave</span>');
 // back: to the person skipped (nothing to undo), or the last answer taken back, if it's still the newest change
 bk.hidden=!h;if(h){const ok=h.skip||t&&t.dataset.step===h.step;bk.disabled=!ok||SVBUSY;bk.querySelector('span').textContent=h.skip?'Return to skipped person':'Undo last answer';bk.title=ok?'':'Something else was changed since. Use Undo at the top.'}
 const open=l.filter(c=>!D[c.dataset.gid]);for(const[k,ok]of[['likely',open.some(c=>c.classList.contains('likely'))],['rest',open.length],['clear',y+n]]){const b=document.querySelector('[data-all='+k+']');if(b)b.disabled=!ok}}
function svPut(D,g,v){if(v){D[g]=v;SV.sig[g]=SVD.sigs[g]}else delete D[g]}
function svSet(g,v){if(SVBUSY)return;svPut(svDec(),g,v);svSave();svPaint()}
// for all of them at once. What you chose yourself stays: likely and rest only touch those still open
function svAll(what){if(SVBUSY)return;const D=svDec();for(const c of svCards()){const g=c.dataset.gid;if(what==='clear')svPut(D,g,'');else if(D[g])continue;else if(what==='rest')svPut(D,g,'diff');else if(what==='likely'&&c.classList.contains('likely'))svPut(D,g,'same')}svSave();svPaint()}
function svRing(i,still){const l=svCards();if(!l.length)return;SVCUR=Math.max(0,Math.min(l.length-1,i));l.forEach((c,k)=>c.classList.toggle('cur',k===SVCUR));if(!still){l[SVCUR].focus({preventScroll:true});l[SVCUR].scrollIntoView({block:'nearest',behavior:MOTION()?'smooth':'auto'})}}
// busy until the next person is there: nothing can be sent twice, or land on the wrong person
async function svHold(f){SVBUSY=true;svPaint();try{return await f()}finally{SVBUSY=false;if(document.getElementById('svgo'))svPaint()}}
function svApply(){if(SVBUSY)return;const D={...svDec()},ids=v=>Object.keys(D).filter(k=>D[k]===v).map(Number),yes=ids('same'),no=ids('diff'),id=SVD.target,later=svCount()[2];if(!yes.length&&!no.length)return;
 return svHold(async()=>{let j;try{j=await(await fetch('/api/suggest/batch',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({target:id,yes,no})})).json()}catch(e){j={error:'Whoto isn’t running. Your choices are kept: try again when it is.'}}
  // what you chose stays. (If the answer got lost on the way after all, the groups are gone, and the page says so when you try again)
  if(j.error){if(j.error.startsWith('These groups changed')){await refresh();ntoast('These groups changed since the page loaded. Choices that still fit are kept.',6000)}else toast(j.error);return}
  setStep(j);PEOPLE=null;delete SV.draft[id];SV.hist.push({id,yes:yes.length,no:no.length,later,step:j.step,epoch:SVD.epoch,was:D});SV.at++;SV.seen=[...SV.seen.filter(x=>x!==id),id];svSave();
  if(yes.length)try{await flyInto(svCards().filter(c=>D[c.dataset.gid]==='same').map(c=>c.querySelector('img')),document.querySelector('.svrefs img'))}catch(e){}
  await svGo();if(!svMile())ntoast(j.label,2500)})}
// every ten people: a small note, nothing to click away
function svMile(){const l=SV.hist.filter(h=>!h.skip),n=l.length;if(!n||n%10||(SV.mile||0)>=n||document.querySelector('.svend'))return false;SV.mile=n;svSave();const y=l.reduce((a,h)=>a+h.yes,0),e=document.getElementById('toast');
 e.innerHTML='<span>'+n+' people reviewed</span>'+(y?' · <span>'+y.toLocaleString()+' group'+(y===1?'':'s')+' merged</span>':'')+' · <a href="#" onclick="svStop();return false"><u>Finish for now</u></a>';e.style.display='block';clearTimeout(e._t);e._t=setTimeout(()=>{e.style.display='none'},7000);return true}
// the choices made so far aren't sent and not lost: they're there when this person comes again
function svSkip(){if(SVBUSY)return;const id=SVD.target,n=svCount();SV.hist.push({id,skip:true,yes:0,no:0,later:n[0]+n[1]+n[2]});SV.at++;SV.seen=[...SV.seen.filter(x=>x!==id),id];svSave();
 return svHold(async()=>{await svGo();if(n[0]+n[1])ntoast('Skipped. Your choices here are kept for next time.',3000)})}
// back to the person before, with the choices as they were. global: the Undo button at the top or Ctrl+Z, which must do what it says: a
// skip is not in it. Returns false if it's not ours
function svUndo(global){const h=SV&&SV.hist[SV.hist.length-1];if(!h||SVBUSY)return !!SVBUSY;const u=document.getElementById('undo');if(h.skip?global:!u||u.dataset.step!==h.step)return false;
 svHold(async()=>{const j=h.skip?{}:await apiq('/api/undo',{step:h.step});if(!j)return;SV.hist.pop();if(h.was)SV.draft[h.id]=h.was;SV.seen=SV.seen.filter(x=>x!==h.id);
  if(!SV.ids.includes(h.id))SV.ids.splice(SV.at,0,h.id);SV.at=SV.ids.indexOf(h.id);SV.ended=false;svSave();await svGo();if(j.msg)ntoast(j.msg,2500)});return true}
// leaving with choices not applied: the Review page says they're kept
function svLeave(){if(SV&&Object.values(SV.draft).some(d=>Object.keys(d).length))try{sessionStorage.setItem('svnote','1')}catch(e){}}
// what was done so far; it carries on from here
function svStop(){if(SVBUSY)return;const t=document.getElementById('toast');if(t)t.style.display='none';history.replaceState(null,'','/suggest');svSum(document.getElementById('sv'),true)}
function svEnd(el){SV.ended=true;svSave();history.replaceState(null,'','/suggest');svSum(el,false)}
function svSum(el,more){delete KEYS.sv;const s=k=>SV.hist.reduce((a,h)=>a+h[k],0),done=SV.hist.filter(h=>!h.skip).length,sk=SV.hist.length-done,row=(n,a,b)=>n?'<p>'+n.toLocaleString()+' '+(n===1?a:b)+'</p>':'',h=SV.hist[SV.hist.length-1],u=document.getElementById('undo');
 el.classList.remove('svwait');el.innerHTML='<div class="svend"><div class="svok">✓</div><h1>'+(more?'So far':'You’ve been through everyone')+'</h1>'+(SV.hist.length?'':'<p>Nothing yet.</p>')+row(done,'person answered','people answered')+row(sk,'person skipped','people skipped')+row(s('yes'),'group merged','groups merged')+row(s('no'),'group marked different','groups marked different')+row(s('later'),'group left for later','groups left for later')+
  (more?'<p class="muted">Next time it carries on from here.</p>':'')+'<div class="bar"><a class="btn'+(more?'':' pri')+'" href="/todo">Back to Review</a>'+(more?'<button class="pri" onclick="svGo()">Carry on</button>':SVD.people.length?'<button onclick="svMore()">Go through the open ones again</button>':'')+
  (h&&(h.skip||u&&u.dataset.step===h.step)?'<button onclick="svUndo()">'+(h.skip?'Return to skipped person':'Undo last answer')+'</button>':'')+'</div></div>'}
function svMore(){svFresh(SV);svSave();history.replaceState(null,'','/suggest');refresh(null,{top:true})}
function svKeys(e){if(/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey||VI>=0||document.querySelector('.pmodal,details.more[open]'))return;const k=e.key.toLowerCase(),c=svCards()[SVCUR],t=e.target;if(!c)return;
 // a button or link reached with Tab does what it's for. (After a click on Same, Enter applies)
 if(k==='enter'&&t.closest('a,button:not(#svgo),summary,header')&&!t.matches('.svd button:not(:focus-visible)'))return;if(k===' '&&t.closest('a,button,summary,header'))return;
 const mark=v=>()=>{svSet(c.dataset.gid,v);if(v)svRing(SVCUR+1)};
 const f={arrowright:()=>svRing(SVCUR+1),arrowleft:()=>svRing(SVCUR-1),y:mark('same'),n:mark('diff'),u:mark(''),' ':()=>svLook(+c.dataset.gid,0),enter:svApply,s:svSkip,l:()=>svAll('likely'),'?':kbHelp}[k];if(!f)return;e.preventDefault();if(!e.repeat||k.startsWith('arrow'))f()}
document.addEventListener('click',e=>{const b=e.target.closest('.scd .svd [data-d]');if(!b)return;const c=b.closest('.scd');svSet(c.dataset.gid,b.dataset.d);svRing(svCards().indexOf(c),true)});
document.addEventListener('focusin',e=>{const c=e.target.closest&&e.target.closest('.scd');if(c&&SVD)svRing(svCards().indexOf(c),true)});
// look closer: the group on the right, the person on the left, from about the same time. gid null: only the person. r: this picture of them
function svLook(gid,i,r){const G=gid?SVD.groups[gid]:null;cmpBox({R:SVD.refs,G,r:G?r:i,g:G?i:0,who:SVD.name,cap:G?SVD.letters[gid]:'',gid:G?gid:null})}
// two faces next to each other, also for Faces to check. o.R, o.G: [[face, photo, date, x1, y1, x2, y2]] of the person and of what's compared
// with them; o.gid: decide with Same, Different, Not sure (as on the card); o.yes, o.no: or with Yes and No, which closes it
function cmpBox(o){if(document.querySelector('.svbox'))return;const{R,G,gid}=o,from=document.activeElement,m=document.createElement('div');m.className='pmodal';let own=o.r!=null,r=own?o.r:0,g=o.g||0,whole=false;
 const pane=(k,t)=>'<div class="svp" data-p="'+k+'"><div class="svcap">'+t+'</div><button type="button" class="svview" title="Show the whole photo"><img class="lo" alt=""><img class="hi" alt=""><i></i></button><div class="svnav"><button type="button" data-go="-1" aria-label="Before">‹</button><span class="muted"></span><button type="button" data-go="1" aria-label="Next">›</button></div></div>';
 m.innerHTML='<div class="pbox svbox" role="dialog" aria-modal="true" aria-label="Look closer" data-gid="'+(gid||'')+'"><button type="button" class="x svx" aria-label="Close">×</button><div class="svps">'+pane('r',o.who?'<b class="notr">'+esc(o.who)+'</b>':'<b>Unnamed group</b>')+(G?pane('g',o.cap?'<b data-t="Group {x}" data-x="'+o.cap+'">Group '+o.cap+'</b>':'<b>This face</b>'):'')+'</div><div class="bar svlb"><button type="button" class="svw">Whole photo</button><span class="sp"></span>'+
  (gid?'<div class="svd"><button type="button" data-d="same"><i>✓</i>Same</button><button type="button" data-d="diff"><i>✕</i>Different</button><button type="button" data-d=""><i>?</i>Not sure</button></div>':o.yes?'<button type="button" class="ckyes" data-y="1"><i>✓</i>Yes <kbd class="kb">Y</kbd></button><button type="button" class="ckno" data-y="0"><i>✕</i>No <kbd class="kb">N</kbd></button>':'')+'</div></div>';
 document.body.append(m);const day=x=>x[2]?Date.parse(x[2].length===10?x[2]:x[2].slice(0,4)+'-07-01'):NaN,near=()=>{const t=day(G[g]);if(isNaN(t))return;let b=null;R.forEach((x,k)=>{const d=Math.abs(day(x)-t);if(!isNaN(d)&&(b===null||d<b)){b=d;r=k}})};
 const fit=(v,x)=>{const h=v.querySelector('.hi'),W=h.naturalWidth,H=h.naturalHeight,S=v.clientWidth,T=v.clientHeight,b=v.querySelector('i');if(!W)return;const bw=(x[5]-x[3])*W,bh=(x[6]-x[4])*H,z=whole?Math.min(S/W,T/H):Math.min(S,T)/(Math.max(bw,bh)*1.7);
   const X=whole?(S-W*z)/2:S/2-(x[3]*W+bw/2)*z,Y=whole?(T-H*z)/2:T/2-(x[4]*H+bh/2)*z;v.classList.toggle('whole',whole);Object.assign(h.style,{width:W*z+'px',height:H*z+'px',left:X+'px',top:Y+'px'});Object.assign(b.style,{display:whole?'block':'none',left:X+x[3]*W*z+'px',top:Y+x[4]*H*z+'px',width:bw*z+'px',height:bh*z+'px'})};
 const draw=k=>{const p=m.querySelector('[data-p='+k+']'),l=k==='r'?R:G,n=k==='r'?r:g,x=l[n],v=p.querySelector('.svview'),h=v.querySelector('.hi');v.querySelector('.lo').src='/face/'+x[0]+'.jpg';const src='/img/'+x[1]+'.jpg';
  if(h.getAttribute('src')!==src){h.style.opacity=0;h.onload=()=>{fit(v,x);h.style.opacity=1};h.src=src}else if(h.complete)fit(v,x);
  p.querySelector('.svnav span').innerHTML=(n+1)+' / '+l.length+(x[2]?' · <span class="notr">'+new Date(x[2].length===10?x[2]+'T12:00':x[2].slice(0,4)+'-07-01T12:00').toLocaleDateString(document.documentElement.lang||'en',x[2].length===10?{year:'numeric',month:'short',day:'numeric'}:{year:'numeric'})+'</span>':' · no date')};
 const all=()=>{if(G)draw('g');draw('r');m.querySelector('.svw').textContent=whole?'Only the face':'Whole photo';if(gid)svPaint()},step=(k,n)=>{if(k==='r'){r=(r+n+R.length)%R.length;own=true}else{g=(g+n+G.length)%G.length;if(!own)near()}all()};
 const close=()=>{m.remove();removeEventListener('resize',all);if(from&&from.isConnected)from.focus({preventScroll:true})};
 const say=y=>{close();y?o.yes():o.no()};
 m.onclick=e=>{const b=e.target.closest('[data-go]'),d=e.target.closest('[data-d]'),y=e.target.closest('[data-y]');if(d)return svSet(gid,d.dataset.d);if(y)return say(+y.dataset.y);if(e.target===m||e.target.closest('.svx'))close();else if(b)step(b.closest('.svp').dataset.p,+b.dataset.go);else if(e.target.closest('.svview,.svw')){whole=!whole;all()}};
 m.onkeydown=e=>{const k=e.key.toLowerCase(),f={escape:close,arrowright:()=>step(G&&G.length>1?'g':'r',1),arrowleft:()=>step(G&&G.length>1?'g':'r',-1),arrowup:()=>step('r',-1),arrowdown:()=>step('r',1),...(gid?{y:()=>svSet(gid,'same'),n:()=>svSet(gid,'diff'),u:()=>svSet(gid,'')}:o.yes?{y:()=>say(1),n:()=>say(0)}:{})}[k];
  if(f){e.preventDefault();e.stopPropagation();f()}else if(k==='tab'){const l=[...m.querySelectorAll('button')],a=document.activeElement;if(e.shiftKey&&a===l[0]){e.preventDefault();l[l.length-1].focus()}else if(!e.shiftKey&&a===l[l.length-1]){e.preventDefault();l[0].focus()}}};
 addEventListener('resize',all);if(G&&!own)near();m.querySelectorAll('.svp').forEach(p=>{if((p.dataset.p==='r'?R:G).length<2)p.querySelectorAll('.svnav button').forEach(b=>b.hidden=true)});all();m.querySelector('.svw').focus()}
