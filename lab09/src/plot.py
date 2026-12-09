"""Построить два графика ЛР9 по сохранённым таблицам."""

import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

from prepare_chunks import ROOT, DEFAULT_OUT, read

COLORS = ("#17447A", "#00776D", "#A65400")
LABELS = {"base": "База", "chunk300": "Окно 300", "chunk1200": "Окно 1200",
          "combined": "300 + RRF", "k2": "k = 2", "k8": "k = 8"}


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        return {r["id"] if "id" in r else r["experiment_id"]: r for r in csv.DictReader(file)}


def axes():
    fig, axis = plt.subplots(figsize=(7.1, 3.8), layout="constrained")
    axis.spines[["top", "right"]].set_visible(False)
    axis.grid(axis="y", alpha=.22)
    axis.set_axisbelow(True)
    axis.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:g}".replace(".", ",")))
    return fig, axis


def make_plots(out, target):
    target.mkdir(parents=True, exist_ok=True)
    data = csv_rows(out / "search_summary.csv")
    selected = [data[k] for k in ("chunk300", "base", "chunk1200")]
    x = [int(r["size"]) for r in selected]
    fig, axis = axes()
    for key, label, color, marker in zip(("recall_at_k", "mrr_at_k", "anchor_recall"),
                                         ("Recall документов", "MRR документов", "Покрытие исходных фрагментов"),
                                         COLORS, ("o", "s", "^"), strict=True):
        axis.plot(x, [float(r[key]) for r in selected], label=label, color=color, marker=marker, lw=2)
    axis.set(xlabel="Размер фрагмента, символы", ylabel="Среднее по 15 вопросам",
             xticks=x, ylim=(.76, 1.025), yticks=(.8, .85, .9, .95, 1.0))
    axis.legend(loc="lower right", frameon=False, fontsize=9)
    fig.savefig(target / "retrieval_by_chunk_size.png", dpi=210)
    plt.close(fig)

    data = csv_rows(out / "answer_summary.csv")
    main = read(out / "selection.json")["main"]
    if any(not r["correctness_0_2"] for r in data.values()):
        raise ValueError("Для второго графика нужна контрольная разметка.")
    fig, axis = axes()
    marks = {"base": (8, 8), "chunk1200": (-66, 10), "combined": (9, -15),
             "chunk300": (9, 10), "k2": (-4, -15), "k8": (-44, -15)}
    for name, row in data.items():
        x_ = float(row["context_chars_known"])
        y = float(row["correctness_0_2"])
        color = COLORS[0] if name in main else COLORS[2]
        axis.scatter(x_, y, color=color, s=48, marker="o" if name in main else "D")
        axis.annotate(LABELS.get(name, name), (x_, y), textcoords="offset points",
                      xytext=marks.get(name, (6, 8)), fontsize=9, color=color)
    axis.set(xlabel="Средний контекст, символы", ylabel="Корректность, балл из 2",
             ylim=(0, 2.13), xlim=(770, 5100), yticks=(0, .5, 1, 1.5, 2))
    fig.savefig(target / "answer_quality_by_context.png", dpi=210)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--figures", type=Path, default=ROOT / "figures")
    args = parser.parse_args()
    make_plots(args.out, args.figures)
