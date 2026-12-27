# Compare checks on the same recording

## Rebuild the report without a model

From the repository root use Python 3.12 and Node.js 24+. The first command runs WebAssembly verification and compares the browser and Python readings of the whole-reply rule. For a fresh distribution check the checksum manifest against a trusted source.

```sh
python3 -B online/compare_study.py > report.json
diff -u online/comparison.json report.json
python3 -B online/serving_cost.py report
python3 -B online/reproduce.py > trial.json
diff -u online/metrics.json trial.json
```

For the full cross-check, build the native programs via the [provider guide](../provider/README.md), install `provider/dist/*.whl` in a clean environment, and supply a Git checkout of [FlashProve](https://github.com/anthropics/FlashProve/tree/c0b901329435f3060a9b98720529ef1d5575ae69) and a Rust compiler with edition 2024. The checkout must contain the pinned commit. The wrapper extracts its files into a temporary directory.

```sh
python -B online/study_native.py --fl2 /path/to/verifier --fl2hz /path/to/fl2hz > native-study.json
python -B online/compare_study.py --upstream /path/to/FlashProve --native native-study.json > checked.json
diff -u online/comparison.json checked.json
```

The native comparison covers every new whole, body and paired statement. Matched automatic verdicts reuse the separate [sampling trial](README.md#native-cross-check) and its verifier. The WebAssembly comparison first replays those earlier statements from the same recording. For figures, install matplotlib and use `python -B online/figures.py` after verifying the report.

## Trace one receipt

- [Index](../demo/comparison/index.json) pins the profile, roster and operator label files. The digest in [integrity.mjs](../demo/comparison/integrity.mjs) identifies this distribution. It requires an authenticated copy.
- [Matched](../demo/comparison/matched/) adds 58 whole statements and 16 body statements to [three automatic batches](../demo/live/records/). The 42 body checks and 16 token pairs already exist there. Never count an extra statement as another request.
- [Routing](../demo/comparison/routing/) has 80 new signatures. Four batches contain 80 whole replies, 75 bodies, and two one-token statements for each of 35 nominations. The hypothetical standalone automatic policy would need 110 statements. The recorded run produced all 225 together.
- [Report](comparison.json) contains one row per comparison receipt. Search for `877ae415`. The body index is zero-based. The ID of the returned token is 23 and the reference token is 22. A zero candidate bound certifies the latter at the same prefix. The positive delivered upper bound controls escalation only.

The report uses [FL2's per-reply rule](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/client/src/road/rule.rs). Its input includes the whole verified grade, lengths, budget, ending and zero temperature. The wrapper uses placeholder arrays for lengths and treats the two control markers as recognized tokens. Cut at length is distinguished from a stop. The original group rule is outside this comparison. The `K > 0`, `G > 0` and union columns are retrospective screens. [The scoring contract](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/spec/ENDS.md) gives upper bounds.

## Repeat on a provisioned, isolated host

Use the environment in [Connect the service](README.md#connect-the-service). These commands are for a controlled experiment with new private directories, dedicated ports and test questions only. The live worker and the experiment planner must never consume the same queue. Keep all captures private until reviewed.

1. For matched data, use the [sampling procedure](README.md#controlled-experiment-only). Freeze a private copy after search and before draining the worker. Preserve its profile, pin, provider state, received records and queue entries, with an empty batches directory. Run `python online/run_comparison.py "$HOME_DIR" --limit 312` on the copy with its private state available. Run the regular worker on the original. Compare by receipt ID.
2. For full routing, start the 8B upstream and a second vLLM endpoint named `small` for [the 3B checkpoint](https://huggingface.co/suayptalha/DeepSeek-R1-Distill-Llama-3B). Use the same protected upstream key. Set `SMALL_URL` to its loopback base URL and `SMALL_TOKENIZER` to its tokenizer.json. Use a fresh `HOME_DIR` and set `ADAPTER_PORT=19284`. In separate shells run `python online/routing_trial.py serve` and, once ready, `python online/routing_trial.py run`. The schedule sends each question to each route exactly once. Stop the adapter with `touch "$HOME_DIR/stop"`, then unload both inference servers on a shared card.
3. Capture with `python online/study_export.py "$HOME_DIR" /private/new-study --capture`. Run `python online/run_comparison.py "$HOME_DIR" --paired --limit 365`. The planner keeps every scope for a receipt in the same batch. Verify with `python online/study_native.py --host "$HOME_DIR"` and export with `python online/study_export.py "$HOME_DIR" /private/new-study`. The static demo pins the published runs. A new run produces a different roster and new commitments.
4. For timing, provision a fresh `HOME_DIR` with only the 8B server. Set `ADAPTER_PORT=19284`. Use `python online/serving_cost.py serve` and `python online/serving_cost.py run` in separate shells. Stop via the same stop file. The warm-up records identical backend token inputs for the two paths in private storage. Only the [20 timed waves](serving_waves.json) are included. Direct calls use the raw token completions transport. Signed calls use the chat SDK with selection off. The signed path also authenticates and stores the receipt.

The [operator measurements](measurements.json) and [routing schedule](../demo/comparison/routing/routing.json) are joined after replay. Neither cryptographic verification nor the browser establishes that the route labels or clocks are truthful. The shared-card tests phase-separate generation and proving. No result measures sustained concurrent capacity.
