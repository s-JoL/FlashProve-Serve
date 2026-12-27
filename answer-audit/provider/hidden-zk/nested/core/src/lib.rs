//! FL2-HiddenZK, wire protocol version 2 (hidden-zk/PROTOCOL.md, section 11): turns of a chat that share spans, each with
//! any number of hidden spans. `check` is the statement that the SP1 guest proves, `client` the client's public half of it.
#![deny(unsafe_code)]

pub mod block;
pub mod check;
#[cfg(not(target_os = "zkvm"))]
pub mod client;

pub use block::{Kind, Request, Secret, Span, Text};
pub use check::check;

/// Runs the statement natively. Strings that the guest would leave unread are an error here.
#[cfg(not(target_os = "zkvm"))]
pub fn run(input: &[Vec<u8>]) -> fl2hz_core::Result<fl2hz_core::Digest> {
    let mut strings = input.iter().cloned();
    let digest = check(|| strings.next().ok_or(fl2hz_core::Refused("the input ends early")))?;
    fl2hz_core::need(strings.next().is_none(), "the input has strings left over")?;
    Ok(digest)
}
