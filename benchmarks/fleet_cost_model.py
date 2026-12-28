"""Fleet cost of post-selection audits: the GPU time that proving 1% or 5% of the tokens adds to serving all of them.

    python3 -B benchmarks/fleet_cost_model.py            prints the tables
    python3 -B benchmarks/fleet_cost_model.py --write    also saves benchmarks/fleet_cost.json

Each input carries one tag:
    published   FlashProve 2 v0.20.0 on eight H100s with Llama 4 Maverick (guide/performance.md); not run by us
    measured    our receipts in benchmarks/, on one RTX PRO 6000 Blackwell and its host
    assumed     nobody measured it; swept in the output
Every output is derived. None is a measurement of a fleet.

overhead = q * prove / serve  +  q * hidden_zk / serve  +  stage1
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RATES = (0.01, 0.05, 1.0)

# published: tokens a second per H100 on full slots, by length key.
KEYS = (1024, 2048, 4096, 8192, 16384, 32768, 65536, 131072)
PROVER = {
    "fastest": (3690, 3190, 2500, 1630, 1030, 915, 675, 430),
    "hidden": (2820, None, 1890, 1300, 761, 687, 515, 321),
    "bf16": (840, 751, 544, 374, 534, 518, 439, 331),
}
PREFILL = {
    "A": (10340, 10224, 10055, 9980, 9605, 9252, 8611, 7642),
    "B": (19140, 18690, 18190, 16990, 15090, 14160, 12900, 10440),
}
# published: proof time over the time in which stock vLLM serves the same turns, decoding included, in fastest.
AGENT = {"counted, 30 turns from 22K": 60.0, "measured by FL2, 133 turns up to 123K": 163.0}
CHAT = {"default limit": 9.0, "tight limit": 3.5}

# Full slots for the plain lengths, so that the published rates hold as they are. (positions, system, thinking) a turn.
# The agent: 30 turns from 22K on, 1,000 tokens more a turn.
WORKLOADS = {
    "1K": [(1024, 256, 512)],
    "8K": [(8192, 256, 7000)],
    "32K": [(32768, 2048, 7000)],
    "agent": [(22000 + 1000 * turn, 2048, 512) for turn in range(30)],
}


def key(positions):
    """The index of the length key that a request books. It pays for the key's whole length."""
    return next(i for i, size in enumerate(KEYS) if positions <= size)


def prove_seconds(spec, positions):
    i = key(positions)
    if PROVER[spec][i] is None:
        raise ValueError(f"FL2 published no rate for {spec} at {KEYS[i]}")
    return KEYS[i] / PROVER[spec][i]


def serve_seconds(workload, baseline):
    """H100-seconds that serve one request, or all turns of one session.

    A and B price every token as vLLM prefill, as FL2's overheads do. Decoding costs more, so these overstate the overhead.
    An agent's turns hit vLLM's prefix cache. Their serving time is FL2's published factor under fastest's proving time."""
    turns = WORKLOADS[workload]
    if baseline in PREFILL:
        return sum(positions / PREFILL[baseline][key(positions)] for positions, _, _ in turns)
    return sum(prove_seconds("fastest", positions) for positions, _, _ in turns) / AGENT[baseline]


def baselines(workload):
    return tuple(AGENT) if workload == "agent" else tuple(PREFILL)


def line(pairs):
    """Least squares y = a + b x, with neither below zero."""
    n = len(pairs)
    x0, y0 = sum(x for x, _ in pairs) / n, sum(y for _, y in pairs) / n
    spread = sum((x - x0) ** 2 for x, _ in pairs)
    b = max(0.0, sum((x - x0) * (y - y0) for x, y in pairs) / spread) if spread else 0.0
    a = y0 - b * x0
    if a < 0:
        a, b = 0.0, sum(x * y for x, y in pairs) / sum(x * x for x, _ in pairs)
    return a, b


class HiddenZK:
    """GPU-seconds of our zero-knowledge layer for each audited request, from two receipts.

    hidden_zk_execute.json has the guest's instructions for eight requests of each workload (for the agent, of a turn in mid-session).
    hidden_zk_gpu_bench.json has proofs with their GPU phases timed. A proof costs a + b * instructions; its requests share a."""

    def __init__(self, execute, bench):
        rows = {row["name"]: row for row in execute["measured"]}
        self.instructions = {name: rows[f"fleet_{name}"]["instructions"] / rows[f"fleet_{name}"]["requests"] for name in WORKLOADS}
        points = [(row["instructions"], row["seconds"]["gpu"]) for row in bench["runs"]]
        self.fixed, self.per_instruction = line(points)
        self.points = len(points)

    def seconds(self, workload, requests, speed=1.0):
        """For one request, or all turns of one session, in a proof of `requests` requests.

        speed: how many RTX PRO 6000 seconds one H100 second is worth here. Assumed; nobody measured this prover on an H100."""
        return len(WORKLOADS[workload]) * (self.fixed / requests + self.per_instruction * self.instructions[workload]) / speed


def overhead(workload, baseline, spec, rate, hidden_zk=0.0, stage1=0.0):
    """Extra GPU time over serving time: the audited share of the tokens is proved, and all of them pass through stage 1."""
    prove = sum(prove_seconds(spec, positions) for positions, _, _ in WORKLOADS[workload])
    return (rate * prove + rate * hidden_zk) / serve_seconds(workload, baseline) + stage1


def stage_one(live):
    """GPU time that the gateway adds to serving: what makes up for its share of lost throughput. Noise can't make it negative."""
    return max(0.0, 1 / live["retention"]["throughput"] - 1)


def specs(workload):
    """The specs with a published rate at every length key that the workload books."""
    return [spec for spec, row in PROVER.items() if all(row[key(positions)] for positions, _, _ in WORKLOADS[workload])]


def agent_sensitivity(zk, stage1, rate, saved, fill, turns_per_proof):
    """Scenario only. Scale FL2 work saved by sharing and charge unused slot capacity.

    The effective HiddenZK batch is separate from FL2 occupancy. Never infer
    either parameter from the unrelated 32-turn Blackwell timing sample.
    """
    if not (0 <= saved < 1 and 0 < fill <= 1 and 0 <= rate <= 1 and turns_per_proof > 0):
        raise ValueError("invalid sharing, occupancy, audit rate or proof batch")
    baseline = "counted, 30 turns from 22K"
    flat = overhead("agent", baseline, "fastest", rate)
    hidden = rate * zk.seconds("agent", turns_per_proof) / serve_seconds("agent", baseline)
    return stage1 + flat * (1 - saved) / fill + hidden


def build(execute, bench, live, requests=(16, 64, 256), speeds=(0.5, 1.0, 2.0)):
    zk, stage1, rows = HiddenZK(execute, bench), stage_one(live), []
    for workload in WORKLOADS:
        for spec in specs(workload):
            for baseline in baselines(workload):
                for rate in RATES:
                    parts = {str(m): zk.seconds(workload, m) for m in requests}
                    rows.append({
                        "workload": workload, "spec": spec, "baseline": baseline, "audit_rate": rate, "tag": "derived",
                        "fl2_only": overhead(workload, baseline, spec, rate),
                        "with_hidden_zk_and_stage1": {m: overhead(workload, baseline, spec, rate, s, stage1) for m, s in parts.items()},
                        "sweep_of_assumed_speed": {
                            str(speed): overhead(workload, baseline, spec, rate, zk.seconds(workload, 64, speed), stage1) for speed in speeds},
                    })
    return {
        "about": "Extra GPU time over serving time. 0.05 means 5% more GPUs. Derived; no fleet was measured.",
        "inputs": {
            "published": {"source": "FlashProve 2 v0.20.0 (c0b9013), guide/performance.md; eight H100s, Llama 4 Maverick", "keys": KEYS,
                          "prover_tokens_per_h100_second": PROVER, "vllm_prefill_tokens_per_h100_second": PREFILL,
                          "agent_proof_over_serving_time": AGENT, "chat_1200_tokens_proof_over_serving_time": CHAT},
            "measured": {"hidden_zk_gpu_seconds": {"fixed_per_proof": zk.fixed, "per_million_instructions": 1e6 * zk.per_instruction,
                                                   "proofs_fitted": zk.points, "from": "hidden_zk_gpu_bench.json"},
                         "instructions_per_request": zk.instructions, "from": "hidden_zk_execute.json",
                         "stage1_extra_gpu_time": stage1, "stage1_from": "gateway_live_bench.json"},
            "assumed": {"rtx_pro_6000_seconds_per_h100_second": 1.0, "swept": speeds, "requests_in_a_hidden_zk_proof": requests,
                        "audited_requests_fill_fl2_batches": True, "cpu_phases_of_the_wrap": "run beside the next proof and are not counted as GPU time"},
        },
        "workloads": {name: {"turns": len(turns), "positions_system_thinking": [turns[0], turns[-1]]} for name, turns in WORKLOADS.items()},
        "agent_sensitivity": [
            {"tag": "assumed scenario", "audit_rate": rate, "fl2_work_saved": saved,
             "fl2_slot_occupancy": fill, "turns_per_hidden_proof": turns,
             "extra_gpu_fraction": agent_sensitivity(zk, stage1, rate, saved, fill, turns)}
            for rate in (0.01, 0.05) for saved in (0.0, 0.5) for fill in (1.0, 0.5, 0.25)
            for turns in (30, 64)
        ],
        "rows": rows,
    }


def table(result):
    out = [f"{'workload':9}{'spec':9}{'over':42}{'audited':>8}{'FL2 alone':>11}{'+ HiddenZK, stage 1':>21}"]
    for row in result["rows"]:
        over = f"vLLM prefill, layout {row['baseline']}" if row["baseline"] in PREFILL else row["baseline"]
        out.append(f"{row['workload']:9}{row['spec']:9}{over:42}{row['audit_rate']:>8.0%}{row['fl2_only']:>11.1%}{row['with_hidden_zk_and_stage1']['64']:>21.1%}")
    return "\n".join(out + ["all figures derived; HiddenZK with 64 requests a proof"])


def main():
    read = lambda name: json.loads((HERE / name).read_text())
    result = build(read("hidden_zk_execute.json"), read("hidden_zk_gpu_bench.json"), read("gateway_live_bench.json"))
    if "--write" in sys.argv[1:]:
        (HERE / "fleet_cost.json").write_text(json.dumps(result, indent=1) + "\n")
    print(table(result))


if __name__ == "__main__":
    main()
