//! `run_plonk` of sp1-prover 6.10.0 for a wrap proof at hand, with a local parameter directory and no download path.

use std::{
    borrow::Borrow,
    fs,
    io::{BufWriter, Write},
    os::unix::fs::OpenOptionsExt,
    path::{Path, PathBuf},
};

use anyhow::{anyhow, ensure, Context, Result};
use sha2::{Digest, Sha256};
use slop_algebra::{AbstractField, PrimeField32};
use slop_bn254::Bn254Fr;
use sp1_hypercube::{koalabears_to_bn254, SP1PcsProofOuter, SP1WrapProof};
use sp1_primitives::{SP1Field, SP1OuterGlobalContext};
use sp1_recursion_circuit::{
    machine::SP1ShapedWitnessValues,
    utils::{koalabear_bytes_to_bn254, koalabears_proof_nonce_to_bn254, words_to_bytes},
    witness::{OuterWitness, Witnessable},
};
use sp1_recursion_compiler::config::OuterConfig;
use sp1_recursion_executor::RecursionPublicValues;
use sp1_recursion_gnark_ffi::{ffi::prove_plonk_bn254, GnarkWitness};
use sp1_verifier::PlonkVerifier;

pub type WrapProof = SP1WrapProof<SP1OuterGlobalContext, SP1PcsProofOuter>;

pub const PROOF_BYTES: usize = 964;
const KEY_SHA256: &str = "5a093a2fcb46394f5cadfe55c44d4d572fad9cec7aeb38026b0278322ef07fac";

/// The verifying key of a parameter directory, if it is the pinned one.
pub fn verifying_key(parameters: &Path) -> Result<Vec<u8>> {
    let key = fs::read(parameters.join("plonk_vk.bin"))?;
    ensure!(hex::encode(Sha256::digest(&key)) == KEY_SHA256, "plonk_vk.bin is not the pinned key");
    Ok(key)
}

fn witness(wrap: &WrapProof) -> Result<OuterWitness<OuterConfig>> {
    let public: &RecursionPublicValues<SP1Field> = wrap.proof.public_values.as_slice().borrow();
    let digest: [SP1Field; 32] =
        words_to_bytes(&public.committed_value_digest).try_into().map_err(|_| anyhow!("digest length"))?;
    let exit_code = Bn254Fr::from_canonical_u32(public.exit_code.as_canonical_u32());
    let nonce = koalabears_proof_nonce_to_bn254(&public.proof_nonce);
    ensure!(exit_code == Bn254Fr::zero() && nonce == Bn254Fr::zero(), "exit code and nonce must be zero");

    let input =
        SP1ShapedWitnessValues { vks_and_proofs: vec![(wrap.vk.clone(), wrap.proof.clone())], is_complete: true };
    let mut witness = OuterWitness::default();
    input.write(&mut witness);
    witness.write_committed_values_digest(koalabear_bytes_to_bn254(&digest));
    witness.write_vkey_hash(koalabears_to_bn254(&public.sp1_vk_digest));
    witness.write_exit_code(exit_code);
    witness.write_vk_root(koalabears_to_bn254(&public.vk_root));
    witness.write_proof_nonce(nonce);
    Ok(witness)
}

/// gnark's input file. It opens the whole wrap proof, so it goes to a directory in memory, with mode 0600, and is deleted on drop.
pub struct WitnessFile(PathBuf);

impl WitnessFile {
    pub fn write(wrap: &WrapProof, path: PathBuf) -> Result<Self> {
        let file = fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(&path)?;
        let this = Self(path);
        let mut out = BufWriter::new(file);
        serde_json::to_writer(&mut out, &GnarkWitness::new(witness(wrap)?))?;
        out.flush()?;
        Ok(this)
    }

    pub fn keep(self) {
        std::mem::forget(self);
    }
}

impl Drop for WitnessFile {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}

/// The 964 bytes that SP1's verifiers take: four bytes of the key's hash, then the public inputs and the proof.
pub fn prove(wrap: &WrapProof, parameters: &Path, private: &Path) -> Result<Vec<u8>> {
    let witness = WitnessFile::write(wrap, private.join("witness.json"))?;
    let (directory, path) = (parameters.to_str().context("path")?, witness.0.to_str().context("path")?);
    let proof = prove_plonk_bn254(directory, path);
    drop(witness);
    let bytes = [hex::decode(&KEY_SHA256[..8])?, hex::decode(&proof.encoded_proof)?].concat();
    ensure!(bytes.len() == PROOF_BYTES, "{} proof bytes", bytes.len());
    Ok(bytes)
}

/// SP1's verifier in pure Rust, which shares no code with the gnark prover.
pub fn verify(proof: &[u8], public_values: &[u8], program_key: &str, plonk_key: &[u8]) -> Result<()> {
    ensure!(proof.len() == PROOF_BYTES, "{} proof bytes", proof.len());
    PlonkVerifier::verify(proof, public_values, program_key, plonk_key).map_err(|error| anyhow!("{error}"))
}
