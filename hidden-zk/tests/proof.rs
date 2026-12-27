//! A PLONK proof of the pinned guest, made on a GPU for a synthetic request (data/proof.json says where and when): the
//! client accepts it from its own record, and no changed proof, public value, record or program key. proof_fixture.py
//! makes the file from a prover's run. EVERY_BYTE=1 changes each byte in turn (6 CPU-minutes), else each 11th.

use fl2hz::{call, hex, unhex, verify_plonk, No};
use serde_json::{json, Value};
use std::sync::atomic::{AtomicUsize, Ordering::Relaxed};

fn given() -> Value {
    serde_json::from_str(include_str!("data/proof.json")).unwrap()
}

fn proof_and_values(given: &Value) -> (Vec<u8>, Vec<u8>, String) {
    let bytes = |key: &str| unhex(given[key].as_str().unwrap()).unwrap();
    (bytes("proof"), bytes("public_values"), fl2hz::program_key())
}

fn verdict(input: &Value) -> String {
    call(input)["verdict"].as_str().unwrap().into()
}

#[test]
fn the_client_accepts_it_from_its_own_record() {
    let mut input = given();
    input["op"] = "verify".into();
    let answer = call(&input);
    assert_eq!((&answer["verdict"], &answer["public_values"]), (&json!("ACCEPT"), &input["public_values"]), "{answer}");

    for (field, change) in [("reply_len", 1), ("temperature", 1), ("think_len", -1), ("think_start", 1), ("prompt_len", 1)] {
        let mut other = input.clone();
        other["record"][field] = (input["record"][field].as_i64().unwrap() + change).into();
        assert_eq!(verdict(&other), "REJECT", "{field}");
    }
    for field in ["seed", "stream_commit", "context"] {
        let mut other = input.clone();
        other["record"][field] = hex(&[9; 32]).into();
        assert_eq!(verdict(&other), "REJECT", "{field}");
    }
    let mut other = input.clone();
    other["record"]["public_tokens"][3] = 77.into();
    assert_eq!(verdict(&other), "REJECT");
    other = input.clone();
    other["digests"].as_array_mut().unwrap().push(hex(&[9; 32]).into());
    assert_eq!(verdict(&other), "REJECT");
}

#[test]
fn no_changed_byte_verifies() {
    let (proof, values, key) = proof_and_values(&given());
    assert_eq!(verify_plonk(&proof, &values, &key), Ok(()));
    let step = if std::env::var_os("EVERY_BYTE").is_some() { 1 } else { 11 };
    let next = AtomicUsize::new(0);
    std::thread::scope(|scope| {
        for _ in 0..std::thread::available_parallelism().unwrap().get() {
            scope.spawn(|| loop {
                let at = next.fetch_add(step, Relaxed);
                let (mut proof, mut values) = (proof.clone(), values.clone());
                let Some(byte) = (if at < 964 { proof.get_mut(at) } else { values.get_mut(at - 964) }) else { return };
                *byte ^= 1 << (at % 8);
                assert!(matches!(verify_plonk(&proof, &values, &key), Err(No::Reject(_))), "byte {at}");
            });
        }
    });
    assert!(next.into_inner() >= 964 + 32);
}

#[test]
fn neither_does_another_key_or_length() {
    let (proof, values, key) = proof_and_values(&given());
    let other = key.replace("0x00ce", "0x00cf");
    assert!(matches!(verify_plonk(&proof, &values, &other), Err(No::Reject(_))));
    assert!(matches!(verify_plonk(&proof[..963], &values, &key), Err(No::Fault(_))));
    assert!(matches!(verify_plonk(&[&proof[..], &[0]].concat(), &values, &key), Err(No::Fault(_))));
    assert!(matches!(verify_plonk(&proof, &values[..31], &key), Err(No::Fault(_))));
    // Two commitments of the proof in each other's place are still points of the curve.
    let mut swapped = proof.clone();
    swapped[100..228].rotate_left(64);
    assert!(matches!(verify_plonk(&swapped, &values, &key), Err(No::Reject(_))));
}
