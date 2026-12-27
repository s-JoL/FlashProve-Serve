//! Check the same 14-turn fixture as client/tests/test_nested.py, without a zkVM.
use fl2hz_core::input::split;
use fl2hz_nested_core::run;

const INPUT: &[u8] = include_bytes!("../../../../client/tests/data/fl2_toy_nested.hzin");

#[test]
fn matches_client_commitment() {
    let digest = run(&split(INPUT).unwrap()).unwrap();
    let hex: String = digest.iter().map(|byte| format!("{byte:02x}")).collect();
    assert_eq!(hex, "763b809c4042aff5da24f37c792db7bac88781cc0c610c5fde0f51930b1c321b");
}

#[test]
fn refuses_missing_turn_and_altered_opening() {
    let mut parts = split(INPUT).unwrap();
    parts.pop();
    assert!(run(&parts).is_err());

    let mut parts = split(INPUT).unwrap();
    // The first shared text starts with its kind, followed by the salt.
    parts[1][4] ^= 1;
    assert!(run(&parts).is_err());
}
