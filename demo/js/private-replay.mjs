import {makeVerifier, cases} from './pairs.mjs';
import {checkExample} from './signed-example.mjs';

const $ = id => document.getElementById(id);
const control = $('action'), status = $('message');
const removal = document.body.dataset.demo === 'remove';
const stages = ['Verify with both proofs', 'Remove Serve’s proof', 'Restore and verify'];
const states = {passed:'Passed', missing:'Missing', pending:'Checking…', idle:'Unchecked'};
let verify, phase = 0;

async function read(path) {
  const response = await fetch(path);
  if (!response.ok) throw Error('Missing replay data. Open the complete replay archive.');
  return new Uint8Array(await response.arrayBuffer());
}
function stage(name, state) {
  const node = $(name);
  node.dataset.state = state;
  node.textContent = states[state];
}
function showProgress(state) {
  for (const name of ['signed','batch','private']) stage(name, state);
}
async function check() {
  const omit = removal && phase === 1;
  control.disabled = true;
  status.textContent = omit ? 'Checking the same signed reply with the extra proof left out…' :
    'Checking the saved reply and both proof layers on this device…';
  $('panel').dataset.state = 'checking';
  showProgress('pending');
  try {
    verify ??= await makeVerifier(read);
    const result = await checkExample(verify, omit, stage);
    if (result) {
      $('panel').dataset.state = 'verified';
      status.textContent = 'Verified locally. ' + result.counts.visible + ' visible + ' +
        result.counts.hidden_reasoning + ' hidden = ' + result.n + ' reply tokens. ' +
        'The verified bound exceeds the model’s limit.';
    } else {
      $('panel').dataset.state = 'unresolved';
      status.textContent = 'Unresolved. The signature and batch proof still verify. The hidden count and this reply’s score can no longer be verified.';
    }
    if (removal) {
      $('step'+phase).textContent = result ? 'Verified' : 'Unresolved';
      if (phase === 2) $('repeat').hidden = false;
      phase++;
      control.textContent = stages[phase] ?? 'All three checks complete';
    } else control.textContent = 'Verify again';
  } catch (e) {
    $('panel').dataset.state = 'error';
    for (const id of ['signed','batch','private']) if ($(id).dataset.state === 'pending') stage(id,'idle');
    status.textContent = 'Check incomplete. ' + e.message;
    control.textContent = 'Try this check again';
  } finally {
    control.disabled = phase === 3;
  }
}
async function init() {
  const t = (await cases(read)).T06.quantized;
  $('request').textContent = t.id;
  $('answer').textContent = t.text.trim();
  if (removal) {
    $('repeat').onclick = () => {
      phase = 0;
      for (let i=0; i<3; i++) $('step'+i).textContent = '—';
      $('repeat').hidden = true;
      $('panel').dataset.state = 'idle';
      showProgress('idle');
      status.textContent = 'Ready to verify the original record again.';
      control.textContent = stages[0];
      control.disabled = false;
    };
  }
  const response = await fetch('proofs/profile/profile.json');
  if (!response.ok || !(await response.json()).id) throw Error('This copy has no proof files. Use the full replay archive.');
  control.onclick = check;
  control.disabled = false;
}
init().catch(e => { status.textContent = 'Verification unavailable. ' + e.message; });
