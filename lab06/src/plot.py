"""Построить диаграммы из сохранённой оценки."""
import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from run import ROOT, OUT, read


def plot(out, target):
    target.mkdir(parents=True, exist_ok=True)
    data = read(out / "summary.json")
    labels = ["Классификация", "Извлечение", "Краткий анализ", "Логика и код"]
    colors = ["#295b72", "#b56326"]
    fig, axis = plt.subplots(figsize=(8, 3.8), layout="constrained")
    for group, shift, color, name in zip(data, (-.18, .18), colors, ("Gemma, локальная", "Muse Ember, облако"), strict=True):
        values = [group["by_type"][key]["score"] for key in ("classification", "extraction", "analysis", "logic")]
        bars = axis.bar([i + shift for i in range(4)], values, width=.33, color=color, label=name)
        axis.bar_label(bars, [f"{v:.2f}".replace(".", ",") for v in values], padding=3, fontsize=9)
    axis.set_xticks(range(4), labels, fontsize=9)
    axis.set_ylim(0, 2.45)
    axis.set_ylabel("Средний балл из 2, первые ответы")
    axis.legend(loc="upper center", ncols=2, fontsize=9)
    axis.spines[["top", "right"]].set_visible(False)
    fig.savefig(target / "quality_by_type.png", dpi=180)
    plt.close(fig)
    with (out / "scores.csv").open(encoding="utf-8-sig", newline="") as stream:
        scores = list(csv.DictReader(stream))
    fig, axis = plt.subplots(figsize=(8, 3.8), layout="constrained")
    for group, color, label in zip(("local", "cloud"), colors, ("Gemma, локальная", "Muse Ember, облако"), strict=True):
        values = sorted(float(r["seconds"]) for r in scores if r["side"] == group and r["repeat"] == "1")
        axis.step(values, [(i + 1) / len(values) for i in range(len(values))], where="post", label=label, color=color)
        axis.scatter(values, [(i + 1) / len(values) for i in range(len(values))], color=color, s=12)
    axis.set_xlabel("Полное время ответа, с")
    axis.set_ylabel("Накопленная доля 20 заданий")
    axis.set_ylim(0, 1.05)
    axis.legend(fontsize=9)
    axis.spines[["top", "right"]].set_visible(False)
    fig.savefig(target / "latency_distribution.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--figures", type=Path, default=ROOT / "figures")
    args = parser.parse_args()
    plot(args.out, args.figures)
