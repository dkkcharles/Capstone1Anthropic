"""
robustness_logit.py

Robustness check for the regression in regression.py (NOTES.md §10). The
outcome, a task's automation share, is bounded between 0 and 100 and many
weekly tasks sit exactly at 0 or 100, which a linear model can handle badly
(predictions outside the bounds, effects forced to be equal near the bounds
and in the middle). A fractional logit (Papke & Wooldridge 1996: a binomial
quasi-likelihood GLM with a logit link on the share, here y = automation/100)
respects the bounds. If its average marginal effects (AMEs, in pp) agree with
the linear coefficients in sign, size and significance, §10 stands.

regression.py is not changed; its sample construction and helpers are
imported, so both versions use identical data, weights and clustering.

  Model 1  The linear model has a fixed effect per task x period, each with
           exactly two rows, so its estimate is the usage-weighted mean of
           the per-task API - Claude.ai differences. That imposes no
           functional form, so the bound cannot distort it. Check: a
           saturated fractional logit (API x period + period) on the same
           sample must give the same AMEs.

  Model 2  Same specification as the linear Model 2 (standardized task
           characteristics + major group + period, per platform x regime),
           estimated as a fractional logit. Compared: linear coefficient vs.
           logit AME (pp per 1 SD).

  Model 3  A logit cannot absorb thousands of two-row task fixed effects
           (tasks at 100% on both platforms push their effect to infinity,
           and the incidental-parameters bias is severe). But every shared
           task appears once on each platform with the same weight, so the
           API indicator is uncorrelated with task effects by design. The
           check is therefore a pooled model: API, API x characteristics,
           the characteristics themselves, major group and period. It is
           run both as linear WLS (isolates the effect of dropping the fixed
           effects) and as a fractional logit (isolates the functional form).
           Logit effects are computed on the pp scale:
             gap at an average task = weighted mean over task pairs of
                                      p(API) - p(Claude.ai)
             change in gap per 1 SD = weighted mean derivative of that gap
                                      with respect to the characteristic.

AMEs are usage-weighted averages over the estimation sample (the same weights
as the linear model). Standard errors of AMEs use the delta method with the
task-clustered covariance matrix. alpha = 0.05, two-sided, as in §10.

Run from the repo root:  python src/harmonize.py  then  python src/robustness_logit.py
"""

import warnings
import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy.stats import norm

from regression import (
    load_panel, model1, model2, model3, coef_table, pair_weight, standardize, wls,
    PREDICTORS, ALPHA,
)

warnings.filterwarnings("ignore", message=".*non-integer.*")  # expected for fractional outcomes
# statsmodels warns that clustered errors are "not fully supported with var_weights".
# Checked: in Model 1 (saturated) the logit AME intervals reproduce the linear
# fixed-effects intervals to two decimals, so the clustered errors are usable.
warnings.filterwarnings("ignore", message=".*cov_type not fully supported with var_weights.*")
Z = norm.ppf(1 - ALPHA / 2)


def frac_logit(y, X, w, clusters):
    """Fractional logit: binomial quasi-likelihood GLM, logit link, task-clustered errors."""
    groups = pd.factorize(clusters)[0]
    return sm.GLM(y / 100, X, family=sm.families.Binomial(), var_weights=w).fit(
        cov_type="cluster", cov_kwds={"groups": groups})


def delta(f, fit) -> tuple:
    """Value and delta-method standard error of a scalar function of the parameters."""
    b = fit.params.values.astype(float)
    V = fit.cov_params().values
    value = f(b)
    grad = np.zeros_like(b)
    for j in range(len(b)):
        h = 1e-6 * max(1.0, abs(b[j]))
        up, dn = b.copy(), b.copy()
        up[j] += h
        dn[j] -= h
        grad[j] = (f(up) - f(dn)) / (2 * h)
    return value, float(np.sqrt(grad @ V @ grad))


def effect_row(name, value, se):
    p = 2 * (1 - norm.cdf(abs(value / se)))
    return {"term": name, "coef": value, "se": se, "ci_low": value - Z * se,
            "ci_high": value + Z * se, "p": p, "reject_H0": p < ALPHA}


def sigmoid(x):
    return 1 / (1 + np.exp(-x))


def compare(linear: pd.DataFrame, logit: pd.DataFrame, extra: pd.DataFrame = None) -> pd.DataFrame:
    out = pd.DataFrame({
        "linear": linear["coef"], "linear_reject": linear["reject_H0"],
        "logit_AME": logit["coef"], "logit_CI": [f"{a:.2f} to {b:.2f}" for a, b in zip(logit["ci_low"], logit["ci_high"])],
        "logit_reject": logit["reject_H0"],
    })
    if extra is not None:
        out.insert(2, "linear_pooled", extra["coef"])
        out.insert(3, "linear_pooled_reject", extra["reject_H0"])
    out["same_sign"] = np.sign(out["linear"]) == np.sign(out["logit_AME"])
    out["same_decision"] = out["linear_reject"] == out["logit_reject"]
    return out


def show(title, frame, index=True):
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")
    print(frame.to_markdown(index=index, floatfmt=".3g"))


# ---- Model 1 ---------------------------------------------------------------

def check_model1(p):
    fit_lin, periods, d = model1(p)
    lin = coef_table(fit_lin)
    lin.index = [i[4:-1] for i in lin.index]

    X = pd.DataFrame({"const": 1.0}, index=d.index)
    for per in periods[1:]:
        X[f"period[{per}]"] = (d["period"] == per).astype(float)
    for per in periods:
        X[f"api[{per}]"] = d["api"] * (d["period"] == per)
    fit = frac_logit(d["automation_pct"], X, d["w"], d["task_key"])

    rows = []
    cols = list(X.columns)
    for per in periods:
        sub = d["period"] == per
        x1, x0 = X[sub].copy(), X[sub].copy()
        x1[f"api[{per}]"], x0[f"api[{per}]"] = 1.0, 0.0
        w = d.loc[sub, "w"].values
        A1, A0 = x1[cols].values, x0[cols].values

        def f(b, A1=A1, A0=A0, w=w):
            return np.average(sigmoid(A1 @ b) - sigmoid(A0 @ b), weights=w) * 100

        rows.append(effect_row(per, *delta(f, fit)))
    logit = pd.DataFrame(rows).set_index("term")
    show("MODEL 1: same-task gap (pp). Linear FE coefficient vs. saturated fractional-logit AME",
         compare(lin, logit))


# ---- Model 2 ---------------------------------------------------------------

def check_model2(p):
    cols = list(PREDICTORS)
    summary = []
    for regime in ["weekly", "monthly"]:
        for platform in ["api", "claude_ai"]:
            fit_lin, d = model2(p, platform, regime)
            lin = coef_table(fit_lin, PREDICTORS).loc[list(PREDICTORS.values())]
            X = fit_lin.model.exog
            Xdf = pd.DataFrame(X, columns=fit_lin.model.exog_names, index=d.index)
            fit = frac_logit(d["automation_pct"], Xdf, d["usage_w"], d["task_key"])
            w = d["usage_w"].values
            A = Xdf.values
            rows = []
            for c in cols:
                k = list(Xdf.columns).index(c)

                def f(b, k=k):
                    pr = sigmoid(A @ b)
                    return np.average(b[k] * pr * (1 - pr), weights=w) * 100

                rows.append(effect_row(PREDICTORS[c], *delta(f, fit)))
            logit = pd.DataFrame(rows).set_index("term")
            comp = compare(lin, logit)
            show(f"MODEL 2: automation level, {platform}, {regime} (pp per 1 SD; n = {len(d):,})", comp)
            summary.append({"model": f"Model 2 {platform} {regime}", "terms": len(comp),
                            "same_sign": int(comp["same_sign"].sum()),
                            "same_decision": int(comp["same_decision"].sum())})
    return summary


# ---- Model 3 ---------------------------------------------------------------

def check_model3(p):
    cols = list(PREDICTORS)
    summary = []
    for regime in ["weekly", "monthly"]:
        fit_fe, d, names = model3(p, regime)
        lin_fe = coef_table(fit_fe, names)

        # Pooled design: API, API x characteristics, characteristics, period, major group.
        X = pd.concat([
            pd.DataFrame({"const": 1.0, "api": d["api"]}, index=d.index),
            d[[f"api_x_{c}" for c in cols]],
            d[cols],
            pd.get_dummies(d["period"], prefix="period", drop_first=True, dtype=float),
            pd.get_dummies(d["major_group"].fillna("Unmatched"), prefix="mg", drop_first=True, dtype=float),
        ], axis=1)
        fit_pool = wls(d["automation_pct"], X, d["w"], d["task_key"])
        fit = frac_logit(d["automation_pct"], X, d["w"], d["task_key"])

        # Evaluate on one row per task pair (the Claude.ai row), with pair weights.
        base = X[d["api"] == 0].copy()
        w = d.loc[base.index, "w"].values
        icol = {c: list(X.columns).index(f"api_x_{c}") for c in cols}
        xcol = {c: list(X.columns).index(c) for c in cols}
        api_col = list(X.columns).index("api")
        B0 = base.values

        def gap_vec(b, shift=None, h=0.0):
            A0 = B0.copy()
            if shift is not None:
                A0[:, xcol[shift]] += h
            A1 = A0.copy()
            A1[:, api_col] = 1.0
            for c in cols:
                A1[:, icol[c]] = A0[:, xcol[c]]
            return sigmoid(A1 @ b) - sigmoid(A0 @ b)

        def lin_gap_vec(b, shift=None, h=0.0):
            A0 = B0.copy()
            if shift is not None:
                A0[:, xcol[shift]] += h
            A1 = A0.copy()
            A1[:, api_col] = 1.0
            for c in cols:
                A1[:, icol[c]] = A0[:, xcol[c]]
            return (A1 @ b) - (A0 @ b)

        rows_logit, rows_pool = [], []
        f_gap = lambda b: np.average(gap_vec(b), weights=w) * 100
        rows_logit.append(effect_row("API gap at an average task", *delta(f_gap, fit)))
        f_gap_lin = lambda b: np.average(lin_gap_vec(b), weights=w)
        rows_pool.append(effect_row("API gap at an average task", *delta(f_gap_lin, fit_pool)))
        h = 1e-3
        for c in cols:
            f = lambda b, c=c: np.average((gap_vec(b, c, h) - gap_vec(b, c, -h)) / (2 * h), weights=w) * 100
            rows_logit.append(effect_row(f"API x {PREDICTORS[c]}", *delta(f, fit)))
            rows_pool.append(effect_row(f"API x {PREDICTORS[c]}", fit_pool.params[f"api_x_{c}"],
                                        fit_pool.bse[f"api_x_{c}"]))
        logit = pd.DataFrame(rows_logit).set_index("term")
        pool = pd.DataFrame(rows_pool).set_index("term")

        # Linear FE: gap "at an average task" is gamma at standardized X = 0; report it as in §10.
        comp = compare(lin_fe, logit, extra=pool)
        show(f"MODEL 3: size of the same-task gap, {regime} (pp; n = {len(d):,} rows). "
             f"linear = §10 fixed-effects model; linear_pooled = same pooled design as the logit", comp)
        summary.append({"model": f"Model 3 {regime}", "terms": len(comp),
                        "same_sign": int(comp["same_sign"].sum()),
                        "same_decision": int(comp["same_decision"].sum())})
    return summary


def main():
    p = load_panel()
    check_model1(p)
    summary = check_model2(p) + check_model3(p)
    show("SUMMARY: agreement between the linear model and the fractional logit",
         pd.DataFrame(summary), index=False)


if __name__ == "__main__":
    main()
