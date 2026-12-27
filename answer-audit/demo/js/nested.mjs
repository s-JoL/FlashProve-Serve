// Mirrors client/fl2serve_client/wire.py request_block_2 for these R1 chat receipts.
import {join,utf8,u32,unhex,vecU32} from "./wire.mjs";
export function nestedBlock(batchDigest,line,r,scalar) {
  const row=32*(r.number%line.spans), at=r.number-line.first;
  return join(
    utf8("FL2HZR02"),unhex(batchDigest),u32(r.number,row,32*line.depths[at]),unhex(r.lid),
    unhex(line.values[at]),unhex(scalar),u32(r.temperature),unhex(r.seed),
    u32(r.prompt_len,r.reply_len,r.spans.length),
    ...r.spans.map(s=>join(u32(s.kind,s.start,s.len),unhex(s.commit))),
    vecU32(r.public_tokens),unhex(r.context),
  );
}
