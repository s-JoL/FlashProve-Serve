import FlashProveServe.LinearSplitEquivalence

/-!
# The reference decision for the six fields

`deriveUsage` computes a bill from what a client holds: the layout, the public tokens, the finish
reason and its own token limit. `derive_usage_iff` compares it with the full tape, whose hidden
tokens the client never sees. All it needs of them is what the proof shows: none ends the
reasoning.
-/
namespace FlashProveServe

/-- What a client holds for one request. -/
structure View where
  layout : Layout
  shown : List Nat
  finish : Finish
  limit : Nat
  deriving DecidableEq

namespace View

/-- The token behind the hidden reasoning is `</think>` or a stop token, unless the tape ends
there. -/
def Followed (profile : Profile) (view : View) : Prop :=
  let last := view.layout.thinkStart + view.layout.thinkLen
  view.layout.thinkLen = 0 ∨ last = view.layout.length ∨
    (view.layout.look view.shown last).any profile.endsReasoning = true

instance (profile : Profile) (view : View) : Decidable (view.Followed profile) := by
  unfold Followed; infer_instance

/-- The view belongs to this tape, and no hidden think token ends the reasoning. -/
structure Of (profile : Profile) (view : View) (tape : List Nat) : Prop where
  shape : view.layout.WellFormed
  size : tape.length = view.layout.length
  shown : view.layout.publicTokens tape = view.shown
  clean : ∀ v ∈ view.layout.thinkTokens tape, profile.endsReasoning v = false

end View

/-- The bill of a view. The provider's cache claim is an input, bounded by the prompt. -/
def deriveUsage (profile : Profile) (view : View) (cached : Nat) : Option Usage :=
  if view.layout.WellFormed ∧ view.shown.length = view.layout.publicLen ∧
      cached ≤ view.layout.promptLen ∧ view.Followed profile ∧
      LegalEnd profile view.limit view.layout.promptLen view.layout.length
        (view.layout.look view.shown) view.finish then
    some (view.layout.usage cached)
  else none

/-- What makes a bill right on the full tape: the hidden span is the whole reasoning, and the
reply stops at its first stop token or at the limit. -/
structure Lawful (profile : Profile) (view : View) (tape : List Nat) (cached : Nat) : Prop where
  cache : cached ≤ view.layout.promptLen
  reasoning : 0 < view.layout.thinkLen →
    view.layout.thinkLen = reasoningLength profile tape view.layout.thinkStart
  ends : LegalEnd profile view.limit view.layout.promptLen view.layout.length
    (fun t => tape[t]?) view.finish

theorem legal_end_congr {profile : Profile} {limit first last : Nat}
    {token other : Nat → Option Nat} {finish : Finish}
    (same : ∀ t, first ≤ t → (token t).any profile.isStop = (other t).any profile.isStop) :
    LegalEnd profile limit first last token finish ↔
      LegalEnd profile limit first last other finish := by
  unfold LegalEnd
  refine and_congr_right fun begun => and_congr_right fun _ => and_congr ?_ ?_
  · exact forall_congr' fun t => forall_congr' fun _ => forall_congr' fun low => by rw [same t low]
  · cases finish <;> simp only [same (last - 1) (by omega)]

/-- In the reply a client misses no stop token: those that it does not see are none. -/
theorem look_stops {profile : Profile} {view : View} {tape : List Nat} (of : view.Of profile tape)
    {t : Nat} (reply : view.layout.promptLen ≤ t) :
    (view.layout.look view.shown t).any profile.isStop = (tape[t]?).any profile.isStop := by
  rw [← of.shown, view.layout.look_eq of.shape of.size]
  split
  · rfl
  · rename_i hidden
    have inThink : view.layout.InThink t := by
      obtain ⟨_, _, _, _⟩ := of.shape
      unfold Layout.Public Layout.InSystem Layout.InThink at *; omega
    cases found : tape[t]? with
    | none => rfl
    | some v =>
      have member : v ∈ view.layout.thinkTokens tape := by
        refine List.mem_of_getElem? (i := t - view.layout.thinkStart) ?_
        unfold Layout.InThink at inThink
        rw [Layout.thinkTokens, getElem?_slice, ite_eq_left (by omega), ← found]
        congr 1; omega
      have quiet := of.clean v member
      simp only [Profile.endsReasoning, Bool.or_eq_false_iff] at quiet
      simp [quiet.2]

/-- The client's bill, computed without the hidden tokens, is the bill of the full tape: it exists
exactly if the tape makes it lawful, and then it is the layout's. -/
theorem derive_usage_iff {profile : Profile} {view : View} {tape : List Nat}
    (of : view.Of profile tape) (cached : Nat) (usage : Usage) :
    deriveUsage profile view cached = some usage ↔
      Lawful profile view tape cached ∧ usage = view.layout.usage cached := by
  have shownSize := of.shown ▸ (view.layout.view_length of.shape of.size).1
  have inside : view.layout.thinkStart + view.layout.thinkLen ≤ tape.length := by
    rw [of.size]
    obtain ⟨_, _, _, _⟩ := of.shape
    unfold Layout.length at *; omega
  have reasoning : view.Followed profile ↔ (0 < view.layout.thinkLen →
      view.layout.thinkLen = reasoningLength profile tape view.layout.thinkStart) := by
    constructor
    · intro followed some
      refine (LinearSplit.hidden_span_is_reasoning profile of.shape some of.size of.clean ?_).2
      rw [of.shown]
      exact followed.resolve_left (by omega)
    · intro exact_
      by_cases none : view.layout.thinkLen = 0
      · exact .inl none
      · have follow := ((is_reasoning_iff profile inside).mpr (exact_ (by omega))).2
        have seen : view.layout.Public (view.layout.thinkStart + view.layout.thinkLen) := by
          obtain ⟨_, _, _, _⟩ := of.shape
          unfold Layout.Public Layout.InSystem Layout.InThink; omega
        refine .inr ?_
        rw [← of.shown, view.layout.look_eq of.shape of.size, ite_eq_left seen, ← of.size]
        exact follow
  have ends := legal_end_congr (limit := view.limit) (last := view.layout.length)
    (finish := view.finish) fun t (reply : view.layout.promptLen ≤ t) => look_stops of reply
  simp only [deriveUsage, of.shape, shownSize, true_and, reasoning, ends,
    Option.ite_none_right_eq_some, Option.some.injEq, eq_comm (a := usage)]
  exact and_congr_left fun _ => ⟨fun ⟨cache, span, legal⟩ => ⟨cache, span, legal⟩,
    fun ⟨cache, span, legal⟩ => ⟨cache, span, legal⟩⟩

/-- A reply without visible tokens is all reasoning, and it ended at the client's own limit. -/
theorem no_visible_is_length {profile : Profile} {view : View} {tape : List Nat}
    (of : view.Of profile tape) {cached : Nat} {usage : Usage}
    (derived : deriveUsage profile view cached = some usage) (silent : usage.visible = 0) :
    view.finish = .length ∧ usage.hiddenReasoning = view.limit := by
  obtain ⟨lawful, rfl⟩ := (derive_usage_iff of cached _).mp derived
  have conserved := (view.layout.usage_conserved of.shape cached).2.1
  have hidden : ¬ view.layout.Public (view.layout.length - 1) := by
    obtain ⟨_, _, _, _⟩ := of.shape
    unfold Layout.usage Layout.Public Layout.InThink Layout.length at *
    dsimp only at *
    omega
  have quiet : (tape[view.layout.length - 1]?).any profile.isStop = false := by
    have reply := of.shape.2.1
    rw [← look_stops of (by unfold Layout.length; omega), Layout.look, ite_eq_right hidden]
    rfl
  obtain ⟨finish, full⟩ := open_end_is_length lawful.ends quiet
  refine ⟨finish, ?_⟩
  unfold Layout.length at full
  omega

/-! ## Worked cases -/

structure BillCase where
  name : String
  view : View
  cached : Nat
  expected : Option Usage

/-- `</think>` is 90, the stop tokens are 91 and 92. -/
def sampleProfile : Profile := ⟨90, [91, 92]⟩

/-- Prompts are `1, s, s, 9` with a hidden system prompt and `1, 9` without. -/
def billCases : List BillCase := [
  ⟨"joint, natural stop", ⟨⟨4, 5, 1, 2, 4, 2⟩, [1, 9, 90, 21, 91], .stop, 16⟩, 3,
    some ⟨2, 2, 2, 3, 3, 9⟩⟩,
  ⟨"nothing visible, 48 hidden", ⟨⟨4, 48, 1, 2, 4, 48⟩, [1, 9], .length, 48⟩, 0,
    some ⟨2, 2, 48, 0, 0, 52⟩⟩,
  ⟨"48/0 billed as 47/1", ⟨⟨4, 48, 1, 2, 4, 47⟩, [1, 9], .length, 48⟩, 0, none⟩,
  ⟨"47/1 with a token of the reasoning shown", ⟨⟨4, 48, 1, 2, 4, 47⟩, [1, 9, 31], .length, 48⟩, 0,
    none⟩,
  ⟨"49 hidden under a limit of 48", ⟨⟨4, 49, 1, 2, 4, 49⟩, [1, 9], .length, 48⟩, 0, none⟩,
  ⟨"reasoning closed by the last token", ⟨⟨4, 4, 1, 2, 4, 3⟩, [1, 9, 90], .length, 4⟩, 0,
    some ⟨2, 2, 3, 1, 0, 8⟩⟩,
  ⟨"stop inside the reasoning", ⟨⟨4, 2, 1, 2, 4, 1⟩, [1, 9, 92], .stop, 16⟩, 0,
    some ⟨2, 2, 1, 1, 0, 6⟩⟩,
  ⟨"system prompt only", ⟨⟨4, 2, 1, 2, 0, 0⟩, [1, 9, 21, 91], .stop, 16⟩, 4,
    some ⟨2, 2, 0, 2, 4, 6⟩⟩,
  ⟨"reasoning only", ⟨⟨2, 3, 0, 0, 2, 1⟩, [1, 9, 90, 91], .stop, 16⟩, 0,
    some ⟨2, 0, 1, 2, 0, 5⟩⟩,
  ⟨"public opening tag ahead", ⟨⟨2, 4, 0, 0, 3, 1⟩, [1, 9, 89, 90, 91], .stop, 16⟩, 0,
    some ⟨2, 0, 1, 3, 0, 6⟩⟩,
  ⟨"tokens behind the stop", ⟨⟨2, 4, 0, 0, 2, 1⟩, [1, 9, 90, 91, 21], .stop, 16⟩, 0, none⟩,
  ⟨"length below the limit", ⟨⟨2, 3, 0, 0, 2, 1⟩, [1, 9, 90, 21], .length, 16⟩, 0, none⟩,
  ⟨"stop without a stop token", ⟨⟨2, 3, 0, 0, 2, 1⟩, [1, 9, 90, 21], .stop, 16⟩, 0, none⟩,
  ⟨"cache above the prompt", ⟨⟨2, 3, 0, 0, 2, 1⟩, [1, 9, 90, 91], .stop, 16⟩, 3, none⟩,
  ⟨"first token hidden", ⟨⟨4, 2, 0, 2, 0, 0⟩, [1, 9, 21, 91], .stop, 16⟩, 0, none⟩,
  ⟨"empty reply", ⟨⟨4, 0, 1, 2, 0, 0⟩, [1, 9], .length, 0⟩, 0, none⟩]

/-- The reference decision gives the expected bill, or refuses, in every worked case. -/
theorem bill_cases_hold : ∀ billCase ∈ billCases,
    deriveUsage sampleProfile billCase.view billCase.cached = billCase.expected := by
  decide +kernel

end FlashProveServe
