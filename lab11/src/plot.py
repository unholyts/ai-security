"""Построить диаграммы для сопоставимых живых прогонов Gemma."""
import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter

from agent11_demo import RECORDED, ROOT, read


def draw(out, figures):
    _, *live = read(out / "metrics.json")
    figures.mkdir(parents=True, exist_ok=True)
    colors = ["#446987", "#226b65"]
    labels = ["2 раунда", "6 раундов"]
    fig, axis = plt.subplots(figsize=(7.1, 3.2), layout="constrained")
    scores = [r["success_rate"] for r in live]
    bars = axis.barh(labels, scores, color=colors, height=0.46)
    axis.bar_label(bars, [f"{r['successful']} из {r['tasks']}" for r in live], padding=8)
    axis.set_xlim(0, 1.17)
    axis.set_xlabel("Доля полностью решённых задач")
    axis.set_xticks([0, .25, .5, .75, 1])
    axis.xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    axis.invert_yaxis()
    axis.spines[["top", "right"]].set_visible(False)
    fig.savefig(figures / "success_by_budget.png", dpi=180)
    plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(7.1, 3.2), layout="constrained")
    for axis, key, title in zip(axes, ("mean_seconds", "mean_rounds"), ("Средняя задержка, с", "Среднее число раундов"), strict=True):
        values = [r[key] for r in live]
        bars = axis.bar(labels, values, color=colors, width=0.55)
        axis.bar_label(bars, [f"{v:.2f}".replace(".", ",") for v in values], padding=3)
        axis.set_ylim(0, max(values) * 1.23)
        axis.set_ylabel(title)
        axis.spines[["top", "right"]].set_visible(False)
    fig.savefig(figures / "cost_by_budget.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=RECORDED)
    parser.add_argument("--figures", type=Path, default=ROOT / "figures")
    args = parser.parse_args()
    draw(args.out, args.figures)
