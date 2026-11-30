"""
robustness_data.py

Data-choice robustness checks, run after the fractional logit
(robustness_logit.py, NOTES.md §14) confirmed the regression's functional
form. Each check changes one data choice and re-runs the main analyses;
regression.py and decomposition.py are not changed, their functions are
imported and applied to a modified copy of the harmonized panel.

  Baseline       The panel as used in §10-§11 (reproduces them, as a check).
  No coding      Drop every task in the Computer and Mathematical major group.
                 Coding is the area Claude Code affects, and Claude Code is in
                 the API data of the weekly releases but not the monthly one,
                 so it is the most likely single source of a spurious gap.
  Validation     automation = directive + feedback loop + validation. In the
  = automation   main definition validation (the user asks Claude to check
                 their work) counts as augmentation; it is arguably closer to
                 delegation. The five patterns sum to 100, so the classified
                 denominator is unchanged.
  Occupation     Aggregate tasks into SOC major groups (22 groups) and repeat
  groups         Model 1 and the decomposition on group x platform x period
                 rows. This removes reliance on matching individual task
                 statements across platforms and on small, noisy tasks.
                 Group automation = classified-usage-weighted mean of its
                 published tasks. Tasks with no major group are excluded.
                 Models 2-3 are not run at this level (too few rows).

Re-run for each check (alpha = 0.05):
  Model 1         same-task gap per period + Wald tests within each regime
  Decomposition   behavior / task mix / one-platform-only (Shapley average)
  Model 2         automation level on task characteristics (not for groups)
  Model 3         gap on task characteristics (not for groups)

Run from the repo root:  python src/harmonize.py  then  python src/robustness_data.py
"""

from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

from regression import load_panel, model1, model2, model3, coef_table, gap_change_tests, PREDICTORS, ALPHA
from decomposition import wide, decompose

CODING = "Computer and Mathematical"
ROUNDED_ZERO_USAGE = 0.0025
OUT_DIR = Path("figures")
OUT_DIR.mkdir(exist_ok=True)
INK, INK_MUTED, GRID = "#0b0b0b", "#52514e", "#e6e5e0"
# Baseline in neutral ink (the reference); checks in the project's series colors,
# each with its own marker so identity never rests on color alone.
STYLES = {"Baseline": (INK_MUTED, "o"), "No coding": ("#2a78d6", "s"),
          "Validation = automation": ("#eb6834", "^"), "Occupation groups": ("#1baf7a", "D")}
SHORT = {"2025-08-04 (1 wk)": "Aug 2025", "2025-11-13 (1 wk)": "Nov 2025",
         "2026-02-05 (1 wk)": "Feb 2026", "2026-04": "Apr 2026", "2026-05": "May 2026"}


def plot(m1: dict):
    periods = list(m1["Baseline"].index)
    x = np.arange(len(periods))
    offsets = dict(zip(STYLES, [-0.24, -0.08, 0.08, 0.24]))
    fig, ax = plt.subplots(figsize=(9, 4.8))
    for name, t in m1.items():
        color, marker = STYLES[name]
        t = t.loc[periods]
        ax.errorbar(x + offsets[name], t["coef"], yerr=[t["coef"] - t["ci_low"], t["ci_high"] - t["coef"]],
                    fmt=marker, color=color, markersize=7, capsize=3, linewidth=1.5,
                    markeredgecolor="white", markeredgewidth=1, label=name)
    ax.axvline(2.5, color=INK_MUTED, linestyle="--", linewidth=1)
    ax.text(2.45, 53, "method change", ha="right", fontsize=8, color=INK_MUTED)
    ax.set_xticks(x, [SHORT.get(p, p) for p in periods])
    ax.set_ylim(0, 56)
    ax.set_ylabel("Same-task gap, API minus Claude.ai (pp)")
    ax.set_title("Same-task automation gap under each robustness check (95% CI)")
    ax.legend(frameon=False, fontsize=8, loc="lower center", ncol=4)
    ax.grid(axis="y", color=GRID)
    ax.set_axisbelow(True)
    ax.spines[["top", "right"]].set_visible(False)
    plt.tight_layout()
    fig.savefig(OUT_DIR / "robustness_gap.png", dpi=150)
    plt.close(fig)
    print("\nSaved figures/robustness_gap.png")


def show(title, frame, index=True):
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")
    print(frame.to_markdown(index=index, floatfmt=".3g"))


def refresh_pairs(p: pd.DataFrame) -> pd.DataFrame:
    """Recompute on_both_platforms after rows are removed."""
    p = p.copy()
    p["on_both_platforms"] = p.groupby(["task_key", "period"])["platform"].transform("nunique") == 2
    return p


def classified_weight(p: pd.DataFrame) -> pd.Series:
    """Same weight as decomposition.py: usage x (1 - none / 100), 0.00 -> 0.0025."""
    usage = p["usage"].where(p["usage"] > 0, ROUNDED_ZERO_USAGE)
    return usage * (1 - p["none_pct"].fillna(0) / 100)


# ---- Variants ----------------------------------------------------------

def no_coding(p):
    return refresh_pairs(p[p["major_group"] != CODING])


def validation_as_automation(p):
    p = p.copy()
    p["automation_pct"] = p["automation_pct"] + p["validation"]
    return p


def occupation_groups(p):
    """Collapse to major group x platform x period, in the column layout model1 expects."""
    d = p.dropna(subset=["major_group", "automation_pct"]).copy()
    d["cw"] = classified_weight(d)
    d["cwa"] = d["cw"] * d["automation_pct"]
    d["cwnone"] = d["usage_w"] * d["none_pct"].fillna(0)
    g = d.groupby(["regime", "period", "period_start", "platform", "major_group"], as_index=False).agg(
        usage=("usage_w", "sum"), cw=("cw", "sum"), cwa=("cwa", "sum"), cwnone=("cwnone", "sum"),
        n_tasks=("task_key", "nunique"))
    g["automation_pct"] = g["cwa"] / g["cw"]
    g["none_pct"] = g["cwnone"] / g["usage"]
    g["task_key"] = g["major_group"]           # the "task" is now the group
    g["group"] = g["task_key"] + " | " + g["period"]
    g["usage_w"] = g["usage"]
    g["api"] = (g["platform"] == "api").astype(float)
    g["classified_n"] = np.nan
    return refresh_pairs(g)


# ---- Analyses ----------------------------------------------------------

def run_model1(p):
    fit, periods, d = model1(p)
    regimes = {r: d.loc[d["regime"] == r].drop_duplicates("period").sort_values("period_start")["period"].tolist()
               for r in ["weekly", "monthly"]}
    t = coef_table(fit)
    t.index = [i[4:-1] for i in t.index]
    t["n_units"] = [d.loc[d["period"] == per, "task_key"].nunique() for per in t.index]
    tests = gap_change_tests(fit, periods, regimes)
    return t, tests


def run_decomposition(p, group_level=False):
    p = p.copy()
    if not group_level:
        p["w"] = classified_weight(p)
    else:
        p["w"] = p["cw"]
    rows = []
    for per, g in p.sort_values("period_start").groupby("period", sort=False):
        d = decompose(wide(g))
        rows.append({"period": per, "gap": d["gap"], "behavior": d["behavior"], "mix": d["mix"],
                     "unshared": d["unshared"], "behavior_%": d["behavior"] / d["gap"] * 100,
                     "mix_%": d["mix"] / d["gap"] * 100, "unshared_%": d["unshared"] / d["gap"] * 100,
                     "n_shared": d["n_shared"]})
    return pd.DataFrame(rows).set_index("period")


def run_model2(p):
    out = {}
    for regime in ["weekly", "monthly"]:
        for platform in ["api", "claude_ai"]:
            fit, d = model2(p, platform, regime)
            out[(platform, regime)] = coef_table(fit, PREDICTORS).loc[list(PREDICTORS.values())]
    return out


def run_model3(p):
    out = {}
    for regime in ["weekly", "monthly"]:
        fit, d, names = model3(p, regime)
        out[regime] = coef_table(fit, names)
    return out


def star(row):
    return f"{row['coef']:+.2f}{'*' if row['reject_H0'] else ''}"


# ---- Main --------------------------------------------------------------

def main():
    base = load_panel()
    variants = {
        "Baseline": base,
        "No coding": no_coding(base),
        "Validation = automation": validation_as_automation(base),
    }
    groups = occupation_groups(base)

    # Coverage of each modification.
    cov = []
    for (per, plat), g in base.sort_values("period_start").groupby(["period", "platform"], sort=False):
        w = classified_weight(g)
        cov.append({"period": per, "platform": plat,
                    "coding_usage_%": w[g["major_group"] == CODING].sum() / w.sum() * 100,
                    "no_major_group_usage_%": w[g["major_group"].isna()].sum() / w.sum() * 100,
                    "validation_mean_%": np.average(g["validation"], weights=w),
                    "automation_main_%": np.average(g["automation_pct"], weights=w)})
    show("COVERAGE: classified usage removed / moved by each check (%)", pd.DataFrame(cov), index=False)

    m1, tests, dec, m2, m3 = {}, {}, {}, {}, {}
    for name, p in variants.items():
        m1[name], tests[name] = run_model1(p)
        dec[name] = run_decomposition(p)
        m2[name] = run_model2(p)
        m3[name] = run_model3(p)
    m1["Occupation groups"], tests["Occupation groups"] = run_model1(groups)
    dec["Occupation groups"] = run_decomposition(groups, group_level=True)

    # Model 1
    periods = m1["Baseline"].index
    show("MODEL 1: same-task gap per period (pp; * = reject H0: gap = 0)",
         pd.DataFrame({name: [star(t.loc[per]) for per in periods] for name, t in m1.items()}, index=periods))
    show("MODEL 1: 95% CI and number of units (tasks, or groups)",
         pd.DataFrame({name: [f"{t.loc[per, 'ci_low']:.1f} to {t.loc[per, 'ci_high']:.1f} (n={t.loc[per, 'n_units']})"
                              for per in periods] for name, t in m1.items()}, index=periods))
    rows = []
    for name, t in tests.items():
        for _, r in t.iterrows():
            rows.append({"check": name, "H0": r["H0"], "statistic": r["statistic"], "p": r["p"],
                         "reject_H0": r["reject_H0"], "difference_pp": r.get("difference_pp", np.nan)})
    show("MODEL 1: has the gap changed? (Wald tests)", pd.DataFrame(rows), index=False)
    rng = []
    for name, t in m1.items():
        wk, mo = t["coef"].iloc[:3], t["coef"].iloc[3:]
        rng.append({"check": name, "weekly range (max - min)": wk.max() - wk.min(),
                    "monthly range (max - min)": mo.max() - mo.min(),
                    "monthly mean - weekly mean": mo.mean() - wk.mean()})
    show("MODEL 1: size of movements in the gap (pp)", pd.DataFrame(rng), index=False)

    # Decomposition
    for name, d in dec.items():
        show(f"DECOMPOSITION, {name} (pp; Shapley average)", d.round(2))

    # Model 2
    for name in variants:
        show(f"MODEL 2, {name}: automation level (pp per 1 SD; * = reject H0)",
             pd.DataFrame({f"{pl} {rg}": [star(r) for _, r in t.iterrows()] for (pl, rg), t in m2[name].items()},
                          index=list(PREDICTORS.values())))

    # Model 3
    terms = m3["Baseline"]["weekly"].index
    show("MODEL 3: size of the same-task gap (pp; * = reject H0)",
         pd.DataFrame({f"{name}, {rg}": [star(m3[name][rg].loc[k]) for k in terms]
                       for name in variants for rg in ["weekly", "monthly"]}, index=terms))

    # Pre-set conclusions, checked per variant.
    summary = []
    for name in m1:
        t = m1[name]
        c = {"check": name,
             "C1 gap > 0 and significant in every period": bool((t["coef"] > 0).all() and t["reject_H0"].all()),
             "C2 gap moves < 3 pp within each regime": bool(
                 (t["coef"].iloc[:3].max() - t["coef"].iloc[:3].min() < 3)
                 and (t["coef"].iloc[3:].max() - t["coef"].iloc[3:].min() < 3)),
             "C3 behavior > 50% of gap in every period": bool((dec[name]["behavior_%"] > 50).all())}
        if name in m2:
            ok4 = all(m3[name][rg].loc[f"API x {PREDICTORS[k]}", "coef"] > 0
                      and m3[name][rg].loc[f"API x {PREDICTORS[k]}", "reject_H0"]
                      for rg in ["weekly", "monthly"] for k in ["human_only_ability_pct", "log_human_only_time"])
            work = all(t2.loc[PREDICTORS["use_case_work_pct"], "coef"] > 0
                       and t2.loc[PREDICTORS["use_case_work_pct"], "reject_H0"] for t2 in m2[name].values())
            hwa = all(t2.loc[PREDICTORS["log_human_with_ai_time"], "coef"] < 0
                      and t2.loc[PREDICTORS["log_human_with_ai_time"], "reject_H0"] for t2 in m2[name].values())
            c["C4 work use (+), human-with-AI time (-) on both platforms, both regimes"] = work and hwa
            c["C5 human-only ability and time widen the gap in both regimes"] = ok4
        summary.append(c)
    show("SUMMARY: do the conclusions of §10-§11 hold? (criteria set before running)",
         pd.DataFrame(summary), index=False)
    plot(m1)


if __name__ == "__main__":
    main()
