//! The module's three functions. Memory: alloc(n) gives n bytes, which call(at, n) takes as JSON text and frees. It
//! returns the place of a u32 length and that much JSON text, which stays until the next call.

use serde_json::json;

static mut ANSWER: Vec<u8> = Vec::new();

#[no_mangle]
pub extern "C" fn fl2hz_alloc(n: usize) -> *mut u8 {
    Box::into_raw(vec![0u8; n].into_boxed_slice()) as *mut u8
}

/// # Safety
/// `at` and `n` are those of one fl2hz_alloc, not yet used. The module has one thread.
#[no_mangle]
pub unsafe extern "C" fn fl2hz_call(at: *mut u8, n: usize) -> *const u8 {
    let input = Box::from_raw(std::ptr::slice_from_raw_parts_mut(at, n));
    let answer = match serde_json::from_slice(&input) {
        Ok(input) => crate::call(&input),
        Err(why) => json!({"verdict": "FAULT", "reason": format!("the input is no JSON: {why}")}),
    };
    let text = answer.to_string();
    let answer = &mut *std::ptr::addr_of_mut!(ANSWER);
    *answer = [&(text.len() as u32).to_le_bytes(), text.as_bytes()].concat();
    answer.as_ptr()
}
