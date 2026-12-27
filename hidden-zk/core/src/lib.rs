//! FL2-HiddenZK, wire protocol version 1 (hidden-zk/PROTOCOL.md). `check` is the statement that the SP1 guest proves.
//! `client` is the public half of FlashProve 2's client equation, which never enters the guest.
#![deny(unsafe_code)]

pub mod blake;
pub mod block;
pub mod check;
#[cfg(not(target_os = "zkvm"))]
pub mod client;
pub mod field;
#[cfg(not(target_os = "zkvm"))]
pub mod input;
#[cfg(not(target_os = "zkvm"))]
mod lanes;
pub mod noise;

pub use block::{Batch, Request, Secret};
pub use check::check;

pub type Digest = [u8; 32];
pub type Result<T> = core::result::Result<T, Refused>;

/// Why a statement does not hold. The guest panics with it, so that no proof exists.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct Refused(pub &'static str);

impl core::fmt::Display for Refused {
    fn fmt(&self, f: &mut core::fmt::Formatter) -> core::fmt::Result {
        f.write_str(self.0)
    }
}

impl std::error::Error for Refused {}

#[inline(always)]
pub fn need(holds: bool, why: &'static str) -> Result<()> {
    if holds { Ok(()) } else { Err(Refused(why)) }
}
