"""GPU time of the noise kernel alone (CUDA events), and the CPU time to launch it. Run under gpu.lock."""

import hashlib
import json
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import torch
import triton

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from fl2_noise import kernel, reference

VOCABULARY, REPEATS = 128256, 200
table = torch.from_numpy(reference.table().astype(np.int16)).cuda()
rows_of = {}
for rows in 1, 16, 64, 256:
    logits = torch.randn(rows, VOCABULARY, device="cuda")
    slots = torch.randperm(rows, device="cuda").int()
    positions = torch.randint(0, 8192, (rows,), device="cuda")
    seeds = torch.randint(-(2**63), 2**63 - 1, (rows, 4), device="cuda")
    for temperature in 0, 179:
        temperatures = torch.full((rows,), temperature, dtype=torch.int32, device="cuda")
        gpu, cpu = [], []
        for i in range(REPEATS + 20):
            before, after = torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)
            before.record()
            start = time.perf_counter()
            kernel.score_(logits, slots, positions, seeds, temperatures, table)
            launch = time.perf_counter() - start
            after.record()
            torch.cuda.synchronize()
            if i >= 20:
                gpu.append(before.elapsed_time(after) * 1000)
                cpu.append(launch * 1e6)
            logits.div_(4096)
        rows_of[f"rows={rows},T={temperature}/256"] = {
            "gpu_us_median": round(statistics.median(gpu), 1),
            "gpu_us_p95": round(sorted(gpu)[int(0.95 * REPEATS)], 1),
            "launch_cpu_us_median": round(statistics.median(cpu), 1),
        }
driver = subprocess.run(["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"], capture_output=True, text=True).stdout.strip()
receipt = {
    "kind": "measured", "what": __doc__, "host": platform.node(), "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "command": " ".join(sys.argv), "gpu": torch.cuda.get_device_name(), "driver": driver, "torch": torch.__version__, "triton": triton.__version__,
    "sources_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((HERE / "fl2_noise").glob("*.*"))},
    "groups": kernel.GROUPS, "vocabulary": VOCABULARY, "hashes_per_row": -(-VOCABULARY // 16), "repeats": REPEATS, "rows": rows_of,
}  # fmt: skip
print(json.dumps(receipt, indent=1))
