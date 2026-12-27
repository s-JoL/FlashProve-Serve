/-!
# Chunks of the visible stream

A chunk brings text and the marks of its tokens (`PROTOCOL.md`, section 8). A token may end inside
a character, so the text can lag behind the marks, but only by the bytes of one unfinished
character: at most three in UTF-8. `checkFrames` tests this chunk by chunk. The bytes of the field
`x` are taken as text of the last chunk.
-/
namespace FlashProveServe

structure Frame where
  content : List UInt8
  marks : List Int

/-- The bytes that a mark announces. A control token has none. -/
def markWidth (mark : Int) : Nat := mark.toNat

namespace Frame

def announced (frame : Frame) : Nat := (frame.marks.map markWidth).sum

end Frame

def scanFrames (limit used : Nat) (carried : Int) : List Frame → Bool
  | [] => decide (carried = 0)
  | frame :: rest =>
    let updated := carried + frame.announced - frame.content.length
    decide (used + frame.marks.length ≤ limit ∧ (∀ mark ∈ frame.marks, mark ≠ 0) ∧
      0 ≤ updated ∧ updated ≤ 3) &&
    scanFrames limit (used + frame.marks.length) updated rest

/-- The client's running check: marks are not zero, no more tokens than `limit`, and the text lags
by zero to three bytes, and by none at the end. -/
def checkFrames (limit : Nat) (frames : List Frame) : Bool := scanFrames limit 0 0 frames

/-- Bytes announced but not yet received. -/
def lag (frames : List Frame) : Int :=
  (((frames.flatMap Frame.marks).map markWidth).sum : Int) - (frames.flatMap Frame.content).length

theorem scan_frames_iff (limit : Nat) (frames : List Frame) : ∀ (used : Nat) (carried : Int),
    used ≤ limit → 0 ≤ carried → carried ≤ 3 →
    (scanFrames limit used carried frames = true ↔
      used + (frames.flatMap Frame.marks).length ≤ limit ∧
      (∀ mark ∈ frames.flatMap Frame.marks, mark ≠ 0) ∧
      (∀ before, before <+: frames → 0 ≤ carried + lag before ∧ carried + lag before ≤ 3) ∧
      carried + lag frames = 0) := by
  have empty : lag [] = 0 := rfl
  induction frames with
  | nil =>
    intro used carried _ _ _
    simp [scanFrames, empty]
    omega
  | cons frame rest step =>
    intro used carried within low high
    have shift : ∀ tail, carried + lag (frame :: tail) =
        carried + frame.announced - frame.content.length + lag tail := by
      intro tail
      simp [lag, Frame.announced]
      omega
    simp only [scanFrames, Bool.and_eq_true, decide_eq_true_eq, List.flatMap_cons,
      List.length_append, List.forall_mem_append, shift]
    constructor
    · rintro ⟨⟨count, own, nextLow, nextHigh⟩, scanned⟩
      obtain ⟨total, others, bounds, ends⟩ := (step _ _ count nextLow nextHigh).mp scanned
      refine ⟨by omega, ⟨own, others⟩, ?_, ends⟩
      rintro (_ | ⟨first, tail⟩) isPrefix
      · omega
      · obtain ⟨rfl, inside⟩ := List.cons_prefix_cons.mp isPrefix
        exact shift tail ▸ bounds tail inside
    · rintro ⟨total, ⟨own, others⟩, bounds, ends⟩
      have next := shift [] ▸ bounds [frame] (by simp)
      refine ⟨⟨by omega, own, by omega, by omega⟩, (step _ _ (by omega) (by omega) (by omega)).mpr
        ⟨by omega, others, fun before isPrefix => ?_, ends⟩⟩
      exact shift before ▸ bounds _ (List.cons_prefix_cons.mpr ⟨rfl, isPrefix⟩)

/-- What the running check means for the whole stream. -/
theorem check_frames_iff (limit : Nat) (frames : List Frame) :
    checkFrames limit frames = true ↔
      (frames.flatMap Frame.marks).length ≤ limit ∧
      (∀ mark ∈ frames.flatMap Frame.marks, mark ≠ 0) ∧
      (∀ before, before <+: frames → 0 ≤ lag before ∧ lag before ≤ 3) ∧ lag frames = 0 := by
  simpa [checkFrames] using
    scan_frames_iff limit frames 0 0 (Nat.zero_le limit) (by decide) (by decide)

/-- All announced bytes have come, and the tokens keep to the limit. -/
theorem checked_totals {limit : Nat} {frames : List Frame}
    (checked : checkFrames limit frames = true) :
    ((frames.flatMap Frame.marks).map markWidth).sum = (frames.flatMap Frame.content).length ∧
      (frames.flatMap Frame.marks).length ≤ limit := by
  obtain ⟨within, _, _, ends⟩ := (check_frames_iff limit frames).mp checked
  unfold lag at ends
  exact ⟨by omega, within⟩

/-- A proxy that joins two neighbouring chunks does no harm. -/
theorem merged_frames_check {limit used : Nat} {carried : Int} {before after : List Frame}
    {left right : Frame}
    (checked : scanFrames limit used carried (before ++ left :: right :: after) = true) :
    scanFrames limit used carried
      (before ++ ⟨left.content ++ right.content, left.marks ++ right.marks⟩ :: after) = true := by
  induction before generalizing used carried <;>
    grind [scanFrames, Frame.announced]

end FlashProveServe
