// Only the pinned DeepSeek-R1-Distill-Llama-8B plain-text chat template is supported.
// For the prompt, re-encode. For the answer, consume the original byte boundaries.
// Retokenizing the answer would lose information about the sampled tokens.
const enc = new TextEncoder();
const symbols = Array.from({length:256}, (_,i)=>i);
let extra = 256;
const alphabet = symbols.map(i => String.fromCodePoint(
  (i>=33 && i<=126)||(i>=161 && i<=172)||i>=174 ? i : extra++));
const spell = bytes => Array.from(bytes, b => alphabet[b]).join("");
const split = /'s|'t|'re|'ve|'m|'ll|'d|[^\r\n\p{L}\p{N}]?\p{L}+|\p{N}{1,3}| ?[^\s\p{L}\p{N}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+/giu;
let cached;
export function tokenizer(raw) {
  if(cached?.raw===raw) return cached;
  const doc = JSON.parse(new TextDecoder().decode(raw));
  if(doc.model.type!=="BPE" || doc.decoder.type!=="ByteLevel") throw Error("Unsupported vocabulary");
  const vocab = doc.model.vocab;
  const control = new Map(doc.added_tokens.map(x=>[x.id,x.content]));
  const ranks = new Map(doc.model.merges.map((x,i)=>[x,i]));
  function piece(bytes) {
    const word=spell(bytes);
    return Object.hasOwn(vocab,word) && !control.has(vocab[word]) ? vocab[word] : undefined;
  }
  function encode(part) {
    const bytes=enc.encode(part);
    const whole=piece(bytes);
    if(doc.model.ignore_merges && whole!==undefined)return [whole];
    const pieces = [...spell(bytes)];
    while(pieces.length>1) {
      let best=Infinity, index=-1;
      for(let i=0;i<pieces.length-1;i++){
        const rank=ranks.get(pieces[i]+" "+pieces[i+1]);
        if(rank<best){best=rank;index=i;}
      }
      if(index===-1) break;
      pieces.splice(index,2,pieces[index]+pieces[index+1]);
    }
    return pieces.map(x=>vocab[x]);
  }
  // Added tokens are recognized before ByteLevel splitting, even inside a quoted document.
  const specials=doc.added_tokens.filter(x=>x.content.length).sort((a,b)=>b.content.length-a.content.length);
  const escaped=word=>Array.from(word,ch=>"\\u{"+ch.codePointAt(0).toString(16)+"}").join("");
  const added=new RegExp("("+specials.map(x=>escaped(x.content)).join("|")+")","gu");
  const byText=new Map(specials.map(x=>[x.content,x]));
  function wordsIn(content) {
    return content.split(added).flatMap((part,i)=>{
      if(i%2){
        const x=byText.get(part);
        if(x.single_word||x.lstrip||x.rstrip||x.normalized)throw Error("Unsupported added token");
        return [x.id];
      }
      const words=part.match(split)??[];
      if(words.join("")!==part||words.some(x=>x.length>1024))throw Error("Unsupported prompt");
      return words.flatMap(encode);
    });
  }
  function prompt(messages) {
    if(messages.length%2!==1)throw Error("Expected a final user message");
    const ids=[128000];
    messages.forEach(({role,content},i)=>{
      if(role!==(i%2?"assistant":"user"))throw Error("Unrecognized chat role");
      ids.push(i%2?128012:128011,...wordsIn(content));
      if(i%2)ids.push(128001);
    });
    return [...ids,128012,128013,198];
  }
  function rebuild(text,frames,require) {
    const bytes=enc.encode(text);
    let offset=0;
    const ids=frames.map(n=>{
      require(Number.isInteger(n)&&n!==0,"Invalid byte frame");
      if(n<0) {
        const id=-n-1;
        require(control.has(id),"Unreported text token");
        return id;
      }
      const id=piece(bytes.subarray(offset,offset+n));
      require(id!==undefined && offset+n<=bytes.length,"Reply differs at byte "+offset);
      offset+=n;
      return id;
    });
    require(offset===bytes.length,"Reply length differs from the recorded frames");
    return ids;
  }
  let dictionary;
  function render(ids) {
    if(!dictionary){
      dictionary=[];
      for(const [piece,id] of Object.entries(vocab))dictionary[id]=piece;
    }
    const bytes=[];
    for(const id of ids){
      if(!Number.isSafeInteger(id)||dictionary[id]===undefined)throw Error("Unrecognized ordinary token");
      for(const symbol of dictionary[id]){
        const value=alphabet.indexOf(symbol);
        if(value===-1)throw Error("Unrecognized vocabulary byte");
        bytes.push(value);
      }
    }
    const rawBytes=new Uint8Array(bytes);
    try{return new TextDecoder("utf-8",{fatal:true}).decode(rawBytes);}
    catch{return "bytes "+bytes.map(x=>x.toString(16).padStart(2,"0")).join(" ");}
  }
  cached={raw,prompt,rebuild,render};
  return cached;
}
