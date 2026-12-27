// Shared by the full experiment and the two standalone T06 replays.
export async function checkExample(verify, omitHidden, onChange) {
  const groups = {
    signed: ['signature', 'request', 'tokens', 'commitments', 'bill'],
    batch: ['batch', 'model'],
    private: ['scalar', 'statement', 'proof']
  };
  const passed = new Set();
  try {
    const r = await verify('T06', 'quantized', step => {
      if (step.status === 'passed') passed.add(step.id);
      for (const [name, checks] of Object.entries(groups)) {
        if (checks.every(key => passed.has(key))) onChange(name, 'passed');
      }
    }, {omitHidden});
    const {hidden_system, hidden_reasoning, visible} = r.counts;
    if (omitHidden || hidden_system !== 26 || hidden_reasoning !== 572 || visible !== 64 ||
        r.n !== 636 || r.proofBytes !== 964 || r.shared !== 10 || !r.over) {
      throw Error('The verified record differs from this example.');
    }
    return r;
  } catch (e) {
    // A failed download or any other failed check must never count as a successful omission.
    if (!omitHidden || e.verdict !== 'FAULT_OR_UNSETTLED' || e.steps?.length !== 10 ||
        !e.steps.every(x => x.id === 'proof' ? x.status === 'unsettled' : x.status === 'passed') ||
        !e.steps.some(x => x.id === 'proof')) throw e;
    onChange('private', 'missing');
    return null;
  }
}
