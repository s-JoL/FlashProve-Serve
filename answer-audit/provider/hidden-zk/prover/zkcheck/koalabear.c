// Inverses in KoalaBear and in its extension x^4 = 3, which the prover takes from Rust.
#include <stdint.h>
#define P 2130706433ULL

static uint64_t mul(uint64_t a, uint64_t b) { return a * b % P; }

uint32_t koalabearinv(uint32_t a) {
	uint64_t base = a % P, out = 1;
	for (uint64_t e = P - 2; e; e >>= 1, base = mul(base, base))
		if (e & 1) out = mul(out, base);
	return out;
}

// With y = x^2: (A + Bx)^-1 = (A - Bx) / (A^2 - yB^2) for A = a + cy, B = b + dy.
uint32_t koalabearextinv(uint32_t a, uint32_t b, uint32_t c, uint32_t d, uint32_t i) {
	uint64_t n0 = (mul(a, a) + mul(3, mul(c, c)) + P - mul(6, mul(b, d))) % P;
	uint64_t n1 = (mul(2, mul(a, c)) + 2 * P - mul(b, b) - mul(3, mul(d, d))) % P;
	uint64_t t = koalabearinv((mul(n0, n0) + P - mul(3, mul(n1, n1))) % P);
	uint64_t u = mul(n0, t), v = mul(P - n1, t);  // 1 / (n0 + n1 y) = u + vy
	switch (i) {
	case 0: return (mul(a, u) + mul(3, mul(c, v))) % P;
	case 1: return (2 * P - mul(b, u) - mul(3, mul(d, v))) % P;
	case 2: return (mul(a, v) + mul(c, u)) % P;
	default: return (2 * P - mul(b, v) - mul(d, u)) % P;
	}
}
