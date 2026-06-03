#!/usr/bin/env python3
"""
Content Retro Loop — measure, learn, update defaults.

The closing step of a publish -> measure -> learn cycle:

  1. Load a content log (each entry carries 30-day performance + a quality retro).
  2. Grade every measured piece as winner / average / underperformer.
  3. Extract winner patterns across persona, word-count bucket, and publish day.
  4. Test each candidate pattern for BOTH practical significance (delta >= 15%)
     and statistical significance (Welch's t-test, p < 0.05), with a 95% CI and
     a seasonality flag.
  5. Apply a drift guard (reject single-update shifts > 20% off the baseline).
  6. Write a learned-defaults JSON and a marketing-style "Learned Defaults"
     markdown block.

LLM analysis of *why* a piece won is OPTIONAL. If an API key is present in the
environment (CONTENT_RETRO_LLM_KEY / OPENAI_API_KEY / ANTHROPIC_API_KEY) the
loop can be extended to call it, but the default path is a deterministic
heuristic summary so the whole thing runs on the Python standard library alone.

Usage:
  python -m content_retro.loop --log fixtures/content_log.json --out-dir out
  python -m content_retro.loop --log fixtures/content_log.json --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from content_retro.stats import (
    check_drift,
    is_seasonal,
    welch_ttest,
)

# ── Winner thresholds (web/SEO content) ────────────────────────────────────
WIN_POSITION = 5        # GSC average position <= 5
WIN_CTR = 0.05          # click-through rate >= 5%
WIN_TIME_ON_PAGE = 90   # GA4 avg session duration >= 90s

# ── Pattern-acceptance thresholds ──────────────────────────────────────────
MIN_N = 5               # need at least 5 measured pieces overall
MIN_GROUP_N = 3         # need at least 3 per group value to compare
MIN_DELTA = 0.15        # practical significance: 15% above runner-up
P_VALUE_THRESHOLD = 0.05
DRIFT_MAX_PCT = 0.20    # halt any learned default that shifts > 20% off baseline

# Word-count buckets (proxy used when a true word count is absent)
WC_SHORT_MAX = 800
WC_MID_MAX = 1600


# ──────────────────────────────────────────────────────────────────────────
# Load + grade
# ──────────────────────────────────────────────────────────────────────────

def load_log(log_path: str) -> list[dict]:
    """Load the content log JSON (a list of entries)."""
    p = Path(log_path)
    if not p.exists():
        return []
    return json.loads(p.read_text(encoding="utf-8"))


def is_measured(entry: dict) -> bool:
    """Has this piece been graded with 30-day performance data?"""
    return bool(entry.get("performance_30d"))


def grade(entry: dict) -> str:
    """Grade an entry as 'winner', 'underperformer', or 'average'.

    A winner clears all three bars (position, CTR, time on page). An
    underperformer is in the bottom band on every bar. Everything else is
    average.
    """
    perf = entry.get("performance_30d")
    if not perf:
        return "ungraded"

    gsc = perf.get("gsc", {})
    ga4 = perf.get("ga4", {})
    position = gsc.get("position")
    ctr = gsc.get("ctr", 0) or 0
    duration = ga4.get("avg_session_duration", 0) or 0

    if (
        position is not None
        and position <= WIN_POSITION
        and ctr >= WIN_CTR
        and duration >= WIN_TIME_ON_PAGE
    ):
        return "winner"

    # Underperformer: weak on all three
    if (
        (position is None or position > 15)
        and ctr < 0.02
        and duration < 45
    ):
        return "underperformer"

    return "average"


def is_winner(entry: dict) -> bool:
    return grade(entry) == "winner"


def get_metric(entry: dict) -> float | None:
    """Single composite engagement signal: CTR scaled by dwell time.

    metric = CTR * (1 + session_duration / 300)
    """
    perf = entry.get("performance_30d")
    if not perf:
        return None
    gsc = perf.get("gsc", {})
    ga4 = perf.get("ga4", {})
    ctr = gsc.get("ctr", 0) or 0
    duration = ga4.get("avg_session_duration", 0) or 0
    if ctr == 0 and duration == 0:
        return None
    return ctr * (1 + duration / 300)


def word_count_bucket(entry: dict) -> str:
    """Bucket a piece by word count (short / mid / long)."""
    wc = entry.get("word_count")
    if not wc:
        # Rough proxy from title length when word_count is missing.
        wc = len((entry.get("title") or "").split()) * 100
    if wc < WC_SHORT_MAX:
        return "short"
    if wc <= WC_MID_MAX:
        return "mid"
    return "long"


def publish_day(entry: dict) -> str | None:
    raw = entry.get("published_at")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw)[:19]).strftime("%A")
    except (ValueError, TypeError):
        return None


# ──────────────────────────────────────────────────────────────────────────
# Pattern extraction + significance testing
# ──────────────────────────────────────────────────────────────────────────

def _rank_groups(
    groups: dict[str, list[float]], entries_by_group: dict[str, list[dict]]
) -> dict[str, Any] | None:
    """Compare the top group against the runner-up with all guardrails.

    Returns a result dict only when the best group clears practical (delta),
    statistical (p), and drift guardrails. Otherwise None.
    """
    qualified = {k: v for k, v in groups.items() if len(v) >= MIN_GROUP_N}
    if len(qualified) < 2:
        return None

    ranked = sorted(
        qualified.items(), key=lambda kv: sum(kv[1]) / len(kv[1]), reverse=True
    )
    best_key, best_scores = ranked[0]
    second_key, second_scores = ranked[1]

    best_avg = sum(best_scores) / len(best_scores)
    second_avg = sum(second_scores) / len(second_scores)
    delta = (best_avg - second_avg) / max(second_avg, 1e-4)

    if delta < MIN_DELTA:
        return None

    stat = welch_ttest(best_scores, second_scores)
    if not (stat["significant"] and stat["p_value"] < P_VALUE_THRESHOLD):
        return None

    return {
        "value": best_key,
        "runner_up": second_key,
        "avg_metric": round(best_avg, 4),
        "delta_pct": round(delta * 100, 1),
        "n": len(best_scores),
        "p_value": stat["p_value"],
        "ci_low": stat["ci_low"],
        "ci_high": stat["ci_high"],
        "seasonal_flag": is_seasonal(entries_by_group[best_key]),
    }


def analyze_patterns(entries: list[dict]) -> dict[str, Any]:
    """Extract statistically + practically significant winner patterns."""
    measured = [e for e in entries if get_metric(e) is not None]
    if len(measured) < MIN_N:
        return {"insufficient_data": True, "n": len(measured), "required": MIN_N}

    patterns: dict[str, Any] = {}

    # ── Best persona by site ────────────────────────────────────────────────
    persona_scores: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    persona_entries: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for e in measured:
        site = e.get("site")
        persona = e.get("persona")
        m = get_metric(e)
        if site and persona and m is not None:
            persona_scores[site][persona].append(m)
            persona_entries[site][persona].append(e)

    best_persona_by_site = {}
    for site in persona_scores:
        res = _rank_groups(persona_scores[site], persona_entries[site])
        if res:
            res["persona"] = res.pop("value")
            best_persona_by_site[site] = res
    if best_persona_by_site:
        patterns["best_persona_by_site"] = best_persona_by_site

    # ── Best word-count bucket ──────────────────────────────────────────────
    wc_scores: dict[str, list[float]] = defaultdict(list)
    wc_entries: dict[str, list[dict]] = defaultdict(list)
    for e in measured:
        m = get_metric(e)
        if m is None:
            continue
        b = word_count_bucket(e)
        wc_scores[b].append(m)
        wc_entries[b].append(e)
    res = _rank_groups(wc_scores, wc_entries)
    if res:
        res["bucket"] = res.pop("value")
        patterns["best_word_count"] = res

    # ── Best publish day ────────────────────────────────────────────────────
    day_scores: dict[str, list[float]] = defaultdict(list)
    day_entries: dict[str, list[dict]] = defaultdict(list)
    for e in measured:
        m = get_metric(e)
        day = publish_day(e)
        if m is None or not day:
            continue
        day_scores[day].append(m)
        day_entries[day].append(e)
    res = _rank_groups(day_scores, day_entries)
    if res:
        res["day"] = res.pop("value")
        patterns["best_publish_day"] = res

    return patterns


def correlate_quality_rules(entries: list[dict]) -> dict[str, Any]:
    """Correlate per-rule quality scores with winner/loser classification.

    Returns {rule_id: {winner_avg, loser_avg, delta_pct, n_winners, n_losers}}
    for rules where |delta| >= 15% and each side has >= 3 samples.
    """
    winners = [
        e for e in entries
        if is_winner(e) and e.get("quality_retro", {}).get("rule_scores")
    ]
    losers = [
        e for e in entries
        if not is_winner(e)
        and is_measured(e)
        and e.get("quality_retro", {}).get("rule_scores")
    ]
    if len(winners) < MIN_GROUP_N or len(losers) < MIN_GROUP_N:
        return {"insufficient_data": True, "n_winners": len(winners), "n_losers": len(losers)}

    win_rules: dict[str, list[float]] = defaultdict(list)
    lose_rules: dict[str, list[float]] = defaultdict(list)
    for e in winners:
        for rid, data in e["quality_retro"]["rule_scores"].items():
            win_rules[rid].append(data["score"])
    for e in losers:
        for rid, data in e["quality_retro"]["rule_scores"].items():
            lose_rules[rid].append(data["score"])

    out = {}
    for rid in set(win_rules) & set(lose_rules):
        ws, ls = win_rules[rid], lose_rules[rid]
        if len(ws) < MIN_GROUP_N or len(ls) < MIN_GROUP_N:
            continue
        w_avg = sum(ws) / len(ws)
        l_avg = sum(ls) / len(ls)
        delta = (w_avg - l_avg) / l_avg if l_avg > 0 else (1.0 if w_avg > 0 else 0.0)
        if abs(delta) >= MIN_DELTA:
            out[rid] = {
                "winner_avg": round(w_avg, 3),
                "loser_avg": round(l_avg, 3),
                "delta_pct": round(delta * 100, 1),
                "n_winners": len(ws),
                "n_losers": len(ls),
            }
    return out


# ──────────────────────────────────────────────────────────────────────────
# Why-it-won summary (LLM optional, heuristic default)
# ──────────────────────────────────────────────────────────────────────────

def _llm_key() -> str | None:
    for var in ("CONTENT_RETRO_LLM_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        v = os.environ.get(var)
        if v:
            return v
    return None


def explain_winner(entry: dict) -> str:
    """A short 'why it won' note.

    Deterministic heuristic by default. If an LLM key is present in the
    environment AND the optional dependency is installed, a caller could swap
    in a real model call here — but the loop never requires it.
    """
    key = _llm_key()
    if key:
        # Hook point: a real deployment can call its provider here. We keep the
        # default path dependency-free and deterministic for the public repo.
        pass

    perf = entry.get("performance_30d", {})
    gsc = perf.get("gsc", {})
    ga4 = perf.get("ga4", {})
    bits = []
    pos = gsc.get("position")
    if pos is not None and pos <= WIN_POSITION:
        bits.append(f"ranked #{pos:.1f}")
    ctr = gsc.get("ctr")
    if ctr and ctr >= WIN_CTR:
        bits.append(f"CTR {ctr * 100:.1f}% (above the 5% bar)")
    dur = ga4.get("avg_session_duration")
    if dur and dur >= WIN_TIME_ON_PAGE:
        bits.append(f"{dur:.0f}s on page")
    persona = entry.get("persona")
    fmt = entry.get("format")
    four_us = entry.get("four_us_score")
    lead = entry.get("title") or entry.get("keyword") or "This piece"
    perf_str = ", ".join(bits) if bits else "cleared the winner thresholds"
    extra = []
    if persona:
        extra.append(f"the '{persona}' persona angle")
    if fmt:
        extra.append(f"the {fmt} format")
    if four_us:
        extra.append(f"a Four U's score of {four_us}/16")
    extra_str = (" Likely drivers: " + ", ".join(extra) + ".") if extra else ""
    return f"{lead} won: {perf_str}.{extra_str}"


# ──────────────────────────────────────────────────────────────────────────
# Output writers
# ──────────────────────────────────────────────────────────────────────────

def apply_drift_guard(
    patterns: dict, baseline_path: str, persist: bool = True
) -> list[str]:
    """Compare newly-learned numeric defaults against a stored baseline.

    The drift guard protects against a single run swinging a learned default
    too far. It loads the previous run's `avg_metric` for each pattern key and
    halts (annotates `drift_flag`) any pattern whose metric moved more than
    DRIFT_MAX_PCT off the baseline. First run seeds the baseline and never
    halts.

    Returns a list of human-readable drift alert strings.
    """
    bp = Path(baseline_path)
    baseline = json.loads(bp.read_text(encoding="utf-8")) if bp.exists() else {}
    alerts: list[str] = []
    new_baseline: dict[str, float] = {}

    def guard_one(key: str, metric: float):
        base = baseline.get(key)
        new_baseline[key] = metric
        if base is None:
            return  # first observation — seed, do not halt
        d = check_drift(base, metric, DRIFT_MAX_PCT)
        if d["halt"]:
            alerts.append(
                f"DRIFT: `{key}` metric {base:.4f}->{metric:.4f} "
                f"({d['shift_pct']:.0f}% shift, max {int(DRIFT_MAX_PCT * 100)}%) — held"
            )
            return d  # caller flags

    for site, d in patterns.get("best_persona_by_site", {}).items():
        res = guard_one(f"persona::{site}", d["avg_metric"])
        if res:
            d["drift_flag"] = True
    for key in ("best_word_count", "best_publish_day"):
        d = patterns.get(key)
        if d:
            res = guard_one(key, d["avg_metric"])
            if res:
                d["drift_flag"] = True

    # Persist the new baseline (only the numeric anchors).
    if persist:
        bp.parent.mkdir(parents=True, exist_ok=True)
        bp.write_text(json.dumps(new_baseline, indent=2), encoding="utf-8")
    return alerts


def build_defaults(patterns: dict, entries: list[dict]) -> dict:
    """Assemble the learned-defaults JSON document."""
    measured = [e for e in entries if is_measured(e)]
    winners = [e for e in measured if is_winner(e)]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "note": "demo data — learned defaults from the content retro loop",
        "counts": {
            "total": len(entries),
            "measured": len(measured),
            "winners": len(winners),
        },
        "thresholds": {
            "min_n": MIN_N,
            "min_group_n": MIN_GROUP_N,
            "min_delta_pct": MIN_DELTA * 100,
            "p_value": P_VALUE_THRESHOLD,
            "drift_max_pct": DRIFT_MAX_PCT * 100,
        },
        "patterns": {k: v for k, v in patterns.items() if k != "insufficient_data"},
    }


def render_markdown(defaults: dict) -> str:
    """Render a marketing-style 'Learned Defaults' markdown block."""
    patterns = defaults.get("patterns", {})
    counts = defaults.get("counts", {})
    lines = [
        "---",
        "## Learned Defaults (auto-updated by the content retro loop)",
        "",
        f"*Last updated: {defaults.get('generated_at', '')[:19]} UTC*  ",
        f"*Based on {counts.get('measured', 0)} measured pieces "
        f"({counts.get('winners', 0)} winners) — demo data*",
        "",
    ]

    def stat_suffix(d: dict) -> str:
        flags = ""
        if d.get("seasonal_flag"):
            flags += " [SEASONAL?]"
        if d.get("drift_flag"):
            flags += " [DRIFT-HALT]"
        return (
            f"(+{d['delta_pct']}% "
            f"[CI: {d.get('ci_low', 0):.0f}%–{d.get('ci_high', 0):.0f}%, "
            f"p={d.get('p_value')}, n={d['n']}]){flags}"
        )

    if "best_persona_by_site" in patterns:
        lines.append("**Best persona by site:**")
        for site, d in patterns["best_persona_by_site"].items():
            lines.append(f"- `{site}`: `{d['persona']}` {stat_suffix(d)}")
        lines.append("")

    if "best_word_count" in patterns:
        d = patterns["best_word_count"]
        lines.append(f"**Best word-count bucket:** `{d['bucket']}` {stat_suffix(d)}")
        lines.append("")

    if "best_publish_day" in patterns:
        d = patterns["best_publish_day"]
        lines.append(f"**Best publish day:** `{d['day']}` {stat_suffix(d)}")
        lines.append("")

    if not any(
        k in patterns for k in ("best_persona_by_site", "best_word_count", "best_publish_day")
    ):
        lines.append(
            "_No pattern cleared all guardrails (min n, delta >= 15%, p < 0.05). "
            "Keep publishing and re-run._"
        )
        lines.append("")

    lines.append(
        "> Caveats: correlation is not causation. Patterns need >= 5 measured "
        "pieces, a practical delta >= 15%, statistical significance p < 0.05, "
        "and they are flagged when the supporting data clusters in a <= 14-day "
        "window (seasonality) or when a learned value would move > 20% in one "
        "update (drift guard)."
    )
    return "\n".join(lines)


# ──────────────────────────────────────────────────────────────────────────
# Orchestration
# ──────────────────────────────────────────────────────────────────────────

def run(log_path: str, out_dir: str, dry_run: bool = False) -> dict:
    entries = load_log(log_path)
    measured = [e for e in entries if is_measured(e)]
    grades = {"winner": 0, "average": 0, "underperformer": 0, "ungraded": 0}
    for e in entries:
        grades[grade(e)] = grades.get(grade(e), 0) + 1

    patterns = analyze_patterns(entries)
    correlations = correlate_quality_rules(entries)

    drift_alerts: list[str] = []
    if not patterns.get("insufficient_data"):
        baseline_path = str(Path(out_dir) / "baseline_metrics.json")
        drift_alerts = apply_drift_guard(patterns, baseline_path, persist=not dry_run)

    defaults = build_defaults(patterns, entries)
    defaults["drift_alerts"] = drift_alerts
    defaults["quality_rule_correlations"] = (
        {} if correlations.get("insufficient_data") else correlations
    )
    markdown = render_markdown(defaults)

    print(f"Log entries:   {len(entries)}")
    print(f"Measured:      {len(measured)}")
    print(
        f"Grades:        {grades['winner']} winners / "
        f"{grades['average']} average / {grades['underperformer']} underperformers"
    )
    if patterns.get("insufficient_data"):
        print(
            f"Insufficient data: {patterns['n']}/{patterns['required']} measured. "
            "Publish more content."
        )
    else:
        print(f"Patterns:      {list(patterns.keys())}")
    if drift_alerts:
        print("Drift guard:")
        for a in drift_alerts:
            print(f"  ! {a}")

    # Sample 'why it won' notes for a couple of winners (heuristic).
    winners = [e for e in entries if is_winner(e)]
    for w in winners[:3]:
        print(f"  - {explain_winner(w)}")

    if not dry_run:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        json_path = out / "harness_defaults.json"
        md_path = out / "learned-defaults.md"
        json_path.write_text(json.dumps(defaults, indent=2), encoding="utf-8")
        md_path.write_text(markdown, encoding="utf-8")
        print(f"\nWrote {json_path}")
        print(f"Wrote {md_path}")
    else:
        print("\n[DRY RUN] Would write learned-defaults JSON + markdown:")
        print(markdown)

    return {"defaults": defaults, "markdown": markdown, "grades": grades}


def main():
    parser = argparse.ArgumentParser(description="Content Retro Loop")
    parser.add_argument(
        "--log",
        default="fixtures/content_log.json",
        help="Path to the content log JSON",
    )
    parser.add_argument(
        "--out-dir", default="out", help="Directory for learned-defaults output"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Print results without writing files"
    )
    args = parser.parse_args()
    run(args.log, args.out_dir, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
