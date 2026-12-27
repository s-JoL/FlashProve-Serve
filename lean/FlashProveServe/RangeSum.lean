/-!
# Finite sums over a commutative ring

The core library has the laws of a commutative ring (`Lean.Grind.CommRing`) and an instance for
the integers modulo `n`, but no sums over ranges. These few lemmas are all that the split needs.
-/
namespace FlashProveServe

open Lean.Grind

/-- `f 0 + … + f (count - 1)`. -/
def sumTo {R : Type} [CommRing R] : Nat → (Nat → R) → R
  | 0, _ => 0
  | count + 1, f => sumTo count f + f count

@[inherit_doc sumTo]
macro "∑ " index:ident " < " count:term ", " body:term:67 : term =>
  `(sumTo $count fun $index => $body)

variable {R : Type} [CommRing R]

theorem sum_congr {count : Nat} {f g : Nat → R} (same : ∀ t, t < count → f t = g t) :
    sumTo count f = sumTo count g := by
  induction count with
  | zero => rfl
  | succ count step =>
    rw [sumTo, sumTo, step fun t below => same t (by omega), same count (by omega)]

theorem sum_zero (count : Nat) : sumTo count (fun _ => (0 : R)) = 0 := by
  induction count with
  | zero => rfl
  | succ count step => rw [sumTo, step]; grind

theorem sum_add (count : Nat) (f g : Nat → R) :
    sumTo count (fun t => f t + g t) = sumTo count f + sumTo count g := by
  induction count with
  | zero => simp only [sumTo]; grind
  | succ count step => simp only [sumTo, step]; grind

theorem sum_scale (count : Nat) (factor : R) (f : Nat → R) :
    sumTo count (fun t => factor * f t) = factor * sumTo count f := by
  induction count with
  | zero => simp only [sumTo]; grind
  | succ count step => simp only [sumTo, step]; grind

/-- Terms that are zero from `count` on add nothing. -/
theorem sum_extend {count longer : Nat} (grows : count ≤ longer) {f : Nat → R}
    (silent : ∀ t, count ≤ t → t < longer → f t = 0) : sumTo longer f = sumTo count f := by
  induction longer with
  | zero => obtain rfl : count = 0 := by omega
            rfl
  | succ longer step =>
    by_cases last : count = longer + 1
    · rw [last]
    · rw [sumTo, step (by omega) fun t low high => silent t low (by omega),
        silent longer (by omega) (by omega)]
      grind

theorem sum_first (count : Nat) (f : Nat → R) :
    sumTo (count + 1) f = f 0 + ∑ t < count, f (t + 1) := by
  induction count with
  | zero => simp only [sumTo]; grind
  | succ count step => rw [sumTo, step, sumTo]; grind

/-- Two ranges, one behind the other. -/
theorem sum_append (count more : Nat) (f : Nat → R) :
    sumTo (count + more) f = sumTo count f + ∑ t < more, f (count + t) := by
  induction more with
  | zero => simp only [sumTo, Nat.add_zero]; grind
  | succ more step => rw [← Nat.add_assoc, sumTo, step, sumTo]; grind

/-- The terms of a span inside the range can be summed by themselves. -/
theorem sum_span {count start size : Nat} (inside : start + size ≤ count) (f : Nat → R) :
    sumTo count f =
      (∑ t < count, if start ≤ t ∧ t < start + size then 0 else f t) + ∑ i < size, f (start + i) := by
  obtain ⟨rest, rfl⟩ := Nat.exists_eq_add_of_le inside
  simp only [sum_append]
  have before : (∑ t < start, if start ≤ t ∧ t < start + size then 0 else f t) = sumTo start f :=
    sum_congr fun t below => ite_eq_right (by omega)
  have within : (∑ i < size, if start ≤ start + i ∧ start + i < start + size then 0
      else f (start + i)) = 0 :=
    (sum_congr fun i below => ite_eq_left (by omega)).trans (sum_zero size)
  have behind : (∑ i < rest, if start ≤ start + size + i ∧ start + size + i < start + size then 0
      else f (start + size + i)) = ∑ i < rest, f (start + size + i) :=
    sum_congr fun i _ => ite_eq_right (by omega)
  rw [before, within, behind]
  grind

end FlashProveServe
