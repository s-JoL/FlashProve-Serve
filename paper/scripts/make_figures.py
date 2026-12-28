"""Generate all 4 publication figures and optionally a paired task card using benchmark JSON, paired rows and the H800 audit records.

Usage:
    python3 paper/scripts/make_figures.py [--copy-hero PATH]
"""

import argparse
import json
import shutil
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
BENCH = ROOT / "benchmarks"
FIGS = ROOT / "paper" / "figures"
FIGS.mkdir(parents=True, exist_ok=True)

plt.rcParams.update({
    "pdf.fonttype": 42,
    "font.family": "sans-serif",
    "font.sans-serif": ["DejaVu Sans", "Helvetica Neue", "Arial"],
    "axes.edgecolor": "#CBD5E1",
    "axes.linewidth": 0.9,
    "axes.facecolor": "#FFFFFF",
    "figure.facecolor": "#FFFFFF",
    "text.color": "#0F172A",
    "axes.labelcolor": "#334155",
    "xtick.color": "#334155",
    "ytick.color": "#334155",
    "grid.color": "#E2E8F0",
    "grid.linewidth": 0.7,
})

GREEN = "#15803D"
GREEN_BG = "#DCFCE7"
RED = "#DC2626"
AMBER = "#D97706"
BLUE = "#1D4ED8"
BLUE_BG = "#DBEAFE"
SLATE = "#0F172A"
MUTED = "#64748B"


def save(fig, name: str, dpi: int = 240):
    fig.savefig(FIGS / f"{name}.pdf", bbox_inches="tight", pad_inches=0.12, metadata={"CreationDate": None})
    fig.savefig(FIGS / f"{name}.png", dpi=dpi, bbox_inches="tight", pad_inches=0.12)
    plt.close(fig)
    print(f"Saved {name}.pdf / .png")


def make_fig1_arch_split():
    """Figure 1: End-to-End Architecture & LinearSplit Protocol (hardware-agnostic)."""
    fig, ax = plt.subplots(figsize=(10.5, 4.8))
    ax.set_xlim(0, 10.5)
    ax.set_ylim(0, 4.8)
    ax.axis("off")

    def box(x, y, w, h, title, body, fc="#FFFFFF", ec="#94A3B8", tc=SLATE, lw=1.2):
        r = patches.FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.06,rounding_size=0.10",
                                   facecolor=fc, edgecolor=ec, linewidth=lw)
        ax.add_patch(r)
        ax.text(x + w / 2, y + h - 0.25, title, ha="center", va="top", fontsize=9.2, fontweight="bold", color=tc)
        ax.text(x + w / 2, y + h - 0.52, body, ha="center", va="top", fontsize=7.8, color="#334155", linespacing=1.35)

    def arrow(x1, y1, x2, y2, label="", color="#475569", dy=0.12):
        ax.annotate("", xy=(x2, y2), xytext=(x1, y1),
                    arrowprops=dict(arrowstyle="-|>,head_length=0.55,head_width=0.32", color=color, lw=1.3))
        if label:
            ax.text((x1 + x2) / 2, (y1 + y2) / 2 + dy, label, ha="center", va="bottom", fontsize=7.5, color=color)

    ax.text(0.15, 4.62, "1    Delivery    /    Sign the reply as it streams",
            fontsize=8.8, fontweight="bold", color=BLUE)
    box(0.15, 3.15, 2.20, 1.25, "Customer Client",
        "Pins profile and keys\nStreams reply normally\nSaves the signed receipt",
        fc=BLUE_BG, ec=BLUE)
    box(3.83, 3.15, 2.65, 1.25, "FlashProve-Serve Gateway",
        "Commit-reveal seed handshake\nLossless bytes-v1 SSE framing\nEd25519 receipt + 6-field bill",
        fc="#F8FAFC", ec="#475569")
    box(7.45, 3.15, 2.90, 1.25, "vLLM + Noise Plugin",
        "Fused Triton BLAKE2b kernel\nFlashProve 2 sampling noise\nPrivate prompt and reasoning",
        fc="#F8FAFC", ec="#475569")

    arrow(2.40, 3.92, 3.77, 3.92, "Prompt + nonce")
    arrow(3.77, 3.45, 2.40, 3.45, "SSE + receipt", dy=-0.27)
    arrow(6.55, 3.78, 7.40, 3.78, "Token IDs")

    ax.plot([0.15, 10.35], [2.76, 2.76], linestyle="--", color="#CBD5E1", lw=1.0)
    ax.text(5.25, 2.86, "Post-delivery challenge (retained request ID or full chat)",
            fontsize=7.6, color=MUTED, ha="center")

    ax.text(0.15, 2.48, "2    Audit    /    The client scans the vocabulary. The provider proves the private terms.",
            fontsize=8.8, fontweight="bold", color=GREEN)

    box(0.15, 0.30, 3.10, 1.95, "Client Verifier (Native / WASM)",
        "1. Checks batch proof and layout\n2. Computes the public terms,\n   including the vocabulary scan\n3. Checks private proof and boundaries\n4. Checks counts except cache usage",
        fc=GREEN_BG, ec=GREEN)

    box(3.85, 0.30, 2.95, 1.95, "LinearSplit Decomposition",
        "$a_{\\mathrm{val}} = s_{\\mathrm{pub}} + m + \\sum_{t \\in \\mathcal{H}} h(t)$\n\nThe client computes the scan\nfrom the public seed, position\nand vocabulary weights.",
        fc="#FEF3C7", ec=AMBER, tc="#92400E")

    box(7.40, 0.30, 2.95, 1.95, "Offline Audit Pool",
        "FlashProve 2 batch prover\n+ SP1 HiddenZK guest (check.rs)\n  (234–2,493 instructions/token)\n  gnark statistical ZK enabled\n→ 964 B PLONK (1–100 requests)",
        fc="#F8FAFC", ec="#475569")

    arrow(7.35, 1.28, 6.85, 1.28, "")
    arrow(3.80, 1.28, 3.30, 1.28, "")
    save(fig, "fig_arch_split")


def make_fig2_antinerf_5arm(h800: dict):
    """Figure 2: Uniform metrics across all 5 deployments + all 50 verified bundles (no overlap, no GPU branding)."""
    arms_meta = [
        ("honest_8b", "Original\nBF16", GREEN),
        ("quant_w4a16", "4-bit\nW4A16", RED),
        ("swap_r1_1.5b", "Swap\n(→1.5B)", RED),
        ("sys_tamper", "Changed\nprompt", AMBER),
        ("think_cut", "Reasoning\ncap: 128", RED),
    ]
    arms = h800["arms"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.2, 4.7), gridspec_kw={"width_ratios": [1.1, 1.25]})
    fig.subplots_adjust(wspace=0.28)

    # Panel (a): STRICTLY UNIFORM metrics for every arm!
    # 1) Unit Tests Passed, 2) Score deviates from (a=1, K=0), 3) FlashProve 2 single-reply over-limit (a=6)
    x = np.arange(len(arms_meta))
    w = 0.25
    ut_pass = [arms[k]["audited"]["unit_test_passed"] for k, _, _ in arms_meta]
    score_dev = [sum(1 for r in arms[k]["audited"]["rows"] if r["grade_a"] > 1 or r["K"] > 0) for k, _, _ in arms_meta]
    over_lim = [sum(1 for r in arms[k]["audited"]["rows"] if r["grade_a"] == 6) for k, _, _ in arms_meta]

    b1 = ax1.bar(x - w, ut_pass, width=w, color="#CBD5E1", edgecolor="#64748B", lw=0.8, label="Unit tests passed")
    b2 = ax1.bar(x, score_dev, width=w, color=AMBER, alpha=0.88, edgecolor=SLATE, lw=0.8, label="Score ≠ (a=1, K=0)")
    b3 = ax1.bar(x + w, over_lim, width=w, color=RED, alpha=0.90, edgecolor=SLATE, lw=0.8, label="Over limit (a=6)")

    for bars, col in [(b1, "#475569"), (b2, "#92400E"), (b3, RED)]:
        for bar in bars:
            h = int(bar.get_height())
            if h > 0:
                ax1.text(bar.get_x() + bar.get_width() / 2, h + 0.25, str(h),
                         ha="center", va="bottom", fontsize=7.6, color=col, fontweight="bold")

    ax1.set_xticks(x)
    ax1.set_xticklabels([lbl for _, lbl, _ in arms_meta], fontsize=8.3)
    ax1.set_ylim(0, 12.6)
    ax1.set_yticks([0, 2, 4, 6, 8, 10])
    ax1.set_ylabel("Audited Replies (out of 10)", fontsize=9)
    ax1.set_title("(a) Ten coding tasks per configuration", fontsize=9.6, fontweight="bold", pad=22)
    ax1.grid(axis="y", linestyle="--", alpha=0.6)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)
    ax1.legend(loc="upper center", bbox_to_anchor=(0.5, 1.07), ncol=3,
               frameon=False, fontsize=7.3, columnspacing=0.9, handletextpad=0.4)
    ax1.text(0.0, -0.22, "Changed-prompt replies are scored under the original pinned prompt.",
             transform=ax1.transAxes, fontsize=7.0, color=MUTED)

    # Panel (b): All 50 Audited Proofs — FlashProve 2 grade bucket a & 3-level K-bucket (legend cleanly ABOVE plot!)
    rng = np.random.default_rng(7)
    ax2.axhspan(0.65, 1.35, color=GREEN_BG, alpha=0.55, zorder=0)
    ax2.axhline(1.35, color=GREEN, linestyle="--", lw=1.0, zorder=1)
    ax2.text(0.0, 1.46, "Original BF16\n(a=1, K=0)", ha="center", va="bottom", fontsize=7.4, color=GREEN, fontweight="bold")

    marker_map = {"zero": ("o", 42), "mid": ("^", 68), "saturated": ("D", 76)}
    for idx, (arm_key, _, col) in enumerate(arms_meta):
        rows = arms[arm_key]["audited"]["rows"]
        jitter = rng.uniform(-0.18, 0.18, size=len(rows))
        for j, r in enumerate(rows):
            mk, sz = marker_map[r["K_bucket"]]
            ec = "#FFFFFF" if r["K_bucket"] == "zero" else SLATE
            ax2.scatter(idx + jitter[j], r["grade_a"] + rng.uniform(-0.07, 0.07),
                        s=sz, color=col, alpha=0.88, edgecolors=ec, linewidths=0.85, marker=mk,
                        zorder=3 + (r["K_bucket"] != "zero"))

    ax2.scatter([], [], s=42, color=MUTED, edgecolors="#FFFFFF", marker="o", label="K=0")
    ax2.scatter([], [], s=68, color=RED, edgecolors=SLATE, marker="^", label="K=mid (≤1+⌊R/1024⌋)")
    ax2.scatter([], [], s=76, color=RED, edgecolors=SLATE, marker="D", label="K=R (saturated)")

    ax2.set_xticks(x)
    ax2.set_xticklabels([lbl for _, lbl, _ in arms_meta], fontsize=8.3)
    ax2.set_yticks([1, 2, 3, 4, 5, 6])
    ax2.set_yticklabels(["a=1", "a=2", "a=3", "a=4", "a=5", "a=6\n(Unb.)"], fontsize=8.2)
    ax2.set_ylim(0.55, 6.55)
    ax2.set_xlim(-0.55, 4.55)
    ax2.set_ylabel("Reply grade (a) and token bound (K)", fontsize=9)
    ax2.set_title("(b) All 50 Audited Replies (Verified Offline)", fontsize=9.6, fontweight="bold", pad=22)
    ax2.grid(axis="y", linestyle="--", alpha=0.6)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)
    ax2.legend(loc="upper center", bbox_to_anchor=(0.5, 1.07), ncol=3,
               frameon=False, fontsize=7.3, columnspacing=0.9, handletextpad=0.35)

    save(fig, "fig_antinerf_5arm")


def make_fig3_perf_econ(gw: dict, gpu: dict, fleet: dict):
    """Figure 3: Gateway throughput, HiddenZK batching, and derived fleet overhead (no GPU names on axes)."""
    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(12.4, 3.7))
    fig.subplots_adjust(wspace=0.33)

    keys = ["c1", "c8", "c32", "c64"]
    concs = [1, 8, 32, 64]
    native_tps = [gw["loads"][k]["native"]["output_tps"]["median"] for k in keys]
    gw_tps = [gw["loads"][k]["gateway"]["output_tps"]["median"] for k in keys]
    x1 = np.arange(len(concs))
    ax1.plot(x1, native_tps, "o-", color=SLATE, lw=2.0, markersize=5.5, label="Direct vLLM")
    ax1.plot(x1, gw_tps, "s--", color=BLUE, lw=2.0, markersize=5.5, label="With Gateway")
    ax1.set_xticks(x1)
    ax1.set_xticklabels([str(c) for c in concs], fontsize=8.5)
    ax1.set_xlabel("Concurrent Requests", fontsize=8.6)
    ax1.set_ylabel("Generated tokens/s", fontsize=8.8)
    ax1.set_title("(a) Online Gateway: 99.5% Retained", fontsize=9.2, fontweight="bold", pad=8)
    ax1.grid(True, linestyle="--", alpha=0.5)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)
    ax1.legend(loc="upper left", fontsize=7.6, frameon=True, facecolor="#FFFFFF")

    many = sorted([r for r in gpu["runs"] if r["batch"] == "sweep_many"], key=lambda r: r["requests"])
    bs = [r["requests"] for r in many]
    per_req_tot = [r["seconds"]["proving"] / r["requests"] for r in many]
    per_req_gpu = [r["seconds"]["gpu"] / r["requests"] for r in many]
    ax2.plot(bs, per_req_tot, "o-", color=RED, lw=2.0, markersize=6, label="Total (GPU + CPU PLONK)")
    ax2.plot(bs, per_req_gpu, "s-", color=GREEN, lw=2.0, markersize=6, label="GPU Core/Wrap Only")
    ax2.set_xscale("log")
    ax2.set_yscale("log")
    ax2.set_xticks(bs)
    ax2.get_xaxis().set_major_formatter(matplotlib.ticker.ScalarFormatter())
    ax2.set_xlabel("Requests Shared in One 964B Proof", fontsize=8.5)
    ax2.set_ylabel("Amortized Time / Req (s)", fontsize=8.8)
    ax2.set_title("(b) HiddenZK for 1,000 private tokens", fontsize=9.2, fontweight="bold", pad=8)
    ax2.annotate(f"{per_req_tot[-1]:.2f} s/req\n({per_req_gpu[-1]:.2f} s GPU)",
                 xy=(bs[-1], per_req_tot[-1]), xytext=(16, 12),
                 arrowprops=dict(arrowstyle="->", color=RED, lw=1.1), fontsize=7.6, color=RED, fontweight="bold")
    ax2.grid(True, which="both", linestyle="--", alpha=0.45)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)
    ax2.set_ylim(top=110)
    ax2.legend(loc="upper right", fontsize=7.4, frameon=True, facecolor="#FFFFFF")

    fl_idx = {(r["workload"], r["spec"], r["baseline"], r["audit_rate"]): r for r in fleet["rows"]}
    specs = [
        ("1K", "A", "1K\nTurn"),
        ("8K", "A", "8K\nTurn"),
        ("32K", "A", "32K\nTurn"),
        ("agent", "counted, 30 turns from 22K", "30-Turn\nAgent"),
    ]
    labels = [lbl for _, _, lbl in specs]
    ov_1 = [100.0 * fl_idx[(w, "fastest", b, 0.01)]["with_hidden_zk_and_stage1"]["64"] for w, b, _ in specs]
    ov_5 = [100.0 * fl_idx[(w, "fastest", b, 0.05)]["with_hidden_zk_and_stage1"]["64"] for w, b, _ in specs]
    x3 = np.arange(len(specs))
    w3 = 0.35
    ax3.bar(x3 - w3 / 2, ov_1, width=w3, color=GREEN, alpha=0.88, label="1% Audit Rate")
    ax3.bar(x3 + w3 / 2, ov_5, width=w3, color=AMBER, alpha=0.88, label="5% Audit Rate")
    for i, v in enumerate(ov_1):
        ax3.text(x3[i] - w3 / 2, v + 5, f"+{v:.1f}%", ha="center", va="bottom", fontsize=7.0, color=GREEN, fontweight="bold")
    for i, v in enumerate(ov_5):
        ax3.text(x3[i] + w3 / 2, v + 5, f"+{v:.0f}%", ha="center", va="bottom", fontsize=7.0, color="#92400E", fontweight="bold")
    ax3.set_xticks(x3)
    ax3.set_xticklabels(labels, fontsize=8.2)
    ax3.set_ylim(0, 355)
    ax3.set_ylabel("Added GPU Time (% of Serving)", fontsize=8.8)
    ax3.set_title("(c) GPU cost (A for single turns, 60× for agent)", fontsize=9.2, fontweight="bold", pad=8)
    ax3.grid(axis="y", linestyle="--", alpha=0.5)
    ax3.spines["top"].set_visible(False)
    ax3.spines["right"].set_visible(False)
    ax3.legend(loc="upper left", fontsize=7.4, frameon=True, facecolor="#FFFFFF")

    save(fig, "fig_perf_econ")


def make_fig4_boundaries(t07: dict):
    """Figure 4: Statistical floor + CoT dilution clearly distinguishing the two sample sets."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.4, 4.0))
    fig.subplots_adjust(wspace=0.30)

    a179 = t07["a_honest"]["T = 179/256"]
    b179 = t07["b_cheats"]["T = 179/256"]
    labels = ["Original\nBF16", "INT8\nWeights", "4-bit NF4\n(Full)", "3B Swap\n(Full)"]
    pass_rates = [
        100.0 * a179["group_passes"]["line 7.75"]["passed"],
        100.0 * b179["8-bit weights"]["group_passes"]["line 7.75"]["passed"],
        100.0 * b179["4-bit weights (NF4)"]["group_passes"]["line 7.75"]["passed"],
        100.0 * b179["3B model in its place"]["group_passes"]["line 7.75"]["passed"],
    ]
    colors = [GREEN, AMBER, RED, RED]
    x = np.arange(len(labels))
    bars = ax1.bar(x, pass_rates, width=0.52, color=colors, alpha=0.88, edgecolor=SLATE, lw=0.8)
    notes = ["100%\n(Original)", "100%\n(Within limit)", "0%\n(not passed)", "0%\n(not passed)"]
    for i, b in enumerate(bars):
        y = max(b.get_height(), 4)
        ax1.text(b.get_x() + b.get_width() / 2, y + 3, notes[i], ha="center", va="bottom",
                 fontsize=7.6, fontweight="bold", color=colors[i] if colors[i] != AMBER else "#92400E")
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels, fontsize=8.5)
    ax1.set_ylim(0, 125)
    ax1.set_ylabel("30-Reply Group Pass Rate (%)", fontsize=8.8)
    ax1.set_title("(a) Whole-Reply Floor at T=179/256 (float32 ref)", fontsize=9.2, fontweight="bold", pad=8)
    ax1.grid(axis="y", linestyle="--", alpha=0.5)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    cd960 = t07["c_dilution"]["replies that reasoned for 960 tokens or more"]["servers"]
    h_lens = [row["hidden"] for row in cd960["4-bit weights (NF4)"]]
    pm_nf4 = [row["priced_mean"] for row in cd960["4-bit weights (NF4)"]]
    pm_3b = [row["priced_mean"] for row in cd960["3B model in its place"]]

    ax2.plot(h_lens, pm_3b, "D-", color=RED, lw=2.1, markersize=6, label="3B tail (≤48 tok, n=47 subset)")
    ax2.plot(h_lens, pm_nf4, "s-", color=AMBER, lw=2.1, markersize=6, label="4-bit NF4 tail (≤48 tok, n=89 subset)")
    ax2.axhline(7.75, color=SLATE, linestyle="--", lw=1.2, label="Group threshold (7.75)")
    ax2.axhspan(0, 7.75, color=GREEN_BG, alpha=0.35, zorder=0)

    ax2.annotate("3B sum drops below 7.75\n(caught only by far-token bar)",
                 xy=(960, pm_3b[-1]), xytext=(405, 16.5),
                 arrowprops=dict(arrowstyle="->", color=RED, lw=1.1),
                 fontsize=7.2, fontweight="bold", color=RED)
    ax2.annotate("NF4 starts at 2.955 (n=89)\nAll reasoning tokens (n=237): 98.4% pass",
                 xy=(48, pm_nf4[1]), xytext=(235, 3.0),
                 arrowprops=dict(arrowstyle="->", color="#92400E", lw=1.1),
                 fontsize=7.0, fontweight="bold", color="#92400E")

    ax2.set_xticks(h_lens)
    ax2.set_xlabel("Original Hidden Reasoning Before ≤48-Token Ending (tokens)", fontsize=8.3)
    ax2.set_ylabel("Priced mean gap (1/256 nat)", fontsize=8.8)
    ax2.set_ylim(0, 32)
    ax2.set_title("(b) Effect of adding private reasoning (960+ tokens)", fontsize=9.2, fontweight="bold", pad=8)
    ax2.grid(True, linestyle="--", alpha=0.5)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)
    ax2.legend(loc="upper right", fontsize=7.0, frameon=True, facecolor="#FFFFFF")

    save(fig, "fig_boundaries")


def make_hero_x_card(h800: dict, copy_to: str | None = None):
    """Generate six share cards. Sampled operation counts are separate from the greedy replay."""
    run = next(r for r in h800["arms"]["quant_w4a16"]["audited"]["rows"] if r["task_id"] == "T06")
    hidden, visible, total = (run[k] for k in ("think_tokens", "visible_tokens", "reply_tokens"))
    assert hidden + visible == total and run["mac_crypto_verdict"] == "VERIFIED"
    assert h800["temperature"] == 0 and run["grade_a"] == 6
    ink, cream, mint, soft, gold = "#102e32", "#fffbf2", "#9ce9c9", "#bad4cd", "#ffda97"

    def canvas(bg):
        fig = plt.figure(figsize=(12, 6.3), facecolor=bg)
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set(xlim=(0, 1200), ylim=(630, 0))
        ax.axis("off")
        def label(x, y, value, size, color, weight="normal", family="DejaVu Sans", align="left"):
            ax.text(x, y, value, color=color, fontsize=size, va="center", ha=align,
                    weight=weight, family=family)
        return fig, ax, label

    def export(fig, path):
        fig.savefig(FIGS / path, dpi=150)
        plt.close(fig)
        if copy_to:
            target = Path(copy_to) if path == "hero_x_card.png" else Path(copy_to).with_name(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(FIGS / path, target)

    mono = "DejaVu Sans Mono"
    pair = json.loads((ROOT / "demo/data/pairs8b.json").read_text())["T06"]
    code = [pair[k]["text"].split("```python")[1].split("```")[0] for k in ("reference", "quantized")]
    assert code[0] == code[1]
    qrows = h800["arms"]["quant_w4a16"]["audited"]["rows"]
    assert [r["task_id"] for r in qrows if r["grade_a"] == 6] == ["T06"]
    fig, ax, label = canvas(ink)
    label(58, 50, "FLASHPROVE-SERVE   /   LIANG SONG", 14, mint, "bold", mono)
    label(1142, 50, "4-BIT WEIGHTS   /   TASK 6", 13, soft, "bold", mono, "right")
    ax.plot([58,1142], [83,83], lw=1, color="#476569")
    label(54, 142, "Same code. Different audit results.", 36, cream, "bold")
    label(58, 203, "My API wrote the same Python before and after quantization.", 19, soft)
    for j, line in enumerate(code[0].strip().splitlines()):
        label(58, 268+j*33, line, 15.5, mint, "bold", mono)
    for x, text in [(58, "Weights"), (353, "Code tests"), (655, "Full reply vs. promised model")]:
        label(x, 375, text, 16, soft)
    for k, name, y in [("reference", "BF16", 429), ("quantized", "4-bit", 488)]:
        row = pair[k]
        assert row["passed"]
        label(58, y, name, 23, cream, "bold")
        label(353, y, "Passed", 23, mint, "bold")
        over = row["grade"] == 6
        label(655, y, "Over limit" if over else "Within limit", 23, gold if over else mint, "bold")
    ax.plot([58,1142], [535,535], lw=1, color="#476569")
    label(58, 579, f"Only {sum(r['grade_a']==6 for r in qrows)} of {len(qrows)} four-bit replies exceeded the limit. The audit includes hidden reasoning.", 15, soft)
    export(fig, "same_code.png")

    fig, ax, label = canvas(ink)
    label(58, 50, "FLASHPROVE-SERVE   /   LIANG SONG", 14, mint, "bold", mono)
    label(1142, 50, "10 TASKS    /    GREEDY", 14, soft, "bold", mono, "right")
    ax.plot([58,1142], [83,83], lw=1, color="#476569")
    label(53, 150, "Did they nerf the model?", 42, cream, "bold")
    label(58, 224, "How many replies exceeded the original model’s audit limit?", 20, soft)
    for pos, (arm, title) in enumerate([("honest_8b", "Original"), ("swap_r1_1.5b", "Smaller model"), ("quant_w4a16", "4-bit weights")]):
        data = sorted(h800["arms"][arm]["audited"]["rows"], key=lambda r: r["task_id"])
        assert len(data) == 10 and all(r["mac_crypto_verdict"] == "VERIFIED" for r in data)
        flags = [r["grade_a"] == 6 for r in data]
        x = 58 + pos*370
        label(x, 310, title, 20, cream, "bold")
        label(x, 396, f"{sum(flags)}/{len(flags)}", 48, gold if any(flags) else mint, "bold")
        for j, over in enumerate(flags):
            ax.add_patch(patches.Rectangle((x+30*j, 463), 24, 17, lw=0, facecolor=gold if over else "#427674"))
    ax.plot([58,1142], [521,521], lw=1, color="#476569")
    label(58, 570, "The one 4-bit reply over the limit contained exactly the same Python as the original.", 15, cream)
    export(fig, "experiment.png")

    fig, ax, label = canvas("#f9f6ed")
    deep = "#076352"
    label(58, 50, "FLASHPROVE-SERVE   /   LIANG SONG", 14, deep, "bold", mono)
    label(1142, 50, "BROWSER REPLAY   /   TASK 6", 14, deep, "bold", mono, "right")
    ax.plot([58,1142], [83,83], lw=1, color="#acbdb8")
    label(54, 143, "What breaks if I remove one proof?", 36, ink, "bold")
    label(58, 207, "Same signed reply. Three checks on your device.", 20, deep)
    for x, name in [(58, "Evidence"), (435, "Complete"), (685, "Omitted"), (938, "Restored")]:
        label(x, 282, name, 16, deep, "bold", mono)
    for j, item in enumerate(["Signature", "Batch proof", "Reply score"]):
        y = 351+72*j
        ax.plot([58,1142], [y-37, y-37], lw=1, color="#cfdbd5")
        label(58, y, item, 19, ink, "bold")
        for i, x in enumerate([435, 685, 938]):
            missing = i == 1 and j == 2
            label(x, y, "Unresolved" if missing else "Verified", 19, "#a44615" if missing else deep, "bold")
    label(58, 581, "Try removing the proof for the hidden tokens, then put it back.", 18, ink)
    export(fig, "remove_proof.png")

    # Separate test outcomes from the score certified for each signed reply.
    fig, ax, label = canvas(ink)
    label(58, 50, "FLASHPROVE-SERVE   /   LIANG SONG", 14, mint, "bold", mono)
    label(1142, 50, "CONTROLLED MODEL SWAP", 13, soft, "bold", mono, "right")
    ax.plot([58,1142], [83,83], lw=1, color="#476569")
    label(54, 146, "Did they nerf the model?", 39, cream, "bold")
    label(58, 216, "I switched my coding API to a smaller model. Same ten tasks.", 20, soft)
    label(449, 293, "Passed code tests", 17, cream, "bold")
    label(829, 293, "Within audit limit", 17, cream, "bold")
    for name, key, y in [("Original model", "honest_8b", 362), ("Smaller model", "swap_r1_1.5b", 478)]:
        rows = sorted(h800["arms"][key]["audited"]["rows"], key=lambda r: r["task_id"])
        assert [r["task_id"] for r in rows] == [f"T{i:02}" for i in range(1, 11)]
        assert all(r["mac_crypto_verdict"] == "VERIFIED" for r in rows)
        label(58, y, name, 22, cream, "bold")
        for x, values in [(449, [r["unit_test_passed"] for r in rows]),
                          (829, [r["grade_a"] < 6 for r in rows])]:
            label(x, y, f"{sum(values)}/{len(rows)}", 36, mint if any(values) else gold, "bold")
            for j, ok in enumerate(values):
                ax.add_patch(patches.Rectangle((x + 30*j, y+36), 25, 13, lw=0,
                             facecolor=mint if ok else "#69523c", edgecolor=gold, hatch=None if ok else "///"))
    ax.plot([58,1142], [551,551], lw=1, color="#476569")
    label(58, 589, "Both sets of proofs verified. The audit scores replies against the promised model.", 15, soft)
    export(fig, "model_swap.png")

    fig, ax, label = canvas(ink)
    label(58, 52, "FLASHPROVE-SERVE    /    LIANG SONG", 14, mint, "bold", mono)
    label(1142, 52, "4-BIT REPLY   ·   TASK 6", 13, soft, "bold", mono, "right")
    ax.plot([58,1142], [87,87], lw=1, color="#476569")
    label(51, 156, f"{visible:,} tokens visible. {total:,} audited.", 41, cream, "bold")
    label(58, 228, "FlashProve 2’s standard client needs every token.", 22, soft)
    label(58, 275, "I split the check so the API can keep its reasoning private.", 20, cream, "bold")
    x, y, width = 58, 334, 1084
    cut = x + width * hidden / total
    ax.add_patch(patches.Rectangle((x, y), cut-x-3, 98, facecolor="#443e33", edgecolor="none"))
    for n in np.arange(x, cut-8, 11):
        ax.plot([n,n], [y,y+98], lw=.65, color="#594d39")
    ax.add_patch(patches.Rectangle((cut+3, y), x+width-cut-3, 98, facecolor=mint, edgecolor="none"))
    label((x+cut)/2, y+49, f"{hidden:,} hidden reasoning tokens", 18, gold, "bold", align="center")
    label((x+width+cut)/2, y+49, f"{visible:,}", 18, ink, "bold", align="center")
    ax.plot([x,x,x+width,x+width], [446,460,460,446], color=soft,lw=1.2)
    label(600, 499, f"One verified score for all {total:,} reply tokens", 19, cream, "bold", align="center")
    label(600, 579, "Signed replies from participating APIs   ·   A score cannot identify the model", 15, soft, align="center")
    export(fig, "hero_x_card.png")

    # Number of pseudorandom 32-bit words per BLAKE2b-512 compression.
    import re
    bench = json.loads((BENCH / "hidden_zk_execute.json").read_text())
    vocabularies = {int(re.search(r"--vocabulary (\d+)", row["synth"])[1])
                    for row in bench["measured"] if row["temperature_256ths"] > 0}
    vocab, = vocabularies
    per_block = 512 // 32
    blocks = (vocab + per_block - 1) // per_block
    fig, ax, label = canvas("#f9f6ed")
    deep = "#076352"
    label(58, 52, "FLASHPROVE-SERVE    /    LINEARSPLIT", 14, deep, "bold", mono)
    label(1142, 52, "SAMPLED DECODING", 13, deep, "bold", mono, "right")
    ax.plot([58,1142], [87,87], lw=1, color="#acbdb8")
    label(52, 148, "Which work really needs the secret?", 33, ink, "bold")
    label(58, 214, "BLAKE2b compressions inside the zkVM for sampling noise", 20, ink)
    label(58, 256, f"per hidden reasoning token   ·   {vocab:,} vocabulary entries", 16, deep)
    label(58, 369, f"{blocks:,}", 76, ink, "bold")
    ax.annotate("", (682,369), (457,369), arrowprops=dict(arrowstyle="->", lw=3, color=deep, mutation_scale=28))
    label(776, 369, "1", 76, deep, "bold")
    label(58, 464, "Full scan in the zkVM", 20, ink, "bold")
    label(776, 464, "Selected token only", 19, deep, "bold")
    ax.plot([58,1142], [511,511], lw=1, color="#acbdb8")
    label(58, 551, "The client CPU still scans the vocabulary using public randomness.", 16, ink, "bold")
    label(58, 592, "These are operation counts. The separate API replay uses greedy decoding.", 15, deep)
    export(fig, "linear_split.png")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--copy-hero", default="", help="Optional path to copy hero_x_card.png")
    args = ap.parse_args()

    h800 = json.loads((BENCH / "h800_8k_5arm" / "results.json").read_text())
    gw = json.loads((BENCH / "gateway_live_bench.json").read_text())
    gpu = json.loads((BENCH / "hidden_zk_gpu_bench.json").read_text())
    fleet = json.loads((BENCH / "fleet_cost.json").read_text())
    t07 = json.loads((BENCH / "score_t07.json").read_text())

    make_fig1_arch_split()
    make_fig2_antinerf_5arm(h800)
    make_fig3_perf_econ(gw, gpu, fleet)
    make_fig4_boundaries(t07)
    if args.copy_hero:
        make_hero_x_card(h800, args.copy_hero)


if __name__ == "__main__":
    main()
