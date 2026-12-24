#!/bin/bash
# The GPU sweep behind benchmarks/hidden_zk_gpu_bench.json. On the node, in the folder of run_node.py, with the inputs of exec/grid.py in cases/grid:
#     setsid nohup bash sweep.sh > run/sweep.nohup 2>&1 < /dev/null &
# Each batch is one fresh prover: a warm-up proof, whose times are kept apart, then its cases in ascending size,
# so that a case's peak VRAM is not that of a larger case before it.
cd "$(dirname "$0")" || exit 1
export PATH=${PROVER_BIN:-/usr/local/bin}:/usr/bin:/bin PYTHONPATH=$PWD/py
KEY=0x00ce1239203239a4d63614bdd43711f66b118ce254d5a1da37147c725e4d650e
G=cases/grid
batch() { # label case... ; case.r2 is the case once more
  label=$1; shift; args=("warmup=$G/think48_T0.hzin")
  for c in "$@"; do args+=("$c=$G/${c%.r*}.hzin"); done
  python3 -B run_node.py --elf elf/hidden-guest --key $KEY --label "$label" --fixture "${args[@]}" > "run/$label.out" 2>&1
  echo "$label exit $? $(date -u +%FT%TZ)" >> run/sweep.log
}
batch sweep_T179 think48_T179 think512_T179 think2048_T179 think7000_T179 think16384_T179
batch sweep_T0 think48_T0 think512_T0 think2048_T0 think7000_T0 think16384_T0
batch sweep_system_joint system256 system2048 joint1024_2048_T0 system8192 joint1024_2048_T179 joint1024_2048_T256
batch sweep_T256 think48_T256 think512_T256 think2048_T256 think7000_T256 think16384_T256
batch sweep_many many8x1000_T179 many32x1000_T179 many100x1000_T179
batch sweep_fleet fleet_1K fleet_agent fleet_8K fleet_32K
batch sweep_repeat think2048_T179.r2 think2048_T179.r3 think16384_T179.r2 think16384_T179.r3
echo done >> run/sweep.log
