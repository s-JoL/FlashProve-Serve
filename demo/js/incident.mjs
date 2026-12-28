import {checkReceipt} from './t01.mjs';
import {setupLog, spec, add} from './outage-log.mjs';
export {merge} from './outage-log.mjs';
const byId = id => document.getElementById(id);
async function load(name){
  const r=await fetch('data/'+name+'.json');
  if(!r.ok) throw Error(name);
  return r.json();
}
async function init(){
  setupLog();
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
