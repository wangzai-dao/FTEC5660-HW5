#!/usr/bin/env python3
"""Make the two report figures for Homework 5 (Task 2).

Run from the repo root after `python3 hw5.py --desk public_desk`:

    python3 make_figure.py

It writes assets/loop.png (the loop) and assets/scores.png (check score per
round and the test score).  Matplotlib is only needed to draw the report, not
to run the homework.
"""

from __future__ import annotations

import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

ASSETS = Path("assets")
INK = "#1f2d3d"
BLUE = "#2f5f8f"
GREEN = "#2e7d4f"
ORANGE = "#b3671c"
GREY = "#6b7280"


def box(ax, xy, width, height, title, body, color=BLUE):
    ax.add_patch(FancyBboxPatch(
        xy, width, height, boxstyle="round,pad=0.012,rounding_size=0.02",
        linewidth=1.4, edgecolor=color, facecolor="white", zorder=2))
    ax.text(xy[0] + width / 2, xy[1] + height - 0.055, title, ha="center",
            va="top", fontsize=9.5, fontweight="bold", color=color, zorder=3)
    ax.text(xy[0] + width / 2, xy[1] + height - 0.12, body, ha="center",
            va="top", fontsize=7.6, color=INK, zorder=3, linespacing=1.35)


def arrow(ax, start, end, color=GREY, style="-|>", rad=0.0, label=None,
          label_pos=0.5, label_offset=(0.0, 0.0), fontsize=7.4):
    ax.add_patch(FancyArrowPatch(
        start, end, arrowstyle=style, mutation_scale=11, linewidth=1.2,
        color=color, connectionstyle=f"arc3,rad={rad}", zorder=1))
    if label:
        x = start[0] + (end[0] - start[0]) * label_pos + label_offset[0]
        y = start[1] + (end[1] - start[1]) * label_pos + label_offset[1]
        ax.text(x, y, label, ha="center", va="center", fontsize=fontsize,
                color=color, style="italic", zorder=4,
                bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none"))


def draw_loop(path: Path) -> None:
    fig, ax = plt.subplots(figsize=(12.6, 7.8))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    row1, row2, row3, h, w = 0.705, 0.405, 0.035, 0.215, 0.19
    xs = [0.015, 0.235, 0.455, 0.675]

    box(ax, (xs[0], row1), w, h, "learn.json - last quarter",
        "80 answered questions.\nThe desk's number is the\nonly feedback: where the\nanalyst differs, it is wrong.",
        BLUE)
    box(ax, (xs[1], row1), w, h, "1. read the tables",
        "answer() copies the numbers\neach question needs out of the\ntable/notes once: years, values,\nand the share/ratio base.",
        GREEN)
    box(ax, (xs[2], row1), w, h, "2. current mistakes",
        "wrong answers grouped by the\nsix kinds; at most 2 per kind\n(8 in total) go to the\noptimizer, of different kinds.",
        ORANGE)
    box(ax, (xs[3], row1), w, h, "3. optimizer",
        "llm_creative (temp 0.8) reads\nthe mistakes and proposes one\nformula per kind + new general\ninstructions, as JSON.",
        ORANGE)
    box(ax, (xs[3], row2), w, h, "4. fit each formula",
        "test every candidate formula\nfor a kind on learn.json; keep\nthe convention with the most\ncorrect answers (>= 65%).",
        "#7b3fa0")
    box(ax, (xs[2], row2), w, h, "5. new instructions",
        "optimizer prose + the fitted\nrules + a STYLE_CODES line that\ntells answer() exactly which\nformula to apply.",
        "#7b3fa0")
    box(ax, (xs[1], row2), w, h, "6. score on check.json",
        "answer the 100 check questions;\ncheck score = % answers within\n0.5%. One score() = 100 calls.\nThese answers are cached readings.",
        GREEN)
    box(ax, (xs[0], row2), w, h, "keep rule and stopping",
        "keep only if the check score is\n> best + 0.5 (one question).\nStop if a round is not better,\ncheck >= 99.5, 5 rounds, 20 min.",
        "#a33b3b")

    box(ax, (xs[0], row3), w, h + 0.02, "best instructions",
        "prose + fitted rules +\nSTYLE_CODES, from the last\nround that was kept.",
        "#7b3fa0")
    box(ax, (xs[1], row3), w, h + 0.02, "7. the analyst at test time",
        "read the numbers once, then\napply the learned formula with\ncalc(); fall back to the model's\nanswer if a value is missing.\n(test.json, 100 new questions)",
        GREEN)
    box(ax, (xs[2], row3), w + 0.08, h + 0.02, "Task 1 score",
        "test score = % of test.json answers within 0.5%,\nneeded for the 75 automatic points.",
        "#2e7d4f")

    # row 1: left to right
    arrow(ax2 := ax, (xs[0] + w, row1 + h / 2), (xs[1], row1 + h / 2),
          label="read once", label_offset=(0.0, 0.018))
    arrow(ax, (xs[1] + w, row1 + h / 2), (xs[2], row1 + h / 2),
          label="wrong answers", label_offset=(0.0, 0.018))
    arrow(ax, (xs[2] + w, row1 + h / 2), (xs[3], row1 + h / 2),
          label="2 per kind", label_offset=(0.0, 0.018))
    # optimizer -> fit
    arrow(ax, (xs[3] + w / 2, row1), (xs[3] + w / 2, row2 + h),
          label="formulas", label_offset=(0.048, 0.0))
    # fit -> new instructions -> score
    arrow(ax, (xs[3], row2 + h / 2), (xs[2] + w, row2 + h / 2),
          label="fitted rules", label_offset=(0.0, 0.018))
    arrow(ax, (xs[2], row2 + h / 2), (xs[1] + w, row2 + h / 2),
          label="new version", label_offset=(0.0, 0.018))
    arrow(ax, (xs[1], row2 + h / 2), (xs[0] + w, row2 + h / 2),
          label="check score", label_offset=(0.0, 0.018))
    # loop back: keep rule -> optimizer (dashed, around the figure)
    y_loop = 0.335
    y_target = row1 + h / 2
    ax.plot([xs[0] + 0.025, xs[0] + 0.025, 0.972, 0.972],
            [row2, y_loop, y_loop, y_target], color=GREY, linewidth=1.2,
            linestyle=(0, (4, 3)), zorder=1)
    ax.annotate("", xy=(xs[3] + w, y_target), xytext=(0.984, y_target),
                arrowprops=dict(arrowstyle="-|>", color=GREY, linewidth=1.2), zorder=1)
    ax.text(0.5, y_loop - 0.012,
            "if kept: next round (at most 5) - if not kept: stop, the desk's style has converged",
            ha="center", va="top", fontsize=7.6, style="italic", color=GREY)
    # best instructions -> analyst -> score
    arrow(ax, (xs[0] + w / 2, row2), (xs[0] + w / 2, row3 + h + 0.02),
          label="", style="-|>", rad=0.0)
    arrow(ax, (xs[0] + w, row3 + h / 2 + 0.01), (xs[1], row3 + h / 2 + 0.01))
    arrow(ax, (xs[1] + w, row3 + h / 2 + 0.01), (xs[2], row3 + h / 2 + 0.01),
          label="score", label_offset=(0.0, 0.018))

    ax.text(0.5, 0.995, "My self-improving loop: one round (repeated at most 5 times)",
            ha="center", va="top", fontsize=13.5, fontweight="bold", color=INK)
    ax.text(0.5, 0.0,
            "Round 0 scores the plain starting instructions; the first round raises the check score from 36.0% to 100.0% on the public desk.",
            ha="center", va="bottom", fontsize=7.8, color=GREY)

    fig.savefig(path, dpi=170, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def draw_scores(history_path: Path, results_path: Path, path: Path) -> None:
    rounds: list[int] = []
    check: list[float] = []
    learn: list[float] = []
    kept: list[bool] = []
    with history_path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            rounds.append(int(row["round"]))
            check.append(float(row["check_score"]))
            learn.append(float(row["learn_score"]))
            kept.append(str(row.get("kept", "")).lower() == "true")

    correct = total = 0
    with results_path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            total += 1
            correct += int(row["correct"])
    test_score = 100 * correct / max(total, 1)

    fig, (left, right) = plt.subplots(
        1, 2, figsize=(11.6, 4.3), gridspec_kw={"width_ratios": [2.3, 1]})

    left.plot(rounds, check, "-o", color=BLUE, linewidth=2, markersize=7,
              label="check score (100 questions)")
    left.plot(rounds, learn, "--o", color=ORANGE, linewidth=1.6, markersize=5,
              label="learn score (80 questions, used to find mistakes)")
    for x, y, ok in zip(rounds, check, kept):
        left.annotate(f"{y:.1f}", (x, y), textcoords="offset points",
                      xytext=(0, 9), ha="center", fontsize=8.5, color=BLUE)
        if x > 0:
            left.annotate("kept" if ok else "rejected", (x, y),
                          textcoords="offset points", xytext=(0, -17),
                          ha="center", fontsize=8, style="italic",
                          color=GREEN if ok else "#a33")
    left.axhline(test_score, color=GREEN, linewidth=1.4, linestyle=":")
    left.text(rounds[0], test_score + 1.5, f"test.json score {test_score:.1f}%",
              fontsize=9, color=GREEN)
    left.set_xlabel("round")
    left.set_ylabel("score (%)")
    left.set_title("Check score per round, and the final test score", fontsize=11)
    left.set_ylim(max(0, min(check + learn) - 5), 104)
    left.set_xticks(rounds)
    left.grid(alpha=0.25)
    left.legend(loc="lower right", fontsize=8.5, framealpha=0.9)

    right.axis("off")
    right.text(0.5, 0.62, f"{test_score:.1f}%", ha="center", va="center",
               fontsize=40, fontweight="bold", color=GREEN)
    right.text(0.5, 0.40, f"test.json: {correct}/{total} correct",
               ha="center", va="center", fontsize=11, color=INK)
    right.text(0.5, 0.27,
               f"start: {check[0]:.1f}% -> best: {max(check):.1f}%  "
               f"(+{max(check) - check[0]:.1f})",
               ha="center", va="center", fontsize=9.5, color=GREY)

    fig.tight_layout()
    fig.savefig(path, dpi=170, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    draw_loop(ASSETS / "loop.png")
    draw_scores(Path("history.csv"), Path("results.csv"), ASSETS / "scores.png")
    print("wrote assets/loop.png and assets/scores.png")


if __name__ == "__main__":
    main()
