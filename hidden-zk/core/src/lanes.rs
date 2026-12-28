//! Several BLAKE2b words side by side, for the client's scan of the vocabulary: with the vector instructions that the
//! build's target has (target-cpu=native, +simd128), which compilers do not find in plain loops over arrays.
#![allow(unsafe_code)]

use crate::blake::Word;
use std::mem::transmute;

#[cfg(all(target_arch = "x86_64", target_feature = "avx2"))]
mod vector {
    pub use std::arch::x86_64::{
        __m256i as Vector, _mm256_add_epi64 as add, _mm256_or_si256 as or, _mm256_slli_epi64 as left,
        _mm256_srli_epi64 as right, _mm256_xor_si256 as xor,
    };
}

#[cfg(all(target_arch = "aarch64", target_feature = "neon"))]
mod vector {
    pub use std::arch::aarch64::{
        uint64x2_t as Vector, vaddq_u64 as add, veorq_u64 as xor, vorrq_u64 as or, vshlq_n_u64 as left,
        vshrq_n_u64 as right,
    };
}

#[cfg(all(target_arch = "wasm32", target_feature = "simd128"))]
mod vector {
    pub use std::arch::wasm32::{u64x2_add as add, v128 as Vector, v128_or as or, v128_xor as xor};
    pub unsafe fn left<const N: i32>(x: Vector) -> Vector {
        std::arch::wasm32::u64x2_shl(x, N as u32)
    }
    pub unsafe fn right<const N: i32>(x: Vector) -> Vector {
        std::arch::wasm32::u64x2_shr(x, N as u32)
    }
}

#[cfg(not(any(target_feature = "avx2", target_feature = "neon", target_feature = "simd128")))]
mod vector {
    pub type Vector = u64;
    pub fn add(a: u64, b: u64) -> u64 {
        a.wrapping_add(b)
    }
    pub unsafe fn xor(a: u64, b: u64) -> u64 {
        a ^ b
    }
    pub unsafe fn or(a: u64, b: u64) -> u64 {
        a | b
    }
    pub unsafe fn left<const N: i32>(x: u64) -> u64 {
        x << N
    }
    pub unsafe fn right<const N: i32>(x: u64) -> u64 {
        x >> N
    }
}

use vector::{add, left, or, right, xor, Vector};
pub const LANES: usize = size_of::<Vector>() / 8;

#[derive(Clone, Copy)]
pub struct Lanes(Vector);

// SAFETY, here and below: the target has these instructions, or the module would not be compiled, and a vector is as
// many plain u64.
impl From<[u64; LANES]> for Lanes {
    #[inline(always)]
    fn from(x: [u64; LANES]) -> Lanes {
        Lanes(unsafe { transmute::<[u64; LANES], Vector>(x) })
    }
}

impl From<Lanes> for [u64; LANES] {
    #[inline(always)]
    fn from(x: Lanes) -> [u64; LANES] {
        unsafe { transmute::<Vector, [u64; LANES]>(x.0) }
    }
}

#[allow(unused_unsafe)]
impl Word for Lanes {
    #[inline(always)]
    fn all(x: u64) -> Lanes {
        [x; LANES].into()
    }
    #[inline(always)]
    fn add(self, other: Lanes) -> Lanes {
        Lanes(unsafe { add(self.0, other.0) })
    }
    #[inline(always)]
    fn xor(self, other: Lanes) -> Lanes {
        Lanes(unsafe { xor(self.0, other.0) })
    }
    #[inline(always)]
    fn rotate<const N: u32>(self) -> Lanes {
        let x = self.0;
        Lanes(unsafe {
            match N {
                32 => or(right::<32>(x), left::<32>(x)),
                24 => or(right::<24>(x), left::<40>(x)),
                16 => or(right::<16>(x), left::<48>(x)),
                63 => or(right::<63>(x), left::<1>(x)),
                _ => unreachable!("BLAKE2b turns by 32, 24, 16 and 63"),
            }
        })
    }
}
