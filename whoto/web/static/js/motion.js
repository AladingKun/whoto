// ---- motion: short, and none when Windows has animations switched off
// Going from page to page, the pages fade into each other (@view-transition in whoto.css), and a person's portrait
// grows from where you clicked it into their page, and back
const seen=e=>{if(!e)return false;const r=e.getBoundingClientRect();return r.width>0&&r.bottom>0&&r.top<innerHeight};
const pidOf=u=>{const m=u&&new URL(u).pathname.match(/^\/p\/(\d+)$/);return m&&m[1]};
let CLICKED=null;addEventListener('click',e=>{const a=e.target.closest('a[href]');CLICKED=a},true);
function portrait(pid){if(pid&&PID_===pid)return document.getElementById('pcover');
 const c=CLICKED&&pidOf(CLICKED.href)===pid&&CLICKED.querySelector('img');if(c)return c;
 return [...document.querySelectorAll('.pcw[data-pid="'+pid+'"] img')].find(seen)}
function nameFor(vt,e){if(!seen(e))return;e.style.viewTransitionName='who';vt.finished.finally(()=>{e.style.viewTransitionName=''})}
addEventListener('pageswap',e=>{if(!e.viewTransition||!e.activation||!e.activation.entry)return;
 const to=pidOf(e.activation.entry.url),f=document.querySelector('.fuse .b');if(f)return nameFor(e.viewTransition,f);
 const pid=to||PID_;if(pid)nameFor(e.viewTransition,portrait(pid))});
addEventListener('pagereveal',e=>{if(!e.viewTransition||!window.navigation||!navigation.activation||!navigation.activation.from)return;
 const pid=PID_||pidOf(navigation.activation.from.url);if(pid)nameFor(e.viewTransition,portrait(pid))});
// the groups that are the same person fly into their portrait
function flyInto(imgs,target){if(!MOTION()||!seen(target))return null;const t=target.getBoundingClientRect(),all=[];
 for(const im of imgs.filter(seen).slice(0,12)){const r=im.getBoundingClientRect(),c=im.cloneNode();c.className='flying';c.removeAttribute('id');
  Object.assign(c.style,{left:r.left+'px',top:r.top+'px',width:r.width+'px',height:r.height+'px'});document.body.appendChild(c);
  all.push(c.animate([{transform:'none',opacity:1},{transform:'translate('+(t.left+t.width/2-r.left-r.width/2)+'px,'+(t.top+t.height/2-r.top-r.height/2)+'px) scale('+Math.max(.2,t.width/r.width*.6)+')',opacity:.25}],
   {duration:380,easing:'cubic-bezier(.4,0,.2,1)'}).finished.finally(()=>c.remove()))}
 if(!all.length)return null;return Promise.all(all).then(()=>{target.animate([{transform:'scale(1)'},{transform:'scale(1.12)'},{transform:'scale(1)'}],{duration:220})})}
// two portraits become one. a: the picture that goes, b: the one that stays (an <img> or its address)
function fuse(a,b){if(!MOTION()||!a||!b)return null;fuseEnd();const src=x=>typeof x==='string'?x:x.src;
 const o=document.createElement('div');o.className='fuse';o.innerHTML='<div><img class="a" alt=""><img class="b" alt=""></div>';
 o.querySelector('.a').src=src(a);o.querySelector('.b').src=src(b);document.body.appendChild(o);return new Promise(r=>setTimeout(r,620))}
function fuseEnd(){document.querySelectorAll('.fuse').forEach(e=>e.remove())}
function mergeInto(pid,p){if(p)api('/api/person/'+pid+'/merge',{name:p.name},null,p.cover&&fuse(document.getElementById('pcover'),'/face/'+p.cover+'.jpg'))}
function pairAnswer(btn,a,b,same){const im=[...btn.closest('.qcard').querySelectorAll('.qside')].map(s=>s.querySelector('img'));
 api('/api/suggest/answer',{a,b,same},null,same&&im[0]&&im[1]&&flyInto([im[0]],im[1]))}
