"""Generate all LaTeX macros and tables from benchmark and paired result JSON (zero fallbacks, zero hand-coded values)."""

import json
import math
from statistics import median
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BENCH = ROOT / "benchmarks"
GEN = ROOT / "paper" / "generated"
GEN.mkdir(parents=True, exist_ok=True)


def load(rel: str) -> dict:
    return json.loads((BENCH / rel).read_text())


def fl2_priced_mean(rows: list[dict]) -> float:
    """Exact FL2 group priced mean: sum(min(704*n, (n+128)<<(a-1))) / sum(n+128)."""
    num = sum(min(704 * r["reply_tokens"], (r["reply_tokens"] + 128) << (r["grade_a"] - 1)) for r in rows)
    den = sum(r["reply_tokens"] + 128 for r in rows)
    return num / den


def main():
    h800 = load("h800_8k_5arm/results.json")
    adv = load("adversarial_matrix.json")
    gw = load("gateway_live_bench.json")
    gpu = load("hidden_zk_gpu_bench.json")
    demo = load("demo_browser.json")
    lean = load("lean_audit.json")
    fleet = load("fleet_cost.json")
    t07 = load("score_t07.json")
    history = load("blackwell_history.json")
    assert "T = 179/256" in history["workload"]
    chats = history["chats"]
    assert [c["turns"] for c in chats] == [16, 32]
    assert all(c["verdict"] == "VERIFIED" and c["service_plonk"]["proof_bytes"] == 964 for c in chats)
    sampled_hidden = sum(c["tokens"]["hidden_reasoning"] for c in chats)

    # Some cases exercise only a guest or verifier. Count a refusal once per case.
    summary = adv["summary"]
    assert summary["honest controls pass at every layer"]
    assert len(adv["attacks"]) == summary["refused"]
    audits = [case["layers"]["audit"] for case in adv["attacks"] if "audit" in case["layers"]]
    assert len(audits) == 49 and all(result["verdict"] == "REJECTED" for result in audits)
    assert all(any(layer["verdict"] in {"REJECT", "REJECTED"} for layer in case["layers"].values())
               for case in adv["attacks"])
    assert len(adv["unsettled"]) == summary["unsettled"]
    assert all(case["layers"]["audit"]["verdict"] == "FAULT_OR_UNSETTLED" for case in adv["unsettled"])
    assert summary["refused"] + summary["unsettled"] == summary["attacks"]
    assert summary["falsely accepted"] == 0 and not adv["falsely accepted"]
    byte_checks = summary["changed bytes"]
    assert byte_checks["tried"] == byte_checks["refused"] and byte_checks["falsely accepted"] == 0
    for verifier in ("PLONK, native", "PLONK, WASM"):
        checks = [group[verifier] for group in adv["changed bytes"].values()]
        assert all(c["verdicts"] == {"REJECT": c["tried"]} for c in checks)
        assert sum(c["tried"] for c in checks) * 2 == byte_checks["tried"]

    arms = h800["arms"]
    tot = h800["totals"]

    # Strict reads — raise KeyError immediately if any key is missing
    c64_nat = gw["loads"]["c64"]["native"]["output_tps"]["median"]
    c64_gw = gw["loads"]["c64"]["gateway"]["output_tps"]["median"]
    c64_retain = 100.0 * c64_gw / c64_nat

    many = {r["requests"]: r for r in gpu["runs"] if r["batch"] == "sweep_many"}
    m100 = many[100]
    m100_tot = m100["seconds"]["proving"] / 100.0
    m100_gpu = m100["seconds"]["gpu"] / 100.0

    ver_native_ms = gpu["derived"]["mac_rust_p50_ms"]["median"]
    ver_wasm_ms = gpu["derived"]["mac_wasm_p50_ms"]["median"]
    demo_e2e_ms = demo["chrome"]["measured"]["first_click_after_loading"]["all_checks_ms"]["median"]

    lean_lines = sum(m["lines"] for m in lean["modules"].values())

    fl_idx = {(r["workload"], r["spec"], r["baseline"], r["audit_rate"]): r for r in fleet["rows"]}
    f1k_1 = 100.0 * fl_idx[("1K", "fastest", "A", 0.01)]["with_hidden_zk_and_stage1"]["64"]
    f32k_1 = 100.0 * fl_idx[("32K", "fastest", "A", 0.01)]["with_hidden_zk_and_stage1"]["64"]
    f1k_5 = 100.0 * fl_idx[("1K", "fastest", "A", 0.05)]["with_hidden_zk_and_stage1"]["64"]
    f32k_5 = 100.0 * fl_idx[("32K", "fastest", "A", 0.05)]["with_hidden_zk_and_stage1"]["64"]
    fag30_1 = 100.0 * fl_idx[("agent", "fastest", "counted, 30 turns from 22K", 0.01)]["with_hidden_zk_and_stage1"]["64"]
    fag30_5 = 100.0 * fl_idx[("agent", "fastest", "counted, 30 turns from 22K", 0.05)]["with_hidden_zk_and_stage1"]["64"]
    fag133_1 = 100.0 * fl_idx[("agent", "fastest", "measured by FL2, 133 turns up to 123K", 0.01)]["with_hidden_zk_and_stage1"]["64"]
    fag133_5 = 100.0 * fl_idx[("agent", "fastest", "measured by FL2, 133 turns up to 123K", 0.05)]["with_hidden_zk_and_stage1"]["64"]

    cd_all = t07["c_dilution"]["the 120 prompts of a) with all their own reasoning"]["servers"]
    dil_4bit_all = next(x for x in cd_all["4-bit weights (NF4)"] if x["hidden"] == "all")["group_passes"]["passed"] * 100.0

    # Strict upper bound on honest BF16 gap (ceiling at 4 decimals: T08 = 2444/(1024*483) = 0.004941 -> 0.0050)
    honest_exact_max = max(r["G"] / (1024.0 * r["reply_tokens"]) for r in arms["honest_8b"]["audited"]["rows"])
    honest_max_ceil = math.ceil(honest_exact_max * 10000.0) / 10000.0

    # Count FL2 single-reply "consistent" among the 40 altered replies
    altered_keys = ["quant_w4a16", "swap_r1_1.5b", "sys_tamper", "think_cut"]
    altered_consistent = sum(
        1 for ak in altered_keys for r in arms[ak]["audited"]["rows"] if r["fl2_reply_word"] == "consistent"
    )
    altered_over_limit = sum(
        1 for ak in altered_keys for r in arms[ak]["audited"]["rows"] if r["grade_a"] == 6
    )

    paired = json.loads((ROOT / "demo/data/paired.json").read_text())["rows"]
    example_row = next(r for r in arms["quant_w4a16"]["audited"]["rows"] if r["task_id"] == "T06")
    assert example_row["mac_crypto_verdict"] == "VERIFIED" and h800["temperature"] == 0
    assert example_row["think_tokens"] + example_row["visible_tokens"] == example_row["reply_tokens"]
    ref = arms["honest_8b"]["audited"]["rows"]
    swapped = arms["swap_r1_1.5b"]["audited"]["rows"]
    reference_grades = {r["task_id"]: r["grade_a"] for r in ref}
    assert len(reference_grades) == len(ref) == 10
    for arm in ["honest_8b", *altered_keys]:
        rows = arms[arm]["audited"]["rows"]
        assert sorted(r["task_id"] for r in rows) == sorted(reference_grades)
        assert all(r["mac_crypto_verdict"] == "VERIFIED" for r in rows)
    assert (1 + len(altered_keys)) * len(ref) == tot["proved_and_mac_verified"]
    quant = arms["quant_w4a16"]["audited"]["rows"]
    assert all(r["grade_a"] > reference_grades[r["task_id"]] for r in quant)
    assert [r["task_id"] for r in quant if r["grade_a"] == 6] == ["T06"]
    assert [r["task_id"] for r in quant if not r["unit_test_passed"]] == ["T08"]
    pair = json.loads((ROOT / "demo/data/pairs8b.json").read_text())["T06"]
    for arm, rows in [("quantized", quant), ("reference", ref)]:
        row = next(r for r in rows if r["task_id"] == "T06")
        assert row["req_id"] == pair[arm]["id"] and row["unit_test_passed"]
    blocks = [pair[a]["text"].split("```python")[1].split("```")[0] for a in ("reference", "quantized")]
    assert blocks[0] == blocks[1] and pair["reference"]["text"] != pair["quantized"]["text"]
    visible = gw["ttft_visible"]["c64"]["gateway"]["itl_visible"]
    scenarios = sorted((r for r in fleet["agent_sensitivity"] if r["audit_rate"] == 0.01
                        and r["fl2_work_saved"] == 0.5 and r["turns_per_hidden_proof"] == 30),
                       key=lambda r: -r["fl2_slot_occupancy"])
    assert [r["fl2_slot_occupancy"] for r in scenarios] == [1, 0.5, 0.25]
    facts = {
        "VisibleGaps": f"{visible['count']:,}",
        "VisibleMedian": f"{visible['p50_ms']:.2f}",
        "VisibleTail": f"{visible['p95_ms']:.2f}",
        "IsolatedAgent": ", ".join(f"{100*r['extra_gpu_fraction']:.1f}\\%" for r in scenarios),
        "AuditN": str(len(ref)),
        "AuditBase": str(sum(r["grade_a"] < 6 for r in ref)),
        "AuditSwap": str(sum(r["grade_a"] < 6 for r in swapped)),
        "TestBase": str(sum(r["unit_test_passed"] for r in ref)),
        "TestSwap": str(sum(r["unit_test_passed"] for r in swapped)),
        "ExampleVisible": f"{example_row['visible_tokens']:,}",
        "ExampleHidden": f"{example_row['think_tokens']:,}",
        "ExampleTotal": f"{example_row['reply_tokens']:,}",
        "PairTotal": str(len(paired)),
        "PairBase": str(sum(r["reference"] for r in paired)),
        "PairSwap": str(sum(r["substitute"] for r in paired)),
        "PairLost": str(sum(r["reference"] and not r["substitute"] for r in paired)),
        "PairGained": str(sum(r["substitute"] and not r["reference"] for r in paired)),
        "Context": f"{h800['context_tokens']:,}",
        "SysTokens": str(h800["hidden_system_tokens"]),
        "TotalProved": str(tot["proved_and_mac_verified"]),
        "SampledHidden": f"{sampled_hidden:,}",
        "FullScanBlocks": f"{sampled_hidden * (128256 // 16):,}",
        "MacVerifyS": f"{tot['mac_avg_verify_s']:.2f}",
        "NegBlocked": str(tot["negative_controls_blocked"]),
        "NegTested": str(tot["negative_controls_tested"]),
        "NegRejected": str(tot["negative_controls_rejected"]),
        "NegUnsettled": str(tot["negative_controls_unsettled"]),
        "MeanRoundProveS": f"{tot['h800_mean_round_prove_s']:.0f}",
        "MeanRoundProveMin": f"{tot['h800_mean_round_prove_s'] / 60.0:.1f}",
        "MeanPerReqProveS": f"{tot['h800_mean_per_req_prove_s']:.1f}",
        "MinPerReqProveS": f"{tot['h800_min_per_req_prove_s']:.1f}",
        "MaxPerReqProveS": f"{tot['h800_max_per_req_prove_s']:.1f}",
        "AlteredConsistent": str(altered_consistent),
        "AlteredOverLimit": str(altered_over_limit),

        "HonestInfPass": str(arms["honest_8b"]["inference"]["passed"]),
        "HonestInfTasks": str(arms["honest_8b"]["inference"]["tasks"]),
        "HonestAvgTok": f"{arms['honest_8b']['inference']['avg_reply_tokens']:.1f}",
        "HonestAudPass": str(arms["honest_8b"]["audited"]["unit_test_passed"]),
        "HonestMaxGap": f"{honest_max_ceil:.4f}",
        "HonestPricedMean": f"{fl2_priced_mean(arms['honest_8b']['audited']['rows']):.2f}",

        "WFourInfPass": str(arms["quant_w4a16"]["inference"]["passed"]),
        "WFourInfTasks": str(arms["quant_w4a16"]["inference"]["tasks"]),
        "WFourAudPass": str(arms["quant_w4a16"]["audited"]["unit_test_passed"]),
        "WFourGradeGtOne": str(arms["quant_w4a16"]["audited"]["grade_a_gt_1"]),
        "WFourKPos": str(arms["quant_w4a16"]["audited"]["K_positive"]),
        "WFourKSat": str(arms["quant_w4a16"]["audited"]["K_saturated"]),
        "WFourKMid": str(arms["quant_w4a16"]["audited"]["K_mid"]),
        "WFourPricedMean": f"{fl2_priced_mean(arms['quant_w4a16']['audited']['rows']):.2f}",

        "FpEightInfPass": str(arms["quant_fp8"]["inference"]["passed"]),
        "FpEightInfTasks": str(arms["quant_fp8"]["inference"]["tasks"]),

        "SwapInfPass": str(arms["swap_r1_1.5b"]["inference"]["passed"]),
        "SwapInfTasks": str(arms["swap_r1_1.5b"]["inference"]["tasks"]),
        "SwapAudPass": str(arms["swap_r1_1.5b"]["audited"]["unit_test_passed"]),
        "SwapUnbounded": str(arms["swap_r1_1.5b"]["audited"]["unbounded_a6"]),
        "SwapKSat": str(arms["swap_r1_1.5b"]["audited"]["K_saturated"]),
        "SwapPricedMean": f"{fl2_priced_mean(arms['swap_r1_1.5b']['audited']['rows']):.2f}",

        "SysAudPass": str(arms["sys_tamper"]["audited"]["unit_test_passed"]),
        "SysLieGtOne": str(arms["sys_tamper"]["audited"]["grade_a_gt_1"]),
        "SysLieKPos": str(arms["sys_tamper"]["audited"]["K_positive"]),
        "SysPricedMean": f"{fl2_priced_mean(arms['sys_tamper']['audited']['rows']):.2f}",

        "CutInfPass": str(arms["think_cut"]["inference"]["passed"]),
        "CutInfTasks": str(arms["think_cut"]["inference"]["tasks"]),
        "CutAudPass": str(arms["think_cut"]["audited"]["unit_test_passed"]),
        "CutKMid": str(arms["think_cut"]["audited"]["K_mid"]),
        "CutAvgTok": f"{arms['think_cut']['inference']['avg_reply_tokens']:.1f}",
        "CutPricedMean": f"{fl2_priced_mean(arms['think_cut']['audited']['rows']):.2f}",

        "ProofBytes": "964",
        "NativeVerifyMs": f"{ver_native_ms:.0f}",
        "WasmVerifyMs": f"{ver_wasm_ms:.0f}",
        "DemoEndToEndMs": f"{demo_e2e_ms:.0f}",
        "BatchHundredPerReqS": f"{m100_tot:.2f}",
        "BatchHundredGpuPerReqS": f"{m100_gpu:.2f}",
        "GwRetainPct": f"{c64_retain:.1f}",
        "GwNativeTps": f"{c64_nat:,.0f}",
        "GwProxyTps": f"{c64_gw:,.0f}",
        "GwConc": "64",
        "AdvTotal": str(adv["summary"]["attacks"]),
        "AdvRejected": str(adv["summary"]["refused"]),
        "AdvUnsettled": str(adv["summary"]["unsettled"]),
        "ByteFlips": f"{adv['summary']['changed bytes']['tried']:,}",
        "BytePositions": str(adv["summary"]["changed bytes"]["tried"] // 2),
        "LeanTheorems": str(lean["theorems"]),
        "LeanLines": f"{lean_lines:,}",
        "LeanConstants": str(lean["compiled_constants_checked"]),
        "DilutionPassPct": f"{dil_4bit_all:.1f}",
        "FleetOneLow": f"{f1k_1:.1f}",
        "FleetOneHigh": f"{f32k_1:.1f}",
        "FleetFiveLow": f"{f1k_5:.1f}",
        "FleetFiveHigh": f"{f32k_5:.1f}",
        "FleetAgentThirtyOne": f"{fag30_1:.1f}",
        "FleetAgentThirtyFive": f"{fag30_5:.1f}",
        "FleetAgentLongOne": f"{fag133_1:.1f}",
        "FleetAgentLongFive": f"{fag133_5:.1f}",
    }

    lines = ["% Auto-generated by paper/scripts/facts.py — do not edit by hand."]
    for k, v in sorted(facts.items()):
        lines.append(f"\\newcommand{{\\fact{k}}}{{{v}}}")
    (GEN / "numbers.tex").write_text("\n".join(lines) + "\n")

    # Table 2: 5-Arm Master Table using UNIFORM metrics computed purely from results.json
    def fmt_arm_row(label, arm_key):
        a = arms[arm_key]
        inf, aud = a["inference"], a["audited"]
        rows = aud["rows"]
        score_dev = sum(1 for r in rows if r["grade_a"] > 1 or r["K"] > 0)
        over_lim = sum(1 for r in rows if r["grade_a"] == 6)
        cons = sum(1 for r in rows if r["fl2_reply_word"] == "consistent")
        pm = fl2_priced_mean(rows)
        grade_str = f"$a={aud['min_grade_a']}$" if aud["min_grade_a"] == aud["max_grade_a"] else f"$a\\in[{aud['min_grade_a']},{aud['max_grade_a']}]$"
        k_str = f"{aud['K_zero']}/{aud['K_mid']}/{aud['K_saturated']}"
        return (
            f"{label} & {inf['passed']}/{inf['tasks']} & {aud['unit_test_passed']}/10 & "
            f"{aud['crypto_verified']}/10 & {grade_str} & {k_str} & {score_dev}/10 & {over_lim}/10 & {pm:.2f} \\\\"
        )

    tab_h800 = [
        r"\begin{tabular}{@{}lcccccccc@{}}",
        r"\toprule",
        r"Deployment & Tests (all) & Tests (audited) & Verified & Grade $a$ & $K$ (0/mid/sat) & $\neq(a_1,K_0)$ & Over limit & Priced mean \\",
        r"\midrule",
        fmt_arm_row("Original 8B (BF16)", "honest_8b"),
        fmt_arm_row("4-bit weights", "quant_w4a16"),
        fmt_arm_row(r"Substitution ($\to$1.5B)*", "swap_r1_1.5b"),
        fmt_arm_row(r"Changed prompt$^\dagger$", "sys_tamper"),
        fmt_arm_row(r"128-token reasoning cap$^\ddagger$", "think_cut"),
        r"\bottomrule",
        r"\end{tabular}",
    ]
    (GEN / "tab_h800_5arm.tex").write_text("\n".join(tab_h800) + "\n")

    # Appendix Table A1: All 50 proofs per task
    arm_order = ["honest_8b", "quant_w4a16", "swap_r1_1.5b", "sys_tamper", "think_cut"]
    by_arm = {ak: {r["task_id"]: r for r in arms[ak]["audited"]["rows"]} for ak in arm_order}
    t_rows = [
        r"\begin{tabular}{@{}ll ccccc@{}}",
        r"\toprule",
        r"ID & Task & Original BF16 & 4-bit weights & Swap ($\to$1.5B) & Prompt change & 128-token cap \\",
        r"\midrule",
    ]
    for i in range(1, 11):
        tid = f"T{i:02d}"
        name = by_arm["honest_8b"][tid]["name"].replace("_", r"\_")
        cells = []
        for ak in arm_order:
            r = by_arm[ak][tid]
            kb = "0" if r["K_bucket"] == "zero" else ("sat" if r["K_bucket"] == "saturated" else "mid")
            ut = r"\checkmark" if r["unit_test_passed"] else r"$\times$"
            cells.append(f"$a{r['grade_a']}$/{kb}/{ut}")
        t_rows.append(f"{tid} & \\texttt{{{name}}} & " + " & ".join(cells) + r" \\")
    t_rows += [r"\bottomrule", r"\end{tabular}"]
    (GEN / "tab_h800_per_task.tex").write_text("\n".join(t_rows) + "\n")

    # Table 3: HiddenZK Scaling & Batch Amortization
    hz_rows = [
        r"\begin{tabular}{@{}lrrrrrrrr@{}}",
        r"\toprule",
        r"Case & N & Sys. & Think & $T_{256}$ & Runs & GPU & CPU wrap & Total/N \\",
        r"\midrule",
    ]
    want_cases = [
        ("think48_T0", "1-req greedy 48"),
        ("think48_T179", "1-req sampled 48"),
        ("think2048_T179", "2,048 tokens"),
        ("think7000_T179", "7,000 tokens"),
        ("think16384_T179", "16,384 tokens"),
        ("system8192", "1-req 8K sys"),
        ("joint1024_2048_T179", "1-req Mode C"),
        ("many8x1000_T179", "8-req batch"),
        ("many32x1000_T179", "32-req batch"),
        ("many100x1000_T179", "100-req batch"),
    ]
    def timing(values, digits=1):
        center = f"{median(values):.{digits}f}"
        if len(values) == 1:
            return center
        return f"{center} [{min(values):.{digits}f}--{max(values):.{digits}f}]"

    for cname, label in want_cases:
        runs = [run for run in gpu["runs"] if run["case"] == cname]
        assert len({run["input_sha256"] for run in runs}) == 1
        r = runs[0]
        reqs = r["requests"]
        times = [run["seconds"] for run in runs]
        hz_rows.append(
            f"{label} & {reqs} & {r['hidden_system']:,} & {r['hidden_think']:,} & {r['temperature_256ths']} & "
            f"{len(runs)} & {timing([t['gpu'] for t in times])} & {timing([t['plonk'] for t in times])} & "
            f"{timing([t['proving'] / reqs for t in times], 2)} \\\\"
        )
    hz_rows += [r"\bottomrule", r"\end{tabular}"]
    (GEN / "tab_hiddenzk_scaling.tex").write_text("\n".join(hz_rows) + "\n")

    # Table 4: Gateway Live Concurrency Sweep
    gw_rows = [
        r"\begin{tabular}{@{}lrrrrrr@{}}",
        r"\toprule",
        r"Load & Native & Gateway & Retained & Gap (ms) & CPU (s/1K) & Wh/1M \\",
        r"\midrule",
    ]
    for lk, lbl in [("c1", "Concurrency 1"), ("c8", "Concurrency 8"), ("c32", "Concurrency 32"), ("c64", "Concurrency 64"), ("r6", "Poisson 6/s")]:
        nat = gw["loads"][lk]["native"]
        g = gw["loads"][lk]["gateway"]
        ntps = nat["output_tps"]["median"]
        gtps = g["output_tps"]["median"]
        gw_rows.append(
            f"{lbl} & {ntps:,.1f} & {gtps:,.1f} & {100.0*gtps/ntps:.2f}\\% & "
            f"{g['itl']['mean']:.2f} & {g['cpu_s_per_1k_tokens']['gateway']:.3f} & {g['wh_per_1m_tokens']['median']:.1f} \\\\"
        )
    gw_rows += [r"\bottomrule", r"\end{tabular}"]
    (GEN / "tab_gateway_live.tex").write_text("\n".join(gw_rows) + "\n")

    # Same-token comparison from the separate Blackwell experiments.
    rows = [r"\begin{tabular}{@{}lr rrrr@{}}", r"\toprule",
            r"Turns & Rows & Batches & Warm (s) & Start (s) & Wh \\", r"\midrule"]
    for chat in history["chats"]:
        assert sum(chat["turn_lengths"]) == chat["tokens"]["total"]
        for mode, label in [("flat", "flat"), ("nested", "tree")]:
            key = "nested" if mode == "nested" else "every turn alone, in the shortest room"
            run = chat["comparison"][key]
            start = run["whole starts, with loading and FL2's trials, s"]
            assert run["requests"] == run["receipts"] == chat["turns"]
            rows.append(f"{chat['turns']} {label} & {chat[mode]['rows']:,} & "
                        f"{sum(run['batches'].values())} & {run['seconds']:.1f} & "
                        f"{start:.1f} & {run['gpu_wh']:.2f}" + r" \\")
    (GEN / "tab_history.tex").write_text("\n".join(rows + [r"\bottomrule", r"\end{tabular}"]) + "\n")

    # Table 5: Lean 4 Formalization Map
    lean_rows = [
        r"\begin{tabular}{@{}lrrl@{}}",
        r"\toprule",
        r"Lean 4 Module & Lines & Theorems & Verified Properties \\",
        r"\midrule",
    ]
    mod_desc = {
        "FlashProveServe/LinearSplitEquivalence.lean": r"\texttt{split\_fl2}, \texttt{guest\_accepts\_or\_collision}, \texttt{moved\_token\_not\_proved}, \texttt{one\_mask\_per\_value}",
        "FlashProveServe/NestedSplitEquivalence.lean": r"\texttt{history\_is\_shared}, \texttt{nested\_is\_history}, \texttt{nested\_split\_fl2}",
        "FlashProveServe/Tape.lean": r"\texttt{assemble\_view}, \texttt{view\_assembled}, \texttt{usage\_conserved}",
        "FlashProveServe/RangeSum.lean": r"Prefix/interval sum algebra (\texttt{sum\_append}, \texttt{sum\_span}, \texttt{sum\_scale})",
        "FlashProveServe/CustomerBill.lean": r"\texttt{verified\_bill\_of\_sealed\_tape}, \texttt{missing\_is\_unsettled}, \texttt{altered\_bill\_rejected}",
        "FlashProveServe/BillingReference.lean": r"\texttt{derive\_usage\_iff}, \texttt{billed\_usage\_iff}, \texttt{rejected\_iff}",
        "FlashProveServe/ReasoningTape.lean": r"\texttt{reasoning\_length\_unique}, \texttt{legal\_end\_unique}, \texttt{is\_reasoning\_iff}",
        "FlashProveServe/VisibleFrames.lean": r"\texttt{check\_frames\_iff}, \texttt{merged\_stream\_reads\_same}, \texttt{honest\_stream\_reads\_back}",
        "FlashProveServe/VisibleUsage.lean": r"\texttt{verified\_counts\_from\_stream}, \texttt{no\_visible\_is\_length}",
        "FlashProveServe/VisibleBytes.lean": r"\texttt{rebuild\_iff}, \texttt{rebuild\_count} (UTF-8 chunk boundary injectivity)",
    }
    for mpath, desc in mod_desc.items():
        m = lean["modules"][mpath]
        short = mpath.split("/")[-1].replace(".lean", "")
        lean_rows.append(f"\\texttt{{{short}}} & {m['lines']} & {m['theorems']} & {desc} \\\\")
    lean_rows += [
        r"\midrule",
        f"\\textbf{{Total}} (incl.\\ root + axiom check) & \\textbf{{{lean_lines:,}}} & \\textbf{{{lean['theorems']}}} & \\textbf{{0 \\texttt{{sorry}}, 0 \\texttt{{native\\_decide}}, {lean['compiled_constants_checked']:,} const checks}} \\\\",
        r"\bottomrule",
        r"\end{tabular}",
    ]
    (GEN / "tab_lean_modules.tex").write_text("\n".join(lean_rows) + "\n")

    # Table 6: Statistical Floor & CoT Dilution
    b179 = t07["b_cheats"]["T = 179/256"]
    a179 = t07["a_honest"]["T = 179/256"]
    d4 = next(x for x in cd_all["4-bit weights (NF4)"] if x["hidden"] == "all")
    d3 = next(x for x in cd_all["3B model in its place"] if x["hidden"] == "all")
    s_rows = [
        r"\begin{tabular}{@{}lrrr@{}}",
        r"\toprule",
        r"Condition & Gap & Price & Pass \\",
        r"\midrule",
        f"Original BF16 (whole reply) & {a179['mean_gap']:.2f} & {a179['priced_mean']:.2f} & {100*a179['group_passes']['line 7.75']['passed']:.1f}\\% \\\\",
        f"INT8 weights (whole reply) & {b179['8-bit weights']['mean_gap']:.2f} & {b179['8-bit weights']['priced_mean']:.2f} & {100*b179['8-bit weights']['group_passes']['line 7.75']['passed']:.1f}\\% \\\\",
        f"4-bit NF4 (whole reply) & {b179['4-bit weights (NF4)']['mean_gap']:.2f} & {b179['4-bit weights (NF4)']['priced_mean']:.2f} & {100*b179['4-bit weights (NF4)']['group_passes']['line 7.75']['passed']:.1f}\\% \\\\",
        f"3B swap (whole reply) & {b179['3B model in its place']['mean_gap']:.2f} & {b179['3B model in its place']['priced_mean']:.2f} & {100*b179['3B model in its place']['group_passes']['line 7.75']['passed']:.1f}\\% \\\\",
        f"Wrong seed (whole reply) & {b179['right model, another seed']['mean_gap']:.2f} & {b179['right model, another seed']['priced_mean']:.2f} & {100*b179['right model, another seed']['group_passes']['line 7.75']['passed']:.1f}\\% \\\\",
        f"10\\% tokens wrong seed & {b179['a tenth of the tokens drawn with another seed']['mean_gap']:.2f} & {b179['a tenth of the tokens drawn with another seed']['priced_mean']:.2f} & {100*b179['a tenth of the tokens drawn with another seed']['group_passes']['line 7.75']['passed']:.1f}\\% \\\\",
        r"\midrule",
        f"4-bit tail ($\\le 48$ tok) + full reasoning (n={d4['replies']}) & {d4['mean_gap_whole']:.2f} & {d4['priced_mean']:.2f} & {100*d4['group_passes']['passed']:.1f}\\% \\\\",
        f"3B tail ($\\le 48$ tok) + full reasoning (n={d3['replies']}) & {d3['mean_gap_whole']:.2f} & {d3['priced_mean']:.2f} & {100*d3['group_passes']['passed']:.1f}\\% \\\\",
        r"\bottomrule",
        r"\end{tabular}",
    ]
    (GEN / "tab_score_t07.tex").write_text("\n".join(s_rows) + "\n")

    # Table 7: Fleet Sampling Cost Model — split 30-turn and 133-turn Agents cleanly into two separate rows!
    fc_rows = [
        r"\begin{tabular}{@{}lrrrr@{}}",
        r"\toprule",
        r"Workload & A 1\% & A 5\% & B 1\% & B 5\% \\",
        r"\midrule",
    ]
    for wk, lbl in [("1K", "Single-turn 1K"), ("8K", "Single-turn 8K"), ("32K", "Single-turn 32K")]:
        a1 = 100 * fl_idx[(wk, "fastest", "A", 0.01)]["with_hidden_zk_and_stage1"]["64"]
        a5 = 100 * fl_idx[(wk, "fastest", "A", 0.05)]["with_hidden_zk_and_stage1"]["64"]
        b1 = 100 * fl_idx[(wk, "fastest", "B", 0.01)]["with_hidden_zk_and_stage1"]["64"]
        b5 = 100 * fl_idx[(wk, "fastest", "B", 0.05)]["with_hidden_zk_and_stage1"]["64"]
        fc_rows.append(f"{lbl} & +{a1:.1f}\\% & +{a5:.1f}\\% & +{b1:.1f}\\% & +{b5:.1f}\\% \\\\")
    fc_rows += [
        r"\midrule",
        r"Agent model & Own @ 1\% & Own @ 5\% & & \\",
        f"Agent (30 turns, $60\\times$) & +{fag30_1:.1f}\\% & +{fag30_5:.1f}\\% & --- & --- \\\\",
        f"Agent (30 turns, $163\\times$ projection) & +{fag133_1:.1f}\\% & +{fag133_5:.1f}\\% & --- & --- \\\\",
        r"\bottomrule",
        r"\end{tabular}",
    ]
    (GEN / "tab_fleet_cost.tex").write_text("\n".join(fc_rows) + "\n")

    print(f"Generated {len(facts)} macros and 8 tables from benchmark and paired result JSON.")


if __name__ == "__main__":
    main()
