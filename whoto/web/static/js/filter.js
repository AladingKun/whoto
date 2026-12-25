// ---- the filter of Photos, its calendar and map, and a person's page (filters.py): four chips, each opens a small window
// with what there is to choose and how many photos it would leave. It's all in the address: who, faces, alone | at, box, place |
// when, date | kind, caption | show (what the photo shows)
let FP=null;  // the open window: which part, and what it offers
const fpIcon=(o,t,n,do_,dis)=>'<button type="button" data-do="'+do_+'" class="'+(o?'on':'')+'"'+(dis?' disabled':'')+'><span>'+t+'</span>'+(n==null?'':'<span class="muted">'+n.toLocaleString()+'</span>')+'</button>';
const KINDS={photo:'Photos',document:'Documents',receipt:'Receipts and bills',card:'Cards and IDs',screenshot:'Screenshots',board:'Whiteboards, slides, QR codes',meme:'Memes and greeting cards'};
const fpClose=()=>{const p=document.getElementById('fpop');if(p)p.remove();FP=null;document.querySelectorAll('.fchip.open').forEach(x=>x.classList.remove('open'))};
function fpPlace(){const p=document.getElementById('fpop'),c=FP&&document.querySelector('.fchip[data-part="'+FP.part+'"]');if(!p)return;if(!c)return fpClose();c.classList.add('open');const r=c.getBoundingClientRect();
 p.style.left=Math.max(8,Math.min(r.left,innerWidth-p.offsetWidth-8))+'px';p.style.top=r.bottom+7+'px'}
async function fpLoad(){const my=FP;let j;try{j=await(await fetch('/api/photos/facets?'+new URLSearchParams([...new URLSearchParams(location.search),...(FP.of?[['of',FP.of]]:[])]))).json()}catch(e){return}if(FP!==my||!my)return;my.j=j;fpDraw()}
async function fpOpen(part){if(FP&&FP.part===part)return fpClose();fpClose();const p=document.createElement('div');p.id='fpop';p.setAttribute('role','dialog');p.className=part==='people'?'wide':'';document.body.append(p);FP={part,q:'',of:document.querySelector('.fchips').dataset.of};if(part==='places')fetch('/api/search/places').then(r=>r.json()).then(l=>{if(FP&&FP.part===part){FP.alt=Object.fromEntries(l.map(x=>[x[0],x[2]]));if(FP.q)fpDraw()}}).catch(()=>{});
 p.innerHTML='<p class="muted">…</p>';fpPlace();await fpLoad();const i=p.querySelector('input[type=text]');if(i&&!matchMedia('(hover:none)').matches)i.focus()}
// change the address and the photos under the window, which stays open
async function fpSet(f){const u=new URL(location.href),s=u.searchParams;['page','view','start','photo'].forEach(k=>s.delete(k));f(s);u.hash='';history.replaceState(null,'',u);await refresh(null,{top:scrollY>150});fpPlace();fpLoad()}
const fpTog=(k,v,...off)=>fpSet(s=>{const on=s.get(k)===v;off.forEach(x=>s.delete(x));if(on)s.delete(k);else s.set(k,v)});
function fpWhen(){const p=document.getElementById('fpop'),g=c=>p.querySelector(c),y=FP.year||'',m=g('.wm').value,a=g('.wa').value,b=g('.wb').value;
 return FP.range&&(a||b)?(a&&b?(a===b?a:a<b?a+'..'+b:b+'..'+a):a?a+'..':'..'+b):!m?y:/^\d/.test(m)?(y?y+'-'+m.padStart(2,'0'):'m'+m):y?m+'-'+y:m}
function fpDraw(){const p=document.getElementById('fpop'),{part,j}=FP;if(!p||!j)return;const keep=[...p.querySelectorAll('.fpeople,.long,.fyears')].map(x=>x.scrollTop),foc=document.activeElement===p.querySelector('input[type=text]');
 const T={named:'People you named',unnamed:'Only people without a name',any:'Any face',none:'No faces'},s=new URL(location.href).searchParams;let h='';
 if(part==='people'){const q=FP.q.trim().toLowerCase(),l=j.who.filter(w=>!q||w[1].toLowerCase().includes(q));
  h='<input type="text" autocomplete="off" spellcheck="false" placeholder="Find a person" value="'+esc(FP.q)+'"><div class="fpeople">'+l.slice(0,300).map(w=>'<button type="button" data-do="who" data-v="'+w[0]+'" class="'+(j.picked.includes(w[0])?'on':'')+'" title="'+esc(w[1])+'">'+(w[2]?'<img loading="lazy" alt="" src="/face/'+w[2]+'.jpg">':'<span class="nof"></span>')+'<b class="notr">'+esc(w[1])+'</b><i>'+w[3].toLocaleString()+'</i></button>').join('')+'</div>'+(l.length?'':'<p class="muted">'+(j.who.length?'Nobody with that name here.':'No one with a name in these photos.')+'</p>')+
   '<div class="frows" style="margin-top:8px">'+(j.picked.length||FP.of?fpIcon(j.alone,'No one else in the photo',null,'alone'):Object.keys(T).map(k=>fpIcon(j.now.faces===k,T[k],j.faces[k],'faces:'+k)).join(''))+'</div>'}
 if(part==='places'){const q=FP.q.trim().toLowerCase(),A=FP.alt||{},l=j.places.filter(w=>!q||w[0].toLowerCase().includes(q)||(A[w[0]]||[]).some(x=>x.includes(q)));
  h='<input type="text" autocomplete="off" spellcheck="false" placeholder="A city, region or country" value="'+esc(FP.q)+'"><div class="frows long">'+l.slice(0,200).map(w=>'<button type="button" data-do="at" data-v="'+esc(w[0])+'" class="'+(j.at.includes(w[0])?'on':'')+'"><span class="notr">'+esc(w[0])+'</span><span class="muted">'+w[1].toLocaleString()+'</span></button>').join('')+'</div>'+(l.length?'':'<p class="muted">'+(j.places.length?'No place with that name.':'No photos with a location yet.')+'</p>')+
   '<h4>Or</h4><div class="frows">'+fpIcon(j.now.place==='yes','With a location',j.place.yes,'place:yes')+fpIcon(j.now.place==='no','Without a location',j.place.no,'place:no')+'</div>'}
 if(part==='dates'){const v=s.get('when')||'';let x,mo='',a='',b='';FP.year='';FP.range=false;
  if((x=/^(\d{4})(?:-(\d\d))?$/.exec(v))){FP.year=x[1];mo=x[2]?+x[2]:''}else if((x=/^(spring|summer|autumn|winter)(?:-(\d{4}))?$/.exec(v))){mo=x[1];FP.year=x[2]||''}else if((x=/^m(\d+)$/.exec(v)))mo=+x[1];
  else if(v){FP.range=true;x=v.split('..');a=x[0].length===10?x[0]:'';b=x.length>1?(x[1].length===10?x[1]:''):a}
  const mn=n=>new Date(2020,n-1,15).toLocaleDateString(document.documentElement.lang||'en',{month:'long'});
  h='<h4>Year</h4><div class="fyears">'+j.years.map(y=>'<button type="button" data-do="year" data-v="'+y[0]+'" class="notr'+(y[0]===FP.year?' on':'')+'">'+y[0]+'<i>'+y[1].toLocaleString()+'</i></button>').join('')+'</div><h4>Month or season</h4><select class="wm"><option value="">All year</option>'+[['spring','Spring'],['summer','Summer'],['autumn','Autumn'],['winter','Winter']].map(k=>'<option value="'+k[0]+'"'+(mo===k[0]?' selected':'')+'>'+k[1]+'</option>').join('')+
   Array.from({length:12},(_,i)=>'<option class="notr" value="'+(i+1)+'"'+(mo===i+1?' selected':'')+'>'+esc(mn(i+1))+'</option>').join('')+'</select><h4>Or between two days</h4><div class="wbox"><input type="date" class="wa" aria-label="From" value="'+a+'"><input type="date" class="wb" aria-label="To" value="'+b+'"></div>'+
   '<h4>Where the date is from</h4><div class="frows">'+fpIcon(j.now.date==='yes','With its own date',j.date.yes,'date:yes')+fpIcon(j.now.date==='no','Only the file’s date',j.date.no,'date:no')+(j.date.none||j.now.date==='none'?fpIcon(j.now.date==='none','No date',j.date.none,'date:none'):'')+'</div>'}
 if(part==='more'){const K=Object.keys(KINDS).map(k=>[k,j.kind[k]]).filter(k=>k[1]||j.now.kind===k[0]),on=j.looked!=null;
  h='<h4>Kind of picture</h4><div class="frows">'+(on||K.length>1?K.map(k=>fpIcon(j.now.kind===k[0],KINDS[k[0]],k[1],'kind:'+k[0])).join(''):'')+(on?'':fpIcon(false,'Find documents, screenshots …',null,'look'))+'</div>'+
   (on?'<p class="muted fnote">A best guess. Wrong? Right-click the photo and choose “What is it?”.</p>':'<p class="muted fnote">Whoto has to look at your photos once first.</p>')+(on&&j.looked<j.every?'<p class="muted fnote">'+(j.every-j.looked).toLocaleString()+' photos aren’t looked at yet. They count as photos.</p>':'')+
   '<h4>Caption</h4><div class="frows">'+fpIcon(j.now.caption==='yes','With a caption',j.caption.yes,'caption:yes')+fpIcon(j.now.caption==='no','Without a caption',j.caption.no,'caption:no')+'</div><h4>What’s in the photo</h4><div class="frows">'+fpIcon(false,'Search by what the photo shows…',null,'text')+'</div>'}
 p.innerHTML=h;[...p.querySelectorAll('.fpeople,.long,.fyears')].forEach((x,i)=>x.scrollTop=keep[i]||0);const i=p.querySelector('input[type=text]');if(i&&foc){i.focus();i.setSelectionRange(i.value.length,i.value.length)}fpPlace()}
document.addEventListener('click',e=>{const c=e.target.closest('.fchip .fb');if(c&&c.dataset.v){fpClose();fText(c.dataset.v);return}if(c){e.preventDefault();fpOpen(c.closest('.fchip').dataset.part);return}
 const x=e.target.closest('.fchip .x,.pbar .nclr');if(x){e.preventDefault();fpClose();const u=new URL(x.href),o=new URL(location.href).searchParams.get('sort');if(o&&(o==='old'||u.searchParams.get('show')))u.searchParams.set('sort',o);history.replaceState(null,'',u);refresh(null,{top:true});return}
 const p=document.getElementById('fpop');if(!p)return;const b=e.target.closest('#fpop [data-do]');
 if(b){const[k,v]=b.dataset.do.split(':'),w=b.dataset.v;
  if(k==='who')fpSet(s=>{const l=s.getAll('who');s.delete('who');s.delete('faces');(l.includes(w)?l.filter(z=>z!==w):[...l,w]).forEach(z=>s.append('who',z));if(!s.get('who')&&!FP.of)s.delete('alone')});
  else if(k==='faces')fpTog('faces',v,'who','alone');else if(k==='alone')fpTog('alone','1');else if(k==='at')fpTog('at',w,'place','box');else if(k==='place')fpTog('place',v,'at','box');
  else if(k==='year'){FP.year=FP.year===w?'':w;FP.range=false;const n=fpWhen();fpSet(s=>n?s.set('when',n):s.delete('when'))}else if(k==='date')fpTog('date',v);else if(k==='caption'||k==='kind')fpTog(k,v);else if(k==='look')location.href='/search';
  else if(k==='text'){fpClose();fText()}
  return}
 if(document.contains(e.target)&&!e.target.closest('#fpop'))fpClose()});
document.addEventListener('input',e=>{const i=e.target;if(FP&&i.matches('#fpop input[type=text]')){FP.q=i.value;fpDraw()}});
document.addEventListener('change',e=>{const i=e.target;if(!FP||!i.closest('#fpop'))return;if(i.matches('.wm')){FP.range=false}else if(i.matches('.wa,.wb'))FP.range=true;else return;const n=fpWhen();fpSet(s=>n?s.set('when',n):s.delete('when'))});
document.addEventListener('keydown',e=>{if(!FP)return;if(e.key==='Escape'){e.stopImmediatePropagation();const c=document.querySelector('.fchip.open .fb');fpClose();if(c)c.focus()}
 else if(e.key==='Enter'&&e.target.matches('#fpop input[type=text]')&&FP.q.trim()){const b=document.querySelector('#fpop .fpeople button,#fpop .long button');if(b){FP.q='';b.click()}}},true);
addEventListener('scroll',()=>{if(FP)fpPlace()},{passive:true});addEventListener('resize',()=>{if(FP)fpPlace()});
// the line itself: how tall it is (--pb), the month you're in, and on a phone the size inside Layout
let PMT=0;function pMonth(){PMT=0;const m=document.querySelector('.pmonth'),g=document.querySelector('.photos.gal');if(!m)return;const t=g&&galTop(g),h=g&&g.querySelector('.month');
 const on=!!(t&&h&&scrollY>60&&h.getBoundingClientRect().bottom<galHh()+4||t&&gtype(g)==='focus');m.classList.toggle('on',on);if(on){const k=/^\d{4}-\d\d/.exec(t[0].title);m.textContent=rDate(k?k[0]:'')}}
addEventListener('scroll',()=>{if(!PMT)PMT=requestAnimationFrame(pMonth)},{passive:true});
onPage(()=>{const b=document.querySelector('.pbar'),R=document.documentElement;document.body.classList.toggle('haspb',!!b);R.style.setProperty('--pb',b?b.offsetHeight+'px':'0px');if(!b)return;
 if(matchMedia('(max-width:760px)').matches){const z=b.querySelector('.gview>.gsize'),m=b.querySelector('.gmenu');if(z&&m)m.append(z)}pMonth();if(FP)fpPlace()});
// Calendar and Places in the menu are the same views as the ones at the top right: they keep the filter too
onPage(()=>{const l=[...document.querySelectorAll('.pviews a')];document.querySelectorAll('.side a.sub').forEach(a=>{if(!a.dataset.home)a.dataset.home=a.getAttribute('href');const as=new URL(a.dataset.home,location.href).searchParams.get('as'),v=as&&l.find(x=>new URL(x.href).searchParams.get('as')===as);a.setAttribute('href',v?v.getAttribute('href'):a.dataset.home)})});
// say what a photo is, when Whoto got it wrong (kind.py)
async function kindEdit(ids){ids=ids.map(Number);const one=ids.length===1,j=await(await fetch('/api/kind?id='+(one?ids[0]:0))).json(),row=(k,t)=>'<button type="button" data-k="'+k+'" class="'+(one&&j.kind===k?'on':'')+'"><span>'+t+'</span></button>';
 const[m,close]=fBox('<div class="ptitle">'+(one?'What is it?':'What are these '+ids.length.toLocaleString()+' photos?')+'</div>'+(one&&j.kind?'<p class="muted">'+(j.said?'You said so.':'Whoto’s guess is marked.')+'</p>':'')+
  '<div class="frows kinds">'+j.kinds.map(k=>row(...k)).join('')+(one&&!j.said?'':row('','Let Whoto guess'))+'</div><div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button></div>');
 m.querySelector('.cno').onclick=close;m.querySelectorAll('[data-k]').forEach(b=>b.onclick=async()=>{if(one&&j.said&&b.dataset.k===j.kind)return close();const r=await apiq('/api/kind',{ids,kind:b.dataset.k||null});if(!r)return;close();if(!one)psClear();refresh(r.label,{hold:true})});const b=m.querySelector('.on')||m.querySelector('[data-k]');b.focus()}
