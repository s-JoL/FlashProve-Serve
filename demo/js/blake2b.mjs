// BLAKE2b-512 without a key (RFC 7693), on 32-bit halves. FlashProve 2 and the wire protocol use its first 32 bytes.

const IV = new Uint32Array([
  0xf3bcc908, 0x6a09e667, 0x84caa73b, 0xbb67ae85, 0xfe94f82b, 0x3c6ef372, 0x5f1d36f1, 0xa54ff53a,
  0xade682d1, 0x510e527f, 0x2b3e6c1f, 0x9b05688c, 0xfb41bd6b, 0x1f83d9ab, 0x137e2179, 0x5be0cd19,
]);
const SIGMA = [
  "0123456789abcdef", "ea489fd61c02b753", "b8c052fdae367194", "7931dcbe265a40f8", "905724afe1bc683d", "2c6a0b834d75fe19",
  "c51fed4a0763928b", "db7ec13950f4862a", "6fe9b308c2d714a5", "a2847615fb9e3cd0", "0123456789abcdef", "ea489fd61c02b753",
].map((row) => Uint8Array.from(row, (digit) => 2 * parseInt(digit, 16)));
const MIXES = [[0, 4, 8, 12], [1, 5, 9, 13], [2, 6, 10, 14], [3, 7, 11, 15], [0, 5, 10, 15], [1, 6, 11, 12], [2, 7, 8, 13], [3, 4, 9, 14]]
  .map((places) => places.map((place) => 2 * place));

const v = new Uint32Array(32);
const m = new Uint32Array(32);

function add(a, low, high) {
  const sum = v[a] + low;
  v[a] = sum;
  v[a + 1] += high + (sum > 0xffffffff ? 1 : 0);
}

// v[a] = (v[a] ^ v[b]) rotated right by n bits, n < 32, or by n - 32 with the halves swapped.
function turn(a, b, n) {
  let low = v[a] ^ v[b], high = v[a + 1] ^ v[b + 1];
  if (n >= 32) [low, high, n] = [high, low, n - 32];
  v[a] = n ? (low >>> n) | (high << (32 - n)) : low;
  v[a + 1] = n ? (high >>> n) | (low << (32 - n)) : high;
}

function compress(h, block, length, last) {
  for (let i = 0; i < 32; i++) m[i] = block.getUint32(4 * i, true);
  v.set(h);
  v.set(IV, 16);
  v[24] ^= length;
  v[25] ^= Math.floor(length / 2 ** 32);
  if (last) {
    v[28] = ~v[28];
    v[29] = ~v[29];
  }
  for (const row of SIGMA) {
    for (let i = 0; i < 8; i++) {
      const [a, b, c, d] = MIXES[i], x = row[2 * i], y = row[2 * i + 1];
      add(a, v[b], v[b + 1]);
      add(a, m[x], m[x + 1]);
      turn(d, a, 32);
      add(c, v[d], v[d + 1]);
      turn(b, c, 24);
      add(a, v[b], v[b + 1]);
      add(a, m[y], m[y + 1]);
      turn(d, a, 16);
      add(c, v[d], v[d + 1]);
      turn(b, c, 63);
    }
  }
  for (let i = 0; i < 16; i++) h[i] ^= v[i] ^ v[i + 16];
}

export function blake2b512(bytes) {
  const h = IV.slice();
  h[0] ^= 0x01010040;
  const blocks = Math.max(1, Math.ceil(bytes.length / 128));
  const tail = new Uint8Array(128);
  tail.set(bytes.subarray(128 * (blocks - 1)));
  for (let i = 0; i + 1 < blocks; i++) compress(h, new DataView(bytes.buffer, bytes.byteOffset + 128 * i, 128), 128 * (i + 1), false);
  compress(h, new DataView(tail.buffer), bytes.length, true);
  const out = new DataView(new ArrayBuffer(64));
  h.forEach((word, i) => out.setUint32(4 * i, word, true));
  return new Uint8Array(out.buffer);
}
