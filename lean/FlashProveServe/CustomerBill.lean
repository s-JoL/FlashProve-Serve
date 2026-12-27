import FlashProveServe.BillingReference

/-!
# The verdict on an external bill

`PROTOCOL.md` section 10. `Check` is an input: what the client's run of the signature check, FL2's
verifier and the PLONK verifier reported. That those checks are sound is not proved here;
`verified_bill_of_sealed_tape` takes the guest's relation itself as its hypothesis.
-/
namespace FlashProveServe

/-- The outcome of the cryptographic checks. `missing` covers a proof that is absent, late or cut
off, a failed network, an absent tool and an unknown pin. -/
inductive Check
  | passed
  | failed
  | missing
  deriving DecidableEq

/-- What a client has gathered on one request. A part that it lacks is `none`. -/
structure Evidence where
  requestId : String
  check : Check
  view : Option View
  /-- The six fields of the signed stage-1 receipt. -/
  signed : Option Usage

structure BillRow where
  requestId : String
  usage : Usage

inductive Verdict
  | verified
  | rejected
  | faultOrUnsettled
  deriving DecidableEq

/-- The bill's only row for a request. No row or several rows settle nothing. -/
def billedUsage (requestId : String) (rows : List BillRow) : Option Usage :=
  match rows.filter fun row => decide (row.requestId = requestId) with
  | [row] => some row.usage
  | _ => none

def reconcile (profile : Profile) (evidence : Evidence) (rows : List BillRow) : Verdict :=
  match evidence.check, evidence.view, evidence.signed, billedUsage evidence.requestId rows with
  | .failed, _, _, _ => .rejected
  | .passed, some view, some signed, some billed =>
    if deriveUsage profile view signed.cached = some signed ∧ billed = signed then .verified
    else .rejected
  | _, _, _, _ => .faultOrUnsettled

def SoleRow (requestId : String) (rows : List BillRow) (usage : Usage) : Prop :=
  ∃ before after : List BillRow, rows = before ++ ⟨requestId, usage⟩ :: after ∧
    (∀ row ∈ before, row.requestId ≠ requestId) ∧ ∀ row ∈ after, row.requestId ≠ requestId

theorem billed_usage_iff (requestId : String) (rows : List BillRow) (usage : Usage) :
    billedUsage requestId rows = some usage ↔ SoleRow requestId rows usage := by
  constructor
  · intro billed
    unfold billedUsage at billed
    split at billed
    · rename_i row only
      cases billed
      obtain ⟨before, after, split, ahead, own, behind⟩ := List.filter_eq_cons_iff.mp only
      obtain rfl : row.requestId = requestId := by simpa using own
      exact ⟨before, after, split, by simpa using ahead,
        by simpa [List.filter_eq_nil_iff] using behind⟩
    · cases billed
  · rintro ⟨before, after, rfl, ahead, behind⟩
    have noneAhead : before.filter (fun row => decide (row.requestId = requestId)) = [] := by
      simpa [List.filter_eq_nil_iff] using ahead
    have noneBehind : after.filter (fun row => decide (row.requestId = requestId)) = [] := by
      simpa [List.filter_eq_nil_iff] using behind
    simp [billedUsage, List.filter_append, noneAhead, noneBehind]

/-- `VERIFIED` means that all checks passed, and that the receipt, the client's own count and the
only row of the bill agree in all six fields. -/
theorem verified_iff (profile : Profile) (evidence : Evidence) (rows : List BillRow) :
    reconcile profile evidence rows = .verified ↔
      evidence.check = .passed ∧ ∃ view usage, evidence.view = some view ∧
        evidence.signed = some usage ∧ deriveUsage profile view usage.cached = some usage ∧
        SoleRow evidence.requestId rows usage := by
  simp only [← billed_usage_iff]
  unfold reconcile
  split
  · rename_i failed; simp [failed]
  · rename_i view signed billed passed seen receipt row
    simp only [passed, seen, receipt, row, Option.some.injEq]
    split
    · rename_i agrees
      exact ⟨fun _ => ⟨trivial, view, signed, rfl, rfl, agrees.1, agrees.2⟩, fun _ => rfl⟩
    · rename_i differs
      refine ⟨nofun, ?_⟩
      rintro ⟨_, _, _, rfl, rfl, counted, same⟩
      exact (differs ⟨counted, same⟩).elim
  · rename_i incomplete
    refine ⟨nofun, ?_⟩
    rintro ⟨passed, view, usage, seen, receipt, _, row⟩
    exact (incomplete view usage usage passed seen receipt row).elim

/-- `REJECTED` needs a failed check, or complete material whose counts contradict each other. -/
theorem rejected_iff (profile : Profile) (evidence : Evidence) (rows : List BillRow) :
    reconcile profile evidence rows = .rejected ↔
      evidence.check = .failed ∨ evidence.check = .passed ∧ ∃ view signed billed,
        evidence.view = some view ∧ evidence.signed = some signed ∧
        SoleRow evidence.requestId rows billed ∧
        ¬ (deriveUsage profile view signed.cached = some signed ∧ billed = signed) := by
  simp only [← billed_usage_iff]
  unfold reconcile
  split
  · rename_i failed; simp [failed]
  · rename_i view signed billed passed seen receipt row
    simp only [passed, seen, receipt, row, Option.some.injEq]
    split
    · rename_i agrees
      refine ⟨nofun, ?_⟩
      rintro (impossible | ⟨_, _, _, _, rfl, rfl, rfl, differs⟩)
      · cases impossible
      · exact (differs agrees).elim
    · rename_i differs
      exact ⟨fun _ => .inr ⟨trivial, view, signed, billed, rfl, rfl, rfl, differs⟩, fun _ => rfl⟩
  · rename_i notFailed incomplete
    refine ⟨nofun, ?_⟩
    rintro (failed | ⟨passed, view, signed, billed, seen, receipt, row, _⟩)
    · exact (notFailed failed).elim
    · exact (incomplete view signed billed passed seen receipt row).elim

/-- Without a proof there is neither a pass nor an accusation, whatever the bill says. -/
theorem missing_is_unsettled (profile : Profile) (evidence : Evidence) (rows : List BillRow)
    (missing : evidence.check = .missing) :
    reconcile profile evidence rows = .faultOrUnsettled := by
  unfold reconcile
  rw [missing]

/-- With all material at hand, a bill that differs from the receipt in any field is rejected. -/
theorem altered_bill_rejected (profile : Profile) (evidence : Evidence) (rows : List BillRow)
    {view : View} {signed billed : Usage} (passed : evidence.check = .passed)
    (seen : evidence.view = some view) (receipt : evidence.signed = some signed)
    (row : SoleRow evidence.requestId rows billed) (altered : billed ≠ signed) :
    reconcile profile evidence rows = .rejected :=
  (rejected_iff profile evidence rows).mpr
    (.inr ⟨passed, view, signed, billed, seen, receipt, row, fun agrees => altered agrees.2⟩)

/-- **A verified bill is the bill of the sealed tape.** If the guest accepted a block with the
client's layout and public tokens, and its forbidden list has `</think>` and all stop tokens, a
verified row counts the tape that FL2 sealed: the reasoning up to its first legal stop, the whole
prompt, the whole reply, each token once. -/
theorem verified_bill_of_sealed_tape {R : Type} [Lean.Grind.CommRing R] {profile : Profile}
    {evidence : Evidence} {rows : List BillRow} {view : View} {bill : Usage}
    {H : LinearSplit.Primitives R} {C : LinearSplit.Coins R} {B : LinearSplit.Block R}
    {W : LinearSplit.Witness R} (accepted : LinearSplit.GuestAccepts H C B W)
    (layout : B.layout = view.layout) (shown : B.shown = view.shown)
    (forbids : ∀ v, profile.endsReasoning v = true → v ∈ B.forbiddenThink)
    (seen : evidence.view = some view) (row : SoleRow evidence.requestId rows bill)
    (verified : reconcile profile evidence rows = .verified) :
    let q := B.request W
    Lawful profile view q.tape bill.cached ∧
    bill.promptPublic + bill.hiddenSystem = q.prompt.length ∧ bill.hiddenSystem = W.system.length ∧
    bill.hiddenReasoning + bill.visible = q.reply.length ∧
    bill.hiddenReasoning = W.think.length ∧ bill.total = q.tape.length := by
  obtain ⟨_, own, usage, seenOwn, _, derived, sole⟩ := (verified_iff ..).mp verified
  obtain rfl := Option.some.inj (seen.symm.trans seenOwn)
  obtain rfl := Option.some.inj (((billed_usage_iff ..).mpr row).symm.trans
    ((billed_usage_iff ..).mpr sole))
  obtain ⟨size, publicPart, _, think⟩ := B.layout.view_assembled accepted.shape accepted.shownSize
    accepted.systemSize accepted.thinkSize
  have tape := LinearSplit.request_tape B W
  have of : view.Of profile (B.request W).tape := by
    refine ⟨layout ▸ accepted.shape, by rw [tape, size, layout],
      by rw [tape, ← layout, publicPart, shown], ?_⟩
    rw [tape, ← layout, think]
    intro v member
    cases ends : profile.endsReasoning v with
    | false => rfl
    | true => exact absurd (forbids v ends) (accepted.thinkClean v member)
  obtain ⟨lawful, same⟩ := (derive_usage_iff of _ _).mp derived
  obtain ⟨prompt, reply, total⟩ := view.layout.usage_conserved of.shape bill.cached
  rw [← same] at prompt reply total
  have promptLen : (B.request W).prompt.length = view.layout.promptLen := by
    simp only [LinearSplit.Block.request, List.length_take, size, ← layout, Layout.length]; omega
  have replyLen : (B.request W).reply.length = view.layout.replyLen := by
    simp only [LinearSplit.Block.request, List.length_drop, size, ← layout, Layout.length]; omega
  refine ⟨lawful, prompt.trans promptLen.symm, ?_, reply.trans replyLen.symm, ?_,
    total.trans of.size.symm⟩
  · rw [accepted.systemSize, layout, same]; rfl
  · rw [accepted.thinkSize, layout, same]; rfl

end FlashProveServe
