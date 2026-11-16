"""
task_changes_all.py

Step 2 of tracking the same tasks across releases (step 1, the fixed subset,
is task_changes.py and NOTES.md §12). This version accounts for EVERY task,
within each regime (never across the 2026-06-26 method change):

  1. Every task in a comparison is one of:
       continuing  published in both periods
       new         published only in the later period
       dropped     published only in the earlier period
     reported per platform with counts, usage shares and automation.

  2. Typical-task test on ALL continuing tasks (present in both periods of
     the comparison, not necessarily in every period of the regime):
     Wilcoxon signed-rank, alpha = 0.05, two-sided.
       H0: the median task-level change is 0.
     Weekly: main = tasks with >= MIN_CLASSIFIED classified records in both
     periods; unfiltered reported alongside.

  3. Exact decomposition of the change in each platform's automation share,
     and so of the gap, over all published tasks (Foster-Haltiwanger-Krizan):
       dA = sum_C w0 * da                       within   (same task, changed automation)
          + sum_C dw * (a0 - A0)                between  (usage moved among continuing tasks)
          + sum_C dw * da                       cross    (usage moved toward tasks that changed)
          + sum_N w1 * (a1 - A0)                entry    (new tasks)
          - sum_X w0 * (a0 - A0)                exit     (dropped tasks)
     where w are classified-usage weights normalized over all published
     tasks in each period, a is task automation, A the platform total, 0/1
     the earlier/later period, C/N/X continuing/new/dropped tasks. The five
     parts add up exactly to the change in A. The gap's parts are the API's
     parts minus Claude.ai's. A is the same rebuilt automation share as
     decomposition.py, so the gap change matches §11.

Weights follow task_changes.py / decomposition.py: usage x (1 - none / 100),
with monthly tasks shown as 0.00% given 0.0025.

Run from the repo root:  python src/harmonize.py  then  python src/task_changes_all.py
"""

from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

from task_changes import (
    load_panel, regime_periods, comparisons, platform_frame, gap_frame, summarize,
    MIN_CLASSIFIED, ALPHA, PLATFORM_NAMES,
)

OUT_DIR = Path("figures")
OUT_DIR.mkdir(exist_ok=True)
PARTS = ["within", "between", "cross", "entry", "exit"]
PART_LABELS = {"within": "Within continuing tasks", "between": "Usage shift among continuing",
               "cross": "Cross term", "entry": "New tasks", "exit": "Dropped tasks"}
PART_COLORS = {"within": "#2a78d6", "between": "#eb6834", "cross": "#eda100",
               "entry": "#1baf7a", "exit": "#b5b4ad"}
INK, INK_MUTED, GRID = "#0b0b0b", "#52514e", "#e6e5e0"


def period_weights(p, platform, period) -> pd.DataFrame:
    g = p[(p["platform"] == platform) & (p["period"] == period)].set_index("task_key")
    return pd.DataFrame({"w": g["w"] / g["w"].sum(), "a": g["automation_pct"]})


def fhk(p, platform, before, after) -> dict:
    b, a = period_weights(p, platform, before), period_weights(p, platform, after)
    A0, A1 = (b["w"] * b["a"]).sum(), (a["w"] * a["a"]).sum()
    C = b.index.intersection(a.index)
    N = a.index.difference(b.index)
    X = b.index.difference(a.index)
    dw = a.loc[C, "w"] - b.loc[C, "w"]
    da = a.loc[C, "a"] - b.loc[C, "a"]
    parts = {
        "within": (b.loc[C, "w"] * da).sum(),
        "between": (dw * (b.loc[C, "a"] - A0)).sum(),
        "cross": (dw * da).sum(),
        "entry": (a.loc[N, "w"] * (a.loc[N, "a"] - A0)).sum(),
        "exit": -(b.loc[X, "w"] * (b.loc[X, "a"] - A0)).sum(),
    }
    return {"A_before": A0, "A_after": A1, "change": A1 - A0, **parts,
            "check": A1 - A0 - sum(parts.values())}


def task_flows(p, platform, before, after) -> dict:
    b, a = period_weights(p, platform, before), period_weights(p, platform, after)
    C, N, X = b.index.intersection(a.index), a.index.difference(b.index), b.index.difference(a.index)

    def wavg(frame, idx):
        return (frame.loc[idx, "w"] * frame.loc[idx, "a"]).sum() / frame.loc[idx, "w"].sum() if len(idx) else np.nan

    return {
        "continuing": len(C), "new": len(N), "dropped": len(X),
        "new_usage_%_after": a.loc[N, "w"].sum() * 100,
        "dropped_usage_%_before": b.loc[X, "w"].sum() * 100,
        "automation_continuing_before": wavg(b, C), "automation_continuing_after": wavg(a, C),
        "automation_new": wavg(a, N), "automation_dropped": wavg(b, X),
    }


def pair_tasks(p, before, after, platforms):
    g = p[p["period"].isin([before, after]) & p["platform"].isin(platforms)]
    n = g.groupby("task_key").size()
    return n.index[n == 2 * len(platforms)]


def show(title, frame, index=False):
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")
    print(frame.to_markdown(index=index, floatfmt=".3g"))


def plot(gap_rows: pd.DataFrame):
    fig, ax = plt.subplots(figsize=(9, 4.8))
    x = np.arange(len(gap_rows))
    pos, neg = np.zeros(len(x)), np.zeros(len(x))
    for part in PARTS:
        v = gap_rows[part].values
        base = np.where(v >= 0, pos, neg)
        ax.bar(x, v, bottom=base, width=0.6, color=PART_COLORS[part], edgecolor="white",
               linewidth=1.2, label=PART_LABELS[part])
        pos += np.where(v >= 0, v, 0)
        neg += np.where(v < 0, v, 0)
    ax.scatter(x, gap_rows["change"], marker="_", s=700, color=INK, linewidths=2, zorder=3,
               label="Change in gap (sum of parts)")
    for xi, c in zip(x, gap_rows["change"]):
        ax.text(xi + 0.33, c, f"{c:+.2f} pp", ha="left", va="center", fontsize=8, color=INK)
    ax.axhline(0, color=INK, linewidth=0.8)
    ax.set_xlim(-0.5, len(x) - 0.2)
    ax.set_xticks(x, gap_rows["comparison"], fontsize=8)
    ax.set_ylabel("Contribution to change in API - Claude.ai gap (pp)")
    ax.set_title("What moved the automation gap, all tasks, within each regime")
    ax.legend(frameon=False, fontsize=8, loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=3)
    ax.grid(axis="y", color=GRID)
    ax.set_axisbelow(True)
    ax.spines[["top", "right"]].set_visible(False)
    plt.tight_layout()
    fig.savefig(OUT_DIR / "task_changes_all.png", dpi=150)
    plt.close(fig)
    print("\nSaved figures/task_changes_all.png")


def short(per: str) -> str:
    return per[:7]


def main():
    p = load_panel()
    flows, tests, decomp, gap_rows = [], [], [], []
    for regime, periods in regime_periods(p).items():
        for before, after in comparisons(periods):
            label = f"{short(before)} -> {short(after)}"
            fh = {}
            for plat in ["api", "claude_ai"]:
                flows.append({"regime": regime, "comparison": label, "platform": PLATFORM_NAMES[plat],
                              **task_flows(p, plat, before, after)})
                fh[plat] = fhk(p, plat, before, after)
                decomp.append({"regime": regime, "comparison": label,
                               "measure": f"{PLATFORM_NAMES[plat]} automation", **fh[plat]})
            gap = {k: fh["api"][k] - fh["claude_ai"][k] for k in ["change", *PARTS, "check"]}
            gap.update({"A_before": fh["api"]["A_before"] - fh["claude_ai"]["A_before"],
                        "A_after": fh["api"]["A_after"] - fh["claude_ai"]["A_after"]})
            decomp.append({"regime": regime, "comparison": label, "measure": "Gap (API - Claude.ai)", **gap})
            gap_rows.append({"comparison": f"{label}\n({regime})", **gap})

            variants = [("main", MIN_CLASSIFIED), ("no minimum", 0)] if regime == "weekly" else [("main", 0)]
            for variant, min_n in variants:
                for plat in ["api", "claude_ai"]:
                    f = platform_frame(p, plat, before, after, pair_tasks(p, before, after, [plat]), min_n)
                    tests.append({"regime": regime, "comparison": label, "variant": variant,
                                  "measure": f"{PLATFORM_NAMES[plat]} automation",
                                  **summarize(f["automation_pct_change"], f["w"])})
                g = gap_frame(p, before, after, pair_tasks(p, before, after, ["api", "claude_ai"]), min_n)
                tests.append({"regime": regime, "comparison": label, "variant": variant,
                              "measure": "Same-task gap", **summarize(g["gap_change"], g["w"])})

    show("TASK FLOWS: continuing / new / dropped (automation = usage-weighted, classified %)",
         pd.DataFrame(flows).round(2))
    t = pd.DataFrame(tests)
    t["p_bonferroni"] = (t["p_value"] * t["p_value"].notna().sum()).clip(upper=1)
    show(f"TYPICAL-TASK TEST on all continuing tasks (H0: median change = 0; alpha = {ALPHA})",
         t[["regime", "comparison", "variant", "measure", "n_tasks", "weighted_mean_change",
            "weighted_mean_abs_change", "median_change", "rank_biserial", "W", "p_value",
            "reject_H0", "p_bonferroni"]])
    d = pd.DataFrame(decomp)
    show("EXACT DECOMPOSITION OF THE CHANGE (pp; within + between + cross + entry + exit = change)",
         d[["regime", "comparison", "measure", "A_before", "A_after", "change", *PARTS, "check"]].round(3))
    gap_rows = sorted(gap_rows, key=lambda r: "monthly" in r["comparison"])  # weekly first, order kept
    plot(pd.DataFrame(gap_rows))


if __name__ == "__main__":
    main()
