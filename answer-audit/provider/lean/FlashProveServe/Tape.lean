/-!
# The request tape and its six billing fields

`PROTOCOL.md` section 1. A request is a prompt of `P` tokens and a reply of `R` tokens; the tape
is their concatenation, and up to two spans of it are hidden:

    [ start | sys_hidden | prompt_public | ahead | hidden_think | visible ]

Spans are given by position, as on the wire. An absent span is `0, 0`.
-/
namespace FlashProveServe

/-- The public shape of a request: both lengths and where the hidden spans lie. -/
structure Layout where
  promptLen : Nat
  replyLen : Nat
  sysStart : Nat
  sysLen : Nat
  thinkStart : Nat
  thinkLen : Nat
  deriving DecidableEq

/-- The six numbers of a bill. -/
structure Usage where
  promptPublic : Nat
  hiddenSystem : Nat
  hiddenReasoning : Nat
  visible : Nat
  cached : Nat
  total : Nat
  deriving DecidableEq

namespace Layout

/-- `n = P + R`. -/
def length (L : Layout) : Nat := L.promptLen + L.replyLen

def publicLen (L : Layout) : Nat := L.length - L.sysLen - L.thinkLen

/-- A system span lies in the prompt behind its first token, a think span in the reply. -/
def WellFormed (L : Layout) : Prop :=
  0 < L.promptLen ∧ 0 < L.replyLen ∧
  (L.sysStart = 0 ∧ L.sysLen = 0 ∨
    0 < L.sysStart ∧ 0 < L.sysLen ∧ L.sysStart + L.sysLen ≤ L.promptLen) ∧
  (L.thinkStart = 0 ∧ L.thinkLen = 0 ∨
    L.promptLen ≤ L.thinkStart ∧ 0 < L.thinkLen ∧ L.thinkStart + L.thinkLen ≤ L.length)

def InSystem (L : Layout) (t : Nat) : Prop := L.sysStart ≤ t ∧ t < L.sysStart + L.sysLen

def InThink (L : Layout) (t : Nat) : Prop := L.thinkStart ≤ t ∧ t < L.thinkStart + L.thinkLen

def Public (L : Layout) (t : Nat) : Prop := ¬ L.InSystem t ∧ ¬ L.InThink t

instance (L : Layout) : Decidable L.WellFormed := by unfold WellFormed; infer_instance
instance (L : Layout) (t : Nat) : Decidable (L.InSystem t) := by unfold InSystem; infer_instance
instance (L : Layout) (t : Nat) : Decidable (L.InThink t) := by unfold InThink; infer_instance
instance (L : Layout) (t : Nat) : Decidable (L.Public t) := by unfold Public; infer_instance

end Layout

/-! ## Cutting spans out and putting them back -/

def insertAt (start : Nat) (span rest : List Nat) : List Nat :=
  rest.take start ++ span ++ rest.drop start

def removeAt (start count : Nat) (tokens : List Nat) : List Nat :=
  tokens.take start ++ tokens.drop (start + count)

def slice (start count : Nat) (tokens : List Nat) : List Nat := (tokens.drop start).take count

theorem getElem?_insertAt {start : Nat} {span rest : List Nat} (inside : start ≤ rest.length)
    (t : Nat) : (insertAt start span rest)[t]? =
      if t < start then rest[t]? else
      if t < start + span.length then span[t - start]? else rest[t - span.length]? := by
  simp only [insertAt, List.getElem?_append, List.length_append, List.length_take,
    List.getElem?_take, List.getElem?_drop, Nat.min_eq_left inside]
  repeat' split
  all_goals first | rfl | omega | (congr 1; omega)

theorem getElem?_removeAt {start : Nat} (count : Nat) {tokens : List Nat}
    (inside : start ≤ tokens.length) (t : Nat) : (removeAt start count tokens)[t]? =
      if t < start then tokens[t]? else tokens[t + count]? := by
  simp only [removeAt, List.getElem?_append, List.length_take, List.getElem?_take,
    List.getElem?_drop, Nat.min_eq_left inside]
  split
  · rfl
  · congr 1; omega

theorem getElem?_slice (start count : Nat) (tokens : List Nat) (t : Nat) :
    (slice start count tokens)[t]? = if t < count then tokens[start + t]? else none := by
  simp [slice, List.getElem?_take]

theorem insertAt_length {start : Nat} {span rest : List Nat} (inside : start ≤ rest.length) :
    (insertAt start span rest).length = rest.length + span.length := by
  simp only [insertAt, List.length_append, List.length_take, List.length_drop]; omega

theorem removeAt_length {start count : Nat} {tokens : List Nat}
    (inside : start + count ≤ tokens.length) :
    (removeAt start count tokens).length = tokens.length - count := by
  simp only [removeAt, List.length_append, List.length_take, List.length_drop]; omega

theorem slice_length {start count : Nat} {tokens : List Nat}
    (inside : start + count ≤ tokens.length) : (slice start count tokens).length = count := by
  simp only [slice, List.length_take, List.length_drop]; omega

/-- Putting a span back where it was cut out restores the list. -/
theorem insert_removed {start count : Nat} {tokens : List Nat}
    (inside : start + count ≤ tokens.length) :
    insertAt start (slice start count tokens) (removeAt start count tokens) = tokens := by
  apply List.ext_getElem?
  intro t
  rw [getElem?_insertAt (by rw [removeAt_length inside]; omega), slice_length inside,
    getElem?_removeAt _ (by omega), getElem?_removeAt _ (by omega), getElem?_slice]
  repeat' split
  all_goals first | rfl | omega | (congr 1; omega)

/-- Cutting an inserted span out again restores the rest, and the piece cut out is the span. -/
theorem remove_inserted {start : Nat} {span rest : List Nat} (inside : start ≤ rest.length) :
    removeAt start span.length (insertAt start span rest) = rest ∧
    slice start span.length (insertAt start span rest) = span := by
  constructor <;> apply List.ext_getElem? <;> intro t
  · rw [getElem?_removeAt _ (by rw [insertAt_length inside]; omega), getElem?_insertAt inside,
      getElem?_insertAt inside]
    repeat' split
    all_goals first | rfl | omega | (congr 1; omega)
  · rw [getElem?_slice, getElem?_insertAt inside]
    repeat' split
    all_goals first | omega | (congr 1; omega) | skip
    exact (List.getElem?_eq_none (by omega)).symm

namespace Layout

/-- The guest's tape: the public tokens with both hidden spans put in at their positions. -/
def assemble (L : Layout) (publicTokens system think : List Nat) : List Nat :=
  insertAt L.thinkStart think (insertAt L.sysStart system publicTokens)

def publicTokens (L : Layout) (tape : List Nat) : List Nat :=
  removeAt L.sysStart L.sysLen (removeAt L.thinkStart L.thinkLen tape)

def systemTokens (L : Layout) (tape : List Nat) : List Nat := slice L.sysStart L.sysLen tape

def thinkTokens (L : Layout) (tape : List Nat) : List Nat := slice L.thinkStart L.thinkLen tape

/-- The place of the public token of position `t` in the list of public tokens. -/
def publicIndex (L : Layout) (t : Nat) : Nat :=
  t - (if L.sysStart + L.sysLen ≤ t then L.sysLen else 0)
    - (if L.thinkStart + L.thinkLen ≤ t then L.thinkLen else 0)

/-- What a client sees at position `t`: the token, or nothing if it is hidden. -/
def look (L : Layout) (publicTokens : List Nat) (t : Nat) : Option Nat :=
  if L.Public t then publicTokens[L.publicIndex t]? else none

/-- A tape is its public tokens and its two hidden spans, put together again. -/
theorem assemble_view {L : Layout} (shape : L.WellFormed) {tape : List Nat}
    (size : tape.length = L.length) :
    L.assemble (L.publicTokens tape) (L.systemTokens tape) (L.thinkTokens tape) = tape := by
  obtain ⟨_, _, system, think⟩ := shape
  have thinkInside : L.thinkStart + L.thinkLen ≤ tape.length := by unfold length at *; omega
  have rest := removeAt_length thinkInside
  have systemUnmoved : L.systemTokens tape =
      slice L.sysStart L.sysLen (removeAt L.thinkStart L.thinkLen tape) := by
    apply List.ext_getElem?
    intro t
    rw [systemTokens, getElem?_slice, getElem?_slice, getElem?_removeAt _ (by omega)]
    repeat' split
    all_goals first | rfl | (unfold length at *; omega) | (congr 1; unfold length at *; omega)
  rw [assemble, systemUnmoved, Layout.publicTokens, thinkTokens,
    insert_removed (by unfold length at *; omega), insert_removed thinkInside]

theorem view_length {L : Layout} (shape : L.WellFormed) {tape : List Nat}
    (size : tape.length = L.length) :
    (L.publicTokens tape).length = L.publicLen ∧ (L.systemTokens tape).length = L.sysLen ∧
    (L.thinkTokens tape).length = L.thinkLen := by
  obtain ⟨_, _, _, _⟩ := shape
  have thinkInside : L.thinkStart + L.thinkLen ≤ tape.length := by unfold length at *; omega
  have rest := removeAt_length thinkInside
  refine ⟨?_, slice_length (by unfold length at *; omega), slice_length thinkInside⟩
  rw [Layout.publicTokens, removeAt_length (by unfold length at *; omega), rest]
  unfold publicLen length at *
  omega

/-- Lists of the right lengths are the parts of the tape assembled from them. -/
theorem view_assembled {L : Layout} (shape : L.WellFormed) {shown system think : List Nat}
    (shownSize : shown.length = L.publicLen) (systemSize : system.length = L.sysLen)
    (thinkSize : think.length = L.thinkLen) :
    (L.assemble shown system think).length = L.length ∧
    L.publicTokens (L.assemble shown system think) = shown ∧
    L.systemTokens (L.assemble shown system think) = system ∧
    L.thinkTokens (L.assemble shown system think) = think := by
  obtain ⟨_, _, sysPlace, thinkPlace⟩ := shape
  have first : L.sysStart ≤ shown.length := by unfold publicLen length at *; omega
  have size := insertAt_length (span := system) first
  have second : L.thinkStart ≤ (insertAt L.sysStart system shown).length := by
    unfold publicLen length at *; omega
  have outer := remove_inserted (span := think) second
  have inner := remove_inserted (span := system) first
  rw [thinkSize] at outer
  rw [systemSize] at inner
  refine ⟨?_, ?_, ?_, outer.2⟩
  · rw [assemble, insertAt_length second, size]; unfold publicLen length at *; omega
  · rw [Layout.publicTokens, assemble, outer.1, inner.1]
  · refine Eq.trans (List.ext_getElem? fun t => ?_) inner.2
    rw [systemTokens, assemble, getElem?_slice, getElem?_slice, getElem?_insertAt second]
    unfold length at *
    repeat' split
    all_goals first | rfl | omega | (congr 1; omega)

/-- Position by position, an assembled tape shows the token of the span that covers the position,
and elsewhere the public token that a client finds there by counting. -/
theorem getElem?_assemble {L : Layout} (shape : L.WellFormed) {shown system think : List Nat}
    (shownSize : shown.length = L.publicLen) (systemSize : system.length = L.sysLen)
    (thinkSize : think.length = L.thinkLen) (t : Nat) :
    (L.assemble shown system think)[t]? =
      if L.InSystem t then system[t - L.sysStart]? else
      if L.InThink t then think[t - L.thinkStart]? else shown[L.publicIndex t]? := by
  obtain ⟨_, _, sysPlace, thinkPlace⟩ := shape
  have first : L.sysStart ≤ shown.length := by unfold publicLen length at *; omega
  have second : L.thinkStart ≤ (insertAt L.sysStart system shown).length := by
    rw [insertAt_length first]; unfold publicLen length at *; omega
  rw [assemble, getElem?_insertAt second, getElem?_insertAt first, getElem?_insertAt first]
  by_cases inSystem : L.InSystem t <;> by_cases inThink : L.InThink t <;>
    simp only [inSystem, inThink, publicIndex, ite_true, ite_false] <;>
    unfold InSystem InThink length at * <;> repeat' split
  all_goals first | rfl | omega | (congr 1; omega)

/-- A client that counts positions reads off exactly the unhidden tokens of the tape. -/
theorem look_eq {L : Layout} (shape : L.WellFormed) {tape : List Nat}
    (size : tape.length = L.length) (t : Nat) :
    L.look (L.publicTokens tape) t = if L.Public t then tape[t]? else none := by
  unfold look
  split
  · rename_i seen
    have thinkInside : L.thinkStart + L.thinkLen ≤ tape.length := by
      obtain ⟨_, _, _, _⟩ := shape; unfold length at *; omega
    have rest := removeAt_length thinkInside
    obtain ⟨_, _, _, _⟩ := shape
    unfold Public InSystem InThink length at *
    rw [Layout.publicTokens, getElem?_removeAt _ (by omega), getElem?_removeAt _ (by omega),
      getElem?_removeAt _ (by omega)]
    unfold publicIndex
    repeat' split
    all_goals first | rfl | omega | (congr 1; omega)
  · rfl

/-- The first token is never hidden. -/
theorem head_public {L : Layout} (shape : L.WellFormed) {tape : List Nat}
    (size : tape.length = L.length) : tape.head? = (L.publicTokens tape).head? := by
  obtain ⟨_, _, _, _⟩ := shape
  have thinkInside : L.thinkStart + L.thinkLen ≤ tape.length := by unfold length at *; omega
  have rest := removeAt_length thinkInside
  simp only [List.head?_eq_getElem?]
  rw [Layout.publicTokens, getElem?_removeAt _ (by unfold length at *; omega),
    getElem?_removeAt _ (by omega), getElem?_removeAt _ (by omega)]
  repeat' split
  all_goals first | rfl | omega | (congr 1; omega)

/-! ## The bill of a layout -/

/-- The bill that a layout fixes. Only `cached` is the provider's word. -/
def usage (L : Layout) (cached : Nat) : Usage where
  promptPublic := L.promptLen - L.sysLen
  hiddenSystem := L.sysLen
  hiddenReasoning := L.thinkLen
  visible := L.replyLen - L.thinkLen
  cached := cached
  total := (L.promptLen - L.sysLen) + L.sysLen + L.thinkLen + (L.replyLen - L.thinkLen)

/-- Conservation: the prompt fields add up to the prompt, the reply fields to the reply, and the
total counts every token of the tape once. Cached tokens are never added to it. -/
theorem usage_conserved {L : Layout} (shape : L.WellFormed) (cached : Nat) :
    (L.usage cached).promptPublic + (L.usage cached).hiddenSystem = L.promptLen ∧
    (L.usage cached).hiddenReasoning + (L.usage cached).visible = L.replyLen ∧
    (L.usage cached).total = L.length := by
  obtain ⟨_, _, _, _⟩ := shape
  unfold usage length at *
  dsimp only
  omega

end Layout
end FlashProveServe
