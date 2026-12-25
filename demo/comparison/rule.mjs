// Projection for the archived greedy receipts only. The offline test checks
// these strings against the pinned Rust implementation via compare_study.py.
export function wordOf({claims,prompt,tokens:n,finish,budget}){
  const [g,,e]=claims[0][1], end=finish==="stop";
  if(!n||!(end||finish==="length"&&n===budget))throw Error("Unknown ending");
  if(g===0)return "exact";
  if(end&&n===1)throw Error("Unsupported empty tape");
  if(g===2816*n)return "not passed, which accuses nobody: its score is over the limit";
  let a=1;
  while(a<=5&&g>4*Math.min(704*n,(n+128)*2**(a-1)))a++;
  if(n<64&&(end&&e!==1||prompt>1024||(n+128)*2**(a-1)>24*n))return "too short to tell";
  return end&&e!==1?"consistent, ending not confirmed":"consistent";
}
