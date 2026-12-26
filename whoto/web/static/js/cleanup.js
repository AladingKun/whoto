// ---- Clean up (cleanup.py): look for copies, and choose which photos of a set go to Trash
let CLT=0;async function clPoll(){clearTimeout(CLT);const b=document.getElementById('cljob');if(!b)return;let j;try{j=await(await fetch('/api/cleanup/status')).json()}catch(e){CLT=setTimeout(clPoll,1500);return}
 if(j.state!=='running'){await refresh();return}b.querySelector('.sjtext').textContent=j.text;b.querySelector('.prog i').style.width=(j.total?100*j.done/j.total:0)+'%';CLT=setTimeout(clPoll,700)}
async function clFind(b,blur){b.disabled=true;if(await apiq('/api/cleanup/find',blur?{blur:true}:{})){await refresh();jobsSoon()}else b.disabled=false}
const clIds=(s,c)=>[...s.querySelectorAll('.clc.'+c)].map(x=>+x.dataset.id),clN=n=>n.toLocaleString()+' photo'+(n===1?'':'s'),clMB=b=>b>=1e9?(b/1e9).toFixed(1)+' GB':b?Math.max(b/1e6,.1).toFixed(1)+' MB':'0 MB';
// What's marked comes from Whoto (data-auto: an identical file goes) until you say something else. What you said is kept in this
// browser, for this library, until the group is done or you reset it: {photo: 'keep' | 'out' (you) | 'pick' (you pressed Mark all but …)}
let CLM=null;const clKey=()=>'clmine:'+((document.querySelector('.clsave')||{dataset:{}}).dataset.lib||'');
function clMine(){if(!CLM)try{CLM=JSON.parse(localStorage.getItem(clKey())||'{}')}catch(e){CLM={}}return CLM}
function clKeep(){const l=Object.entries(clMine());if(l.length>20000)CLM=Object.fromEntries(l.slice(-20000));try{localStorage.setItem(clKey(),JSON.stringify(CLM))}catch(e){}}
function clForget(ids){const m=clMine();ids.forEach(i=>delete m[i]);clKeep()}
const clSay=(c,keep,how)=>{clMark(c,keep);clMine()[c.dataset.id]=keep?'keep':how||'out'};
// Keep or Trash: one photo of each set always stays
function clTog(b){const c=b.closest('.clc'),s=c.closest('.clset');if(c.classList.contains('keep')&&clIds(s,'keep').length<2){const o=s.querySelectorAll('.clc');if(o.length===2)o.forEach(x=>clSay(x,x!==c));else return ntoast('One of them has to stay. Choose another one to keep first.',4000)}
 else clSay(c,!c.classList.contains('keep'));clKeep();clSum()}
function clMark(c,keep){c.classList.toggle('keep',keep);c.classList.toggle('out',!keep);c.querySelector('.clt').setAttribute('aria-pressed',!keep)}
// the page is there, or was updated: what you said comes first, but never takes the last photo of a group
function clCount(){const m=clMine();document.querySelectorAll('.clset').forEach(s=>{const l=[...s.querySelectorAll('.clc')];l.forEach(c=>{const v=m[c.dataset.id];clMark(c,v?v==='keep':c.dataset.auto!=='out')});
  if(l.length&&!clIds(s,'keep').length)clMark(l.find(c=>c.dataset.pick)||l[0],true)});clSum()}
function clSum(){let n=0;const all=new Map();document.querySelectorAll('.clset').forEach(s=>{const o=[...s.querySelectorAll('.clc.out')],k=o.length,b=s.querySelector('.clgo');n+=k;b.disabled=!k;b.textContent='Move '+clN(k)+' to Trash';o.forEach(x=>all.set(x.dataset.id,+x.dataset.size||0));
 const t=s.querySelector('.clsum');if(t)t.textContent=k?'Keeping '+clIds(s,'keep').length+' · Removing '+k+' · '+clMB(o.reduce((a,x)=>a+ +x.dataset.size,0)):''});const p=document.getElementById('clpage');if(p){p.disabled=!n;p.textContent='Move the '+clN(n)+' marked here to Trash'}
 if(document.querySelector('.cmp'))cmpDraw();const e=document.getElementById('clsel'),r=document.getElementById('clreset');if(e)e.textContent=clMB([...all.values()].reduce((a,x)=>a+x,0));if(r)r.hidden=![...document.querySelectorAll('.clc')].some(c=>clMine()[c.dataset.id])}
function clReset(){clForget([...document.querySelectorAll('.clc')].map(c=>c.dataset.id));clCount()}
async function clSend(b,els){const j=await apiq('/api/cleanup/trash',b);if(!j)return;if(b.sets)clForget(b.sets.flat(2));if(els){dropEls(els);await new Promise(r=>setTimeout(r,MOTION()?220:0))}
 await refresh(null,{top:!!b.top});utoast(j.label);if(j.lost)ntoast(j.lost.toLocaleString()+' left alone: a file can’t be found right now, or it changed.',6000)}
async function clGo(l){const sets=l.map(s=>[clIds(s,'keep'),clIds(s,'out')]).filter(x=>x[1].length);await clSend({sets,top:l.length>1},l.length===1?l:null)}
// every identical file, on all pages: only those can go without looking at each
function clAll(n){const[m,close]=fBox('<div class="ptitle">Move '+(n===1?'1 identical file':n.toLocaleString()+' identical files')+' to Trash?</div><p>Their whole contents are the same as a photo that stays. What you marked yourself counts, and your favourites and albums always stay.</p><p class="muted">Names, captions, dates and places move to the photo that stays. The files stay on your disk until you empty Trash, and Undo brings all of them back.</p>'+
 '<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="pri dyes">Move to Trash</button></div>');m.querySelector('.cno').onclick=close;
 m.querySelector('.dyes').onclick=async()=>{const mine=Object.fromEntries(Object.entries(clMine()).filter(x=>x[1]!=='pick'));close();await clSend({how:'same',expect:n,mine,top:true})};m.querySelector('.cno').focus()}
async function clApart(b){const s=b.closest('.clset'),ids=[...clIds(s,'keep'),...clIds(s,'out')],j=await apiq('/api/cleanup/apart',{ids});if(!j)return;clForget(ids);dropEls([s]);await new Promise(r=>setTimeout(r,MOTION()?220:0));await refresh();utoast(j.label)}
// marks every photo but the recommended ones, except where you said something else; you still press the button that moves them
function clPick(b){const s=b.closest('.clset'),m=clMine();s.querySelectorAll('.clc').forEach(c=>{const v=m[c.dataset.id];if(v==='keep'||v==='out')return;if(c.dataset.pick){clMark(c,true);delete m[c.dataset.id]}else clSay(c,false,'pick')});
 if(!clIds(s,'keep').length){const c=s.querySelector('.clc[data-pick]')||s.querySelector('.clc');clSay(c,true)}clKeep();clSum()}
// Similar photos: one group at a time, all of it. (all: keep every one, whatever is marked)
async function clSim(b,all){const s=b.closest('.clset'),out=all?[]:clIds(s,'out'),ids=[...s.querySelectorAll('.clc')].map(x=>+x.dataset.id),keep=ids.filter(i=>!out.includes(i));
 const j=await apiq('/api/cleanup/similar',{keep,trash:out});if(!j)return;clForget(ids);if(s.matches('.cmp')){await cmpNext();if(document.querySelector('.cmp'))utoast(j.label);return}dropEls([s]);await new Promise(r=>setTimeout(r,MOTION()?220:0));await refresh();utoast(j.label)}
