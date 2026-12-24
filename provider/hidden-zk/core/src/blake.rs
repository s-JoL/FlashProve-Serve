//! Plain BLAKE2b-512 and FlashProve 2's tagged hash (spec/MACHINE.md, section 1). A digest is the first 32 bytes.

use crate::Digest;

const IV: [u64; 8] = [
    0x6a09e667f3bcc908, 0xbb67ae8584caa73b, 0x3c6ef372fe94f82b, 0xa54ff53a5f1d36f1,
    0x510e527fade682d1, 0x9b05688c2b3e6c1f, 0x1f83d9abfb41bd6b, 0x5be0cd19137e2179,
];

/// A word of one hash, or of several side by side.
pub trait Word: Copy {
    fn all(x: u64) -> Self;
    fn add(self, other: Self) -> Self;
    fn xor(self, other: Self) -> Self;
    fn rotate<const N: u32>(self) -> Self;
}

impl Word for u64 {
    #[inline(always)]
    fn all(x: u64) -> u64 {
        x
    }
    #[inline(always)]
    fn add(self, other: u64) -> u64 {
        self.wrapping_add(other)
    }
    #[inline(always)]
    fn xor(self, other: u64) -> u64 {
        self ^ other
    }
    #[inline(always)]
    fn rotate<const N: u32>(self) -> u64 {
        self.rotate_right(N)
    }
}

/// The state ahead of the first block of an unkeyed 64-byte hash.
#[inline(always)]
pub fn start<W: Word>() -> [W; 8] {
    let mut h = IV.map(W::all);
    h[0] = W::all(IV[0] ^ 0x0101_0040);
    h
}

/// `m` gives the block's words. It is asked for constant numbers alone, so words known to be 0 cost nothing.
#[inline(always)]
pub fn compress<W: Word>(h: &mut [W; 8], m: impl Fn(usize) -> W, count: u64, last: bool) {
    let mut v = [h[0], h[1], h[2], h[3], h[4], h[5], h[6], h[7],
        W::all(IV[0]), W::all(IV[1]), W::all(IV[2]), W::all(IV[3]),
        W::all(IV[4] ^ count), W::all(IV[5]), W::all(if last { !IV[6] } else { IV[6] }), W::all(IV[7])];
    macro_rules! mix {
        ($a:literal $b:literal $c:literal $d:literal, $x:literal $y:literal) => {
            v[$a] = v[$a].add(v[$b]).add(m($x));
            v[$d] = v[$d].xor(v[$a]).rotate::<32>();
            v[$c] = v[$c].add(v[$d]);
            v[$b] = v[$b].xor(v[$c]).rotate::<24>();
            v[$a] = v[$a].add(v[$b]).add(m($y));
            v[$d] = v[$d].xor(v[$a]).rotate::<16>();
            v[$c] = v[$c].add(v[$d]);
            v[$b] = v[$b].xor(v[$c]).rotate::<63>();
        };
    }
    macro_rules! rounds {
        ($($a:literal $b:literal $c:literal $d:literal $e:literal $f:literal $g:literal $h:literal
           $i:literal $j:literal $k:literal $l:literal $m:literal $n:literal $o:literal $p:literal,)*) => {$(
            mix!(0 4 8 12, $a $b); mix!(1 5 9 13, $c $d); mix!(2 6 10 14, $e $f); mix!(3 7 11 15, $g $h);
            mix!(0 5 10 15, $i $j); mix!(1 6 11 12, $k $l); mix!(2 7 8 13, $m $n); mix!(3 4 9 14, $o $p);
        )*};
    }
    rounds! {
        0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15,
        14 10 4 8 9 15 13 6 1 12 0 2 11 7 5 3,
        11 8 12 0 5 2 15 13 10 14 3 6 7 1 9 4,
        7 9 3 1 13 12 11 14 2 6 5 10 4 0 15 8,
        9 0 5 7 2 4 10 15 14 1 11 12 6 8 3 13,
        2 12 6 10 0 11 8 3 4 13 7 5 15 14 1 9,
        12 5 1 15 14 13 4 10 0 7 6 3 9 2 8 11,
        13 11 7 14 12 1 3 9 5 0 15 4 8 6 2 10,
        6 15 14 9 11 3 0 8 12 2 13 7 1 4 10 5,
        10 2 8 4 7 6 1 5 15 11 9 14 3 12 13 0,
        0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15,
        14 10 4 8 9 15 13 6 1 12 0 2 11 7 5 3,
    }
    for i in 0..8 {
        h[i] = h[i].xor(v[i]).xor(v[i + 8]);
    }
}

/// Its alignment lets a processor without unaligned loads read words.
#[repr(align(8))]
struct Block([u8; 128]);

pub struct Blake {
    h: [u64; 8],
    block: Block,
    used: usize,
    count: u64,
}

impl Blake {
    #[allow(clippy::new_without_default)]
    pub fn new() -> Blake {
        Blake { h: start(), block: Block([0; 128]), used: 0, count: 0 }
    }

    /// The domain is padded with zeros to 16 bytes.
    pub fn named(domain: &str) -> Blake {
        let mut padded = [0; 16];
        padded[..domain.len()].copy_from_slice(domain.as_bytes());
        Blake::new().and(&padded)
    }

    pub fn and(mut self, mut bytes: &[u8]) -> Blake {
        while !bytes.is_empty() {
            if self.used == 128 {
                self.flush(false);
            }
            let (now, later) = bytes.split_at(bytes.len().min(128 - self.used));
            self.block.0[self.used..self.used + now.len()].copy_from_slice(now);
            self.used += now.len();
            bytes = later;
        }
        self
    }

    #[inline(never)]
    fn flush(&mut self, last: bool) {
        self.count += self.used as u64;
        self.used = 0;
        let block = &self.block;
        let word = |i: usize| u64::from_le_bytes(block.0[8 * i..8 * i + 8].try_into().unwrap());
        compress(&mut self.h, word, self.count, last);
    }

    pub fn end(mut self) -> Digest {
        self.block.0[self.used..].fill(0);
        self.flush(true);
        let mut digest = [0; 32];
        digest.chunks_mut(8).zip(self.h).for_each(|(bytes, word)| bytes.copy_from_slice(&word.to_le_bytes()));
        digest
    }

    /// FlashProve 2's H(bytes; tag).
    pub fn end_tagged(self, tag: u8) -> Digest {
        if (self.count + self.used as u64) % 2 == 0 { self.and(&[tag]) } else { self.and(&[0, tag + 128]) }.end()
    }
}

/// The root over a leaf at place i of n, and what is left of the path.
pub fn climb(mut node: Digest, mut i: u32, mut n: u32, mut path: &[u8]) -> Option<(Digest, &[u8])> {
    while n > 1 {
        if i | 1 < n {
            let (sibling, rest) = path.split_at_checked(32)?;
            let (left, right) = if i % 2 == 0 { (&node[..], sibling) } else { (sibling, &node[..]) };
            (node, path) = (Blake::new().and(left).and(right).end(), rest);
        }
        (i, n) = (i / 2, n.div_ceil(2));
    }
    Some((node, path))
}

/// The number is from Python: with x = bytes((i * 7 + i // 251) % 256 for i in range(1025)),
/// blake2b(b"".join(blake2b(x[:n]).digest()[:32] for n in range(1, 1026))).hexdigest()[:64]
#[test]
fn all_short_lengths_hash_as_in_python() {
    let x = Vec::from_iter((0..1025).map(|i: usize| (i * 7 + i / 251) as u8));
    let all = Vec::from_iter((1..=x.len()).flat_map(|n| Blake::new().and(&x[..n / 3]).and(&x[n / 3..n]).end()));
    let hex = String::from_iter(Blake::new().and(&all).end().map(|x| format!("{x:02x}")));
    assert_eq!(hex, "8e6b16072ac97867dbdde3c3a497a15164f6df8ef2b7825077ce3bfe39e1f5d0");
}
