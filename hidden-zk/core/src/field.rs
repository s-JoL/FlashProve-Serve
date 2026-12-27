//! FlashProve 2's field, p = 2^128 - 9 * 2^32 + 1 (spec/MACHINE.md, section 1). Elements are u128, always below p.

/// 2^128 mod p.
const C: u128 = (9 << 32) - 1;
pub const P: u128 = C.wrapping_neg();

#[inline(always)]
pub fn add(a: u128, b: u128) -> u128 {
    let (sum, over) = a.overflowing_add(b);
    if over || sum >= P { sum.wrapping_add(C) } else { sum }
}

#[inline(always)]
pub fn neg(a: u128) -> u128 {
    if a == 0 { 0 } else { P - a }
}

pub fn mul(a: u128, b: u128) -> u128 {
    let mut sum = Sum::default();
    sum.add(a, b);
    sum.value()
}

/// A sum of products that is reduced once, at its end. Column i counts 2^(64 i).
/// A term adds less than 2^97 to a column, so 2^30 terms are far from an overflow.
#[derive(Clone, Copy, Default)]
pub struct Sum([u128; 4]);

impl Sum {
    /// low + 2^64 high, both far below 2^128 if more is to be added.
    pub fn of(low: u128, high: u128) -> Sum {
        Sum([low, high, 0, 0])
    }

    #[inline(always)]
    pub fn add(&mut self, a: u128, b: u128) {
        let halves = |x: u128| [x as u64 as u128, x >> 64];
        let (a, b, column) = (halves(a), halves(b), &mut self.0);
        for (i, j) in [(0, 0), (0, 1), (1, 0), (1, 1)] {
            let x = a[i] * b[j];
            column[i + j] += x as u64 as u128;
            column[i + j + 1] += x >> 64;
        }
    }

    #[inline(always)]
    pub fn add_small(&mut self, a: u128, b: u32) {
        self.0[0] += a as u64 as u128 * b as u128;
        self.0[1] += (a >> 64) * b as u128;
    }

    #[inline(always)]
    pub fn value(self) -> u128 {
        let x = self.nearly();
        if x >= P { x - P } else { x }
    }

    /// The sum mod p, or that plus p if it is still under 2^128.
    #[inline(always)]
    pub fn nearly(self) -> u128 {
        let [a, b, c, d] = self.0;
        // y is far below 2^128, and what an overflow leaves is below y, so there is room for C.
        let plus = |x: u128, y: u128| {
            let (sum, over) = x.overflowing_add(y);
            if over { sum + C } else { sum }
        };
        let times_2_64 = |x: u128| plus(x << 64, (x >> 64) * C);
        plus(times_2_64(plus(times_2_64(plus(times_2_64(d), c)), b)), a)
    }
}

#[test]
fn agrees_with_slow_arithmetic() {
    // Doubling and adding, with nothing but add.
    let slow = |a: u128, b: u128| {
        (0..128).rev().fold(0, |x, bit| {
            let x = add(x, x);
            if b >> bit & 1 == 1 { add(x, a) } else { x }
        })
    };
    let mut edge = vec![0, 1, 2, C - 1, C, C + 1, P - 2, P - 1, u64::MAX as u128, 1 << 64, P >> 1, (P >> 1) + 1];
    let mut x = 3;
    for _ in 0..200 {
        x = slow(x, 0x9e37_79b9_7f4a_7c15_f39c_c060_5ced_c835 % P);
        edge.push(x);
    }
    let (mut sum, mut expected) = (Sum::default(), 0);
    for &a in &edge {
        assert_eq!(add(a, neg(a)), 0);
        for &b in &edge {
            assert_eq!(mul(a, b), slow(a, b), "{a} * {b}");
            sum.add(a, b);
            sum.add_small(a, b as u32);
            expected = add(expected, add(slow(a, b), slow(a, b as u32 as u128)));
        }
    }
    assert_eq!(sum.value(), expected);
}
