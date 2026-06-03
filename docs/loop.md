# The Content Retro Loop

A small, honest feedback loop for content marketing. It closes the gap between
"we published things" and "we know what to publish next" — without letting a
lucky week masquerade as a law of nature.

```
publish  ──▶  measure (30 days)  ──▶  learn  ──▶  update defaults  ──▶  publish ...
```

Everything here runs on the Python standard library. `scipy` is used only if it
happens to be installed; otherwise a pure-python t-test fallback takes over.

---

## 1. Publish

Each piece you ship becomes one entry in a **content log** (a JSON array). The
schema the loop reads:

```jsonc
{
  "id": "pingdesk-w01",
  "url": "https://pingdesk.example/blog/missed-call-cost",
  "keyword": "cost of a missed call",
  "title": "The Real Cost of a Missed Call for a Small Service Business",
  "format": "blog",
  "site": "pingdesk",
  "persona": "Overwhelmed Operator",
  "angle": "curiosity_gap",
  "word_count": 1400,
  "four_us_score": 14,
  "published_at": "2026-01-06T09:00:00+00:00",
  "performance_30d": null,        // filled in at step 2
  "quality_retro": {              // optional, enables rule correlation
    "overall_score": 88,
    "rule_scores": { "specific_numbers": { "score": 0.9 } }
  }
}
```

`performance_30d` starts `null`. The piece is "ungraded" until it has 30 days of
data.

## 2. Measure

After ~30 days, attach real performance numbers. The loop expects search +
analytics shaped like this:

```jsonc
"performance_30d": {
  "checked_at": "2026-02-05T09:00:00+00:00",
  "gsc": { "position": 3.2, "ctr": 0.071, "impressions": 5200, "clicks": 369 },
  "ga4": { "sessions": 410, "avg_session_duration": 142 }
}
```

In a real deployment these come from Google Search Console + GA4 (or whatever
analytics you run). For this repo they are **invented demo numbers**.

### Grading

A piece is graded against three bars:

| Grade | Rule |
|---|---|
| **Winner** | position &le; 5 **and** CTR &ge; 5% **and** time on page &ge; 90s |
| **Underperformer** | position &gt; 15 (or unranked) **and** CTR &lt; 2% **and** time &lt; 45s |
| **Average** | everything in between |

Winners must clear *all three* bars — a high CTR on page 3 is not a winner.

## 3. Learn

The loop hunts for patterns across three dimensions:

- **Best persona, per site** — which audience angle earns engagement.
- **Best word-count bucket** — short (&lt;800), mid (800–1600), long (&gt;1600).
- **Best publish day** — day-of-week effects.

For each dimension it compares the **top group against the runner-up** using a
single composite engagement metric:

```
metric = CTR * (1 + avg_session_duration / 300)
```

It also correlates per-rule **quality scores** (from `quality_retro`) against
winner/loser status, so you learn *which writing rules actually move the
needle* — not just which ones a style guide likes.

## 4. Update defaults

Surviving patterns are written to:

- `harness_defaults.json` — machine-readable learned defaults.
- `learned-defaults.md` — a marketing-style block you can paste into a brief
  template, a `MARKETING.md`, or a brand playbook.

The next brief/write cycle reads these and biases toward what works.

---

## Statistical caveats (read this part twice)

The whole point of the loop is to **resist fooling yourself**. A pattern is only
written when it clears every gate below.

### Minimum sample size (`min_n = 5`, `min_group_n = 3`)

With fewer than 5 measured pieces overall — or fewer than 3 in a group — the
loop refuses to call anything. Two data points are an anecdote, not a trend.

### Statistical significance (`p < 0.05`, Welch's t-test)

The loop runs **Welch's t-test** (unequal variance — the safe default when two
groups have different spread and size) on the top vs runner-up group. If
`p ≥ 0.05`, the difference could plausibly be noise, and the pattern is
dropped. The pure-python fallback computes the same p-value via the regularized
incomplete beta function when `scipy` is absent.

### Practical significance (`delta ≥ 15%`)

Statistical significance is not the same as *mattering*. A 2% lift can be
"significant" with enough data and still be worthless. The loop additionally
requires the winning group to beat the runner-up by **at least 15%** before it
counts. Both gates must pass.

### Confidence interval

Every reported pattern carries a **95% CI on the percentage delta**. A pattern
reading `+23% [CI: 8%–38%]` is real; one reading `+23% [CI: -4%–50%]` straddles
zero and should be treated with suspicion even if a point estimate looks good.

### Seasonality (`window ≤ 14 days`)

If *all* the supporting data for a pattern falls inside a single 14-day window,
the loop flags it `SEASONAL?`. A "Tuesday wins" signal built entirely from two
weeks in December may just be December. Wait for the pattern to repeat across
months before trusting it.

### Drift guard (`±20%` off baseline)

Each run stores the winning metric as a **baseline**. If the next run's learned
value would swing more than **20%** off that baseline in a single update, the
loop **halts** the change (`DRIFT-HALT`) instead of overwriting. Sudden large
swings are usually a data error, a tracking change, or an outlier — not a real
shift in what works. The first run seeds the baseline and never halts.

### Correlation is not causation

The loop finds *correlations*. "Tuesday posts perform better" might mean Tuesday
is magic, or it might mean you happen to publish your best-researched pieces on
Tuesdays. Treat every learned default as a **hypothesis to A/B test**, not a
law. The loop is a flashlight, not an autopilot.

---

## Running it

```bash
# Dry run — prints the learned-defaults markdown, writes nothing
python -m content_retro.loop --log fixtures/content_log.json --dry-run

# Real run — writes harness_defaults.json + learned-defaults.md to ./out
python -m content_retro.loop --log fixtures/content_log.json --out-dir out
```

Then open `dashboard/index.html` (served over HTTP) to see winners vs losers,
the learned-defaults panel, and any drift/seasonal warnings.
