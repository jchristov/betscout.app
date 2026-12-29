import random
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from betscout.intelligence import (
    Limits, Record, backtest_challengers, fit_platt, health_alerts, latest_report, positions, record_shadow, simulate,
)
from betscout.market_features import build_rows, walk_forward
from betscout.paper_bet import PAPER_SCHEMA, _upsert_paper_bet

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _rec(i, pnl, prob=0.7, odds=1.5, teams=("a", "b"), logged_hours=None):
    ko = START + timedelta(days=i)
    return Record(
        key=f"k{i}", match=f"{' vs '.join(teams)}@{ko:%Y-%m-%d}", teams=teams, sport="soccer", market="moneyline",
        tier="t", price_source="bookmaker", odds=odds, pnl=pnl, model_prob=prob,
        kickoff=ko.isoformat(), logged_at=(ko - timedelta(hours=logged_hours or 2)).isoformat(),
    )


def test_fixture_cap_scales_correlated_second_position():
    combo = {"leg1_json": '{"match": "A vs B", "kickoff": "2026-01-01T12:00Z"}',
             "leg2_json": '{"match": "C vs D", "kickoff": "2026-01-01T12:00Z"}',
             "logged_at": "2025-12-31T09:00:00Z", "kickoff": "2026-01-01T12:00Z", "pnl": 1.0}
    single = _rec(0, -1.0)
    limits = Limits(fixture_u=1.5)
    result = simulate(positions([single], [combo], limits), limits)
    # the combo was logged first and takes 1u; the single is trimmed to the remaining 0.5u
    assert result["staked_u"] == 1.5 and result["profit_u"] == pytest.approx(0.5)


def test_challenger_backtest_uses_only_results_known_at_logging_time():
    history = [_rec(i, -1.0 if i % 4 == 0 else 0.5) for i in range(110)]
    late = _rec(200, -1.0, odds=1.3)
    # A loss that kicks off after `late` was logged must not enter its training window
    future = _rec(200, -1.0, logged_hours=1)
    out = backtest_challengers(history + [late, future])
    assert out["champion"]["n"] >= 2
    assert fit_platt(history[:50]) is None


def test_health_alerts_flag_stale_results_and_overconfidence():
    records = [_rec(i, -1.0, prob=0.9) for i in range(40)]
    now = START + timedelta(days=60)
    codes = {a["code"] for a in health_alerts(records, (START + timedelta(days=40)).isoformat(), {}, now=now)}
    assert {"negative_30d_roi", "overconfident", "stale_results"} <= codes


def test_shadow_predictions_are_frozen_and_report_is_stored(tmp_path):
    db = tmp_path / "i.db"
    with sqlite3.connect(db) as conn:
        conn.executescript(PAPER_SCHEMA)
    now = datetime.now(timezone.utc)
    pick = {
        "league": "nhl", "event_id": "1", "kickoff": (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%MZ"),
        "home": "H", "away": "A", "side": "H", "tier": "top_15pct", "score": 0.7, "p_mkt": 0.65, "open_odds": 1.6,
        "best_odds": 1.6, "primary_odds": 1.6, "close_odds": 1.6, "synthetic_dc_odds": None, "factors_tanh_z": {},
    }
    _upsert_paper_bet(db, pick, now.isoformat())
    assert record_shadow(db) == 1  # only market_blend until there is enough history to recalibrate
    assert record_shadow(db) == 0
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT model_prob FROM paper_bets").fetchone()[0] == 0.7
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM shadow_predictions")
    report = latest_report(db)
    assert report["portfolio"]["open"]["open_positions"] == 1
    assert latest_report(db)["generated_at"] == report["generated_at"]


def test_features_without_signal_do_not_claim_information():
    rng = random.Random(7)
    teams = [f"t{i}" for i in range(20)]
    matches = []
    for i in range(1500):
        when = START + timedelta(days=i // 5)
        home, away = rng.sample(teams, 2)
        outcome = "H" if rng.random() < 0.6 else "A"
        matches.append((when.strftime("%Y-%m-%dT%H:%MZ"), home, away, outcome, 1.6, None, 2.4))
    result = walk_forward(build_rows(matches))
    assert result and result["adds_information"] is False
