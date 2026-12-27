import FlashProveServe.RangeSum
import FlashProveServe.ReasoningTape

/-!
# FL2's client equation, split between a client and a hidden-token proof

FL2's verifier adds up its equation by rows, and a row reads two tokens and the noise of the whole
vocabulary (`verifier/src/requests.rs`, `fn input` and `fn sums`; `functions/ends/rules.py`,
`combination` and `compare`). `PROTOCOL.md` section 2 adds it up by tokens: the client takes the
public tokens, the guest the hidden ones. This file proves that both sums are the same, and what
follows for a bill.

* `split`: public scalar + hidden contribution + mask = FL2's client value.
* `guest_accepts_iff_exists`, `guest_accepts_iff`: the guest accepts iff FL2's relation holds for
  the full tape.
* `aggregate_iff`, `aggregate_gives_own`: one proof for many requests says about each what its own
  proof would.
* `accepted_counts_unique`, `moved_token_refused`, `moved_token_not_proved`: the counts of a bill.
* `accepted_span_is_reasoning`: the hidden span is the reasoning up to the first legal stop.
* `score_ignores_system`, `system_term_linear`, `system_row_not_judged`, `think_row_judged`,
  `judged_rows_count`: score dilution.
* `one_mask_per_value`: the mask is a one-time pad on the value.

**Algebra.** Everything holds over any commutative ring. No theorem needs `p` to be prime, and
`split_fl2` is the case of the integers modulo FL2's `p = 2^128 - 9·2^32 + 1`.

**Assumptions.** Hashes and commitments are arbitrary functions here. Where a theorem needs that a
digest opens to one value only, that is a hypothesis of the theorem, never an axiom. No hash that
compresses binds in this absolute sense, so `guest_accepts_or_collision` and
`aggregate_own_or_collision` do without: they hand over the two colliding values instead.

**Not covered.** The Rust guest and client, SP1, PLONK, BLAKE2b, the noise table's numbers, how
FL2 draws its coins, and FL2's own soundness: that a value which meets the equation comes from the
claimed model is FL2's claim, and nothing here speaks of it. Nested layouts, in which requests
share spans, are left out as well.

The mask theorem counts masks for one published value. That a mask is uniform and used once, and
that the other published bytes hide it, rests on FL2 and on the proof system's zero knowledge.
-/
namespace FlashProveServe.LinearSplit

open Lean.Grind

variable {R : Type} [CommRing R]

local instance : NatCast R := Semiring.natCast

/-! ## What the verifier holds -/

/-- Entry `i` of a table that is a product of two short ones. It is 0 outside the table. -/
def weight (high low : List R) (i : Nat) : R :=
  high.getD (i / low.length) 0 * low.getD (i % low.length) 0

/-- The coins and tables that the guest reads. -/
structure Coins (R : Type) where
  vocabulary : Nat
  rh : List R
  rl : List R
  wh : List R
  wl : List R
  /-- The slot's row at which this request begins. -/
  row0 : Nat
  /-- `k2`, the coin of a row's token. -/
  kToken : R
  /-- `k3`, the coin of a row's next token. -/
  kNext : R
  /-- `k6`, the coin of a row's weighed noise. -/
  kNoise : R
  /-- `N(t, v)`, FL2's noise table at the request's seed and temperature. -/
  noise : Nat → Nat → R

/-- The rest of FL2's challenge, with the score and FL2's rules on public values. The client alone
uses it. -/
structure Challenge (R : Type) extends Coins R where
  /-- `k0`, `k1`, `k4`, `k5`, `k7`. -/
  kG : R
  kK : R
  kJudged : R
  kEnd : R
  kClose : R
  scoreG : R
  scoreK : R
  scoreE : R
  /-- The length of the safeguard's question, if the key has a safeguard. -/
  question : Option Nat
  marked : Bool
  /-- The token with which every request of the key begins, if the key names one. -/
  start : Option Nat
  /-- Whether the score and the temperature are listed for a reply of this length. -/
  listed : Nat → Prop

namespace Coins

def rows (C : Coins R) : Nat := C.rh.length * C.rl.length

/-- The weight of row `t` of the request. -/
def r (C : Coins R) (t : Nat) : R := weight C.rh C.rl (C.row0 + t)

/-- The weight of the row whose next token has position `t`. No row comes before position 0. -/
def before (C : Coins R) (t : Nat) : R := if t = 0 then 0 else C.r (t - 1)

def w (C : Coins R) (v : Nat) : R := weight C.wh C.wl v

/-- `sum_{u < v} w[u]`. -/
def below (C : Coins R) (v : Nat) : R := ∑ u < v, C.w u

/-- `sum_v w[v]·N(t, v)`, the scan of the whole vocabulary. -/
def scan (C : Coins R) (t : Nat) : R := ∑ v < C.vocabulary, C.w v * C.noise t v

end Coins

/-! ## FL2's equation, by rows -/

/-- `x_t`, which is 0 behind the end of the tape. -/
def tokenAt (tape : List Nat) (t : Nat) : Nat := tape.getD t 0

/-- Row `t` predicts a token of the reply: `P - 1 ≤ t ≤ n - 2`. -/
def Judged (promptLen length t : Nat) : Prop := promptLen ≤ t + 1 ∧ t + 2 ≤ length

instance (promptLen length t : Nat) : Decidable (Judged promptLen length t) := by
  unfold Judged; infer_instance

/-- `S_t` before the case split: how the noise and the place of the next token weigh. -/
def weighed (C : Coins R) (tape : List Nat) (t : Nat) : R :=
  ∑ v < C.vocabulary, C.w v * (C.noise t v - C.noise t (tokenAt tape (t + 1)) +
    if v < tokenAt tape (t + 1) then 1 else 0)

/-- The five numbers that FL2's line `input` writes for a row of the slot. -/
structure InputRow (R : Type) where
  token : R
  next : R
  judged : R
  last : R
  weighed : R

/-- Row `t` of the request. -/
def requestRow (C : Challenge R) (promptLen : Nat) (tape : List Nat) (t : Nat) : InputRow R where
  token := (tokenAt tape t : R)
  next := (tokenAt tape (t + 1) : R)
  judged := if Judged promptLen tape.length t then 1 else 0
  last := if t + 2 = tape.length then C.scoreE else 0
  weighed := if Judged promptLen tape.length t then weighed C.toCoins tape t else 0

/-- Row `j` of the slot: the rows ahead of the request are zero. -/
def inputRow (C : Challenge R) (promptLen : Nat) (tape : List Nat) (j : Nat) : InputRow R :=
  if j < C.row0 then ⟨0, 0, 0, 0, 0⟩ else requestRow C promptLen tape (j - C.row0)

def rowValue (C : Challenge R) (row : InputRow R) : R :=
  C.kToken * row.token + C.kNext * row.next + C.kJudged * row.judged + C.kEnd * row.last +
    C.kNoise * row.weighed

/-- The safeguard's term: the question ends `q + 1` rows behind the last judged row `n - 2`. -/
def closing (C : Challenge R) (length : Nat) : R :=
  match C.question with
  | none => 0
  | some q => C.kClose * (1 + if C.marked then 2 else 0) *
      weight C.rh C.rl (C.row0 + (length - 2) + (q + 1))

/-- FL2's client value without the mask, summed over the rows of the slot. -/
def fullValue (C : Challenge R) (promptLen : Nat) (tape : List Nat) : R :=
  C.kG * C.scoreG + C.kK * C.scoreK + closing C tape.length +
    ∑ j < C.rows, weight C.rh C.rl j * rowValue C (inputRow C promptLen tape j)

/-! ## The split, by tokens -/

/-- `hidden(t)` of the protocol: all that the token `v` at position `t` adds to the value. Its
noise is one entry of the table. -/
def tokenTerm (C : Coins R) (promptLen t v : Nat) : R :=
  C.kToken * C.r t * v + C.kNext * C.before t * v +
    if promptLen ≤ t then
      C.kNoise * C.before t * (C.below v - C.below C.vocabulary * C.noise (t - 1) v)
    else 0

/-- What the guest adds up, from the coins and the hidden tokens. -/
def hiddenValue (C : Coins R) (L : Layout) (system think : List Nat) : R :=
  (∑ i < L.sysLen, tokenTerm C L.promptLen (L.sysStart + i) (tokenAt system i)) +
    ∑ i < L.thinkLen, tokenTerm C L.promptLen (L.thinkStart + i) (tokenAt think i)

/-- The part of the value that depends on the lengths, the score and the seed alone. -/
def lengthPart (C : Challenge R) (promptLen length : Nat) : R :=
  C.kG * C.scoreG + C.kK * C.scoreK + closing C length +
    (∑ t < C.rows - C.row0, C.r t * (C.kJudged * (if Judged promptLen length t then 1 else 0) +
      C.kEnd * (if t + 2 = length then C.scoreE else 0))) +
    ∑ t < length, if promptLen ≤ t then C.kNoise * C.before t * C.scan (t - 1) else 0

/-- What the client adds up. Its arguments are public: no hidden token occurs. -/
def scalarPublic (C : Challenge R) (L : Layout) (shown : List Nat) : R :=
  lengthPart C L.promptLen L.length +
    ∑ t < L.length, if L.Public t then
      tokenTerm C.toCoins L.promptLen t (tokenAt shown (L.publicIndex t)) else 0

/-! ## Regrouping rows into tokens -/

theorem weight_outside (high low : List R) {i : Nat} (outside : high.length * low.length ≤ i) :
    weight high low i = 0 := by
  unfold weight
  by_cases empty : low.length = 0
  · rw [List.eq_nil_of_length_eq_zero empty]; simp only [List.getD_nil]; grind
  · have far : high.length ≤ i / low.length := (Nat.le_div_iff_mul_le (by omega)).mpr outside
    rw [List.getD_eq_getElem?_getD, List.getElem?_eq_none far, Option.getD_none]; grind

/-- The scan of the vocabulary at one row leaves two prefix sums and one table entry for the
token. -/
theorem weighed_eq (C : Coins R) (tape : List Nat) (t : Nat)
    (known : tokenAt tape (t + 1) ≤ C.vocabulary) :
    weighed C tape t = C.scan t + (C.below (tokenAt tape (t + 1)) -
      C.below C.vocabulary * C.noise t (tokenAt tape (t + 1))) := by
  have smaller : (∑ v < C.vocabulary, if v < tokenAt tape (t + 1) then C.w v else 0) =
      C.below (tokenAt tape (t + 1)) := by
    rw [sum_extend known fun v low _ => ite_eq_right (by omega)]
    exact sum_congr fun v low => ite_eq_left low
  have parts : weighed C tape t = ∑ v < C.vocabulary,
      (C.w v * C.noise t v + -C.noise t (tokenAt tape (t + 1)) * C.w v +
        if v < tokenAt tape (t + 1) then C.w v else 0) :=
    sum_congr fun v _ => by split <;> grind
  rw [parts, sum_add, sum_add, sum_scale, smaller]
  unfold Coins.scan Coins.below
  grind

/-- Rows ahead of the request add nothing, so the sum runs over the request's own rows. -/
theorem sum_from_row0 (C : Challenge R) (promptLen : Nat) (tape : List Nat)
    (begins : C.row0 ≤ C.rows) :
    (∑ j < C.rows, weight C.rh C.rl j * rowValue C (inputRow C promptLen tape j)) =
      ∑ t < C.rows - C.row0, C.r t * rowValue C (requestRow C promptLen tape t) := by
  obtain ⟨own, size⟩ := Nat.exists_eq_add_of_le begins
  rw [size, sum_append, Nat.add_sub_cancel_left]
  have ahead : (∑ j < C.row0, weight C.rh C.rl j * rowValue C (inputRow C promptLen tape j)) = 0 :=
    (sum_congr fun j low => by simp only [inputRow, low, ite_true, rowValue]; grind).trans
      (sum_zero C.row0)
  have behind : (∑ t < own, weight C.rh C.rl (C.row0 + t) *
      rowValue C (inputRow C promptLen tape (C.row0 + t))) =
      ∑ t < own, C.r t * rowValue C (requestRow C promptLen tape t) :=
    sum_congr fun t _ => by simp [inputRow, Coins.r, show ¬ C.row0 + t < C.row0 by omega]
  rw [ahead, behind]
  grind

/-- A sum over rows of what the *next* position adds is a sum over positions. The row at which the
slot ends has weight 0, so a tape may be one token longer than its rows. -/
theorem sum_next (C : Coins R) {length : Nat} (some : 0 < length)
    (fits : C.row0 + length ≤ C.rows + 1) (f : Nat → R) (silent : ∀ t, length ≤ t → f t = 0) :
    (∑ t < C.rows - C.row0, C.r t * f (t + 1)) = ∑ t < length, C.before t * f t := by
  have shifted := sum_first (C.rows - C.row0) fun t => C.before t * f t
  have cut := sum_extend (show length ≤ C.rows - C.row0 + 1 by omega)
    (f := fun t => C.before t * f t) fun t low _ => by rw [silent t low]; grind
  have start : C.before 0 = 0 := rfl
  have same : (∑ t < C.rows - C.row0, C.before (t + 1) * f (t + 1)) =
      ∑ t < C.rows - C.row0, C.r t * f (t + 1) := sum_congr fun t _ => rfl
  rw [← cut, shifted, same, start]
  grind

/-- A sum over rows of what the *own* position adds is a sum over positions. -/
theorem sum_own (C : Coins R) {length : Nat} (fits : C.row0 + length ≤ C.rows + 1) (f : Nat → R)
    (silent : ∀ t, length ≤ t → f t = 0) :
    (∑ t < C.rows - C.row0, C.r t * f t) = ∑ t < length, C.r t * f t := by
  have outside : C.r (C.rows - C.row0) = 0 := weight_outside _ _ (by unfold Coins.rows at *; omega)
  have onward : (∑ t < C.rows - C.row0 + 1, C.r t * f t) = ∑ t < C.rows - C.row0, C.r t * f t := by
    rw [sumTo, outside]; grind
  rw [← onward]
  exact sum_extend (by omega) fun t low _ => by rw [silent t low]; grind

theorem tokenAt_outside {tape : List Nat} {t : Nat} (outside : tape.length ≤ t) :
    tokenAt tape t = 0 := by
  simp [tokenAt, outside]

theorem tokenAt_known {tape : List Nat} {vocabulary : Nat} (known : ∀ v ∈ tape, v < vocabulary)
    (t : Nat) : tokenAt tape t ≤ vocabulary := by
  by_cases inside : t < tape.length
  · simpa [tokenAt, inside] using Nat.le_of_lt (known _ (List.getElem_mem inside))
  · rw [tokenAt_outside (by omega)]; omega

/-- FL2's sum over rows is a part fixed by the lengths and one group of terms for each token. -/
theorem full_value_by_tokens (C : Challenge R) {promptLen : Nat} {tape : List Nat}
    (prompt : 0 < promptLen) (reply : promptLen < tape.length)
    (fits : C.row0 + tape.length ≤ C.rows + 1) (known : ∀ v ∈ tape, v < C.vocabulary) :
    fullValue C promptLen tape = lengthPart C promptLen tape.length +
      ∑ t < tape.length, tokenTerm C.toCoins promptLen t (tokenAt tape t) := by
  let own : Nat → R := fun t => C.kToken * (tokenAt tape t : R)
  let next : Nat → R := fun t => C.kNext * (tokenAt tape t : R) +
    if promptLen ≤ t ∧ t < tape.length then C.kNoise * (C.scan (t - 1) +
      (C.below (tokenAt tape t) - C.below C.vocabulary * C.noise (t - 1) (tokenAt tape t))) else 0
  have zero : ((0 : Nat) : R) = 0 := by grind
  have ownSum := sum_own C.toCoins fits own fun t low => by
    simp only [own, tokenAt_outside low, zero]; grind
  have nextSum := sum_next C.toCoins (by omega) fits next fun t low => by
    simp only [next, tokenAt_outside low, zero, show ¬ (promptLen ≤ t ∧ t < tape.length) by omega,
      ite_false]
    grind
  have rowParts : (∑ t < C.rows - C.row0, C.r t * rowValue C (requestRow C promptLen tape t)) =
      ∑ t < C.rows - C.row0, (C.r t * own t + C.r t * next (t + 1) +
        C.r t * (C.kJudged * (if Judged promptLen tape.length t then 1 else 0) +
          C.kEnd * (if t + 2 = tape.length then C.scoreE else 0))) := by
    refine sum_congr fun t _ => ?_
    have same : (promptLen ≤ t + 1 ∧ t + 1 < tape.length) = Judged promptLen tape.length t := by
      unfold Judged; exact propext (by omega)
    simp only [rowValue, requestRow, own, next, same, Nat.add_sub_cancel,
      weighed_eq C.toCoins tape t (tokenAt_known known _)]
    split <;> grind
  have positions : (∑ t < tape.length, C.r t * own t) + (∑ t < tape.length, C.before t * next t) =
      (∑ t < tape.length, tokenTerm C.toCoins promptLen t (tokenAt tape t)) +
        ∑ t < tape.length, if promptLen ≤ t then C.kNoise * C.before t * C.scan (t - 1) else 0 := by
    rw [← sum_add, ← sum_add]
    refine sum_congr fun t low => ?_
    simp only [own, next, tokenTerm, low, and_true]
    split <;> grind
  rw [fullValue, sum_from_row0 C promptLen tape (by omega), rowParts, sum_add, sum_add, ownSum,
    nextSum, lengthPart]
  grind

/-- **The split.** For every layout, so in each of the modes A, B and C, and for all public and
hidden tokens: the client's scalar, the guest's sum and the mask give FL2's client value of the
full tape. -/
theorem split (C : Challenge R) {L : Layout} (shape : L.WellFormed) {shown system think : List Nat}
    (shownSize : shown.length = L.publicLen) (systemSize : system.length = L.sysLen)
    (thinkSize : think.length = L.thinkLen) (fits : C.row0 + L.length ≤ C.rows + 1)
    (known : ∀ v ∈ L.assemble shown system think, v < C.vocabulary) (mask : R) :
    scalarPublic C L shown + hiddenValue C.toCoins L system think + mask =
      mask + fullValue C L.promptLen (L.assemble shown system think) := by
  have size := (L.view_assembled shape shownSize systemSize thinkSize).1
  have at_ := fun t => L.getElem?_assemble shape shownSize systemSize thinkSize t
  obtain ⟨prompt, reply, sysPlace, thinkPlace⟩ := shape
  let term : Nat → R := fun t =>
    tokenTerm C.toCoins L.promptLen t (tokenAt (L.assemble shown system think) t)
  have inThink : (∑ i < L.thinkLen, term (L.thinkStart + i)) =
      ∑ i < L.thinkLen, tokenTerm C.toCoins L.promptLen (L.thinkStart + i) (tokenAt think i) := by
    refine sum_congr fun i low => ?_
    have outside : ¬ L.InSystem (L.thinkStart + i) := by unfold Layout.InSystem; omega
    have inside : L.InThink (L.thinkStart + i) := by unfold Layout.InThink; omega
    simp only [term, tokenAt, List.getD_eq_getElem?_getD, at_, outside, inside, ite_true, ite_false,
      Nat.add_sub_cancel_left]
  have inSystem : (∑ i < L.sysLen, if L.thinkStart ≤ L.sysStart + i ∧
      L.sysStart + i < L.thinkStart + L.thinkLen then 0 else term (L.sysStart + i)) =
      ∑ i < L.sysLen, tokenTerm C.toCoins L.promptLen (L.sysStart + i) (tokenAt system i) := by
    refine sum_congr fun i low => ?_
    have inside : L.InSystem (L.sysStart + i) := by unfold Layout.InSystem; omega
    rw [ite_eq_right (by omega)]
    simp only [term, tokenAt, List.getD_eq_getElem?_getD, at_, inside, ite_true,
      Nat.add_sub_cancel_left]
  have inPublic : (∑ t < L.length, if L.sysStart ≤ t ∧ t < L.sysStart + L.sysLen then 0 else
      if L.thinkStart ≤ t ∧ t < L.thinkStart + L.thinkLen then 0 else term t) =
      ∑ t < L.length, if L.Public t then
        tokenTerm C.toCoins L.promptLen t (tokenAt shown (L.publicIndex t)) else 0 := by
    refine sum_congr fun t _ => ?_
    simp only [term, tokenAt, List.getD_eq_getElem?_getD, at_]
    by_cases first : L.InSystem t <;> by_cases second : L.InThink t <;>
      simp only [Layout.Public, first, second, _root_.not_true, not_false_eq_true, and_true,
        ite_true, ite_false] <;>
      unfold Layout.InSystem at first <;> unfold Layout.InThink at second <;>
      simp [first, second]
  have byTokens := full_value_by_tokens C prompt (by unfold Layout.length at *; omega)
    (by rw [size]; exact fits) known
  rw [byTokens, size, sum_span (start := L.thinkStart) (size := L.thinkLen)
    (by unfold Layout.length at *; omega) term, inThink,
    sum_span (start := L.sysStart) (size := L.sysLen) (by unfold Layout.length at *; omega),
    inSystem, inPublic, scalarPublic, hiddenValue]
  grind

/-- FL2's modulus. -/
def fl2Modulus : Nat := 2 ^ 128 - 9 * 2 ^ 32 + 1

instance : NeZero fl2Modulus := ⟨by decide⟩

/-- The split in FL2's own field, for the parts of any given tape. -/
theorem split_fl2 (C : Challenge (Fin fl2Modulus)) {L : Layout} (shape : L.WellFormed)
    {tape : List Nat} (size : tape.length = L.length) (fits : C.row0 + L.length ≤ C.rows + 1)
    (known : ∀ v ∈ tape, v < C.vocabulary) (mask : Fin fl2Modulus) :
    scalarPublic C L (L.publicTokens tape) +
        hiddenValue C.toCoins L (L.systemTokens tape) (L.thinkTokens tape) + mask =
      mask + fullValue C L.promptLen tape := by
  have whole := L.assemble_view shape size
  have sizes := L.view_length shape size
  have result := split C shape sizes.1 sizes.2.1 sizes.2.2 fits (by rw [whole]; exact known) mask
  rwa [whole] at result

/-! ## The guest's relation and FL2's -/

abbrev Bytes := List UInt8

/-- A request as FL2 seals it. -/
structure Request (R : Type) where
  prompt : List Nat
  reply : List Nat
  mask : R

def Request.tape (q : Request R) : List Nat := q.prompt ++ q.reply

/-- The hashes, as arbitrary functions. A `tag` is what a request's seal and path cover besides
the tape and the mask: number, count, safeguard leaf, seed and temperature. -/
structure Primitives (R : Type) where
  /-- The batch root to which FL2's seal of a request leads. The second argument has the salts, the
  name and the path. -/
  root : Bytes → Bytes → Request R → Bytes
  /-- The noise at the seed and the temperature of the tag. -/
  noise : Bytes → Nat → Nat → R
  systemCommit : Bytes → List Nat → Bytes
  thinkCommit : Bytes → List Nat → Bytes

/-- The public data of one request (`PROTOCOL.md`, section 3). -/
structure Block (R : Type) where
  tag : Bytes
  layout : Layout
  shown : List Nat
  value : R
  scalar : R
  batchRoot : Bytes
  systemDigest : Bytes
  thinkDigest : Bytes
  forbiddenSystem : List Nat
  forbiddenThink : List Nat

/-- The secret block (section 4). -/
structure Witness (R : Type) where
  opening : Bytes
  mask : R
  systemSalt : Bytes
  thinkSalt : Bytes
  system : List Nat
  think : List Nat

/-- A digest opens to a span. An absent span has 32 zero bytes. -/
def Opens (commit : Bytes → List Nat → Bytes) (digest salt : Bytes) (span : List Nat) : Prop :=
  digest = if span = [] then List.replicate 32 0 else commit salt span

/-- The request that the guest seals: both hidden spans put into the public tokens. -/
def Block.request (B : Block R) (W : Witness R) : Request R where
  prompt := (B.layout.assemble B.shown W.system W.think).take B.layout.promptLen
  reply := (B.layout.assemble B.shown W.system W.think).drop B.layout.promptLen
  mask := W.mask

/-- What the guest checks for one request (section 5). -/
structure GuestAccepts (H : Primitives R) (C : Coins R) (B : Block R) (W : Witness R) : Prop where
  shape : B.layout.WellFormed
  hides : 0 < B.layout.sysLen + B.layout.thinkLen
  shownSize : B.shown.length = B.layout.publicLen
  systemSize : W.system.length = B.layout.sysLen
  thinkSize : W.think.length = B.layout.thinkLen
  known : ∀ v ∈ B.layout.assemble B.shown W.system W.think, v < C.vocabulary
  systemClean : ∀ v ∈ W.system, v ∉ B.forbiddenSystem
  thinkClean : ∀ v ∈ W.think, v ∉ B.forbiddenThink
  systemOpens : Opens H.systemCommit B.systemDigest W.systemSalt W.system
  thinkOpens : Opens H.thinkCommit B.thinkDigest W.thinkSalt W.think
  sealed : H.root B.tag W.opening (B.request W) = B.batchRoot
  noise : C.noise = H.noise B.tag
  equation : B.scalar + hiddenValue C B.layout W.system W.think + W.mask = B.value

/-- What the client computes and checks by itself, all from public values. -/
structure ClientChecks (C : Challenge R) (B : Block R) : Prop where
  scalar : B.scalar = scalarPublic C B.layout B.shown
  fits : C.row0 + B.layout.length ≤ C.rows + 1
  start : ∀ token, C.start = some token → B.shown.head? = some token
  listed : C.listed B.layout.replyLen

/-- What FL2's verifier checks of a request whose tokens it is given. -/
structure FL2Accepts (H : Primitives R) (C : Challenge R) (tag batchRoot : Bytes) (value : R)
    (opening : Bytes) (q : Request R) : Prop where
  prompt : 0 < q.prompt.length
  reply : 0 < q.reply.length
  known : ∀ v ∈ q.tape, v < C.vocabulary
  fits : C.row0 + q.tape.length ≤ C.rows + 1
  start : ∀ token, C.start = some token → q.tape.head? = some token
  listed : C.listed q.reply.length
  sealed : H.root tag opening q = batchRoot
  noise : C.noise = H.noise tag
  equation : value = q.mask + fullValue C q.prompt.length q.tape

/-- A request has the block's public view: its lengths and public tokens, and clean hidden spans
to which the commitments open. -/
structure Shows (H : Primitives R) (B : Block R) (q : Request R) : Prop where
  shape : B.layout.WellFormed
  hides : 0 < B.layout.sysLen + B.layout.thinkLen
  promptLen : q.prompt.length = B.layout.promptLen
  replyLen : q.reply.length = B.layout.replyLen
  shown : B.layout.publicTokens q.tape = B.shown
  systemClean : ∀ v ∈ B.layout.systemTokens q.tape, v ∉ B.forbiddenSystem
  thinkClean : ∀ v ∈ B.layout.thinkTokens q.tape, v ∉ B.forbiddenThink
  systemOpens : ∃ salt, Opens H.systemCommit B.systemDigest salt (B.layout.systemTokens q.tape)
  thinkOpens : ∃ salt, Opens H.thinkCommit B.thinkDigest salt (B.layout.thinkTokens q.tape)

omit [CommRing R] in
theorem request_tape (B : Block R) (W : Witness R) :
    (B.request W).tape = B.layout.assemble B.shown W.system W.think :=
  List.take_append_drop _ _

/-- An accepting run of the guest is an accepting run of FL2 on the request that the guest sealed. -/
theorem guest_gives_fl2 {H : Primitives R} {C : Challenge R} {B : Block R} {W : Witness R}
    (client : ClientChecks C B) (accepted : GuestAccepts H C.toCoins B W) :
    FL2Accepts H C B.tag B.batchRoot B.value W.opening (B.request W) ∧ Shows H B (B.request W) := by
  obtain ⟨size, shown, system, think⟩ := B.layout.view_assembled accepted.shape accepted.shownSize
    accepted.systemSize accepted.thinkSize
  have tape := request_tape B W
  have promptLen : (B.request W).prompt.length = B.layout.promptLen := by
    simp only [Block.request, List.length_take, size, Layout.length]; omega
  have replyLen : (B.request W).reply.length = B.layout.replyLen := by
    simp only [Block.request, List.length_drop, size, Layout.length]; omega
  refine ⟨⟨promptLen ▸ accepted.shape.1, replyLen ▸ accepted.shape.2.1, tape ▸ accepted.known,
    by rw [tape, size]; exact client.fits, ?_, replyLen ▸ client.listed, accepted.sealed,
    accepted.noise, ?_⟩, ⟨accepted.shape, accepted.hides, promptLen, replyLen, tape ▸ shown, ?_, ?_,
    ⟨W.systemSalt, ?_⟩, ⟨W.thinkSalt, ?_⟩⟩⟩
  · rw [tape, B.layout.head_public accepted.shape size, shown]; exact client.start
  · rw [promptLen, tape, ← split C accepted.shape accepted.shownSize accepted.systemSize
      accepted.thinkSize client.fits accepted.known, ← client.scalar]
    exact accepted.equation.symm
  · rw [tape, system]; exact accepted.systemClean
  · rw [tape, think]; exact accepted.thinkClean
  · rw [tape, system]; exact accepted.systemOpens
  · rw [tape, think]; exact accepted.thinkOpens

/-- If FL2 accepts a request with the block's public view, its hidden spans make the guest accept. -/
theorem fl2_gives_guest {H : Primitives R} {C : Challenge R} {B : Block R} {opening : Bytes}
    {q : Request R} (client : ClientChecks C B)
    (accepted : FL2Accepts H C B.tag B.batchRoot B.value opening q) (shows : Shows H B q) :
    ∃ W, GuestAccepts H C.toCoins B W ∧ B.request W = q := by
  obtain ⟨systemSalt, systemOpens⟩ := shows.systemOpens
  obtain ⟨thinkSalt, thinkOpens⟩ := shows.thinkOpens
  have size : q.tape.length = B.layout.length := by
    rw [Request.tape, List.length_append, shows.promptLen, shows.replyLen, Layout.length]
  obtain ⟨shownSize, systemSize, thinkSize⟩ := B.layout.view_length shows.shape size
  have whole := B.layout.assemble_view shows.shape size
  rw [shows.shown] at whole shownSize
  let W : Witness R := ⟨opening, q.mask, systemSalt, thinkSalt, B.layout.systemTokens q.tape,
    B.layout.thinkTokens q.tape⟩
  have same : B.request W = q := by
    have cut : B.request W =
        ⟨q.tape.take B.layout.promptLen, q.tape.drop B.layout.promptLen, q.mask⟩ := by
      simp only [Block.request, W, whole]
    rw [cut, Request.tape, ← shows.promptLen, List.take_left, List.drop_left]
  have known : ∀ v ∈ B.layout.assemble B.shown (B.layout.systemTokens q.tape)
      (B.layout.thinkTokens q.tape), v < C.vocabulary := by rw [whole]; exact accepted.known
  refine ⟨W, ⟨shows.shape, shows.hides, shownSize, systemSize, thinkSize, known,
    shows.systemClean, shows.thinkClean, systemOpens, thinkOpens, same ▸ accepted.sealed,
    accepted.noise, ?_⟩, same⟩
  have sum := split C shows.shape shownSize systemSize thinkSize client.fits known
    q.mask
  rw [client.scalar, sum, whole, ← shows.promptLen]
  exact accepted.equation.symm

/-- **The guest's relation is FL2's.** Once the client has done its own checks, some secret makes
the guest accept iff some request with the block's public view makes FL2's verifier accept. -/
theorem guest_accepts_iff_exists {H : Primitives R} {C : Challenge R} {B : Block R}
    (client : ClientChecks C B) :
    (∃ W, GuestAccepts H C.toCoins B W) ↔
      ∃ opening q, FL2Accepts H C B.tag B.batchRoot B.value opening q ∧ Shows H B q :=
  ⟨fun ⟨W, accepted⟩ => ⟨W.opening, B.request W, guest_gives_fl2 client accepted⟩,
    fun ⟨_, _, accepted, shows⟩ => (fl2_gives_guest client accepted shows).imp fun _ => And.left⟩

/-- If the batch root opens to the request `q` alone, the guest accepts iff FL2 accepts `q` itself
and `q` has the block's public view. -/
theorem guest_accepts_iff {H : Primitives R} {C : Challenge R} {B : Block R} {q : Request R}
    (client : ClientChecks C B)
    (binding : ∀ opening other, H.root B.tag opening other = B.batchRoot → other = q) :
    (∃ W, GuestAccepts H C.toCoins B W) ↔
      (∃ opening, FL2Accepts H C B.tag B.batchRoot B.value opening q) ∧ Shows H B q := by
  rw [guest_accepts_iff_exists client]
  constructor
  · rintro ⟨opening, other, accepted, shows⟩
    obtain rfl := binding opening other accepted.sealed
    exact ⟨⟨opening, accepted⟩, shows⟩
  · rintro ⟨⟨opening, accepted⟩, shows⟩
    exact ⟨opening, q, accepted, shows⟩

/-- The same without a hypothesis on the hash: either FL2 accepts the committed request `q`, or
the prover's secret and `q` are two different requests under one root. -/
theorem guest_accepts_or_collision {H : Primitives R} {C : Challenge R} {B : Block R}
    {W : Witness R} {q : Request R} {opening : Bytes} (client : ClientChecks C B)
    (committed : H.root B.tag opening q = B.batchRoot) (accepted : GuestAccepts H C.toCoins B W) :
    (FL2Accepts H C B.tag B.batchRoot B.value W.opening q ∧ Shows H B q) ∨
      (B.request W ≠ q ∧ H.root B.tag W.opening (B.request W) = H.root B.tag opening q) := by
  by_cases same : B.request W = q
  · exact .inl (same ▸ guest_gives_fl2 client accepted)
  · exact .inr ⟨same, accepted.sealed.trans committed.symm⟩

/-! ## One proof for many requests -/

/-- The public input of one request. Batch block and request block are taken together here, and
`digest` stands for `d_j`, which covers the batch block through `batch_digest`. -/
structure Statement (R : Type) where
  coins : Coins R
  block : Block R

/-- What an accepting run on several requests has checked, and the output that it commits. -/
def ProofAccepts (H : Primitives R) (digest : Statement R → Bytes) (outer : List Bytes → Bytes)
    (output : Bytes) (runs : List (Statement R × Witness R)) : Prop :=
  runs ≠ [] ∧ (∀ run ∈ runs, GuestAccepts H run.1.coins run.1.block run.2) ∧
    output = outer (runs.map fun run => digest run.1)

/-- An aggregated run exists for a list of requests iff each of them has a run of its own. -/
theorem aggregate_iff (H : Primitives R) (statements : List (Statement R)) :
    (∃ runs : List (Statement R × Witness R), runs.map Prod.fst = statements ∧
      ∀ run ∈ runs, GuestAccepts H run.1.coins run.1.block run.2) ↔
    ∀ s ∈ statements, ∃ W, GuestAccepts H s.coins s.block W := by
  constructor
  · rintro ⟨runs, rfl, accepted⟩ s member
    obtain ⟨run, inside, rfl⟩ := List.mem_map.mp member
    exact ⟨run.2, accepted run inside⟩
  · intro each
    induction statements with
    | nil => exact ⟨[], rfl, nofun⟩
    | cons s rest step =>
      obtain ⟨W, accepted⟩ := each s (List.mem_cons_self ..)
      obtain ⟨runs, rfl, others⟩ := step fun other member =>
        each other (List.mem_cons_of_mem _ member)
      exact ⟨(s, W) :: runs, rfl, List.forall_mem_cons.mpr ⟨accepted, others⟩⟩

/-- A client that finds its own digest in the list behind the output has its own request's
relation, or the run and the client hold two different lists or two different requests with one
digest. -/
theorem aggregate_own_or_collision {H : Primitives R} {digest : Statement R → Bytes}
    {outer : List Bytes → Bytes} {output : Bytes} {runs : List (Statement R × Witness R)}
    {digests : List Bytes} {own : Statement R} {index : Nat}
    (accepted : ProofAccepts H digest outer output runs) (listed : outer digests = output)
    (found : digests[index]? = some (digest own)) :
    (∃ W, GuestAccepts H own.coins own.block W) ∨
      ((runs.map fun run => digest run.1) ≠ digests ∧
        outer (runs.map fun run => digest run.1) = outer digests) ∨
      ∃ run ∈ runs, run.1 ≠ own ∧ digest run.1 = digest own := by
  obtain ⟨_, each, sameOutput⟩ := accepted
  by_cases sameList : (runs.map fun run => digest run.1) = digests
  · rw [← sameList, List.getElem?_map] at found
    obtain ⟨run, place, same⟩ := Option.map_eq_some_iff.mp found
    have member := List.mem_of_getElem? place
    by_cases sameRequest : run.1 = own
    · exact .inl ⟨run.2, sameRequest ▸ each run member⟩
    · exact .inr (.inr ⟨run, member, sameRequest, same⟩)
  · exact .inr (.inl ⟨sameList, (listed.trans sameOutput).symm⟩)

/-- If both hashes bind the values in play, a client that finds its own digest in the list has its
own request's relation, whatever the other requests are. -/
theorem aggregate_gives_own {H : Primitives R} {digest : Statement R → Bytes}
    {outer : List Bytes → Bytes} {output : Bytes} {runs : List (Statement R × Witness R)}
    {digests : List Bytes} {own : Statement R} {index : Nat}
    (accepted : ProofAccepts H digest outer output runs) (listed : outer digests = output)
    (found : digests[index]? = some (digest own))
    (outerBinds : ∀ other, outer other = outer digests → other = digests)
    (digestBinds : ∀ other, digest other = digest own → other = own) :
    ∃ W, GuestAccepts H own.coins own.block W := by
  obtain done | ⟨differ, same⟩ | ⟨run, _, differ, same⟩ :=
    aggregate_own_or_collision accepted listed found
  · exact done
  · exact (differ (outerBinds _ same)).elim
  · exact (differ (digestBinds _ same)).elim

/-! ## The counts of a bill -/

/-- Under one sealed request, the numbers of public prompt and reply tokens that a client holds
fix all fields of the bill but the provider's cache claim. -/
theorem accepted_counts_unique {H : Primitives R} {C D : Coins R} {B E : Block R}
    {V W : Witness R} (left : GuestAccepts H C B V) (right : GuestAccepts H D E W)
    (oneRequest : B.request V = E.request W)
    (prompt : B.layout.promptLen - B.layout.sysLen = E.layout.promptLen - E.layout.sysLen)
    (reply : B.layout.replyLen - B.layout.thinkLen = E.layout.replyLen - E.layout.thinkLen)
    (cached : Nat) : B.layout.usage cached = E.layout.usage cached := by
  have size := (B.layout.view_assembled left.shape left.shownSize left.systemSize left.thinkSize).1
  have other :=
    (E.layout.view_assembled right.shape right.shownSize right.systemSize right.thinkSize).1
  have prompts := congrArg (fun q => q.prompt.length) oneRequest
  have replies := congrArg (fun q => q.reply.length) oneRequest
  simp only [Block.request, List.length_take, List.length_drop, size, other, Layout.length,
    Nat.add_sub_cancel_left, Nat.min_eq_left (Nat.le_add_right _ _)] at prompts replies
  obtain ⟨_, _, _, _⟩ := left.shape
  obtain ⟨_, _, _, _⟩ := right.shape
  unfold Layout.length at *
  have system : B.layout.sysLen = E.layout.sysLen := by omega
  have think : B.layout.thinkLen = E.layout.thinkLen := by omega
  simp only [Layout.usage, prompts, replies, system, think]

/-- Billing one hidden token as visible, as in 48/0 → 47/1, keeps the total and is still no bill
of this layout, whatever the cache claim. -/
theorem moved_token_refused (L : Layout) (some : 0 < L.thinkLen) (cached claimed : Nat) :
    let bill := L.usage cached
    let moved := { bill with
      hiddenReasoning := bill.hiddenReasoning - 1, visible := bill.visible + 1 }
    moved.total = bill.total ∧
    moved.promptPublic + moved.hiddenSystem + moved.hiddenReasoning + moved.visible = moved.total ∧
    moved ≠ L.usage claimed := by
  refine ⟨rfl, ?_, fun same => ?_⟩
  · simp only [Layout.usage]; omega
  · have counts := congrArg Usage.hiddenReasoning same
    simp only [Layout.usage] at counts
    omega

/-- Nor can the block itself be shifted: with the public tokens that the client received and the
same lengths, the guest accepts one length of the hidden span only. -/
theorem moved_token_not_proved {H : Primitives R} {C D : Coins R} {B E : Block R} {W : Witness R}
    (accepted : GuestAccepts H C B W) (sameShown : E.shown = B.shown)
    (samePrompt : E.layout.promptLen = B.layout.promptLen)
    (sameReply : E.layout.replyLen = B.layout.replyLen)
    (sameSystem : E.layout.sysLen = B.layout.sysLen)
    (moved : E.layout.thinkLen ≠ B.layout.thinkLen) (V : Witness R) : ¬ GuestAccepts H D E V := by
  intro other
  have size := accepted.shownSize
  have otherSize := other.shownSize
  obtain ⟨_, _, _, _⟩ := accepted.shape
  obtain ⟨_, _, _, _⟩ := other.shape
  rw [sameShown] at otherSize
  unfold Layout.publicLen Layout.length at *
  omega

/-! ## The hidden span is the reasoning -/

/-- If no hidden token ends the reasoning and the public token behind the span does (or the tape
ends there), the span is the reasoning from `think_start` to the first `</think>` or stop token. -/
theorem hidden_span_is_reasoning (profile : Profile) {L : Layout} (shape : L.WellFormed)
    (some : 0 < L.thinkLen) {tape : List Nat} (size : tape.length = L.length)
    (clean : ∀ v ∈ L.thinkTokens tape, profile.endsReasoning v = false)
    (follow : L.thinkStart + L.thinkLen = L.length ∨
      (L.look (L.publicTokens tape) (L.thinkStart + L.thinkLen)).any profile.endsReasoning = true) :
    IsReasoning profile tape L.thinkStart L.thinkLen ∧
      L.thinkLen = reasoningLength profile tape L.thinkStart := by
  have inside : L.thinkStart + L.thinkLen ≤ tape.length := by
    obtain ⟨_, _, _, _⟩ := shape; unfold Layout.length at *; omega
  have seen : L.Public (L.thinkStart + L.thinkLen) := by
    obtain ⟨_, _, _, _⟩ := shape
    unfold Layout.Public Layout.InSystem Layout.InThink; omega
  rw [L.look_eq shape size, ite_eq_left seen, ← size] at follow
  exact ⟨⟨clean, follow⟩, (is_reasoning_iff profile inside).mp ⟨clean, follow⟩⟩

/-- For an accepted proof: with `</think>` and all stop tokens on the forbidden list, and one of
them as the public token behind the span, the billed reasoning length is the one of the sealed
tape. -/
theorem accepted_span_is_reasoning (profile : Profile) {H : Primitives R} {C : Coins R}
    {B : Block R} {W : Witness R} (accepted : GuestAccepts H C B W) (some : 0 < B.layout.thinkLen)
    (forbids : ∀ v, profile.endsReasoning v = true → v ∈ B.forbiddenThink)
    (follow : B.layout.thinkStart + B.layout.thinkLen = B.layout.length ∨
      (B.layout.look B.shown (B.layout.thinkStart + B.layout.thinkLen)).any
        profile.endsReasoning = true) (cached : Nat) :
    (B.layout.usage cached).hiddenReasoning =
      reasoningLength profile (B.request W).tape B.layout.thinkStart := by
  obtain ⟨size, shown, _, think⟩ := B.layout.view_assembled accepted.shape accepted.shownSize
    accepted.systemSize accepted.thinkSize
  rw [request_tape]
  refine (hidden_span_is_reasoning profile accepted.shape some size ?_ (shown.symm ▸ follow)).2
  rw [think]
  intro v member
  cases ends : profile.endsReasoning v with
  | false => rfl
  | true => exact absurd (forbids v ends) (accepted.thinkClean v member)

/-! ## Score dilution -/

/-- The terms of the equation that carry the score: judged marks, end mark and weighed noise. -/
def scoreTerms (C : Challenge R) (promptLen : Nat) (tape : List Nat) : R :=
  ∑ t < C.rows - C.row0, C.r t * (C.kJudged * (requestRow C promptLen tape t).judged +
    C.kEnd * (requestRow C promptLen tape t).last +
    C.kNoise * (requestRow C promptLen tape t).weighed)

/-- FL2's value is a constant, a linear form in the tokens, and the score terms. -/
theorem full_value_score (C : Challenge R) (promptLen : Nat) (tape : List Nat)
    (begins : C.row0 ≤ C.rows) :
    fullValue C promptLen tape = C.kG * C.scoreG + C.kK * C.scoreK + closing C tape.length +
      (∑ t < C.rows - C.row0, C.r t * (C.kToken * tokenAt tape t + C.kNext * tokenAt tape (t + 1))) +
      scoreTerms C promptLen tape := by
  have parts : (∑ t < C.rows - C.row0, C.r t * rowValue C (requestRow C promptLen tape t)) =
      (∑ t < C.rows - C.row0, C.r t * (C.kToken * tokenAt tape t + C.kNext * tokenAt tape (t + 1))) +
        scoreTerms C promptLen tape := by
    rw [scoreTerms, ← sum_add]
    exact sum_congr fun t _ => by simp only [rowValue, requestRow]; grind
  rw [fullValue, sum_from_row0 C promptLen tape begins, parts]
  grind

/-- **No dilution by a system prompt.** Tapes that differ in hidden system tokens only have the
same score terms. -/
theorem score_ignores_system (C : Challenge R) {L : Layout} (shape : L.WellFormed)
    {shown system other think : List Nat} (shownSize : shown.length = L.publicLen)
    (systemSize : system.length = L.sysLen) (otherSize : other.length = L.sysLen)
    (thinkSize : think.length = L.thinkLen) :
    scoreTerms C L.promptLen (L.assemble shown system think) =
      scoreTerms C L.promptLen (L.assemble shown other think) := by
  have size := (L.view_assembled shape shownSize systemSize thinkSize).1
  have sizeOther := (L.view_assembled shape shownSize otherSize thinkSize).1
  have same : ∀ t, L.promptLen ≤ t →
      tokenAt (L.assemble shown system think) t = tokenAt (L.assemble shown other think) t := by
    intro t low
    have outside : ¬ L.InSystem t := by
      obtain ⟨_, _, _, _⟩ := shape; unfold Layout.InSystem; omega
    simp only [tokenAt, List.getD_eq_getElem?_getD,
      L.getElem?_assemble shape shownSize systemSize thinkSize,
      L.getElem?_assemble shape shownSize otherSize thinkSize, outside, ite_false]
  refine sum_congr fun t _ => ?_
  simp only [requestRow, size, sizeOther]
  by_cases judged : Judged L.promptLen L.length t
  · simp only [weighed, same (t + 1) judged.1]
  · simp only [judged, ite_false]

/-- A hidden system token enters the equation through the two token columns alone. -/
theorem system_term_linear (C : Coins R) {L : Layout} (shape : L.WellFormed) {t : Nat}
    (hidden : L.InSystem t) (v : Nat) :
    tokenTerm C L.promptLen t v = C.kToken * C.r t * v + C.kNext * C.before t * v := by
  have early : ¬ L.promptLen ≤ t := by
    obtain ⟨_, _, _, _⟩ := shape; unfold Layout.InSystem at hidden; omega
  rw [tokenTerm, ite_eq_right early]
  grind

/-- No row that predicts a hidden system token is judged. -/
theorem system_row_not_judged {L : Layout} (shape : L.WellFormed) {t : Nat} (hidden : L.InSystem t) :
    ¬ Judged L.promptLen L.length (t - 1) := by
  obtain ⟨_, _, _, _⟩ := shape
  unfold Judged Layout.InSystem at *; omega

/-- Every row that predicts a hidden think token is judged, so the reasoning shares the score's
budget with the visible reply. -/
theorem think_row_judged {L : Layout} (shape : L.WellFormed) {t : Nat} (hidden : L.InThink t) :
    Judged L.promptLen L.length (t - 1) := by
  obtain ⟨_, _, _, _⟩ := shape
  unfold Judged Layout.InThink Layout.length at *; omega

/-- As many rows are judged as the reply has tokens, whatever the prompt. -/
theorem judged_rows_count {L : Layout} (shape : L.WellFormed) :
    ((List.range L.length).filter fun t => Judged L.promptLen L.length t).length = L.replyLen := by
  have interval : ∀ count, ((List.range count).filter fun t =>
      Judged L.promptLen L.length t).length = min count (L.length - 1) - (L.promptLen - 1) := by
    intro count
    induction count with
    | zero => simp
    | succ count step =>
      rw [List.range_succ, List.filter_append, List.length_append, step]
      by_cases judged : Judged L.promptLen L.length count <;>
        simp only [List.filter_cons, List.filter_nil, judged, decide_true, decide_false, ite_true,
          Bool.false_eq_true, ite_false, List.length_cons, List.length_nil] <;>
        unfold Judged at judged <;> have := shape.1 <;> omega
  rw [interval]
  have prompt := shape.1
  have reply := shape.2.1
  unfold Layout.length
  omega

/-! ## The mask -/

/-- **One-time pad.** For every public scalar and value, each choice of hidden tokens is explained
by exactly one mask. So under a uniform mask the value is equally likely for all of them. -/
theorem one_mask_per_value (C : Coins R) (L : Layout) (scalar value : R) (system think : List Nat) :
    ∃ mask, scalar + hiddenValue C L system think + mask = value ∧
      ∀ other, scalar + hiddenValue C L system think + other = value → other = mask :=
  ⟨value - (scalar + hiddenValue C L system think), by grind, fun other same => by grind⟩

end FlashProveServe.LinearSplit
