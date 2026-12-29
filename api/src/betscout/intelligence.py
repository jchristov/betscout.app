"""Model audit, market health, portfolio exposure, champion-challenger and health monitoring.

Everything here is read-only with respect to picks: results are advisory or shadow until a
challenger proves itself on forward (not backtested) predictions and is promoted by hand.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from . import ledger

MARKET_MARGIN = 0.955  # implied market probability = margin-adjusted 1/odds
MIN_PLATT_SAMPLES = 100
PROMOTION_MIN_FORWARD = 200
BINS = (0.0, 0.5, 0.6, 0.7, 0.8, 0.9, 1.01)


@dataclass(frozen=True)
class Record:
    key: str
    match: str
    teams: tuple[str, ...]
    sport: str
    market: str
    tier: str
    price_source: str
    odds: float | None
    pnl: float
    model_prob: float | None
    kickoff: str
    logged_at: str

    @property
    def market_prob(self) -> float | None:
        if self.price_source != "bookmaker" or not self.odds or self.odds <= 1.0:
            return None
        return MARKET_MARGIN / self.odds


def _ts(value: str) -> datetime:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def market_family(side: str, tier: str) -> str:
    s = str(side or "").upper()
    if s in ("H", "A"):
        family = "moneyline"
    elif "CORNERS" in s:
        family = "corners"
    elif "CARDS" in s:
        family = "cards"
    elif "TDS" in s or "FGS" in s:
        family = "props"
    elif s.startswith(("DC_", "DNB_")):
        family = "double_chance"
    elif any(x in s for x in ("PLUS15", "SPREAD", "PUCKLINE", "HCAP")):
        family = "handicap"
    elif any(x in s for x in ("OVER", "UNDER", "BTTS")):
        family = "totals"
    else:
        family = "other"
    return f"fade_{family}" if tier == "fade_trap" else family


def _sport(league: str) -> str:
    from .dashboard import _league_to_sport_cat

    return _league_to_sport_cat(league)


def _teams(home: str, away: str) -> tuple[str, ...]:
    return tuple(t.strip().lower() for t in (home, away) if t)


def _record(bet: dict[str, Any], price_source: str, pnl: float, prob: float | None) -> Record:
    teams = _teams(bet.get("home") or "", bet.get("away") or "")
    kickoff = str(bet.get("kickoff") or "")
    return Record(
        key=f"{bet['league']}|{bet['event_id']}",
        match=f"{' vs '.join(teams)}@{kickoff[:10]}",
        teams=teams,
        sport=_sport(bet["league"]),
        market=market_family(bet.get("side") or "", bet.get("tier") or ""),
        tier=str(bet.get("tier") or "unknown"),
        price_source=price_source,
        odds=float(bet["logged_best_odds"]) if bet.get("logged_best_odds") else None,
        pnl=pnl,
        model_prob=prob,
        kickoff=kickoff,
        logged_at=str(bet.get("logged_at") or kickoff),
    )


def _model_prob(bet: dict[str, Any]) -> float | None:
    if bet.get("model_prob"):
        return float(bet["model_prob"])
    try:
        factors = json.loads(bet.get("factor_breakdown_json") or "{}")
        if isinstance(factors, dict) and factors.get("p_model"):
            return float(factors["p_model"])
    except (ValueError, TypeError):
        pass
    return ledger.published_win_prob(bet)


def _rows(conn: sqlite3.Connection, sql: str) -> list[dict[str, Any]]:
    cur = conn.execute(sql)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def _restored(loss: dict[str, Any]) -> dict[str, Any]:
    """Purged rows only kept their ids; recover the market from the event-id suffix."""
    suffix = str(loss["event_id"]).partition("::")[2]
    fade = suffix.startswith("FADE_")
    return {**loss, "side": suffix.removeprefix("FADE_") or "H", "tier": "fade_trap" if fade else "restored"}


def load_records(conn: sqlite3.Connection) -> list[Record]:
    """Settled singles plus restored losses, ordered by kickoff."""
    out = [
        _record(b, ledger.settled_price_source(b), float(b["pnl_best"]), _model_prob(b))
        for b in _rows(conn, "SELECT * FROM paper_bets WHERE status = 'SETTLED' AND pnl_best IS NOT NULL")
    ]
    out += [
        _record(_restored(r), ledger.recovered_price_source(r), -1.0, None) for r in ledger.recovered_losses(conn)
    ]
    return sorted(out, key=lambda r: _ts(r.kickoff))


# ---------------------------------------------------------------- metrics


def _drawdown(pnls: Iterable[float]) -> float:
    total = peak = worst = 0.0
    for p in pnls:
        total += p
        peak = max(peak, total)
        worst = max(worst, peak - total)
    return round(worst, 3)


def performance(records: list[Record]) -> dict[str, Any]:
    pnls = [r.pnl for r in records]
    streak = worst_streak = 0
    for p in pnls:
        streak = streak + 1 if p < 0 else 0
        worst_streak = max(worst_streak, streak)
    profit = round(sum(pnls), 3)
    return {
        "n": len(pnls),
        "wins": sum(p > 0 for p in pnls),
        "losses": sum(p < 0 for p in pnls),
        "profit_u": profit,
        "roi_pct": round(100.0 * profit / len(pnls), 2) if pnls else 0.0,
        "max_drawdown_u": _drawdown(pnls),
        "longest_losing_streak": worst_streak,
    }


def _scores(probs: list[float], outcomes: list[int]) -> dict[str, float]:
    p = [min(max(x, 1e-6), 1 - 1e-6) for x in probs]
    n = len(p)
    return {
        "brier": round(sum((a - y) ** 2 for a, y in zip(p, outcomes)) / n, 4),
        "log_loss": round(-sum(y * math.log(a) + (1 - y) * math.log(1 - a) for a, y in zip(p, outcomes)) / n, 4),
    }


def calibration(records: list[Record]) -> dict[str, Any]:
    """Brier, log loss, expected calibration error and reliability table (voids excluded)."""
    pts = [(r.model_prob, int(r.pnl > 0)) for r in records if r.model_prob and r.pnl != 0]
    if not pts:
        return {"n": 0}
    table, ece = [], 0.0
    for lo, hi in zip(BINS, BINS[1:]):
        bucket = [(p, y) for p, y in pts if lo <= p < hi]
        if not bucket:
            continue
        mean_p = sum(p for p, _ in bucket) / len(bucket)
        rate = sum(y for _, y in bucket) / len(bucket)
        ece += abs(mean_p - rate) * len(bucket) / len(pts)
        table.append({"bin": f"{lo:.1f}-{min(hi, 1.0):.1f}", "n": len(bucket), "predicted": round(mean_p, 3), "actual": round(rate, 3)})
    probs, ys = [p for p, _ in pts], [y for _, y in pts]
    return {
        "n": len(pts),
        "mean_predicted": round(sum(probs) / len(probs), 4),
        "win_rate": round(sum(ys) / len(ys), 4),
        **_scores(probs, ys),
        "ece": round(ece, 4),
        "reliability": table,
    }


def market_benchmark(records: list[Record]) -> dict[str, Any]:
    """Does the model probability predict better than the bookmaker price on the same picks?"""
    pts = [r for r in records if r.model_prob and r.market_prob and r.pnl != 0]
    if not pts:
        return {"n": 0}
    ys = [int(r.pnl > 0) for r in pts]
    model = _scores([r.model_prob for r in pts], ys)  # type: ignore[misc]
    market = _scores([r.market_prob for r in pts], ys)  # type: ignore[misc]
    return {"n": len(pts), "model": model, "market": market, "model_beats_market": model["brier"] < market["brier"]}


def _segments(records: list[Record], key: Callable[[Record], str]) -> dict[str, Any]:
    groups: dict[str, list[Record]] = defaultdict(list)
    for r in records:
        groups[key(r)].append(r)
    out = {}
    for name, rows in sorted(groups.items()):
        cal = calibration(rows)
        out[name] = {**performance(rows), "brier": cal.get("brier"), "ece": cal.get("ece")}
    return out


def _window(records: list[Record], days: int) -> list[Record]:
    if not records:
        return []
    cutoff = _ts(records[-1].kickoff) - timedelta(days=days)
    return [r for r in records if _ts(r.kickoff) >= cutoff]


def audit(records: list[Record]) -> dict[str, Any]:
    windows = {"all": records, "last_90d": _window(records, 90), "last_30d": _window(records, 30)}
    return {
        "windows": {k: {**performance(v), "calibration": calibration(v), "benchmark": market_benchmark(v)} for k, v in windows.items()},
        "by_month": _segments(records, lambda r: r.kickoff[:7] or "unknown"),
        "by_sport": _segments(records, lambda r: r.sport),
        "by_market": _segments(records, lambda r: r.market),
        "by_tier": _segments(records, lambda r: r.tier),
        "by_price_source": _segments(records, lambda r: r.price_source),
    }


def market_health(records: list[Record], days: int = 90, min_n: int = 30) -> list[dict[str, Any]]:
    """Advisory status per sport/market from recent bookmaker-priced results only."""
    groups: dict[tuple[str, str], list[float]] = defaultdict(list)
    for r in _window(records, days):
        if r.price_source == "bookmaker":
            groups[(r.sport, r.market)].append(r.pnl)
    out = []
    for (sport, market), pnls in groups.items():
        n = len(pnls)
        mean = sum(pnls) / n
        var = sum((p - mean) ** 2 for p in pnls) / (n - 1) if n > 1 else 0.0
        lower = mean - 1.64 * math.sqrt(var / n)
        if n < min_n:
            status = "insufficient_data"
        elif lower > 0:
            status = "healthy"
        elif mean > 0:
            status = "watch"
        else:
            status = "suspend_advised"
        out.append({"sport": sport, "market": market, "n": n, "roi_pct": round(100 * mean, 2),
                    "roi_lower_90_pct": round(100 * lower, 2), "status": status})
    return sorted(out, key=lambda x: (-x["n"], x["sport"]))


# ---------------------------------------------------------------- portfolio exposure


@dataclass(frozen=True)
class Position:
    logged_at: str
    kickoff: str
    stake: float
    return_per_unit: float
    matches: tuple[str, ...]
    teams: tuple[str, ...]
    label: str


@dataclass(frozen=True)
class Limits:
    fixture_u: float | None = None
    team_day_u: float | None = None
    day_u: float | None = None
    combo_stake_u: float = 1.0


SCENARIOS: dict[str, Limits] = {
    "current_flat": Limits(),
    "combo_stake_0.25u": Limits(combo_stake_u=0.25),
    "fixture_1.5u": Limits(fixture_u=1.5),
    "team_day_2u": Limits(team_day_u=2.0),
    "day_5u": Limits(day_u=5.0),
    "all_limits": Limits(fixture_u=1.5, team_day_u=2.0, day_u=5.0, combo_stake_u=0.25),
}
RECOMMENDED = SCENARIOS["all_limits"]


def _leg_parts(leg: dict[str, Any]) -> tuple[str, tuple[str, ...]]:
    teams = _teams(*(str(leg.get("match") or "").split(" vs ", 1) + [""])[:2])
    return f"{' vs '.join(teams)}@{str(leg.get('kickoff') or '')[:10]}", teams


def positions(records: list[Record], combos: list[dict[str, Any]], limits: Limits) -> list[Position]:
    out = [Position(r.logged_at, r.kickoff, 1.0, r.pnl, (r.match,), r.teams, r.key) for r in records]
    for c in combos:
        parts = [_leg_parts(json.loads(c.get(k) or "{}")) for k in ("leg1_json", "leg2_json")]
        out.append(Position(
            str(c.get("logged_at") or c.get("kickoff") or ""), str(c.get("kickoff") or ""), limits.combo_stake_u,
            float(c.get("pnl") or 0.0), tuple(m for m, _ in parts), tuple(t for _, ts in parts for t in ts),
            str(c.get("combo_id") or "combo"),
        ))
    # Decisions happen at log time, so limits only see stakes already placed (no look-ahead)
    return sorted(out, key=lambda p: (_ts(p.logged_at), p.label))


def simulate(items: list[Position], limits: Limits) -> dict[str, Any]:
    used_match: dict[str, float] = defaultdict(float)
    used_team: dict[tuple[str, str], float] = defaultdict(float)
    used_day: dict[str, float] = defaultdict(float)
    taken: list[tuple[str, float, float]] = []
    skipped = 0
    for p in items:
        day = p.kickoff[:10]
        stake = p.stake
        if limits.fixture_u is not None:
            stake = min([stake] + [limits.fixture_u - used_match[m] for m in p.matches])
        if limits.team_day_u is not None:
            stake = min([stake] + [limits.team_day_u - used_team[(t, day)] for t in p.teams])
        if limits.day_u is not None:
            stake = min(stake, limits.day_u - used_day[day])
        if stake < 0.05:
            skipped += 1
            continue
        for m in p.matches:
            used_match[m] += stake
        for t in p.teams:
            used_team[(t, day)] += stake
        used_day[day] += stake
        taken.append((p.kickoff, stake, stake * p.return_per_unit))
    taken.sort(key=lambda x: _ts(x[0]))
    staked = sum(s for _, s, _ in taken)
    profit = sum(r for _, _, r in taken)
    drawdown = _drawdown(r for _, _, r in taken)
    return {
        "taken": len(taken), "skipped": skipped, "staked_u": round(staked, 2), "profit_u": round(profit, 3),
        "roi_pct": round(100 * profit / staked, 2) if staked else 0.0,
        "max_drawdown_u": drawdown,
        "profit_per_drawdown": round(profit / drawdown, 2) if drawdown else None,
    }


def _combos(conn: sqlite3.Connection, status: str) -> list[dict[str, Any]]:
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'paper_combos'").fetchone():
        return []
    return _rows(conn, f"SELECT * FROM paper_combos WHERE status = '{'SETTLED' if status == 'SETTLED' else 'PENDING'}'")


def portfolio_backtest(records: list[Record], combos: list[dict[str, Any]]) -> dict[str, Any]:
    return {name: simulate(positions(records, combos, lim), lim) for name, lim in SCENARIOS.items()}


def current_exposure(conn: sqlite3.Connection, limits: Limits = RECOMMENDED) -> dict[str, Any]:
    """Pending exposure that would breach the recommended limits (advisory)."""
    pending = [
        _record(b, ledger.settled_price_source(b), 0.0, None)
        for b in _rows(conn, "SELECT * FROM paper_bets WHERE status = 'PENDING'")
    ]
    items = positions(pending, _combos(conn, "PENDING"), limits)
    match: dict[str, float] = defaultdict(float)
    day: dict[str, float] = defaultdict(float)
    for p in items:
        for m in set(p.matches):
            match[m] += p.stake
        day[p.kickoff[:10]] += p.stake
    return {
        "open_positions": len(items),
        "open_stake_u": round(sum(p.stake for p in items), 2),
        "fixture_breaches": {k: round(v, 2) for k, v in match.items() if limits.fixture_u and v > limits.fixture_u + 1e-9},
        "day_breaches": {k: round(v, 2) for k, v in day.items() if limits.day_u and v > limits.day_u + 1e-9},
    }


# ---------------------------------------------------------------- champion / challenger


def _logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def fit_platt(history: list[Record]) -> Callable[[float], float] | None:
    """Logistic recalibration of published probabilities; None until enough settled history."""
    pts = [(r.model_prob, int(r.pnl > 0)) for r in history if r.model_prob and r.pnl != 0]
    if len(pts) < MIN_PLATT_SAMPLES or len({y for _, y in pts}) < 2:
        return None
    from sklearn.linear_model import LogisticRegression

    model = LogisticRegression().fit([[_logit(p)] for p, _ in pts], [y for _, y in pts])
    a, b = float(model.coef_[0][0]), float(model.intercept_[0])
    return lambda p: 1.0 / (1.0 + math.exp(-(a * _logit(p) + b)))


def challenger_probs(prob: float, market: float, platt: Callable[[float], float] | None) -> dict[str, float]:
    out = {"market_blend": 0.5 * prob + 0.5 * market}
    if platt:
        out["recalibrated"] = platt(prob)
    return out


def backtest_challengers(records: list[Record]) -> dict[str, Any]:
    """Zero-lookahead replay: each challenger only sees results settled before the pick was logged.

    A challenger keeps a champion pick when its probability gives non-negative EV at the logged price.
    """
    settled = sorted(records, key=lambda r: _ts(r.kickoff))
    eligible = sorted((r for r in records if r.model_prob and r.market_prob), key=lambda r: _ts(r.logged_at))
    kept: dict[str, list[Record]] = defaultdict(list)
    probs: dict[str, list[tuple[float, int]]] = defaultdict(list)
    champion: list[Record] = []
    known = fitted_at = 0
    platt = None
    for r in eligible:
        cutoff = _ts(r.logged_at) - timedelta(hours=3)
        while known < len(settled) and _ts(settled[known].kickoff) <= cutoff:
            known += 1
        if known >= MIN_PLATT_SAMPLES and (platt is None or known - fitted_at >= 25):
            platt, fitted_at = fit_platt(settled[:known]), known
        if not platt:
            continue
        champion.append(r)
        for name, p in challenger_probs(r.model_prob, r.market_prob, platt).items():  # type: ignore[arg-type]
            if p * r.odds >= 1.0:  # type: ignore[operator]
                kept[name].append(r)
            if r.pnl != 0:
                probs[name].append((p, int(r.pnl > 0)))
    champion.sort(key=lambda r: _ts(r.kickoff))
    out: dict[str, Any] = {"champion": {**performance(champion), "benchmark": market_benchmark(champion)}}
    for name in ("market_blend", "recalibrated"):
        out[name] = performance(sorted(kept.get(name, []), key=lambda r: _ts(r.kickoff)))
        if probs.get(name):
            out[name].update(_scores([p for p, _ in probs[name]], [y for _, y in probs[name]]))
    return out


SHADOW_SCHEMA = """
CREATE TABLE IF NOT EXISTS shadow_predictions (
    key TEXT NOT NULL, challenger TEXT NOT NULL, prob REAL NOT NULL, odds REAL NOT NULL,
    take INTEGER NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (key, challenger));
CREATE TRIGGER IF NOT EXISTS shadow_predictions_no_update BEFORE UPDATE ON shadow_predictions
    BEGIN SELECT RAISE(ABORT, 'shadow_predictions is append-only'); END;
CREATE TRIGGER IF NOT EXISTS shadow_predictions_no_delete BEFORE DELETE ON shadow_predictions
    BEGIN SELECT RAISE(ABORT, 'shadow_predictions is append-only'); END;
"""


def record_shadow(db_path: Path) -> int:
    """Freeze challenger predictions for pending bookmaker-priced picks before they start."""
    conn = sqlite3.connect(db_path, timeout=30.0)
    try:
        now = datetime.now(timezone.utc)
        pending = [
            b for b in _rows(conn, "SELECT * FROM paper_bets WHERE status = 'PENDING'")
            if ledger.settled_price_source(b) == "bookmaker" and _ts(b["kickoff"]) > now
        ]
        if not pending:
            return 0
        has_table = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'shadow_predictions'").fetchone()
        done = {r[0] for r in conn.execute("SELECT DISTINCT key FROM shadow_predictions")} if has_table else set()
        pending = [b for b in pending if f"{b['league']}|{b['event_id']}" not in done]
        if not pending:
            return 0
        conn.executescript(SHADOW_SCHEMA)
        platt = fit_platt(load_records(conn))
        stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        n = 0
        for b in pending:
            r = _record(b, "bookmaker", 0.0, _model_prob(b))
            if not r.model_prob or not r.market_prob:
                continue
            for name, p in challenger_probs(r.model_prob, r.market_prob, platt).items():
                n += conn.execute(
                    "INSERT OR IGNORE INTO shadow_predictions VALUES (?, ?, ?, ?, ?, ?)",
                    (r.key, name, round(p, 4), r.odds, int(p * r.odds >= 1.0), stamp),
                ).rowcount
        conn.commit()
        return n
    finally:
        conn.close()


def forward_shadow(conn: sqlite3.Connection) -> dict[str, Any]:
    """Out-of-sample results of frozen challenger predictions against the champion on the same picks."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'shadow_predictions'").fetchone():
        return {}
    rows = _rows(conn, """
        SELECT s.challenger, s.prob, s.take, p.pnl_best FROM shadow_predictions s
        JOIN paper_bets p ON p.league || '|' || p.event_id = s.key
        WHERE p.status = 'SETTLED' AND p.pnl_best IS NOT NULL ORDER BY p.kickoff""")
    by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_name[r["challenger"]].append(r)
    out = {}
    for name, items in by_name.items():
        champ = [float(r["pnl_best"]) for r in items]
        kept = [float(r["pnl_best"]) for r in items if r["take"]]
        scored = [(float(r["prob"]), int(r["pnl_best"] > 0)) for r in items if r["pnl_best"] != 0]
        champ_roi = 100 * sum(champ) / len(champ) if champ else 0.0
        kept_roi = 100 * sum(kept) / len(kept) if kept else 0.0
        out[name] = {
            "n": len(items), "champion_roi_pct": round(champ_roi, 2), "kept": len(kept),
            "challenger_roi_pct": round(kept_roi, 2),
            **(_scores([p for p, _ in scored], [y for _, y in scored]) if scored else {}),
            "eligible_for_promotion": len(items) >= PROMOTION_MIN_FORWARD and kept_roi > champ_roi,
        }
    return out


# ---------------------------------------------------------------- health


def health_alerts(records: list[Record], latest_result: str | None, shadow: dict[str, Any],
                  now: datetime | None = None) -> list[dict[str, str]]:
    now = now or datetime.now(timezone.utc)
    alerts = []
    recent = _window(records, 30)
    if len(recent) >= 30:
        perf, cal, base = performance(recent), calibration(recent), calibration(records)
        if perf["roi_pct"] < 0:
            alerts.append({"level": "warning", "code": "negative_30d_roi", "detail": f"30-day ROI {perf['roi_pct']}%"})
        if cal.get("n", 0) >= 30 and cal["mean_predicted"] - cal["win_rate"] > 0.05:
            alerts.append({"level": "warning", "code": "overconfident",
                           "detail": f"30-day predicted {cal['mean_predicted']:.1%} vs won {cal['win_rate']:.1%}"})
        if cal.get("brier") and base.get("brier") and cal["brier"] > 1.15 * base["brier"]:
            alerts.append({"level": "warning", "code": "calibration_drift",
                           "detail": f"30-day Brier {cal['brier']} vs all-time {base['brier']}"})
    if latest_result and now - _ts(latest_result) > timedelta(days=3):
        alerts.append({"level": "error", "code": "stale_results", "detail": f"latest graded match {latest_result[:10]}"})
    for name, s in shadow.items():
        if s.get("eligible_for_promotion"):
            alerts.append({"level": "info", "code": "challenger_eligible", "detail": f"{name} beat the champion forward; review to promote"})
    return alerts


def build_report(db_path: Path) -> dict[str, Any]:
    from .market_features import evaluate_features

    ledger_data = ledger.ledger_report(db_path)
    conn = sqlite3.connect(db_path, timeout=30.0)
    try:
        records = load_records(conn)
        combos = _combos(conn, "SETTLED")
        has_matches = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'matches'").fetchone()
        latest = conn.execute("SELECT MAX(kickoff) FROM matches WHERE outcome IS NOT NULL").fetchone()[0] if has_matches else None
        forward = forward_shadow(conn)
        exposure = current_exposure(conn)
    finally:
        conn.close()
    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model_version": ledger.model_version(),
        "ledger": ledger_data,
        "audit": audit(records),
        "market_health": market_health(records),
        "portfolio": {"backtest": portfolio_backtest(records, combos), "open": exposure},
        "challengers": {"backtest": backtest_challengers(records), "forward": forward},
        "features": evaluate_features(db_path),
        "alerts": health_alerts(records, latest, forward),
    }


def _snapshot_table(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS model_health (day TEXT PRIMARY KEY, created_at TEXT NOT NULL, payload TEXT NOT NULL)")


def latest_report(db_path: Path, refresh: bool = False) -> dict[str, Any]:
    """Today's stored report, computing and storing it if missing or `refresh` is set."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    conn = sqlite3.connect(db_path, timeout=30.0)
    try:
        _snapshot_table(conn)
        row = conn.execute("SELECT payload FROM model_health WHERE day = ?", (today,)).fetchone()
    finally:
        conn.close()
    if row and not refresh:
        return json.loads(row[0])
    report = build_report(db_path)
    conn = sqlite3.connect(db_path, timeout=30.0)
    try:
        _snapshot_table(conn)
        conn.execute("INSERT OR REPLACE INTO model_health VALUES (?, ?, ?)", (today, report["generated_at"], json.dumps(report)))
        trend_cutoff = (datetime.now(timezone.utc) - timedelta(days=120)).strftime("%Y-%m-%d")
        conn.execute("DELETE FROM model_health WHERE day < ?", (trend_cutoff,))
        conn.commit()
    finally:
        conn.close()
    return report


def daily_tick(db_path: Path) -> None:
    """Called by the background poller: freeze shadow predictions and store one health report per day."""
    record_shadow(db_path)
    latest_report(db_path)
