"""
Statistics for the content retro loop.

Welch's t-test (unequal variance), 95% confidence interval on the percentage
delta between two groups, seasonality detection, and a drift guard.

Everything here works on the Python standard library alone. scipy is used
*if available* for a more accurate p-value and t critical value, but a
pure-python fallback is always provided so fixture/dry-run paths never require
a heavy dependency.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

# scipy is optional. When it is missing we fall back to pure-python
# approximations (a t-CDF series + a t critical-value lookup).
try:  # pragma: no cover - import guard
    from scipy.stats import t as _scipy_t  # type: ignore
    from scipy.stats import ttest_ind as _scipy_ttest  # type: ignore

    _HAVE_SCIPY = True
except Exception:  # pragma: no cover - scipy not installed
    _scipy_t = None
    _scipy_ttest = None
    _HAVE_SCIPY = False


# ──────────────────────────────────────────────────────────────────────────
# Pure-python statistical primitives (used when scipy is absent)
# ──────────────────────────────────────────────────────────────────────────

def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs)


def _variance(xs: list[float]) -> float:
    """Sample variance (n-1 denominator)."""
    m = _mean(xs)
    return sum((x - m) ** 2 for x in xs) / (len(xs) - 1)


def _student_t_sf(t: float, df: float) -> float:
    """Survival function (1 - CDF) of Student's t at |t|, pure python.

    Uses the regularized incomplete beta function. Accurate to a few
    decimals for the df ranges we care about (small samples).
    """
    x = df / (df + t * t)
    # Two-tailed: P(|T| > |t|) = I_x(df/2, 1/2)
    return _betainc(df / 2.0, 0.5, x)


def _betainc(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta function I_x(a, b) via continued fraction."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbeta = math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b)
    front = math.exp(math.log(x) * a + math.log(1.0 - x) * b - lbeta) / a
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x)
    # Symmetry relation for better convergence
    return 1.0 - math.exp(
        math.log(x) * a + math.log(1.0 - x) * b - lbeta
    ) / b * _betacf(b, a, 1.0 - x)


def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function (Lentz's method)."""
    tiny = 1e-30
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, 200):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 3e-7:
            break
    return h


def _t_critical(df: float, confidence: float = 0.95) -> float:
    """Two-tailed t critical value, pure-python bisection on the t-SF."""
    target = (1.0 - confidence)  # two-tailed alpha
    lo, hi = 0.0, 1000.0
    for _ in range(100):
        mid = (lo + hi) / 2.0
        # _student_t_sf already returns the two-tailed tail probability
        if _student_t_sf(mid, df) > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


# ──────────────────────────────────────────────────────────────────────────
# Public API
# ──────────────────────────────────────────────────────────────────────────

def welch_ttest(group_a: list[float], group_b: list[float]) -> dict[str, Any]:
    """Welch's t-test (unequal variance) comparing two groups.

    Returns a dict with t_stat, p_value, significant (p < 0.05), ci_low,
    ci_high (95% CI on the percentage delta), mean_diff, and pct_diff.
    Degenerate inputs (n < 2 or zero variance in both groups) return a
    non-significant result rather than raising.
    """
    result: dict[str, Any] = {
        "t_stat": 0.0,
        "p_value": 1.0,
        "significant": False,
        "ci_low": 0.0,
        "ci_high": 0.0,
        "mean_diff": 0.0,
        "pct_diff": 0.0,
    }

    if len(group_a) < 2 or len(group_b) < 2:
        return result

    mean_a = _mean(group_a)
    mean_b = _mean(group_b)
    result["mean_diff"] = mean_a - mean_b
    result["pct_diff"] = (mean_a - mean_b) / max(abs(mean_b), 1e-9) * 100

    var_a = _variance(group_a)
    var_b = _variance(group_b)
    if var_a == 0 and var_b == 0:
        return result

    n_a, n_b = len(group_a), len(group_b)
    se = math.sqrt(var_a / n_a + var_b / n_b)
    if se == 0:
        return result

    t_stat = (mean_a - mean_b) / se

    # Welch-Satterthwaite degrees of freedom
    num = (var_a / n_a + var_b / n_b) ** 2
    denom_a = (var_a / n_a) ** 2 / (n_a - 1) if var_a > 0 else 0.0
    denom_b = (var_b / n_b) ** 2 / (n_b - 1) if var_b > 0 else 0.0
    denom = denom_a + denom_b
    df = num / denom if denom else (n_a + n_b - 2)

    if _HAVE_SCIPY:
        stat = _scipy_ttest(group_a, group_b, equal_var=False)
        t_stat = float(stat.statistic)
        p_value = float(stat.pvalue)
    else:
        p_value = _student_t_sf(abs(t_stat), df)

    if math.isnan(t_stat) or math.isnan(p_value):
        return result

    result["t_stat"] = round(t_stat, 4)
    result["p_value"] = round(p_value, 4)
    result["significant"] = p_value < 0.05

    ci_low, ci_high = confidence_interval_pct(group_a, group_b)
    result["ci_low"] = ci_low
    result["ci_high"] = ci_high

    return result


def confidence_interval_pct(
    group_a: list[float], group_b: list[float], confidence: float = 0.95
) -> tuple[float, float]:
    """95% CI on the percentage difference (mean_a - mean_b) / mean_b.

    Returns (ci_low, ci_high) as percentages. Pure python; uses scipy's t
    quantile when available, otherwise a bisection fallback.
    """
    if len(group_a) < 2 or len(group_b) < 2:
        return (0.0, 0.0)

    mean_a = _mean(group_a)
    mean_b = _mean(group_b)
    if abs(mean_b) < 1e-9:
        return (0.0, 0.0)

    n_a, n_b = len(group_a), len(group_b)
    var_a = _variance(group_a)
    var_b = _variance(group_b)
    se = math.sqrt(var_a / n_a + var_b / n_b)

    num = (var_a / n_a + var_b / n_b) ** 2
    denom_a = (var_a / n_a) ** 2 / (n_a - 1) if var_a > 0 else 0.0
    denom_b = (var_b / n_b) ** 2 / (n_b - 1) if var_b > 0 else 0.0
    denom = denom_a + denom_b
    if denom == 0:
        return (0.0, 0.0)
    df = num / denom

    if _HAVE_SCIPY:
        alpha = 1.0 - confidence
        t_crit = float(_scipy_t.ppf(1 - alpha / 2, df))
    else:
        t_crit = _t_critical(df, confidence)

    diff = mean_a - mean_b
    ci_low_abs = diff - t_crit * se
    ci_high_abs = diff + t_crit * se

    ci_low_pct = round(ci_low_abs / abs(mean_b) * 100, 1)
    ci_high_pct = round(ci_high_abs / abs(mean_b) * 100, 1)
    return (ci_low_pct, ci_high_pct)


def is_seasonal(
    entries: list[dict], date_field: str = "published_at", window_days: int = 14
) -> bool:
    """True if every entry falls inside one narrow time window (<= window_days).

    A pattern drawn entirely from a 2-week burst may be a seasonal artifact
    rather than a durable signal — flag it so the caller can discount it.
    """
    dates = []
    for e in entries:
        raw = e.get(date_field)
        if not raw:
            continue
        try:
            dates.append(datetime.fromisoformat(str(raw)[:19]))
        except (ValueError, TypeError):
            continue

    if len(dates) < 2:
        return False

    span = (max(dates) - min(dates)).days
    return span <= window_days


def check_drift(
    baseline: float, proposed: float, max_pct: float = 0.20
) -> dict[str, Any]:
    """Drift guard: is the proposed value within +/- max_pct of the baseline?

    Returns {"drift": bool, "shift_pct": float, "halt": bool}. When a learned
    default would move a threshold/value by more than max_pct in a single
    update, halt the write — that is usually noise or a data error, not a
    real shift.
    """
    if baseline == 0:
        return {"drift": False, "shift_pct": 0.0, "halt": False}
    shift = abs(proposed - baseline) / abs(baseline)
    drift = shift > max_pct
    return {
        "drift": drift,
        "shift_pct": round(shift * 100, 1),
        "halt": drift,
    }


def format_stat_summary(
    label: str,
    pct_diff: float,
    ci_low: float,
    ci_high: float,
    p_value: float,
    n: int,
) -> str:
    """Human-readable one-liner.

    Example: "Tuesday posts perform +23% better [CI: 8%-38%, p=0.02, n=14]"
    """
    return (
        f"{label} perform {pct_diff:+.0f}% better "
        f"[CI: {ci_low:.0f}%-{ci_high:.0f}%, p={p_value:.2f}, n={n}]"
    )


__all__ = [
    "welch_ttest",
    "confidence_interval_pct",
    "is_seasonal",
    "check_drift",
    "format_stat_summary",
]
