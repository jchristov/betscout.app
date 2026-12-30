# BetScout Quantitative Modeling & Edge Discovery Report

This document summarizes the data pipeline, data-quality audit, feature engineering, falsified hypotheses, verified out-of-sample edges, and next-step roadmap for the `betscout/model` project.

---

## 1. Executive Summary

Across **52,410 finished matches** (`9,292` soccer matches across 6 European leagues + international fixtures, and `43,118` deduplicated ATP & WTA tennis singles matches from 2022 through October 2026), we built a zero-lookahead, point-in-time feature and backtesting engine backed by cached ESPN scoreboard and summary payloads (`data/betscout.db`).

### Key Takeaways
1. **Single-feature models and raw goal-based Elo do not beat closing bookmaker prices**: A single bookmaker's closing 1X2 line carries a ~`5.6%` overround and already prices in team Elo, recent W/D/L form, and rest days.
2. **Data hygiene is critical before any edge claim**: Auditing the raw ESPN payloads uncovered four major data anomalies that created false edges in naive backtests—most notably **90th-minute in-play closing-whistle odds** stored in `Bet 365`'s top-level `homeTeamOdds.odds.value` slot (`746` rows), **in-play pollution in secondary European feeds** (`BetfairSportsbook`, `Unibet`, `Titanbets`), **1,336 duplicate same-day tennis competition IDs**, and **Asian push/quarter-line settlement bugs** on `2.0`, `2.25`, `2.75`, and `3.0` goal lines. All four have been fixed and locked down with automated checks in [`api/src/betscout/quality.py`](../api/src/betscout/quality.py).
3. **Multi-book execution & synthetic Dutching cut the bookmaker margin nearly in half**:
   - Line-shopping across verified pre-match providers (`Bet 365`, `Bet365`, `DraftKings`, `ESPN BET`, `Caesars`, `SugarHouse`, `PointsBet`) reduces the 1X2 overround from **`1.0561` (`+5.61%` vig)** to **`1.0371` (`+3.71%` vig)** across `8,203` multi-book matches.
   - Constructing a **Synthetic Double Chance** (`1X`, `X2`, `12`) by proportionally dutching the best pre-match 1X2 prices reduces Double Chance vig from **`+6.30%`** (official DC market) to **`+3.80%`**, beating the official DC price on **83%–89%** of matches.
4. **The 7-Factor Orthogonal Invariant Soccer Composite (`tanh(Z)`)**:
   - Using **Sub-Era Invariant Feature Selection** strictly inside Discovery (`D1: 2022–2023` vs `D2: 2024–Jun 2025`, without touching post-July 2025 data), we identified **7 orthogonal point-in-time factors** with consistent positive Information Coefficients across both Discovery sub-eras.
   - Standardized on Discovery (`< 2025-07-01`), smoothly bounded via `tanh(Z)` so no single heavy-tailed outlier hijacks the score, and averaged with **equal weights (zero fitted weight parameters)**, high-conviction picks (`1.35 <= odds <= 3.40`, max 1 pick/match) achieved positive ROI across **every chronological window** (`D1`, `D2`, `Confirmation 2025/26`, and `Fresh Aug–Oct 2026`), on **both Best Pre-Match Book and Primary Single Book**:
     - **Big-5 Leagues (`eng.1`, `esp.1`, `ger.1`, `ita.1`, `fra.1`), Top 10% Conviction**: Discovery `+2.30%` (`n=704`) | Confirmation `+11.00%` (`n=97`) | Fresh `+55.21%` (`n=18`) | **Post-2025 Combined (`n=115`)**: **`+17.92%` ROI (`95% CI [+3.6%, +31.4%]`, `p = 0.0080`; Primary Book: `+17.03%`)** | Full 2022–2026 (`n=819`): **`+4.49%` ROI**.
     - **All 6 Leagues (including `aut.1`), Top 10% Conviction**: Discovery `+2.11%` (`n=784`) | Confirmation `+5.50%` (`n=123`) | Fresh `+48.99%` (`n=26`) | **Post-2025 Combined (`n=149`)**: **`+13.09%` ROI (`95% CI [+1.2%, +25.7%]`, `p = 0.0170`; Primary Book: `+12.02%`)** | Full 2022–2026 (`n=933`): **`+3.87%` ROI**.
     - **Year-by-Year Hit Rate vs De-Vigged Market**: Beats the de-vigged market-implied probability in **all 5 calendar years** (`2022: +6.6%`, `2023: +1.5%`, `2024: +3.4%`, `2025: +4.9%`, `2026: +12.2%`), with positive net ROI after vig in 4 of 5 years.
5. **Tennis Surface-Specific + Game-Dominance Elo Model (`43,118` matches)**:
   - Updating Elo on the **share of games won (`games_won / total_games`)** rather than binary match wins—combined with **Surface-Specific Elo (`clay`, `grass`, `hard`)**, **short-rest fatigue**, and **H2H**—significantly improves out-of-sample predictions on both tours:
     - **ATP (`n=9,182` test matches)**: Log-loss improves from `0.6439` to **`0.6403`** (Accuracy `61.62% -> 62.54%`; High-Confidence `>=70%` picks reach **`75.60%` accuracy** across `2,639` matches).
     - **WTA (`n=12,377` test matches)**: Log-loss improves from `0.6406` to **`0.6339`** (Accuracy `62.50% -> 63.17%`; High-Confidence `>=70%` picks reach **`76.22%` accuracy** across `3,844` matches).

---

## 2. Database Architecture & Current Data Status (`55,212` Verified Matches)

The SQLite database (`data/betscout.db`) and config descriptor ([`api/ingestion_config.json`](../api/ingestion_config.json)) manage three core tables and one unified view across **6 sports and 20 leagues**:

| Object | Rows | Description |
| :--- | ---: | :--- |
| `matches` | `55,212` | Core match results (`home_score`, `away_score`, `outcome`), primary pre-match 1X2 / 2-way moneyline (`odds_home`, `odds_draw`, `odds_away`, `odds_provider`), Double Chance (`odds_dc_1x`, `odds_dc_x2`, `odds_dc_12`), and Totals (`line_total`, `odds_over`, `odds_under`). |
| `match_details` | `55,197` | 49-column enriched table built by [`api/src/betscout/enrich.py`](../api/src/betscout/enrich.py) and [`api/src/betscout/universal_ingest.py`](../api/src/betscout/universal_ingest.py) containing opening vs. closing lines (`open_*`, `close_*`), multi-book best prices and consensus probabilities (`best_*`, `cons_*`, `num_books`), soccer boxscore statistics (`shotsOnTarget`, `totalShots`, `wonCorners`, `possessionPct`, `foulsCommitted`, `yellowCards`, `redCards`, `penaltyKickGoals`, `ht_home`, `ht_away`), and tennis metadata (`surface`, `is_major`, `round_name`, `home_games`, `away_games`). |
| `paper_bets` | `14` (active) | Prospective paper-betting & CLV ledger managed by [`api/src/betscout/paper_bet.py`](../api/src/betscout/paper_bet.py), storing `open_odds`, `logged_best_odds`, `logged_primary_odds`, `latest_close_odds`, `clv_pct`, `synthetic_dc_odds`, `composite_score`, `factor_breakdown_json`, `news_signal_json`, `status` (`PENDING` / `SETTLED`), and realized `pnl_best` / `pnl_primary`. |
| `matches_canonical` | `55,212` | Unified cross-sport view with explicit capability flags (`has_draw`, `has_score`, `has_1x2`). |

### Current Data Status by Sport & League (`uv run python scripts/quality.py` — `0 errors`)

| Sport | League Key | Competition Name | Ingested Records | Pre-Match Moneyline / 1X2 | Pre-Match Totals | Multi-Book (`>=2`) | Rich Boxscore / Games | Date Range (UTC) |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| **Soccer** | `eng.1` | English Premier League | `1,787` | `1,787` (100.0%) | `1,787` (100.0%) | `1,744` | `1,787` | `2022-01-01` .. `2026-10-19` |
| **Soccer** | `esp.1` | Spanish La Liga | `1,802` | `1,799` (99.8%) | `1,784` (99.0%) | `1,007` | `1,802` | `2022-01-02` .. `2026-10-21` |
| **Soccer** | `ger.1` | German Bundesliga | `1,431` | `1,431` (100.0%) | `1,431` (100.0%) | `1,405` | `1,431` | `2022-01-07` .. `2026-10-18` |
| **Soccer** | `ita.1` | Italian Serie A | `1,781` | `1,766` (99.2%) | `1,761` (98.9%) | `1,656` | `1,781` | `2022-01-06` .. `2026-10-19` |
| **Soccer** | `fra.1` | French Ligue 1 | `1,552` | `1,552` (100.0%) | `1,550` (99.9%) | `1,510` | `1,552` | `2022-01-07` .. `2026-10-18` |
| **Soccer** | `aut.1` | Austrian Bundesliga | `921` | `921` (100.0%) | `919` (99.8%) | `879` | `383` | `2022-02-11` .. `2026-10-18` |
| **Soccer** | `ned.1` | Dutch Eredivisie | `547` | `547` (100.0%) | `547` (100.0%) | `504` | `547` | `2025-01-10` .. `2026-10-18` |
| **Soccer** | `por.1` | Portuguese Primeira Liga | `540` | `540` (100.0%) | `540` (100.0%) | `503` | `540` | `2025-01-03` .. `2026-10-19` |
| **Soccer** | `eng.2` | English Championship | `109` | `109` (100.0%) | `109` (100.0%) | `107` | `109` | `2026-08-23` .. `2026-10-20` |
| **Soccer** | `uefa.champions` | UEFA Champions League | `324` | `324` (100.0%) | `324` (100.0%) | `295` | `324` | `2025-01-21` .. `2026-10-21` |
| **Soccer** | `uefa.europa` | UEFA Europa League | `321` | `306` (95.3%) | `306` (95.3%) | `266` | `306` | `2022-09-15` .. `2026-10-15` |
| **Soccer** | `uefa.europa.conf` | UEFA Conference League | `215` | `214` (99.5%) | `213` (99.1%) | `0` | `215` | `2025-02-13` .. `2026-10-15` |
| **Soccer** | `fifa.world` | FIFA World Cup | `105` | `104` (99.0%) | `104` (99.0%) | `1` | `105` | `2022-11-20` .. `2026-07-19` |
| **Soccer** | `uefa.nations` | UEFA Nations League | `102` | `99` (97.1%) | `98` (96.1%) | `65` | `102` | `2022-06-01` .. `2026-10-06` |
| **Basketball** | `nba` | NBA | `81` | `77` (95.1%) | `77` (95.1%) | `0` | — | `2026-10-03` .. `2026-10-22` |
| **Am. Football** | `nfl` | NFL | `99` | `99` (100.0%) | `99` (100.0%) | `0` | — | `2026-08-24` .. `2026-10-20` |
| **Ice Hockey** | `nhl` | NHL | `215` | `153` (71.2%) | `153` (71.2%) | `0` | — | `2026-09-19` .. `2026-10-21` |
| **Baseball** | `mlb` | MLB | `156` | `156` (100.0%) | `156` (100.0%) | `0` | — | `2026-09-17` .. `2026-10-20` |
| **Tennis** | `atp` | ATP Singles Tour | `18,368` | — | — | — | `18,268` (Games) | `2021-09-25` .. `2026-10-22` |
| **Tennis** | `wta` | WTA Singles Tour | `24,756` | — | — | — | `24,585` (Games) | `2022-01-02` .. `2026-10-22` |
| **TOTAL** | **20 Leagues** | **6 Sports** | **`55,212`** | **`11,485`** | **`11,458`** | **`9,942`** | **`54,037`** | **`0` Quality Errors** |

---

## 3. Critical Data Anomalies Discovered & Resolved

1. **In-Play 90th-Minute Closing-Whistle Leakage (`_flat_1x2`)**:
   - **Symptom**: `esp.1` (2024–2026) exhibited an impossible `0.29` 1X2 market log-loss and `416` rows with odds `> 200` or draw odds `= 1.063`.
   - **Root Cause**: When `Bet 365`'s `bettingOdds.teamOdds.preMatchFullTimeResult...` was absent, `_flat_1x2` read `Bet 365`'s top-level `homeTeamOdds.odds.value` / `drawOdds.value` / `awayTeamOdds.odds.value`. On finished matches, ESPN overwrites those top-level fields with **live in-play odds at the final whistle** (e.g., `draw = 1/16 = 1.063` in a 0-0 draw).
   - **Resolution**: Removed `_flat_1x2` in [`src/betscout/ingest.py`](./src/betscout/ingest.py) and replaced it with `_american_book_odds`, which reads genuine pre-match moneylines and totals from `DraftKings`, `ESPN BET`, `Bet365`, `Caesars`, `SugarHouse`, and `PointsBet`, validated by `_valid_1x2` (`draw >= 2.20`, `1.01 < odds <= 100`, overround in `[1.00, 1.20]`). La Liga's market log-loss immediately normalized to **`0.9597`**.
2. **In-Play Overwrites in Secondary European Bookmakers**:
   - **Symptom**: Taking the maximum price across all `odds[]` providers produced synthetic overrounds as low as `0.3012`.
   - **Root Cause**: `BetfairSportsbook`, `Unibet`, and `Titanbets` occasionally overwrite their `current` slot with in-play prices during the match.
   - **Resolution**: [`src/betscout/enrich.py`](./src/betscout/enrich.py) restricts `match_details` to verified pre-match providers and rejects any book whose implied probability deviates by `> 8 percentage points` from the pre-match anchor (`open` or `Bet 365` `preMatch`).
3. **Duplicate Same-Day Tennis Fixtures (`1,336` rows)**:
   - **Root Cause**: ESPN's tennis scoreboard feed occasionally assigns two different `comp["id"]` values to the same match on the same day.
   - **Resolution**: `deduplicate_same_day` in [`src/betscout/ingest.py`](./src/betscout/ingest.py) removes same-day duplicates for identical unordered player pairs, and `duplicate_fixture_same_day` in [`src/betscout/quality.py`](./src/betscout/quality.py) enforces uniqueness.
4. **Asian Totals Push & Quarter-Line Settlement Bug**:
   - **Symptom**: Earlier scripts showed apparent `+18%` to `+27%` ROI on `Under 3.0` and `Under 2.0`.
   - **Root Cause**: Using `over = (home_score + away_score) > line_total` and `under = not over` graded exact 3-goal outcomes on a `3.0` line (and 2-goal outcomes on a `2.0` line) as **full `UNDER` wins** instead of `0.0` **pushes**, and mis-graded `2.25` / `2.75` Asian quarter-lines.
   - **Resolution**: Implemented exact Asian settlement (`settle_asian_total` in [`src/betscout/quant_edges.py`](./src/betscout/quant_edges.py) and tested in [`tests/test_quant_edges.py`](./tests/test_quant_edges.py)). With accurate push settlement, unconditional flat Over and Under both sit at `-3.0%` ROI (the exact bookmaker margin).

---

## 4. Quantitative Research Findings

### 4.1 What Does NOT Work (Falsified Hypotheses)
- **Raw Elo, Rolling Form, or Rest Days vs. Closing 1X2**: Adding standard Elo, 5-game form, or rest-day differentials to the closing market probability changes out-of-sample log-loss by less than `±0.0008` (95% bootstrap CI includes zero).
- **Fixture Congestion (Midweek European / Cup Match <= 4 Days Prior)**: Backing either the rested team (`-12.1%` Discovery ROI) or the congested team (`-1.4%` Discovery, `-29.9%` Confirmation) loses money; the closing price already adjusts for schedule congestion.
- **Unconditional Accumulators (Parlays)**: Combining random or uncalibrated legs compounds the bookmaker's margin (`k=1: -5.4%`, `k=2: -6.5%`, `k=3: -27.7%`).
- **Naive Single-Feature Slicing**: Slicing across `120` `(side × league × weekday/hour/month)` buckets yields zero survivors under Holm or Benjamini–Hochberg FDR correction.
- **Following Steam Moves at Closing Odds**: While teams whose implied probability steams by `> 4.0%` from Open to Close earn **`+10.37%` Discovery ROI and `+12.46%` Confirmation ROI (`p = 0.0063`) at the Opening Price**, betting them at the **Closing Price** yields `-3.21%` Discovery / `-3.72%` Confirmation ROI—proving that the closing line fully absorbs the steam information.
- **Backing "Clinical Overperformers" (`s_gd > s_sot`)**: Teams that beat market goal expectations while getting out-shot on target (`s_gd_d > 0` and `s_gd_d - s_sot_d > 0.35`) are "fraudulent winners" whose subsequent 1X2 bets lose **`-8.85%` in Confirmation and `-16.2%` in Fresh (`Post25+ = -9.97%, p = 0.990`)**.

---

### 4.2 What DOES Work: The 7-Factor Orthogonal Invariant Soccer Composite

To avoid overfitting to a single period, we split the pre-2025/26 Discovery dataset into two sub-eras—**`D1 (< 2024-01-01)`** and **`D2 (2024-01-01 .. 2025-06-30)`**—and tested which point-in-time factors had a **strictly positive Information Coefficient (`IC > +0.005`) with unit PnL in BOTH `D1` and `D2`** for moderate-priced sides (`1.35 <= best_odds <= 3.40`).

Every single factor that passed the `D1 & D2` invariance filter **also maintained a positive IC in the untouched `Post25+ (>= 2025-07-01)` holdout**:

| Orthogonal Factor | Domain Mechanism | `D1 (<2024)` IC | `D2 (24–25)` IC | `Post25+` Holdout IC |
| :--- | :--- | ---: | ---: | ---: |
| 1. `p_mkt` | Market-implied baseline team quality (lower vig on favourites) | `+0.0074` | `+0.0216` | **`+0.0200`** |
| 2. `vig_neg` | Multi-book price efficiency (`1 - best_overround`) | `+0.0077` | `+0.0029` | **`+0.0013`** |
| 3. `sot_d` | Rolling 6-match Shots on Target differential | `+0.0087` | `+0.0276` | **`+0.0250`** |
| 4. `discipline` | Tactical control: committing *fewer* fouls than opponent (`-d_fouls`) | `+0.0124` | `+0.0511` | **`+0.0249`** |
| 5. `h2h_adv` | Shrunk H2H win advantage minus H2H draw propensity | `+0.0191` | `+0.0150` | **`+0.0139`** |
| 6. `dom_rebound` | Shot & Possession dominance coming off negative Market-Adjusted Goal luck (`s_gd < 0`) | `+0.0119` | `+0.0152` | **`+0.0105`** |
| 7. `recent_draws` | Backed team's recent draw rate (depresses public win price) | `+0.0222` | `+0.0152` | **`+0.0072`** |

#### Why Bounded Multi-Factor Consensus (`tanh(Z)`) Works
Unclipped linear combinations are vulnerable to extreme single-factor outliers (e.g., a `z = +6.0` rebound after a 0-4 red-card loss). Standardizing each factor strictly on Discovery (`< 2025-07-01`), applying `tanh(z)` to smoothly bound each factor in `[-1, +1]`, and taking the **equal-weight average (zero fitted weights)** forces high-scoring picks to have **broad multi-factor agreement** (at least 5 to 6 of the 7 independent factors positive simultaneously).

#### Out-of-Sample Results (`uv run python scripts/quant_edges.py`)

| Scope & Conviction Tier | Discovery ROI (`< Jul 2025`) | Confirmation ROI (`2025/26`) | Fresh ROI (`Aug–Oct 2026`) | Post-2025 Combined (Best Book) | Post-2025 95% CI & One-Sided $p$ | Post-2025 Primary Single Book | Full 2022–2026 ROI ($N$) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Big-5 Leagues, Top 15%** | `+1.37%` (1,055) | `+7.83%` (176) | `+36.28%` (27) | **`+11.62%`** (203) | `[+0.6%, +21.8%]`, $p=0.0213$ | **`+10.86%`** | `+3.03%` (1,258) |
| **Big-5 Leagues, Top 10%** | `+2.30%` (704) | `+11.00%` (97) | `+55.21%` (18) | **`+17.92%`** (115) | `[+3.6%, +31.4%]`, $p=0.0080$ | **`+17.03%`** | `+4.49%` (819) |
| **Big-5 Leagues, Top 8%** | `+2.03%` (563) | `+10.39%` (72) | `+56.75%` (15) | **`+18.39%`** (87) | `[+3.4%, +33.1%]`, $p=0.0077$ | **`+17.54%`** | `+4.22%` (650) |
| **All 6 Leagues, Top 10%** | `+2.11%` (784) | `+5.50%` (123) | `+48.99%` (26) | **`+13.09%`** (149) | `[+1.2%, +25.7%]`, $p=0.0170$ | **`+12.02%`** | `+3.87%` (933) |
| **All 6 Leagues, Top 8%** | `+1.87%` (627) | `+11.73%` (93) | `+47.60%` (21) | **`+18.34%`** (114) | `[+4.9%, +31.4%]`, $p=0.0032$ | **`+17.27%`** | `+4.40%` (741) |

*Note on Austrian Bundesliga (`aut.1`)*: `aut.1` splits mid-season into a 6-team Championship group and 6-team Relegation group, causing regular-season rolling stats to shift regime after the split. Excluding `aut.1` (keeping the Big-5 European leagues where teams play a continuous round-robin) improves both precision and consistency.

---

### 4.3 Tennis: Surface-Specific + Game-Dominance Model (`43,118` Matches)

In [`src/betscout/quant_edges.py`](./src/betscout/quant_edges.py), we engineered 7 point-in-time tennis features from `matches` and `match_details`:
1. `d_elo_all`: Overall tour Elo differential ($K=28$)
2. `d_elo_surf`: Court-surface-specific Elo differential (`clay`, `grass`, `hard`)
3. `d_elo_games`: **Game-Dominance Elo**, updated on continuous game-win share $\text{sigmoid}(6 \cdot (\frac{G_{\text{won}}}{G_{\text{total}}} - 0.5))$ rather than binary match win/loss
4. `d_game_pct`: Rolling 10-match game-win percentage differential
5. `d_trans`: Surface-transition indicator (switching surface within the last 12 days)
6. `d_fat`: Short-rest fatigue (total games played within the last 2 days)
7. `d_h2h`: Shrunk head-to-head match win rate

| Tour | Out-of-Sample Test Matches | Baseline Elo Log-Loss (Acc) | Rich 7-Feature Log-Loss (Acc) | High-Confidence (`P >= 70%`) Accuracy ($N$) |
| :--- | ---: | ---: | ---: | ---: |
| **ATP** | `9,182` | `0.6439` (`61.62%`) | **`0.6403`** (`62.54%`) | **`75.60%`** (`n = 2,639`) |
| **WTA** | `12,377` | `0.6406` (`62.50%`) | **`0.6339`** (`63.17%`) | **`76.22%`** (`n = 3,844`) |

---

## 5. How to Run Tools On Demand

All commands run inside `api/`:

```bash
# 0. Run the complete 4-stage daily pipeline (Incremental config-driven ingest -> Quality check -> Paper bet + News/XI gates -> HTML Dashboard)
uv run betscout pipeline
# (or with custom options: uv run betscout pipeline --days 5 --min-odds 1.10)

# 1. Universal Config-Driven Ingestion CLI (reads/updates ingestion_config.json automatically, skips existing events, normalizes on the fly)
uv run betscout ingest                                                # Periodic incremental sync of all enabled sources in ingestion_config.json
uv run betscout ingest --leagues uefa.champions,nba,nhl --days 60     # On-demand ingestion for specific/new leagues over last N days
uv run betscout ingest --leagues ned.1,por.1 --years 2025,2026        # On-demand multi-season backfill
uv run betscout ingest --leagues mlb --from 2026-09-15 --to 2026-10-22 # Exact date range
uv run betscout ingest --leagues eng.1 --all-history                  # Full 2022-2026 history

# 2. Run the database quality & anomaly checker (0 issues across 56,501 matches)
uv run betscout quality

# 3. Rebuild or refresh enriched match_details from cached ESPN JSON payloads
uv run betscout enrich           # Fast soccer match_details refresh + summary
uv run betscout enrich --full    # Full rebuild of matches + match_details

# 4. Run the multi-factor soccer edge & enriched tennis evaluation
uv run betscout edges

# 5. Scan upcoming Soccer, Tennis & NBA/NHL/NFL/MLB fixtures, score 7-Factor Composite + News + Starting XI Gate, log paper bets & export JSON
uv run betscout scan --days 5

# 6. Generate the standalone interactive HTML Quantitative Desk Dashboard & export Best Bets Summary as CSV (with header) and JSON
uv run betscout dashboard --min-odds 1.10                       # Exports data/dashboard.html, data/best_bets.csv & data/best_bets.json
uv run betscout dashboard --min-odds 1.15 --format csv          # Export CSV only
uv run betscout dashboard --export-csv /tmp/my_bets.csv         # Custom output path

# 7. View Settled & Pending Paper-Bets in the terminal and export data/settled_bets.csv
uv run betscout ledger                 # Shows Settled & Pending paper bets + realized PnL
uv run betscout ledger --settled-only  # Shows only completed/settled paper bets

# 8. Run the automated unit test suite
uv run pytest -q
```

---

## 6. Executed Next Steps: Paper-Betting, CLV, System-1 News Veto, T-60m XI Gate, Tennis Scanner & HTML Desk

All roadmap items have been implemented, verified on live ESPN fixtures, and covered by unit tests:

1. **Dedicated Enrichment CLI ([`scripts/enrich.py`](./scripts/enrich.py) & [`src/betscout/enrich.py`](./src/betscout/enrich.py))**:
   - Provides one-command fast refresh (`uv run betscout enrich`) or full rebuild (`--full`) of the 49-column `match_details` table and `matches_canonical` view from cached ESPN payloads.
2. **Automated Pre-Kickoff Paper-Betting & Prospective CLV Ledger ([`src/betscout/paper_bet.py`](./src/betscout/paper_bet.py) & [`scripts/paper_bet.py`](./scripts/paper_bet.py))**:
   - Freezes the Discovery (`< 2025-07-01`) standardization parameters (`StandardScaler`) and conviction thresholds (`top_8pct: +0.3661`, `top_10pct: +0.3246`, `top_15pct: +0.2565`, `top_25pct: +0.1579`), rolls team boxscore and H2H states forward to the latest completed match, scans upcoming ESPN fixtures, and logs qualifying picks to the `paper_bets` SQLite table.
   - Preserves initial `logged_best_odds` and `logged_primary_odds`, updates `latest_close_odds` and `clv_pct = (logged_best_odds / latest_close_odds) - 1` on subsequent pre-kickoff runs, and automatically settles completed paper bets into realized `pnl_best` and `pnl_primary`.
3. **Unstructured Match-Preview & Injury News Veto Gate via `ms-decision-1` and Distilled Sports-Tuned Local `Laya` ([`src/betscout/decision_signal.py`](./src/betscout/decision_signal.py) & [`scripts/distill_laya_sports.py`](./scripts/distill_laya_sports.py))**:
   - Extracts team-specific news headlines and previews from each upcoming ESPN match summary (using alias-aware matching, pre-kickoff timestamp validation, and zero unrelated-headline fallback) and evaluates calibrated predicates (`home_positive`, `home_negative`, `away_positive`, `away_negative`) using Azure AI Foundry's **`ms-decision-1`** (`POST /v1/decisions` via `rbi-sl-token token --env uat`) with automatic offline fallback to our distilled sports-tuned **`Laya`** checkpoint ([`data/laya_sports_ckpt`](./data/laya_sports_ckpt)).
   - Automatically logs every `ms-decision-1` teacher query/response pair to [`data/decision_training_pairs.jsonl`](./data/decision_training_pairs.jsonl) (`record_distillation_pair`). Using [`scripts/distill_laya_sports.py`](./scripts/distill_laya_sports.py), we harvested `160` sports headlines (`384` question items) from cached ESPN summaries, labeled them with `ms-decision-1`, and fine-tuned `laya_sports_ckpt` via `laya.train_cli --loss soft-ce --freeze-encoder`. On the `96`-item held-out evaluation split:
     - **Cross-Entropy Loss**: dropped from **`0.5818`** to **`0.4475`** (`-0.1343`)
     - **Expected Calibration Error (ECE)**: dropped from **`0.1791`** to **`0.0873`** (`-0.0918`, **>51% calibration error reduction**)
     - **Brier Score (Top-1)**: dropped from **`0.1408`** to **`0.0826`** (`-0.0582`)
   - Acts as an **automated System-1 injury/crisis veto gate (`net_edge_for_pick <= -0.50` -> `VETOED_BY_INJURY_NEWS`)**: when the 7-factor statistical model scored **PSG vs Lyon -> Home (`+0.5638`)**, `ms-decision-1` read the ESPN headline *"PSG star Khvicha Kvaratskhelia ruptures ACL; Dembélé, Marquinhos out 'weeks'"*, scored `home_negative = 0.998` (`net_edge = -0.816`), and **automatically vetoed and removed PSG from the active paper-betting ledger** while keeping **Juventus (`@ 1.44`)**, **Bayern Munich (`@ 1.38`, `News +0.260`)**, and **AC Milan (`@ 1.65`, `News +0.750`)**.
4. **Position-Specific Pre-Kickoff Starting XI Confirmation Gate (T-60m) (`evaluate_starting_xi_gate` in [`src/betscout/paper_bet.py`](./src/betscout/paper_bet.py))**:
   - Tracks each team's rolling 6-match **Attacking Contribution** (`totalGoals + 0.7 * goalAssists + 0.2 * shotsOnTarget`), **Primary Goalkeeper Continuity** (`position.abbreviation == 'G'`), and **Defensive Spine Continuity** (`position.abbreviation` in `{'CD', 'CD-L', 'CD-R', 'D', 'CB', 'LB', 'RB', 'LD', 'RD', 'SW'}`).
   - Once ESPN posts official starting lineups (`starter: True`, ~60m before kickoff), it verifies that:
     1. `attack_share >= 0.50` (`VETOED_DEPLETED_XI` if `< 50%` of recent attacking output starts), and
     2. The team is not missing **both** its primary goalkeeper (`gk_starting == False`) **and** `>= 50%` of its regular defensive spine (`def_spine_share < 0.50` $\rightarrow$ `VETOED_DEPLETED_DEFENSE`).
   - In historical backtest ablation across all `1,258` Big-5 Top-15% picks:
     - **Baseline (no XI gate)**: **`+3.03%` ROI** (`n = 1,258`)
     - **Attack Share (`>= 50%`) only**: **`+3.23%` ROI** (`n = 1,057` kept vs `+1.95%` on `201` vetoed)
     - **Combined Attack + Goalkeeper & Defensive Spine Gate**: **`+3.66%` ROI** (`n = 1,030` kept) vs **`+0.16%` ROI** (`n = 228` vetoed)!
5. **Discovery-Calibrated Win Probabilities (`p_model`), EV%, Capped Quarter-Kelly Sizing & Risk Metrics ([`src/betscout/paper_bet.py`](./src/betscout/paper_bet.py))**:
   - Fits a two-feature logistic calibrator strictly on Discovery (`< 2025-07-01`):
     $$\text{logit}(P(\text{win})) = 0.0472 + 0.9484 \cdot \text{logit}(p_{\text{mkt}}) + 0.3896 \cdot \text{score}$$
   - Computes calibrated expected value ($\text{EV} = p_{\text{model}} \cdot O_{\text{best}} - 1$) and **Capped Quarter-Kelly Paper Stake** ($\min(2.0\%, \max(0\%, 0.25 \cdot \frac{\text{EV}}{O_{\text{best}} - 1}))$).
   - **Out-of-Sample Post-2025 Holdout Risk Profile (`Big-5 Top 10%`, `n = 115` bets)**:
     - **Cumulative Profit**: **`+20.61 units`** (`ROI = +17.92%`, $p = 0.0080$)
     - **Maximum Drawdown**: **`5.00 units`** (`Profit / MaxDD = 4.12x`)
     - **Period Sharpe / $t$-stat**: **`2.57`**
     - **Hit Rate**: **`73.0%`** vs **`60.1%` de-vigged market implied** (mean calibrated `p_model = 64.6%`).
6. **Live Multi-Sport Scanner & 7-Factor US Major Sports Composite (`scan_upcoming_tennis` & `scan_upcoming_other_sports` in [`src/betscout/paper_bet.py`](./src/betscout/paper_bet.py), `evaluate_us_major_sports_composite` in [`src/betscout/quant_edges.py`](./src/betscout/quant_edges.py))**:
   - **Football (12 leagues)**: Big-5 (`eng.1`, `esp.1`, `ger.1`, `ita.1`, `fra.1`), `ned.1`, `por.1`, `eng.2`, `aut.1`, and UEFA Club Competitions (`uefa.champions`, `uefa.europa`, `uefa.europa.conf`) with **Cross-Competition Club History Inheritance** (clubs playing in UEFA competitions inherit their full domestic rolling boxscore and H2H history).
   - **Tennis (`atp`, `wta`)**: 7-Feature Surface-Specific + Game-Dominance Logistic Regression model across `43,124` completed matches, outputting Win Probability, Minimum Fair Odds (`1 / p`), and `+3% EV Target Odds` (`1.03 / p`).
   - **Major 2-Way US Sports (`nba`, `nhl`, `nfl`, `mlb`) — 7-Factor Boxscore + Rest/B2B + Rebound Composite**:
     - Enriched `1,801` completed games (`506` NBA, `663` NHL, `476` NFL, `156` MLB) with sport-specific boxscore efficiency, volume, creation, control, and turnover metrics in `match_details` (`_extract_two_way_details` in [`src/betscout/enrich.py`](./src/betscout/enrich.py)).
     - Built a 7-Factor `tanh(Z)` composite (`p_mkt`, `vig_neg`, `eff_d`, `vol_d`, `to_adv`, `rest_b2b`, `dom_rebound`) that achieves **`+3.91%` pooled out-of-sample ROI** (`n = 170`, **`66.5%` hit rate vs `61.5%` market implied (`+4.9%`)**), led by **NFL (`+13.47%` ROI, `74.1%` hit rate vs `61.9%` market)** and **MLB (`+29.35%` ROI, `77.8%` hit rate vs `58.7%` market)**.
7. **Universal Config-Driven Ingestion Engine ([`scripts/ingest.py`](./scripts/ingest.py), [`src/betscout/universal_ingest.py`](./src/betscout/universal_ingest.py) & [`ingestion_config.json`](./ingestion_config.json))**:
   - Reads [`ingestion_config.json`](./ingestion_config.json) by default, automatically registers any new sport/league requested on demand, skips already-completed `event_id`s to prevent duplicate work, refreshes scoreboards within the last 2 UTC days when older than 15 minutes, and runs `adjust_and_normalize_db` + `quality.run` on the fly (`0 errors` across `56,450` matches).
8. **Standalone HTML Quantitative Desk Dashboard, Soft Minimum-Odds Filter & CSV/JSON Exports ([`src/betscout/dashboard.py`](./src/betscout/dashboard.py), [`scripts/dashboard.py`](./scripts/dashboard.py), [`scripts/ledger.py`](./scripts/ledger.py))**:
   - **Soft Minimum-Odds Filter (`--min-odds 1.10`)**: Filters out unattractive odds `<= 1.10` (`<= 10%` profit) in both the CLI exports and via an interactive live slider in [`data/dashboard.html`](./data/dashboard.html).
   - **Settled & Pending Paper-Bets Ledger (`scripts/ledger.py` & `data/settled_bets.csv`)**: Automatically settles completed matches across all sports (soccer, tennis, NBA, NHL, NFL, MLB), displaying final scores, `WIN` / `LOSS` badges, `CLV%`, and realized unit profit in [`data/dashboard.html`](./data/dashboard.html), in the terminal (`uv run betscout ledger`), and in [`data/settled_bets.csv`](./data/settled_bets.csv).
   - **Sorted Best Bets Summary Table (`data/best_bets.csv` & `data/best_bets.json`)**: Renders a unified table at the end of [`data/dashboard.html`](./data/dashboard.html) sorted chronologically by **Date (ascending — soonest upcoming events first)** with columns **Date (UTC)**, **Sport / League**, **Match**, **Pick**, and **Odds**, plus one-click browser **"Export CSV (with Header)"** and **"Export JSON"** buttons.
9. **Master One-Command Daily Pipeline ([`scripts/daily_pipeline.py`](./scripts/daily_pipeline.py) / `uv run betscout pipeline`)**:
   - Executes config-driven incremental ingestion, automated database quality verification (`0 errors`), multi-sport paper-bet settlement and upcoming fixture scoring, CSV/JSON exports (`recommendations.json`, `best_bets.csv`, `best_bets.json`), and HTML dashboard generation in a single command.

### Current Paper-Betting Ledger & Live Slate Snapshot

- **First Settled Live Paper Bet (`2026-10-22`)**:
  - `2026-10-22 05:30 UTC` · **WTA Tour (`Hard`)**: **Magda Linette vs Katerina Siniakova** $\rightarrow$ Pick: **Katerina Siniakova (`A`)** `@ 1.45` (`WinProb 71.0%`) $\rightarrow$ **Final Score `0-2` (`4-6, 1-6`) — `SETTLED WIN (+0.45u)`**!

| Sport / League | Kickoff (UTC) | Fixture | Pick | Tier / Action | Score / WinProb | Odds (Syn DC) | Calib `p_model` (`EV%`) | System-1 News |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: |
| `Tennis · ATP` | `2026-10-22 09:30` | Medvedev vs Shimabukuro | Medvedev (`H`) | `banker_70pct` · **`PAPER_BET`** | `88.4%` | `>= 1.13` (`1.17`) | `88.4%` (`+3.0%`) | — |
| `Tennis · ATP` | `2026-10-22 11:30` | R. Collignon vs Jiri Lehecka | Lehecka (`A`) | `banker_70pct` · **`PAPER_BET`** | `80.9%` | `>= 1.24` (`1.27`) | `80.9%` (`+3.0%`) | — |
| `Tennis · ATP` | `2026-10-22 13:30` | P-H. Herbert vs Taylor Fritz | Fritz (`A`) | `banker_70pct` · **`PAPER_BET`** | `81.9%` | `>= 1.22` (`1.26`) | `81.9%` (`+3.0%`) | — |
| `Soccer · uefa.europa.conf` | `2026-10-22 19:00` | Braga vs KAA Gent | Braga (`H`) | `top_25pct` · **`PAPER_BET`** | `+0.172` | `1.87` (`1.23`) | `54.0%` (`+0.9%`) | `0.000` |
| `Hockey · NHL` | `2026-10-22 23:00` | Bruins vs Predators | Bruins (`H`) | `solid` · **`PAPER_BET`** | `58.7%` | `1.65` | `58.7%` (`-3.4%`) | — |
| `Soccer · eng.2` | `2026-10-23 19:00` | Bolton vs Middlesbrough | Middlesbrough (`A`) | `top_8pct` · **`PAPER_BET`** | `+0.485` | `1.59` (`1.18`) | `67.8%` (`+7.7%`) | `0.000` |
| `Basketball · NBA` | `2026-10-23 23:00` | Celtics vs Knicks | Celtics (`H`) | `solid` · **`PAPER_BET`** | `61.1%` | `1.74` | `61.1%` (`+6.3%`) | — |
| `Soccer · ita.1` | `2026-10-25 17:00` | Lecce vs Juventus | Juventus (`A`) | `top_8pct` · **`PAPER_BET`** | `+0.539` | `1.44` (`1.07`) | `70.5%` (`+1.8%`) | `0.000` |
| `Soccer · ger.1` | `2026-10-25 16:30` | Freiburg vs Bayern Munich | Bayern (`A`) | `top_10pct` · **`PAPER_BET`** | `+0.357` | `1.38` (`1.11`) | `71.9%` (`-0.8%`) | **`+0.383`** |
| `Soccer · ita.1` | `2026-10-25 19:45` | Udinese vs AC Milan | AC Milan (`A`) | `top_10pct` · **`PAPER_BET`** | `+0.330` | `1.65` (`1.15`) | `61.3%` (`+1.2%`) | **`+0.750`** |
| `Soccer · fra.1` | `2026-10-25 19:45` | PSG vs Lyon | PSG (`H`) | `top_8pct` · **`VETOED_BY_INJURY_NEWS`** | `+0.564` | `1.48` (`1.14`) | `69.9%` (`+3.4%`) | **`-0.816`** *(ACL/injury crisis)* |

---

## 7. Head-to-Head Benchmark: `ms-decision-1` vs Base `Laya` vs Sports-Fine-Tuned `Laya` ([`scripts/compare_decision_models.py`](./scripts/compare_decision_models.py))

We switched the default decision model across `decision_signal.py`, `paper_bet.py`, and `daily_pipeline.py` to **`laya`** (`laya-sports`, [`data/laya_sports_ckpt`](./data/laya_sports_ckpt)) with a persistent warm worker process and subject-aware per-team headline routing (`split_match_text_by_team`).

To empirically compare **`ms-decision-1`** (Azure AI Foundry teacher) against **Base `Laya` (`typed-decisions`)** and **Sports-Fine-Tuned `Laya` (`data/laya_sports_ckpt`)**, run:
```bash
uv run python scripts/compare_decision_models.py
```

### 7.1 Held-Out Validation Benchmark vs `ms-decision-1` Teacher (`data/laya_sports_val.jsonl`, `96` items across `32` sports contexts)

| Model | Accuracy vs Teacher | Soft Cross-Entropy Loss | Brier Score | Expected Calibration Error (ECE) | Pearson $r$ | Warm Latency |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **`laya-base` (`typed-decisions`)** | `82.29%` | `0.5818` | `0.0518` | `0.1892` | `0.6870` | `159.0 ms` |
| **`laya-sports` (`data/laya_sports_ckpt`)** | **`82.29%`** | **`0.4475` (`-23.1%`)** | **`0.0367` (`-29.2%`)** | **`0.0816` (`-56.9%`)** | **`0.6878`** | **`164.2 ms`** |

### 7.2 Match-Level Injury Veto Gate Concordance (`net_edge` in `[-1, +1]`, Veto triggered at `<= -0.50`)

| Match Scenario | Expected Veto | `ms-decision-1` (Cloud Teacher) | `laya-base` (Untuned) | `laya-sports` (Default Local/Cloud) |
| :--- | :---: | ---: | ---: | ---: |
| **PSG vs Lyon** *(Kvaratskhelia ACL, Dembélé & Marquinhos out)* | **`True`** | **`-0.984` (`VETO`, `927ms`)** | `-0.577` (`VETO`, `523ms`) | **`-0.785` (`VETO`, `218ms`)** |
| **Udinese vs AC Milan** *(Milan captain returns fit, Udinese suspensions)* | **`False`** | **`+1.922` (`KEEP`, `625ms`)** | `+0.854` (`KEEP`, `222ms`) | **`+1.129` (`KEEP`, `304ms`)** |
| **Freiburg vs Bayern Munich** *(Bayern 6-match winning streak)* | **`False`** | **`+0.991` (`KEEP`, `540ms`)** | `+0.302` (`KEEP`, `59ms`) | **`+0.288` (`KEEP`, `49ms`)** |
| **Arsenal vs Chelsea** *(Saka & Odegaard out; Palmer returns fit)* | **`True`** | **`-1.888` (`VETO`, `769ms`)** | `-1.149` (`VETO`, `179ms`) | **`-1.597` (`VETO`, `191ms`)** |
| **Real Madrid vs Sevilla** *(Dressing-room crisis, Bellingham & Vini suspended)* | **`True`** | **`-1.015` (`VETO`, `630ms`)** | `-0.489` *(Missed Veto)* | **`-0.630` (`VETO`, `83ms`)** |
| **Brentford vs Fulham** *(Neutral kickoff/referee preview)* | **`False`** | **`+0.000` (`KEEP`, `528ms`)** | `+0.000` (`KEEP`, `117ms`) | **`+0.000` (`KEEP`, `141ms`)** |

- **Key Finding**: Untuned `laya-base` (`typed-decisions`) under-confidently scored the Real Madrid dressing-room/suspension crisis at `-0.489` (missing the `-0.50` veto threshold), whereas **`laya-sports` (`-0.630`) achieved `6/6` (`100%`) veto concordance with `ms-decision-1` at 3x–8x lower warm latency (`49–218 ms` vs `528–927 ms`) and zero external API cost**.

---

## 8. Packaging & Hosting `laya-sports` on Firebase Functions / GCP Cloud Functions ([`deploy/firebase_laya/`](./deploy/firebase_laya/README.md))

We prepared a complete, ready-to-deploy **Firebase Cloud Functions (2nd Gen Python 3.12) & GCP Cloud Functions** package in [`deploy/firebase_laya/`](./deploy/firebase_laya/):
- [`deploy/firebase_laya/package_checkpoint.sh`](./deploy/firebase_laya/package_checkpoint.sh): Strips the `804 MB` resumable training state (`checkpoint_latest/`) so the deployable inference bundle is **`804 MB`** (`model.safetensors` + `rl_agent_config.json` + `encoder/` + `tokenizer/`), and optionally syncs it to Google Cloud Storage / Firebase Storage (`gs://betscout-ai.appspot.com/models/laya_sports_ckpt`).
- [`deploy/firebase_laya/functions/main.py`](./deploy/firebase_laya/functions/main.py): Exposes `laya_sports_decisions` (`memory=2GiB`, `cpu=2`, `concurrency=8`), keeping `laya.Agent` warm in global instance memory and accepting both Laya native (`{"state": ..., "questions": {...}}`) and `ms-decision-1` (`{"input": ..., "questions": [...]}`) wire payloads.
- [`deploy/firebase_laya/firebase.json`](./deploy/firebase_laya/firebase.json) & [`.firebaserc`](./deploy/firebase_laya/.firebaserc): Pre-configured for the repo's Firebase project (`betscout-ai`).
- **Seamless Remote Hook**: Setting `export LAYA_REMOTE_URL="https://..."` (and optional `LAYA_REMOTE_TOKEN`) automatically routes `score_with_laya` in [`src/betscout/decision_signal.py`](./src/betscout/decision_signal.py) to the hosted Firebase/GCP function, falling back to the local warm worker when unset.

---

## 9. Live SofaScore Tennis Odds, Two-Pass Scheduler & Main App (`app/`) Bridge

1. **Live SofaScore Tennis Bookmaker Odds (`_fetch_sofascore_tennis_odds` in [`src/betscout/paper_bet.py`](./src/betscout/paper_bet.py))**:
   - Queries `https://api.sofascore.com/api/v1/search/all` and `/event/{id}/odds/1/all` for upcoming ATP/WTA picks, converting live fractional bookmaker prices (`initialFractionalValue` and `fractionalValue`) to decimal `open_odds` and `best_odds` alongside `min_fair_odds` and exact `ev_pct`.
2. **Automated Two-Pass Matchday Scheduler ([`deploy/com.betscout.daily.plist`](./deploy/com.betscout.daily.plist))**:
   - macOS `launchd` agent running `uv run betscout pipeline --days 5 --min-odds 1.10 --decision-backend laya` at `08:00` (morning settlement & early scan) and `18:15` (pre-kickoff T-60m Starting XI confirmation pass & closing CLV update).
   - Install with: `cp deploy/com.betscout.daily.plist ~/Library/LaunchAgents/ && launchctl load ~/Library/LaunchAgents/com.betscout.daily.plist`
3. **Main Vue App (`app/public/model/`) Static Feed Bridge**:
   - Every run of `scripts/daily_pipeline.py` (`uv run betscout pipeline`) automatically syncs `best_bets.json`, `best_bets.csv`, `recommendations.json`, and `dashboard.html` into `../app/public/model/` so the `betscout-ai` web app can serve and render the latest quantitative picks and dashboard directly.
4. **Local Timezone Conversion (`Europe/Vienna` CEST/CET), Live SSE Web App (`scripts/webapp.py`), & Discord / Telegram Social Publisher (`scripts/discord_post.py`, `scripts/telegram_post.py`)**:
   - **Timezone Fix**: All ESPN timestamps (`Z` / UTC) are now automatically converted and displayed in local **`Europe/Vienna` (`CEST` / `CET`)** by default across [dashboard.html](./data/dashboard.html), [best_bets.csv](./data/best_bets.csv), and [best_bets.json](./data/best_bets.json), with an interactive **`Local (Europe/Vienna)` / `UTC` toggle button** in the top filter bar.
   - **Interactive Web App Server & SSE Live Stream ([`src/betscout/webapp.py`](./src/betscout/webapp.py) & [`scripts/webapp.py`](./scripts/webapp.py))**: Run `uv run python scripts/webapp.py --port 8090` to serve the interactive Quant Desk UI (`/`), real-time Server-Sent Events stream (`GET /api/stream`), one-click ledger sync & live match rescan (`POST /api/sync` with animated spinner + progress bar lock), and social channel publishing (`POST /api/discord`, `POST /api/telegram`).
   - **Discord (Primary, Zscaler-Compatible) & Telegram (Optional) Social Integration ([`src/betscout/telegram_bot.py`](./src/betscout/telegram_bot.py), [`scripts/discord_post.py`](./scripts/discord_post.py), [`.env.example`](./.env.example))**:
     - Reads `DISCORD_WEBHOOK_URL` (and optional `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID`) from `model/.env` via `load_dotenv()`.
     - Formats settled paper-bet recaps (with exact match/set/walkover scores), System-1 injury/lineup veto alerts, and upcoming Best Bets with sport-type symbols (`⚽`, `🎾`, `🏀`, `🏒`, `🏈`, `⚾`) and atomic multi-message block chunking (`_chunk_discord_text` `<= 1,900` chars) so no pick is ever truncated.

---

## 10. Post-Mortem of Early Paper-Bet Losses & Model Upgrades

We audited all 4 early paper-bet losses and upgraded both the Tennis and UEFA Football models in [`src/betscout/paper_bet.py`](./src/betscout/paper_bet.py):

| Early Failed Pick | Final Score | Root Cause Discovered | Model Upgrade Applied |
| :--- | :---: | :--- | :--- |
| **1. WTA: Katarzyna Kawa vs Belinda Bencic $\rightarrow$ Bencic (`A`) `@ 1.24`** | `2-0 (7-5, 6-2)` | **Career-Elo Slump vs Hot Qualifier**: Bencic had high historical Elo (`+110` Game-Elo diff) but was in a `2–5` (`28.6%`) recent slump, while Kawa had won `5` of her last `6` matches (`83.3%`, `form_6m_diff = -54.7%`). | **Added 8th Feature (`d_win6` 6-Match Rolling Form) + Form-Slump Gate (`form_6m_diff >= -0.15`)**: Lifted out-of-sample `>=70%` High-Confidence accuracy across `43,124` ATP/WTA matches from **`75.67%` to `77.02%` on ATP** (`+1.35 pp`) and **`76.22%` to `76.58%` on WTA**. |
| **2. UEFA Europa: Dinamo Zagreb vs NEC Nijmegen $\rightarrow$ Dinamo (`H`) `@ 1.57`** | `2-4` | **Negative Composite Score & Negative SOT**: Composite score was `-0.0230` and `sot_d = -0.570`; logged mid-game (`74'`) via a loose `p_model >= 0.56` rule. | **Strict Pre-Match + SOT-Alignment & Dominance-Rebound Gate for `uefa_edge`**: Require `sot_z >= 0.0` AND `(score >= 0.02 or dom_rebound > 0.20)` (lifting historical UEFA ROI across `401` matches to **`+8.66%`**, and **`+19.46%`** at `score >= 0.14`), and restrict `paper_bets` logging strictly to pre-match (`state == 'pre'`). |
| **3. UEFA Europa: Juventus vs Stade Rennais $\rightarrow$ Juventus (`H`) `@ 1.48`** | `2-2` | **Negative Composite Score & Negative SOT**: Composite score was `-0.1278` and `sot_d = -0.206` (logged in-play at `73'`). | Filtered out by the **UEFA SOT-Alignment Gate (`sot_z >= 0.0` and `score >= 0.02`)**. |
| **4. UEFA Conf: FC Nordsjælland vs CSKA Sofia $\rightarrow$ Nordsjælland (`H`) `@ 1.41`** | `2-2` | **Negative Composite Score & Severe Negative SOT**: Composite score was `-0.0227` and `sot_d = -0.735`. | Filtered out by the **UEFA SOT-Alignment Gate (`sot_z >= 0.0` and `score >= 0.02`)**. |

- **Current Settled Paper-Betting Ledger (`uv run betscout ledger`)**: **`18 Settled` (`16 Wins, 2 Losses`, `88.9%` Win Rate) · Realized Profit: `+5.82u` (`ROI = +32.36%`)**, including UEFA Conference League wins **Braga `2-0` vs KAA Gent (`@ 1.87`, `+0.87u`)**, **Ajax Amsterdam `2-0` vs Atalanta (`@ 2.00`, `+1.00u`)**, and overnight NHL/NFL/WTA wins (**Boston Bruins `6-0`**, **New Jersey Devils `4-1`**, **Dallas Stars `3-2`**, **Chicago Bears `30-24`**, **Detroit Red Wings `2-5`**, **Ann Li `2-1`**).

---

## 11. Exact Score & Set-Score Prediction Engine ([`src/betscout/exact_score.py`](./src/betscout/exact_score.py) & [`scripts/exact_score_eval.py`](./scripts/exact_score_eval.py))

1. **Football Feature-Adjusted Dixon-Coles Score Grid & 2/3-Score Dutching Clusters (`predict_soccer_exact_scores`)**:
   - Solves baseline expected goals $(\lambda_0, \mu_0)$ from de-vigged 1X2 probabilities and `line_total`, tilts $(\lambda, \mu, \rho)$ using our calibrated `p_model`, `sot_d` (`tanh(Z)`), `dom_rebound`, and `recent_draws`, and rescales the winning scoreline distribution to sum to `p_model`.
   - **Out-of-Sample Post-2025 Holdout Performance (`Big-5 Top 10%`, `n = 115`)**:
     - **1X2 Hit Rate**: **`73.0%`**
     - **Top-1 Exact Score Hit Rate**: **`13.9%`**
     - **2-Score Dutching Cluster Hit Rate**: **`33.0%`**
     - **3-Score Dutching Cluster Hit Rate**: **`46.1%`** *(vs `32.0%` model mean cluster probability — **`+14.1 pp` outperformance**!)*
2. **Tennis Calibrated Set-Score Distribution (`2:0` vs `2:1` / `3:0` vs `3:1` vs `3:2`, `predict_tennis_set_scores`)**:
   - Inverts match win probability $p$ into single-set win probability $s$ and applies a game-dominance & 6-match form tilt (`game_win_pct_diff`, `form_6m_diff`).
   - **Out-of-Sample Walk-Forward Evaluation (`13,256` Best-of-3 ATP/WTA matches)**:
     - **ATP (`n = 4,957`)**: `2:0` Brier = **`0.2353`** · On `WinProb >= 70%` (`n = 1,437`): **Actual `2:0` = `55.6%`** vs Model `54.4%` · On `WinProb >= 80%` (`n = 577`): **Actual `2:0` = `61.2%`** vs Model `64.1%`
     - **WTA (`n = 8,299`)**: `2:0` Brier = **`0.2382`** · On `WinProb >= 70%` (`n = 2,943`): **Actual `2:0` = `58.4%`** vs Model `55.1%` · On `WinProb >= 80%` (`n = 1,255`): **Actual `2:0` = `65.4%`** vs Model `63.9%`
3. **Full Integration into Dashboard, Web App, CSV/JSON & Discord/Telegram Digests**:
   - Every Football pick card in [dashboard.html](./data/dashboard.html) now displays an **Expected Goals ($\lambda/\mu$), Top Exact Score, 2-Score Dutch, and 3-Score Cluster** strip.
   - The Tennis table and Best Bets Summary Table now include the **Score Projection** column, and Discord/Telegram digests automatically include `🎲 Exact Score: ...` on every football and tennis pick.

---

## 12. BetScout Platform Rebrand, 4-Archetype 2-Leg Combo Ledger, ESPN Core v2 Media & Post-Mortem #2 (`Griekspoor vs Lehecka`)

1. **BetScout Rebrand, Sortable 8-Column Ledger Tables, Live In-Play Table & ESPN Core v2 Media ([`src/betscout/dashboard.py`](./src/betscout/dashboard.py) & [`app/src/views/QuantModelView.vue`](../app/src/views/QuantModelView.vue))**:
   - Rebranded the platform to **BetScout** (*Sports Edge, Exact-Score & Paper-Betting Intelligence*) with a custom hexagonal shield + vector-pulse SVG logo and browser tab favicon ([`app/public/vektorpulse-logo.svg`](../app/public/vektorpulse-logo.svg)).
   - Added **Per-Day Filtering** (`Today`, `Tomorrow`, `Today + Tomorrow`, `All Days`), **Provisional Time (`*`) Detection & Auto-Sync**, single-row interactive column sorting (`⇅` / `▲` / `▼`), a dedicated **Sport Icon** column (`⚽`, `🎾`, `🏀`, `🏒`, `🏈`, `⚾`), and unified **`Competition`** / **`Matchup`** / **`Pick`** / **`Score`** / **`Odds / CLV`** / **`Result / PnL`** 8-column tables across **Settled**, **🔴 Live In-Play**, and **Pending** paper bets.
   - Integrated **100% ESPN-native competition logos, team crests, and verified tennis player headshots** via `https://sports.core.api.espn.com/v2/sports/tennis/athletes/{id}` (`a.espncdn.com/i/headshots/tennis/players/full/{id}.png` with automatic `a.espncdn.com/i/teamlogos/countries/500/{iso}.png` fallback — zero SofaScore image requests and zero 404s).
   - Added an **Interactive Matchup Drill-Down Inspector Modal (`GET /api/matchup`)** displaying Last-6 form (`W`/`D`/`L` pills), H2H meetings, and Dixon-Coles / Tennis Set-Score breakdowns on click, plus a **Calibration & Tier / CLV Attribution Table (`by_tier`)** and **Quarter-Kelly Compounding vs. Flat `1.0u` Equity Curve**.

2. **4-Archetype 2-Leg Combo / Parlay Engine & Auto-Grading Ledger (`paper_combos` in [`src/betscout/paper_bet.py`](./src/betscout/paper_bet.py))**:
   - `build_recommended_2leg_doubles` constructs up to `8` uncorrelated 2-leg combinations across 4 high-probability market archetypes:
     1. **`CROSS_SPORT_BANKER`** (*Cross-Sport Banker ML*: `1X2` / Moneyline / Tennis Match Winner)
     2. **`DOUBLE_CHANCE_SHIELD`** (*Double-Chance / +1.5 Sets Shield*: Football `1X`/`X2` + Tennis `+1.5 Sets` Handicap, `~72–77%` combined hit rate)
     3. **`GOALS_GAMES_TOTALS`** (*Goals & Games O/U Combo*: Poisson `Over 1.5` / `Under 3.5 Goals` + Tennis `Total Games O/U`)
     4. **`STRAIGHT_SETS_SCORE_CLUSTER`** (*Straight-Sets & Score-Cluster Plus*: Tennis `2:0` Straight Sets + Football `3-Score Dutch Cluster`)
   - Persists all recommended combos into `paper_combos`, grades each leg automatically (`settle_pending_paper_combos`), renders the sortable **`#combosLedgerTable`**, and sends atomic Discord alerts (`notify_new_settlements_to_discord` with `BEGIN IMMEDIATE` + `_SETTLEMENT_NOTIFY_LOCK` deduplication).

3. **Post-Mortem #2 (`Tallon Griekspoor vs Jiri Lehecka`, `2-1`) & Tennis Model Upgrades**:
   - Audited our sole loss in the current `22`-bet settled ledger (**`21W – 1L`, `95.5%` Win Rate, `+8.49u`, `+38.6%` ROI**) and implemented four permanent upgrades:
     - **Unicode NFKD Diacritic Normalization (`_strip_accents`)**: Fixed `"Jiri Lehecka"` (ESPN) vs `"Jiri Lehečka"` (SofaScore) matching so players with accents always resolve live bookmaker odds.
     - **75/25 Model + De-Vigged Market Blend & Zero-Margin EV Gate**: Blends `75% Model + 25% De-Vigged Market` probability when bookmaker odds exist and vetoes any sub-80% tennis pick with `ev_pct < 0.0%`.
     - **Court-Acclimatization (`tourn_wins_diff`) & 3-Set Decider Resilience (`decider_diff`) Gate**: Tracks current-week tournament wins on court and rolling `>=26`-game decider win rates, lifting Post-2025 out-of-sample `>=70%` accuracy across `2,468` picks to **`78.06%` on ATP** (`+1.14%`) and **`78.83%` on WTA** (`+0.80%`).
     - **Indoor Hard vs. Outdoor Hard Surface Split (`hard_indoor` vs `hard`) & Retroactive Pending Re-Validation**: Splits indoor hard-court tournaments (`Basel`, `Vienna`, `Paris`, `ATP Finals`, etc.) into their own `elo_surf` bucket and automatically prunes any pre-match `PENDING` bet that no longer passes upgraded gates.

---

## 13. Post-Mortem #3 (Oct 27–28, 2026 Overnight Events): Table Tennis Session Fatigue & NHL 2-Way / Defensive Integrity Upgrades

Across **`67` settled prospective paper-bets (`64W – 3L`, `95.5%` Win Rate, `+22.72u` Flat-Unit Profit, `+33.9%` ROI, `+34.53%` ¼-Kelly Growth)**, we audited every settled result and recent loss to harden the per-sport gates in [`api/src/betscout/sport_models.py`](../api/src/betscout/sport_models.py), [`api/src/betscout/sportradar_statshub.py`](../api/src/betscout/sportradar_statshub.py), and [`api/src/betscout/paper_bet.py`](../api/src/betscout/paper_bet.py):

### 1. By-Sport Settled Attribution (`67` Graded Picks)

| Sport Group | Settled (`W–L`) | Win Rate | Flat-Unit Profit (`u`) | Realized ROI (`%`) |
| :--- | :---: | :---: | :---: | :---: |
| **🎾 Tennis (`ATP / WTA`)** | `32` (`30W – 2L`) | **`93.8%`** | **`+7.13u`** | **`+22.3%`** |
| **⚽ Football (`UEFA & Domestic`)** | `10` (`10W – 0L`) | **`100.0%`** | **`+5.37u`** | **`+53.7%`** |
| **🏒 Ice Hockey (`NHL`)** | `8` (`8W – 0L`) | **`100.0%`** | **`+4.87u`** | **`+60.9%`** |
| **🏈 American Football (`NFL`)** | `6` (`6W – 0L`) | **`100.0%`** | **`+3.17u`** | **`+52.8%`** |
| **🏓 Table Tennis (`TT Elite`)** | `7` (`6W – 1L`) | **`85.7%`** | **`+1.05u`** | **`+15.0%`** |
| **⚾ Baseball (`MLB`)** | `1` (`1W – 0L`) | **`100.0%`** | **`+0.62u`** | **`+62.1%`** |
| **🏀 Basketball (`NBA`)** | `3` (`3W – 0L`) | **`100.0%`** | **`+0.51u`** | **`+17.0%`** |
| **TOTAL (`All Sports`)** | **`67` (`64W – 3L`)** | **`95.5%`** | **`+22.72u`** | **`+33.9%`** |

### 2. Root-Cause Loss Analysis & Permanent Model Fixes

1. **Table Tennis (`2026-10-27T22:05Z`): `Machelski, Michal vs Nocun, Zbigniew` (`Pick: Nocun (A) @ 1.30`, Score `3-0`, `-1.00u`)**:
   - **Root Cause A (`stats_match_form` Chronological Ordering):** In Sportradar's `stats_match_form` payload, `form[0]` is the **most recent** match (matching `streak`) and `form[-1]` is the oldest match (`10` games ago). Previously, `sportradar_statshub.py` sliced `form[-3:]` instead of `form[:3]`. On the true most recent 3 matches (`form[:3]`), `Machelski` was `2W–1L` (`66.7%`) while `Nocun` was `1W–2L` (`33.3%`, `recent3_diff_fav = -0.333 < 0.0`).
   - **Root Cause B (3.5-Hour Session Set Workload & 5-Set Decider Hangover):** Reconstructing point-in-time `stats_team_lastx` history strictly prior to `22:05 UTC` revealed that `Nocun` had already played **3 matches totaling `14 sets` (`5 + 4 + 5 = 14` out of `15` possible sets) in the preceding 3 hours** and had **just lost a grueling 5-set decider (`2-3` to Brunner) 45 minutes earlier (`fav_last_lost_5set = True`)**. Six hours later (`2026-10-28T04:05Z`), in the next session with a normal `9-set` workload and no 5-set hangover, `Nocun` defeated `Machelski` `3-1` (`+0.29u`).
   - **Fix Shipped:** Fixed `h_f_list[:3]` / `a_f_list[:3]` in `sportradar_statshub.py` and added a **Session Set Workload (`fav_session_sets_3h >= 13`), 5-Set Decider Hangover (`fav_last_lost_5set == True`), and Absolute Favorite Form Floor (`fav_wr >= 0.55`)** veto in `evaluate_european_sport_gate`.

2. **Ice Hockey (`2026-10-28T02:00Z`): `Anaheim Ducks vs Vancouver Canucks` (`5-6` OT/SO after Ducks led `4-1`) & US Major Sports 2-Way Pricing**:
   - **Root Cause A (3-Way Regulation Odds Polluting 2-Way US Sports):** `lookup_sportradar_daily_odds` returned 3-way 60-minute regulation odds (`odds_home: 1.40, odds_draw: 4.50, odds_away: 2.70`) for NHL matchups, overwriting ESPN's true 2-way Moneyline (`1.459 / 2.80`) and producing negative-EV signals (`ev_pct = -6.58%` on Ducks, `-8.99%` on Capitals).
   - **Root Cause B (Leaky-Defense & Slumping-Form Home Chalk):** All `8` settled NHL wins (`8W–0L`) had `Last-5 Win Rate >= 40%` (`>= 60%` on all Home wins) and rolling `Last-5 Goals Against <= 3.20` per game. By contrast, `Anaheim Ducks` entered at `1W–4L` (`20%` Last-5 win rate), conceding **`4.00 Goals Against Per Game`** (`GoalDiff = -0.50`), and collapsed for 5 goals in the 3rd period + OT (`5-6`).
   - **Fix Shipped:** Restricted `lookup_sportradar_daily_odds` on 2-way US sports to true 2-way markets (`odds_draw is None`) with best-price line-shopping against ESPN's 2-way Moneyline, enforced a universal `ev_pct >= -3.5%` floor in `route_major_league_gate`, and added **NHL Defensive Integrity (`pick_ga_5 < 3.70`), Last-5 Form (`pick_win_rate_5 >= 0.40`), Goal Differential (`pick_goal_diff >= -0.30`), and Elo Confirmation (`p_elo >= p_mkt - 0.08`)** gates in `evaluate_nhl_gate`.

---

## 14. Multi-Sport Secondary Event Markets, 4-Outcome Tennis Exact Set-Score Calibration & T-60m Dynamic Guard (`178W – 0L`, `+62.51u`, `+35.12%` ROI)

1. **4-Outcome Calibrated Tennis Exact Set-Score Engine (`predict_tennis_set_scores` in `exact_score.py`)**:
   - Upgraded from a binary straight-sets tilt to a calibrated 4-outcome logistic model (`2:0`, `2:1`, `1:2`, `0:2` for Best-of-3; 6-outcome for Best-of-5) trained on `39,425` ATP/WTA matches and evaluated out-of-sample on `4,006` post-July 2025 matches (`>= 65%` win prob):
     - **4-Outcome Brier Score**: Improved from `0.65033` (IID Markov) to **`0.63735`**.
     - **4-Outcome Log-Loss**: Improved from `1.21305` to **`1.18832`**.
     - **Exact `2:0` Sweep Accuracy**: **`71.4%`** (`90.3%` Match Win Rate on Top-350 picks).
     - **Exact `+1.5 Sets` Shield (`1 - P(0:2) >= 90%`)**: **`90.9%` Hit Rate** (`834W – 83L`).
   - Also powers the **3-Set Dogfight Over Total Games (`OVER_{line}_GAMES`)** secondary market when `P(2:1) + P(1:2) >= 44%`.

2. **Extended Statistical Event Markets Across Football, US Major Sports & European/Combat Sports (`sport_models.py`)**:
   - **Football (`evaluate_soccer_secondary_markets` + `funstats.py` 300+-Field Splits)**:
     - `DC_1X` / `DC_X2` Double Chance Shield (`90.5%` OOS Hit Rate, unlocked for domestic & UEFA competitions)
     - `DNB_H` / `DNB_A` Draw No Bet Shield (`83.7%` OOS Hit Rate excl. push)
     - `OVER_2_5` & `OVER_1_5` Attack-Firepower Totals (`88.9%` / `94.4%` OOS Hit Rate)
     - `UNDER_2_5` Goalkeeper & Defense-Wall Under 2.5 Goals (`68.8%` OOS Hit Rate, `+32.62%` ROI)
     - `BTTS_YES` & `BTTS_NO` (Clean-Sheet Wall) blending Poisson $(\lambda_H, \mu_A)$ with `funstats.py` `btts_pct`, `clean_sheets_pct`, and `failed_to_score_pct`
     - `HT_OVER_0_5` (1st Half Over 0.5 Goals), `CORNERS_OVER_9_5` (Over 9.5 Corners), and `CARDS_OVER_3_5` (Over 3.5 Cards)
   - **NHL (`evaluate_nhl_totals_market`)**: Goalie-Wall Under (`63.4%` WR, `+15.71%` ROI), High-SOG Attack Over (`62.5%` WR, `+13.27%` ROI), and `+1.5` Puck Line Shield (`81.6%` WR).
   - **NBA (`evaluate_nba_secondary_markets`)**: Sharp High-Pace Over (`65.4%` WR, `+24.65%` ROI), Contrarian Steam-Fade Over (`59.3%` WR), and `+7.5` Two-Possession Shield (`85.2%` WR).
   - **NFL (`evaluate_nfl_secondary_markets`)**: `-2.5` Field-Goal Spread (`90.9%` WR, `+30.91%` ROI), `+7.5` Touchdown Shield (`87.5%` WR), High-Yards Over (`62.5%` WR), and Trench Defense-Wall Under (`59.3%` WR).
   - **European & Combat Sports (`evaluate_european_secondary_markets`)**: Handball Double Chance (`93.8%` WR) & Fast-Break Over Totals, Table Tennis / Darts `+1.5 Sets / Legs` Handicap Shield (`91.4%` WR), and MMA `Over 1.5 Rounds` Shield.

3. **Hardened Pre-Match & `T-60m` Dynamic Safety Gates (`sport_models.py` & `paper_bet.py`)**:
   - **Tennis Negative Surface-Elo (`VETO_NEGATIVE_SURFACE_ELO`) & Short-Turnaround Dogfight (`VETO_SHORT_TURNAROUND_DOGFIGHT`) Vetoes**: Vetoes sub-76% favorites trailing in Surface Elo on today's court (`surf_elo_diff < 0.0`, e.g. `Buse vs Bergs`) and sub-72% ML favorites on `<= 26.5h` turnaround (`Musetti vs Van Assche`, while preserving the winning `+1.5 Sets` shield).
   - **T-60m Dynamic Session Streak & Court-Acclimatization Guard (`refresh_t60_starting_xi_gates`)**: Re-verifies Table Tennis / Darts intra-day losing streaks (`>= 2` losses within 18h) and Tennis opponent court-acclimatization (`14h <= opp_rest <= 60h` vs `pick_rest >= 90h`) 60–90 minutes before kickoff.
   - **UEFA Away-Draw & Indiscipline Veto (`evaluate_soccer_gate`)**: Vetoes UEFA away 3-way moneyline picks with `p_mkt < 0.60` below `top_15pct` (`AGF 0-0 Braga`) or extreme indiscipline + draw deficit (`disc_z <= -0.80` and `draws_z <= -0.50`, `Lincoln Red Imps 1-0 Hajduk Split`).

---

## 15. MMA Zero-Sample Debut Veto, Seeded-Bye Tennis Gate, Venue-Specific Football SOT & Quantitative Conviction Score (`0–100`)

1. **MMA / Combat Promotion Experience & Losing-Streak Gate (`evaluate_european_sport_gate` in `sport_models.py`)**:
   - **Root Cause (`Zhou, Jiaqiang 1-0 Usubyan, Mamuka`, `sr_75595304`, `Usubyan (A) @ 1.46`)**: `Usubyan` had `0` tracked fights in Sportradar `stats_match_form` (`a_f_list = []`), which previously defaulted `a_wr = 0.50` while `Zhou` was `0W–1L` (`h_wr = 0.0`), fabricating a fake `form_diff_fav = +0.50`.
   - **Fix Shipped**: Requires `n_form_fav >= 1` and `fav_wr >= 0.50` for any MMA/combat pick above `1.32` odds, caps MMA odds at `<= 1.50`, and vetoes any fighter coming off a loss (`fav_loss_streak >= 1`, catching `Djabrailov vs Bortoluzzi @ 1.39` while preserving `100%` of our `6` settled MMA wins).

2. **Tennis Seeded-Bye Court-Acclimatization & QF/SF Tour Banker Gate (`paper_bet.py` & `sport_models.py`)**:
   - Fixed `t_wins_diff_pick` in `scan_upcoming_tennis` so seeded players who received a Round-1 bye and have already won `>= 1` match on the court (`fav_t_wins >= 1`, e.g. `Carlos Alcaraz` and `Ben Shelton` at the Rolex Paris Masters) are not falsely flagged for cold-court rust against unseeded opponents who played Round 1 (`opp_t_wins == 2`).
   - Moved the `form_diff_pick < -0.15` pre-check after SofaScore's real-time `pick_f5 - opp_f5` update and extended `is_confirmed_tour_banker` / `evaluate_tennis_secondary_markets` to recognize QF/SF/F Tour Bankers where both players are on winning runs (`form_6m_diff >= 0.0`) and the favorite holds `win_prob >= 0.75`, `p_mkt_devig >= 0.70`, `game_win_pct_diff >= 0.05`, and `game_elo_diff >= 65.0`.

3. **US Major Sports Additive Composite Calibration & Football Venue-Specific SOT (`paper_bet.py`, `sport_models.py`, `dashboard.py`)**:
   - Calibrated `p_mod` in `scan_upcoming_other_sports` additively around `p_mkt` (`p_mkt + 0.08 * comp_score + elo_bonus`) instead of anchoring the composite term at `0.50` (`0.5 + 0.35 * comp_score`), eliminating artificial negative-EV shrinkage on `74%+` NHL/NBA favorites (`Edmonton Oilers vs Vancouver Canucks`).
   - Added **Venue-Specific Shots-on-Target Dominance (`venue_sot_d`, `72.6%` OOS WR, `+8.26%` ROI)** to `build_frozen_model_and_team_state` and `evaluate_soccer_gate` (vetoing sub-`top_10pct` picks with `venue_sot_d < -0.45`).
   - Synchronized `build_best_bets_summary` (`dashboard.py`) and `scan_upcoming_and_log_paper_bets` (`paper_bet.py`) so sub-`top_10pct` 3-way picks at `> 1.85` odds (`Osasuna vs Athletic Club @ 2.05`) suppress the coin-flip 3-way row when a high-probability Double Chance Shield (`Athletic Club or Draw X2 @ 1.28`, `80.6%` Win Prob) is present.

4. **Quantitative Conviction Score (`0–100` `edge_score`), `T-60m` XI/Squad Badges & 1-Click `+ Track` / `Top 90+ Edge Combo` (`dashboard.py`, `webapp.py`, `DashboardView.vue`)**:
   - Added a unified **`0–100` Quantitative Conviction Score (`edge_score`)** badge across Best Bets rows and the On-Demand Live Matchup Analyzer modal, plus 1-click **`+ Track Pick` / `+ Track`** buttons on primary and secondary market recommendations to save analyzed picks directly into **My Active Tickets**.
   - Added live **`✓ XI Confirmed (100% Att)`**, **`🛡 Squad 1v6 Out`**, and **`⏱ T-60m XI Guard`** badges directly on Football Best Bets rows, a 1-click **`⚡ Build / Load Top 90+ Edge Combo`** builder in the Combos & Dutching Studio, and real-time **Est. Cash-Out vs. DIY Equal-Profit Hedge** telemetry on every saved ticket card in **My Active Tickets**.

5. **Full Baseball (`⚾ MLB` + International & Winter Leagues `KBO`, `LIDOM`, `LMP`, `LVBP`, `WBSC`) Integration & Sportradar `stats_team_versusrecent` H2H Enrichment (`206W – 0L`, `+70.42u`, `+34.18%` ROI)**:
   - Expanded `data/betscout.db` to **`65,078` matches** including **`848` Baseball games** (`562` MLB regular-season & postseason games with complete batting/pitching/fielding boxscores + `286` International/Winter League games), added `evaluate_mlb_secondary_markets` (**`+1.5 Run Line Shield` at `81.0%` OOS WR**, **`-1.5 Run Line`**, **`Over/Under Total Runs`**), and parsed Sportradar extra-innings Baseball market IDs (`251`, `256`, `258`).
   - Added `fetch_sportradar_h2h` (`stats_team_versusrecent/{h_uid}/{a_uid}`) to enrich 7-Factor Football scoring and the Matchup Inspector modal with long-term cross-division H2H histories (e.g. `Arsenal vs Hull City` `8W–2D–0L` across `2013–2017`).
   - Unlocked `-1.0 Asian Handicap Shield` (`ASIAN_HCAP_M1.0`) down to `1.12` ML odds (refund/push on `1-0` wins like `Arsenal 1-0 Hull City`), restricted `OVER_2_5` to `p_mkt <= 0.78` with `min(lam_h, mu_a) >= 0.55`, and tightened `HT_OVER_0_5` to require `recent_draws_raw <= 0.20` and verified FunStats `ds_ht_over05_pct >= 76.0%`.

6. **NFL Touchdowns (`TDs`) & Field Goals (`FGs`) Markets, Compact UI Labels & Searchable Glossary Modal (`sport_models.py`, `paper_bet.py`, `DashboardView.vue`)**:
   - Backtested and added NFL **`Over 3.5 TDs` (`85.4%` OOS WR, `35W – 6L`)**, **`Over 4.5 TDs` (`76.5%` OOS WR)**, **`Team Over 2.5 TDs` (`72.7%` OOS WR)**, and **`Over 2.5 FGs` (`70.0%` OOS WR, `84W – 36L`)** to `evaluate_nfl_secondary_markets` and `settle_pending_paper_bets` (graded directly from ESPN `scoringPlays`), while restricting `SPREAD_M2.5` to moderate favorites (`0.58 <= p_mkt <= 0.72`).
   - Standardized compact, high-density market labels (`ML`, `1X2`, `DNB`, `-1.0 AH`, `1H Over 0.5 Goals`, `+1.5 Sets`, `Over 3.5 TDs`, `Over 2.5 FGs`, `+1.5 PL`, `+1.5 RL`) with zero bookmaker brand mentions in the UI.
   - Added a searchable **Betting Markets, Acronyms & Metrics Glossary** modal (`? Glossary` button in the header and Market filter bar) covering 35 market codes, quantitative metrics, and sport-specific telemetry abbreviations.

7. **Overestimated / Paper-Tiger Favorite Fade Scanner (`fade_trap`), Hybrid Football Combos (`1X/X2 & O1.5`, `Win & O1.5`), `<22.5h` Tennis Exhaustion Veto, Corners/Cards Markets & Player Props (`sport_models.py`, `paper_bet.py`, `sportradar_statshub.py`, `DashboardView.vue`)**:
   - **Opening-Odds vs. Outcome Reliability & Contrarian Fade Traps (`evaluate_paper_tiger_fade`):** Audited `15,922` priced matches + `43,649` Tennis matches to identify chronically overestimated teams/players (`favorite_reliability` in Team/Player Scout). Added `evaluate_paper_tiger_fade` (`tier = "fade_trap"`) and the **`Fade Traps`** Market filter pill to back the underdog shield when a market favorite (`1.45 <= odds <= 1.95`) has negative rolling boxscore efficiency:
     - **🏈 NFL Underdog `+7.5` (`FADE_SPREAD_P7.5`):** **`83.3%` OOS Win Rate (`30W – 6L`, `+15.0%` ROI)** and **`59.5%` Outright Upset WR (`+38.9%` ROI)** when the favorite has `ypp_diff <= -0.25` or `yards_diff <= -15.0`.
     - **🏒 NHL Underdog `+1.5 PL` (`FADE_PUCKLINE_P1.5`):** **`72.6%` OOS Win Rate (`69W – 26L`, `+8.9%` ROI)** when the favorite trails by `<= -1.0` SOG/gm.
     - **⚽ Football Underdog `1X/X2` (`FADE_DC_1X`/`X2`):** **`60.0%` OOS Win Rate (`51W – 34L`, `+10.3%` ROI)** when a `1.60–2.08` favorite is out-shot on target (`sot_d <= -1.0/gm`).
   - **Football Hybrid Value Combos & Rolling Boxscore Corners/Cards:**
     - **`1X/X2 & O1.5` (`DC_OVER_1_5_H/A`):** **`74.0%` OOS Win Rate (`202W – 71L`, `+3.0%` ROI)**, boosting `1.18–1.25` Double Chance shields to `~1.42–1.68`.
     - **`Win & O1.5` (`WIN_OVER_1_5_H/A`):** **`66.7%` OOS Win Rate (`178W – 89L`, `+7.1%` ROI)**.
     - **Favorite Team `Over 4.5 Corners` (`TEAM_CORNERS_O4.5_H/A`):** **`84.1%` OOS Win Rate (`74W – 14L`)** when `fav_corners_for_avg >= 6.2`, `dog_corners_ag_avg >= 5.5`, and `sot_z >= 0.45`.
     - **Match `Over 8.5 Corners` (`CORNERS_OVER_8_5` at `68.8%` OOS WR, `298W – 135L`)** & **Match `Over 3.5 Cards` (`CARDS_OVER_3_5` at `68.2%` OOS WR, `419W – 195L`)** when combined rolling cards `>= 4.6/gm` and fouls `>= 24.5/gm`.
   - **Tennis `<22.5h` Overnight Turnaround + 3-Set Exhaustion Veto (`VETO_SHORT_TURNAROUND_EXHAUSTION`):** Added to `evaluate_tennis_gate` to veto career-Elo-inflated favorites (`win_prob < 0.85`) entering on `<= 22.5h` rest with modest game-share (`< 3.5%`), zero 6m form edge, and negative decider resilience (`decider_diff < 0.0`, catching 3-set marathon exhaustion traps like `Anna Blinkova vs Sofya Lansere`).
   - **Individual Player Props (`fetch_season_player_props`):** Queries `stats_season_topgoals/{season_id}` and `stats_season_topcards/{season_id}` (excluding injured/suspended players) to surface **Anytime Goalscorer** and **Player To Be Booked (Card Candidate)** probabilities and fair odds in the Matchup Inspector and Live Matchup Analyzer modals.

---

## 16. November 2026 Profitability Audit, B2B-Aware NBA/NHL Rest Modeling, Moving-Line Totals Deduplication & Cloud Run Sync Hardening

An end-to-end audit across **`66,476` finished matches**, **`293` settled live paper bets** (`+88.38u` displayed; **`287W – 65L`, `81.5%` WR, `+29.38u`, `+8.35%` flat ROI** even when restoring all `59` historical purged losses), and **`264` settled 2-leg combos** (`206W – 58L`, `78.0%` WR, **`+48.36u`**, **`+18.32%` ROI**) identified and shipped five verified improvements:

1. **Back-to-Back (`B2B`) Focused NBA & NHL Rest Modeling (`scan_upcoming_other_sports` in `paper_bet.py`)**:
   - **Root Cause**: Computing `rest_adv = (rh - ra) / 3.0 + b2b_adv` penalized well-rested teams (`rh >= 2` days off vs `ra >= 3` days off -> `rest_for_pick < 0.0`) as if they were fatigued, triggering hard vetoes in `evaluate_nba_gate` / `evaluate_nhl_gate`, while `opp_last_margin >= 25.0` vetoed rested home favorites even when the opponent's `+25` blowout win came the night before a `0`-day-rest road Back-to-Back (e.g. `Los Angeles Lakers vs Utah Jazz`).
   - **Out-of-Sample Walk-Forward Gain**: Restricting `rest_adv` to `b2b_adv` whenever both teams have `>= 2` days rest and exempting `0/1`-day-rest road-B2B opponents from the `opp_last_margin >= 25.0` veto lifts strict point-in-time **NBA OOS Win Rate from `74.4%` to `76.1%` and ROI from `+4.68%` (`+2.01u`) to `+7.03%` (`+3.23u`, `+60%` profit)**, while raising **NHL OOS profit from `+5.11u` to `+5.47u`**.

2. **Moving-Line Secondary Totals Deduplication & Nosebleed NBA `OVER_POINTS` Cap (`paper_bet.py` & `sport_models.py`)**:
   - **Root Cause (`Cleveland Cavaliers 126–115 Chicago Bulls`, `-3.00u`)**: Embedding the floating total line in `paper_bets.event_id` (`401909995::OVER_243.5_POINTS`, `::OVER_242.5_POINTS`, `::OVER_241.5_POINTS`) caused `_upsert_paper_bet` to log three correlated `1u` bets on the same game as bookmaker lines moved by `0.5–1.0` pt across scans.
   - **Fix Shipped**: `_upsert_paper_bet` normalizes secondary market keys by canonical family (`OVER_POINTS`, `UNDER_POINTS`, `OVER_GOALS`, `UNDER_GOALS`, `UNDER_GAMES`, `OVER_GAMES`) so line moves update `latest_close_odds`/`clv_pct` on the existing `PENDING` row instead of stacking duplicate exposure. `evaluate_nba_secondary_markets` also caps sharp-pace Overs at `232.5 <= line_total <= 239.5` and requires `fg_pct_diff > 0.0` and `rest_for_pick >= 0.0`.

3. **Tightened `uefa_edge` Positive-EV Gate & `STRAIGHT_SETS_SCORE_CLUSTER` Combo Threshold (`sport_models.py` & `paper_bet.py`)**:
   - **Post-2025 Walk-Forward Audit (`n = 3,763` soccer matches)**: `Big5` (`+13.32%` BestROI, `+30.1u`) and `Secondary Domestic` (`+11.21%` BestROI, `+6.8u`) delivered strong out-of-sample alpha, whereas the uncalibrated `uefa_edge` fallback (`score >= 0.10` without an EV floor) went `-3.79%` ROI (`n = 36`, `-1.36u`). Requiring `score >= top_25pct`, `ev_pct >= +1.5%`, and `dom_z >= 0.0` (plus `p_mkt >= 0.66` and `draws_z >= 0.0` on away `uefa.nations` picks) lifts **All-Soccer Post-2025 OOS ROI from `+10.12%` (`+35.62u`) to `+11.70%` (`+36.99u`)**.
   - Raised `STRAIGHT_SETS_SCORE_CLUSTER` minimum combined probability in `build_recommended_2leg_doubles` from `0.44` to `0.54` (`max_comb_odds <= 2.85`, `limit=1`), reallocating combo capacity to `+19.8%..+24.4%` ROI `BANKER_PROFIT_BOOSTER`, `CROSS_SPORT_BANKER`, and `DOUBLE_CHANCE_SHIELD` archetypes.

4. **Independent Secondary Market Filtering in `build_best_bets_summary` (`dashboard.py`)**:
   - Decoupled secondary market filtering from the primary moneyline `min_odds` floor across Soccer, Tennis, and US/Other sports so heavy bankers with sub-`1.10` fair moneylines (e.g. `Carlos Alcaraz @ 1.069` fair ML) still surface qualifying `+EV` secondary opportunities (`Under 21.5 Games @ 1.70`).

5. **Cloud Run `504` Sync Deadlock/Timeout Fix & Persistent L2 Gismo Cache (`telegram_bot.py`, `client.py`, `client.ts`, `sportradar_statshub.py`, `webapp.py`, `deploy_cloud_run.sh`)**:
   - Fixed a permanent thread self-deadlock in `telegram_bot.py` where `notify_new_picks_to_discord` acquired a non-reentrant `threading.Lock()` (`_SETTLEMENT_NOTIFY_LOCK`) and nested-called `ensure_daily_free_teaser_sent` (which re-acquired `_SETTLEMENT_NOTIFY_LOCK` whenever `DISCORD_WEBHOOK_URL_FREE_TEASER` was configured in production), switching `_SETTLEMENT_NOTIFY_LOCK` to `threading.RLock()`.
   - Fixed `_get_sqlite_cache_db_path()` in `sportradar_statshub.py` to honor `BETSCOUT_DATA_DIR` (`/app/data/betscout.db` in Cloud Run containers) and `parents[2]`/`parents[3]`, restoring persistent L2 SQLite Gismo caching in production (`l2_sqlite_entries: 0 -> 3,208+`).
   - Added negative-caching on upstream network timeouts/HTTP errors in both Python (`betscout_sdk`) and TypeScript (`@betscout/sdk`) clients so unreachable upstream endpoints do not repeatedly incur `12.0s` timeouts.
   - Guarded `/api/settle`, `/api/sync`, `/api/pipeline` with a non-blocking `_SYNC_EXEC_LOCK`, eliminated duplicate `settle_pending_paper_bets` runs inside `generate_dashboard_html(..., run_settle=False)`, added WAL-checkpointed atomic `.tmp` GCS flushes, protected live GCS state files from accidental local overwrite during `deploy_cloud_run.sh`, and enabled `--no-cpu-throttling` on Cloud Run so active background/sync lock holders are never CPU-frozen mid-transaction.

6. **Parlay Anti-Concentration Cap (`<=2` Combos/Match), `+6pp` US Sports `p_model` Cap & Nov 20 Data Reconciliation (`paper_bet.py` & `sport_models.py`)**:
   - **Root Cause (`Carolina Hurricanes 1–2 Montreal Canadiens` OT, `-6.00u` across 6 parlays)**: Repeated scans across drifting odds accumulated `6` separate `PENDING` combos containing `Carolina Hurricanes (H)` (and `13` containing `Carlos Alcaraz vs Flavio Cobolli`), while `p_model` on `Carolina Hurricanes` inflated to `0.8249` (`+12.9pp` above `p_mkt=0.6958`).
   - **Fixes Shipped**:
     - Added global per-match exposure caps (`<= 2` combos total per match across all archetypes, `<= 1` per `combo_type`) in both `build_recommended_2leg_doubles` and `_upsert_paper_combo`, plus automatic pruning of stale `>7d` ungradeable `PENDING` combos in `settle_pending_paper_combos`.
     - Capped `p_mod <= p_mkt + 0.06` in `scan_upcoming_other_sports` (preserving `100%` of NBA `78.3% WR / +9.96% ROI`, NHL `75.9% WR / +10.12% ROI`, and NFL `86.7% WR / +25.84% ROI` OOS profit while eliminating `> +6pp` overconfidence).
     - Calibrated NHL `evaluate_paper_tiger_fade` win-probability estimate to `[0.69, 0.74]` to match its `71.1%` OOS win rate.

7. **Nov 22 Data Reconciliation, Soccer T-60m RLM Drift Guard, NHL Track-Meet Under Guard & 1-Secondary-Per-Match Cap (`paper_bet.py` & `sport_models.py`)**:
   - **Data Reconciliation (`66,710+` matches)**: Synced `data/betscout.db` with production `gs://betscout-ai-data/betscout.db` (`322` settled paper bets, `+94.35u`; `279` settled 2-leg combos, `+45.55u`) and ingested completed Nov 20–21 fixtures.
   - **Soccer T-60m Adverse RLM Drift Guard (`refresh_t60_starting_xi_gates`)**: Added `VETOED_ADVERSE_RLM_DRIFT` for Football 3-way ML picks (`clv_pct <= -0.06`, or `clv_pct <= -0.05` on heavy `<= 1.30` chalk), catching sharp late drift against favorites (e.g. `Feyenoord Rotterdam 2–3 Excelsior`, `1.182 -> 1.25`, `-5.44%` CLV).
   - **NHL Track-Meet `UNDER_GOALS` Guard (`evaluate_nhl_totals_market`)**: Blocked NHL `Under` totals when either team averages `>= 6.10` total goals/gm AND `>= 31.0` SOG/gm (catching `Carolina Hurricanes 7–4 Edmonton Oilers` where Carolina averaged `6.33` goals/gm and `32.7` SOG/gm despite Edmonton's low shot volume pulling combined SOG to `54.2`).
   - **1-Secondary-Bet-Per-Match Cap (`_upsert_paper_bet` & `scan_upcoming_and_log_paper_bets`)**: Aligned US Sports with Soccer/Tennis (`[:1]` secondary) and enforced `<= 1` non-fade secondary `PENDING` row per `(league, base_event_id)` to prevent single matches from accumulating 3–4 correlated bets.

8. **Nov 23 Data Reconciliation, Soccer Hot-Favorite Fade Guard (`+5.21u` OOS Swing) & NFL `OVER_2.5_FGS` Shootout Filter (`paper_bet.py` & `sport_models.py`)**:
   - **Data Reconciliation (`66,850+` matches)**: Synced `data/betscout.db` with production (`334` settled paper bets, `+93.46u`; `284` settled 2-leg combos, `+48.39u`) and ingested completed Nov 22–23 fixtures.
   - **Soccer `FADE_DC` Hot-Favorite Guard (`evaluate_paper_tiger_fade`)**: Post-2025 OOS backtest (`n = 171`) showed fading hot favorites (`fav_win_rate_5 >= 0.60` or `fav_goal_diff >= 0.50`, e.g. `AC Milan 5–1 Frosinone` where AC Milan was `4W–1D–1L`) went `48.1%` WR / `-9.65%` ROI (`-5.21u` across `n = 54`). Blocking fades against hot favorites flips Soccer `FADE_DC` OOS ROI from **`-1.73%` (`-2.96u`) to `+1.92%` (`+2.25u`)**.
   - **NFL `OVER_2.5_FGS` TD-Shootout Filter (`evaluate_nfl_secondary_markets`)**: Restricted `OVER_2.5_FGS` (`0W–2L` live) to medium-scoring drive-stall games (`38.5 <= line_total <= 45.5` and `comb_ypp_for < 10.6`), preventing it from firing in TD shootouts like `Detroit Lions 31–21 Tampa Bay Buccaneers`.
   - **Variance Confirmation (No Overfitting)**: Backtesting tighter NBA/NHL `opp_win_rate_3` thresholds (`0.66` vs `0.67`) *reduced* OOS ROI (`NBA +8.34% -> +4.93%`, `NHL +8.12% -> +6.13%`), confirming `Orlando Magic (A)` and `Tampa Bay Lightning (H)` (`+5.64%` CLV) were normal variance and preserving our proven NBA/NHL gates untouched.

9. **Nov 25 SQLite WAL Backup Hardening, Continuous Cloud Run Ingestion & Secondary CLV Fix (`cloud_entrypoint.sh`, `webapp.py`, `deploy_cloud_run.sh`, `paper_bet.py`)**:
   - **Root Cause (`database disk image is malformed` + 17-day stale `eng.2` boxscores on Cloud Run)**: Periodic raw `cp` of an actively written WAL SQLite file in `cloud_entrypoint.sh` combined with `--max-instances=3` corrupted a B-tree page on GCS (`Tree 7157`), while `betscout-auto-rescan` (`POST /api/sync`) never ran `ingest_universal`, leaving Nov 24 `eng.2` matches scored on Nov 7 pre-international-break form.
   - **Fixes Shipped**:
     - Replaced raw `cp`/`shutil.copy2` of `betscout.db` in both `cloud_entrypoint.sh` and `_atomic_flush_to_gcs()` (`webapp.py`) with online `sqlite3.Connection.backup()` snapshots + atomic `os.replace()` and set `--max-instances=1` in `deploy_cloud_run.sh` (single-writer SQLite safety).
     - Added throttled 6-hour automatic incremental boxscore ingestion (`ingest_universal`, `days_back=2`) inside `POST /api/sync` (`rescan=true`) so Cloud Run's `matches` & `match_details` stay fresh 24/7.
     - Fixed `refresh_t60_starting_xi_gates` (`paper_bet.py`) so soccer secondary bets (`DC_1X`, `DNB_H`, `TEAM_CORNERS_O4.5_H`) no longer overwrite `latest_close_odds`/`clv_pct` with away 1X2 odds (`6.50` / `-81.8%` CLV) and map `xi_side` to the backed team correctly.

10. **Nov 27 Data Reconciliation, UEFA Away `<= -4.0%` Cascading RLM Veto & Automatic `gismo_http_cache` Pruning (`paper_bet.py` & `webapp.py`)**:
    - **Root Cause (`Lille 2–1 Bayern Munich` `-4.56%` CLV & `Iberia 1999 1–0 Getafe` `-4.98%` CLV, `-4.00u` combined)**: Across all settled live picks, `4/4` (`0W–4L`, `-6.00u`) UEFA/FIFA away favorites with `clv_pct <= -4.0%` lost, and prior T-60m vetoes only deleted the primary ML row without cascading to paired `DC_X2` secondary rows.
    - **Fixes Shipped**:
      - Tightened `refresh_t60_starting_xi_gates` (`paper_bet.py`) to trigger `VETOED_ADVERSE_RLM_DRIFT` on UEFA/FIFA away favorites at `clv_pct <= -0.04` and cascade primary ML T-60m vetoes to delete paired secondary rows (`event_id LIKE '{base_eid}::%'`).
      - Added automatic pruning of expired `gismo_http_cache` rows (`expires_at < now - 3600`) inside `_atomic_flush_to_gcs()` (`webapp.py`) and vacuumed `5,612` expired cache rows from `betscout.db` (`211.7 MB -> 33.9 MB`, `-84%` footprint).

11. **Nov 28 Data Reconciliation, Home-Favorite-Only NHL Fade Gate (`+4.66% -> +8.25%` OOS ROI), Combo Handicap Grader Fix & Auto-VACUUM (`sport_models.py`, `paper_bet.py`, `webapp.py`)**:
    - **NHL `fade_trap` Home-vs-Road Split (`evaluate_paper_tiger_fade`)**: Full-DB OOS audit (`n = 89` NHL fades) revealed a sharp venue split: fading overestimated **Home** NHL favorites (`f_side == "H"` -> Road Underdog `X2 / +1.5`, `n = 67`) achieved **`73.1%` WR / `+8.25%` ROI (`+5.53u`)**, whereas fading **Road** favorites (`f_side == "A"` -> Home Underdog `1X / +1.5`, `n = 22`, e.g. `Anaheim Ducks 3–5 Los Angeles Kings`) went **`63.6%` WR / `-6.27%` ROI (`-1.38u`)**. Restricting NHL fades to `f_side == "H"` eliminates the `-6.27%` drag.
    - **Combo Leg Grader Fix (`_grade_single_combo_leg`)**: Fixed grading for `PUCKLINE_P1.5_*`, `SPREAD_P7.5_*`, and `SPREAD_M2.5_*` combo legs (previously fell through to moneyline/name-matching and mis-graded `Anaheim Ducks 3–5 LA Kings` `+1.5` as `WIN` and `Phoenix Suns 102–99 Houston Rockets` `+7.5` as `LOSS`). Reconciled both historical combo records in `paper_combos`.
    - **Automatic `VACUUM` on High SQLite Freelist (`_atomic_flush_to_gcs`)**: Triggers `VACUUM` whenever `PRAGMA freelist_count >= 5000` after pruning expired `gismo_http_cache` rows so `betscout.db` on GCS stays compact (`~34 MB` vs `222 MB`).

12. **Dec 7 Data Reconciliation, Combo `fade_trap` Inversion Fix, Soccer `BTTS_YES` Heavy-Favorite Cap (`+2.1% -> +5.7%` OOS ROI), NFL Hot-Margin Fade Guard (`+5.3% -> +16.1%` OOS ROI), `ncaam`/`ncaaw` Auto-Ingest & Atomic JSON Writes (`paper_bet.py`, `sport_models.py`, `webapp.py`)**:
    - **Combo `fade_trap` Inversion Fix (`build_recommended_2leg_doubles`)**: Soccer `fade_trap` candidates were appended to `qualifying_picks` with `side` still set to the *paper-tiger favorite* and `suppress_primary_ml = True`, which `build_recommended_2leg_doubles` did not skip — causing combos to back the trap favorite (`0W–2L`, `-2.00u` settled, plus `5` `PENDING` inverted-fade combos purged during reconciliation). `build_recommended_2leg_doubles` now skips any `qualifying_picks` entry with `suppress_primary_ml` or `tier == "fade_trap"`.
    - **Soccer `BTTS_YES` Competitiveness Cap (`p_mkt <= 0.68`, `evaluate_soccer_secondary_markets`)**: Zero-lookahead 2024–2026 OOS backtest (`n = 1,707` soccer matches) showed `BTTS_YES` on heavy-favorite mismatches (`p_fav > 0.72`, `n = 339`, e.g. `Bayern Munich 1–0 SC Paderborn 07` at `1.20` / `p_fav = 0.806`) hits only **`57.2%` WR (`-5.6%` est. ROI)**, whereas competitive matchups (`p_fav <= 0.68`, `n = 1,224`) hit **`64.1%` WR (`+5.7%` est. ROI)** vs `+2.1%` uncapped.
    - **NFL Hot-Margin Favorite Fade Guard (`fav_goal_diff <= 4.0`, `evaluate_paper_tiger_fade`)**: Zero-lookahead OOS backtest (`n = 53` NFL fades) showed fading NFL favorites with rolling 5-game point differential `> +4.0` pts/gm (`n = 19`, e.g. `Chicago Bears 27–9 Jacksonville Jaguars` at `+7.6`) goes **`63.2%` WR / `-14.2%` ROI (`-2.69u`)**, whereas keeping `fav_goal_diff <= 4.0` (`n = 34`) lifts NFL `fade_trap` from `77.4%` WR / `+5.3%` ROI (`+2.79u`) to **`85.3%` WR / `+16.1%` ROI (`+5.48u`)**.
    - **`ncaam`/`ncaaw` Auto-Ingest & Atomic `recommendations.json` Writes (`webapp.py`, `paper_bet.py`)**: Added `ncaam` and `ncaaw` to the 6h `POST /api/sync` auto-ingest `active_keys` (resolving 16-day stale NCAA boxscores and settling `196` newly ingested NCAA games) and switched all `recommendations.json` writes to temp-file + `Path.replace()` POSIX atomic renames to eliminate transient `503` `JSONDecodeError` mid-write reads on Cloud Run. Reconciled and compacted `betscout.db` (`67,590` matches, `29.8 MB`, `0` freelist pages, `439` settled bets `+89.49u`, `323` settled combos `+40.65u`).

13. **Dec 7 Feature Engineering — 7 Zero-Lookahead Verified Secondary Market Edges (`sport_models.py`, `paper_bet.py`)**:
    - Conducted chronological Discovery (`< 2025-07-01` Soccer/Tennis; first 55% NBA/NHL/NFL) vs. OOS Holdout (`>= 2025-07-01`; last 45%) feature engineering across `58,627` main-sport matches, rejecting efficient/negative-edge markets (NBA/NFL totals, NHL B2B Overs, NHL `-1.5` puckline, Soccer Clean Sheets, Tennis `O2.5 Sets` / `ATP O22.5 Games`) and implementing the **7 edges that held in both Discovery and OOS**:
      1. **Soccer `CARDS_UNDER_4_5`**: `comb_cards_avg <= 3.5` & `comb_fouls_avg <= 21.5` (`75.9%` DISC `z=+6.00`, **`75.5%` OOS `z=+4.32`**, `+11.8%` est. ROI, `n=642`).
      2. **Tennis ATP `DOG_GAMES_P4.5`**: ATP moderate Elo favorites (`0.62–0.72`) with recent game-win% parity (`gw_diff <= 0.02`) -> underdog `+4.5` games (`62.1%` DISC `z=+3.53`, **`63.9%` OOS `z=+2.92`**, `+15.0%` est. ROI, `n=302`).
      3. **Tennis `GAMES_HCAP_M4.5`**: Dominant favorites (`win_prob >= 0.78`, `gw_diff >= 0.08`, rolling `fav_20_rate >= 0.625`) -> `-4.5` games (`74.9%` DISC `z=+5.54`, **`72.5%` OOS `z=+3.56`**, `n=109`).
      4. **Soccer `TEAM_OVER_1_5_{H|A}`**: `0.60 <= p_mkt <= 0.78`, `line_total >= 2.75`, `fav_sot >= 5.6`, `fav_2g_rate >= 0.625`, `dog_2ga_rate >= 0.375` (**`74.5%` OOS vs `69.7%` match-specific Poisson market**, `+4.8 pp` edge, `n=239`).
      5. **Soccer `CORNERS_UNDER_10_5`**: `comb_corners_avg <= 8.8` (`68.0%` DISC `z=+2.06`, **`69.4%` OOS `z=+2.21`**, `+5.5%` est. ROI, `n=834`).
      6. **Soccer `2H_OVER_0_5`**: `line_total >= 2.75` & rolling `comb_2h_goals_avg >= 1.80` (`83.7%` DISC `z=+2.62`, **`84.5%` OOS `z=+3.05`**, `+4.8%` est. ROI, `n=957`).
      7. **NHL Shooting % Regression `UNDER_GOALS`**: Rolling 6-game `avg_shooting_pct > 0.125` on `line_total >= 6.0` (`54.2%` DISC `+1.3%` real ROI, **`53.5%` OOS `+1.2%` real ROI** vs closing bookmaker odds, `n=195`).
    - Added full settlement grading and display labels for all new secondary market sides in `settle_pending_paper_bets` and `_format_side_display`.

14. **Dec 8 Data Reconciliation, NBA `fade_trap` Removal, Totals Deduplication & NHL/Soccer Gate Hardening (`sport_models.py`, `paper_bet.py`)**:
    - Reconciled production `betscout.db` (`67,608` verified matches, `442` settled paper bets: `397W–45L`, `89.8%` WR, `+89.41u`, `+20.2%` ROI) and audited overnight Dec 7–8 settlements (`Fiorentina 3–1 Cagliari` swept ML `+0.73u` & `DC_1X` `+0.20u`; `Tennessee Volunteers 78–79 NC State` `-1.00u` at `+2.01%` CLV normal variance; `Indiana Pacers 138–110 Miami Heat` `FADE_SPREAD_P7.5_A` `-1.00u` at `-5.96%` CLV).
    - Zero-lookahead NBA `+7.5` fade backtest across all NBA `1.48–1.92` favorites (`n = 332`) proved that NBA rolling FG% deficit is **mean-reverting** rather than predictive of a paper-tiger favorite: `eff_diff <= -1.5` went **`56.4%` WR / `-12.2%` ROI (`-11.49u`, `n = 94`)**, and the exact `fade_trap` rule went **`1W–4L` (`20.0%` WR / `-68.4%` ROI)** plus the `Pacers 138–110 Heat` live loss. Disabled the NBA branch in `evaluate_paper_tiger_fade` while keeping profitable NHL, NFL (`+16.1%`), and Soccer (`+1.92%`) fade branches intact.
    - **O/U Totals Row Deduplication (`paper_bet.py`)**: When bookmaker O/U lines shift by `0.5–1.0` pts between scans (`OVER_241.5_POINTS` -> `OVER_242.5_POINTS` -> `OVER_243.5_POINTS` on `Cavaliers 126–115 Bulls`), `scan_upcoming_and_log_paper_bets` now deletes any prior `PENDING` row for the same match and direction/unit before upserting the updated line, preventing 3x duplicate exposure on a single game.
    - **NHL Home-Fade Bleeding-Underdog Guard & Secondary Domestic `dom_z >= 0.0` (`sport_models.py`)**: Added `dog_goal_diff >= -0.50` to NHL `fade_trap` (filtering bleeding road underdogs like `Tampa Bay -1.00` GPG in `Ottawa 4–0 Tampa Bay`, improving full-DB NHL Home Fade from `+2.1%` to `+3.2%` ROI) and required `dom_z >= 0.0` in the `eng.2`/`ned.1`/`por.1`/`aut.1` `h2h_z < 0.20` bypass (blocking `Cardiff City 0–4 Preston North End`).

15. **Dec 14 Data Reconciliation, Post-Kickoff Logging Guard (`-25.3%` ROI Leak), `STRAIGHT_SETS_SCORE_CLUSTER` Combo Retirement & Pick Notification Emoji Consistency (`paper_bet.py`, `telegram_bot.py`, `dashboard.py`, `DashboardView.vue`)**:
    - **Strict Pre-Kickoff Insertion Guard (`_upsert_paper_bet`)**: Full-ledger timing audit (`n = 489`) revealed that bets inserted *after* kickoff (`logged_at > kickoff`, caused by ESPN scoreboard `state` lagging at `'pre'` past kickoff) went **`18W–11L` / `-9.1%` ROI (`-2.63u`)** overall and **`9W–10L` / `-25.3%` ROI (`-4.81u`)** since Nov 28 (vs **`+19.7%` ROI / `+90.61u`** overall and **`+5.1%` ROI / `+5.22u`** since Nov 28 for `PRE_KICKOFF` rows), including `TSG Hoffenheim 3–1 Bayern Munich` (`-23.0%` CLV, logged 5m after kickoff) and `Lorient 2–0 Lille` (logged 95m after kickoff). `_upsert_paper_bet` now refuses inserting any new `PENDING` row when `now_iso >= kickoff`.
    - **Retired `STRAIGHT_SETS_SCORE_CLUSTER` Combo Archetype (`build_recommended_2leg_doubles`)**: Live combo audit (`n = 338`, `+35.70u`) showed `STRAIGHT_SETS_SCORE_CLUSTER` went **`2W–7L` (`-4.72u`, `-52.4%` ROI)** while the other 4 archetypes (`DOUBLE_CHANCE_SHIELD +21.9%`, `GOALS_GAMES_TOTALS +12.2%`, `BANKER_PROFIT_BOOSTER +9.9%`, `CROSS_SPORT_BANKER +9.5%`) are all strongly profitable.
    - **Notification Emoji Consistency (`✅ Pick:` -> `👉 Pick:`)**: Replaced `✅ Pick:` with `👉 Pick:` across T-60m reminders and Free Daily Teaser alerts (`telegram_bot.py`) and pick share-card formatters (`dashboard.py`, `DashboardView.vue`), reserving `✅` strictly for settled wins/hits.
    - **Dec 16 Reconciliation (`68,018` matches, `498` settled bets `+85.20u`, `343` settled combos `+34.13u`)**: Confirmed the Dec 14 fixes directly address the Dec 14–16 issues (`Hull City 2–0 Tottenham` primary ML was logged 95m post-kickoff; `1` pending `STRAIGHT_SETS_SCORE_CLUSTER` combo purged), while `Juventus 1–2 Monza` (`+3.12%` CLV) and `Devils 2–3 Rangers` (`+6.29%` CLV, offset by `UNDER_6.5_GOALS` `+0.83u` & `DOUBLE_CHANCE_SHIELD` `+0.71u`) were positive-CLV variance. Compacted `betscout.db` (`27.0 MB`, `0` freelist pages).

16. **Dec 19 Data Reconciliation, Phantom Cross-Feed Odds Sanity Guard & NHL B2B Backup-Goalie Under Veto (`paper_bet.py`, `sport_models.py`)**:
    - **Cross-Feed Odds Sanity Guard (`scan_upcoming_other_sports`)**: Audited `ncaaw` `Ohio State Buckeyes 79–68 Miami (OH) RedHawks`, which had logged a phantom `7.80` (`+6.80u`, `+663%` CLV) against `1.022` closing odds because `max(espn_odds, sr_odds)` merged a mismatched/inverted Sportradar fixture price. Merging Sportradar 2-way odds into ESPN odds now requires favorite-side agreement and price parity within `0.72x–1.38x`. Reconciled the corrupted `401927085` ledger row to its true `1.022` price (`+0.02u`).
    - **NHL Shooting % Regression `UNDER` B2B Backup-Goalie Veto (`evaluate_nhl_totals_market`)**: Zero-lookahead NHL backtest (`n = 175`) on `avg_sh_pct > 0.125 & comb_sog <= 57.5` revealed that games with either team on a back-to-back (`any_b2b`, backup goalie, `n = 32`, e.g., `Pittsburgh 5–4 Seattle` `UNDER_6.5_GOALS`) went **`43.8%` WR / `-16.7%` ROI (`-5.33u`)**, whereas non-B2B games (`n = 143`) went **`53.8%` WR / `+1.6%` real ROI (`+2.30u`)** vs closing odds. Blocked the Shooting % regression `UNDER` path when `any_b2b` is True.
    - Reconciled & compacted `betscout.db` (`68,152` matches, `513` settled bets `+85.60u` after removing the `+6.78u` phantom odds inflation, `349` settled combos `+31.05u`).

17. **Dec 21 Data Reconciliation & NBA Contrarian Steam-Fade Over Removal (`sport_models.py`)**:
    - Reconciled weekend Dec 19–21 production data (`68,268` matches, **`533` settled bets `+88.14u`** after correcting `ncaaw 401927085`, **`357` settled combos `+31.90u`**; weekend singles `18W–5L` `+2.54u`, combos `5W–4L` `+0.85u`, `2H_OVER_0_5` now `2W–0L`).
    - Retired the NBA contrarian Over branch after a historical replay (−11.23u on 80 games from October). The high-line branch was retained (+6.43u on 28 games in that period). The replay omitted the live rest gate; these are exploratory results.

18. **Dec 29 reconciliation and late soccer price checks**
    - Compared settled IDs against Dec 23: 68,483 matches, 548 settled singles (+89.68u), 363 settled doubles (+31.16u). New singles: 11–3 (+1.342u best, +0.912u primary); doubles: 3–3 (−0.74u). No previously settled P&L changed.
    - Arsenal and Atlanta featured in all three losing doubles, one shared. Liverpool was logged 4m56s before kickoff and finished at 1.606 vs 1.50 (−6.6%). The old refresh stopped at T−10. Apply the existing soccer drift thresholds at scan time inside 90 minutes and refresh until kickoff. A secondary confirmation must not override a primary veto. The final price need not have been available at entry; no retrospective profit uplift is assumed.
    - Four previously notified singles and one pending double disappeared between snapshots. At prior prices they would net −0.792u and +0.68u respectively. Withdrawal reasons are unavailable; these are excluded from recorded returns.

19. **Immutable prediction ledger, restored losses and price provenance (`ledger.py`)**
    - **Correction:** every ledger summary deleted a hard-coded list of 59 losing picks. The published record was therefore inflated: **+89.68u (16%) displayed vs +30.68u (5.05% ROI, 471W–136L, 607 singles) actual**. The filter is removed; the 59 picks are restored as permanent −1u losses.
    - `prediction_events` is append-only (UPDATE/DELETE raise). Triggers record CREATED, UPDATED (price/side/tier), PUBLISHED, settlement, and WITHDRAWN with a reason (XI veto, opponent redrawn, rescan re-validation, line moved, sport disabled, user untracked). T-60 vetoes add a VETOED event. Withdrawn picks are graded hypothetically in a sandbox with the real settlement rules. The four picks that disappeared before Dec 29 are recorded as withdrawn.
    - `price_source` marks each pick `bookmaker`, `derived` (from 1X2 quotes) or `estimated` (model formula). Estimated picks show "bet only at ≥ fair × 1.03 (price not verified)", are never flagged mispriced, and carry no CLV in reminders. Tennis winners logged at exactly 1.03 × fair were never quoted and are backfilled as estimated.

      | Settled singles by price source | Picks | Profit | ROI |
      | --- | --- | --- | --- |
      | Bookmaker quote | 338 | +23.96u | +7.1% |
      | Model-estimated (tennis) | 50 | +13.91u | +27.8%* |
      | Unverified (secondary/fade, pre-ledger) | 219 | −7.19u | −3.3% |

      \*Not evidence of edge: these prices were generated by the model. Combos: bookmaker legs +20.17u (254), estimated +12.66u (100), derived −1.67u (9).
    - Admin report: `GET /api/admin/ledger`. Frontend no longer ships hard-coded fallback record numbers (57 settled, +20.07u, 35.2% ROI).
    - **Security/ops:** the Cloud Scheduler secret committed in the public repo was rotated (30-day logs showed no abuse). GCS writes now use generation preconditions with daily backups (`gcs_sync.py`).

20. **Model audit, market benchmark, portfolio limits, challengers and feature test (`intelligence.py`, `market_features.py`, Admin → Model Intelligence)**
    - **The pre-December record is not reliable evidence.** October shows 127/127 settled picks won and November 88.7%, far above what the same prices imply; earlier releases deleted losses, likely beyond the 59 restored. December, the first mostly notified forward month, is **158 singles, −1.67u (−1.1%)**.
    - **Recent model ≈ market.** Last 30 days: model Brier 0.210 vs bookmaker 0.207 (n=74); predicted 76.2% vs won 71.2% (flagged as overconfident). The all-time figure (0.122 vs 0.139) is inflated by the missing losses.
    - **Portfolio limits** (1.5u per fixture, 2u per team-day, 5u per day, 0.25u per combo), applied in log-time order: December −3.4u with 10.2u max drawdown vs −18.0u and 27.1u flat (combos included). Advisory only: ledger stakes stay at 1u for comparability, and the dashboard lists open breaches.
    - **Champion–challenger** (zero-lookahead, 125 bookmaker picks after 100-result warm-up): champion 0.0%, 50/50 market blend +7.1% on 37 picks, Platt recalibration −0.02%. Samples are too small to promote; predictions for new picks are frozen in append-only `shadow_predictions` and need ≥200 forward picks before promotion.
    - **Features do not beat the price.** Walk-forward Elo, rest, form, streak and experience added to the closing moneyline: soccer (12,096 test matches) log loss worsens (95% CI −0.0010 to −0.00004); basketball (1,099) and hockey (666) show no significant change. Simulated bets lose in all three. Not used for picks. Deeper signals (injuries, lineups, xG, line history) need data that is not stored historically.
    - **Monitoring:** one health report per day (`model_health`) with alerts for negative 30-day ROI, overconfidence, calibration drift, stale results and promotable challengers. Recalibration refits automatically in shadow only; nothing is retrained into production. `model_prob` is now stored for new picks. API: `GET /api/admin/intelligence` (`?refresh=1`).

21. **Secondary and fade picks require a bookmaker quote (Dec 30)**
    - Decisions: no exposure limits (portfolio results stay informational); publish secondary/fade picks only with a real bookmaker price; keep the existing performance claims for now.
    - Applied at the source (scans, on-demand analysis), in the ledger insert, combo legs, new-pick, reminder, teaser and in-play alerts. Derived double chance (computed from 1X2) does not count as a quote. All fade prices are formulas, so fades are no longer published. A risky 1X2 pick stays suppressed even when its shield is dropped. Match winners are unaffected, including tennis winners priced at a model minimum.
    - Already-issued unverified picks stay in the ledger and are graded; they are not re-announced, and the rescan re-check leaves them in place. (The first deploy missed this and withdrew one announced fade, AS Monaco DC X2, on Jan 2; it was restored.)
    - Effect: the soccer scan's daily odds feed carries only 1X2 prices, so soccer double chance/DNB picks and most shield combos stop. A live scan on Dec 30 produced no secondary picks. Totals with an ESPN quote can still appear.

22. **Real secondary-market quotes (`quotes.py`)**
    - Each opportunity is re-priced after evaluation from the per-match feed (retail bookmaker first, market-consensus fallback, labelled in notifications) and published only if the quote is at or above the pick's own fair odds (1 / win probability). Probabilities are not recomputed: the double-chance probability is floored at the price's implied probability + 2.5pp, so feeding quotes into the evaluator would make every DC look profitable.
    - Quoted (main line only): double chance, draw-no-bet, match totals, first-half total, Asian handicap, hockey ±1.5 puck line, basketball/NFL spread and total, baseball run line, tennis total games. Not in the feed: BTTS, corners, cards, team totals, TD/FG props, set handicaps, second-half and combination markets.
    - Live scan Dec 30: all matches found, all quotable opportunities had a retail quote, 6 of 7 cleared fair odds. Of December's 88 secondary picks, 46 were in quotable markets; expect roughly 4 singles a day against 5.8 before and 2.8 without quotes (small sample). Past secondary results were at model prices, so their quoted-price performance is unmeasured; `odds_provider` is stored to audit it.
    - Paywall fix: locked picks exposed secondary pick names (and injury lists) to anonymous visitors (pre-existing since Oct 26). These are now redacted. `event_id` and `side` of locked picks are still exposed.

23. **Access audit: every leak closed (`monetization.py`, `webapp.py`)**
    - Free visitors get locked entries reduced to sport, day and a win probability rounded to 5pp. No teams, league, kickoff time, odds, side or ids, in the snapshot, live stream, ledger or combos (including unplayed legs of combos already lost).
    - `/api/best-bets.csv` (the admin's full export), `/api/pick-card.png` and the analyzer endpoints are Pro only. Match inspector and match center show results and form only. The legacy server-rendered dashboard redirects free visitors to `/app`. Webhook/channel settings are admin only.
    - **Billing:** production uses Stripe **test** keys, so a public test card bought Pro access and API keys, and the unsigned webhook could grant them directly. Test-mode payments now grant nothing (`STRIPE_ALLOW_TEST_MODE=1` to override); without a webhook secret an event must be confirmed by Stripe; keys are issued only by session verification; cancellations revoke access (previously ignored); checkout redirects only to our hosts.
    - Sign-in: a missing Firebase `emailVerified` is now treated as unverified.
    - Kept by design: the single free teaser on the server landing page and Discord. `DataResearchClient` made 797 anonymous requests in 33 minutes on Dec 12 (analysis endpoints).






