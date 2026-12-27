//! The byte strings of version 2 (PROTOCOL.md, section 11). The batch block is version 1's. All integers are little endian.

use fl2hz_core::block::{bytes, system_commit, think_commit};
use fl2hz_core::field::P;
use fl2hz_core::{need, Digest, Refused, Result};

/// The first bytes of a request block, which tell the versions apart.
pub const REQUEST: &[u8] = b"FL2HZR02";

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Debug)]
pub enum Kind {
    /// The provider's system prompt.
    System = 1,
    /// The thought of an earlier turn, repeated in this turn's prompt under the commitment that it had there.
    Past = 2,
    /// The turn's own thought.
    Think = 3,
}

impl Kind {
    pub fn of(number: u32) -> Result<Kind> {
        match number {
            1 => Ok(Kind::System),
            2 => Ok(Kind::Past),
            3 => Ok(Kind::Think),
            _ => Err(Refused("a hidden span is of no known kind")),
        }
    }
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub struct Span {
    pub kind: Kind,
    pub start: u32,
    pub len: u32,
    pub commit: Digest,
}

impl Span {
    pub fn end(&self) -> u32 {
        self.start + self.len
    }
}

/// What the client knows of one turn. Tokens are kept as u32 bytes.
#[derive(Clone, PartialEq, Debug)]
pub struct Request<'a> {
    pub batch_digest: Digest,
    pub number: u32,
    /// The turn's first own row in the slot, and how many rows of earlier turns it shares.
    pub row0: u32,
    pub shared: u32,
    pub lid: Digest,
    pub value: u128,
    pub scalar_public: u128,
    pub temperature: u32,
    pub seed: Digest,
    pub prompt: u32,
    pub reply: u32,
    pub spans: Vec<Span>,
    pub public_tokens: &'a [u8],
    pub context: Digest,
}

/// A hidden text. A proof opens it once, whatever turns hold it.
pub struct Text<'a> {
    pub system: bool,
    pub tokens: &'a [u8],
    pub commit: Digest,
}

/// What the provider keeps to itself of one turn: FL2's receipt and, for each hidden span, the place of its text.
#[derive(Clone, PartialEq, Debug)]
pub struct Secret<'a> {
    pub name: Digest,
    pub salt: [u8; 40],
    pub mask: u128,
    pub blind: [u8; 60],
    pub texts: &'a [u8],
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

    fn tokens(&mut self) -> Result<&'a [u8]> {
        let n = self.u32()? as usize;
        self.take(n.checked_mul(4).ok_or(Refused("a block is cut short"))?)
    }

    fn end(&self) -> Result<()> {
        need(self.0.is_empty(), "a block has bytes left over")
    }
}

fn tokens(bytes: &[u8]) -> Vec<u8> {
    let count = u32::try_from(bytes.len() / 4).expect("a list under 2^32");
    [&count.to_le_bytes(), bytes].concat()
}

impl<'a> Request<'a> {
    pub fn decode(block: &'a [u8]) -> Result<Request<'a>> {
        let mut x = Reader(block);
        need(x.take(8)? == REQUEST, "this is no request block of version 2")?;
        let request = Request {
            batch_digest: x.bytes()?,
            number: x.u32()?,
            row0: x.u32()?,
            shared: x.u32()?,
            lid: x.bytes()?,
            value: x.element()?,
            scalar_public: x.element()?,
            temperature: x.u32()?,
            seed: x.bytes()?,
            prompt: x.u32()?,
            reply: x.u32()?,
            spans: (0..x.u32()?)
                .map(|_| Ok(Span { kind: Kind::of(x.u32()?)?, start: x.u32()?, len: x.u32()?, commit: x.bytes()? }))
                .collect::<Result<_>>()?,
            public_tokens: x.tokens()?,
            context: x.bytes()?,
        };
        x.end()?;
        Ok(request)
    }

    pub fn encode(&self) -> Vec<u8> {
        let span = |x: &Span| [&bytes(&[x.kind as u32, x.start, x.len])[..], &x.commit].concat();
        [
            REQUEST, &self.batch_digest, &bytes(&[self.number, self.row0, self.shared]), &self.lid,
            &self.value.to_le_bytes(), &self.scalar_public.to_le_bytes(), &self.temperature.to_le_bytes(), &self.seed,
            &bytes(&[self.prompt, self.reply, self.spans.len() as u32]), &self.spans.iter().flat_map(span).collect::<Vec<_>>(),
            &tokens(self.public_tokens), &self.context,
        ].concat()
    }

    /// The public tokens ahead of each hidden span, and those behind the last one. Checks where the spans lie.
    pub fn runs(&self) -> Result<Vec<&'a [u8]>> {
        need(self.prompt > 0 && self.reply > 0, "the prompt or the reply is empty")?;
        need(!self.spans.is_empty(), "nothing is hidden")?;
        let rises = |x: &[Span]| x[0].kind < x[1].kind || x[0].kind == Kind::Past && x[1].kind == Kind::Past;
        need(self.spans.windows(2).all(rises), "the hidden spans are of wrong kinds")?;
        let n = self.prompt.checked_add(self.reply).ok_or(Refused("the request is too long"))?;
        // The first token is public.
        let (mut end, mut hidden) = (1, 0);
        for span in &self.spans {
            let (least, most) = if span.kind == Kind::Think { (self.prompt.max(end), n) } else { (end, self.prompt) };
            let fits = span.len > 0 && span.start >= least && span.start.checked_add(span.len).is_some_and(|x| x <= most);
            need(fits, "a hidden span is misplaced")?;
            (end, hidden) = (span.end(), hidden + span.len);
        }
        need(self.public_tokens.len() as u64 == 4 * u64::from(n - hidden), "the number of public tokens is wrong")?;
        let (mut runs, mut rest, mut at) = (Vec::with_capacity(self.spans.len() + 1), self.public_tokens, 0);
        for span in &self.spans {
            let (ahead, later) = rest.split_at(4 * (span.start - at) as usize);
            runs.push(ahead);
            (rest, at) = (later, span.end());
        }
        runs.push(rest);
        Ok(runs)
    }
}

impl<'a> Text<'a> {
    pub fn decode(block: &'a [u8]) -> Result<Text<'a>> {
        let mut x = Reader(block);
        let (kind, salt, tokens) = (x.u32()?, x.bytes()?, x.tokens()?);
        x.end()?;
        need((kind == 1 || kind == 3) && !tokens.is_empty(), "a hidden text is malformed")?;
        let system = kind == 1;
        let commit = if system { system_commit(&salt, tokens) } else { think_commit(&salt, tokens) };
        Ok(Text { system, tokens, commit })
    }

    pub fn encode(system: bool, salt: &Digest, text: &[u8]) -> Vec<u8> {
        [&[if system { 1 } else { 3 }, 0, 0, 0][..], salt, &tokens(text)].concat()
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
            texts: x.tokens()?,
            path: x.0,
        })
    }

    pub fn encode(&self) -> Vec<u8> {
        [&self.name[..], &self.salt, &self.mask.to_le_bytes(), &self.blind, &tokens(self.texts), self.path].concat()
    }
}
