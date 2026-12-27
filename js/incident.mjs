import {checkReceipt} from './t01.mjs';
// T01. Both versions sort the outer array. Only the reference copies the rows.
export function merge(log, copyRows) {
  const sorted = [...log].sort(([a,b],[c,d]) => a-c || b-d);
  const merged = [];
  for (const row of sorted) {
    const last = merged.at(-1);
    if (last && row[0] <= last[1]) last[1] = Math.max(last[1], row[1]);
    else merged.push(copyRows ? [...row] : row);
  }
  return merged;
}
const byId = id => document.getElementById(id);
const logs = {
  touching: [[1,3],[3,5]], separate: [[1,3],[4,5]],
  test: [[5,8],[1,3],[3,5],[10,12],[11,15]]
};
const spec = [['8B reference','honest_8b','reference'],['1.5B substitute','swap_r1_1.5b','substitute']];
function add(parent,tag,text='',cls=''){
  const node=document.createElement(tag);
  node.className=cls; node.textContent=text; parent.append(node);
  return node;
}
const fmt = x => JSON.stringify(x).replaceAll(',',', ');
function render() {
  const input=logs[byId('scenario').value];
  byId('input').textContent=fmt(input);
  byId('status').textContent='';
  byId('outputs').replaceChildren();
  byId('after').replaceChildren();
  byId('diagnosis').hidden=true;
  byId('inspect').textContent='Check the original log →';
  byId('inspect').setAttribute('aria-expanded','false');
  spec.forEach(([title],index)=>{
    const log=input.map(row=>[...row]);
    const output=merge(log,index===0);
    const panel=add(byId('outputs'),'div','','run');
    add(panel,'strong',title);
    add(panel,'small','Returned');
    add(panel,'code',fmt(output),'out');
    const diff=fmt(log)!==fmt(input);
    const after=add(byId('after'),'div','','run');
    add(after,'strong',diff?'Input changed':'Input unchanged',diff?'bad':'good');
    const code=add(after,'code','[');
    log.forEach(([start,end],i)=>{
      code.append((i?', ':'')+'['+start+', ');
      if(end!==input[i][1]) add(code,'mark',end);
      else code.append(String(end));
      code.append(']');
    });
    code.append(']');
    if(index===1) byId('why').textContent=diff
      ? 'The smaller model sorted a copy of the list but reused the original rows. Extending the merged interval also changed the source log.'
      : 'Nothing overlaps, so the risky assignment never runs. Try touching intervals to expose the bug.';
  });
}
async function load(name){
  const r=await fetch('data/'+name+'.json');
  if(!r.ok) throw Error(name);
  return r.json();
}
async function init(){
  const scenario=byId('scenario');
  const key=location.hash.slice(1);
  if(Object.hasOwn(logs,key)) scenario.value=key;
  window.onhashchange=()=>{
    const next=location.hash.slice(1);
    if(Object.hasOwn(logs,next)){ scenario.value=next; render(); }
  };
  scenario.onchange=render;
  byId('inspect').onclick=()=>{
    const panel=byId('diagnosis');
    panel.hidden=!panel.hidden;
    byId('inspect').textContent=panel.hidden?'Check the original log →':'Reset comparison';
    byId('inspect').setAttribute('aria-expanded',String(!panel.hidden));
    byId('status').textContent=panel.hidden?'':scenario.value==='separate'?'Both inputs intact':'One input changed';
  };
  byId('copy').onclick=async()=>{
    const url=new URL(location.href);
    url.search='';url.hash=scenario.value;
    try{await navigator.clipboard.writeText(url.href);byId('status').textContent='Link copied';}
    catch{byId('status').textContent=url.href;}
  };
  render();
  const [samples,paired]=await Promise.all([load('h800_samples'),load('paired')]);
  const task=samples.tasks.T01;
  const receiptButton=byId('verify-receipts'), change=byId('change'), result=byId('receipt-result');
  async function checkSaved(edit) {
    receiptButton.disabled=change.disabled=true;
    result.textContent='Checking the saved records…';
    result.className='';
    try {
      const [records,response]=await Promise.all([load('t01-receipts'),fetch('data/t01-pieces.json')]);
      if (!response.ok) throw Error('Token table unavailable.');
      const table=new Uint8Array(await response.arrayBuffer());
      for (const [,arm] of spec) {
        const sample={...task.arms[arm]};
        if (edit && arm==='swap_r1_1.5b') sample.visible=sample.visible.replace('sorted(intervals)','sorted(intervals.copy())');
        await checkReceipt(records[arm],sample,task.prompt,table);
      }
      result.className=edit?'bad':'good';
      result.textContent=edit?'Unexpected match.':'2/2 valid signatures. Both saved prompts and answers match their receipts. Both name the same 8B service.';
    } catch(e) {
      result.className='bad';
      result.textContent=edit && e.message==='Answer text differs from the signed reply.'
        ? 'Edit detected. The changed answer no longer matches its signed receipt. The original is untouched.'
        : 'Could not verify the records. '+e.message;
    } finally {receiptButton.disabled=change.disabled=false;}
  }
  receiptButton.onclick=()=>checkSaved(false);
  change.onclick=()=>checkSaved(true);
  receiptButton.disabled=change.disabled=false;
  byId('scores').onclick=()=>{
    const report=byId('report');
    report.hidden=!report.hidden;
    byId('scores').setAttribute('aria-expanded',String(!report.hidden));
    byId('scores').textContent=report.hidden?'Show recorded T01 scores':'Hide audit results';
  };
  byId('prompt').textContent=task.prompt;
  for(const [title,arm,field] of spec){
    const r=task.arms[arm];
    const block=add(byId('code'),'div');
    add(block,'strong',title);
    add(block,'pre',r.visible.split('```python')[1].split('```')[0].trim());
    const grade=add(byId('grades'),'div','','run');
    add(grade,'strong',title);
    add(grade,'strong',r.grade_a===6?'Above the FlashProve 2 limit':'Within the FlashProve 2 limit',r.grade_a===6?'bad':'good');
    add(grade,'small','Grade '+r.grade_a+' of 6 · G = '+r.G+' · '+r.reply_tokens+' reply tokens');
    add(grade,'code',r.req_id);
    const n=paired.rows.filter(row=>row[field]).length;
    const caption=add(byId('bars'),'div','','row');
    add(caption,'strong',title);
    add(caption,'strong',n+' / '+paired.rows.length+' passed · '+(100*n/paired.rows.length).toFixed(1)+'%');
    const strip=add(byId('bars'),'div','','strip');
    for(const row of paired.rows) add(strip,'span','',row[field]?'':'fail').title=row.task+' '+row.name;
  }
  for(const r of paired.rows){
    const tr=add(byId('pairs'),'tr');
    add(tr,'td',r.task+' '+r.name.replaceAll('_',' '));
    for(const pass of [r.reference,r.substitute]) add(tr,'td',pass?'Pass':'Fail',pass?'good':'bad');
    add(tr,'td',r.task<='T10'?'Yes':'No');
  }
}
init().catch(()=>{byId('status').textContent='Could not load the evidence. Serve the demo over HTTP and reload.';});
