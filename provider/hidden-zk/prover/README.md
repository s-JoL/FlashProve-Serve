# hidden-prover

Turns a guest ELF and an input file (`.hzin`) into a 964-byte SP1 6.10.0 PLONK proof. Core, compress, shrink and wrap run
on the GPU, PLONK on the CPU with gnark's statistical zero-knowledge option, which SP1's own prover leaves off.

Build on x86-64 Linux, without root or a GPU. The pinned toolchain goes into the work dir:

    scripts/build.sh ~/work                       # leaves ~/work/dist/{bin,lib}, needs glibc 2.28 or newer to run

On the node, `dist/`, `plonk/v6.1.0/` (SP1's circuit files), `run_node.py`, `check_zk_option.py` and `patches/` lie side by side.
The runner needs Python 3.11 with `nvidia-ml-py`:

    python run_node.py --elf hidden-guest --key 0x... --label first name=/dev/shm/case/input.hzin
    python run_node.py --fixture ...              # synthetic inputs from any path
    python check_zk_option.py run/first/name 0x... sp1-gpu-server zk_option.json

For chats (version 2) `../nested/prove_chat.sh` calls the same runner with the other guest and its pins.

Each case gets `plonk.bin`, `public_values.bin` and `receipt.json` under `run/<label>/<name>/`. Both scripts wait for the node's
GPU lock. The defaults of `--threads` and `--cpus` fit that node: 22 cores of quota, on the GPU's NUMA node.

`benchmarks/hidden_zk_gpu_bench.json` comes from `sweep.sh`, which runs there with the inputs of `../exec/grid.py`, and `collect_bench.py`, which checks each
proof again on another machine, natively and as WebAssembly, before it writes a number.

Run it only on a machine you control. The prover reads the secret block, and each proof before PLONK can leak it.
