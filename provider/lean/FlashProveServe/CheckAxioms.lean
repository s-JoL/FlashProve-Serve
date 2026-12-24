import FlashProveServe

/-!
# Index of all theorems

`lean/audit.py` runs this file and rejects any axiom but `propext`, `Classical.choice` and
`Quot.sound`. It also fails if a theorem of the library is missing here.
-/

/-! ## LinearSplitEquivalence -/
#print axioms FlashProveServe.LinearSplit.weight_outside
#print axioms FlashProveServe.LinearSplit.weighed_eq
#print axioms FlashProveServe.LinearSplit.sum_from_row0
#print axioms FlashProveServe.LinearSplit.sum_next
#print axioms FlashProveServe.LinearSplit.sum_own
#print axioms FlashProveServe.LinearSplit.tokenAt_outside
#print axioms FlashProveServe.LinearSplit.tokenAt_known
#print axioms FlashProveServe.LinearSplit.full_value_by_tokens
#print axioms FlashProveServe.LinearSplit.split
#print axioms FlashProveServe.LinearSplit.split_fl2
#print axioms FlashProveServe.LinearSplit.request_tape
#print axioms FlashProveServe.LinearSplit.guest_gives_fl2
#print axioms FlashProveServe.LinearSplit.fl2_gives_guest
#print axioms FlashProveServe.LinearSplit.guest_accepts_iff_exists
#print axioms FlashProveServe.LinearSplit.guest_accepts_iff
#print axioms FlashProveServe.LinearSplit.guest_accepts_or_collision
#print axioms FlashProveServe.LinearSplit.aggregate_iff
#print axioms FlashProveServe.LinearSplit.aggregate_own_or_collision
#print axioms FlashProveServe.LinearSplit.aggregate_gives_own
#print axioms FlashProveServe.LinearSplit.accepted_counts_unique
#print axioms FlashProveServe.LinearSplit.moved_token_refused
#print axioms FlashProveServe.LinearSplit.moved_token_not_proved
#print axioms FlashProveServe.LinearSplit.hidden_span_is_reasoning
#print axioms FlashProveServe.LinearSplit.accepted_span_is_reasoning
#print axioms FlashProveServe.LinearSplit.full_value_score
#print axioms FlashProveServe.LinearSplit.score_ignores_system
#print axioms FlashProveServe.LinearSplit.system_term_linear
#print axioms FlashProveServe.LinearSplit.system_row_not_judged
#print axioms FlashProveServe.LinearSplit.think_row_judged
#print axioms FlashProveServe.LinearSplit.judged_rows_count
#print axioms FlashProveServe.LinearSplit.one_mask_per_value

/-! ## NestedSplitEquivalence -/
#print axioms FlashProveServe.NestedSplit.sees_step
#print axioms FlashProveServe.NestedSplit.sees_self
#print axioms FlashProveServe.NestedSplit.one_ancestor_per_depth
#print axioms FlashProveServe.NestedSplit.sum_path
#print axioms FlashProveServe.NestedSplit.sum_blocks
#print axioms FlashProveServe.NestedSplit.weight_mapped
#print axioms FlashProveServe.NestedSplit.Place.Fits.inside
#print axioms FlashProveServe.NestedSplit.unrolled_rows
#print axioms FlashProveServe.NestedSplit.unrolled_weight
#print axioms FlashProveServe.NestedSplit.nested_is_history
#print axioms FlashProveServe.NestedSplit.nested_by_tokens
#print axioms FlashProveServe.NestedSplit.history_is_shared
#print axioms FlashProveServe.NestedSplit.ordered_inside
#print axioms FlashProveServe.NestedSplit.hidden_len_le
#print axioms FlashProveServe.NestedSplit.fill_view
#print axioms FlashProveServe.NestedSplit.fill_congr
#print axioms FlashProveServe.NestedSplit.fill_bare
#print axioms FlashProveServe.NestedSplit.fill_public
#print axioms FlashProveServe.NestedSplit.over_spans_congr
#print axioms FlashProveServe.NestedSplit.sum_public
#print axioms FlashProveServe.NestedSplit.nested_split
#print axioms FlashProveServe.NestedSplit.nested_split_fl2
#print axioms FlashProveServe.NestedSplit.bare_head
#print axioms FlashProveServe.NestedSplit.sealed_view
#print axioms FlashProveServe.NestedSplit.turn_gives_fl2
#print axioms FlashProveServe.NestedSplit.fl2_gives_turn
#print axioms FlashProveServe.NestedSplit.turn_accepts_iff
#print axioms FlashProveServe.NestedSplit.shared_term
#print axioms FlashProveServe.NestedSplit.shared_text_once
#print axioms FlashProveServe.NestedSplit.shared_row_not_judged
#print axioms FlashProveServe.NestedSplit.one_digest_one_text
#print axioms FlashProveServe.NestedSplit.one_system_prompt
#print axioms FlashProveServe.NestedSplit.turn_in_proof_or_collision
#print axioms FlashProveServe.NestedSplit.hidden_sides
#print axioms FlashProveServe.NestedSplit.turn_usage_conserved
#print axioms FlashProveServe.NestedSplit.turn_counts_unique
#print axioms FlashProveServe.NestedSplit.moved_token_not_accepted
#print axioms FlashProveServe.NestedSplit.own_thought_is_reasoning
#print axioms FlashProveServe.NestedSplit.flat_bill_unchanged
#print axioms FlashProveServe.NestedSplit.one_mask_per_turn

/-! ## BillingReference -/
#print axioms FlashProveServe.legal_end_congr
#print axioms FlashProveServe.look_stops
#print axioms FlashProveServe.derive_usage_iff
#print axioms FlashProveServe.no_visible_is_length
#print axioms FlashProveServe.bill_cases_hold

/-! ## CustomerBill -/
#print axioms FlashProveServe.billed_usage_iff
#print axioms FlashProveServe.verified_iff
#print axioms FlashProveServe.rejected_iff
#print axioms FlashProveServe.missing_is_unsettled
#print axioms FlashProveServe.altered_bill_rejected
#print axioms FlashProveServe.verified_bill_of_sealed_tape

/-! ## VisibleUsage -/
#print axioms FlashProveServe.honest_stream_reads_back
#print axioms FlashProveServe.stream_determined
#print axioms FlashProveServe.merged_stream_reads_same
#print axioms FlashProveServe.verified_counts_from_stream

/-! ## VisibleBytes -/
#print axioms FlashProveServe.Vocabulary.rebuild_iff
#print axioms FlashProveServe.Vocabulary.rebuild_count

/-! ## VisibleFrames -/
#print axioms FlashProveServe.scan_frames_iff
#print axioms FlashProveServe.check_frames_iff
#print axioms FlashProveServe.checked_totals
#print axioms FlashProveServe.merged_frames_check

/-! ## ReasoningTape -/
#print axioms FlashProveServe.take_while_length_iff
#print axioms FlashProveServe.is_reasoning_iff
#print axioms FlashProveServe.reasoning_length_unique
#print axioms FlashProveServe.legal_end_unique
#print axioms FlashProveServe.open_end_is_length

/-! ## Tape -/
#print axioms FlashProveServe.getElem?_insertAt
#print axioms FlashProveServe.getElem?_removeAt
#print axioms FlashProveServe.getElem?_slice
#print axioms FlashProveServe.insertAt_length
#print axioms FlashProveServe.removeAt_length
#print axioms FlashProveServe.slice_length
#print axioms FlashProveServe.insert_removed
#print axioms FlashProveServe.remove_inserted
#print axioms FlashProveServe.Layout.assemble_view
#print axioms FlashProveServe.Layout.view_length
#print axioms FlashProveServe.Layout.view_assembled
#print axioms FlashProveServe.Layout.getElem?_assemble
#print axioms FlashProveServe.Layout.look_eq
#print axioms FlashProveServe.Layout.head_public
#print axioms FlashProveServe.Layout.usage_conserved

/-! ## RangeSum -/
#print axioms FlashProveServe.sum_congr
#print axioms FlashProveServe.sum_zero
#print axioms FlashProveServe.sum_add
#print axioms FlashProveServe.sum_scale
#print axioms FlashProveServe.sum_extend
#print axioms FlashProveServe.sum_first
#print axioms FlashProveServe.sum_append
#print axioms FlashProveServe.sum_span
