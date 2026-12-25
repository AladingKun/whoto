function txt(s){return (window.I18N&&I18N.tr(s))||s}  // the shown text, as it reads once translated
function infInit(){if(INF)return;const pg=document.querySelector('.pager[data-inf]'),grid=pg&&pg.previousElementSibling;if(!grid)return;
 let next=pg.querySelector('[data-pg="next"]'),prev=pg.querySelector('[data-pg="prev"]'),job=null,failed=false,over=false,first=+pg.dataset.page||1;const per=+pg.dataset.per||0;
 const msg=pg.querySelector('.infmsg');pg.classList.add('infon');
 const up=document.createElement('button');up.className='btn infup';up.textContent='↑ Show earlier';grid.before(up);
 const heads=g=>[...g.querySelectorAll(':scope>.month,:scope>.gsec')];
 const show=()=>{up.style.display=prev?'':'none';msg.textContent=failed||next?'':'';pg.classList.toggle('loading',!!job&&!failed&&!!next);
  pg.classList.toggle('inffail',failed)};
 const sk=document.createElement('div');sk.className='skels '+(grid.classList.contains('photos')?'photos':'grid people');sk.setAttribute('aria-hidden','true');sk.innerHTML='<i></i>'.repeat(12);pg.prepend(sk);
 const load=(a,dir)=>{if(job)return job;if(!a)return Promise.resolve();
  let href=a.href;
  if(dir>0&&pg.dataset.offset!=null){const u=new URL(href);u.searchParams.delete('page');  // People: from the cards shown now
   u.searchParams.set('start',+pg.dataset.offset+grid.querySelectorAll(':scope>[data-pid]').length);href=u.toString()}
  job=(async()=>{try{const get=async h=>new DOMParser().parseFromString(await (await fetch(h)).text(),'text/html');
   const doc=await get(href);if(over)return;
   const npg=doc.querySelector('.pager[data-inf]'),ng=npg&&npg.previousElementSibling;if(!ng)throw 0;
   const kids=[...ng.children];
   // photos taken off this page since (dropEls): the next batches start that many later, so the end of the batch
   // before comes again first (the photos already here are skipped below)
   const pu=new URL(href),pn=+pu.searchParams.get('page'),extra=[];
   if(dir>0&&window.DROPPED>0&&pn>1&&pg.dataset.offset==null){pu.searchParams.set('page',pn-1);
    const pd=await get(pu.toString()),pgg=pd.querySelector('.pager[data-inf]'),pk=pgg&&pgg.previousElementSibling;
    if(pk)extra.push(...[...pk.children].filter(k=>k.dataset&&k.dataset.view));window.DROPPED=0}
   const key=h=>h.dataset.sec||txt(h.textContent);
   if(dir>0){const h=heads(ng)[0],last=heads(grid).pop();  // the same month (or section) going on: no second heading
    if(h&&last&&key(h)===key(last)&&kids.indexOf(h)<=1){kids.splice(kids.indexOf(h),1);
     const k0=kids[0];if(k0&&k0.classList.contains('yanchor'))kids.shift()}
    let added=0;if(!extra.length)galJoin([...grid.children],kids);
    for(const k of [...extra,...kids]){if(k.id&&document.getElementById(k.id))k.removeAttribute('id');
     if(k.dataset.pid&&grid.querySelector(':scope>[data-pid="'+k.dataset.pid+'"]'))continue;
     if(k.dataset.view&&grid.querySelector(':scope>[data-view="'+k.dataset.view+'"]'))continue;grid.appendChild(k);added++}
    galFix(grid);
    next=added?npg.querySelector('[data-pg="next"]'):null}
   else{const h=heads(grid)[0],last=heads(ng).pop(),y0=window.scrollY,hh=document.documentElement.scrollHeight;
    if(h&&last&&txt(h.textContent)===txt(last.textContent)&&[...grid.children].indexOf(h)<=1){const a0=grid.firstElementChild;
     if(a0&&a0.classList.contains('yanchor')&&a0!==h)a0.remove();h.remove()}
    for(const k of kids)if(k.id){const old=document.getElementById(k.id);if(old)old.remove()}
   galJoin(kids,[...grid.children]);grid.prepend(...kids);galFix(grid);window.scrollTo(0,y0+document.documentElement.scrollHeight-hh);
    prev=npg.querySelector('[data-pg="prev"]');first--}
   if(dir>0){const pn=pg.querySelector('[data-pg="next"]');if(pn&&next)pn.href=next.href}
  }catch(e){failed=true}job=null;if(over)return;show();psMark();setTimeout(check,50)})();show();return job};
 const check=()=>{if(over||failed||!next||job)return;if(pg.getBoundingClientRect().top<innerHeight+1500)load(next,1)};
 up.onclick=()=>load(prev,-1);
 // where you are goes into the address (its page) and the history entry (which photo or person, how far down):
 // coming back to this page, or loading it again, lands there
 let T=0;const item='[data-view],[data-pid]',place=()=>{if(over||!per||VI>=0)return;const items=grid.querySelectorAll(':scope>'+item.replace(',',',:scope>'));let lo=0,hi=items.length-1;
  if(hi<0)return;const top=parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--hh'))||0;
  while(lo<hi){const m=(lo+hi)>>1;if(items[m].getBoundingClientRect().bottom>top)hi=m;else lo=m+1}  // they're in order down the page
  const e=items[lo],u=new URL(location.href),p=first+Math.floor(lo/per);u.searchParams.delete('start');u.searchParams.delete('view');
  if(scrollY<60&&first===1){u.searchParams.delete('page');history.replaceState(null,'',u);return}
  u.hash='';if(p>1)u.searchParams.set('page',p);else u.searchParams.delete('page');
  history.replaceState({at:[e.dataset.view?'view':'pid',e.dataset.view||e.dataset.pid,Math.round(e.getBoundingClientRect().top)]},'',u)};
 const moved=()=>{check();clearTimeout(T);T=setTimeout(place,200)};
 INF={can:d=>!failed&&!!(d>0?next:prev),more:d=>load(d>0?next:prev,d),check,moved,first:()=>first,end:()=>{over=true;clearTimeout(T);up.remove();sk.remove();pg.classList.remove('infon','inffail','loading');msg.textContent='';INF=null}};show();check()}
let LASTY=0;
addEventListener('scroll',()=>{const up=scrollY<LASTY-2;LASTY=scrollY;if(!INF||SCRUB)return;INF.moved();
 if(up&&!SCRUB&&INF.can(-1)){const b=document.querySelector('.infup');if(b&&b.getBoundingClientRect().bottom>-900)INF.more(-1)}},{passive:true});  // going up in the middle of a list: the photos before
addEventListener('resize',()=>{if(INF)INF.check()});
onPage(infInit);
addEventListener('DOMContentLoaded',()=>{const nav=performance.getEntriesByType('navigation')[0],at=history.state&&history.state.at;
 if(!at||!nav||nav.type==='navigate')return;const e=document.querySelector('[data-'+at[0]+'="'+at[1]+'"]');if(!e)return;
 history.scrollRestoration='manual';const go=()=>scrollTo({top:scrollY+e.getBoundingClientRect().top-at[2],behavior:'instant'});go();requestAnimationFrame(go)});
function calKeys(p,n){KEYS.cal=e=>{if((typeof VI!=='undefined'&&VI>=0)||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey||e.shiftKey)return;
 if(e.key==='ArrowLeft'&&p)location.href=p;else if(e.key==='ArrowRight'&&n)location.href=n}}
