//! The byte strings of PROTOCOL.md, sections 3 and 4. All integers are little endian.

use crate::blake::Blake;
use crate::field::P;
use crate::{need, Digest, Refused, Result};

const BATCH: &[u8] = b"FL2HZB01";
const REQUEST: &[u8] = b"FL2HZR01";

/// What the requests of one input line of an FL2 batch share.
#[derive(Clone, PartialEq, Debug, Default)]
pub struct Batch {
    pub count: u32,
    pub root: Digest,
    /// k2, k3 and k6: the coins of a row's token, its next token and its sum over the vocabulary.
    pub k: [u128; 3],
    pub vocabulary: u32,
    pub rh: Vec<u128>,
    pub rl: Vec<u128>,
    pub wh: Vec<u128>,
    pub wl: Vec<u128>,
    pub forbidden_sys: Vec<u32>,
    pub forbidden_think: Vec<u32>,
}

/// What the client knows of its request. Tokens are kept as u32 bytes.
#[derive(Clone, PartialEq, Debug, Default)]
pub struct Request<'a> {
    pub batch_digest: Digest,
    pub number: u32,
    pub row0: u32,
    pub lid: Digest,
    pub value: u128,
    pub scalar_public: u128,
    pub temperature: u32,
    pub seed: Digest,
    pub prompt: u32,
    pub reply: u32,
    pub sys_start: u32,
    pub sys_len: u32,
    pub think_start: u32,
    pub think_len: u32,
    pub public_tokens: &'a [u8],
    pub sys_commit: Digest,
    pub stream_commit: Digest,
    pub context: Digest,
}

/// What the provider keeps to itself: FL2's receipt, the salts and the hidden tokens.
#[derive(Clone, PartialEq, Debug)]
pub struct Secret<'a> {
    pub name: Digest,
    pub salt: [u8; 40],
    pub mask: u128,
    pub blind: [u8; 60],
    pub sys_salt: Digest,
    pub think_salt: Digest,
    pub sys: &'a [u8],
    pub think: &'a [u8],
    pub path: &'a [u8],
}

struct Reader<'a>(&'a [u8]);

impl<'a> Reader<'a> {
    fn take(&mut self, n: usize) -> Result<&'a [u8]> {
        let (now, later) = self.0.split_at_checked(n).ok_or(Refused("a block is cut short"))?;
        self.0 = later;
        Ok(now)
    }

    fn bytes<const N: usize>(&mut self) -> Result<[u8; N]> {
        Ok(self.take(N)?.try_into().unwrap())
    }

    fn u32(&mut self) -> Result<u32> {
        self.bytes().map(u32::from_le_bytes)
    }

    fn element(&mut self) -> Result<u128> {
        let x = u128::from_le_bytes(self.bytes()?);
        need(x < P, "a field element is not reduced")?;
        Ok(x)
    }

    fn items(&mut self, size: usize) -> Result<&'a [u8]> {
        let n = self.u32()? as usize;
        self.take(n.checked_mul(size).ok_or(Refused("a block is cut short"))?)
    }

    fn elements(&mut self) -> Result<Vec<u128>> {
        let mut items = Reader(self.items(16)?);
        (0..items.0.len() / 16).map(|_| items.element()).collect()
    }

    fn end(&self) -> Result<()> {
        need(self.0.is_empty(), "a block has bytes left over")
    }
}

#[inline(always)]
pub fn words(bytes: &[u8]) -> impl ExactSizeIterator<Item = u32> + '_ {
    bytes.chunks_exact(4).map(|x| u32::from_le_bytes(x.try_into().unwrap()))
}

pub fn bytes(words: &[u32]) -> Vec<u8> {
    words.iter().flat_map(|x| x.to_le_bytes()).collect()
}

fn length(items: usize) -> [u8; 4] {
    u32::try_from(items).expect("a list under 2^32").to_le_bytes()
}

fn elements(list: &[u128]) -> Vec<u8> {
    length(list.len()).into_iter().chain(list.iter().flat_map(|x| x.to_le_bytes())).collect()
}

fn tokens(bytes: &[u8]) -> Vec<u8> {
    [&length(bytes.len() / 4), bytes].concat()
}

impl Batch {
    pub fn decode(block: &[u8]) -> Result<Batch> {
        let mut x = Reader(block);
        need(x.take(8)? == BATCH, "this is no batch block of version 1")?;
        let batch = Batch {
            count: x.u32()?,
            root: x.bytes()?,
            k: [x.element()?, x.element()?, x.element()?],
            vocabulary: x.u32()?,
            rh: x.elements()?,
            rl: x.elements()?,
            wh: x.elements()?,
            wl: x.elements()?,
            forbidden_sys: words(x.items(4)?).collect(),
            forbidden_think: words(x.items(4)?).collect(),
        };
        x.end()?;
        need(batch.rl.len() == 32 && !batch.wl.is_empty(), "the weights are of a wrong size")?;
        let covered = batch.wh.len() as u64 * batch.wl.len() as u64;
        need(u64::from(batch.vocabulary) <= covered, "the weights do not cover the vocabulary")?;
        let rises = |list: &[u32]| list.windows(2).all(|x| x[0] < x[1]);
        need(rises(&batch.forbidden_sys) && rises(&batch.forbidden_think), "a list of forbidden tokens does not rise")?;
        Ok(batch)
    }

    pub fn encode(&self) -> Vec<u8> {
        let [k2, k3, k6] = self.k.map(u128::to_le_bytes);
        let forbidden = [&self.forbidden_sys, &self.forbidden_think].map(|list| tokens(&bytes(list)));
        [
            BATCH, &self.count.to_le_bytes(), &self.root, &k2, &k3, &k6, &self.vocabulary.to_le_bytes(),
            &elements(&self.rh), &elements(&self.rl), &elements(&self.wh), &elements(&self.wl),
            &forbidden[0], &forbidden[1],
        ].concat()
    }
}

impl<'a> Request<'a> {
    pub fn decode(block: &'a [u8]) -> Result<Request<'a>> {
        let mut x = Reader(block);
        need(x.take(8)? == REQUEST, "this is no request block of version 1")?;
        let request = Request {
            batch_digest: x.bytes()?,
            number: x.u32()?,
            row0: x.u32()?,
            lid: x.bytes()?,
            value: x.element()?,
            scalar_public: x.element()?,
            temperature: x.u32()?,
            seed: x.bytes()?,
            prompt: x.u32()?,
            reply: x.u32()?,
            sys_start: x.u32()?,
            sys_len: x.u32()?,
            think_start: x.u32()?,
            think_len: x.u32()?,
            public_tokens: x.items(4)?,
            sys_commit: x.bytes()?,
            stream_commit: x.bytes()?,
            context: x.bytes()?,
        };
        x.end()?;
        Ok(request)
    }

    pub fn encode(&self) -> Vec<u8> {
        let numbers = [self.prompt, self.reply, self.sys_start, self.sys_len, self.think_start, self.think_len];
        [
            REQUEST, &self.batch_digest, &self.number.to_le_bytes(), &self.row0.to_le_bytes(), &self.lid,
            &self.value.to_le_bytes(), &self.scalar_public.to_le_bytes(), &self.temperature.to_le_bytes(), &self.seed,
            &bytes(&numbers), &tokens(self.public_tokens), &self.sys_commit, &self.stream_commit, &self.context,
        ].concat()
    }

    /// The public tokens in four runs: the prompt ahead of the hidden system prompt and behind it, then the reply
    /// ahead of the hidden reasoning and behind it. Checks that the spans lie as in PROTOCOL.md, section 1.
    pub fn runs(&self) -> Result<[&'a [u8]; 4]> {
        let [p, r, a, m, b, l] =
            [self.prompt, self.reply, self.sys_start, self.sys_len, self.think_start, self.think_len].map(u64::from);
        need(p > 0 && r > 0, "the prompt or the reply is empty")?;
        need(m + l > 0, "nothing is hidden")?;
        need(if m == 0 { a == 0 } else { a > 0 && a + m <= p }, "the hidden system prompt lies outside the prompt")?;
        need(if l == 0 { b == 0 } else { p <= b && b + l <= p + r }, "the hidden reasoning lies outside the reply")?;
        need(self.public_tokens.len() as u64 == 4 * (p + r - m - l), "the number of public tokens is wrong")?;
        let ahead = if l == 0 { 0 } else { b - p };
        let (prompt, reply) = self.public_tokens.split_at(4 * (p - m) as usize);
        let (prompt, reply) = (prompt.split_at(4 * a as usize), reply.split_at(4 * ahead as usize));
        Ok([prompt.0, prompt.1, reply.0, reply.1])
    }
}

impl<'a> Secret<'a> {
    pub fn decode(block: &'a [u8]) -> Result<Secret<'a>> {
        let mut x = Reader(block);
        Ok(Secret {
            name: x.bytes()?,
            salt: x.bytes()?,
            mask: x.element()?,
            blind: x.bytes()?,
            sys_salt: x.bytes()?,
            think_salt: x.bytes()?,
            sys: x.items(4)?,
            think: x.items(4)?,
            path: x.0,
        })
    }

    pub fn encode(&self) -> Vec<u8> {
        let mask = self.mask.to_le_bytes();
        let head: [&[u8]; 6] = [&self.name, &self.salt, &mask, &self.blind, &self.sys_salt, &self.think_salt];
        [&head.concat(), &tokens(self.sys)[..], &tokens(self.think), self.path].concat()
    }
}

pub fn batch_digest(block: &[u8]) -> Digest {
    Blake::named("fl2serve.coins").and(block).end()
}

pub fn request_digest(block: &[u8]) -> Digest {
    Blake::named("fl2serve.request").and(block).end()
}

/// What the guest commits: the digests of all requests of the proof, in their order.
pub fn proof_digest(requests: &[Digest]) -> Digest {
    let named = Blake::named("fl2serve.proof").and(&length(requests.len()));
    requests.iter().fold(named, |hash, digest| hash.and(digest)).end()
}

pub fn system_commit(salt: &Digest, tokens: &[u8]) -> Digest {
    Blake::named("fl2serve.system").and(salt).and(&length(tokens.len() / 4)).and(tokens).end()
}

pub fn think_commit(salt: &Digest, tokens: &[u8]) -> Digest {
    Blake::named("fl2serve.think").and(salt).and(&length(tokens.len() / 4)).and(tokens).end()
}

pub fn visible_commit(tokens: &[u8]) -> Digest {
    Blake::named("fl2serve.visible").and(&length(tokens.len() / 4)).and(tokens).end()
}
