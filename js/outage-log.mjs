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
export const spec = [['8B reference','honest_8b','reference'],['Smaller route','swap_r1_1.5b','substitute']];
export function add(parent,tag,text='',cls=''){
  const node=document.createElement(tag);
  node.className=cls; node.textContent=text; parent.append(node);
  return node;
}
const fmt = x => JSON.stringify(x).replaceAll(',',', ');
function render(labels) {
  const input=logs[byId('scenario').value];
  byId('input').textContent=fmt(input);
  byId('status').textContent='';
  byId('outputs').replaceChildren();
  byId('after').replaceChildren();
  byId('diagnosis').hidden=true;
  byId('inspect').textContent='Check the original log →';
  byId('inspect').setAttribute('aria-expanded','false');
  labels.forEach((title,index)=>{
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
      ? 'The second function sorted a copy of the list but reused the original rows. Extending the merged interval also changed the source log.'
      : 'Nothing overlaps, so the risky assignment never runs. Try touching intervals to expose the bug.';
  });
}
export function setupLog(labels = spec.map(([title]) => title)){
  const scenario=byId('scenario');
  const key=location.hash.slice(1);
  const jump=()=>byId('bug').scrollIntoView();
  if(Object.hasOwn(logs,key)) scenario.value=key;
  window.onhashchange=()=>{
    const next=location.hash.slice(1);
    if(Object.hasOwn(logs,next)){ scenario.value=next; render(labels); jump(); }
  };
  scenario.onchange=()=>{
    history.replaceState(null, '', '#'+scenario.value);
    render(labels);
  };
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
  render(labels);
  if (Object.hasOwn(logs,key)) jump();
}
