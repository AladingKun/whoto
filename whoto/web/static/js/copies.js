// ---- Duplicate photos
async function copiesPoll(){let j;try{j=await (await fetch('/api/copies/status')).json()}catch(e){return}
 const box=document.getElementById('cpjob');if(!box)return;
 box.querySelector('.sjtext').textContent=j.text||'Looking for copies …';
 box.querySelector('.prog i').style.width=(j.total?Math.round(100*j.done/j.total):4)+'%';
 if(j.state==='running')setTimeout(copiesPoll,1000);else if(j.state==='done')location.reload();else box.querySelector('.sjstop').style.display='none'}
async function todoCopies(){let j;try{j=await (await fetch('/api/copies/count')).json()}catch(e){return}
 const t=document.getElementById('t-copies');if(!t)return;
 if(j.n==null){setTimeout(todoCopies,2500);return}
 t.querySelector('.tnum').textContent=j.n.toLocaleString();t.classList.toggle('done',!j.n)}
function ckeep(r){r.closest('.cset').querySelectorAll('.ctile').forEach(t=>{const k=t.dataset.id===r.value;t.classList.toggle('keep',k);
 const w=t.querySelector('.cwhat');w.textContent=k?'Keep this one':w.dataset.what})}
function csetGone(s){s.remove();if(!document.querySelector('.cset'))refresh()}
async function leaveOut(sets){sets=sets.filter(s=>s.querySelector('input:checked'));if(!sets.length)return;
 const body=sets.map(s=>{const k=+s.querySelector('input:checked').value;return {keep:k,drop:[...s.querySelectorAll('.ctile')].map(t=>+t.dataset.id).filter(i=>i!==k)}});
 const n=body.reduce((a,s)=>a+s.drop.length,0);
 if(sets.length>1&&!confirm('Leave out '+n.toLocaleString()+' copies?\n\nIn each set the photo marked Keep stays, and names move to it. The copies leave Whoto and later scans skip them. Your files are not touched.\n\nUndo can bring them back.'))return;
 if(sets.length>1)toast('Leaving out copies… (saves a backup first, can take a minute)');
 const j=await apiq('/api/copies/leaveout',{sets:body});if(!j)return;
 if(sets.length>1){refresh(j.label);return}
 ntoast(j.label);csetGone(sets[0])}
async function notCopies(s){const j=await apiq('/api/copies/notcopies',{photos:[...s.querySelectorAll('.ctile')].map(t=>+t.dataset.id)});if(j){ntoast(j.label);csetGone(s)}}
async function unleave(b){const r=b.closest('.frow');const j=await apiq('/api/copies/bringback',{path:r.dataset.path});if(j){ntoast(j.label);r.remove()}}
