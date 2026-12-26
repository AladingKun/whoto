// ---- favourite photos: the star on a photo (web/albums.py). A photo that has one shows it; an empty one comes when you point at a
// photo or reach it with the keyboard (Tab goes from the photo to its star). F: the photo that's open, selected or reached
const SCELL='.photos:not(.trash):not(.gone)>a[data-view],a.lpic[data-view]';
function starTo(b,on){b.classList.toggle('on',on);b.setAttribute('aria-pressed',on);b.title=on?'Remove from Favourites':'Add to Favourites';b.setAttribute('aria-label',b.title);return b}
function starOn(a){let b=a.querySelector(':scope>.pstar');if(!b){b=document.createElement('button');b.type='button';b.className='pstar';b.textContent='★';a.append(starTo(b,false))}return b}
document.addEventListener('pointerover',e=>{const a=e.target.closest(SCELL);if(a&&e.pointerType!=='touch')starOn(a)});
document.addEventListener('focusin',e=>{if(e.target.matches(SCELL))starOn(e.target)});
document.addEventListener('click',e=>{const b=e.target.closest('.pstar');if(!b||e.button)return;e.preventDefault();e.stopImmediatePropagation();favSet([b.closest('[data-view]').dataset.view],!b.classList.contains('on'))},true);  // before the viewer's click and the selection's
const FAVP=()=>new URL(location.href).searchParams.has('favorite');  // a page with only favourites
async function favSet(ids,on){ids=ids.map(Number);const j=await apiq('/api/photos/favorite',{ids,favorite:on});if(!j)return;
 favShow(ids,on);if(!j.n)return;setUndo(j.label);if(VI>=0)VMETA=true;utoast((on?'★ ':'')+j.label);
 if(FAVP()&&VI<0){if(!on){const s=new Set(ids.map(String));for(const i of s)PSEL.delete(i);psShow();dropEls([...document.querySelectorAll('.photos>[data-view]')].filter(e=>s.has(e.dataset.view)));await new Promise(r=>setTimeout(r,MOTION()?220:0))}await refresh();utoast(j.label)}}
function favShow(ids,on){const s=new Set(ids.map(String));document.querySelectorAll(SCELL).forEach(a=>{if(!s.has(a.dataset.view))return;const b=on?starOn(a):a.querySelector(':scope>.pstar');if(b){starTo(b,on);if(on){b.classList.remove('pop');void b.offsetWidth;b.classList.add('pop')}}});
 const v=vel('vstar'),p=vel('pstarb');if(v&&VI>=0&&s.has(VL[VI].dataset.view))favBtn(v,on);if(p&&s.has(p.dataset.id))favBtn(p,on)}
// the star of the viewer and of a photo's page
function favBtn(b,on){b.classList.toggle('on',on);b.setAttribute('aria-pressed',on);b.title=on?'Remove from Favourites (F)':'Add to Favourites (F)';b.setAttribute('aria-label',b.title)}
const favTog=(b,id)=>favSet([id],!b.classList.contains('on'));
// several photos: when some have a star and some don't, say which of the two it should be
async function favMany(el,ids){vel('toast').style.display='none';ids=ids.map(Number);const j=await apiq('/api/photos/marks',{ids});if(!j)return;
 if(!j.favs||j.favs===j.n)return favSet(ids,!j.favs);
 fMenu(el,[['Add all to Favourites',()=>favSet(ids,true)],['Remove all from Favourites',()=>favSet(ids,false)]]);const m=document.getElementById('fmenu');if(m){m.style.top=Math.max(4,el.getBoundingClientRect().top-m.offsetHeight-6)+'px';m.firstChild.focus()}}
document.addEventListener('keydown',e=>{if((e.key!=='f'&&e.key!=='F')||e.ctrlKey||e.metaKey||e.altKey||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||document.querySelector('.pmodal'))return;
 if(VI>=0){if(!TRP())favTog(vel('vstar'),VL[VI].dataset.view);return}
 const p=vel('pstarb'),a=document.activeElement;if(PSEL.size&&!TRP())favMany(document.querySelector('#psbar .psf'),[...PSEL]);else if(a&&a.matches(SCELL)){e.preventDefault();favSet([a.dataset.view],!starOn(a).classList.contains('on'))}else if(p)favTog(p,p.dataset.id)});
// before photos you starred or put in an album go: the server asks (ask), and gets the same again when you say yes. See apiq in face-menu.js
function askGo(a){return new Promise(done=>{const N=n=>n.toLocaleString()+' photo'+(n===1?'':'s'),one=a.n===1,L=[];
 if(a.favs)L.push(one?'This photograph is in your Favourites collection.':a.favs===1?'1 of these photos is in your Favourites.':a.favs.toLocaleString()+' of these photos are in your Favourites.');
 const al=a.inalbums?'<p>'+(one?(a.nalbums===1?'This photo belongs to an album:':'This photo belongs to '+a.nalbums+' albums:'):a.inalbums===1?'1 of these photos is in an album:':a.inalbums.toLocaleString()+' of these photos are in albums:')+'</p><ul class="asknames notr">'+a.albums.map(x=>'<li>'+esc(x)+'</li>').join('')+(a.nalbums>a.albums.length?'<li>…</li>':'')+'</ul>':'';
 const T=a.forever?(one?'Remove this photo for good?':'Remove '+N(a.n)+' for good?'):one?(a.favs?'Move this favourite to Trash?':'Move this photo to Trash?'):'Move '+N(a.n)+' to Trash?';
 const[m,close]=fBox('<div class="ptitle">'+T+'</div>'+L.map(x=>'<p>'+x+'</p>').join('')+al+'<p class="muted">'+(a.forever?'Favourites and albums lose them too. A backup is saved first.':one?(a.inalbums?'In Trash it’s hidden from its albums. ':'')+'Restoring it from Trash brings that back too.':(a.inalbums?'In Trash they’re hidden from their albums. ':'')+'Restoring them from Trash brings that back too.')+'</p><div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="danger ayes">'+(a.forever?'Remove for good':'Move to Trash')+'</button></div>');
 m.firstChild.setAttribute('role','alertdialog');let said=false;const end=v=>{if(said)return;said=true;removeEventListener('keydown',key,true);close();done(v)},key=e=>{if(e.key==='Escape'){e.stopImmediatePropagation();end(false)}};addEventListener('keydown',key,true);
 m.addEventListener('mousedown',e=>{if(e.target===m)end(false)});m.querySelector('.cno').onclick=()=>end(false);m.querySelector('.ayes').onclick=()=>end(true);m.querySelector('.cno').focus()})}
