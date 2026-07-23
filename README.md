# content-retro-loop

A tiny, honest **measure → learn → update-defaults** loop for content marketing.

You publish content. Thirty days later you measure it. The loop grades winners
vs losers, hunts for patterns (best persona, best word-count, best publish day),
and — only when the stats actually hold up — writes **learned defaults** that
your next brief can read. It is deliberately conservative: minimum sample sizes,
Welch's t-test (`p < 0.05`), a 15% practical-significance floor, confidence
intervals, a seasonality flag, and a drift guard that halts wild swings.

> All numbers in this repo are **fictional demo data**. `PingDesk` and
> `demo-client` are made-up sample products.

## Why

Most content "analytics" stop at a dashboard. This closes the loop: the output
is a set of defaults that change what you publish next — without letting one
lucky week become a permanent rule.

## What's inside

| Path | What it does |
|---|---|
| `content_retro/loop.py` | Load log → grade → extract patterns → t-test + CI + drift guard → write learned defaults (JSON + markdown). LLM "why it won" is optional; defaults to a deterministic heuristic. |
| `content_retro/stats.py` | Welch's t-test, 95% CI on % delta, seasonality, drift check. Pure-python; `scipy` optional. |
| `fixtures/content_log.json` | 24 fictional content entries across two demo sites. |
| `fixtures/harness_defaults.example.json` | Sample learned-defaults output. |
| `dashboard/index.html` | Winners vs losers + learned-defaults panel + drift/seasonal warnings. No build step. |
| `docs/loop.md` | The publish→measure→learn walkthrough, with the statistical caveats. |

## Quick start

No dependencies required for the fixture path — Python 3.10+ stdlib only.

```bash
# Dry run (writes nothing, prints the learned-defaults markdown)
python -m content_retro.loop --log fixtures/content_log.json --dry-run

# Real run (writes ./out/harness_defaults.json + ./out/learned-defaults.md)
python -m content_retro.loop --log fixtures/content_log.json --out-dir out
```

### The dashboard

The dashboard fetches the fixture JSON, so serve the repo root over HTTP:

```bash
python -m http.server 8000
# then open http://localhost:8000/dashboard/
```

## How a pattern earns its place

A learned default is written **only** when it clears every gate:

1. **Enough data** — `≥ 5` measured pieces overall, `≥ 3` per compared group.
2. **Statistically significant** — Welch's t-test `p < 0.05`.
3. **Practically significant** — winning group beats runner-up by `≥ 15%`.
4. **Reported with a 95% CI** — so you can see if the interval straddles zero.
5. **Seasonality-checked** — flagged `SEASONAL?` if all data sits in a `≤ 14-day` window.
6. **Drift-guarded** — a single-run swing `> 20%` off the stored baseline is `HALT`ed.

And the standing reminder: **correlation is not causation.** Treat every learned
default as a hypothesis to test, not a law. See [`docs/loop.md`](docs/loop.md).

## Optional LLM analysis

`explain_winner()` returns a short "why it won" note. By default it is a
deterministic heuristic (no network, no key). If you set
`CONTENT_RETRO_LLM_KEY` (or `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`) you can wire
a real model call at the marked hook point — but the loop never *requires* it.

## Use it on your own data

See [`SETUP-PROMPT.md`](SETUP-PROMPT.md) to point the loop at your own content
log and analytics.

## License

MIT — see [`LICENSE`](LICENSE).


---

*Built and maintained by [Connor Gallic](https://pr.linkedin.com/in/cgallic) — connect on LinkedIn.*
