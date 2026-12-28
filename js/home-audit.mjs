// Check the signed T07 fixtures on demand. Route names and test outcomes come
// from the experiment log. A proof alone never identifies the serving route.
import {cases, makeVerifier} from './pairs.mjs';

const byId = id => document.getElementById(id);
const panel = byId('pair-demo'), button = byId('check-pair'), status = byId('pair-status');
const records = [['a', 'reference'], ['b', 'substitute']];
let verify;
async function read(path) {
  const response = await fetch(path);
  if (!response.ok) throw Error('Failed to load ' + path);
  return new Uint8Array(await response.arrayBuffer());
}

async function checkPair() {
  button.disabled = true;
  panel.dataset.state = 'checking';
  status.textContent = 'Loading the local verifier…';
  for (const [id] of records) byId('result-' + id).textContent = 'Waiting';
  const done = new Map();
  try {
    verify ??= await makeVerifier(read);
    for (const [id, arm] of records) {
      const cell = byId('result-' + id);
      cell.textContent = 'Checking…';
      status.textContent = 'Checking reply ' + id.toUpperCase() + ' against the 8B reference…';
      const result = await verify('T07', arm);
      done.set(id, result);
      cell.textContent = result.over ? 'Over limit' : 'Within limit';
      cell.dataset.over = String(result.over);
    }
    panel.dataset.state = 'verified';
    const passed = [...done].filter(([, r]) => !r.over).map(([id]) => id.toUpperCase());
    status.textContent = 'Both proofs verified. ' +
      (passed.length === 1 ? 'Only ' + passed[0] + ' met the 8B limit.' :
        passed.length ? 'Both met the 8B limit.' : 'Neither met the 8B limit.') +
      ' The experiment log shows A came from 8B and B from 1.5B.';
    button.textContent = 'Check again';
  } catch (error) {
    panel.dataset.state = 'error';
    for (const [id] of records) {
      if (!done.has(id)) byId('result-' + id).textContent = 'Incomplete';
    }
    status.textContent = 'Couldn’t verify both records. Check your connection and try again.';
    button.textContent = 'Retry verification';
    console.warn(error);
  } finally {
    button.disabled = false;
  }
}

function revealSection() {
  if (location.hash === '#reproduce') byId('reproduce').open = true;
}
window.addEventListener('hashchange', revealSection);
revealSection();

async function init() {
  const task = (await cases(read)).T07;
  byId('pair-prompt').textContent = task.prompt;
  for (const [id, arm] of records) {
    const r = task[arm];
    if (!r.passed) throw Error('Unexpected test outcome for the T07 fixture');
    byId('code-' + id).textContent = r.text.split('```python')[1].split('```')[0].trim();
  }
  button.addEventListener('click', checkPair);
  button.disabled = false;
}
init().catch(error => {
  panel.dataset.state = 'error';
  status.textContent = 'The saved replies could not be loaded. Reload the page to try again.';
  console.warn(error);
});
