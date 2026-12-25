// ---- small menus and windows, and the address of the photos shown
const fUrl=()=>{const u=new URL(location.href);['page','view','sort','start'].forEach(k=>u.searchParams.delete(k));u.hash='';return u};
// a small menu under an element. items: [text, what to do, is it for deleting?]
function fMenu(el,items){fmenuClose();const m=document.createElement('div');m.id='fmenu';m.className='fmenu pm';m.setAttribute('role','menu');
 items.forEach(x=>{const d=document.createElement('div');if(!x)d.className='fmsep';else{d.className='fmi'+(x[2]?' danger':'');d.textContent=x[0];d.tabIndex=0;d.setAttribute('role','menuitem');d.onclick=()=>{fmenuClose();x[1]()};d.onkeydown=e=>{if(e.key==='Enter')d.click()}}m.appendChild(d)});
 document.body.appendChild(m);const r=el.getBoundingClientRect();m.style.left=Math.max(4,Math.min(r.left,innerWidth-m.offsetWidth-8))+'px';m.style.top=Math.min(r.bottom+6,innerHeight-m.offsetHeight-8)+'px'}
function fBox(html,cls){const m=document.createElement('div');m.className='pmodal';m.innerHTML='<div class="pbox dbox '+(cls||'')+'">'+html+'</div>';document.body.appendChild(m);
 const close=()=>m.remove();m.addEventListener('mousedown',e=>{if(e.target===m)close()});m.addEventListener('keydown',e=>{if(e.key==='Escape'){e.stopPropagation();close()}});return[m,close]}
// what the photo shows: added to the filter, or changed
function fText(v){askBox('<div class="ptitle">What does the photo show?</div><p>For example “beach at sunset” or “birthday cake”.</p>','Search',{hint:'What the photo shows',go:async t=>{fpSet(s=>{s.set('show',t);s.delete('sort')});return true}});
 const i=document.querySelector('.pmodal input');document.querySelector('.pmodal .dyes').classList.add('okb');if(i&&v){i.value=v;i.dispatchEvent(new Event('input'));i.select()}}
