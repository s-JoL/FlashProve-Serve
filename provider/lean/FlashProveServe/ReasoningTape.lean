import FlashProveServe.Tape

/-!
# Where the reasoning ends and where the reply ends

The model profile pins `</think>` and the stop tokens. Reasoning runs up to the first of them, and
a reply up to its first stop token or its token limit. Both places are functions of the tape, so
nobody can choose them after the fact. `</think>` and the stop token are public and count as
visible.
-/
namespace FlashProveServe

/-- The ids of the pinned model profile that end the reasoning or the reply. -/
structure Profile where
  endThink : Nat
  stopIds : List Nat

def Profile.isStop (profile : Profile) (token : Nat) : Bool := profile.stopIds.contains token

def Profile.endsReasoning (profile : Profile) (token : Nat) : Bool :=
  token == profile.endThink || profile.isStop token

/-- How many tokens from `start` on come before the first `</think>` or stop token. -/
def reasoningLength (profile : Profile) (tape : List Nat) (start : Nat) : Nat :=
  ((tape.drop start).takeWhile fun token => !profile.endsReasoning token).length

/-- No token of the span ends the reasoning, and the token behind it does, if there is one. -/
def IsReasoning (profile : Profile) (tape : List Nat) (start count : Nat) : Prop :=
  (∀ token ∈ slice start count tape, profile.endsReasoning token = false) ∧
  (start + count = tape.length ∨ (tape[start + count]?).any profile.endsReasoning = true)

theorem take_while_length_iff (keep : Nat → Bool) (tokens : List Nat) (count : Nat)
    (inside : count ≤ tokens.length) :
    (tokens.takeWhile keep).length = count ↔
      (∀ token ∈ tokens.take count, keep token = true) ∧
      (count = tokens.length ∨ (tokens[count]?).any (fun token => !keep token) = true) := by
  induction tokens generalizing count with
  | nil => simp at inside; simp [inside]
  | cons token rest step =>
    cases count with
    | zero => cases kept : keep token <;> simp [kept]
    | succ count =>
      have shorter := step count (by simpa using inside)
      cases kept : keep token <;> simp [kept, shorter]

/-- A span is the reasoning exactly if its length is the one computed from the tape. -/
theorem is_reasoning_iff (profile : Profile) {tape : List Nat} {start count : Nat}
    (inside : start + count ≤ tape.length) :
    IsReasoning profile tape start count ↔ count = reasoningLength profile tape start := by
  have scan := take_while_length_iff (fun token => !profile.endsReasoning token)
    (tape.drop start) count (by rw [List.length_drop]; omega)
  rw [eq_comm, reasoningLength, scan, IsReasoning, slice, List.length_drop, List.getElem?_drop]
  simp only [Bool.not_not, Bool.not_eq_true']
  constructor <;> rintro ⟨clean, rest⟩ <;> exact ⟨clean, rest.imp_left (by omega)⟩

/-- On one tape at most one length is the reasoning's. -/
theorem reasoning_length_unique (profile : Profile) {tape : List Nat} {start left right : Nat}
    (leftInside : start + left ≤ tape.length) (rightInside : start + right ≤ tape.length)
    (isLeft : IsReasoning profile tape start left)
    (isRight : IsReasoning profile tape start right) : left = right :=
  ((is_reasoning_iff profile leftInside).mp isLeft).trans
    ((is_reasoning_iff profile rightInside).mp isRight).symm

inductive Finish where
  | stop
  | length
  deriving DecidableEq

/-- The reply is the positions `first ≤ t < last` of `token`. It keeps to the limit, has no stop
token before its last position, and ends with a stop token or at the limit, as `finish` says. -/
def LegalEnd (profile : Profile) (limit first last : Nat) (token : Nat → Option Nat)
    (finish : Finish) : Prop :=
  first < last ∧ last - first ≤ limit ∧
  (∀ t, t < last - 1 → first ≤ t → (token t).any profile.isStop = false) ∧
  match finish with
  | .stop => (token (last - 1)).any profile.isStop = true
  | .length => (token (last - 1)).any profile.isStop = false ∧ last - first = limit

instance (profile : Profile) (limit first last : Nat) (token : Nat → Option Nat)
    (finish : Finish) : Decidable (LegalEnd profile limit first last token finish) := by
  unfold LegalEnd; cases finish <;> infer_instance

/-- First legal stop: one stream of generated tokens has at most one legal end and finish reason. -/
theorem legal_end_unique {profile : Profile} {limit first left right : Nat}
    {token : Nat → Option Nat} {finishLeft finishRight : Finish}
    (isLeft : LegalEnd profile limit first left token finishLeft)
    (isRight : LegalEnd profile limit first right token finishRight) :
    left = right ∧ finishLeft = finishRight := by
  have notShorter : ∀ {short long : Nat} {finish other : Finish},
      LegalEnd profile limit first short token finish →
      LegalEnd profile limit first long token other → ¬ short < long := by
    rintro short long finish other ⟨begun, _, _, ends⟩ ⟨_, bounded, quiet, _⟩ shorter
    have silent := quiet (short - 1) (by omega) (by omega)
    cases finish with
    | stop => exact Bool.noConfusion (silent.symm.trans ends)
    | length => have full := ends.2; omega
  obtain rfl : left = right :=
    Nat.le_antisymm (Nat.not_lt.mp (notShorter isRight isLeft))
      (Nat.not_lt.mp (notShorter isLeft isRight))
  refine ⟨rfl, ?_⟩
  have endsLeft := isLeft.2.2.2
  have endsRight := isRight.2.2.2
  cases finishLeft <;> cases finishRight
  · rfl
  · exact Bool.noConfusion (endsLeft.symm.trans endsRight.1)
  · exact Bool.noConfusion (endsRight.symm.trans endsLeft.1)
  · rfl

/-- A reply whose last token is no stop token, such as one that ends inside the hidden reasoning,
used up its limit. -/
theorem open_end_is_length {profile : Profile} {limit first last : Nat} {token : Nat → Option Nat}
    {finish : Finish} (legal : LegalEnd profile limit first last token finish)
    (openEnd : (token (last - 1)).any profile.isStop = false) :
    finish = .length ∧ last - first = limit := by
  have ends := legal.2.2.2
  cases finish with
  | stop => exact Bool.noConfusion (openEnd.symm.trans ends)
  | length => exact ⟨rfl, ends.2⟩

end FlashProveServe
