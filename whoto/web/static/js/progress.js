// ---- what Whoto is doing now, on every page: a small button at the bottom right (scans with the faces found so far, updating
// groups, the search model, places, copies, exports, NVIDIA's files). Click it for the page it belongs to
let JT=0,JWAS={};
function jobsSoon(){clearTimeout(JT);JT=setTimeout(jobsPoll,250)}
async function jobsPoll(){clearTimeout(JT);let j=null;try{j=await (await fetch('/api/jobs')).json()}catch(e){}
 if(j){const on=j.jobs,own=document.querySelector('#scanjob:not([style*="none"]),.rgtext,#pljob,#cpjob'),p=on.find(x=>!(own&&(x.k==='scan'||x.k==='places'||x.k==='copies')));
  if(p)jobShow(p,on.length);else{const was=Object.keys(JWAS).find(k=>!on.some(x=>x.k===k));
   if(was&&!own&&j.ended[was])jobDone(was,j.ended[was]);else if(!document.querySelector('#jobpill.fin'))jobHide()}
  JWAS=Object.fromEntries(on.map(x=>[x.k,1]));try{sessionStorage.setItem('jobs',JSON.stringify(JWAS))}catch(e){}}
 JT=setTimeout(jobsPoll,document.hidden?15000:j&&j.jobs.length?1200:12000)}
function jobPill(){let e=document.getElementById('jobpill');if(!e){e=document.createElement('a');e.id='jobpill';e.innerHTML='<svg viewBox="0 0 36 36" aria-hidden="true"><circle cx="18" cy="18" r="15"/><circle class="v" cx="18" cy="18" r="15" pathLength="100"/></svg>'+
  '<span class="jt" role="status"></span><button class="x" title="Close" hidden>×</button>';document.body.appendChild(e);
  e.querySelector('.x').onclick=ev=>{ev.preventDefault();ev.stopPropagation();jobHide()}}return e}
function jobShow(p,n){const e=jobPill();e.className=p.total?'on':'on busy';e.href=p.href;e.querySelector('.x').hidden=true;
 e.querySelector('.v').style.strokeDasharray=(p.total?Math.max(3,100*p.done/p.total):25)+' 100';
 e.title=n>1?'+'+(n-1)+' more running':'';const t=e.querySelector('.jt'),s=txt(p.text);if(t.textContent!==s)t.textContent=s}
function jobDone(k,d){const e=jobPill();e.className='on fin'+(d.state==='error'?' bad':'');e.href=d.href;e.querySelector('.x').hidden=false;
 e.querySelector('.v').style.strokeDasharray='100 100';e.querySelector('.jt').textContent=txt(d.text);clearTimeout(e._t);e._t=setTimeout(jobHide,d.state==='error'?60000:15000);
 if((k==='scan'||k==='places')&&/^\/($|photos$|todo$|calendar$)/.test(location.pathname)&&scrollY<200&&!sel.size&&!PSEL.size&&VI<0&&!document.querySelector('.pmodal,input.rn'))refresh()}
function jobHide(){const e=document.getElementById('jobpill');if(e)e.className=''}
addEventListener('DOMContentLoaded',()=>{try{JWAS=JSON.parse(sessionStorage.getItem('jobs')||'{}')}catch(e){}jobsPoll()});
document.addEventListener('visibilitychange',()=>{if(!document.hidden)jobsSoon()});
