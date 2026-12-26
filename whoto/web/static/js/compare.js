// ---- Clean up, side by side: one group of similar photos (cleanup_compare in cleanup.py). On the left the reference: the recommended
// one, or the one you chose (CMPL). On the right the one you picked in the row below (CMPR). What's marked is the same as on the page with all groups (cleanup.js)
let CMPL=null,CMPR=null,CMPON=true,CMPBUSY=false;try{CMPON=localStorage.getItem('cmpsync')!=='0'}catch(e){}
const cmpEl=()=>document.querySelector('.cmp'),cmpCells=()=>[...document.querySelectorAll('.cmp .clc')],cmpLeft=()=>cmpCells().find(c=>c.dataset.id===CMPL)||document.querySelector('.cmp .clc[data-best]')||cmpCells()[0],
 cmpStages=()=>[...document.querySelectorAll('#cmp2 .stage')],cmpKey=show=>'clat:'+((document.querySelector('.clsave')||{dataset:{}}).dataset.lib||'')+':'+show;
function cmpDraw(){const s=cmpEl();if(!s)return;const L=cmpLeft(),l=cmpCells().filter(c=>c!==L);if(!l.some(c=>c.dataset.id===CMPR))CMPR=l[0].dataset.id;const R=l.find(c=>c.dataset.id===CMPR),box=document.getElementById('cmp2');
 [L,R].forEach((c,n)=>{let p=box.children[n];if(!p){p=document.createElement('div');p.className='cmpp';p.innerHTML='<div class="zwrap cmpz"><div class="stage" data-zoom><img alt="" draggable="false"></div></div><div class="cmpb"><button type="button" class="favb"></button><button type="button" class="clt"></button><b class="cmpr">Reference</b><button type="button" class="cmps" title="Compare the others with this one (R)" onclick="cmpRef()">Set as reference</button><div class="cmpi"></div></div>';box.append(p)}
  const im=p.querySelector('img');if(p.dataset.id!==c.dataset.id){p.dataset.id=c.dataset.id;const st=p.querySelector('.stage'),o=n&&CMPON?box.children[0].querySelector('.stage'):null;zreset(st,true);im.src='/img/'+c.dataset.id+'.jpg';if(o)im.onload=()=>{im.onload=null;if(zget(o).s>1)cmpAlso(o)}}
  p.classList.toggle('out',c.classList.contains('out'));const t=p.querySelector('.clt');t.innerHTML=c.querySelector('.clt').innerHTML;t.setAttribute('aria-pressed',c.classList.contains('out'));t.onclick=()=>clTog(c.querySelector('.clt'));
  p.querySelector('.cmpr').hidden=!!n;p.querySelector('.cmps').hidden=!n;const f=p.querySelector('.favb');f.textContent='★';favBtn(f,c.dataset.star==='1');f.title=c.dataset.star==='1'?'Remove from Favourites':'Add to Favourites';f.onclick=()=>cmpFav(c);
  p.querySelector('.cmpi').innerHTML=[...c.querySelectorAll('.clbest,.clblur,.clprot,.clw')].map(x=>x.outerHTML).join('')});
 cmpCells().forEach(c=>{c.classList.toggle('cur',c===L||c===R);c.classList.toggle('left',c===L)});const k=l[l.indexOf(R)+1];if(k)new Image().src='/img/'+k.dataset.id+'.jpg'}
async function cmpFav(c){const j=await apiq('/api/photos/favorite',{ids:[+c.dataset.id],favorite:c.dataset.star!=='1'});if(!j)return;await refresh();utoast(j.label)}
// zoom and place, the same on the other photo (which may have another size)
function cmpAlso(st){if(!CMPON||CMPBUSY)return;const z=zget(st);cmpStages().forEach(o=>{if(o===st||!o.offsetWidth)return;const y=zget(o);y.s=z.s;y.x=z.x*o.offsetWidth/st.offsetWidth;y.y=z.y*o.offsetHeight/st.offsetHeight;CMPBUSY=true;try{zapply(o)}finally{CMPBUSY=false}})}
function cmpSync(on){CMPON=on;try{localStorage.setItem('cmpsync',on?'1':'0')}catch(e){}if(on)cmpAlso(cmpStages()[0])}
const cmpFit=()=>cmpStages().forEach(s=>zreset(s));
// one pixel of the photo on one of the screen, in the middle
function cmpFull(){const c=cmpLeft();cmpStages().slice(0,CMPON?1:2).forEach((s,n)=>{const w=n?document.querySelector('.cmp .clc[data-id="'+CMPR+'"]'):c,k=+w.dataset.side/((devicePixelRatio||1)*Math.max(s.offsetWidth,s.offsetHeight));if(k>1)zstep(s,k/zget(s).s)})}
function cmpPick(d){const l=cmpCells().filter(c=>c!==cmpLeft()),i=l.findIndex(c=>c.dataset.id===CMPR);CMPR=l[(i+d+l.length)%l.length].dataset.id;cmpDraw();document.querySelector('.cmp .clc[data-id="'+CMPR+'"]').scrollIntoView({block:'nearest',inline:'nearest'})}
// the right one becomes the reference, and stays where you zoomed to. swap: the old one goes to the right; if not, the next photo does
function cmpRef(swap){const L=cmpLeft(),l=cmpCells().filter(c=>c!==L),i=l.findIndex(c=>c.dataset.id===CMPR),box=document.getElementById('cmp2');const next=swap||l.length<2?L:l[(i+1)%l.length];
 CMPL=CMPR;CMPR=next.dataset.id;box.append(box.children[0]);cmpDraw()}
const cmpSwap=()=>cmpRef(true);
// on to the next group. After the last one: back to all of them
async function cmpNext(){const s=cmpEl(),n=s.dataset.next;CMPL=CMPR=null;if(!n){try{localStorage.removeItem(cmpKey(s.dataset.show));sessionStorage.setItem('toast','That was the last group')}catch(e){}location.href=s.dataset.back;return}
 history.replaceState(null,'',n);await refresh(null,{top:true})}
const cmpSkip=()=>cmpNext();
// carry on with the group you were at
function cmpResume(a,show){let g=null;try{g=localStorage.getItem(cmpKey(show))}catch(e){}if(g&&/^\d+$/.test(g)){location.href=a.href+(a.href.includes('?')?'&':'?')+'g='+g;return false}return true}
onPage(()=>{const s=cmpEl();if(!s)return;document.getElementById('cmpsync').checked=CMPON;try{localStorage.setItem(cmpKey(s.dataset.show),s.dataset.at)}catch(e){}cmpDraw()});
document.addEventListener('click',e=>{const a=e.target.closest('.cmp .clr a[data-view]');if(!a||e.button||e.ctrlKey||e.metaKey)return;e.preventDefault();e.stopImmediatePropagation();const c=a.closest('.clc');if(c!==cmpLeft()){CMPR=c.dataset.id;cmpDraw()}},true);
document.addEventListener('keydown',e=>{if(!cmpEl()||VI>=0||e.ctrlKey||e.metaKey||e.altKey||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)&&e.target.type!=='checkbox'||document.querySelector('.pmodal,#fmenu'))return;
 const k=e.key.toLowerCase(),R=()=>document.querySelector('.cmp .clc[data-id="'+CMPR+'"]');
 if(k==='arrowright'||k==='arrowleft'){e.preventDefault();cmpPick(k==='arrowright'?1:-1)}else if(k==='k'||k==='t'){const c=R();if(c.classList.contains('keep')!==(k==='k'))clTog(c.querySelector('.clt'))}
 else if(k==='s')cmpSkip();else if(k==='r')cmpRef();else if(k==='x')cmpSwap();else if(k==='0')cmpFit();else if(k==='1')cmpFull();else if(k==='f'){e.preventDefault();e.stopImmediatePropagation();cmpFav(R())}},true);
