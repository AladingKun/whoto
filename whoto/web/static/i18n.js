// Translates the pages in the browser. I18N_D: {English: translation}; I18N_L: the language (see langs.py).
(function(){
const D=I18N_D,L=I18N_L,MON=['January','February','March','April','May','June','July','August','September','October','November','December'],
 MS=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'],WD=['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'];
// a run of Chinese (a name; \ue000 \ue001 join a list of them), an English month, weekday, or a number
const RE=new RegExp('([　-鿿＀-￯\ue000\ue001]+)|\\b('+MON.join('|')+'|Sept|'+MS.join('|')+')\\b|\\b('+WD.join('|')+')\\b|(\\d+(?:[,.:]\\d+)*)','g');
const MISS=new Set(),NUM=new Intl.NumberFormat(L.locale);
const names=s=>s.replace(/\ue000/g,L.list[0]).replace(/\ue001/g,L.list[1]);
const num=s=>/^\d{1,3}(,\d{3})+$/.test(s)?NUM.format(+s.replace(/,/g,'')):s;
function key(s){s=s.replace(/([㐀-鿿])(, | and )(?=[㐀-鿿])/g,(m,a,b)=>a+(b===', '?'\ue000':'\ue001'));const A=[];
 const k=s.replace(RE,(m,c,mo,wd)=>{if(c){A.push(['x',names(m)]);return'{x}'}
  if(mo){let i=MON.indexOf(mo),M=L.months;if(i<0){i=mo==='Sept'?8:MS.indexOf(mo);M=L.months_short}A.push(['m',M[i]]);return'{m}'}
  if(wd){A.push(['w',L.weekdays[WD.indexOf(wd)]]);return'{w}'}
  A.push(['n',num(m)]);return'{n}'});return[k,A]}
function fill(v,A){if(/\{\d\}/.test(v))return v.replace(/\{(\d)\}/g,(m,i)=>A[i-1]?A[i-1][1]:'');
 const q={};return v.replace(/\{([nxmw])\}/g,(m,t)=>{const l=A.filter(a=>a[0]===t),i=q[t]=(q[t]||0)+1;return l[i-1]?l[i-1][1]:''})}
function one(t){const[k,A]=key(t);const v=D[k];return v==null?null:fill(v,A)}
function parts(t,sep,join){const p=t.split(sep);if(p.length<2)return null;const q=p.map(one);
 return q.some(x=>x!=null)?p.map((x,i)=>q[i]!=null?q[i]:(tr(x)||x)).join(join):null}
function tr(s){if(!s||!/[A-Za-z]{2}/.test(s))return null;const lead=s.match(/^\s*/)[0],trail=s.match(/\s*$/)[0];
 let t=s.replace(/\s+/g,' ').trim(),suf='';if(t.endsWith(' · Whoto')){t=t.slice(0,-8);suf=' · Whoto'}
 let r=one(t);
 if(r==null&&t.includes(' · '))r=parts(t,' · ',' · ');
 if(r==null)r=wrap(t);
 if(r==null)r=parts(t,/(?<=[.?!])\s+(?=[A-Z0-9✓↶(])/,/^(zh|ja)/i.test(L.html)?'':' ');  // Chinese and Japanese: no space between sentences
 if(r==null){MISS.add(key(t)[0]);return null}return lead+r+suf+trail}
// a message around another one (the Undo button, toasts), or arrows and dots around a text: translate the inside
const WR=[[/^Undo: (.+) \(Ctrl\+Z\)$/,L.wrap[0]],[/^Undo: (.+)$/,L.wrap[1]],
 [/^(.+): it’s under Hidden now\. Ctrl\+Z undoes it\.$/,L.wrap[2]],
 [/^(.+): it’s in People again\. Ctrl\+Z undoes it\.$/,L.wrap[3]],
 [/^(.+)\. Ctrl\+Z undoes it\.$/,L.wrap[4]],
 [/^([‹›←→↑↓·★✓↶+≤]+ )(.+)$/,'$1$2'],[/^(.+?)( [‹›←→·]+)$/,'$1$2']];
function wrap(t){for(const[re,tp]of WR){const m=t.match(re);if(!m)continue;
 const ins=m.slice(1).map(x=>/[A-Za-z]{2}/.test(x)?(one(x)!=null?one(x):tr(x)):x);
 if(ins.every((x,i)=>x==null||x===m[i+1]))continue;return tp.replace(/\$(\d)/g,(z,i)=>ins[i-1]!=null?ins[i-1]:m[i])}return null}
function dlg(s){s=String(s);const r=one(s);if(r!=null)return r;return s.split('\n').map(l=>tr(l)||l).join('\n')}
const SKIP={SCRIPT:1,STYLE:1,TEXTAREA:1,CODE:1,NOSCRIPT:1},ATTR=['title','placeholder','aria-label','alt'],DONE=new WeakMap(),ADONE=new WeakMap();
// data-t on an element: its sentence, data-x: the name in it (in any alphabet)
function text(n){const p=n.parentNode;if(!p||SKIP[p.nodeName]||(p.closest&&p.closest('.path,.notr,[contenteditable]')))return;
 const v=n.nodeValue;if(DONE.get(n)===v)return;const q=p.dataset&&p.dataset.t,r=q&&D[q]!=null?D[q].split('{x}').join(p.dataset.x):tr(v);if(r!=null&&r!==v){DONE.set(n,r);n.nodeValue=r}else DONE.set(n,v)}
function attrs(e){if(!e.getAttribute)return;let o=ADONE.get(e);for(const a of ATTR){const v=e.getAttribute(a);if(!v||(o&&o[a]===v))continue;
 const r=tr(v);if(!o)ADONE.set(e,o={});o[a]=r!=null?r:v;if(r!=null&&r!==v)e.setAttribute(a,r)}}
function walk(n){if(n.nodeType===3)return text(n);if(n.nodeType!==1||SKIP[n.nodeName])return;attrs(n);
 const w=document.createTreeWalker(n,5);let c;while((c=w.nextNode())){if(c.nodeType===3)text(c);else if(SKIP[c.nodeName])continue;else attrs(c)}}
new MutationObserver(ms=>{for(const m of ms){if(m.type==='childList')m.addedNodes.forEach(walk);
 else if(m.type==='characterData')text(m.target);else attrs(m.target)}})
 .observe(document.documentElement,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:ATTR});
const c0=window.confirm,a0=window.alert,p0=window.prompt;
window.confirm=m=>c0.call(window,dlg(m));window.alert=m=>a0.call(window,dlg(m));window.prompt=(m,d)=>p0.call(window,dlg(m),d);
window.I18N={tr,miss:MISS,lang:L.code};document.documentElement.lang=L.html})();