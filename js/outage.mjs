import {setupLog, add, spec} from './outage-log.mjs';
import {cases, makeVerifier} from './pairs.mjs';

const $ = id => document.getElementById(id);
const button = $('verify'), message = $('progress');
const panels = [];
async function read(path) {
  const response = await fetch(path);
  if (!response.ok) throw Error('Could not load ' + path + '.');
  return new Uint8Array(await response.arrayBuffer());
}
async function init() {
  setupLog();
  const task = (await cases(read)).T01;
  $('prompt').textContent = task.prompt;
  for (const [title, , arm] of spec) {
    const source = add($('code'), 'div');
    add(source, 'strong', title);
    add(source, 'pre', task[arm].text.split('```python')[1].split('```')[0].trim());
    const card = add($('pair'), 'div', '', 'run');
    add(card, 'strong', title);
    add(card, 'code', task[arm].id, 'rid');
    panels.push({arm, title, proof:add(card,'small','Unchecked'), bound:add(card,'strong')});
  }
  let verify;
  button.onclick = async () => {
    button.disabled = true;
    message.textContent = 'Loading proofs and starting the local verifiers…';
    for (const panel of panels) {
      panel.proof.textContent = 'Waiting';
      panel.bound.textContent = '';
    }
    try {
      verify ??= await makeVerifier(read);
      for (const {arm,title,proof,bound} of panels) {
        message.textContent = 'Checking ' + title + ' against its signed delivery…';
        proof.textContent = 'Checking…';
        const result = await verify('T01',arm);
        proof.textContent = 'Signature and proofs verified';
        bound.textContent = (result.over ? 'Over limit' : 'Within limit') + ' · Grade ' + result.grade;
        bound.className = result.over ? 'bad' : 'good';
      }
      message.textContent = 'Both records verified locally. Only the original met the audit limit.';
      button.textContent = 'Verify again';
    } catch (error) {
      for (const panel of panels) if (!panel.bound.textContent) panel.proof.textContent = 'Incomplete';
      message.textContent = 'Could not complete both checks. ' + error.message;
      button.textContent = 'Retry verification';
    } finally {
      button.disabled = false;
    }
  };
  button.disabled = false;
}
init().catch(error => { message.textContent = 'Replay unavailable. ' + error.message; });
