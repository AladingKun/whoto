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
  box.innerHTML=items.map((p,i)=>p.search?`<div class="aci ext" data-i="${i}"><span class="acx">${SVG_FIND}</span><span class="acn"><span>Search photos for</span> <b class="notr">${esc(p.q)}</b></span></div>`:p.url?`<div class="aci ext" data-i="${i}"><span class="acx">${p.kind==='place'?SVG_PIN:p.kind==='album'?SVG_ALB:SVG_CAL}</span>`+
   `<span class="acn${p.kind==='album'?' notr':''}">${esc(p.label)}</span><span class="acc">${p.n.toLocaleString()} photo${p.n>1?'s':''}</span></div>`:p.new?`<div class="aci new" data-i="${i}"><span class="acn">＋ New person “${esc(p.name)}”</span></div>`:
   `<div class="aci" data-i="${i}"><img src="/face/${p.cover}.jpg" alt=""><span class="acn">${acMark(p.name,q)}</span>`+
   `<span class="acc">${p.n.toLocaleString()} photo${p.n>1?'s':''}</span></div>`).join('')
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
function titleAttach(inp){if(inp._on)return;inp._on=1;const pid=+inp.dataset.pid;let busy=false,orig=inp.value;
 const save=async v=>{v=v.trim();orig=inp.defaultValue;if(busy||v===orig)return;busy=true;  // defaultValue: the name the page came with
  const ex=v&&(await people()).find(p=>p.id!==pid&&p.name.toLowerCase()===v.toLowerCase());
  if(ex&&!confirm(`“${ex.name}” is already a person (${ex.n.toLocaleString()} photos). Merge this group into ${ex.name}?`)){inp.value=orig;busy=false;inp.blur();return}
  await api('/api/person/'+pid+'/rename',{name:ex?ex.name:v},null,ex&&fuse(document.getElementById('pcover'),'/face/'+ex.cover+'.jpg'));busy=false};
 acAttach(inp,{allowNew:true,exclude:pid,onPick:p=>{inp.value=p.name;save(p.name)},onCancel:()=>{inp.value=orig;inp.blur()}});
 inp.addEventListener('blur',()=>setTimeout(()=>{if(!busy&&document.activeElement!==inp)save(inp.value)},200))}
onPage(()=>{const f=document.getElementById('find');
 if(f&&!f._on&&(f._on=1))acAttach(f,{allowNew:false,extra:findMore,onPick:p=>{location.href=p.url||'/p/'+p.id},onCancel:()=>{f.value='';f.blur()}});
 const nm=document.getElementById('nm');if(nm)titleAttach(nm)});
document.addEventListener('keydown',e=>{if(e.key==='/'&&!/INPUT|TEXTAREA/.test(e.target.tagName)&&VI<0){const f=document.getElementById('find');if(f){e.preventDefault();f.focus()}}});
