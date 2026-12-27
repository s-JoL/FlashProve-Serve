import FlashProveServe.CustomerBill
import FlashProveServe.VisibleBytes
import FlashProveServe.VisibleFrames

/-!
# From the recorded stream to the visible count

The client's own record of the stream gives the public reply tokens, and with them the field
`visible` and, for a reply of known length, the field `hidden_reasoning`.
-/
namespace FlashProveServe

/-- The public reply tokens of a recorded stream. -/
def reconstruct (V : Vocabulary) (limit : Nat) (frames : List Frame) : Option (List Nat) :=
  if checkFrames limit frames then
    V.rebuild (frames.flatMap Frame.content) (frames.flatMap Frame.marks)
  else none

/-- The client's view: its own prompt without the hidden span, then what it read off the stream. -/
def viewOf (V : Vocabulary) (layout : Layout) (finish : Finish) (limit : Nat)
    (promptShown : List Nat) (frames : List Frame) : Option View :=
  (reconstruct V limit frames).map fun reply => ⟨layout, promptShown ++ reply, finish, limit⟩

/-- Tokens that the stream can carry are read back exactly, however the server cut its chunks. -/
theorem honest_stream_reads_back (V : Vocabulary) {limit : Nat} {frames : List Frame}
    {tokens : List Nat} (checked : checkFrames limit frames = true)
    (carried : ∀ token ∈ tokens, V.Carried token)
    (marks : frames.flatMap Frame.marks = tokens.map V.markOf)
    (content : frames.flatMap Frame.content = tokens.flatMap V.shownBytes) :
    reconstruct V limit frames = some tokens := by
  rw [reconstruct, ite_eq_left checked]
  exact V.rebuild_iff.mpr ⟨marks, content, carried⟩

/-- Two streams that read as the same tokens have the same marks and the same text. -/
theorem stream_determined (V : Vocabulary) {limit other : Nat} {left right : List Frame}
    {tokens : List Nat} (first : reconstruct V limit left = some tokens)
    (second : reconstruct V other right = some tokens) :
    left.flatMap Frame.marks = right.flatMap Frame.marks ∧
      left.flatMap Frame.content = right.flatMap Frame.content := by
  simp only [reconstruct, Option.ite_none_right_eq_some] at first second
  obtain ⟨marks, content, _⟩ := V.rebuild_iff.mp first.2
  obtain ⟨sameMarks, sameContent, _⟩ := V.rebuild_iff.mp second.2
  exact ⟨marks.trans sameMarks.symm, content.trans sameContent.symm⟩

/-- Joining two neighbouring chunks does not change what the client reads. -/
theorem merged_stream_reads_same (V : Vocabulary) {limit : Nat} {before after : List Frame}
    {left right : Frame} {tokens : List Nat}
    (read : reconstruct V limit (before ++ left :: right :: after) = some tokens) :
    reconstruct V limit
      (before ++ ⟨left.content ++ right.content, left.marks ++ right.marks⟩ :: after) =
        some tokens := by
  simp only [reconstruct, Option.ite_none_right_eq_some] at read
  have merged : checkFrames limit _ = true := merged_frames_check read.1
  rw [reconstruct, ite_eq_left merged, ← read.2]
  simp

/-- For a verified bill, `visible` is the number of marks in the client's own record of the
stream, and `hidden_reasoning` is what the reply has beyond them. -/
theorem verified_counts_from_stream (V : Vocabulary) {profile : Profile} {evidence : Evidence}
    {rows : List BillRow} {layout : Layout} {finish : Finish} {limit : Nat}
    {promptShown : List Nat} {frames : List Frame} {view : View} {bill : Usage}
    (recorded : viewOf V layout finish limit promptShown frames = some view)
    (ownPrompt : promptShown.length = layout.promptLen - layout.sysLen)
    (seen : evidence.view = some view) (row : SoleRow evidence.requestId rows bill)
    (verified : reconcile profile evidence rows = .verified) :
    bill.visible = (frames.flatMap Frame.marks).length ∧
    bill.hiddenReasoning = layout.replyLen - (frames.flatMap Frame.marks).length ∧
    bill.promptPublic = promptShown.length ∧ bill.total = layout.length := by
  obtain ⟨reply, read, rfl⟩ := Option.map_eq_some_iff.mp recorded
  obtain ⟨_, own, usage, seenOwn, _, derived, sole⟩ := (verified_iff ..).mp verified
  obtain rfl := Option.some.inj (seen.symm.trans seenOwn)
  obtain rfl := Option.some.inj (((billed_usage_iff ..).mpr row).symm.trans
    ((billed_usage_iff ..).mpr sole))
  simp only [reconstruct, Option.ite_none_right_eq_some] at read
  have count := V.rebuild_count read.2
  simp only [deriveUsage, Option.ite_none_right_eq_some, Option.some.injEq] at derived
  obtain ⟨⟨shape, size, _⟩, same⟩ := derived
  have total := (layout.usage_conserved shape bill.cached).2.2
  rw [same] at total
  rw [List.length_append, ownPrompt, count] at size
  have visible := congrArg Usage.visible same
  have hidden := congrArg Usage.hiddenReasoning same
  have promptPublic := congrArg Usage.promptPublic same
  obtain ⟨_, _, _, _⟩ := shape
  unfold Layout.usage Layout.publicLen Layout.length at *
  dsimp only at *
  omega

end FlashProveServe
