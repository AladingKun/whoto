// ---- zoom: scroll (or pinch) on a photo to zoom where the pointer is, drag to move around,
// double-click to zoom in there or back out. Zoomed in far enough, the full-size photo is loaded.
function zget(st){return st._z||(st._z={s:1,x:0,y:0,full:false})}
function zclamp(st){const z=zget(st),w=st.offsetWidth,h=st.offsetHeight;  // the photo always covers its own place
 z.x=Math.min(0,Math.max(w*(1-z.s),z.x));z.y=Math.min(0,Math.max(h*(1-z.s),z.y))}
function zapply(st){const z=zget(st);zclamp(st);st.style.transform=z.s>1?`translate(${z.x}px,${z.y}px) scale(${z.s})`:'';
 st.style.setProperty('--vz',z.s);st.classList.toggle('zoomed',z.s>1);
 if(st.id==='vstage')vel('vzoom').textContent=z.s>1?Math.round(z.s*100)+'% · drag to move · 0 or double-click: fit':'';
 if(z.s>1.3&&!z.full)zfull(st);if(st.closest('.cmp'))cmpAlso(st)}
function zto(st,s,cx,cy){const z=zget(st);s=Math.max(1,Math.min(12,s));const r=st.getBoundingClientRect();
 const u=(cx-r.left)/z.s,v=(cy-r.top)/z.s;z.x+=(z.s-s)*u;z.y+=(z.s-s)*v;z.s=s;zapply(st)}
function zstep(st,k){const r=st.parentElement.getBoundingClientRect();zto(st,zget(st).s*k,r.left+r.width/2,r.top+r.height/2)}
function zreset(st,newPhoto){if(!st)return;const z=zget(st);z.s=1;z.x=z.y=0;
 if(newPhoto){z.full=false;const im=st.querySelector('img');im.style.width=im.style.height=''}zapply(st)}
function zfull(st){const z=zget(st),im=st.querySelector('img');if(!im.src||im.src.includes('full=1'))return;z.full=true;
 const want=im.src.split('?')[0]+'?full=1',big=new Image();
 big.onload=()=>{if(im.src.split('?')[0]!==want.split('?')[0]||!im.complete)return;
  if(big.naturalWidth<=im.naturalWidth)return;  // the photo isn't any bigger than what's shown
  im.style.width=im.offsetWidth+'px';im.style.height=im.offsetHeight+'px';im.src=want};big.src=want}
let ZDRAG=0;
document.addEventListener('wheel',e=>{let st=e.target.closest('[data-zoom]');if(!st&&VI>=0&&e.target.closest('#viewer .vwrap'))st=vel('vstage');
 if(!st||!st.querySelector('img').complete)return;e.preventDefault();
 zto(st,zget(st).s*Math.exp(-e.deltaY*(e.deltaMode===1?0.06:0.002)),e.clientX,e.clientY)},{passive:false});
document.addEventListener('dblclick',e=>{const st=e.target.closest('[data-zoom]');if(!st||e.target.closest('.box'))return;
 e.preventDefault();if(zget(st).s>1)zreset(st);else zto(st,3,e.clientX,e.clientY)});
document.addEventListener('pointerdown',e=>{const st=e.target.closest('[data-zoom]');if(!st||e.button!==0||zget(st).s<=1)return;
 const z=zget(st),x0=e.clientX,y0=e.clientY,ox=z.x,oy=z.y;let moved=false;e.preventDefault();
 const mv=ev=>{if(!moved&&Math.hypot(ev.clientX-x0,ev.clientY-y0)<4)return;moved=true;st.classList.add('drag');
  z.x=ox+ev.clientX-x0;z.y=oy+ev.clientY-y0;zapply(st)};
 const up=()=>{removeEventListener('pointermove',mv);removeEventListener('pointerup',up);st.classList.remove('drag');if(moved)ZDRAG=Date.now()};
 addEventListener('pointermove',mv);addEventListener('pointerup',up)});
document.addEventListener('dragstart',e=>{if(e.target.closest&&e.target.closest('[data-zoom]'))e.preventDefault()});
// a drag isn't a click (don't open the face under the pointer, don't close the viewer)
document.addEventListener('click',e=>{if(Date.now()-ZDRAG<300){e.preventDefault();e.stopImmediatePropagation()}},true);
// open the photo's folder (File Explorer) with the photo selected; the button says how it went
async function reveal(id,btn){const t=btn.textContent;btn.disabled=true;let j;
 try{j=await (await fetch('/api/photo/'+id+'/reveal',{method:'POST'})).json()}catch(e){j={error:'Whoto isn\'t running'}}
 btn.textContent=j.error?'✕ '+j.error:'Opened ✓';btn.title=j.error||btn.title;
 setTimeout(()=>{btn.textContent=t;btn.disabled=false},j.error?4000:1500)}
addEventListener('DOMContentLoaded',()=>{const v=new URLSearchParams(location.search).get('view');
 if(v){const n=document.querySelectorAll('[data-view]').length;if(n)vopen(v==='last'?n-1:0)}});
