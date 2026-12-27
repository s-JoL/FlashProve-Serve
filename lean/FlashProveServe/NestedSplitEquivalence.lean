import FlashProveServe.LinearSplitEquivalence

/-!
# The split for a chat whose turns share spans

In a nested batch of FL2 the spans of a slot, 32 rows each, form trees in preorder, and a turn sees
its own spans and their ancestors (`spec/ENDS.md` section 7; `verifier/src/layout.rs`, `describe`;
`verifier/src/requests.rs`, `fn input`). A chat then lays its common history once. This file proves
which number FL2's client equation gives such a turn, that the number still splits into a public and
a hidden part, now for any number of hidden spans, and what follows for a chat and its bills.

**The row map.** Let a turn share `h` spans and have its first own span at `f`, with spans of `B`
rows and `H = B h`. Token `t` has the weight of row `t` if `t < H`, and of row `B f + (t - H)`
otherwise (`Place.row`). On the tables this is `rh[..h] ++ rh[f..]` with the same `rl`
(`weight_mapped`). A shared token has the weight of the row at its *depth*, which is not the row on
which its text lies unless the tree is the first of its slot and nothing lies between.

* `one_ancestor_per_depth`, `sum_path`, `history_is_shared`: FL2's prover adds the ancestors up
  where they lie, FL2's client at the rows of their depths. Both sums are the same.
* `nested_is_history`: the nested value plus `k3·Σ_{t<H} r(t)·x_{t+1}` is version 1's value of the
  whole history under the mapped weights. The row map alone does not give equality, since a shared
  row has no term for its next token.
* `nested_split`, `nested_split_fl2`: public part + hidden part + mask = FL2's value of the turn,
  wherever the hidden spans lie.
* `turn_accepts_iff`: the guest accepts a turn iff FL2's relation holds for its full tape.
* `one_system_prompt`, `one_digest_one_text`, `turn_in_proof_or_collision`: one proof for a chat,
  one system prompt in all its turns, and an earlier thought is the one that was billed.
* `shared_text_once`: a hidden text under shared rows adds one number to all turns that share it.
* `turn_usage_conserved`, `turn_counts_unique`, `moved_token_not_accepted`,
  `own_thought_is_reasoning`, `flat_bill_unchanged`: the six fields of each turn.

What `LinearSplitEquivalence` says about its algebra, its assumptions and what it leaves out holds
here too. That the text on a turn's path is the turn's history is a hypothesis of
`history_is_shared`: FL2's equation makes sure of it, by its soundness and not by this file.
-/
namespace FlashProveServe.NestedSplit

open Lean.Grind LinearSplit

variable {R : Type} [CommRing R]

local instance : NatCast R := Semiring.natCast

/-! ## The spans of a slot are trees -/

/-- The depths of a slot's spans, in their order: the first is a root, and none is more than one
deeper than the span before it (`verifier/src/layout.rs`, `describe`). -/
structure Preorder (depth : Nat → Nat) : Prop where
  root : depth 0 = 0
  step : ∀ s, depth (s + 1) ≤ depth s + 1

/-- Span `s` sees the keys of span `k`: `k ≤ s ≤ last[k]`, so no span behind `k` up to `s` is as
shallow as `k`. -/
def Sees (depth : Nat → Nat) (s k : Nat) : Prop :=
  k ≤ s ∧ ∀ j, j < s + 1 → k < j → depth k < depth j

instance (depth : Nat → Nat) (s k : Nat) : Decidable (Sees depth s k) := by
  unfold Sees; infer_instance

/-- The latest span up to `s` of depth `d`. -/
def ancestor (depth : Nat → Nat) : Nat → Nat → Nat
  | 0, _ => 0
  | s + 1, d => if d = depth (s + 1) then s + 1 else ancestor depth s d

theorem sees_step (depth : Nat → Nat) {s k : Nat} (earlier : k ≤ s) :
    Sees depth (s + 1) k ↔ Sees depth s k ∧ depth k < depth (s + 1) := by
  constructor
  · rintro ⟨_, below⟩
    exact ⟨⟨earlier, fun j low => below j (by omega)⟩, below (s + 1) (by omega) (by omega)⟩
  · rintro ⟨⟨_, below⟩, last⟩
    refine ⟨by omega, fun j low high => ?_⟩
    by_cases same : j = s + 1
    · exact same ▸ last
    · exact below j (by omega) high

theorem sees_self (depth : Nat → Nat) (s : Nat) : Sees depth s s :=
  ⟨Nat.le_refl s, fun j low high => by omega⟩

/-- A span sees one span of each depth down to its own, itself among them, and no others. -/
theorem one_ancestor_per_depth {depth : Nat → Nat} (tree : Preorder depth) {s d k : Nat}
    (inside : d ≤ depth s) : Sees depth s k ∧ depth k = d ↔ k = ancestor depth s d := by
  induction s generalizing d with
  | zero =>
    have := tree.root
    constructor
    · rintro ⟨⟨low, _⟩, _⟩; exact Nat.le_zero.mp low
    · rintro rfl; exact ⟨sees_self depth 0, by simp only [ancestor]; omega⟩
  | succ s step =>
    have grows := tree.step s
    unfold ancestor
    split
    · rename_i own
      constructor
      · rintro ⟨sees, same⟩
        by_cases last : k = s + 1
        · exact last
        · have := ((sees_step depth (by have := sees.1; omega)).mp sees).2; omega
      · rintro rfl; exact ⟨sees_self depth _, own.symm⟩
    · rename_i other
      have found := step (d := d) (by omega)
      constructor
      · rintro ⟨sees, same⟩
        have earlier : k ≤ s := by
          have := sees.1
          by_cases last : k = s + 1
          · exact absurd (last ▸ same).symm other
          · omega
        exact found.mp ⟨((sees_step depth earlier).mp sees).1, same⟩
      · intro same
        obtain ⟨sees, level⟩ := found.mpr same
        exact ⟨(sees_step depth sees.1).mpr ⟨sees, by omega⟩, level⟩

/-- So a sum over the spans that a span sees, down to some depth, is a sum over depths. -/
theorem sum_path {depth : Nat → Nat} (tree : Preorder depth) (f : Nat → R) {s levels : Nat}
    (inside : levels ≤ depth s + 1) :
    (∑ k < s + 1, if Sees depth s k ∧ depth k < levels then f k else 0) =
      ∑ d < levels, f (ancestor depth s d) := by
  induction s generalizing levels with
  | zero =>
    have root := tree.root
    have self := sees_self depth 0
    obtain rfl | rfl : levels = 0 ∨ levels = 1 := by omega
    · simp only [sumTo, Nat.not_lt_zero, and_false, ite_false]; grind
    · simp only [sumTo, root, self, ancestor]; grind
  | succ s step =>
    have grows := tree.step s
    have self := sees_self depth (s + 1)
    have earlier : (∑ k < s + 1, if Sees depth (s + 1) k ∧ depth k < levels then f k else 0) =
        ∑ d < min levels (depth (s + 1)), f (ancestor depth s d) := by
      rw [← step (by omega)]
      refine sum_congr fun k low => ?_
      have same := sees_step depth (s := s) (k := k) (by omega)
      by_cases sees : Sees depth s k <;> by_cases high : depth k < levels <;>
        by_cases deep : depth k < depth (s + 1) <;> simp [same, sees, high, deep] <;> omega
    rw [sumTo, earlier]
    by_cases whole : levels = depth (s + 1) + 1
    · subst whole
      have before : (∑ d < depth (s + 1), f (ancestor depth (s + 1) d)) =
          ∑ d < depth (s + 1), f (ancestor depth s d) :=
        sum_congr fun d low => by rw [ancestor, ite_eq_right (by omega)]
      have top : ancestor depth (s + 1) (depth (s + 1)) = s + 1 := by rw [ancestor, ite_eq_left rfl]
      rw [Nat.min_eq_right (Nat.le_succ _), sumTo, before, top,
        ite_eq_left ⟨self, Nat.lt_succ_self _⟩]
    · have upTo : min levels (depth (s + 1)) = levels := by omega
      rw [upTo, ite_eq_right (by omega)]
      have same : (∑ d < levels, f (ancestor depth (s + 1) d)) =
          ∑ d < levels, f (ancestor depth s d) :=
        sum_congr fun d low => by rw [ancestor, ite_eq_right (by omega)]
      rw [same]; grind

/-! ## The row map -/

theorem sum_blocks (blocks size : Nat) (f : Nat → R) :
    (∑ d < blocks, ∑ l < size, f (d * size + l)) = ∑ t < blocks * size, f t := by
  induction blocks with
  | zero => simp only [Nat.zero_mul, sumTo]
  | succ blocks step => rw [sumTo, step, Nat.succ_mul, sum_append]

/-- Where a turn lies in its slot, in spans: its first own span, and how many spans of its ancestors
it shares. -/
structure Place where
  first : Nat
  shared : Nat
  deriving DecidableEq

/-- The row whose weight token `t` gets, for spans of `size` rows. A shared token gets that of the
row at its own depth, wherever in the slot its text lies. A token of the turn's own gets that of the
row on which it lies. -/
def Place.row (at_ : Place) (size t : Nat) : Nat :=
  if t < at_.shared * size then t else at_.first * size + (t - at_.shared * size)

/-- The same map on the high halves of the weights. -/
def Place.high (at_ : Place) (rh : List R) : List R := rh.take at_.shared ++ rh.drop at_.first

theorem weight_mapped (at_ : Place) {rh rl : List R} (span : 0 < rl.length)
    (preorder : at_.shared ≤ at_.first) (inside : at_.first ≤ rh.length) (t : Nat) :
    weight (at_.high rh) rl t = weight rh rl (at_.row rl.length t) := by
  have size : (rh.take at_.shared).length = at_.shared := by rw [List.length_take]; omega
  unfold weight Place.row Place.high
  by_cases early : t < at_.shared * rl.length
  · have block : t / rl.length < at_.shared := (Nat.div_lt_iff_lt_mul span).mpr early
    simp only [early, ite_true, List.getD_eq_getElem?_getD]
    rw [List.getElem?_append_left (by omega), List.getElem?_take, ite_eq_left block]
  · obtain ⟨own, rfl⟩ := Nat.exists_eq_add_of_le (Nat.not_lt.mp early)
    have left : (at_.shared * rl.length + own) / rl.length = at_.shared + own / rl.length := by
      rw [Nat.add_comm, Nat.add_mul_div_right _ _ span, Nat.add_comm]
    have right : (at_.first * rl.length + own) / rl.length = at_.first + own / rl.length := by
      rw [Nat.add_comm, Nat.add_mul_div_right _ _ span, Nat.add_comm]
    simp only [early, ite_false, Nat.add_sub_cancel_left, left, right, List.getD_eq_getElem?_getD,
      Nat.mul_add_mod_self_right]
    rw [List.getElem?_append_right (by rw [size]; exact Nat.le_add_right _ _), size,
      Nat.add_sub_cancel_left, List.getElem?_drop]

/-! ## FL2's equation for a nested request, by rows -/

/-- The token rows that a turn shares, `32 h` in FL2. -/
def Place.sharedRows (at_ : Place) (C : Coins R) : Nat := at_.shared * C.rl.length

/-- The slot's row at which a turn's own rows begin. -/
def Place.ownRows (at_ : Place) (C : Coins R) : Nat := at_.first * C.rl.length

/-- What FL2's line `input` demands of a place (`verifier/src/requests.rs`, `fn input`): the shared
spans lie ahead in the slot, some token of the prompt is the turn's own, and its own tokens fit. -/
structure Place.Fits (at_ : Place) (C : Coins R) (promptLen length : Nat) : Prop where
  span : 0 < C.rl.length
  ahead : at_.shared ≤ at_.first
  prompt : at_.sharedRows C < promptLen
  reply : promptLen < length
  rows : at_.ownRows C + length ≤ C.rows + 1 + at_.sharedRows C

/-- Row `j` of the slot as `input` writes it for a turn: under the shared rows the token alone, then
zeros, then the turn's own rows. -/
def nestedRow (C : Challenge R) (at_ : Place) (promptLen : Nat) (tape : List Nat) (j : Nat) :
    InputRow R :=
  if j < at_.sharedRows C.toCoins then ⟨tokenAt tape j, 0, 0, 0, 0⟩
  else if j < at_.ownRows C.toCoins then ⟨0, 0, 0, 0, 0⟩
  else requestRow C promptLen tape (at_.sharedRows C.toCoins + (j - at_.ownRows C.toCoins))

/-- The safeguard's question ends `q + 1` rows behind the last judged row, one of the turn's own. -/
def nestedClosing (C : Challenge R) (at_ : Place) (length : Nat) : R :=
  match C.question with
  | none => 0
  | some q => C.kClose * (1 + if C.marked then 2 else 0) *
      weight C.rh C.rl (at_.ownRows C.toCoins + (length - at_.sharedRows C.toCoins - 2) + (q + 1))

/-- FL2's client value of a turn without the mask, summed over the rows of the slot. -/
def nestedValue (C : Challenge R) (at_ : Place) (promptLen : Nat) (tape : List Nat) : R :=
  C.kG * C.scoreG + C.kK * C.scoreK + nestedClosing C at_ tape.length +
    ∑ j < C.rows, weight C.rh C.rl j * rowValue C (nestedRow C at_ promptLen tape j)

/-! ## The full history under the mapped weights -/

/-- The coins under which the turn's whole history is one flat request from row 0 on. -/
def Place.unroll (at_ : Place) (C : Coins R) : Coins R := { C with rh := at_.high C.rh, row0 := 0 }

def unrolled (C : Challenge R) (at_ : Place) : Challenge R :=
  { C with toCoins := at_.unroll C.toCoins }

variable {C : Challenge R} {at_ : Place} {promptLen count : Nat}

/-- What a flat client pays for the next tokens of the shared rows, and a nested one does not. -/
def sharedNext (C : Coins R) (at_ : Place) (tape : List Nat) : R :=
  ∑ t < at_.sharedRows C, weight C.rh C.rl t * (C.kNext * tokenAt tape (t + 1))

omit [CommRing R] in
theorem Place.Fits.inside (fits : at_.Fits C.toCoins promptLen count) :
    at_.first ≤ C.rh.length ∧ at_.sharedRows C.toCoins ≤ at_.ownRows C.toCoins ∧
      at_.ownRows C.toCoins ≤ C.rows := by
  obtain ⟨span, ahead, prompt, reply, rows⟩ := fits
  have order := Nat.mul_le_mul_right C.rl.length ahead
  unfold Place.ownRows Place.sharedRows Coins.rows at *
  refine ⟨Nat.le_of_mul_le_mul_right (c := C.rl.length) (by omega) span, order, by omega⟩

omit [CommRing R] in
theorem unrolled_rows (fits : at_.Fits C.toCoins promptLen count) :
    (unrolled C at_).rows = at_.sharedRows C.toCoins + (C.rows - at_.ownRows C.toCoins) := by
  have inside := fits.inside.1
  have ahead := fits.ahead
  have size : (at_.high C.rh).length = at_.shared + (C.rh.length - at_.first) := by
    simp only [Place.high, List.length_append, List.length_take, List.length_drop]; omega
  show (at_.high C.rh).length * C.rl.length = _
  rw [size, Nat.add_mul, Nat.sub_mul]
  rfl

theorem unrolled_weight (fits : at_.Fits C.toCoins promptLen count) (t : Nat) :
    weight (unrolled C at_).rh (unrolled C at_).rl t =
      weight C.rh C.rl (at_.row C.rl.length t) :=
  weight_mapped at_ fits.span fits.ahead fits.inside.1 t

/-- **A nested turn is its full history.** FL2's value of a turn is that of the whole tape as one
flat request, if each token takes the weight of its row under `Place.row` and the shared rows leave
out the term of their next token. -/
theorem nested_is_history {tape : List Nat} (fits : at_.Fits C.toCoins promptLen tape.length) :
    nestedValue C at_ promptLen tape + sharedNext C.toCoins at_ tape =
      fullValue (unrolled C at_) promptLen tape := by
  obtain ⟨_, order, inside⟩ := fits.inside
  have rowCount := unrolled_rows fits
  have mapped := unrolled_weight fits
  have prompt := fits.prompt
  have reply := fits.reply
  have fit := fits.rows
  have early : ∀ t, t < at_.sharedRows C.toCoins → at_.row C.rl.length t = t := fun t low =>
    ite_eq_left low
  have late : ∀ t, at_.row C.rl.length (at_.sharedRows C.toCoins + t) =
      at_.ownRows C.toCoins + t := fun t => by
    show (if at_.sharedRows C.toCoins + t < at_.sharedRows C.toCoins then _
      else at_.ownRows C.toCoins + (at_.sharedRows C.toCoins + t - at_.sharedRows C.toCoins)) = _
    rw [ite_eq_right (Nat.not_lt.mpr (Nat.le_add_right _ _)), Nat.add_sub_cancel_left]
  have close : closing (unrolled C at_) tape.length = nestedClosing C at_ tape.length := by
    have same : (unrolled C at_).question = C.question := rfl
    unfold closing nestedClosing
    rw [same]
    cases C.question with
    | none => rfl
    | some q =>
      obtain ⟨rest, size⟩ := Nat.exists_eq_add_of_le
        (show at_.sharedRows C.toCoins + 2 ≤ tape.length by omega)
      have place : 0 + (tape.length - 2) + (q + 1) =
          at_.sharedRows C.toCoins + (rest + (q + 1)) := by omega
      have own : tape.length - at_.sharedRows C.toCoins - 2 = rest := by omega
      show C.kClose * (1 + if C.marked then 2 else 0) *
        weight (unrolled C at_).rh (unrolled C at_).rl (0 + (tape.length - 2) + (q + 1)) = _
      show _ = C.kClose * (1 + if C.marked then 2 else 0) *
        weight C.rh C.rl (at_.ownRows C.toCoins + (tape.length - at_.sharedRows C.toCoins - 2) +
          (q + 1))
      rw [mapped, place, late, own, Nat.add_assoc]
  have flat : (∑ j < (unrolled C at_).rows, weight (unrolled C at_).rh (unrolled C at_).rl j *
      rowValue (unrolled C at_) (inputRow (unrolled C at_) promptLen tape j)) =
      (∑ t < at_.sharedRows C.toCoins, weight C.rh C.rl t *
        (C.kToken * tokenAt tape t + C.kNext * tokenAt tape (t + 1))) +
      ∑ i < C.rows - at_.ownRows C.toCoins, weight C.rh C.rl (at_.ownRows C.toCoins + i) *
        rowValue C (requestRow C promptLen tape (at_.sharedRows C.toCoins + i)) := by
    rw [rowCount, sum_append]
    congr 1
    · refine sum_congr fun t low => ?_
      rw [mapped, early t low]
      have quiet : ¬ Judged promptLen tape.length t := by unfold Judged; omega
      show weight C.rh C.rl t * rowValue C (requestRow C promptLen tape (t - 0)) = _
      simp only [Nat.sub_zero, rowValue, requestRow, quiet, ite_false,
        show ¬ t + 2 = tape.length by omega]
      grind
    · refine sum_congr fun i _ => ?_
      rw [mapped, late]
      show _ * rowValue C (requestRow C promptLen tape (at_.sharedRows C.toCoins + i - 0)) = _
      rw [Nat.sub_zero]
  have nested : (∑ j < C.rows, weight C.rh C.rl j * rowValue C (nestedRow C at_ promptLen tape j)) =
      (∑ t < at_.sharedRows C.toCoins, weight C.rh C.rl t * (C.kToken * tokenAt tape t)) +
      ∑ i < C.rows - at_.ownRows C.toCoins, weight C.rh C.rl (at_.ownRows C.toCoins + i) *
        rowValue C (requestRow C promptLen tape (at_.sharedRows C.toCoins + i)) := by
    obtain ⟨gap, middle⟩ := Nat.exists_eq_add_of_le order
    obtain ⟨own, size⟩ := Nat.exists_eq_add_of_le inside
    rw [size, Nat.add_sub_cancel_left, sum_append, middle, sum_append, ← middle]
    have between : (∑ i < gap, weight C.rh C.rl (at_.sharedRows C.toCoins + i) *
        rowValue C (nestedRow C at_ promptLen tape (at_.sharedRows C.toCoins + i))) = 0 := by
      refine (sum_congr fun i low => ?_).trans (sum_zero gap)
      simp only [nestedRow, show ¬ at_.sharedRows C.toCoins + i < at_.sharedRows C.toCoins by omega,
        show at_.sharedRows C.toCoins + i < at_.ownRows C.toCoins by omega, ite_true, ite_false,
        rowValue]
      grind
    have sharedPart : (∑ t < at_.sharedRows C.toCoins, weight C.rh C.rl t *
        rowValue C (nestedRow C at_ promptLen tape t)) =
        ∑ t < at_.sharedRows C.toCoins, weight C.rh C.rl t * (C.kToken * tokenAt tape t) := by
      refine sum_congr fun t low => ?_
      simp only [nestedRow, low, ite_true, rowValue]
      grind
    have ownPart : (∑ i < own, weight C.rh C.rl (at_.ownRows C.toCoins + i) *
        rowValue C (nestedRow C at_ promptLen tape (at_.ownRows C.toCoins + i))) =
        ∑ i < own, weight C.rh C.rl (at_.ownRows C.toCoins + i) *
          rowValue C (requestRow C promptLen tape (at_.sharedRows C.toCoins + i)) := by
      refine sum_congr fun i _ => ?_
      simp only [nestedRow, show ¬ at_.ownRows C.toCoins + i < at_.sharedRows C.toCoins by omega,
        show ¬ at_.ownRows C.toCoins + i < at_.ownRows C.toCoins by omega, ite_false,
        Nat.add_sub_cancel_left]
    rw [between, sharedPart, ownPart]
    grind
  have parts : (∑ t < at_.sharedRows C.toCoins, weight C.rh C.rl t *
      (C.kToken * tokenAt tape t + C.kNext * tokenAt tape (t + 1))) =
      (∑ t < at_.sharedRows C.toCoins, weight C.rh C.rl t * (C.kToken * tokenAt tape t)) +
        sharedNext C.toCoins at_ tape := by
    rw [sharedNext, ← sum_add]
    exact sum_congr fun t _ => by grind
  rw [nestedValue, nested, fullValue, flat, parts, close]
  show _ = C.kG * C.scoreG + C.kK * C.scoreK + _ + _
  grind

/-! ## By tokens -/

/-- All that token `v` at position `t` adds to a nested turn: version 1's term under the mapped
weights, without the next-token part if the row ahead of the token is a shared one. -/
def nestedTerm (C : Coins R) (at_ : Place) (promptLen t v : Nat) : R :=
  C.kToken * (at_.unroll C).r t * v +
    (if t ≤ at_.sharedRows C then 0 else C.kNext * (at_.unroll C).before t * v) +
    if promptLen ≤ t then C.kNoise * (at_.unroll C).before t *
      (C.below v - C.below C.vocabulary * C.noise (t - 1) v) else 0

theorem nested_by_tokens {tape : List Nat} (fits : at_.Fits C.toCoins promptLen tape.length)
    (known : ∀ v ∈ tape, v < C.vocabulary) :
    nestedValue C at_ promptLen tape = lengthPart (unrolled C at_) promptLen tape.length +
      ∑ t < tape.length, nestedTerm C.toCoins at_ promptLen t (tokenAt tape t) := by
  have whole := nested_is_history fits
  have prompt := fits.prompt
  have reply := fits.reply
  have inside : (unrolled C at_).row0 + tape.length ≤ (unrolled C at_).rows + 1 := by
    have rowCount := unrolled_rows fits
    have own := fits.rows
    have := fits.inside.2.2
    show 0 + tape.length ≤ _
    omega
  have flat := full_value_by_tokens (unrolled C at_) (by omega) reply inside known
  let next : Nat → R := fun t => (unrolled C at_).before t * (C.kNext * tokenAt tape t)
  have extra : sharedNext C.toCoins at_ tape =
      ∑ t < tape.length, if t ≤ at_.sharedRows C.toCoins then next t else 0 := by
    have cut := sum_extend (show at_.sharedRows C.toCoins + 1 ≤ tape.length by omega)
      (f := fun t => if t ≤ at_.sharedRows C.toCoins then next t else 0)
      fun t low _ => ite_eq_right (by omega)
    have start : (unrolled C at_).before 0 = 0 := rfl
    rw [cut, sum_first]
    simp only [Nat.zero_le, ite_true, next, start]
    have same : sharedNext C.toCoins at_ tape =
        ∑ t < at_.sharedRows C.toCoins, if t + 1 ≤ at_.sharedRows C.toCoins then
          (unrolled C at_).before (t + 1) * (C.kNext * tokenAt tape (t + 1)) else 0 := by
      refine sum_congr fun t low => ?_
      rw [ite_eq_left (by omega)]
      show _ = weight (unrolled C at_).rh (unrolled C at_).rl (0 + t) * _
      rw [unrolled_weight fits, Nat.zero_add, show at_.row C.rl.length t = t from ite_eq_left low]
    rw [same]
    grind
  have terms :
      (∑ t < tape.length, tokenTerm (unrolled C at_).toCoins promptLen t (tokenAt tape t)) =
      (∑ t < tape.length, nestedTerm C.toCoins at_ promptLen t (tokenAt tape t)) +
        ∑ t < tape.length, if t ≤ at_.sharedRows C.toCoins then next t else 0 := by
    rw [← sum_add]
    refine sum_congr fun t _ => ?_
    show C.kToken * (at_.unroll C.toCoins).r t * _ + C.kNext * (at_.unroll C.toCoins).before t * _ +
      (if promptLen ≤ t then C.kNoise * (at_.unroll C.toCoins).before t *
        (C.below _ - C.below C.vocabulary * C.noise (t - 1) _) else 0) = _
    simp only [nestedTerm, next, show (unrolled C at_).toCoins = at_.unroll C.toCoins from rfl]
    split <;> split <;> grind
  rw [flat, terms, extra] at whole
  grind

/-! ## FL2's prover: the history of a turn -/

/-- FL2's prover weighs a turn's ancestors where they lie (`functions/ends/layout.py`, `history`):
of the spans ahead of the turn it takes those that the turn's first span sees, each with the weights
of the rows at its depth. -/
def history (C : Coins R) (depth slot : Nat → Nat) (first : Nat) : R :=
  ∑ k < first, if Sees depth first k then
    ∑ l < C.rl.length, weight C.rh C.rl (depth k * C.rl.length + l) * slot (k * C.rl.length + l)
  else 0

/-- That is the client's sum over the shared rows, if the turn's text is what lies on its path. -/
theorem history_is_shared (C : Coins R) {depth slot : Nat → Nat} (tree : Preorder depth)
    {first : Nat} {tape : List Nat} (text : ∀ d < depth first, ∀ l < C.rl.length,
      tokenAt tape (d * C.rl.length + l) = slot (ancestor depth first d * C.rl.length + l)) :
    history C depth slot first =
      ∑ t < depth first * C.rl.length, weight C.rh C.rl t * tokenAt tape t := by
  let block : Nat → R := fun k =>
    ∑ l < C.rl.length, weight C.rh C.rl (depth k * C.rl.length + l) * slot (k * C.rl.length + l)
  have path := sum_path tree block (Nat.le_succ (depth first))
  have ahead : history C depth slot first =
      ∑ k < first, if Sees depth first k ∧ depth k < depth first then block k else 0 := by
    refine sum_congr fun k low => ?_
    by_cases sees : Sees depth first k
    · have higher := sees.2 first (Nat.lt_succ_self _) low
      simp only [sees, higher, and_self, ite_true, block]
    · simp only [sees, false_and, ite_false]
  rw [sumTo, ← ahead, ite_eq_right (by omega)] at path
  rw [← sum_blocks]
  have same : (∑ d < depth first, block (ancestor depth first d)) = ∑ d < depth first,
      ∑ l < C.rl.length, weight C.rh C.rl (d * C.rl.length + l) *
        tokenAt tape (d * C.rl.length + l) := by
    refine sum_congr fun d low => sum_congr fun l inside => ?_
    have level := ((one_ancestor_per_depth tree (Nat.le_of_lt low)).mpr rfl).2
    rw [level, text d low l inside]
  rw [← same, ← path]
  grind

/-! ## Any number of hidden spans -/

inductive Kind where
  /-- The provider's system prompt. -/
  | system
  /-- The hidden thought of an earlier turn, which this turn's prompt repeats. -/
  | past
  /-- The hidden thought of the turn itself. -/
  | think
  deriving DecidableEq

/-- The order in which kinds stand in a tape: `system`, `past`, `think`. Only `past` may stand there
more than once. -/
def Kind.Before (first second : Kind) : Prop := first ≠ .think ∧ second ≠ .system

/-- A hidden span of a turn's tape and the commitment to its text. -/
structure Span where
  kind : Kind
  start : Nat
  len : Nat
  digest : Bytes
  deriving DecidableEq

def Span.Covers (s : Span) (t : Nat) : Prop := s.start ≤ t ∧ t < s.start + s.len

instance (s : Span) (t : Nat) : Decidable (s.Covers t) := by unfold Span.Covers; infer_instance

/-- Hidden spans lie one behind the other between the first token and `limit`. The lists of this
file have the last span first. -/
def Ordered : Nat → List Span → Prop
  | _, [] => True
  | limit, s :: earlier =>
    0 < s.start ∧ 0 < s.len ∧ s.start + s.len ≤ limit ∧ Ordered s.start earlier

def hiddenLen : List Span → Nat
  | [] => 0
  | s :: earlier => hiddenLen earlier + s.len

def Hidden (spans : List Span) (t : Nat) : Prop := ∃ s ∈ spans, s.Covers t

instance (spans : List Span) (t : Nat) : Decidable (Hidden spans t) := by
  unfold Hidden; infer_instance

/-- The guest's tape: the public tokens with the hidden texts put in, the first span first. -/
def fill (text : Span → List Nat) : List Span → List Nat → List Nat
  | [], shown => shown
  | s :: earlier, shown => insertAt s.start (text s) (fill text earlier shown)

/-- The public tokens of a tape. -/
def bare : List Span → List Nat → List Nat
  | [], tape => tape
  | s :: earlier, tape => bare earlier (removeAt s.start s.len tape)

/-- The place of the public token of position `t` in the list of public tokens. -/
def shownIndex : List Span → Nat → Nat
  | [], t => t
  | s :: earlier, t => shownIndex earlier (if s.start + s.len ≤ t then t - s.len else t)

/-- A sum over hidden spans. -/
def overSpans (f : Span → R) : List Span → R
  | [] => 0
  | s :: earlier => overSpans f earlier + f s

theorem ordered_inside {limit : Nat} {spans : List Span} (ordered : Ordered limit spans) :
    ∀ s ∈ spans, 0 < s.start ∧ 0 < s.len ∧ s.start + s.len ≤ limit := by
  induction spans generalizing limit with
  | nil => nofun
  | cons last earlier step =>
    obtain ⟨start, len, inside, rest⟩ := ordered
    refine List.forall_mem_cons.mpr ⟨⟨start, len, inside⟩, fun s member => ?_⟩
    have := step rest s member
    omega

theorem hidden_len_le {limit : Nat} {spans : List Span} (ordered : Ordered limit spans) :
    hiddenLen spans ≤ limit := by
  induction spans generalizing limit with
  | nil => exact Nat.zero_le _
  | cons last earlier step =>
    obtain ⟨_, _, _, rest⟩ := ordered
    have := step rest
    unfold hiddenLen
    omega

/-- Putting texts into the public tokens gives a tape that has them at their places and nothing else
new. -/
theorem fill_view {text : Span → List Nat} {limit : Nat} {spans : List Span} {shown : List Nat}
    (ordered : Ordered limit spans) (sizes : ∀ s ∈ spans, (text s).length = s.len)
    (room : limit ≤ shown.length + hiddenLen spans) :
    (fill text spans shown).length = shown.length + hiddenLen spans ∧
      bare spans (fill text spans shown) = shown ∧
      ∀ s ∈ spans, slice s.start s.len (fill text spans shown) = text s := by
  induction spans generalizing limit with
  | nil => exact ⟨rfl, rfl, nofun⟩
  | cons last earlier step =>
    obtain ⟨_, _, inside, rest⟩ := ordered
    obtain ⟨own, others⟩ := List.forall_mem_cons.mp sizes
    unfold hiddenLen at room
    obtain ⟨size, back, texts⟩ := step rest others (by omega)
    have place : last.start ≤ (fill text earlier shown).length := by omega
    have undo := remove_inserted (span := text last) place
    rw [own] at undo
    refine ⟨?_, ?_, List.forall_mem_cons.mpr ⟨undo.2, fun s member => ?_⟩⟩
    · rw [fill, insertAt_length place, size, own, hiddenLen]; omega
    · rw [bare, fill, undo.1, back]
    · have before := (ordered_inside rest s member).2.2
      rw [← texts s member]
      refine List.ext_getElem? fun t => ?_
      rw [getElem?_slice, getElem?_slice, fill, getElem?_insertAt place]
      split
      · rw [ite_eq_left (by omega)]
      · rfl

theorem fill_congr {text other : Span → List Nat} {spans : List Span}
    (same : ∀ s ∈ spans, text s = other s) (shown : List Nat) :
    fill text spans shown = fill other spans shown := by
  induction spans with
  | nil => rfl
  | cons last earlier step =>
    obtain ⟨own, others⟩ := List.forall_mem_cons.mp same
    rw [fill, fill, own, step others]

/-- A tape is its public tokens and its hidden texts, put together again. -/
theorem fill_bare {limit : Nat} {spans : List Span} {tape : List Nat}
    (ordered : Ordered limit spans) (room : limit ≤ tape.length) :
    fill (fun s => slice s.start s.len tape) spans (bare spans tape) = tape ∧
      (bare spans tape).length + hiddenLen spans = tape.length := by
  induction spans generalizing limit tape with
  | nil => exact ⟨rfl, rfl⟩
  | cons last earlier step =>
    obtain ⟨_, _, inside, rest⟩ := ordered
    have place : last.start + last.len ≤ tape.length := by omega
    have size := removeAt_length place
    obtain ⟨back, count⟩ := step (tape := removeAt last.start last.len tape) rest (by omega)
    refine ⟨?_, by rw [bare, hiddenLen]; omega⟩
    have same : fill (fun s => slice s.start s.len tape) earlier
        (bare earlier (removeAt last.start last.len tape)) =
        removeAt last.start last.len tape := by
      refine (fill_congr (fun s member => ?_) _).trans back
      have before := (ordered_inside rest s member).2.2
      refine List.ext_getElem? fun t => ?_
      rw [getElem?_slice, getElem?_slice, getElem?_removeAt _ (by omega)]
      split
      · rw [ite_eq_left (by omega)]
      · rfl
    rw [bare, fill, same, insert_removed place]

/-- At a public position, a client that counts finds the token of the tape. -/
theorem fill_public {text : Span → List Nat} {limit : Nat} {spans : List Span} {shown : List Nat}
    (ordered : Ordered limit spans) (sizes : ∀ s ∈ spans, (text s).length = s.len)
    (room : limit ≤ shown.length + hiddenLen spans) {t : Nat} (seen : ¬ Hidden spans t) :
    (fill text spans shown)[t]? = shown[shownIndex spans t]? := by
  induction spans generalizing limit t with
  | nil => rfl
  | cons last earlier step =>
    obtain ⟨_, _, inside, rest⟩ := ordered
    obtain ⟨own, others⟩ := List.forall_mem_cons.mp sizes
    unfold hiddenLen at room
    have size := (fill_view (shown := shown) rest others (by omega)).1
    have place : last.start ≤ (fill text earlier shown).length := by omega
    have outside : ¬ last.Covers t := fun covers => seen ⟨last, List.mem_cons_self .., covers⟩
    rw [fill, getElem?_insertAt place, shownIndex, own]
    unfold Span.Covers at outside
    by_cases behind : last.start + last.len ≤ t
    · rw [ite_eq_right (by omega), ite_eq_right (by omega), ite_eq_left behind]
      refine step rest others (by omega) ?_
      rintro ⟨s, member, covers⟩
      have := ordered_inside rest s member
      unfold Span.Covers at covers
      omega
    · rw [ite_eq_left (by omega), ite_eq_right behind]
      exact step rest others (by omega) fun ⟨s, member, covers⟩ =>
        seen ⟨s, List.mem_cons_of_mem _ member, covers⟩

theorem over_spans_congr {f g : Span → R} {spans : List Span} (same : ∀ s ∈ spans, f s = g s) :
    overSpans f spans = overSpans g spans := by
  induction spans with
  | nil => rfl
  | cons last earlier step =>
    obtain ⟨own, others⟩ := List.forall_mem_cons.mp same
    rw [overSpans, overSpans, own, step others]

/-- A sum over positions is one over the public positions and one for each hidden span. -/
theorem sum_public {limit count : Nat} {spans : List Span} (ordered : Ordered limit spans)
    (room : limit ≤ count) (f : Nat → R) :
    sumTo count f = (∑ t < count, if Hidden spans t then 0 else f t) +
      overSpans (fun s => ∑ i < s.len, f (s.start + i)) spans := by
  induction spans generalizing limit with
  | nil =>
    have none : ∀ t, ¬ Hidden [] t := fun t ⟨_, member, _⟩ => nomatch member
    simp only [none, ite_false, overSpans]
    grind
  | cons last earlier step =>
    obtain ⟨_, _, inside, rest⟩ := ordered
    rw [step rest (by omega), sum_span (start := last.start) (size := last.len) (by omega),
      overSpans]
    have own : (∑ i < last.len, if Hidden earlier (last.start + i) then 0 else
        f (last.start + i)) = ∑ i < last.len, f (last.start + i) := by
      refine sum_congr fun i _ => ite_eq_right ?_
      rintro ⟨s, member, covers⟩
      have := ordered_inside rest s member
      unfold Span.Covers at covers
      omega
    have others : (∑ t < count, if last.start ≤ t ∧ t < last.start + last.len then 0 else
        if Hidden earlier t then 0 else f t) =
        ∑ t < count, if Hidden (last :: earlier) t then 0 else f t := by
      refine sum_congr fun t _ => ?_
      have either : Hidden (last :: earlier) t ↔ last.Covers t ∨ Hidden earlier t := by
        simp only [Hidden, List.mem_cons, exists_eq_or_imp]
      by_cases first : last.Covers t <;> by_cases second : Hidden earlier t <;>
        simp only [either, first, second, true_or, or_true, or_self, ite_true, ite_false] <;>
        unfold Span.Covers at first <;> simp [first]
    rw [own, others]
    grind

/-! ## The split of a turn -/

/-- The public shape of a turn: both lengths, its place in the slot and its hidden spans. -/
structure Turn extends Place where
  promptLen : Nat
  replyLen : Nat
  spans : List Span
  deriving DecidableEq

namespace Turn

def length (T : Turn) : Nat := T.promptLen + T.replyLen

/-- The hidden system prompt and the earlier thoughts lie in the prompt, in this order, and the
turn's own thought lies in the reply. -/
structure WellFormed (T : Turn) : Prop where
  reply : 0 < T.replyLen
  ordered : Ordered T.length T.spans
  sides : ∀ s ∈ T.spans,
    if s.kind = .think then T.promptLen ≤ s.start else s.start + s.len ≤ T.promptLen
  kinds : T.spans.Pairwise fun later earlier => earlier.kind.Before later.kind

end Turn

/-- What the guest adds up for a turn, from the coins and the hidden texts. -/
def hiddenPart (C : Coins R) (T : Turn) (text : Span → List Nat) : R :=
  overSpans (fun s => ∑ i < s.len,
    nestedTerm C T.toPlace T.promptLen (s.start + i) (tokenAt (text s) i)) T.spans

/-- What the client adds up for a turn. Its arguments are public: no hidden token occurs. -/
def publicPart (C : Challenge R) (T : Turn) (shown : List Nat) : R :=
  lengthPart (unrolled C T.toPlace) T.promptLen T.length +
    ∑ t < T.length, if Hidden T.spans t then 0 else
      nestedTerm C.toCoins T.toPlace T.promptLen t (tokenAt shown (shownIndex T.spans t))

/-- **The split of a nested turn.** The client's scalar, the guest's sum over the hidden texts and
the mask give FL2's client value of the turn, wherever its hidden spans lie: under the rows of its
ancestors, across their end, or in rows of its own. -/
theorem nested_split (C : Challenge R) {T : Turn} (shape : T.WellFormed)
    (fits : T.Fits C.toCoins T.promptLen T.length) {text : Span → List Nat} {shown : List Nat}
    (sizes : ∀ s ∈ T.spans, (text s).length = s.len)
    (shownSize : shown.length + hiddenLen T.spans = T.length)
    (known : ∀ v ∈ fill text T.spans shown, v < C.vocabulary) (mask : R) :
    publicPart C T shown + hiddenPart C.toCoins T text + mask =
      mask + nestedValue C T.toPlace T.promptLen (fill text T.spans shown) := by
  have room : T.length ≤ shown.length + hiddenLen T.spans := by omega
  obtain ⟨size, _, texts⟩ := fill_view shape.ordered sizes room
  rw [shownSize] at size
  have byTokens := nested_by_tokens (at_ := T.toPlace) (size ▸ fits) known
  rw [size, sum_public shape.ordered (Nat.le_refl _)] at byTokens
  have seen : (∑ t < T.length, if Hidden T.spans t then 0 else
      nestedTerm C.toCoins T.toPlace T.promptLen t (tokenAt (fill text T.spans shown) t)) =
      ∑ t < T.length, if Hidden T.spans t then 0 else
        nestedTerm C.toCoins T.toPlace T.promptLen t (tokenAt shown (shownIndex T.spans t)) := by
    refine sum_congr fun t _ => ?_
    split
    · rfl
    · rename_i open_
      simp only [tokenAt, List.getD_eq_getElem?_getD, fill_public shape.ordered sizes room open_]
  have hidden : overSpans (fun s => ∑ i < s.len, nestedTerm C.toCoins T.toPlace T.promptLen
      (s.start + i) (tokenAt (fill text T.spans shown) (s.start + i))) T.spans =
      hiddenPart C.toCoins T text := by
    refine over_spans_congr fun s member => sum_congr fun i low => ?_
    have found : (slice s.start s.len (fill text T.spans shown))[i]? =
        (fill text T.spans shown)[s.start + i]? := by rw [getElem?_slice, ite_eq_left low]
    rw [texts s member] at found
    simp only [tokenAt, List.getD_eq_getElem?_getD, found]
  rw [byTokens, seen, hidden, publicPart]
  grind

/-- The split in FL2's own field, for the parts of any given tape. -/
theorem nested_split_fl2 (C : Challenge (Fin fl2Modulus)) {T : Turn} (shape : T.WellFormed)
    (fits : T.Fits C.toCoins T.promptLen T.length) {tape : List Nat} (size : tape.length = T.length)
    (known : ∀ v ∈ tape, v < C.vocabulary) (mask : Fin fl2Modulus) :
    publicPart C T (bare T.spans tape) +
        hiddenPart C.toCoins T (fun s => slice s.start s.len tape) + mask =
      mask + nestedValue C T.toPlace T.promptLen tape := by
  obtain ⟨whole, count⟩ := fill_bare shape.ordered (Nat.le_of_eq size.symm)
  have result := nested_split C shape fits (text := fun s => slice s.start s.len tape)
    (fun s member => slice_length (by have := (ordered_inside shape.ordered s member); omega))
    (count.trans size) (by rw [whole]; exact known) mask
  rwa [whole] at result

/-! ## The guest's relation and FL2's -/

/-- The public data of one turn: the batch block and the request block of version 2. -/
structure TurnBlock (R : Type) where
  tag : Bytes
  turn : Turn
  shown : List Nat
  value : R
  scalar : R
  batchRoot : Bytes
  forbidden : Kind → List Nat

/-- The secrets of one turn. -/
structure TurnWitness (R : Type) where
  opening : Bytes
  mask : R
  salt : Span → Bytes
  text : Span → List Nat

/-- An earlier turn's thought keeps the commitment that it had as that turn's own. -/
def commitOf (H : Primitives R) (kind : Kind) : Bytes → List Nat → Bytes :=
  if kind = .system then H.systemCommit else H.thinkCommit

/-- The request that the guest seals. -/
def TurnBlock.request (B : TurnBlock R) (W : TurnWitness R) : Request R where
  prompt := (fill W.text B.turn.spans B.shown).take B.turn.promptLen
  reply := (fill W.text B.turn.spans B.shown).drop B.turn.promptLen
  mask := W.mask

/-- What the guest checks for one turn. -/
structure TurnAccepts (H : Primitives R) (C : Coins R) (B : TurnBlock R) (W : TurnWitness R) :
    Prop where
  shape : B.turn.WellFormed
  hides : B.turn.spans ≠ []
  fits : B.turn.Fits C B.turn.promptLen B.turn.length
  shownSize : B.shown.length + hiddenLen B.turn.spans = B.turn.length
  sizes : ∀ s ∈ B.turn.spans, (W.text s).length = s.len
  opens : ∀ s ∈ B.turn.spans, commitOf H s.kind (W.salt s) (W.text s) = s.digest
  known : ∀ v ∈ fill W.text B.turn.spans B.shown, v < C.vocabulary
  clean : ∀ s ∈ B.turn.spans, ∀ v ∈ W.text s, v ∉ B.forbidden s.kind
  sealed : H.root B.tag W.opening (B.request W) = B.batchRoot
  noise : C.noise = H.noise B.tag
  equation : B.scalar + hiddenPart C B.turn W.text + W.mask = B.value

/-- What the client computes and checks by itself, all from public values. -/
structure TurnClient (C : Challenge R) (B : TurnBlock R) : Prop where
  scalar : B.scalar = publicPart C B.turn B.shown
  start : ∀ token, C.start = some token → B.shown.head? = some token
  listed : C.listed B.turn.replyLen

/-- What FL2's verifier checks of a nested request whose tokens it is given. -/
structure NestedAccepts (H : Primitives R) (C : Challenge R) (at_ : Place) (tag batchRoot : Bytes)
    (value : R) (opening : Bytes) (q : Request R) : Prop where
  fits : at_.Fits C.toCoins q.prompt.length q.tape.length
  known : ∀ v ∈ q.tape, v < C.vocabulary
  start : ∀ token, C.start = some token → q.tape.head? = some token
  listed : C.listed q.reply.length
  sealed : H.root tag opening q = batchRoot
  noise : C.noise = H.noise tag
  equation : value = q.mask + nestedValue C at_ q.prompt.length q.tape

/-- A request has the turn's public view: its lengths and public tokens, and clean hidden spans to
which the commitments open. -/
structure ShowsTurn (H : Primitives R) (B : TurnBlock R) (q : Request R) : Prop where
  shape : B.turn.WellFormed
  hides : B.turn.spans ≠ []
  promptLen : q.prompt.length = B.turn.promptLen
  replyLen : q.reply.length = B.turn.replyLen
  shown : bare B.turn.spans q.tape = B.shown
  opens : ∀ s ∈ B.turn.spans, ∃ salt, commitOf H s.kind salt (slice s.start s.len q.tape) = s.digest
  clean : ∀ s ∈ B.turn.spans, ∀ v ∈ slice s.start s.len q.tape, v ∉ B.forbidden s.kind

/-- The first token is never hidden. -/
theorem bare_head {limit : Nat} {spans : List Span} {tape : List Nat}
    (ordered : Ordered limit spans) (room : limit ≤ tape.length) :
    (bare spans tape).head? = tape.head? := by
  induction spans generalizing limit tape with
  | nil => rfl
  | cons last earlier step =>
    obtain ⟨start, _, inside, rest⟩ := ordered
    have size := removeAt_length (show last.start + last.len ≤ tape.length by omega)
    rw [bare, step rest (by omega), List.head?_eq_getElem?, List.head?_eq_getElem?,
      getElem?_removeAt _ (by omega), ite_eq_left start]

/-- The parts of the request that the guest sealed. -/
theorem sealed_view {H : Primitives R} {C : Coins R} {B : TurnBlock R} {W : TurnWitness R}
    (accepted : TurnAccepts H C B W) :
    (B.request W).tape = fill W.text B.turn.spans B.shown ∧
      (B.request W).prompt.length = B.turn.promptLen ∧
      (B.request W).reply.length = B.turn.replyLen ∧
      bare B.turn.spans (B.request W).tape = B.shown ∧
      ∀ s ∈ B.turn.spans, slice s.start s.len (B.request W).tape = W.text s := by
  have tape : (B.request W).tape = fill W.text B.turn.spans B.shown := List.take_append_drop _ _
  have view :=
    fill_view accepted.shape.ordered accepted.sizes (Nat.le_of_eq accepted.shownSize.symm)
  rw [accepted.shownSize] at view
  refine ⟨tape, ?_, ?_, tape ▸ view.2.1, tape ▸ view.2.2⟩
  · simp only [TurnBlock.request, List.length_take, view.1, Turn.length]; omega
  · simp only [TurnBlock.request, List.length_drop, view.1, Turn.length]; omega

/-- An accepting run of the guest is an accepting run of FL2 on the request that it sealed. -/
theorem turn_gives_fl2 {H : Primitives R} {C : Challenge R} {B : TurnBlock R} {W : TurnWitness R}
    (client : TurnClient C B) (accepted : TurnAccepts H C.toCoins B W) :
    NestedAccepts H C B.turn.toPlace B.tag B.batchRoot B.value W.opening (B.request W) ∧
      ShowsTurn H B (B.request W) := by
  obtain ⟨tape, promptLen, replyLen, shown, texts⟩ := sealed_view accepted
  have size : (B.request W).tape.length = B.turn.length := by
    rw [Request.tape, List.length_append, promptLen, replyLen, Turn.length]
  refine ⟨⟨by rw [promptLen, size]; exact accepted.fits, tape ▸ accepted.known, ?_,
    replyLen ▸ client.listed, accepted.sealed, accepted.noise, ?_⟩, ⟨accepted.shape, accepted.hides,
    promptLen, replyLen, shown, fun s member => ⟨W.salt s, ?_⟩, fun s member => ?_⟩⟩
  · rw [← bare_head accepted.shape.ordered (Nat.le_of_eq size.symm), shown]; exact client.start
  · rw [promptLen, tape, ← nested_split C accepted.shape accepted.fits accepted.sizes
      accepted.shownSize accepted.known, ← client.scalar]
    exact accepted.equation.symm
  · rw [texts s member]; exact accepted.opens s member
  · rw [texts s member]; exact accepted.clean s member

/-- If FL2 accepts a request with the turn's public view, its hidden spans make the guest accept. -/
theorem fl2_gives_turn {H : Primitives R} {C : Challenge R} {B : TurnBlock R} {opening : Bytes}
    {q : Request R} (client : TurnClient C B)
    (accepted : NestedAccepts H C B.turn.toPlace B.tag B.batchRoot B.value opening q)
    (shows : ShowsTurn H B q) : ∃ W, TurnAccepts H C.toCoins B W ∧ B.request W = q := by
  have size : q.tape.length = B.turn.length := by
    rw [Request.tape, List.length_append, shows.promptLen, shows.replyLen, Turn.length]
  obtain ⟨whole, count⟩ := fill_bare shows.shape.ordered (Nat.le_of_eq size.symm)
  rw [shows.shown] at whole count
  let W : TurnWitness R := ⟨opening, q.mask,
    fun s => if member : s ∈ B.turn.spans then (shows.opens s member).choose else [],
    fun s => slice s.start s.len q.tape⟩
  have same : B.request W = q := by
    have cut : B.request W =
        ⟨q.tape.take B.turn.promptLen, q.tape.drop B.turn.promptLen, q.mask⟩ := by
      simp only [TurnBlock.request, W, whole]
    rw [cut, Request.tape, ← shows.promptLen, List.take_left, List.drop_left]
  have fits := accepted.fits
  rw [shows.promptLen, size] at fits
  have sizes : ∀ s ∈ B.turn.spans, (W.text s).length = s.len := fun s member =>
    slice_length (by have := ordered_inside shows.shape.ordered s member; omega)
  have known : ∀ v ∈ fill W.text B.turn.spans B.shown, v < C.vocabulary := by
    rw [whole]; exact accepted.known
  refine ⟨W, ⟨shows.shape, shows.hides, fits, count.trans size, sizes, fun s member => ?_, known,
    shows.clean, same ▸ accepted.sealed, accepted.noise, ?_⟩, same⟩
  · simp only [W, member, dite_true]; exact (shows.opens s member).choose_spec
  · rw [client.scalar, nested_split C shows.shape fits sizes (count.trans size) known, whole,
      ← shows.promptLen]
    exact accepted.equation.symm

/-- **The guest's relation is FL2's, for a turn of a nested chat.** Once the client has done its own
checks, some secret makes the guest accept iff some request with the turn's public view makes FL2's
verifier accept at this place of the slot. -/
theorem turn_accepts_iff {H : Primitives R} {C : Challenge R} {B : TurnBlock R}
    (client : TurnClient C B) :
    (∃ W, TurnAccepts H C.toCoins B W) ↔ ∃ opening q,
      NestedAccepts H C B.turn.toPlace B.tag B.batchRoot B.value opening q ∧ ShowsTurn H B q :=
  ⟨fun ⟨W, accepted⟩ => ⟨W.opening, B.request W, turn_gives_fl2 client accepted⟩,
    fun ⟨_, _, accepted, shows⟩ => (fl2_gives_turn client accepted shows).imp fun _ => And.left⟩

/-! ## What the turns of a chat share -/

/-- A token under a shared row adds one product, in which nothing belongs to the turn. -/
theorem shared_term {C : Coins R} {at_ : Place} {promptLen count : Nat}
    (fits : at_.Fits C promptLen count) (inside : at_.first ≤ C.rh.length) {t : Nat}
    (under : t < at_.sharedRows C) (v : Nat) :
    nestedTerm C at_ promptLen t v = C.kToken * weight C.rh C.rl t * v := by
  have prompt := fits.prompt
  have same : (at_.unroll C).r t = weight C.rh C.rl t := by
    show weight (at_.high C.rh) C.rl (0 + t) = _
    rw [weight_mapped at_ fits.span fits.ahead inside, Nat.zero_add,
      show at_.row C.rl.length t = t from ite_eq_left under]
  rw [nestedTerm, ite_eq_left (Nat.le_of_lt under), ite_eq_right (by omega), same]
  grind

/-- So a hidden text that lies under shared rows adds the same number to every turn that shares it,
and the guest computes that number once for an input line. -/
theorem shared_text_once {C : Coins R} {a b : Place} {promptA promptB countA countB : Nat}
    (left : a.Fits C promptA countA) (right : b.Fits C promptB countB)
    (insideA : a.first ≤ C.rh.length) (insideB : b.first ≤ C.rh.length) {start len : Nat}
    (underA : start + len ≤ a.sharedRows C) (underB : start + len ≤ b.sharedRows C)
    (text : List Nat) :
    (∑ i < len, nestedTerm C a promptA (start + i) (tokenAt text i)) =
      ∑ i < len, nestedTerm C b promptB (start + i) (tokenAt text i) :=
  sum_congr fun i low => by
    rw [shared_term left insideA (by omega), shared_term right insideB (by omega)]

omit [CommRing R] in
/-- No shared row is judged: a turn's score speaks of its own reply only. -/
theorem shared_row_not_judged {C : Coins R} {at_ : Place} {promptLen count : Nat}
    (fits : at_.Fits C promptLen count) {t : Nat} (under : t < at_.sharedRows C) :
    ¬ Judged promptLen count t := by
  have := fits.prompt
  unfold Judged
  omega

/-- Two turns whose blocks name one commitment hide one text, or the provers hold two texts with one
digest. With the system prompt this says that all turns ran under the same one; with an earlier
thought, that the text in this prompt is the one that was billed as reasoning then. -/
theorem one_digest_one_text {H : Primitives R} {C D : Coins R} {B E : TurnBlock R}
    {V W : TurnWitness R} (left : TurnAccepts H C B V) (right : TurnAccepts H D E W) {s e : Span}
    (here : s ∈ B.turn.spans) (there : e ∈ E.turn.spans) (sameDigest : s.digest = e.digest)
    (sameCommit : s.kind = .system ↔ e.kind = .system) :
    slice s.start s.len (B.request V).tape = slice e.start e.len (E.request W).tape ∨
      (V.text s ≠ W.text e ∧
        commitOf H s.kind (V.salt s) (V.text s) = commitOf H s.kind (W.salt e) (W.text e)) := by
  rw [(sealed_view left).2.2.2.2 s here, (sealed_view right).2.2.2.2 e there]
  by_cases same : V.text s = W.text e
  · exact .inl same
  · refine .inr ⟨same, ?_⟩
    have commit : commitOf H s.kind = commitOf H e.kind := by simp only [commitOf, sameCommit]
    rw [left.opens s here, sameDigest, ← right.opens e there, commit]

/-- **One system prompt.** If every turn of a chat is accepted and names the published commitment,
one text is the hidden system prompt in all sealed requests, or the commitment opens to two. -/
theorem one_system_prompt {H : Primitives R} {published : Bytes}
    {chat : List (Coins R × TurnBlock R × TurnWitness R)}
    (accepted : ∀ turn ∈ chat, TurnAccepts H turn.1 turn.2.1 turn.2.2)
    (named : ∀ turn ∈ chat, ∀ s ∈ turn.2.1.turn.spans, s.kind = .system → s.digest = published) :
    (∃ prompt, ∀ turn ∈ chat, ∀ s ∈ turn.2.1.turn.spans, s.kind = .system →
      slice s.start s.len (turn.2.1.request turn.2.2).tape = prompt) ∨
    ∃ salt other prompt different, prompt ≠ different ∧
      H.systemCommit salt prompt = published ∧ H.systemCommit other different = published := by
  have opens : ∀ turn ∈ chat, ∀ s ∈ turn.2.1.turn.spans, s.kind = .system →
      slice s.start s.len (turn.2.1.request turn.2.2).tape = turn.2.2.text s ∧
        H.systemCommit (turn.2.2.salt s) (turn.2.2.text s) = published := by
    intro turn member s inside kind
    refine ⟨(sealed_view (accepted turn member)).2.2.2.2 s inside, ?_⟩
    have opened := (accepted turn member).opens s inside
    rw [commitOf, ite_eq_left kind] at opened
    exact opened.trans (named turn member s inside kind)
  by_cases found : ∃ turn ∈ chat, ∃ s ∈ turn.2.1.turn.spans, s.kind = .system
  · obtain ⟨first, member, s, inside, kind⟩ := found
    have own := opens first member s inside kind
    by_cases same : ∀ turn ∈ chat, ∀ e ∈ turn.2.1.turn.spans, e.kind = .system →
        turn.2.2.text e = first.2.2.text s
    · exact .inl ⟨first.2.2.text s, fun turn there e within system =>
        (opens turn there e within system).1.trans (same turn there e within system)⟩
    · simp only [Classical.not_forall] at same
      obtain ⟨turn, there, e, within, system, differ⟩ := same
      exact .inr ⟨_, _, _, _, differ, (opens turn there e within system).2, own.2⟩
  · exact .inl ⟨[], fun turn member s inside kind => (found ⟨turn, member, s, inside, kind⟩).elim⟩

/-- The public input of one turn. `digest` stands for `d_j`. -/
structure TurnStatement (R : Type) where
  coins : Coins R
  block : TurnBlock R

/-- **One proof for a chat.** The proof's output covers a list of digests. For each turn whose
digest the client finds there, the turn's own relation holds, or two different lists or two
different turns have one digest. -/
theorem turn_in_proof_or_collision {H : Primitives R} {digest : TurnStatement R → Bytes}
    {outer : List Bytes → Bytes} {digests : List Bytes}
    {runs : List (TurnStatement R × TurnWitness R)} {own : TurnStatement R}
    (accepted : ∀ run ∈ runs, TurnAccepts H run.1.coins run.1.block run.2)
    (output : outer (runs.map fun run => digest run.1) = outer digests)
    (found : digest own ∈ digests) :
    (∃ W, TurnAccepts H own.coins own.block W) ∨
      ((runs.map fun run => digest run.1) ≠ digests ∧
        outer (runs.map fun run => digest run.1) = outer digests) ∨
      ∃ run ∈ runs, run.1 ≠ own ∧ digest run.1 = digest own := by
  by_cases sameList : (runs.map fun run => digest run.1) = digests
  · rw [← sameList] at found
    obtain ⟨run, member, same⟩ := List.mem_map.mp found
    by_cases sameTurn : run.1 = own
    · exact .inl ⟨run.2, sameTurn ▸ accepted run member⟩
    · exact .inr (.inr ⟨run, member, sameTurn, same⟩)
  · exact .inr (.inl ⟨sameList, output⟩)

/-! ## The bill of a turn -/

/-- Hidden tokens of the prompt: the system prompt and earlier thoughts. -/
def promptHidden : List Span → Nat
  | [] => 0
  | s :: earlier => promptHidden earlier + if s.kind = .think then 0 else s.len

/-- Hidden tokens of the reply: the turn's own thought. -/
def replyHidden : List Span → Nat
  | [] => 0
  | s :: earlier => replyHidden earlier + if s.kind = .think then s.len else 0

/-- The bill of a turn. A repeated thought is an input token of this turn, so it stands with the
hidden prompt tokens; as reasoning it was billed once, in the turn that thought it. -/
def Turn.usage (T : Turn) (cached : Nat) : Usage where
  promptPublic := T.promptLen - promptHidden T.spans
  hiddenSystem := promptHidden T.spans
  hiddenReasoning := replyHidden T.spans
  visible := T.replyLen - replyHidden T.spans
  cached := cached
  total := (T.promptLen - promptHidden T.spans) + promptHidden T.spans + replyHidden T.spans +
    (T.replyLen - replyHidden T.spans)

theorem hidden_sides {limit promptLen : Nat} {spans : List Span} (ordered : Ordered limit spans)
    (sides : ∀ s ∈ spans,
      if s.kind = .think then promptLen ≤ s.start else s.start + s.len ≤ promptLen) :
    promptHidden spans ≤ promptLen ∧ promptHidden spans ≤ limit ∧
      replyHidden spans ≤ limit - promptLen ∧
      promptHidden spans + replyHidden spans = hiddenLen spans := by
  induction spans generalizing limit with
  | nil => simp [promptHidden, replyHidden, hiddenLen]
  | cons last earlier step =>
    obtain ⟨_, _, inside, rest⟩ := ordered
    obtain ⟨own, others⟩ := List.forall_mem_cons.mp sides
    have := step rest others
    simp only [promptHidden, replyHidden, hiddenLen]
    split at own <;> rename_i kind <;> simp only [kind, ite_true, ite_false] <;> omega

/-- Conservation, for every turn by itself. -/
theorem turn_usage_conserved {T : Turn} (shape : T.WellFormed) (cached : Nat) :
    (T.usage cached).promptPublic + (T.usage cached).hiddenSystem = T.promptLen ∧
    (T.usage cached).hiddenReasoning + (T.usage cached).visible = T.replyLen ∧
    (T.usage cached).total = T.length := by
  have sides := hidden_sides shape.ordered shape.sides
  unfold Turn.usage Turn.length at *
  dsimp only
  omega

/-- Under one sealed request, the numbers of public prompt and reply tokens that a client holds fix
all fields of a turn's bill but the provider's cache claim. -/
theorem turn_counts_unique {H : Primitives R} {C D : Coins R} {B E : TurnBlock R}
    {V W : TurnWitness R} (left : TurnAccepts H C B V) (right : TurnAccepts H D E W)
    (oneRequest : B.request V = E.request W)
    (prompt : B.turn.promptLen - promptHidden B.turn.spans =
      E.turn.promptLen - promptHidden E.turn.spans)
    (reply : B.turn.replyLen - replyHidden B.turn.spans =
      E.turn.replyLen - replyHidden E.turn.spans)
    (cached : Nat) : B.turn.usage cached = E.turn.usage cached := by
  have mine := sealed_view left
  have other := sealed_view right
  have prompts : B.turn.promptLen = E.turn.promptLen := by rw [← mine.2.1, oneRequest, other.2.1]
  have replies : B.turn.replyLen = E.turn.replyLen := by
    rw [← mine.2.2.1, oneRequest, other.2.2.1]
  have sides := hidden_sides left.shape.ordered left.shape.sides
  have otherSides := hidden_sides right.shape.ordered right.shape.sides
  unfold Turn.length at sides otherSides
  have system : promptHidden B.turn.spans = promptHidden E.turn.spans := by omega
  have think : replyHidden B.turn.spans = replyHidden E.turn.spans := by omega
  simp only [Turn.usage, prompts, replies, system, think]

/-- With the public tokens that the client received and the same lengths, the guest accepts one
number of hidden tokens only, so none can move to or from the visible ones. -/
theorem moved_token_not_accepted {H : Primitives R} {C D : Coins R} {B E : TurnBlock R}
    {W : TurnWitness R} (accepted : TurnAccepts H C B W) (sameShown : E.shown = B.shown)
    (sameLength : E.turn.length = B.turn.length)
    (moved : hiddenLen E.turn.spans ≠ hiddenLen B.turn.spans) (V : TurnWitness R) :
    ¬ TurnAccepts H D E V := by
  intro other
  have size := accepted.shownSize
  have otherSize := other.shownSize
  rw [sameShown] at otherSize
  omega

/-- With `</think>` and all stop tokens on the forbidden list, and one of them as the public token
behind the turn's own thought, the billed reasoning length is the one of the sealed tape. -/
theorem own_thought_is_reasoning (profile : Profile) {H : Primitives R} {C : Coins R}
    {B : TurnBlock R} {W : TurnWitness R} (accepted : TurnAccepts H C B W) {s : Span}
    (member : s ∈ B.turn.spans) (own : s.kind = .think)
    (forbids : ∀ v, profile.endsReasoning v = true → v ∈ B.forbidden .think)
    (follow : s.start + s.len = B.turn.length ∨
      (B.shown[shownIndex B.turn.spans (s.start + s.len)]?).any profile.endsReasoning = true)
    (cached : Nat) :
    (B.turn.usage cached).hiddenReasoning =
      reasoningLength profile (B.request W).tape s.start := by
  obtain ⟨tape, promptLen, replyLen, _, texts⟩ := sealed_view accepted
  have size : (B.request W).tape.length = B.turn.length := by
    rw [Request.tape, List.length_append, promptLen, replyLen, Turn.length]
  have clean : ∀ v ∈ slice s.start s.len (B.request W).tape, profile.endsReasoning v = false := by
    rw [texts s member]
    intro v inside
    cases ends : profile.endsReasoning v with
    | false => rfl
    | true => exact absurd (forbids v ends) (own ▸ accepted.clean s member v inside)
  have shape := accepted.shape
  have room := Nat.le_of_eq accepted.shownSize.symm
  have sizes := accepted.sizes
  have none : ∀ spans : List Span, (∀ e ∈ spans, e.kind ≠ .think) → replyHidden spans = 0 := by
    intro spans others
    induction spans with
    | nil => rfl
    | cons last earlier step =>
      obtain ⟨mine, rest⟩ := List.forall_mem_cons.mp others
      rw [replyHidden, step rest, ite_eq_right mine]
  have last : ∃ earlier, B.turn.spans = s :: earlier ∧ ∀ e ∈ earlier, e.kind ≠ .think := by
    have kinds := shape.kinds
    cases spans : B.turn.spans with
    | nil => rw [spans] at member; nomatch member
    | cons head earlier =>
      rw [spans] at member kinds
      obtain ⟨first, _⟩ := List.pairwise_cons.mp kinds
      have others : ∀ e ∈ earlier, e.kind ≠ .think := fun e inside think => by
        have := first e inside
        simp [Kind.Before, think] at this
      cases List.mem_cons.mp member with
      | inl same => exact ⟨earlier, by rw [same], others⟩
      | inr later => exact absurd own (others s later)
  obtain ⟨earlier, spans, others⟩ := last
  have ordered := shape.ordered
  have open_ : ¬ Hidden B.turn.spans (s.start + s.len) := by
    rintro ⟨e, inside, covers⟩
    rw [spans] at inside ordered
    unfold Span.Covers at covers
    cases List.mem_cons.mp inside with
    | inl same => subst same; omega
    | inr later => have := ordered_inside ordered.2.2.2 e later; omega
  rw [← fill_public ordered sizes room open_, ← tape, ← size] at follow
  have inside : s.start + s.len ≤ (B.request W).tape.length := by
    rw [size]; exact (ordered_inside ordered s member).2.2
  have billed : (B.turn.usage cached).hiddenReasoning = s.len := by
    show replyHidden B.turn.spans = _
    rw [spans, replyHidden, none earlier others, ite_eq_left own, Nat.zero_add]
  rw [billed]
  exact (is_reasoning_iff profile inside).mp ⟨clean, follow⟩

/-- Version 1's layout as a turn that lies somewhere in a slot: a chat whose template drops earlier
thoughts has turns of this shape only. -/
def ofLayout (at_ : Place) (L : Layout) (system think : Bytes) : Turn where
  toPlace := at_
  promptLen := L.promptLen
  replyLen := L.replyLen
  spans := (if L.thinkLen = 0 then [] else [⟨.think, L.thinkStart, L.thinkLen, think⟩]) ++
    if L.sysLen = 0 then [] else [⟨.system, L.sysStart, L.sysLen, system⟩]

/-- Its bill is version 1's bill, so nesting changes no count. -/
theorem flat_bill_unchanged (at_ : Place) {L : Layout} (shape : L.WellFormed) (system think : Bytes)
    (cached : Nat) : (ofLayout at_ L system think).WellFormed ∧
      (ofLayout at_ L system think).usage cached = L.usage cached := by
  obtain ⟨_, reply, sys, thk⟩ := shape
  unfold ofLayout Turn.usage Layout.usage
  by_cases noThink : L.thinkLen = 0 <;> by_cases noSystem : L.sysLen = 0 <;>
    refine ⟨⟨reply, ?_, ?_, ?_⟩, ?_⟩ <;>
    simp [noThink, noSystem, Ordered, promptHidden, replyHidden, Kind.Before, Turn.length,
      Layout.length] at * <;> omega

/-- **One-time pad**, for a turn. Each choice of hidden texts is explained by exactly one mask. -/
theorem one_mask_per_turn (C : Coins R) (T : Turn) (scalar value : R) (text : Span → List Nat) :
    ∃ mask, scalar + hiddenPart C T text + mask = value ∧
      ∀ other, scalar + hiddenPart C T text + other = value → other = mask :=
  ⟨value - (scalar + hiddenPart C T text), by grind, fun other same => by grind⟩

end FlashProveServe.NestedSplit
