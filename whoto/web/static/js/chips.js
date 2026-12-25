// ---- the parts of a search (find.py): click one to change it, + Filter to add one. Each is written into the address:
// who=<person>, at=<place>, when=<date>, show=<what the photo shows>, alone=1
const fUrl=()=>{const u=new URL(location.href);['page','view','sort','start'].forEach(k=>u.searchParams.delete(k));u.hash='';return u};
function fPut(u,k,v){u=new URL(u,location.href);if(k==='who'||k==='at'){if(!u.searchParams.getAll(k).includes(v+''))u.searchParams.append(k,v)}else u.searchParams.set(k,v);location.href=u}
// a small menu under an element. items: [text, what to do]
function fMenu(el,items){fmenuClose();const m=document.createElement('div');m.id='fmenu';m.className='fmenu pm';m.setAttribute('role','menu');
 items.forEach(x=>{const d=document.createElement('div');if(!x)d.className='fmsep';else{d.className='fmi';d.textContent=x[0];d.tabIndex=0;d.setAttribute('role','menuitem');d.onclick=()=>{fmenuClose();x[1]()};d.onkeydown=e=>{if(e.key==='Enter')d.click()}}m.appendChild(d)});
 document.body.appendChild(m);const r=el.getBoundingClientRect();m.style.left=Math.max(4,Math.min(r.left,innerWidth-m.offsetWidth-8))+'px';m.style.top=Math.min(r.bottom+6,innerHeight-m.offsetHeight-8)+'px'}
function fBox(html,cls){const m=document.createElement('div');m.className='pmodal';m.innerHTML='<div class="pbox dbox '+(cls||'')+'">'+html+'</div>';document.body.appendChild(m);
 const close=()=>m.remove();m.addEventListener('mousedown',e=>{if(e.target===m)close()});m.addEventListener('keydown',e=>{if(e.key==='Escape'){e.stopPropagation();close()}});return[m,close]}
const FADD={
 person:u=>pickPerson('Who is in the photo?',{allowNew:false}).then(p=>{if(p)fPut(u,'who',p.id)}),
 async place(u){const[m,close]=fBox('<div class="ptitle">Where was it taken?</div><input type="text" autocomplete="off" spellcheck="false" placeholder="A city, region or country"><div class="plist"></div>');
  const inp=m.querySelector('input'),box=m.querySelector('.plist');inp.focus();let l=[];try{l=await(await fetch('/api/search/places')).json()}catch(e){}
  const draw=()=>{const q=inp.value.trim().toLowerCase(),s=l.filter(p=>p[2].some(w=>w.includes(q))).slice(0,60);box.innerHTML=s.length?'':'<p class="muted">'+(l.length?'No place with that name.':'No photos with a location yet.')+'</p>';
   s.forEach((p,i)=>{const b=document.createElement('button');b.className=i||!q?'':'on';b.innerHTML='<b class="notr">'+esc(p[0])+'</b><span class="muted">'+p[1].toLocaleString()+'</span>';b.onclick=()=>{close();fPut(u,'at',p[0])};box.appendChild(b)})};
  inp.oninput=draw;inp.onkeydown=e=>{if(e.key==='Enter'){const b=box.querySelector('button');if(b&&inp.value.trim())b.click()}};draw()},
 date(u,v){const ys=JSON.parse(document.querySelector('.addf').dataset.years),mn=n=>new Date(2020,n-1,15).toLocaleDateString(document.documentElement.lang||'en',{month:'long'});
  const[m,close]=fBox('<div class="ptitle">When was it taken?</div><div class="two"><label><span>Year</span><select class="wy"><option value="">Any year</option>'+ys.map(y=>'<option class="notr">'+y+'</option>').join('')+'</select></label>'+
   '<label><span>Month or season</span><select class="wm"><option value="">All year</option><option value="spring">Spring</option><option value="summer">Summer</option><option value="autumn">Autumn</option><option value="winter">Winter</option>'+
   Array.from({length:12},(_,i)=>'<option class="notr" value="'+(i+1)+'">'+esc(mn(i+1))+'</option>').join('')+'</select></label><label><span>Or from this day</span><input type="date" class="wa"></label><label><span>to this day</span><input type="date" class="wb"></label></div>'+
   '<div class="bar" style="margin:16px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="pri wyes">Search</button></div>','wbox');
  const g=c=>m.querySelector(c),y=g('.wy'),mo=g('.wm'),a=g('.wa'),b=g('.wb'),yes=g('.wyes');
  let x;if((x=/^(\d{4})(?:-(\d\d))?$/.exec(v||''))){y.value=x[1];mo.value=x[2]?+x[2]:''}else if((x=/^(spring|summer|autumn|winter)(?:-(\d{4}))?$/.exec(v||''))){mo.value=x[1];y.value=x[2]||''}
  else if((x=/^m(\d+)$/.exec(v||'')))mo.value=x[1];else if((x=/^(\d{4}-\d\d-\d\d)$/.exec(v||'')))a.value=b.value=x[1];
  const val=()=>{if(a.value||b.value){const p=a.value,q=b.value;return p&&q?(p===q?p:p<q?p+'..'+q:q+'..'+p):p?p+'..':'..'+q}
    const s=mo.value;return !s?y.value:/^\d/.test(s)?(y.value?y.value+'-'+s.padStart(2,'0'):'m'+s):y.value?s+'-'+y.value:s},upd=()=>{yes.disabled=!val()};
  y.onchange=mo.onchange=()=>{a.value=b.value='';upd()};a.onchange=b.onchange=()=>{y.value=mo.value='';upd()};upd();
  g('.cno').onclick=close;yes.onclick=()=>{const v=val();close();fPut(u,'when',v)};y.focus()},
 text(u,v){askBox('<div class="ptitle">What does the photo show?</div><p>For example “beach at sunset” or “birthday cake”.</p>','Search',{hint:'What the photo shows',go:async t=>{fPut(u,'show',t);return true}});
  const i=document.querySelector('.pmodal input');document.querySelector('.pmodal .dyes').classList.add('okb');if(i&&v){i.value=v;i.dispatchEvent(new Event('input'));i.select()}}};
document.addEventListener('click',e=>{const c=e.target.closest('.found .cb');if(!c)return;e.preventDefault();e.stopPropagation();const p=c.closest('.chip'),k=p.dataset.kind,u=p.dataset.minus;
 fMenu(p,[...(k!=='alone'?[[{person:'Someone else…',place:'Another place…',date:'Another date…',text:'Something else…'}[k],()=>FADD[k](u,p.dataset.v)]]:[]),...(k==='person'?[['Open this person',()=>{location.href='/p/'+p.dataset.v}]]:[]),
  ['Search without this',()=>{location.href=u}]])});
document.addEventListener('click',e=>{const b=e.target.closest('.addf');if(!b)return;e.stopPropagation();const u=fUrl();
 fMenu(b,[['Person',()=>FADD.person(u)],['Place',()=>FADD.place(u)],['Date',()=>FADD.date(u)],['What’s in the photo',()=>FADD.text(u)],...(b.dataset.alone?[0,['No one else in the photo',()=>fPut(u,'alone',1)]]:[])])});
