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
  const labels = ['Reply A', 'Reply B'];
  setupLog(labels);
  const task = (await cases(read)).T01;
  $('prompt').textContent = task.prompt;
  for (const [index, [route, , arm]] of spec.entries()) {
    const title = labels[index];
    const source = add($('code'), 'div');
    add(source, 'strong', title);
    add(source, 'pre', task[arm].text.split('```python')[1].split('```')[0].trim());
    const card = add($('pair'), 'div', '', 'run');
    const heading = add(card, 'strong', title);
    add(card, 'code', task[arm].id, 'rid');
    panels.push({arm, title, heading, route, proof:add(card,'small','Unchecked'), bound:add(card,'strong')});
  }
  let verify;
  button.onclick = async () => {
    button.disabled = true;
    message.textContent = 'Loading proofs and starting the local verifiers…';
    for (const panel of panels) {
      panel.heading.textContent = panel.title;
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
      for (const panel of panels) panel.heading.textContent = panel.title + ' · ' + panel.route;
      message.textContent = 'Both records verified locally. Only A met the limit. The experiment log reveals the switch to a smaller model for B. The proofs alone cannot identify the route.';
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
