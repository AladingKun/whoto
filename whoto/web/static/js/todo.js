// Review: the two counts that take a moment are filled in after the page shows
// Faces to check: one at a time. Answers go to the server in order (so Undo takes back the last one); the next batch loads in the
// background while you answer. rest: how many the server has besides those in q (null: not known yet, 0: that was all)
let CK=null;const CKN=30,CKLOW=10;
function checkInit(person){CK={person,q:[],skip:new Set(),done:new Set(),hist:[],rest:null,busy:false,err:false,gen:0,wait:0,chain:Promise.resolve()};
 try{for(const x of JSON.parse(sessionStorage.getItem('ckskip')||'[]'))CK.skip.add(x)}catch(e){}
 KEYS.ck=ckKeys;ckFill();ckShow()}
function ckKeys(e){if(!CK||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey||document.querySelector('.pmodal,.pbox'))return;const k=e.key.toLowerCase();
 if((k===' '||k==='enter')&&e.target.closest('a,button,summary'))return;const a={y:'yes',n:'no',s:'skip',a:'else',' ':'look',z:'undo','?':'help'}[k];if(!a)return;e.preventDefault();if(!e.repeat||a==='look')ckAct(a)}
// the only place that asks the server for more: when few are left, there are more, and nothing went wrong
async function ckFill(){if(CK.busy||CK.err||CK.rest===0||CK.q.length>=CKLOW)return;CK.busy=true;const c=CK,gen=CK.gen,late=()=>CK!==c||c.gen!==gen;let n=0;
 try{const r=await fetch('/api/check',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({person:c.person,skip:[...c.skip,...c.done,...c.q.map(x=>x.fid)],n:CKN})}),j=await r.json();
  if(!r.ok||!Array.isArray(j.items)||typeof j.total!=='number')throw 0;if(late())return;
  const have=new Set(c.q.map(x=>x.fid));for(const it of j.items)if(!have.has(it.fid)&&!c.done.has(it.fid)&&!c.skip.has(it.fid)){c.q.push(it);n++}
  c.rest=j.total;if(!n&&j.total)c.err=true;for(const it of c.q.slice(0,4))new Image().src='/thumb/'+it.photo+'.jpg'}  // (more, it says, but none came: don't keep asking)
 catch(e){if(late())return;c.err=true}
 c.busy=false;if(n)ckFill();ckShow(true)}
function ckRetry(){CK.err=false;ckFill();ckShow()}
const ckLeft=()=>(CK.q.length+(CK.rest||0)).toLocaleString()+' left'+(CK.err?' · <span class="ckerr">Couldn’t load more.</span> <a href="#" onclick="ckRetry();return false">Try again</a>':'');
// soft: only the number, if the same face is still shown
function ckShow(soft){const el=document.getElementById('ck');if(!el)return;const it=CK.q[0],card=el.querySelector('.ckcard');
 if(it&&soft&&card&&+card.dataset.fid===it.fid){el.querySelector('.cknum').innerHTML=ckLeft();return}
 if(!it){const back=CK.hist.length?'<button onclick="ckAct(\'undo\')">Undo last answer</button>':'';
  el.innerHTML=CK.err?'<div class="ftask"><p>Couldn’t load the faces.</p><div class="bar"><button class="pri" onclick="ckRetry()">Try again</button></div></div>':CK.busy||CK.rest===null?'<p class="muted">Loading…</p>':CK.wait?'<p class="muted">Saving…</p>':
   '<div class="svend"><div class="svok">✓</div><h1>All checked</h1>'+(CK.skip.size?'<p>You skipped '+CK.skip.size.toLocaleString()+' face'+(CK.skip.size===1?'':'s')+'.</p>':'')+'<div class="bar"><a class="btn pri" href="/todo">Back to Review</a>'+(CK.skip.size?'<button onclick="ckUnskip()">Show skipped faces again</button>':'')+back+'</div></div>';return}
 const b=it.box,bx=`left:${b[0]*100}%;top:${b[1]*100}%;width:${(b[2]-b[0])*100}%;height:${(b[3]-b[1])*100}%`;
 el.innerHTML=`<div class="ckcard" data-fid="${it.fid}"><div class="ckq" data-t="Is this {x}?" data-x="${esc(it.name)}">${esc('Is this '+it.name+'?')}</div>
  <div class="ckrefs"><a class="notr" href="/p/${it.pid}" target="_blank">${esc(it.name)} ↗</a>${it.refs.map((f,i)=>`<button type="button" class="ckr" onclick="ckLook(${i})" title="Look closer"><img src="/face/${f}.jpg" alt=""></button>`).join('')}</div>
  <div class="ckrow"><button type="button" class="ckface" onclick="ckLook()" title="Look closer"><img src="/face/${it.fid}.jpg" alt=""></button>
  <a class="ckph" href="/photo/${it.photo}" target="_blank" title="Open the photo (new tab)"><img src="/thumb/${it.photo}.jpg" alt=""><i style="${bx}"></i></a></div>
  <div class="ckbtns"><button class="ckyes" onclick="ckAct('yes')"><i>✓</i>Yes <kbd class="kb">Y</kbd></button><button class="ckno" onclick="ckAct('no')"><i>✕</i>No <kbd class="kb">N</kbd></button>
  <button onclick="ckAct('else')">Someone else… <kbd class="kb">A</kbd></button><button onclick="ckAct('skip')">Skip <kbd class="kb">S</kbd></button>
  <button onclick="ckAct('undo')"${CK.hist.length?'':' disabled'}>${CK.hist.length&&CK.hist[CK.hist.length-1].skip?'Return to skipped face':'Undo last answer'}</button></div>
  <div class="muted cknum">${ckLeft()}</div></div>`}
function ckSave(){try{sessionStorage.setItem('ckskip',JSON.stringify([...CK.skip].slice(-5000)))}catch(e){}}
function ckUnskip(){CK.skip.clear();CK.hist=CK.hist.filter(h=>!h.skip);ckSave();CK.gen++;CK.busy=false;CK.err=false;CK.rest=null;ckFill();ckShow()}
function ckLook(r){const it=CK.q[0];if(!it||!it.look.length)return;cmpBox({R:it.look,G:[it.me],r,g:0,who:it.name,yes:()=>ckAct('yes'),no:()=>ckAct('no')})}
// global: the Undo button at the top or Ctrl+Z. It takes back what it says, so it's only ours if the last answer here is what it says
function ckUndo(global){const h=CK&&CK.hist[CK.hist.length-1];if(!h)return false;if(global){const u=document.getElementById('undo');if(h.skip||h.step&&(!u||u.dataset.step!==h.step))return false}ckAct('undo');return true}
async function ckAct(a){const it=CK.q[0];
 if(a==='help')return kbHelp();if(a==='look')return ckLook();
 if(a==='undo'){const h=CK.hist.pop();if(!h)return;CK.q.unshift(h.it);
  if(h.skip){CK.skip.delete(h.it.fid);ckSave()}else{CK.wait++;CK.chain=CK.chain.then(()=>h.lost?null:apiq('/api/undo',{step:h.step})).then(j=>{CK.wait--;
   if(!j){if(!h.lost){CK.q=CK.q.filter(x=>x!==h.it);CK.done.add(h.it.fid);ckShow()}return}ntoast(j.msg||'Undone',1500);const u=document.getElementById('undo');if(j.next)setUndo(j.next);else if(u)u.hidden=true})}
  CK.done.delete(h.it.fid);ckShow();return}
 if(!it)return;
 if(a==='skip'){CK.skip.add(it.fid);ckSave();CK.q.shift();CK.hist.push({it,skip:true});ckFill();ckShow();return}
 let url,body;
 if(a==='yes'){url='/api/faces/confirm';body={ids:[it.fid],person:it.pid}}
 else if(a==='no'){url='/api/faces/remove';body={ids:[it.fid],person:it.pid}}
 else{const p=await pickPerson('Who is it?',{exclude:it.pid});if(!p||CK.q[0]!==it)return;url='/api/faces/assign';body={ids:[it.fid],name:p.name}}
 const h={it};CK.q.shift();CK.done.add(it.fid);CK.hist.push(h);CK.wait++;ckFill();ckShow();
 CK.chain=CK.chain.then(()=>apiq(url,body)).then(j=>{CK.wait--;
  if(!j){h.lost=true;if(CK.hist.includes(h)){CK.hist=CK.hist.filter(x=>x!==h);CK.done.delete(it.fid);CK.q.unshift(it)}ckShow();return}  // not saved: the face is there again
  h.step=j.step;setUndo(j.label);ntoast(j.label,1400);if(!CK.q.length)ckShow()})}
// the keys of this page, for the ? key and the keyboard button
function kbHelp(){const l=JSON.parse((document.getElementById('kbd')||{}).textContent||'[]');if(!l.length||document.querySelector('.kbox'))return;const from=document.activeElement;
 const[m,shut]=fBox('<div class="ptitle">Keyboard</div><table class="kbt">'+l.map(([k,t])=>'<tr><td>'+k.map(x=>'<kbd class="kb notr">'+x+'</kbd>').join(' ')+'</td><td>'+t+'</td></tr>').join('')+'</table><div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="pri cno">Close</button></div>','kbox');
 const close=()=>{shut();if(from&&from.isConnected)from.focus({preventScroll:true})};m.addEventListener('keydown',e=>{if(e.key==='Escape'||e.key==='?'){e.preventDefault();e.stopPropagation();close()}},true);m.querySelector('.cno').onclick=close;m.querySelector('.cno').focus()}
// Possible mistakes in bulk: 30 of one person's surest guesses; click the wrong ones, confirm the rest
let BK=null;
async function bulkInit(person){BK={person,items:[],done:new Set(),people:[]};
 try{BK.people=await (await fetch('/api/check/people')).json()}catch(e){}
 if(!BK.person&&BK.people.length)BK.person=BK.people[0][0];bulkPeople();bulkLoad()}
function bulkPeople(){const el=document.getElementById('bkp');
 el.innerHTML='<span class="tlbl">Whose</span>'+BK.people.slice(0,16).map(([id,n,c])=>`<a class="chip${id===BK.person?' on':''}" href="#" onclick="bulkPick(${id});return false">${esc(n)} <span class="muted">${c.toLocaleString()}</span></a>`).join('')}
function bulkPick(id){BK.person=id;const u=new URL(location.href);u.searchParams.set('person',id);history.replaceState(null,'',u);bulkPeople();bulkLoad()}
async function bulkLoad(){const el=document.getElementById('bk');el.innerHTML='<p class="muted">Loading…</p>';
 if(!BK.person){el.innerHTML='<div class="ftask"><h2 class="fh2">All checked ✓</h2><p class="muted">No guesses left. <a href="/todo">Back to Review</a></p></div>';return}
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
async function todoCounts(){const wait='<i class="wait"></i>',tn=k=>document.querySelector('#t-'+k+' .tnum');
 try{if(sessionStorage.getItem('svnote')){sessionStorage.removeItem('svnote');onceUp(()=>ntoast('Choices saved for later',2500))}}catch(e){}
 let j;try{const r=await fetch('/api/todo/counts');j=await r.json();if(!r.ok||!j.faces)throw 0}catch(e){if(!document.getElementById('tnext'))return;
  for(const k of['q','check'])tn(k).innerHTML='<button type="button" class="tretry" onclick="todoRetry()">Couldn’t count. Try again</button>';return todoNext(null)}
 if(!tn('q'))return;
 const set=(k,n)=>{tn(k).textContent=n.toLocaleString()+' '+(k==='q'?n===1?'group':'groups':n===1?'face':'faces');tn(k).dataset.n=n};
 set('q',j.questions);set('check',j.check);todoDone();todoNext(j);
 const t=document.getElementById('t-check');
 if(j.people.length&&!t.querySelector('.tpeople')){
  const l=document.createElement('div');l.className='tpeople';
  l.innerHTML=j.people.map(([id,n,c])=>`<a class="notr" href="/check?person=${id}">${esc(n)} <span class="muted">${c.toLocaleString()}</span></a>`).join('');
  t.querySelector('.ttext').appendChild(l)}}
function todoRetry(){for(const k of['q','check'])document.querySelector('#t-'+k+' .tnum').innerHTML='<i class="wait"></i>';document.getElementById('tnext').innerHTML='<i class="wait"></i>';todoCounts()}
// what's done goes under Completed tasks; a heading with nothing under it goes too
function todoDone(){const box=document.getElementById('tdone');if(!box)return;const l=box.querySelector('.tasks');document.querySelectorAll('.tsec .task').forEach(t=>{if(t.querySelector('.tnum').dataset.n==='0')l.append(t)});
 const n=l.children.length;box.hidden=!n;box.querySelector('summary').textContent='Completed tasks ('+n+')';document.querySelectorAll('.tsec').forEach(s=>s.hidden=!s.querySelector('.task'))}
// the one thing to do now: what you stopped in the middle of, else the first with work left. j: null if the counts didn't come
function todoNext(j){const el=document.getElementById('tnext');if(!el)return;const D=JSON.parse(document.getElementById('todod').textContent),n=k=>+((document.querySelector('#t-'+k+' .tnum')||{dataset:{}}).dataset.n||0),v=svLoad(D.lib),open=j&&j.ask&&svOpen(v);
 const card=(t,p,f,b,h)=>{el.innerHTML='<div class="tnt"><h2>'+t+'</h2><p class="muted">'+p+'</p><a class="btn pri" href="'+h+'">'+b+' <span aria-hidden="true">→</span></a></div><div class="tfaces">'+(f||[]).slice(0,5).map(x=>'<img src="/face/'+x+'.jpg" alt="">').join('')+'</div>'};
 if(open)return card('Carry on where you stopped','Person '+(v.at+1)+' of '+v.ids.length,j.faces.q,'Continue reviewing','/suggest');
 const go={name:()=>card('Who do you recognize?','Naming familiar people helps Whoto find more photos.',D.name,'Start naming','/strangers?tab=name'),
  q:()=>card('Is it the same person?','Your answers bring one person’s photos together.',j.faces.q,'Check matches','/suggest'),
  check:()=>card('Are these faces right?','Each answer helps Whoto sort new photos.',j.faces.check,'Check faces','/check'),
  strangers:()=>card('Do you know these people?','You can hide the ones you don’t.',D.strangers,'Look at them','/strangers')};
 const has={name:n('name'),q:j&&j.ask,check:j&&j.check,strangers:n('strangers')},k=(D.first?['name','q','check','strangers']:['q','check','name','strangers']).find(x=>has[x]);
 if(k)go[k]();else el.innerHTML=j?'<div class="tnt"><h2>'+(document.querySelector('.tsec .task')?'People reviewed ✓':'All done ✓')+'</h2><p class="muted">New photos can bring new questions.</p></div>':'<div class="tnt"><h2>Couldn’t load what’s left</h2><p class="muted">Whoto may still be starting.</p><button onclick="todoRetry()">Try again</button></div>'}
// Update groups: always asked first. go: the page to show afterwards. (The only way to start it: regroup is just for here)
let RGBUSY=false;
function updateGroups(go){if(RGBUSY||document.querySelector('.rgask'))return;const from=document.activeElement;
 const[m,shut]=fBox('<div class="ptitle">Update face groups?</div><p>Whoto sorts the faces you haven’t confirmed again, using the names and matches you’ve given. Your names and confirmed faces stay.</p><p><b>You can’t undo earlier changes after this.</b></p><p class="muted">It can take a minute.</p>'+
  '<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="pri dyes okb">Update groups</button></div>','rgask');
 const close=()=>{shut();if(from&&from.isConnected)from.focus({preventScroll:true})};m.querySelector('.cno').onclick=close;m.querySelector('.dyes').onclick=()=>{shut();regroup(go||'/todo')};m.querySelector('.cno').focus()}
// it runs in the background (20 s to a minute); a box shows its steps, then go to `go`
async function regroup(go){if(RGBUSY)return;RGBUSY=true;const j=await apiq('/api/recluster',{});if(!j){RGBUSY=false;return}
 const m=document.createElement('div');m.className='pmodal';
 m.innerHTML='<div class="pbox dbox"><div class="ptitle">Updating groups …</div><p class="muted rgtext" style="min-height:2.6em"></p>'+
  '<div class="prog" style="width:100%"><i class="rgbar" style="width:6%"></i></div></div>';
 document.body.appendChild(m);const t=m.querySelector('.rgtext'),bar=m.querySelector('.rgbar');let w=6;
 for(;;){await new Promise(r=>setTimeout(r,700));let s;try{s=await (await fetch('/api/folders/status')).json()}catch(e){continue}
  t.textContent=s.text.replace(/^Updating groups · /,'');w=Math.min(95,w+(95-w)*0.04);bar.style.width=w+'%';
  if(s.state!=='running'){try{sessionStorage.setItem('toast',s.text)}catch(e){}if(s.state==='error'){m.remove();RGBUSY=false;toast(s.text);return}
   location.href=go;return}}}
// ⋯ More menu: close it when clicking elsewhere
document.addEventListener('click',e=>{document.querySelectorAll('details.more[open]').forEach(m=>{if(!m.contains(e.target)||e.target.closest('.menu button'))m.open=false})});
// a message that goes away by itself (no Undo: for steps the Undo button doesn't cover)
function ntoast(msg,ms){const e=document.getElementById('toast');e.textContent=msg;e.style.display='block';clearTimeout(e._t);e._t=setTimeout(()=>{e.style.display='none'},ms||4500)}
function afterAdd(msg){if(VI>=0){VDIRTY=true;VED.add(VL[VI].dataset.view);vboxes(VL[VI].dataset.view);ntoast(msg)}else{refresh(msg)}}
