/-!
# From visible bytes to token ids

`PROTOCOL.md` section 8. The stream says for each public token of the reply how many raw bytes it
has, or `-(id + 1)` for a control token without text. The client cuts the byte stream there and
looks each piece up in its pinned vocabulary. It gets the exact tokens of the reply or nothing.
-/
namespace FlashProveServe

/-- A pinned vocabulary: the bytes of each token, which ids are control tokens, and the search by
bytes. Several ids may have the same bytes; the search then finds one of them. -/
structure Vocabulary where
  bytesOf : Nat → List UInt8
  isControl : Nat → Bool
  lookup : List UInt8 → Option Nat
  found : ∀ {piece token}, lookup piece = some token →
    bytesOf token = piece ∧ isControl token = false

namespace Vocabulary

/-- The entry of `fp.b` for a token. -/
def markOf (V : Vocabulary) (token : Nat) : Int :=
  if V.isControl token then -(token + 1 : Int) else (V.bytesOf token).length

/-- The bytes that a token adds to the visible text. -/
def shownBytes (V : Vocabulary) (token : Nat) : List UInt8 :=
  if V.isControl token then [] else V.bytesOf token

/-- The stream can carry this token: it is a control token, or its bytes are found under its id. -/
def Carried (V : Vocabulary) (token : Nat) : Prop :=
  V.isControl token = true ∨ V.bytesOf token ≠ [] ∧ V.lookup (V.bytesOf token) = some token

/-- The client's reading of the visible bytes. -/
def rebuild (V : Vocabulary) (content : List UInt8) : List Int → Option (List Nat)
  | [] => if content = [] then some [] else none
  | mark :: rest =>
    if 0 < mark then
      if mark.toNat ≤ content.length then do
        let token ← V.lookup (content.take mark.toNat)
        let tokens ← rebuild V (content.drop mark.toNat) rest
        return token :: tokens
      else none
    else if mark < 0 ∧ V.isControl (-mark - 1).toNat = true then do
      let tokens ← rebuild V content rest
      return (-mark - 1).toNat :: tokens
    else none

/-- Zero drift: the client reads the tokens `tokens` exactly if they are what the marks and the
bytes were made from, and the stream can carry each of them. -/
theorem rebuild_iff (V : Vocabulary) {content : List UInt8} {marks : List Int} {tokens : List Nat} :
    V.rebuild content marks = some tokens ↔
      marks = tokens.map V.markOf ∧ content = tokens.flatMap V.shownBytes ∧
        ∀ token ∈ tokens, V.Carried token := by
  constructor
  · intro accepted
    induction marks generalizing content tokens with
    | nil =>
      simp only [rebuild, Option.ite_none_right_eq_some, Option.some.injEq] at accepted
      obtain ⟨rfl, rfl⟩ := accepted
      exact ⟨rfl, rfl, nofun⟩
    | cons mark rest step =>
      unfold rebuild at accepted
      split at accepted
      · rename_i text
        simp only [Option.ite_none_right_eq_some, Option.bind_eq_bind, Option.bind_eq_some_iff,
          Option.pure_def, Option.some.injEq] at accepted
        obtain ⟨inside, token, looked, others, rebuilt, rfl⟩ := accepted
        obtain ⟨rfl, joined, carried⟩ := step rebuilt
        obtain ⟨bytes, plain⟩ := V.found looked
        have width := List.length_take_of_le inside
        refine ⟨?_, ?_, List.forall_mem_cons.mpr ⟨.inr ⟨?_, by rw [bytes, looked]⟩, carried⟩⟩
        · simp only [List.map_cons, markOf, plain, Bool.false_eq_true, ite_false, bytes, width]
          congr 1; omega
        · simp only [List.flatMap_cons, shownBytes, plain, Bool.false_eq_true, ite_false, bytes]
          rw [← show _ = List.flatMap _ others from joined, List.take_append_drop]
        · rw [bytes]; exact List.ne_nil_of_length_pos (by omega)
      · simp only [Option.ite_none_right_eq_some, Option.bind_eq_bind, Option.bind_eq_some_iff,
          Option.pure_def, Option.some.injEq] at accepted
        obtain ⟨⟨negative, control⟩, others, rebuilt, rfl⟩ := accepted
        obtain ⟨rfl, rfl, carried⟩ := step rebuilt
        refine ⟨?_, by
            simp only [List.flatMap_cons, shownBytes, control, ite_true, List.nil_append],
          List.forall_mem_cons.mpr ⟨.inl control, carried⟩⟩
        simp only [List.map_cons, markOf, control, ite_true]
        congr 1; omega
  · rintro ⟨rfl, rfl, carried⟩
    induction tokens with
    | nil => rfl
    | cons token rest step =>
      obtain ⟨own, others⟩ := List.forall_mem_cons.mp carried
      have tail := step others
      cases control : V.isControl token with
      | true =>
        have entry : (- -((token : Int) + 1) - 1).toNat = token := by omega
        have mark : V.markOf token = -((token : Int) + 1) := by simp only [markOf, control, ite_true]
        have silent : V.shownBytes token = [] := by simp only [shownBytes, control, ite_true]
        rw [List.map_cons, List.flatMap_cons, mark, silent, List.nil_append, rebuild,
          ite_eq_right (by omega), ite_eq_left ⟨by omega, by rw [entry]; exact control⟩, tail, entry]
        rfl
      | false =>
        obtain impossible | ⟨some, looked⟩ := own
        · exact Bool.noConfusion (control.symm.trans impossible)
        · have positive := List.length_pos_iff.mpr some
          simp [rebuild, markOf, shownBytes, control, tail, looked, positive]

/-- One mark, one token. -/
theorem rebuild_count (V : Vocabulary) {content : List UInt8} {marks : List Int} {tokens : List Nat}
    (accepted : V.rebuild content marks = some tokens) : tokens.length = marks.length := by
  rw [(V.rebuild_iff.mp accepted).1, List.length_map]

end Vocabulary
end FlashProveServe
