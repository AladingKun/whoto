// ---- how the photos are shown (gallery.py): the view, their size, masonry, focus. The choice is kept in cookies
const gcook=(k,v)=>{document.cookie=k+'='+v+';path=/;max-age=31536000;samesite=lax'};
const GTYPE='squares whole masonry timeline contact focus'.split(' '),gtype=g=>GTYPE.find(v=>g.classList.contains('v-'+v));
const galHh=()=>parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--hh'))||0;
// the first photo you can see (they are in order down the page)
function galTop(g){const l=g.querySelectorAll(':scope>[data-view]');let lo=0,hi=l.length-1;if(hi<0)return null;const top=galHh()+1;
 while(lo<hi){const m=(lo+hi)>>1;if(l[m].getBoundingClientRect().bottom>top)hi=m;else lo=m+1}return[l[lo],lo]}
// masonry: how many small rows each photo takes, from its shape
function galFix(g){if(!g||!g.classList.contains('v-masonry'))return;const w=parseFloat(getComputedStyle(g).gridTemplateColumns)||200;
 for(const a of g.querySelectorAll(':scope>[data-view]')){const n='span '+Math.max(2,Math.round((w/(+a.style.getPropertyValue('--r')||1.5)+4)/4));if(a.style.gridRowEnd!==n)a.style.gridRowEnd=n}}
// a batch that goes on where the photos before it stopped: the row fills up, and the day isn't named twice
function galJoin(before,after){const b=before.filter(x=>x.nodeType===1),a=after.filter(x=>x.nodeType===1);if(!b.length||!a.length)return;
 const day=[...b].reverse().find(x=>x.classList.contains('day'));let f=a[0];
 if(day&&f.classList.contains('day')&&f.dataset.day===day.dataset.day){f.remove();const i=after.indexOf(f);if(i>=0)after.splice(i,1);f=a[1]}
 const l=b[b.length-1];if(f&&f.dataset.view&&l.classList.contains('fill')){l.remove();const i=before.indexOf(l);if(i>=0)before.splice(i,1)}}
function gvSet(b){const k=b.dataset.gv,bar=b.closest('.gview'),g=document.querySelector('.photos.gal'),pg=document.querySelector('.pager[data-page]');b.closest('details').open=false;
 if(!g||gtype(g)===k)return;const per=JSON.parse(bar.dataset.per)[k]||200,u=new URL(location.href),was=pg?+pg.dataset.per:0,t=galTop(g);
 // the batches have another size now: the one with the photo you're at
 const i=t&&was&&scrollY>60?(INF?INF.first()-1:+pg.dataset.page-1)*was+t[1]:0,p=was?Math.floor(i/per)+1:1;
 gcook('gv',k);if(p>1)u.searchParams.set('page',p);else u.searchParams.delete('page');u.hash='';history.replaceState(null,'',u);refresh()}
// which picture is sharp enough (as gallery.picture)
function galSharp(g,size){const v=gtype(g),d=Math.min(3,Math.max(1,devicePixelRatio||1));if(v==='focus')return;
 for(const a of g.querySelectorAll(':scope>[data-view]')){const r=+a.style.getPropertyValue('--r')||1,n=size*d*(v==='squares'||v==='contact'?1.15:v==='masonry'?Math.max(1/r,1):Math.max(r,1)),
   img=a.querySelector('img'),have=/s=s/.test(img.src)?160:/s=l/.test(img.src)?1100:480,want=n<=160?160:n>480?1100:480;
  if(want>have)img.src='/thumb/'+a.dataset.view+'.jpg'+(want===1100?'?s=l':'')}}
function galSize(v){const g=document.querySelector('.photos.gal');if(!g)return;const t=galTop(g),y=t&&t[0].getBoundingClientRect().top;g.style.setProperty('--gs',v+'px');galFix(g);
 if(t&&scrollY>60)scrollTo({top:scrollY+t[0].getBoundingClientRect().top-y,behavior:'instant'})}
let GFRAME=0;
document.addEventListener('input',e=>{const i=e.target;if(!i.closest||!i.closest('.gsize'))return;cancelAnimationFrame(GFRAME);GFRAME=requestAnimationFrame(()=>galSize(i.value))});
document.addEventListener('change',e=>{const i=e.target;if(!i.closest||!i.closest('.gsize'))return;gcook('gs_'+i.dataset.gs,i.value);cancelAnimationFrame(GFRAME);galSize(i.value);
 const g=document.querySelector('.photos.gal');if(g)galSharp(g,+i.value);if(INF)INF.check()});
onPage(()=>{const g=document.querySelector('.photos.gal');if(!g)return;gcook('dpr',Math.round((devicePixelRatio||1)*100)/100);galFix(g);
 const i=document.querySelector('.gsize input');if(i&&!g.style.getPropertyValue('--gs'))i.value=parseFloat(getComputedStyle(g).getPropertyValue('--gs'))||i.value});
let GRES=0;addEventListener('resize',()=>{cancelAnimationFrame(GRES);GRES=requestAnimationFrame(()=>galFix(document.querySelector('.photos.gal')))});
// + and -: larger, smaller. Focus: arrows go to the next or previous photo
document.addEventListener('keydown',e=>{if((typeof VI!=='undefined'&&VI>=0)||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey||document.querySelector('.pmodal,#fmenu'))return;
 const g=document.querySelector('.photos.gal');if(!g)return;const i=document.querySelector('.gsize input');
 if(i&&(e.key==='+'||e.key==='='||e.key==='-')){i.value=Math.round(+i.value*(e.key==='-'?1/1.2:1.2));i.dispatchEvent(new Event('change',{bubbles:true}));return}
 if((e.key==='p'||e.key==='P')&&!PSEL.size){vplayHere();return}
 if(gtype(g)==='focus'){const d={ArrowDown:1,ArrowRight:1,PageDown:1,ArrowUp:-1,ArrowLeft:-1,PageUp:-1}[e.key];if(!d||(KEYS.cal&&/Left|Right/.test(e.key)))return;
  const l=[...g.querySelectorAll(':scope>[data-view]')],top=galHh(),r=l.map(a=>a.getBoundingClientRect().top);let k=d>0?r.findIndex(y=>y>top+30):r.findLastIndex(y=>y<top-30);
  if(k<0)return;e.preventDefault();l[k].scrollIntoView({block:'start',behavior:MOTION()?'smooth':'instant'})}});
// slideshow, from the photo you're at
function vplayHere(){const g=document.querySelector('.photos.gal'),t=g&&galTop(g);if(!t)return;vopen([...document.querySelectorAll('[data-view]')].indexOf(t[0]));vplay(true)}
document.addEventListener('click',e=>{for(const d of document.querySelectorAll('.gview details[open]'))if(!d.contains(e.target))d.open=false});
