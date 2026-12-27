"""Quantize local BF16 Llama checkpoint to real 4-bit W4A16 compressed-tensors (int4 symmetric, group_size=128) on GPU."""

import json
import shutil
import sys
import time
from pathlib import Path

import torch
from compressed_tensors.compressors.pack_quantized.helpers import pack_to_int32
from safetensors import safe_open
from safetensors.torch import save_file


def quantize_linear_w4a16(weight: torch.Tensor, group_size: int = 128):
    """Symmetric group-wise 4-bit RTN quantization packed into int32 for compressed-tensors pack-quantized."""
    w = weight.to(device="cuda", dtype=torch.float32)
    out_f, in_f = w.shape
    assert in_f % group_size == 0, f"in_features {in_f} not divisible by {group_size}"
    wg = w.view(out_f, in_f // group_size, group_size)
    max_abs = wg.abs().amax(dim=-1, keepdim=True).clamp(min=1e-8)
    scale = (max_abs / 7.0).to(torch.bfloat16)
    q = torch.round(wg / scale.float()).clamp(-8, 7).to(torch.int8).view(out_f, in_f)
    packed = pack_to_int32(q, num_bits=4)
    return (
        packed.cpu().contiguous(),
        scale.squeeze(-1).cpu().contiguous(),
        torch.tensor([out_f, in_f], dtype=torch.int64),
    )


def main():
    src = Path(sys.argv[1])
    dst = Path(sys.argv[2])
    dst.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    for name in ("tokenizer.json", "tokenizer_config.json", "generation_config.json", "special_tokens_map.json"):
        if (src / name).exists():
            shutil.copy2(src / name, dst / name)

    cfg = json.loads((src / "config.json").read_text())
    cfg["quantization_config"] = {
        "config_groups": {
            "group_0": {
                "input_activations": None,
                "output_activations": None,
                "targets": ["Linear"],
                "weights": {
                    "actorder": None,
                    "block_structure": None,
                    "dynamic": False,
                    "group_size": 128,
                    "num_bits": 4,
                    "observer": "minmax",
                    "observer_kwargs": {},
                    "strategy": "group",
                    "symmetric": True,
                    "type": "int",
                },
            }
        },
        "format": "pack-quantized",
        "ignore": ["lm_head"],
        "kv_cache_scheme": None,
        "quant_method": "compressed-tensors",
        "quantization_status": "compressed",
        "sparsity_config": {},
    }
    (dst / "config.json").write_text(json.dumps(cfg, indent=2) + "\n")

    shards = sorted(src.glob("*.safetensors"))
    out_tensors = {}
    q_count = 0
    for shard in shards:
        with safe_open(str(shard), framework="pt", device="cpu") as f:
            for key in f.keys():
                t = f.get_tensor(key)
                is_linear = (
                    key.endswith(".weight")
                    and ".layers." in key
                    and any(p in key for p in (".q_proj.", ".k_proj.", ".v_proj.", ".o_proj.", ".gate_proj.", ".up_proj.", ".down_proj."))
                )
                if is_linear:
                    prefix = key[: -len(".weight")]
                    packed, scale, shape = quantize_linear_w4a16(t, group_size=128)
                    out_tensors[f"{prefix}.weight_packed"] = packed
                    out_tensors[f"{prefix}.weight_scale"] = scale
                    out_tensors[f"{prefix}.weight_shape"] = shape
                    q_count += 1
                else:
                    out_tensors[key] = t

    save_file(out_tensors, str(dst / "model.safetensors"))
    sz_gb = (dst / "model.safetensors").stat().st_size / 1e9
    print(f"Quantized {q_count} Linear layers -> {dst / 'model.safetensors'} ({sz_gb:.2f} GB) in {time.time()-t0:.1f}s", flush=True)


if __name__ == "__main__":
    main()
