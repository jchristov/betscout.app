"""Walk-forward test of whether engineered features add information beyond bookmaker moneylines.

For each sport: features are computed only from matches that started earlier, a logistic model is
refit at every calendar month on all earlier matches, and predictions for that month are compared
with a market-only logistic baseline. A feature set is useful only if the paired log-loss
improvement's 95% interval is above zero. Nothing here changes picks.
"""

from __future__ import annotations

import math
import sqlite3
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path
from typing import Any

FEATURES = ("elo_diff", "rest_diff", "form_diff", "streak_diff", "experience")
MIN_TRAIN = 300
MIN_TEST = 300
BET_EDGE = 1.03  # simulated bet when model probability x price exceeds this


def _day(kickoff: str) -> datetime | None:
    try:
        return datetime.fromisoformat(kickoff.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def build_rows(matches: list[tuple]) -> list[dict[str, Any]]:
    """`matches` are (kickoff, home, away, outcome, odds_home, odds_draw, odds_away) sorted by kickoff."""
    elo: dict[str, float] = defaultdict(lambda: 1500.0)
    last: dict[str, datetime] = {}
    form: dict[str, deque] = defaultdict(lambda: deque(maxlen=10))
    streak: dict[str, int] = defaultdict(int)
    played: dict[str, int] = defaultdict(int)
    out = []
    for kickoff, home, away, outcome, oh, od, oa in matches:
        when = _day(str(kickoff))
        if when is None or outcome not in ("H", "D", "A"):
            continue
        inv = [1.0 / o for o in (oh, od, oa) if o and o > 1.0]
        if oh and oa and oh > 1.0 and oa > 1.0:
            p_home = (1.0 / oh) / sum(inv)
            if 0.01 < p_home < 0.99:
                rest = lambda t: min((when - last[t]).days, 14) if t in last else 7
                win_rate = lambda t: sum(form[t]) / len(form[t]) if form[t] else 0.5
                out.append({
                    "month": when.strftime("%Y-%m"),
                    "y": int(outcome == "H"),
                    "p_mkt": p_home,
                    "odds_home": float(oh),
                    "odds_away": float(oa),
                    "away_win": int(outcome == "A"),
                    "three_way": bool(od and od > 1.0),
                    "elo_diff": (elo[home] - elo[away]) / 400.0,
                    "rest_diff": (rest(home) - rest(away)) / 14.0,
                    "form_diff": win_rate(home) - win_rate(away),
                    "streak_diff": max(-5, min(5, streak[home] - streak[away])) / 5.0,
                    "experience": math.log1p(played[home]) - math.log1p(played[away]),
                })
        score = {"H": 1.0, "D": 0.5, "A": 0.0}[outcome]
        expected = 1.0 / (1.0 + 10 ** ((elo[away] - elo[home]) / 400.0))
        elo[home] += 20.0 * (score - expected)
        elo[away] -= 20.0 * (score - expected)
        for team, result in ((home, score), (away, 1.0 - score)):
            last[team] = when
            form[team].append(result)
            played[team] += 1
            if result == 0.5:
                streak[team] = 0
            else:
                step = 1 if result == 1.0 else -1
                streak[team] = streak[team] + step if streak[team] * step > 0 else step
    return out


def _logit(p: float) -> float:
    return math.log(p / (1.0 - p))


def walk_forward(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    from sklearn.linear_model import LogisticRegression

    months = sorted({r["month"] for r in rows})
    base_losses, aug_losses, bets = [], [], []
    for month in months:
        train = [r for r in rows if r["month"] < month]
        test = [r for r in rows if r["month"] == month]
        if len(train) < MIN_TRAIN or len({r["y"] for r in train}) < 2:
            continue
        y = [r["y"] for r in train]
        base = LogisticRegression(C=1.0, max_iter=1000).fit([[_logit(r["p_mkt"])] for r in train], y)
        aug = LogisticRegression(C=0.5, max_iter=1000).fit(
            [[_logit(r["p_mkt"])] + [r[f] for f in FEATURES] for r in train], y
        )
        p_base = base.predict_proba([[_logit(r["p_mkt"])] for r in test])[:, 1]
        p_aug = aug.predict_proba([[_logit(r["p_mkt"])] + [r[f] for f in FEATURES] for r in test])[:, 1]
        for r, pb, pa in zip(test, p_base, p_aug):
            loss = lambda p: -math.log(max(p if r["y"] else 1.0 - p, 1e-9))
            base_losses.append(loss(pb))
            aug_losses.append(loss(pa))
            if pa * r["odds_home"] > BET_EDGE:
                bets.append(r["odds_home"] - 1.0 if r["y"] else -1.0)
            elif not r["three_way"] and (1.0 - pa) * r["odds_away"] > BET_EDGE:
                bets.append(r["odds_away"] - 1.0 if r["away_win"] else -1.0)
    n = len(base_losses)
    if n < MIN_TEST:
        return None
    deltas = [b - a for b, a in zip(base_losses, aug_losses)]
    mean = sum(deltas) / n
    se = math.sqrt(sum((d - mean) ** 2 for d in deltas) / (n - 1) / n)
    return {
        "test_matches": n,
        "market_log_loss": round(sum(base_losses) / n, 5),
        "with_features_log_loss": round(sum(aug_losses) / n, 5),
        "improvement": round(mean, 5),
        "improvement_ci95": [round(mean - 1.96 * se, 5), round(mean + 1.96 * se, 5)],
        "adds_information": mean - 1.96 * se > 0,
        "sim_bets": len(bets),
        "sim_roi_pct": round(100.0 * sum(bets) / len(bets), 2) if bets else 0.0,
    }


def evaluate_features(db_path: Path) -> dict[str, Any]:
    conn = sqlite3.connect(db_path, timeout=30.0)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'matches'").fetchone():
            return {}
        sports = [r[0] for r in conn.execute("SELECT DISTINCT sport FROM matches WHERE odds_home IS NOT NULL").fetchall()]
        out = {}
        for sport in sorted(sports):
            matches = conn.execute(
                "SELECT kickoff, home, away, outcome, odds_home, odds_draw, odds_away FROM matches "
                "WHERE sport = ? AND outcome IS NOT NULL ORDER BY kickoff, event_id",
                (sport,),
            ).fetchall()
            result = walk_forward(build_rows(matches))
            if result:
                out[sport] = result
        return out
    finally:
        conn.close()
