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
 api('/api/suggest/batch',{target:target,yes:yes,no:no},null,yes.length&&flyInto(all.filter(e=>e.classList.contains('sel')).map(e=>e.querySelector('img')),document.querySelector('.gtarget img')))}
document.addEventListener('keydown',e=>{if(!((e.ctrlKey||e.metaKey)&&!e.shiftKey&&e.key.toLowerCase()==='z')||e.target.tagName==='INPUT')return;
 if(VI>=0){e.preventDefault();undoQ()}else if(document.getElementById('undo')){e.preventDefault();undo()}});
addEventListener('DOMContentLoaded',()=>{let m=null;try{m=sessionStorage.getItem('toast');sessionStorage.removeItem('toast')}catch(e){}
 if(m){toast(m);setTimeout(()=>{document.getElementById('toast').style.display='none'},3000)}});
function ask(q,def){const v=prompt(q,def||'');return v&&v.trim()?v.trim():null}
