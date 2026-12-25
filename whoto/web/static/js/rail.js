// ---- the line at the side of a long list of photos: drag along it to go to any month, pull to the left for single days.
// Each bar is a month, as long as it has photos. Hold and move: the photos follow. Pointing at it shows a few of a month's photos
let SCRUB=false,RAIL=null;
const RMON='January February March April May June July August September October November December'.split(' '),RDAY='Sunday Monday Tuesday Wednesday Thursday Friday Saturday'.split(' ');
function rDate(k){if(!k)return txt('No date');const[y,m,d]=k.split('-').map(Number);return txt(d?RDAY[new Date(y,m-1,d).getDay()]+' '+d+' '+RMON[m-1]+' '+y:RMON[m-1]+' '+y)}
onPage(()=>{const e=document.getElementById('raild'),old=document.getElementById('rail');if(RAIL&&old&&e&&RAIL.text===e.textContent&&RAIL.at===fUrl().href){if(!SCRUB)RAIL.mark();return}  // the same list, further on: you may be holding it
 if(RAIL)RAIL.end();if(old)old.remove();document.body.classList.toggle('hasrail',!!e);if(e)railInit(JSON.parse(e.textContent),e.textContent)});
function railInit(D,text){const R=document.createElement('div');R.id='rail';R.className='notr';R.tabIndex=0;R.setAttribute('role','slider');R.setAttribute('aria-label',txt('Go to a date'));R.title='';
 R.innerHTML='<div class="rbars"></div><i class="rnow"></i><i class="rat"></i>';const B=document.createElement('div');B.id='railb';B.className='notr';B.innerHTML='<b></b><span class="rn"></span><div class="rp"></div><small></small>';R.append(B);document.body.append(R);
 const now=R.querySelector('.rnow'),at=R.querySelector('.rat'),g=()=>document.querySelector('.photos.gal');
 let n=0;const M=D.months.map(([k,c])=>{const m={k,c,i:n};n+=c;return m}),max=Math.max(...M.map(m=>m.c)),years=[];
 for(const m of M){const y=m.k.slice(0,4),l=years[years.length-1];if(l&&l.y===y)l.m.push(m);else years.push({y,m:[m]})}
 // how tall each year is: some room for every year, the rest by how many photos it has; the same for the months in it
 let H=0;const lay=()=>{H=R.clientHeight;if(!H)return;const min=Math.min(18,H*.6/years.length),rest=H-min*years.length;let y=0,lab=-99,h='';
  for(const Y of years){const c=Y.m.reduce((a,m)=>a+m.c,0),t=min+rest*c/n,avg=c/Y.m.length;Y.at=y;let z=y;
   if(y-lab>=15&&H-y>=11){h+='<em style="top:'+y+'px">'+(Y.y||'–')+'</em>';lab=y}
   for(const m of Y.m){m.y=z;m.h=t*(m.c+avg)/(2*c);z+=m.h;h+='<i style="top:'+m.y.toFixed(1)+'px;height:'+Math.max(1,m.h-(m.h>3?1:0)).toFixed(1)+'px;width:'+(12+88*Math.sqrt(m.c/max)).toFixed(0)+'%"></i>'}y+=t}
  R.querySelector('.rbars').innerHTML=h;mark()};
 const monthAt=y=>{let i=M.findIndex(m=>y<m.y+m.h);return i<0?M.length-1:i};
 // the month you're in, as you scroll
 const idx=()=>{const t=g()&&galTop(g());if(!t)return 0;const pg=document.querySelector('.pager[data-page]');return((INF?INF.first():pg?+pg.dataset.page:1)-1)*D.per+t[1]};
 const inMonth=i=>{let k=M.findIndex(m=>i<m.i+m.c);return k<0?M.length-1:k};
 let cur=0;const mark=()=>{const i=idx(),m=M[cur=inMonth(i)];now.style.top=(m.y+m.h*Math.min(1,(i-m.i)/m.c))+'px';R.setAttribute('aria-valuemin',0);R.setAttribute('aria-valuemax',M.length-1);R.setAttribute('aria-valuenow',cur);R.setAttribute('aria-valuetext',rDate(m.k))};
 let MT=0;const onS=()=>{if(!MT)MT=setTimeout(()=>{MT=0;if(!SCRUB&&R.isConnected)mark()},120)};
 // the days, with a few of their photos: fetched once, when you first come near
 let days=null,job=null;const need=()=>job||(job=(async()=>{const u=new URL(location.href);for(const k of['page','view','start'])u.searchParams.delete(k);u.searchParams.set('rail',1);
  const l=await(await fetch(u)).json();let i=0,mi=0;for(const d of l){while(mi<M.length-1&&i>=M[mi].i+M[mi].c)mi++;const o={k:d[0],c:d[1],p:d[2],i,mi};(M[mi].d=M[mi].d||[]).push(o);i+=d[1]}days=l.length?M.flatMap(m=>m.d||[]):[];return days})().catch(()=>{job=null;return null}));
 const pics=m=>{const d=m.d||[];if(!d.length)return[];if(d.length>=4)return[0,1,2,3].map(i=>d[Math.floor(i*d.length/4)].p[0]);return[...new Set(d.flatMap(x=>x.p))].slice(0,4)};
 let held=false,sel=null,PT=0;  // {m: month's place in M, d: a day or null}
 const show=(m,d,hint)=>{const key=x=>x&&x.m+'/'+(x.d?x.d.i:''),nw={m,d},same=key(sel)===key(nw),y=d?M[m].y+M[m].h*(d.i-M[m].i)/M[m].c:M[m].y;sel=nw;at.style.top=y+'px';B.classList.toggle('fine',!!d);
  if(!same){B.querySelector('b').textContent=rDate((d||M[m]).k);const c=(d||M[m]).c;B.querySelector('.rn').textContent=txt(c.toLocaleString('en')+(c===1?' photo':' photos'));B.querySelector('.rp').innerHTML='';clearTimeout(PT);
   PT=setTimeout(async()=>{await need();if(!sel||key(sel)!==key(nw))return;B.querySelector('.rp').innerHTML=(d?d.p:pics(M[m])).map(i=>'<img alt="" src="/thumb/'+i+'.jpg?s=s">').join('')},110)}
  if(held){clearTimeout(PT);B.querySelector('.rp').innerHTML=''}
  B.querySelector('small').textContent=hint?txt(d?'Day by day':'Pull left to go day by day'):'';B.style.top=Math.max(0,Math.min(H-B.offsetHeight,y-24))+'px';R.classList.add('on')};
 const hide=()=>{clearTimeout(PT);sel=null;R.classList.remove('on','drag')};
 // go to a photo: its place in the list and its id. live: you're still dragging, so only what's needed to see it
 const go=async(i,id,live)=>{if(!id)return;const end=async()=>{if(live)return;mark();if(INF){INF.moved();if(INF.can(-1)&&scrollY>60)await INF.more(-1)}};  // (then scrolling up just goes on)
  const find=()=>g()&&g().querySelector(':scope>[data-view="'+id+'"]'),land=()=>{if(i===0&&(!INF||INF.first()===1)){scrollTo({top:0,behavior:'instant'});return true}
   const e=find();if(!e)return false;let b=e.previousElementSibling;while(b&&!b.dataset.view)b=b.previousElementSibling;
   // just under the photos before it, so that its month (and day) can be read
   const gap=b?e.getBoundingClientRect().top-b.getBoundingClientRect().bottom:0,off=galHh()+(gap>12?Math.min(gap,100):gtype(g())==='focus'?6:48);
   scrollTo({top:Math.max(0,scrollY+e.getBoundingClientRect().top-off),behavior:'instant'});LASTY=scrollY;return e.getBoundingClientRect().top<off+20};  // false: too few photos below it to get there
  const settle=async()=>{for(let k=0;k<4&&!land()&&INF&&INF.can(1);k++)await INF.more(1)};
  if(find()){await settle();return end()}
  const p=Math.floor(i/D.per)+1,u=new URL(location.href);for(const k of['page','view','start'])u.searchParams.delete(k);if(p>1)u.searchParams.set('page',p);u.hash='';
  if(!live)history.replaceState({at:['view',id,galHh()+48]},'',u);  // (many a second would be too many for the browser)
  await refresh(null,{url:u.href,still:live,to:land});await settle();return end()};
 // where a choice leads: a day, the first of a month, or for a tall month the day you're at in it
 const goal=async s=>{await need();const m=M[s.m];return s.d||(s.f>0&&m.d?m.d.find(d=>d.i+d.c>m.i+s.f*m.c):null)||(m.d&&m.d[0])};
 // while you drag: one jump after the other, always to where you are by then
 let want=null,LIVE=null,last=null;const live=s=>{want=s;if(!LIVE)LIVE=(async()=>{while(want){const s=want;want=null;const d=await goal(s);if(d&&d!==last){last=d;await go(d.i,d.p[0],true)}await new Promise(requestAnimationFrame)}LIVE=null})()};
 const settleAt=async(d,moved)=>{want=null;if(LIVE)await LIVE;if(d&&(d!==last||moved))await go(d.i,d.p[0]);last=null};
 // mouse, pen or finger
 let fy=0,fi=0,from=null;const mv=e=>{const r=R.getBoundingClientRect(),y=Math.max(0,Math.min(H-1,e.clientY-r.top)),out=r.left-e.clientX;
  if(held&&out>70&&days){if(!sel.d||fi<0){fy=e.clientY;fi=days.indexOf((M[sel.m].d||[])[0])}
   const k=Math.max(0,Math.min(days.length-1,fi+Math.round((e.clientY-fy)/9)));if(days[k]){show(days[k].mi,days[k],true);live(sel)}}
  else{fi=-1;const k=monthAt(y);show(k,null,held);if(held){sel.f=M[k].h>=12?(y-M[k].y)/M[k].h:0;live(sel)}}};
 R.addEventListener('pointerdown',e=>{if(e.button)return;e.preventDefault();need();R.focus({preventScroll:true});R.setPointerCapture(e.pointerId);const t=g()&&galTop(g());from=t?{i:idx(),p:[t[0].dataset.view]}:null;last=null;SCRUB=held=true;R.classList.remove('kb');R.classList.add('drag');mv(e)});
 R.addEventListener('pointermove',e=>{if(held||(!SCRUB&&e.pointerType==='mouse')){if(!held&&e.target.closest('#railb'))return;need();mv(e)}});
 const up=async ok=>{if(!held)return;held=false;const s=sel;hide();if(ok&&s){const d=await goal(s);await settleAt(d,true)}else await settleAt(from,true);SCRUB=false;if(INF)INF.moved();mark()};
 R.addEventListener('pointerup',()=>up(true));R.addEventListener('pointercancel',()=>up(false));R.addEventListener('pointerleave',()=>{if(!SCRUB)hide()});
 // keys: months; Page Up and Page Down: years
 let KT=0;R.addEventListener('keydown',e=>{if(e.key==='Escape'&&held){e.stopPropagation();up(false);return}
  const y=M[sel?sel.m:cur].k.slice(0,4),yi=years.findIndex(x=>x.y===y),i=sel?sel.m:cur,to={ArrowDown:i+1,ArrowUp:i-1,PageDown:years[yi+1]&&M.indexOf(years[yi+1].m[0]),PageUp:years[yi-1]&&M.indexOf(years[yi-1].m[0]),Home:0,End:M.length-1}[e.key];
  if(!(e.key in{ArrowDown:1,ArrowUp:1,PageDown:1,PageUp:1,Home:1,End:1}))return;e.preventDefault();e.stopPropagation();R.classList.add('kb');if(to===undefined||to<0||to>=M.length)return;show(to,null);clearTimeout(KT);KT=setTimeout(async()=>{const s=sel;hide();if(s){const d=await goal(s);if(d)go(d.i,d.p[0])}},450)});
 R.addEventListener('blur',()=>{if(!SCRUB&&!R.matches(':hover'))hide()});
 addEventListener('scroll',onS,{passive:true});const ro=new ResizeObserver(lay);ro.observe(R);
 RAIL={end(){removeEventListener('scroll',onS);ro.disconnect();clearTimeout(PT);clearTimeout(KT);clearTimeout(MT);SCRUB=false;RAIL=null},months:M,mark,text,at:fUrl().href}}
