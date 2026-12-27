//! The guest's input as one file (.hzin): for each byte string a u32 length and the bytes.

use crate::{check, need, Digest, Refused, Result};

pub fn join(input: &[Vec<u8>]) -> Vec<u8> {
    let part = |x: &Vec<u8>| [&u32::try_from(x.len()).expect("a string under 4 GiB").to_le_bytes(), &x[..]].concat();
    input.iter().flat_map(part).collect()
}

pub fn split(mut file: &[u8]) -> Result<Vec<Vec<u8>>> {
    let mut input = Vec::new();
    let mut take = |n: usize| {
        let (now, later) = file.split_at_checked(n).ok_or(Refused("the input file is cut short"))?;
        file = later;
        Ok((now, later.is_empty()))
    };
    loop {
        let n = u32::from_le_bytes(take(4)?.0.try_into().unwrap());
        let (string, last) = take(n as usize)?;
        input.push(string.to_vec());
        if last {
            return Ok(input);
        }
    }
}

/// Runs the statement natively. Strings that the guest would leave unread are an error here.
pub fn run(input: &[Vec<u8>]) -> Result<Digest> {
    let mut strings = input.iter().cloned();
    let digest = check(|| strings.next().ok_or(Refused("the input ends early")))?;
    need(strings.next().is_none(), "the input has strings left over")?;
    Ok(digest)
}
