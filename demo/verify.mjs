// Node 22.12+ with the evidence beside this script. No network or dependencies.
import {readFile} from 'node:fs/promises';
import {makeVerifier} from './js/pairs.mjs';

async function main(){
  const ids=process.argv.slice(2);
  if(!ids.length) for(let i=1;i<=10;i++) ids.push('T'+String(i).padStart(2,'0'));
  const root=process.env.FL2_PROOFS;
  const read=async path=>{
    const proof=path.startsWith('proofs/');
    try {
      return await readFile(root && proof ? root+'/'+path.slice(7) : new URL(path,import.meta.url));
    } catch (error) {
      if (proof && error.code==='ENOENT') {
        throw new Error('Missing '+path+'. Download and extract FlashProve-Serve-replay.zip from https://github.com/s-JoL/FlashProve-Serve/releases/tag/v2.0.4 or set FL2_PROOFS to its demo/proofs directory.', {cause:error});
      }
      throw error;
    }
  };
  const verify=await makeVerifier(read);
  let refs=0,quant=0,subs=0,passing=0;
  for(const id of ids){
    for(const arm of ['reference','quantized','substitute']){
      const r=await verify(id,arm);
      console.log(id,arm,r.id,'proof VERIFIED','G',r.G,'limit',r.limit,'grade',r.grade,r.over?'OVER':'within','recorded tests',r.passed?'pass':'fail');
      if(arm==='reference') refs+=r.over;
      else if(arm==='quantized') quant+=r.over;
      else {subs+=r.over; passing+=r.over && r.passed;}
    }
  }
  console.log('Over limit on',ids.length,'tasks. Reference',refs,'4-bit',quant,'substitute',subs,'of which passed tests',passing);
  console.log('Proofs certify deviation. Arm labels and unit tests come from the experiment log.');
}
try{await main();process.exit(0);}
catch(e){console.error('Could not verify.',e.message);process.exit(1);}
