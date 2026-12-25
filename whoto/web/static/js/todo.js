// To do: the two counts that take a moment are filled in after the page shows
// Check guesses: one at a time; answers go to the server in order (so Undo takes back the last one); the next
// batch loads in the background while you answer
let CK=null;
function checkInit(person){CK={person,round:+new URLSearchParams(location.search).get('n')||0,n:0,q:[],skip:new Set(),done:new Set(),hist:[],total:0,chain:Promise.resolve(),loading:null};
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
 if(CK.round&&CK.n>=CK.round){el.innerHTML='<div class="svend"><div class="svok">✓</div><h1>Round done</h1><p>'+CK.n+' faces looked at</p><div class="bar"><button class="pri" onclick="CK.n=0;ckShow()">Another '+CK.round+' faces</button><a class="btn" href="/todo">Back to To do</a><button onclick="ckAct(\'undo\')">Back one step</button></div></div>';return}
 const b=it.box,bx=`left:${b[0]*100}%;top:${b[1]*100}%;width:${(b[2]-b[0])*100}%;height:${(b[3]-b[1])*100}%`;
 el.innerHTML=`<div class="ckcard"><div class="ckq">${esc('Is this '+it.name+'?')}</div>
  <div class="ckrow"><div class="ckface"><img src="/face/${it.fid}.jpg" alt=""></div>
  <a class="ckph" href="/photo/${it.photo}" target="_blank" title="Open the photo (new tab)"><img src="/thumb/${it.photo}.jpg" alt=""><i style="${bx}"></i></a></div>
  <div class="ckrefs"><span class="muted">${esc(it.name)}:</span>${it.refs.map(f=>`<img src="/face/${f}.jpg" alt="">`).join('')}</div>
  <div class="ckbtns"><button class="ckyes" onclick="ckAct('yes')"><kbd>Y</kbd>Yes</button><button class="ckno" onclick="ckAct('no')"><kbd>N</kbd>No</button>
  <button onclick="ckAct('else')"><kbd>S</kbd>Someone else…</button><button onclick="ckAct('skip')"><kbd>→</kbd>Skip</button>
  <button onclick="ckAct('undo')"${CK.hist.length?'':' disabled'}><kbd>Z</kbd>Undo</button></div>
  <div class="muted cknum">${CK.round?(CK.n+1)+' of '+CK.round:(CK.q.length+CK.total).toLocaleString()+' left'}</div></div>`}
function ckSave(){try{sessionStorage.setItem('ckskip',JSON.stringify([...CK.skip].slice(-5000)))}catch(e){}}
function ckUnskip(){CK.skip.clear();ckSave();ckLoad().then(ckShow)}
async function ckAct(a){const it=CK.q[0];
 if(a==='undo'){const h=CK.hist.pop();if(!h)return;CK.n=Math.max(0,CK.n-1);
  if(h.skip){CK.skip.delete(h.it.fid);ckSave()}else{CK.chain=CK.chain.then(()=>apiq('/api/undo')).then(j=>{if(!j)return;ntoast(j.msg||'Undone',1500);
   const u=document.getElementById('undo');if(j.next)setUndo(j.next);else if(u)u.hidden=true})}
  CK.done.delete(h.it.fid);CK.q.unshift(h.it);ckShow();return}
 if(!it||CK.round&&CK.n>=CK.round)return;
 if(a==='skip'){CK.n++;CK.skip.add(it.fid);ckSave();CK.q.shift();CK.hist.push({it,skip:true});ckShow();return}
 let url,body;
 if(a==='yes'){url='/api/faces/confirm';body={ids:[it.fid],person:it.pid}}
 else if(a==='no'){url='/api/faces/remove';body={ids:[it.fid],person:it.pid}}
 else{const p=await pickPerson('Who is it?',{exclude:it.pid});if(!p||CK.q[0]!==it)return;url='/api/faces/assign';body={ids:[it.fid],name:p.name}}
 CK.n++;CK.q.shift();CK.done.add(it.fid);CK.hist.push({it});ckShow();
 CK.chain=CK.chain.then(()=>apiq(url,body)).then(j=>{if(!j){CK.n--;CK.hist=CK.hist.filter(h=>h.it!==it);CK.done.delete(it.fid);CK.q.unshift(it);ckShow();return}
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
 set('q',j.questions);set('check',j.check);todoNext(j);
 const t=document.getElementById('t-check');if(!t)return;
 if(j.people.length&&!t.querySelector('.tpeople')){
  const l=document.createElement('div');l.className='tpeople';
  l.innerHTML=j.people.map(([id,n,c])=>`<a class="notr" href="/check?person=${id}">${esc(n)} <span class="muted">${c.toLocaleString()}</span></a>`).join('');
  t.querySelector('.ttext').appendChild(l)}}
// the one thing to do next: a round that isn't finished, else the first with work left
function todoNext(j){const el=document.getElementById('tnext'),D=JSON.parse(document.getElementById('todod').textContent),n=k=>{const t=document.querySelector('#t-'+k+' .tnum');return t?parseInt(t.textContent.replace(/\D/g,''))||0:0};if(!el)return;window.TLIB=D.lib;
 const v=svLoad(D.lib),open=j.ask&&svOpen(v),pic=l=>'<div class="tfaces">'+l.slice(0,5).map(f=>'<img src="/face/'+f+'.jpg" alt="">').join('')+'</div>';
 const card=(k,t,p,f,b)=>{document.querySelectorAll('.task.next').forEach(x=>x.classList.remove('next'));const r=document.getElementById('t-'+k);if(r)r.classList.add('next');el.innerHTML='<div class="tnh"><div><span class="tnl">'+(open?'Carry on':'Next')+'</span><h2>'+t+'</h2><p class="muted">'+p+'</p></div>'+pic(f)+'</div><div class="tnb">'+b+'</div>'};
 const size=(l,cur,all)=>'<select class="tsize" aria-label="How many">'+l.map(x=>'<option value="'+x+'"'+(x===cur?' selected':'')+'>'+(x?x+' '+all[0]:all[1])+'</option>').join('')+'</select>';
 if(open)return card('q','Same person?','You stopped at person '+(v.at+1)+' of '+v.ids.length+'.',j.faces.q,'<button class="pri" onclick="svStart(TLIB)">Carry on</button><button onclick="svStart(TLIB,'+v.size+')">Start a new round</button>');
 const go={name:()=>card('name','Groups to name','People you may know, still without a name.',D.name,'<a class="btn pri" href="/strangers?tab=name">Start</a>'),
  q:()=>card('q','Same person?','Is it the same person, or someone else? You can also leave it open.',j.faces.q,size([5,10,25,0],[5,10,25,0].includes(v.size)?v.size:5,['people','All of them'])+'<button class="pri" onclick="svStart(TLIB,+this.parentNode.querySelector(\'select\').value)">Start</button>'),
  check:()=>card('check','Faces to check','Faces that may be with the wrong person.',j.faces.check,size([20,50,0],20,['faces','All of them'])+'<button class="pri" onclick="location.href=\'/check\'+(+this.parentNode.querySelector(\'select\').value?\'?n=\'+this.parentNode.querySelector(\'select\').value:\'\')">Start</button>'),
  strangers:()=>card('strangers','Strangers to clean up','People you probably don’t know. Hide them.',D.strangers,'<a class="btn pri" href="/strangers">Start</a>')};
 const has={name:n('name'),q:j.ask,check:j.check,strangers:n('strangers')},k=(D.first?['name','q','check','strangers']:['q','check','name','strangers']).find(x=>has[x]);
 if(k)go[k]();else{document.querySelectorAll('.task.next').forEach(x=>x.classList.remove('next'));el.innerHTML='<div class="tnh"><div><h2>All sorted 🎉</h2><p class="muted">'+(document.querySelector('.task:not(.done)')?'What’s below is only if you feel like it.':'New photos can bring new questions.')+'</p></div></div>'}}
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
function afterAdd(msg){if(VI>=0){VDIRTY=true;VED.add(VL[VI].dataset.view);vboxes(VL[VI].dataset.view);ntoast(msg)}else{refresh(msg)}}
