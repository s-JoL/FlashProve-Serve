// Fixed public pins for this archived experiment. In production the customer
// obtains the signing key and reference profile independently before the call.
import {H, hex, join, signedPart, unhex, utf8, vecU32} from './wire.mjs';

const signingKey = 'b5c408f1f46b82369ccc527f8114157d0a3cc665db98052e449c75af96c87580';
const profile = '5721273a5b9119692d363501f55c7616f277e0c44ae374f96a5fa5bd93168214';
const tableHash = 'b47292cfc8d10c0755355de6537761909ec286e4bfeb8d9c4e1903022193d230';
const sha256 = async bytes => hex(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)));

// Only the request, receipt and visible tokens. FlashProve 2 grades are separate offline results.
export async function checkReceipt({receipt:r, body, tokens}, sample, prompt, tableBytes) {
  if (!globalThis.crypto?.subtle) throw Error('Open over HTTPS or localhost to use WebCrypto.');
  if (await sha256(tableBytes) !== tableHash) throw Error('Unexpected token table.');
  const pieces = JSON.parse(new TextDecoder().decode(tableBytes));
  const key = await crypto.subtle.importKey('raw', unhex(signingKey), 'Ed25519', false, ['verify']);
  if (!await crypto.subtle.verify('Ed25519', key, unhex(r.sig), join(utf8('fl2serve.stage1\0'), signedPart(r))))
    throw Error('Invalid receipt signature.');
  if (r.profile_sha256 !== profile || r.req_id !== sample.req_id || r.reply_len !== sample.reply_tokens)
    throw Error('Receipt does not match this profile or request.');
  if (await sha256(utf8(body)) !== r.request_sha256 || JSON.parse(body).messages[0].content !== prompt)
    throw Error('Request differs from the signed request.');
  if (H('fl2serve.visible',vecU32(tokens)) !== r.visible_commit || tokens.length !== r.usage.visible)
    throw Error('Visible token IDs differ from the signed reply.');
  // The two boundary controls have no rendered bytes. The saved sample omits
  // the two leading newlines present in both original streams.
  const raw = join(...tokens.map(id => unhex(pieces[id])));
  if (new TextDecoder('utf-8',{fatal:true}).decode(raw) !== '\n\n'+sample.visible)
    throw Error('Answer text differs from the signed reply.');
  return r.req_id;
}
