"""
Visualize dense retrieval results: Recall@10 and MRR
across chunking strategies and embedding models.
"""

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np
from pathlib import Path

OUT = Path(__file__).parent.parent / "results"
OUT.mkdir(exist_ok=True)

# ── Data ──────────────────────────────────────────────────────────────────────

CHUNK_LABELS = ["Slide", "Window-3", "Section"]

DL = {
    "e5":     {"recall": [0.4667, 0.6000, 0.7333], "mrr": [0.3157, 0.2207, 0.2432]},
    "bge_m3": {"recall": [0.4667, 0.6667, 0.8000], "mrr": [0.2974, 0.3852, 0.4274]},
}

AML = {
    "e5":     {"recall": [0.6667, 0.5000, 0.3333], "mrr": [0.3917, 0.2917, 0.2500]},
    "bge_m3": {"recall": [0.8333, 0.6667, 0.6667], "mrr": [0.2972, 0.4352, 0.4500]},
}

# BM25 best (raw variant, slide chunks) from prior experiment
BM25_DL  = {"recall": 0.5333, "mrr": 0.3400}
BM25_AML = {"recall": 0.6667, "mrr": 0.4167}

COLORS = {"e5": "#4C72B0", "bge_m3": "#DD8452"}
LABELS = {"e5": "multilingual-e5-base", "bge_m3": "BAAI/bge-m3"}

# ── Helpers ───────────────────────────────────────────────────────────────────

def grouped_bars(ax, data, metric, title, ylabel):
    x = np.arange(len(CHUNK_LABELS))
    w = 0.35
    for i, (key, color) in enumerate(COLORS.items()):
        vals = data[key][metric]
        bars = ax.bar(x + (i - 0.5) * w, vals, w, label=LABELS[key],
                      color=color, edgecolor="white", linewidth=0.8)
        for bar, v in zip(bars, vals):
            ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.012,
                    f"{v:.3f}", ha="center", va="bottom", fontsize=8.5, fontweight="bold")
    ax.set_xticks(x)
    ax.set_xticklabels(CHUNK_LABELS, fontsize=11)
    ax.set_ylim(0, 1.05)
    ax.set_ylabel(ylabel, fontsize=11)
    ax.set_title(title, fontsize=12, fontweight="bold", pad=10)
    ax.legend(fontsize=9)
    ax.spines[["top", "right"]].set_visible(False)
    ax.yaxis.grid(True, alpha=0.3, linestyle="--")
    ax.set_axisbelow(True)


# ── Figure 1: Recall@10 side by side ─────────────────────────────────────────

fig, axes = plt.subplots(1, 2, figsize=(12, 5), sharey=True)
fig.suptitle("Dense Retrieval — Recall@10 (dev set)", fontsize=14, fontweight="bold", y=1.01)

grouped_bars(axes[0], DL,  "recall", "Deep Learning (n=15)", "Recall@10")
grouped_bars(axes[1], AML, "recall", "Active ML (n=6)",      "Recall@10")

plt.tight_layout()
plt.savefig(OUT / "fig1_recall.png", dpi=150, bbox_inches="tight")
plt.close()
print("Saved fig1_recall.png")


# ── Figure 2: MRR side by side ────────────────────────────────────────────────

fig, axes = plt.subplots(1, 2, figsize=(12, 5), sharey=True)
fig.suptitle("Dense Retrieval — MRR (dev set)", fontsize=14, fontweight="bold", y=1.01)

grouped_bars(axes[0], DL,  "mrr", "Deep Learning (n=15)", "MRR")
grouped_bars(axes[1], AML, "mrr", "Active ML (n=6)",      "MRR")

plt.tight_layout()
plt.savefig(OUT / "fig2_mrr.png", dpi=150, bbox_inches="tight")
plt.close()
print("Saved fig2_mrr.png")


# ── Figure 3: BM25 vs Dense best — both metrics ───────────────────────────────

methods = ["BM25\n(raw, slide)", "e5\n(section)", "bge-m3\n(section)", "e5\n(slide)", "bge-m3\n(slide)"]

dl_recall  = [BM25_DL["recall"],  DL["e5"]["recall"][2],  DL["bge_m3"]["recall"][2],  DL["e5"]["recall"][0],  DL["bge_m3"]["recall"][0]]
dl_mrr     = [BM25_DL["mrr"],     DL["e5"]["mrr"][2],     DL["bge_m3"]["mrr"][2],     DL["e5"]["mrr"][0],     DL["bge_m3"]["mrr"][0]]
aml_recall = [BM25_AML["recall"], AML["e5"]["recall"][0], AML["bge_m3"]["recall"][0], AML["e5"]["recall"][0], AML["bge_m3"]["recall"][0]]
aml_mrr    = [BM25_AML["mrr"],    AML["e5"]["mrr"][2],    AML["bge_m3"]["mrr"][2],    AML["e5"]["mrr"][0],    AML["bge_m3"]["mrr"][0]]

x = np.arange(len(methods))
w = 0.2
fig, axes = plt.subplots(1, 2, figsize=(14, 5.5))
fig.suptitle("BM25 vs Dense Retrieval — Key Variants", fontsize=14, fontweight="bold", y=1.01)

CMAP = ["#95a5a6", "#4C72B0", "#DD8452", "#5aafa8", "#c0624e"]

for ax, recalls, mrrs, title in [
    (axes[0], dl_recall,  dl_mrr,  "Deep Learning (n=15)"),
    (axes[1], aml_recall, aml_mrr, "Active ML (n=6)"),
]:
    for i, (r, m, color) in enumerate(zip(recalls, mrrs, CMAP)):
        ax.bar(x[i] - w/2, r, w, color=color, edgecolor="white")
        ax.bar(x[i] + w/2, m, w, color=color, alpha=0.55, edgecolor="white")
        ax.text(x[i] - w/2, r + 0.012, f"{r:.2f}", ha="center", fontsize=8, fontweight="bold")
        ax.text(x[i] + w/2, m + 0.012, f"{m:.2f}", ha="center", fontsize=8, color="#444")
    ax.set_xticks(x)
    ax.set_xticklabels(methods, fontsize=9)
    ax.set_ylim(0, 1.05)
    ax.set_title(title, fontsize=12, fontweight="bold", pad=10)
    ax.spines[["top", "right"]].set_visible(False)
    ax.yaxis.grid(True, alpha=0.3, linestyle="--")
    ax.set_axisbelow(True)

solid  = mpatches.Patch(color="gray", label="Recall@10 (solid)")
transp = mpatches.Patch(color="gray", alpha=0.5, label="MRR (lighter)")
fig.legend(handles=[solid, transp], loc="lower center", ncol=2, fontsize=10, bbox_to_anchor=(0.5, -0.04))

plt.tight_layout()
plt.savefig(OUT / "fig3_bm25_vs_dense.png", dpi=150, bbox_inches="tight")
plt.close()
print("Saved fig3_bm25_vs_dense.png")

print(f"\nAll charts saved to: {OUT}")