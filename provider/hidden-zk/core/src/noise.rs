//! FlashProve 2's Gumbel noise N(t, v) (spec/ENDS.md, section 2), in units of 2^-10 nats.

use crate::blake::{compress, start, Word};
use crate::Digest;

/// FL2's 65,536 values at temperature 256, as u16 (functions/ends/gumbel.py).
pub static TABLE: &[u8; 131_072] = include_bytes!("../table.bin");

pub fn table(i: usize) -> u32 {
    u16::from_le_bytes([TABLE[2 * i], TABLE[2 * i + 1]]).into()
}

pub fn seed_words(seed: &Digest) -> [u64; 4] {
    core::array::from_fn(|i| u64::from_le_bytes(seed[8 * i..8 * i + 8].try_into().unwrap()))
}

/// BLAKE2b-512(seed | u32 t | u32 v / 16 | the byte 64), where the counter holds t and v / 16.
#[inline(always)]
pub fn hash<W: Word>(seed: &[u64; 4], counter: W) -> [W; 8] {
    let mut h = start();
    let word = |i| match i {
        0..=3 => W::all(seed[i]),
        4 => counter,
        5 => W::all(64),
        _ => W::all(0),
    };
    compress(&mut h, word, 41, true);
    h
}

/// The entry of the table that a word of the hash picks.
#[inline(always)]
pub fn entry(word: u32) -> usize {
    let a = word.min(!word);
    let k = a.min(0x7fff_ffff - a);
    let e = 32 - k.leading_zeros();
    ((a >> 30) << 15 | e << 10 | ((u64::from(k) << 11 >> e) as u32 & 1023)) as usize
}

pub fn noise(seed: &[u64; 4], t: u32, v: u32, temperature: u32) -> u32 {
    let words = hash(seed, u64::from(t) | u64::from(v / 16) << 32);
    table(entry((words[(v % 16 / 2) as usize] >> (v % 2 * 32)) as u32)) * temperature / 256
}
