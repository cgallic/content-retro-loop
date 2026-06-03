# Setup prompt — point the loop at your own content log + analytics

Copy the prompt below into an AI coding assistant (or follow it by hand) to
adapt this loop to your real content and analytics. Replace the **bracketed**
parts first.

---

You are setting up the `content-retro-loop` for a real content operation.

**My setup:**
- Content management: [where your published content lives — CMS, repo, Notion, a spreadsheet]
- Analytics for ranking/CTR: [Google Search Console / Bing Webmaster / other]
- Analytics for engagement: [GA4 / Plausible / Fathom / other]
- Sites/brands I publish for: [list your site slugs, e.g. `acme-blog`, `acme-docs`]
- Personas I write for: [list your audience personas]

**Tasks:**

1. **Build my content log.** Produce a `content_log.json` array where each
   published piece is one entry matching this schema (see `docs/loop.md`):
   `id, url, keyword, title, format, site, persona, angle, word_count,
   four_us_score, published_at, performance_30d, quality_retro`.
   Start `performance_30d` as `null` for pieces younger than 30 days.

2. **Wire up the 30-day measure step.** Write a small fetcher that, for each
   piece older than 30 days, pulls:
   - from search analytics: `position`, `ctr`, `impressions`, `clicks`
   - from engagement analytics: `sessions`, `avg_session_duration`
   …and writes them into `performance_30d.gsc` and `performance_30d.ga4`.
   Keep credentials in a `.env` file (already git-ignored). Do **not** hard-code
   keys.

3. **Tune the thresholds if needed.** The winner bars live at the top of
   `content_retro/loop.py` (`WIN_POSITION`, `WIN_CTR`, `WIN_TIME_ON_PAGE`) and
   the acceptance gates (`MIN_N`, `MIN_GROUP_N`, `MIN_DELTA`,
   `P_VALUE_THRESHOLD`, `DRIFT_MAX_PCT`). Adjust to your traffic levels — a tiny
   site may need a lower CTR bar; a high-traffic one can raise `MIN_N`.

4. **Run the loop on a schedule.** Weekly is plenty:
   ```bash
   python -m content_retro.loop --log path/to/content_log.json --out-dir out
   ```
   Pipe the `learned-defaults.md` block into wherever your briefs are written
   so the next content cycle reads it.

5. **(Optional) Real "why it won" analysis.** If you want LLM commentary on
   winners, set `CONTENT_RETRO_LLM_KEY` and implement the marked hook in
   `explain_winner()`. The default heuristic needs no key.

**Guardrails to respect:**
- Never trust a pattern flagged `SEASONAL?` until it repeats across months.
- Never let a `DRIFT-HALT` pattern overwrite a default — investigate the data first.
- Every learned default is a hypothesis to A/B test, not a law. Correlation is
  not causation.

**Do not commit:** `.env`, any real analytics dumps, databases, or `out/`.
These are already in `.gitignore`.
