"""python3 -B -m unittest benchmarks/test_fleet_cost_model.py"""

import json
import math
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fleet_cost_model as model

# FL2's own table of overheads A and B (guide/performance.md), as printed there.
PUBLISHED = {
    ("fastest", 1024): (2.8, 5.2), ("fastest", 8192): (6.1, 10.4), ("fastest", 32768): (10.1, 15.5),
    ("hidden", 8192): (7.7, 13.1), ("hidden", 32768): (13.5, 21), ("bf16", 1024): (12.3, 23), ("bf16", 8192): (27, 45), ("bf16", 32768): (17.9, 27),
}

EXECUTE = {"measured": [{"name": f"fleet_{w}", "requests": 8, "instructions": 8_000_000} for w in model.WORKLOADS]}
BENCH = {"runs": [{"instructions": x, "seconds": {"gpu": 10 + x * 1e-7}} for x in (1e6, 1e7, 1e8)]}
LIVE = {"retention": {"throughput": 0.98}}


class Model(unittest.TestCase):
    def test_all_tokens_audited_gives_the_published_overheads(self):
        for (spec, size), pair in PUBLISHED.items():
            workload = {1024: "1K", 8192: "8K", 32768: "32K"}[size]
            for baseline, printed in zip("AB", pair):
                got = model.overhead(workload, baseline, spec, 1.0)
                self.assertLessEqual(abs(got / printed - 1), 0.03, (spec, size, baseline, got))

    def test_agent_gives_the_published_factors(self):
        for baseline, factor in model.AGENT.items():
            self.assertAlmostEqual(model.overhead("agent", baseline, "fastest", 1.0), factor)

    def test_overhead_is_linear_in_the_audited_share(self):
        one, five = (model.overhead("8K", "A", "bf16", rate, hidden_zk=2.0) for rate in (0.01, 0.05))
        self.assertAlmostEqual(5 * one, five)

    def test_a_request_pays_for_its_whole_key(self):
        self.assertEqual(model.prove_seconds("fastest", 5000), model.prove_seconds("fastest", 8192))
        self.assertGreater(model.prove_seconds("fastest", 8193), model.prove_seconds("fastest", 8192))
        with self.assertRaises(ValueError):
            model.prove_seconds("hidden", 2000)

    def test_hidden_zk_fit_and_amortization(self):
        zk = model.HiddenZK(EXECUTE, BENCH)
        self.assertAlmostEqual(zk.fixed, 10)
        self.assertAlmostEqual(zk.per_instruction, 1e-7)
        self.assertAlmostEqual(zk.seconds("1K", 1), 10 + 0.1)
        self.assertAlmostEqual(zk.seconds("1K", 100), 0.1 + 0.1)
        self.assertAlmostEqual(zk.seconds("agent", 100), 30 * zk.seconds("1K", 100))
        self.assertAlmostEqual(zk.seconds("1K", 100, speed=2), zk.seconds("1K", 100) / 2)

    def test_agent_isolation_and_sharing(self):
        zk = model.HiddenZK(EXECUTE, BENCH)
        def scenario(saved, fill, turns=64):
            return model.agent_sensitivity(zk, 0.01, 0.05, saved, fill, turns)
        flat = model.overhead("agent", "counted, 30 turns from 22K", "fastest", 0.05, zk.seconds("agent", 64), 0.01)
        self.assertAlmostEqual(scenario(0, 1), flat)
        self.assertAlmostEqual(scenario(0.5, 0.5), flat)
        self.assertAlmostEqual(scenario(0.5, 0.25) - flat, 3.0)
        self.assertGreater(scenario(0.5, 0.5, 30), flat)
        for bad in [(0, 0), (-1, 1), (0, 1.1), (0, 1, 0)]:
            with self.assertRaises(ValueError):
                scenario(*bad)

    def test_line_never_goes_below_zero(self):
        self.assertEqual(model.line([(1, 1), (2, 3), (3, 5)])[0], 0)
        self.assertEqual(model.line([(1, 3), (2, 2), (3, 1)])[1], 0)

    def test_stage_one(self):
        self.assertTrue(math.isclose(model.stage_one(LIVE), 1 / 0.98 - 1))
        self.assertEqual(model.stage_one({"retention": {"throughput": 1.01}}), 0)

    def test_saved_result_is_that_of_the_receipts(self):
        folder = Path(model.__file__).parent
        names = "fleet_cost.json", "hidden_zk_execute.json", "hidden_zk_gpu_bench.json", "gateway_live_bench.json"
        if not all((folder / name).exists() for name in names):
            self.skipTest("a receipt is missing")
        saved, *receipts = (json.loads((folder / name).read_text()) for name in names)
        self.assertEqual(saved, json.loads(json.dumps(model.build(*receipts))))


if __name__ == "__main__":
    unittest.main()
