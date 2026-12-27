//! A statement in parts that a test can change and put together again.

use fl2hz_core::block::batch_digest;
use fl2hz_core::check::Weights;
use fl2hz_core::client::{scalar_public, Line};
use fl2hz_core::{input, Batch, Digest, Request, Result, Secret};
use fl2hz_synth::{Instance, Plan, Shape};

/// One request with all that its proof takes. Requests borrow their tokens, so these stand apart.
#[derive(Clone)]
pub struct Statement {
    pub line: Line,
    pub batch: Batch,
    pub request: Request<'static>,
    pub public: Vec<u32>,
    pub score: [u32; 3],
    pub secret: Secret<'static>,
    pub sys: Vec<u32>,
    pub think: Vec<u32>,
    pub path: Vec<u8>,
}

pub const PLAN: Plan = Plan {
    seed: 7, vocabulary: 1000, width: 37, rows: 0, spans: 1, count: 13, guarded: true, shapes: Vec::new(), tokens: None,
};

pub fn plan(shapes: &[Shape]) -> Plan {
    Plan { shapes: shapes.to_vec(), ..PLAN }
}

fn words(bytes: &[u8]) -> Vec<u32> {
    fl2hz_core::block::words(bytes).collect()
}

impl Statement {
    pub fn of(x: &Instance, i: usize) -> Statement {
        let request = Request::decode(&x.cases[i].public).unwrap();
        let secret = Secret::decode(&x.cases[i].secret).unwrap();
        Statement {
            line: x.line.clone(),
            batch: x.batch.clone(),
            public: words(request.public_tokens),
            score: x.cases[i].score,
            sys: words(secret.sys),
            think: words(secret.think),
            path: secret.path.to_vec(),
            request: Request { public_tokens: &[], ..request },
            secret: Secret { sys: &[], think: &[], path: &[], ..secret },
        }
    }

    /// What the client does: its own coins, blocks and public scalar, whatever the provider says.
    pub fn link(&mut self) -> Result<()> {
        self.request.batch_digest = batch_digest(&self.batch.encode());
        let tokens = fl2hz_core::block::bytes(&self.public);
        let request = Request { public_tokens: &tokens, ..self.request.clone() };
        self.request.scalar_public = scalar_public(&Weights::new(self.batch.clone()), &self.line, &request, self.score)?;
        Ok(())
    }

    pub fn input(&self) -> Vec<Vec<u8>> {
        let bytes = fl2hz_core::block::bytes;
        let (public, sys, think) = (bytes(&self.public), bytes(&self.sys), bytes(&self.think));
        let request = Request { public_tokens: &public, ..self.request.clone() };
        let secret = Secret { sys: &sys, think: &think, path: &self.path, ..self.secret.clone() };
        let one = 1u32.to_le_bytes().to_vec();
        vec![one.clone(), self.batch.encode(), one, request.encode(), secret.encode()]
    }

    pub fn run(&self) -> Result<Digest> {
        input::run(&self.input())
    }
}
