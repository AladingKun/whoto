// ---- Clean up (cleanup.py): look for copies, and choose which photos of a set go to Trash
let CLT=0;async function clPoll(){clearTimeout(CLT);const b=document.getElementById('cljob');if(!b)return;let j;try{j=await(await fetch('/api/cleanup/status')).json()}catch(e){CLT=setTimeout(clPoll,1500);return}
 if(j.state!=='running'){await refresh();return}b.querySelector('.sjtext').textContent=j.text;b.querySelector('.prog i').style.width=(j.total?100*j.done/j.total:0)+'%';CLT=setTimeout(clPoll,700)}
async function clFind(b){b.disabled=true;if(await apiq('/api/cleanup/find',{})){await refresh();jobsSoon()}else b.disabled=false}
const clIds=(s,c)=>[...s.querySelectorAll('.clc.'+c)].map(x=>+x.dataset.id),clN=n=>n.toLocaleString()+' photo'+(n===1?'':'s');
// Keep or Trash: one photo of each set always stays
function clTog(b){const c=b.closest('.clc'),s=c.closest('.clset');if(c.classList.contains('keep')&&clIds(s,'keep').length<2){const o=s.querySelectorAll('.clc');if(o.length===2)o.forEach(x=>clMark(x,x!==c));else return ntoast('One of them has to stay. Choose another one to keep first.',4000)}
 else clMark(c,!c.classList.contains('keep'));clCount()}
function clMark(c,keep){c.classList.toggle('keep',keep);c.classList.toggle('out',!keep);c.querySelector('.clt').setAttribute('aria-pressed',!keep)}
function clCount(){let n=0;document.querySelectorAll('.clset').forEach(s=>{const k=clIds(s,'out').length,b=s.querySelector('.clgo');n+=k;b.disabled=!k;b.textContent='Move '+clN(k)+' to Trash';
 const t=s.querySelector('.clsum');if(t){const mb=[...s.querySelectorAll('.clc.out')].reduce((a,x)=>a+ +x.dataset.size,0)/1e6;t.textContent=k?'Keeping '+clIds(s,'keep').length+' · '+Math.max(mb,.1).toFixed(1)+' MB':''}});const p=document.getElementById('clpage');if(p){p.disabled=!n;p.textContent='Move the '+clN(n)+' marked here to Trash'}}
async function clSend(b){const j=await apiq('/api/cleanup/trash',b);if(!j)return;await refresh(null,{top:!!b.top});utoast(j.label);if(j.lost)ntoast(j.lost.toLocaleString()+' left alone: the file to keep can’t be found right now, or it changed.',6000)}
async function clGo(l){const sets=l.map(s=>[clIds(s,'keep'),clIds(s,'out')]).filter(x=>x[1].length);if(l.length===1){dropEls(l);await new Promise(r=>setTimeout(r,MOTION()?220:0))}await clSend({sets,top:l.length>1})}
function clAll(how,n){const[m,close]=fBox('<div class="ptitle">Move all '+clN(n)+' to Trash?</div><p>Of each photo, the best copy stays. What you changed on this page counts.</p><p class="muted">Names, captions, dates and places move to the photo that stays. The files stay on your disk until you empty Trash, and Undo brings all of them back.</p>'+
 '<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="pri dyes">Move to Trash</button></div>');m.querySelector('.cno').onclick=close;
 m.querySelector('.dyes').onclick=async()=>{const sets=[...document.querySelectorAll('.clset')].map(s=>[clIds(s,'keep'),clIds(s,'out')]);close();await clSend({how,expect:n,sets,top:true})};m.querySelector('.cno').focus()}
async function clApart(b){const s=b.closest('.clset'),j=await apiq('/api/cleanup/apart',{ids:[...clIds(s,'keep'),...clIds(s,'out')]});if(!j)return;dropEls([s]);await new Promise(r=>setTimeout(r,MOTION()?220:0));await refresh();utoast(j.label)}
// marks every photo but the recommended ones; you still press the button that moves them
function clPick(b){b.closest('.clset').querySelectorAll('.clc').forEach(c=>clMark(c,!!c.dataset.pick));clCount()}
// Similar photos: one group at a time, all of it. (all: keep every one, whatever is marked)
async function clSim(b,all){const s=b.closest('.clset'),out=all?[]:clIds(s,'out'),keep=[...s.querySelectorAll('.clc')].map(x=>+x.dataset.id).filter(i=>!out.includes(i));
 const j=await apiq('/api/cleanup/similar',{keep,trash:out});if(!j)return;dropEls([s]);await new Promise(r=>setTimeout(r,MOTION()?220:0));await refresh();utoast(j.label)}
