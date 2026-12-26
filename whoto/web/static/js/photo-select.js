// ---- select photos: the circle on a photo, or right-click › Select. Then a click selects more (shift-click: a range), and a bar
// at the bottom says what to do with them. The selection stays while you look at other pages and come back
// (while choosing photos for an album it's one selection for all pages, so you can look for more and keep what you have)
const PSEL=new Set(),PSKEY=()=>{if(albAdding())return 'pseladd'+ADDTO.id;const u=new URL(location.href);['page','view','start'].forEach(k=>u.searchParams.delete(k));return 'psel'+u.pathname+u.search};
let PLAST=null;
const PBLUR=()=>new URL(location.href).searchParams.has('blur');  // the possibly blurry photos of Clean up
async function psFine(ids){const j=await apiq('/api/cleanup/fine',{ids:ids.map(Number)});if(!j)return;psClear();await refresh();utoast(j.label)}
const PKIND=()=>!TRP()&&new URL(location.href).searchParams.has('kind');  // looking at the screenshots, receipts … of Clean up: a wrong one can be corrected
const PCELL='.photos>a[data-view]',pcells=()=>[...document.querySelectorAll(PCELL)],pfree=()=>pcells().filter(a=>!albHas(a.dataset.view));
function psMark(){albMark();if(!PSEL.size&&!document.querySelector('.psd'))return;pcells().forEach(a=>{const on=PSEL.has(a.dataset.view);if(on)ptick(a);a.classList.toggle('psd',on)})}
function ptick(a){if(!a.querySelector(':scope>.tick')){const t=document.createElement('i');t.className='tick';t.title='Select';a.appendChild(t)}}
function psShow(){document.body.classList.toggle('psel',PSEL.size>0);psMark();try{if(PSEL.size)sessionStorage.setItem(PSKEY(),JSON.stringify([...PSEL].slice(0,20000)));else sessionStorage.removeItem(PSKEY())}catch(e){}
 let b=document.getElementById('psbar');if(!b){if(!PSEL.size)return;b=document.createElement('div');b.id='psbar';b.setAttribute('role','toolbar');
  b.innerHTML='<b class="psn"></b><button class="psf"><span aria-hidden="true">☆</span> <span>Favourite</span></button><button class="psl">Add to album…</button><button class="pso">Remove from album</button><button class="psc">Copy to a folder…</button><button class="pse">Edit…</button><button class="psk">What are they?…</button><button class="psb">They’re fine</button><button class="psr">Show in folder</button><button class="pst"></button><button class="psd2 danger">Delete from disk…</button><button class="psa">Select all shown</button><button class="x" title="Clear (Esc)">×</button>';document.body.appendChild(b);
  b.querySelector('.psf').onclick=e=>{e.stopPropagation();favMany(e.currentTarget,[...PSEL])};b.querySelector('.psl').onclick=()=>albPick([...PSEL]);b.querySelector('.pso').onclick=()=>albOut([...PSEL]);b.querySelector('.psc').onclick=()=>psCopy([...PSEL]);b.querySelector('.pse').onclick=()=>metaEdit([...PSEL]);b.querySelector('.psk').onclick=()=>kindEdit([...PSEL]);b.querySelector('.psb').onclick=()=>psFine([...PSEL]);b.querySelector('.psr').onclick=()=>apiq('/api/photo/'+[...PSEL][0]+'/reveal',{});
  const t=b.querySelector('.pst'),d2=b.querySelector('.psd2');t.textContent=TRP()?'Restore':'Move to Trash';t.classList.toggle('danger',!TRP());t.onclick=()=>TRP()?trBack([...PSEL]):trAdd([...PSEL]);d2.hidden=!TRP();d2.onclick=()=>trDelete([...PSEL]);if(TRP())b.querySelector('.pse').hidden=b.querySelector('.psf').hidden=b.querySelector('.psl').hidden=true;
  b.querySelector('.psa').onclick=()=>{pfree().forEach(a=>PSEL.add(a.dataset.view));psShow()};b.querySelector('.x').onclick=psClear}
 b.classList.toggle('on',PSEL.size>0);if(PSEL.size)b.querySelector('.psn').textContent=PSEL.size.toLocaleString()+' selected';b.querySelector('.psr').hidden=PSEL.size!==1;
 b.querySelector('.psk').hidden=!PKIND();b.querySelector('.psb').hidden=!PBLUR();b.querySelector('.pso').hidden=!ALBM();albAddBar()}
function psClear(){PSEL.clear();PLAST=null;psShow()}
function psTog(a,shift){if(albHas(a.dataset.view))return toast('It’s already there');const all=pfree(),on=!PSEL.has(a.dataset.view),set=(x,v)=>v?PSEL.add(x.dataset.view):PSEL.delete(x.dataset.view);
 if(shift&&PLAST&&PLAST.isConnected){let i=all.indexOf(PLAST),k=all.indexOf(a);if(i>k)[i,k]=[k,i];for(;i<=k;i++)set(all[i],true);document.getSelection().removeAllRanges()}else set(a,on);PLAST=a;psShow()}
function psCopy(ids){exportDlg(null,ids.length===1?'1 photo':ids.length.toLocaleString()+' photos',ids.map(Number))}
document.addEventListener('pointerover',e=>{const a=e.target.closest(PCELL);if(a&&e.pointerType!=='touch')ptick(a)});
document.addEventListener('click',e=>{const a=e.target.closest(PCELL);if(!a||e.button||!(e.target.closest('.tick')||PSEL.size||albAdding())||e.ctrlKey||e.metaKey)return;
 e.preventDefault();e.stopImmediatePropagation();psTog(a,e.shiftKey)},true);  // before the viewer's own click
document.addEventListener('keydown',e=>{if(!PSEL.size||VI>=0||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||document.querySelector('.pmodal'))return;
 if(e.key==='Escape'&&!document.getElementById('fmenu'))psClear();else if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='a'){e.preventDefault();pfree().forEach(a=>PSEL.add(a.dataset.view));psShow()}});
addEventListener('DOMContentLoaded',()=>{if(!document.querySelector('.photos'))return;let l=[];try{l=JSON.parse(sessionStorage.getItem(PSKEY())||'[]')}catch(e){}if(l.length){l.forEach(x=>PSEL.add(x));psShow()}});
// right-click a photo
document.addEventListener('contextmenu',e=>{const a=e.target.closest(PCELL);if(!a)return;e.preventDefault();fmenuClose();
 const id=a.dataset.view,many=PSEL.size>1&&PSEL.has(id),day=((a.title||'').match(/^\d{4}-\d\d-\d\d/)||[])[0];
 const fav=!!a.querySelector('.pstar.on'),here={clientX:e.clientX,clientY:e.clientY},at={getBoundingClientRect:()=>({left:here.clientX,bottom:here.clientY,top:here.clientY})};
 const it=many?[...(TRP()?[]:[['Favourite…',()=>favMany(at,[...PSEL])],['Add to album…',()=>albPick([...PSEL])],...(ALBM()?[['Remove from album',()=>albOut([...PSEL])]]:[])]),['Copy '+PSEL.size.toLocaleString()+' photos to a folder…',()=>psCopy([...PSEL])],['Edit date, place or caption…',()=>metaEdit([...PSEL])],...(PKIND()?[['What are they?…',()=>kindEdit([...PSEL])]]:[]),...(TRP()?[['Restore',()=>trBack([...PSEL])],['Delete from disk…',()=>trDelete([...PSEL]),1]]:[['Move '+PSEL.size.toLocaleString()+' photos to Trash',()=>trAdd([...PSEL]),1]]),['Clear the selection',psClear]]:
  [['Open',()=>vopen([...document.querySelectorAll('[data-view]')].indexOf(a))],[PSEL.has(id)?'Unselect':'Select',()=>psTog(a)],...(a.matches(SCELL)?[[fav?'Remove from Favourites':'Add to Favourites',()=>favSet([id],!fav)],['Add to album…',()=>albPick([id])]]:[]),...(ALBM()?[['Remove from album',()=>albOut([id])]]:[]),...(ALBP()?[['Use as album cover',()=>albCover(+id)]]:[]),0,
   ['Show in folder',()=>apiq('/api/photo/'+id+'/reveal',{})],['Copy to a folder…',()=>psCopy([id])],['Edit date, place or caption…',()=>metaEdit([id])],...(PKIND()?[['What is it?…',()=>kindEdit([id])]]:[]),0,
   ...(day?[['Photos from this day',()=>{location.href='/photos?when='+day}]]:[]),['Details',()=>{location.href='/photo/'+id}],0,...(TRP()?[['Restore',()=>trBack([id])],['Delete from disk…',()=>trDelete([id]),1]]:[['Move to Trash',()=>trAdd([id]),1]])];
 const m=document.createElement('div');m.id='fmenu';m.className='fmenu pm';m.setAttribute('role','menu');
 it.forEach(x=>{const d=document.createElement('div');if(!x)d.className='fmsep';else{d.className='fmi'+(x[2]?' danger':'');d.textContent=x[0];d.setAttribute('role','menuitem');d.onclick=()=>{fmenuClose();x[1]()}}m.appendChild(d)});
 document.body.appendChild(m);m.style.left=Math.max(4,Math.min(e.clientX,innerWidth-m.offsetWidth-8))+'px';m.style.top=Math.max(4,Math.min(e.clientY,innerHeight-m.offsetHeight-8))+'px'});
