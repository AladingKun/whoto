// ---- People cards: ★, name, hide right on the card, without reloading (the card moves or goes)
function undoShow(label){const b=document.getElementById('undo');if(!b||!label)return;b.hidden=false;b.title='Undo: '+label+' (Ctrl+Z)';
 const l=b.querySelector('.ulbl');if(l)l.textContent=label}
const SECN={fav:'★ Favourites',named:'Named',unnamed:'Not named yet'};
function secCount(grid,sec,d){const h=grid.querySelector(':scope>.gsec[data-sec="'+sec+'"] .gn');
 if(h)h.textContent=Math.max(0,+h.textContent.replace(/[^0-9]/g,'')+d).toLocaleString()}
function secTidy(grid,sec){const h=grid.querySelector(':scope>.gsec[data-sec="'+sec+'"]');if(!h)return;const n=h.nextElementSibling;
 if(!n||n.classList.contains('gsec'))h.remove()}
function cardMove(card,sec,where){const grid=card.parentNode,old=card.dataset.sec;if(old===sec)return;
 secCount(grid,old,-1);card.remove();secTidy(grid,old);
 let h=grid.querySelector(':scope>.gsec[data-sec="'+sec+'"]');
 if(!h){h=document.createElement('div');h.className='gsec';h.dataset.sec=sec;h.innerHTML='<button class="gfold" aria-expanded="true" title="Fold this group" onclick="secFold(this)"><i></i>'+SECN[sec]+' <span class="muted gn">0</span></button>';
  const order=['fav','named','unnamed'],after=order.slice(order.indexOf(sec)+1).map(s=>grid.querySelector(':scope>.gsec[data-sec="'+s+'"]')).find(x=>x);
  if(after)grid.insertBefore(h,after);else grid.appendChild(h)}
 if(h.classList.contains('folded')){secCount(grid,sec,1);return}  // into a folded group: only its number changes
 if(where==='start')h.after(card);else{let last=h,n=h.nextElementSibling;while(n&&!n.classList.contains('gsec')){last=n;n=n.nextElementSibling}last.after(card)}
 card.dataset.sec=sec;secCount(grid,sec,1);card.classList.add('flash');setTimeout(()=>card.classList.remove('flash'),1500)}
// fold or show a group on People: remembered (cookie); the server then sends only its heading
function secFold(b){const h=b.closest('.gsec'),hid=new URLSearchParams(location.search).get('hidden'),k='people_fold'+(hid?'_hidden':''),
  m=document.cookie.match(new RegExp('(?:^|; )'+k+'=([^;]*)')),s=new Set((m?m[1]:'').split('.').filter(Boolean)),sec=h.dataset.sec;
 if(s.has(sec))s.delete(sec);else s.add(sec);setCookie(k,[...s].join('.'));
 const u=new URL(location.href);u.searchParams.delete('page');u.searchParams.delete('start');u.hash='';history.replaceState(null,'',u);
 refresh(null,{hold:'.gsec[data-sec="'+sec+'"]'})}  // the heading stays where it was clicked
async function yearOut(id,out){if(await apiq('/api/person/'+id+'/yearout',{out}))refresh()}
function cardGone(card){const grid=card.parentNode,sec=card.dataset.sec;card.classList.add('gone');
 setTimeout(()=>{card.remove();secCount(grid,sec,-1);secTidy(grid,sec);if(INF&&INF.check)INF.check()},250)}
async function favToggle(id,b){const on=!b.classList.contains('on');if(!await apiq('/api/person/'+id+'/fav',{fav:on?1:0}))return;
 b.classList.toggle('on',on);
 if(b.classList.contains('favb')){b.title=on?'Favourite: shown first on the People page. Click to remove':'Make a favourite: shown first on the People page';
  ntoast(on?'Added to favourites: shown first on People':'Removed from favourites',2500);return}
 b.title=on?'Favourite: shown first. Click to remove':'Make a favourite: shown first';
 const card=b.closest('.pcw[data-pid]');if(card)cardMove(card,on?'fav':'named',on?'end':'start');
 ntoast(on?'Added to favourites: now under ★ Favourites':'Removed from favourites',2500)}
async function cardHide(id,b,h){const card=b.closest('.pcw[data-pid]');const j=await apiq('/api/person/'+id+'/hide',{hidden:h});if(!j)return;
 undoShow(j.label);ntoast(j.label+(h?': it’s under Hidden now':': it’s in People again')+'. Ctrl+Z undoes it.',3500);if(card)cardGone(card)}
function cardRename(id,b){const card=b.closest('.pcw[data-pid]'),a=card.querySelector('.pcard'),n=a.querySelector('.n');
 if(card.querySelector('input.rn'))return;const old=card.dataset.name||'';
 const inp=document.createElement('input');inp.className='rn';inp.value=old;inp.placeholder='Type a name';inp.autocomplete='off';inp.spellcheck=false;
 n.style.display='none';n.after(inp);card.classList.add('editing');
 inp.addEventListener('click',e=>{e.preventDefault();e.stopPropagation()});
 let busy=false,closed=false;
 const close=()=>{if(closed)return;closed=true;inp.remove();box.remove();n.style.display='';card.classList.remove('editing')};
 const save=async v=>{if(busy||closed)return;v=(v==null?inp.value:v).trim();if(v===old){close();return}busy=true;
  if(!v&&!confirm('Remove the name “'+old+'”? The group stays, without a name.')){busy=false;inp.focus();return}
  const ex=v&&(await people()).find(p=>p.id!==id&&p.name.toLowerCase()===v.toLowerCase());
  if(ex&&!confirm('“'+ex.name+'” is already a person ('+ex.n.toLocaleString()+' photos). Merge this group into '+ex.name+'?')){busy=false;inp.focus();return}
  const j=await apiq('/api/person/'+id+'/rename',{name:ex?ex.name:v});close();if(!j)return;undoShow(j.label);ntoast(j.label+'. Ctrl+Z undoes it.',3500);
  if(ex){cardGone(card);return}
  card.dataset.name=v;n.textContent=v||'Add a name';a.classList.toggle('unnamed',!v);
  card.querySelector('.ren').title=v?'Rename':'Give a name';const f=card.querySelector('.fav');
  if(v&&!old){f.hidden=false;cardMove(card,'named','start')}
  else if(!v&&old){f.hidden=true;f.classList.remove('on');cardMove(card,'unnamed','start')}
  else{card.classList.add('flash');setTimeout(()=>card.classList.remove('flash'),1500)}};
 const box=acAttach(inp,{allowNew:true,exclude:id,onPick:p=>save(p.name),onCancel:close});
 inp.addEventListener('keydown',e=>{if(e.key==='Enter'&&!inp.value.trim()){e.preventDefault();save('')}});
 inp.addEventListener('blur',()=>setTimeout(()=>{if(document.activeElement!==inp)save()},200));
 inp.focus();inp.select()}
