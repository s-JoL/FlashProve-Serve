"""After running compare_study.py, build the figures from comparison.json."""

from pathlib import Path
import json
import matplotlib as mpl

mpl.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.patches import Rectangle, Circle

root = Path(__file__).resolve().parents[1]
report = json.loads((root / "online/comparison.json").read_bytes())
m = report["matched"]
r = report["routing"]
ink = "#183933"
soft = "#4c625d"
paper = "#faf9f3"
line = "#cdd6d0"
teal = "#086659"
rust = "#af4021"
gold = "#b37a1e"
gray = "#d6dcd7"
mpl.rcParams.update(
    {"pdf.fonttype": 42, "font.family": "DejaVu Sans", "text.color": ink}
)


def begin(h):
    global ax, fig
    fig = plt.figure(figsize=(11, h / 100), facecolor=paper)
    ax = fig.add_axes([0, 0, 1, 1], xlim=(0, 1100), ylim=(h, 0))
    ax.axis("off")


def label(x, y, s, size=13, c=ink, weight="normal", align="left", family="DejaVu Sans"):
    ax.text(
        x,
        y,
        s,
        fontsize=size,
        color=c,
        weight=weight,
        ha=align,
        va="center",
        family=family,
    )


def rule(y):
    ax.plot([38, 1062], [y, y], color=line, lw=1)


def box(x, y, w, h, c):
    ax.add_patch(Rectangle((x, y), w, h, fc=c, ec="none"))


def end(name):
    for d, suffix in [("blog/assets", "png"), ("paper/figures", "pdf")]:
        folder = root / d
        folder.mkdir(parents=True, exist_ok=True)
        fig.savefig(
            folder / (name + "." + suffix),
            dpi=210,
            metadata={"Creator": "FlashProve Serve"},
        )
    plt.close(fig)


def title(t, s):
    label(38, 37, t.upper(), 12, teal, "bold")
    label(38, 85, s, 24, ink, "normal", family="DejaVu Serif")
    rule(122)


x = next(t for t in m["rows"] if t["id"].startswith("877ae415"))
assert (x["word"], x["index"], x["delivered_id"], x["candidate_id"]) == (
    "consistent",
    7,
    23,
    22,
)
begin(490)
title("01   /   A signed reply    ·    877ae415", "“3 plus 4 equals 8.”")
label(38, 155, "Whole reply", 16, ink, "bold")
label(328, 155, f"{x['tokens']} tokens", 15)
label(650, 155, "G = " + str(x["score"][0]), 15)
label(1060, 155, "Consistent", 16, teal, "bold", "right")
rule(188)
label(38, 222, "Visible body", 16, ink, "bold")
label(328, 222, "9 ordinary tokens", 15)
label(650, 222, "G = " + str(x["bodyG"]), 15)
label(1060, 222, "Inconclusive", 16, soft, "bold", "right")
rule(255)
label(38, 290, "One position", 16, ink, "bold")
label(328, 290, "Same private prefix and “3 plus 4 equals ”", 15)
for left, color, back, heading, piece, g in [
    (38, rust, "#f7e7dc", "Delivered", "8", x["deliveredG"]),
    (560, teal, "#e2f0e8", "Certified choice", "7", x["candidateG"]),
]:
    box(left, 324, 500, 128, back)
    label(left + 26, 360, heading.upper(), 12, color, "bold")
    label(left + 26, 409, piece, 32, color, "bold")
    label(left + 460, 409, "G = " + str(g), 19, color, "normal", "right")
end("token")

a = m["summary"]["changed"]
b = m["summary"]["untreated"]
begin(552)
title(
    "02   /   Same receipts    ·    Different questions",
    "Which replies would each check flag?",
)
for left, t in [(361, "13 changed bodies"), (733, "43 untreated bodies")]:
    label(left, 160, t, 14, ink, "bold")
for i, (t, k, c) in enumerate(
    [
        ("FL2 over limit", "over_limit", soft),
        ("Whole G > 0", "whole_positive", soft),
        ("Whole K > 0", "k_positive", soft),
        ("Serve mismatch", None, teal),
        ("Serve alert", "alerts", rust),
    ]
):
    y = 210 + 58 * i
    label(38, y, t, 14, c, "bold" if i >= 3 else "normal")
    for left, group in [(361, a), (733, b)]:
        n = group[k] if k else group["serve"]["MISMATCH"]
        box(left, y - 9, 238, 18, "#e5e8e1")
        box(left, y - 9, 238 * n / group["n"], 18, c)
        label(left + 254, y, str(n), 15, c, "bold")
    if i == 2:
        rule(y + 29)
rule(478)
label(
    38,
    515,
    "G and K are upper bounds. Testing them for positivity is a retrospective screen.",
    13,
    soft,
)
end("matched")

begin(585)
title(
    "03   /   Full request routing    ·    40 prompts per backend",
    "What can we prove about the visible answer?",
)
groups = [("Alert", rust), ("Review", gold), ("Exact body", teal), ("Unresolved", gray)]
for left, (name, color) in zip([38, 273, 522, 800], groups):
    box(left, 151, 18, 18, color)
    label(left + 32, 160, name, 14)
for i, (role, desc) in enumerate([("3B", "Routed"), ("8B", "Control")]):
    group = r["summary"][role]
    y = 229 + i * 155
    mcount = group["serve"]["MISMATCH"]
    counts = [
        group["alerts"],
        group["reviewed"],
        group["body_exact"],
        group["serve"]["UNRESOLVED"],
    ]
    assert sum(counts) == 40 and sum(counts[:2]) == mcount
    label(38, y, f"{role}  /  {desc}", 17, ink, "bold")
    x = 38
    for cnt, (_, color) in zip(counts, groups):
        for _ in range(cnt):
            box(x, y + 30, 21, 33, color)
            x += 25.7
    label(
        38,
        y + 95,
        f"{counts[0]} alerted     ·     {counts[1]} for review     ·     {counts[2]} exact     ·     {counts[3]} unresolved",
        14,
        soft,
    )
    if i == 0:
        rule(y + 125)
rule(517)
label(
    38,
    550,
    "Each block is one call. The 3B and 8B rows include three and two blank replies, respectively.",
    13,
    soft,
)
end("routing")
