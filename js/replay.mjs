import {checkExample} from './signed-example.mjs';
import {makeVerifier,limit,cases} from './pairs.mjs';
const $=id=>document.getElementById(id);
const mode=$('arm');
let arms,labels;
const task=$('task'), run=$('run-proof'), status=$('progress'), results=$('verified');
const fmt=n=>n.toLocaleString('en-US');
async function read(path){
  const r=await fetch(path);
  if(!r.ok) throw Error('Missing replay file. Open the complete replay or download the archive.');
  return new Uint8Array(await r.arrayBuffer());
}
function add(parent,tag,text='',cls=''){
  const el=document.createElement(tag);
  el.className=cls; el.textContent=text; parent.append(el);
  return el;
}
let tasks, verify, busy=false;
const outcome=r=>r.grade===6?'Over limit':'Within limit';
function renderSummary(){
  const ids=Object.keys(tasks).sort();
  if(ids.length!==10 || ids.some((id,i)=>id!=='T'+String(i+1).padStart(2,'0')))
    throw Error('Expected the ten recorded pairs T01–T10.');
  const orig=tasks.T06.reference, quant=tasks.T06.quantized;
  const block=r=>r.text.split('```python')[1].split('```')[0];
  if(block(orig)!==block(quant) || orig.text===quant.text) throw Error('T06 no longer matches the published example.');
  $('identical').textContent=block(orig).trim();
  const grid=$('same-code');
  for(const [label,r] of [['Original',orig],['4-bit',quant]]){
    add(grid,'strong',label);
    add(grid,'b',r.passed?'Passed':'Failed',r.passed?'ok':'above');
    add(grid,'b',outcome(r),r.grade===6?'above':'ok');
  }
  for (const [arm, label, link] of [['reference','Original','#ten'],['substitute','Smaller','#T07'],['quantized','4-bit','#Q06']]) {
    const n=ids.filter(id=>tasks[id][arm].grade===6).length;
    const card=add($('totals'),'a');
    card.href=link;
    add(card,'strong',label);
    add(card,'b',n+'/'+ids.length);
    add(card,'small','over limit ↗');
  }
  const sweep=$('sweep');
  add(sweep,'b','Task');
  for(const id of ids) add(sweep,'span',id.slice(1));
  for(const [arm,label] of [['reference','Original'],['quantized','4-bit'],['substitute','Smaller']]){
    add(sweep,'b',label);
    for(const id of ids){
      const r=tasks[id][arm],a=add(sweep,'a',r.grade,r.grade===6?'out':'');
      a.href='#'+(arm==='substitute'?id:'Q'+id.slice(1));
      a.title=label+' · '+id+' · '+tasks[id].name+' · Grade '+r.grade+' · Tests '+(r.passed?'passed':'failed');
      a.setAttribute('aria-label',a.title);
    }
  }
}
function render(id,arm){
  const pair=tasks[id], second=pair[arm], q=arm==='quantized';
  mode.value=arm;
  arms=['reference',arm];
  labels=['Original 8B',q?'4-bit weights':'Smaller model'];
  task.value=id;
  $('case-title').textContent=q && id==='T06'?'Same function. Different audit results.':
    q && id==='T08'?'A duplicate user slipped through.':
    (second.passed?'Both programs passed.':'One program failed.')+(second.grade===6?' One reply exceeded the limit.':' Both replies met the limit.');
  $('context').textContent=q?'Same 8B model, different weight precision. Both proofs use the original 8B reference.':'The experiment log labels the smaller route 1.5B. Both proofs use the original 8B reference.';
  $('case-desc').textContent=q && id==='T06'?'Both sort 1.2.9 before 1.10.0. The explanations and hidden reasoning lengths differ. The audit covers each full reply.':
    q && id==='T08'?'The 4-bit program listed Alice twice. It earned grade 5, the last passing grade.':
    id==='T07'?'Clamp each number to 0–10 without modifying the input.':pair.prompt.split('Put the complete')[0];
  $('question').textContent=pair.prompt;
  for (const el of [$('examples'),$('full'),results]) el.replaceChildren();
  results.hidden=true;
  arms.forEach((arm,i)=>{
    const r=pair[arm], pane=add($('examples'),'div','','run');
    add(pane,'strong',labels[i]+' · Tests '+(r.passed?'passed':'failed'),r.passed?'good':'bad');
    const lines=r.text.split('```python')[1].split('```')[0].trim().split('\n');
    add(pane,'pre',lines.slice(0,5).join('\n')+(lines.length>5?'\n… (full code below)':''));
    add(pane,'strong',outcome(r)+' · Grade '+r.grade,r.grade===6?'bad':'good');
    add(pane,'small','Recorded G '+fmt(r.G)+' / limit '+fmt(limit(r.n))+' · '+fmt(r.n)+' tokens');
    const detail=add($('full'),'div');
    add(detail,'strong',labels[i]); add(detail,'code',' '+r.id); add(detail,'pre',r.text);
  });
  run.textContent='Verify both '+id+' proofs in my browser';
  status.className='';
  status.textContent='Showing recorded results. Run the check to verify them on this device.';
}
// The lead example stays fixed on the 4-bit T06 reply. The task picker
// below controls only the two-arm comparison.
const one=$('verify-one'), omit=$('omit');
function setBusy(value){
  busy=one.disabled=omit.disabled=run.disabled=task.disabled=mode.disabled=value;
  if(!value){
    const next=selection();
    if(next && (next[0]!==task.value || next[1]!==mode.value)) render(...next);
  }
}
function finish(state,badge,description){
  if(state==='verified') one.textContent='Verify this reply';
  if(state==='unresolved') one.textContent='Restore proof and verify';
  $('coverage').dataset.state=state;
  $('coverage-state').textContent=badge;
  $('result-one').textContent=description;
}
async function verifyOriginal(omitHidden){
  setBusy(true);
  $('evidence-steps').hidden=false;
  for(const id of ['signed','batch','private']) $(id).removeAttribute('data-state');
  finish('checking','Checking…',omitHidden
    ? 'Repeating the same check with the hidden proof left out of this run.'
    : 'Loading the signed version-sorting record and verifying both proof layers on this device…');
  try{
    verify??=await makeVerifier(read);
    const r=await checkExample(verify,omitHidden,(id,state)=>$(id).dataset.state=state);
    if(!r){
      finish('unresolved','Unresolved',
        'The signature and batch proof still verify. Without Serve’s proof, you can’t verify this reply’s score or its hidden token count.');
      return;
    }
    finish('verified','Verified locally',
      'Both proof layers verified. The score covers all '+fmt(r.n)+' reply tokens, including '+r.counts.hidden_reasoning+
      ' hidden ones. The bound is '+fmt(r.G)+', above the limit of '+fmt(r.limit)+'.');
  }catch(e){
    finish('error','Check incomplete',e.message);
  }finally{setBusy(false);}
}
one.onclick=()=>verifyOriginal(false);
omit.onclick=()=>verifyOriginal(true);
run.onclick=async()=>{
  const id=task.value;
  setBusy(true);
  results.hidden=true;results.replaceChildren();status.className='';
  status.textContent='Loading the verification keys and WebAssembly…';
  try{
    verify??=await makeVerifier(read);
    for(const [i,arm] of arms.entries()){
      const label=labels[i]+' ('+(i+1)+'/2)';
      status.textContent=label+' · Loading the signed record and proof…';
      let done=0;
      const r=await verify(id,arm,step=>{
        if(step.status==='passed') status.textContent=label+' · '+(++done)+'/10 checks complete · '+step.title;
      });
      const cell=add(results,'div','','run');
      add(cell,'strong',labels[i]+' · Proof verified','good');
      add(cell,'span',outcome(r)+' · G '+fmt(r.G)+' / limit '+fmt(r.limit),r.over?'bad':'good');
      add(cell,'small',r.id);
    }
    results.hidden=false;
    status.textContent='Both proofs verified locally. The signatures, original replies, batch proofs and private proofs match. The run log supplies the model labels and test outcomes.';
    status.className='good';
  }catch(e){
    status.textContent='Verification incomplete. '+e.message;
    status.className='bad';
  }finally{
    setBusy(false);
  }
};
function selection(){
  const m=/^#([TQ])(0[1-9]|10)$/.exec(location.hash);
  return m && ['T'+m[2],m[1]==='Q'?'quantized':'substitute'];
}
async function init(){
  tasks=await cases(read);
  for(const [id,pair] of Object.entries(tasks)) task.add(new Option(id+' · '+pair.name,id));
  const fromLink=()=>{
    const args=selection();
    if(!busy && args){render(...args);$('proof').scrollIntoView();}
  };
  task.onchange=mode.onchange=()=>{
    history.replaceState(null,'','#'+(mode.value==='quantized'?'Q':'T')+task.value.slice(1));
    render(task.value,mode.value);
  };
  window.addEventListener('hashchange',fromLink);
  renderSummary();
  render('T06','quantized');fromLink();
  if(location.hash==='#split') $('split').open=true;
  const available=await fetch('proofs/profile/profile.json').then(r=>r.ok && r.json()).catch(()=>false);
  if(available?.id){
    setBusy(false);
  }else{
    one.disabled=omit.disabled=run.disabled=true;
    $('load-size').textContent='Source-only copy';
    finish('archive','Recorded only','Use the replay archive to run both checks here. The smaller source download omits the proof files.');
    $('volume').textContent='Source-only copy · proof files required';
    status.textContent='Recorded grades only. The separate replay archive includes the proof files. The outage receipt check below works in this copy.';
  }
}
init().catch(e=>status.textContent=e.message);
