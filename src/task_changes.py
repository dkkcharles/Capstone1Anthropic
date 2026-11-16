"""
task_changes.py

Tracks what changed for the SAME tasks across releases, within each regime
(never across the 2026-06-26 method change), using the harmonized panel from
harmonize.py.

Step 1 (this script): a fixed subset. Only tasks present in EVERY period of
the regime are followed, so changes cannot come from tasks entering or
leaving the published data:
  weekly regime   Aug 2025 -> Nov 2025 -> Feb 2026
  monthly regime  Apr 2026 -> May 2026
Per platform, the subset is the tasks published on that platform in every
period; for the gap, the tasks published on BOTH platforms in every period.

Comparisons: each consecutive pair, plus Aug 2025 -> Feb 2026 (whole weekly
regime). For every task, change = later period - earlier period, in pp of
automation (classified definition) or of the API - Claude.ai gap.

  1. Spread of task-level changes: usage-weighted mean change, mean absolute
     change, and the share of tasks moving more than MOVE_PP. A small mean
     with a large absolute change means movements cancel out.
  2. Wilcoxon signed-rank test per comparison, alpha = 0.05, two-sided:
     H0: the median task-level change is 0.
  3. Contribution by SOC major group: weight x change, summed by group, so
     the groups add up to the usage-weighted mean change.
  4. Collaboration-pattern shifts: usage-weighted mean change in each of the
     five patterns, per platform.
  5. Top movers in the same-task gap, and a regression-to-the-mean check
     (correlation between a task's starting gap and its change).

Weights: the task's classified usage, usage x (1 - none / 100), averaged over
the two periods compared and renormalized within the subset. Monthly tasks
shown as 0.00% usage get 0.0025 (midpoint of the rounding interval), as in
regression.py and decomposition.py.

Noise: in the weekly regime, the main results keep only tasks with at least
MIN_CLASSIFIED classified records in every compared period on the relevant
platform(s); the unfiltered subset is reported as a check. The monthly
release publishes no counts.

Run from the repo root:  python src/harmonize.py  then  python src/task_changes.py
"""

from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from scipy.stats import wilcoxon, rankdata, spearmanr

from releases import DATA_DIR

PANEL = DATA_DIR / "processed" / "task_panel.csv"
OUT_DIR = Path("figures")
OUT_DIR.mkdir(exist_ok=True)
ALPHA = 0.05
MIN_CLASSIFIED = 30
MOVE_PP = 10
ROUNDED_ZERO_USAGE = 0.0025
PATTERNS = ["directive", "feedback_loop", "task_iteration", "learning", "validation"]
TOP_N = 8

INK, INK_MUTED, GRID = "#0b0b0b", "#52514e", "#e6e5e0"
API_COLOR, CAI_COLOR = "#2a78d6", "#eb6834"
PLATFORM_NAMES = {"api": "API", "claude_ai": "Claude.ai"}


def load_panel() -> pd.DataFrame:
    if not PANEL.exists():
        raise SystemExit(f"{PANEL} not found. Run `python src/harmonize.py` first.")
    p = pd.read_csv(PANEL)
    usage = p["usage"].where(p["usage"] > 0, ROUNDED_ZERO_USAGE)
    p["w"] = usage * (1 - p["none_pct"].fillna(0) / 100)
    return p


def regime_periods(p: pd.DataFrame) -> dict:
    out = {}
    for regime, g in p.groupby("regime"):
        out[regime] = g.drop_duplicates("period").sort_values("period_start")["period"].tolist()
    return out


def comparisons(periods: list) -> list:
    pairs = [(periods[i], periods[i + 1]) for i in range(len(periods) - 1)]
    if len(periods) > 2:
        pairs.append((periods[0], periods[-1]))
    return pairs


def balanced(p: pd.DataFrame, periods: list, platforms: list) -> pd.Index:
    """Tasks published on every listed platform in every listed period."""
    g = p[p["period"].isin(periods) & p["platform"].isin(platforms)]
    counts = g.groupby("task_key")[["period", "platform"]].apply(
        lambda x: len(set(zip(x["period"], x["platform"]))))
    return counts.index[counts == len(periods) * len(platforms)]


def platform_frame(p, platform, before, after, tasks, min_n=0):
    """One row per task: values in the two periods and the change."""
    g = p[(p["platform"] == platform) & p["task_key"].isin(tasks)]
    b = g[g["period"] == before].set_index("task_key")
    a = g[g["period"] == after].set_index("task_key")
    idx = b.index.intersection(a.index)
    if min_n:
        ok = (b["classified_n"] >= min_n) & (a["classified_n"] >= min_n)
        idx = idx.intersection(ok.index[ok.fillna(True)])
    f = pd.DataFrame({"major_group": a.loc[idx, "major_group"].fillna(b.loc[idx, "major_group"]),
                      "w": (b.loc[idx, "w"] + a.loc[idx, "w"]) / 2})
    for c in ["automation_pct"] + PATTERNS:
        f[f"{c}_before"] = b.loc[idx, c]
        f[f"{c}_after"] = a.loc[idx, c]
        f[f"{c}_change"] = a.loc[idx, c] - b.loc[idx, c]
    f["w"] = f["w"] / f["w"].sum()
    return f


def gap_frame(p, before, after, tasks, min_n=0):
    api = platform_frame(p, "api", before, after, tasks, min_n)
    cai = platform_frame(p, "claude_ai", before, after, tasks, min_n)
    idx = api.index.intersection(cai.index)
    f = pd.DataFrame({"major_group": api.loc[idx, "major_group"],
                      "w": api.loc[idx, "w"] + cai.loc[idx, "w"]})
    f["gap_before"] = api.loc[idx, "automation_pct_before"] - cai.loc[idx, "automation_pct_before"]
    f["gap_after"] = api.loc[idx, "automation_pct_after"] - cai.loc[idx, "automation_pct_after"]
    f["gap_change"] = f["gap_after"] - f["gap_before"]
    f["w"] = f["w"] / f["w"].sum()
    return f


def summarize(change: pd.Series, w: pd.Series) -> dict:
    nz = change[change != 0]
    ranks = rankdata(nz.abs())
    r_rb = (ranks[nz > 0].sum() - ranks[nz < 0].sum()) / ranks.sum() if len(nz) else np.nan
    test = wilcoxon(nz) if len(nz) else None
    return {
        "n_tasks": len(change),
        "weighted_mean_change": (change * w).sum(),
        "weighted_mean_abs_change": (change.abs() * w).sum(),
        "median_change": change.median(),
        f"pct_up_>{MOVE_PP}pp": (change > MOVE_PP).mean() * 100,
        f"pct_down_>{MOVE_PP}pp": (change < -MOVE_PP).mean() * 100,
        "rank_biserial": r_rb,
        "W": ranks[nz > 0].sum() if len(nz) else np.nan,
        "p_value": test.pvalue if test else np.nan,
        "reject_H0": (test.pvalue < ALPHA) if test else False,
    }


def show(title, frame, index=False):
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")
    print(frame.to_markdown(index=index, floatfmt=".3g"))


def main():
    p = load_panel()
    reg_periods = regime_periods(p)

    # Subset sizes.
    rows = []
    for regime, periods in reg_periods.items():
        for label, plats in [("API", ["api"]), ("Claude.ai", ["claude_ai"]),
                             ("both platforms", ["api", "claude_ai"])]:
            tasks = balanced(p, periods, plats)
            for per in periods:
                for plat in plats:
                    g = p[(p["period"] == per) & (p["platform"] == plat)]
                    rows.append({"regime": regime, "subset": label, "period": per,
                                 "platform": PLATFORM_NAMES[plat], "tasks_in_subset": len(tasks),
                                 "tasks_published": len(g),
                                 "usage_covered_%": g.loc[g["task_key"].isin(tasks), "usage"].sum()
                                 / g["usage"].sum() * 100})
    show("SUBSET: tasks present in every period of the regime", pd.DataFrame(rows).round(1))

    results, groups, pattern_rows, gap_frames = [], [], [], {}
    for regime, periods in reg_periods.items():
        tasks = {plat: balanced(p, periods, [plat]) for plat in ["api", "claude_ai"]}
        tasks["gap"] = balanced(p, periods, ["api", "claude_ai"])
        for before, after in comparisons(periods):
            label = f"{before} -> {after}"
            variants = [("main", MIN_CLASSIFIED if regime == "weekly" else 0)]
            if regime == "weekly":
                variants.append(("no minimum", 0))
            for variant, min_n in variants:
                for plat in ["api", "claude_ai"]:
                    f = platform_frame(p, plat, before, after, tasks[plat], min_n)
                    results.append({"regime": regime, "comparison": label, "variant": variant,
                                    "measure": f"{PLATFORM_NAMES[plat]} automation",
                                    **summarize(f["automation_pct_change"], f["w"])})
                    if variant == "main":
                        contrib = (f["w"] * f["automation_pct_change"]).groupby(f["major_group"].fillna("Unmatched")).sum()
                        groups.append(contrib.rename(f"{PLATFORM_NAMES[plat]} | {label}"))
                        pattern_rows.append({"regime": regime, "comparison": label,
                                             "platform": PLATFORM_NAMES[plat],
                                             **{c: (f["w"] * f[f"{c}_change"]).sum() for c in PATTERNS}})
                g = gap_frame(p, before, after, tasks["gap"], min_n)
                results.append({"regime": regime, "comparison": label, "variant": variant,
                                "measure": "Same-task gap (API - Claude.ai)",
                                **summarize(g["gap_change"], g["w"])})
                if variant == "main":
                    gap_frames[label] = g
                    contrib = (g["w"] * g["gap_change"]).groupby(g["major_group"].fillna("Unmatched")).sum()
                    groups.append(contrib.rename(f"Gap | {label}"))

    res = pd.DataFrame(results)
    res["p_bonferroni"] = (res["p_value"] * res["p_value"].notna().sum()).clip(upper=1)
    show(f"TASK-LEVEL CHANGES (pp). H0: median change = 0; Wilcoxon, alpha = {ALPHA}. "
         f"Weekly 'main' = tasks with >= {MIN_CLASSIFIED} classified records", res)

    show("PATTERN SHIFTS WITHIN TASKS (usage-weighted mean change, pp of classified)",
         pd.DataFrame(pattern_rows).round(2))

    contrib = pd.concat(groups, axis=1).fillna(0)
    order = contrib.abs().sum(axis=1).sort_values(ascending=False).index
    show("CONTRIBUTION BY SOC MAJOR GROUP (pp; columns sum to the weighted mean change)",
         contrib.loc[order].round(2), index=True)

    for label, g in gap_frames.items():
        rho, pval = spearmanr(g["gap_before"], g["gap_change"])
        print(f"\nRegression-to-the-mean check, {label}: Spearman rho(starting gap, change) = "
              f"{rho:.2f} (p = {pval:.2g}, n = {len(g)})")
    for label in [l for l in gap_frames if "2025-08-04" in l and "2026-02-05" in l] + \
                 [l for l in gap_frames if "2026-04" in l]:
        g = gap_frames[label]
        big = g[g["w"] >= g["w"].quantile(0.5)]  # top half by usage, to avoid tiny noisy tasks
        cols = ["major_group", "gap_before", "gap_after", "gap_change", "w"]
        show(f"TOP MOVERS, gap widened, {label} (top half of tasks by usage)",
             big.nlargest(TOP_N, "gap_change")[cols].round(2), index=True)
        show(f"TOP MOVERS, gap narrowed, {label} (top half of tasks by usage)",
             big.nsmallest(TOP_N, "gap_change")[cols].round(2), index=True)

    plot(p, reg_periods)


def plot(p, reg_periods):
    weekly, monthly = reg_periods["weekly"], reg_periods["monthly"]
    pairs = [("weekly", weekly[0], weekly[-1]), ("monthly", monthly[0], monthly[-1])]
    fig, axes = plt.subplots(2, 2, figsize=(10, 9), sharex=True, sharey=True)
    for row, plat in enumerate(["api", "claude_ai"]):
        for col, (regime, before, after) in enumerate(pairs):
            ax = axes[row, col]
            tasks = balanced(p, reg_periods[regime], [plat])
            f = platform_frame(p, plat, before, after, tasks, MIN_CLASSIFIED if regime == "weekly" else 0)
            ax.scatter(f["automation_pct_before"], f["automation_pct_after"], s=f["w"] * 4000 + 3,
                       color=API_COLOR if plat == "api" else CAI_COLOR, alpha=0.35,
                       edgecolor="white", linewidth=0.4)
            ax.plot([0, 100], [0, 100], color=INK_MUTED, linestyle="--", linewidth=1)
            ax.set_title(f"{PLATFORM_NAMES[plat]}: {before} -> {after}\n(n = {len(f):,} tasks)", fontsize=9)
            ax.set_xlim(0, 100)
            ax.set_ylim(0, 100)
            ax.grid(color=GRID)
            ax.set_axisbelow(True)
            ax.spines[["top", "right"]].set_visible(False)
            if row == 1:
                ax.set_xlabel(f"Automation in {before} (%)")
            if col == 0:
                ax.set_ylabel("Automation in later period (%)")
    fig.suptitle("Same tasks, before vs. after, within each regime "
                 "(point size = usage; dashed = no change)", color=INK)
    plt.tight_layout()
    fig.savefig(OUT_DIR / "task_changes_scatter.png", dpi=150)
    plt.close(fig)
    print("\nSaved figures/task_changes_scatter.png")


if __name__ == "__main__":
    main()
