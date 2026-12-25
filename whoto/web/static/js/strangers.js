// Clean up strangers: the selected groups
function selGroups(){return [...document.querySelectorAll('.gcard.sel')]}
function delGroups(){const g=selGroups();if(!g.length)return;const n=g.reduce((a,e)=>a+ +e.dataset.nf,0);
 delConfirm('Delete all '+n.toLocaleString()+' faces of '+g.length+' group'+(g.length>1?'s':'')+'?',n,{persons:g.map(e=>+e.dataset.gid)})}
// To do screens: one key per button (shown on it). Not while typing, in a dialog, or with the photo viewer open.
function todoKeys(map){KEYS.todo=e=>{
 if(/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey||document.querySelector('.pmodal')||
  (typeof VI!=='undefined'&&VI>=0))return;
 const k=e.key.toLowerCase(),f=map[k]||(map.num&&/^[1-9]$/.test(k)?()=>map.num(+k):null);if(f){e.preventDefault();f()}}}
function qkey(sel){const b=document.querySelector('.qlist .qcard '+sel);if(b)b.click()}  // pairs: the first question
async function hideAll(b){const ids=JSON.parse(b.dataset.ids),nf=+b.dataset.nf;
 if(!confirm('Hide all '+ids.length.toLocaleString()+' groups in this list ('+nf.toLocaleString()+' faces), on every page?\n\n'+
  'They leave People and go to Hidden, where you can bring any of them back. Their faces aren\'t deleted. ↶ Undo takes this back.'))return;
 const j=await apiq('/api/persons/hide',{ids});if(j){refresh(j.label)}}
async function hideGroups(){const g=selGroups();if(!g.length)return;const j=await apiq('/api/persons/hide',{ids:g.map(e=>+e.dataset.gid)});
 if(j){refresh(j.label)}}
