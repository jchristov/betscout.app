import sqlite3
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from betscout import ledger
from betscout.enrich import DETAILS_SCHEMA
from betscout.ingest import SCHEMA
from betscout.paper_bet import (
    PAPER_SCHEMA,
    _upsert_paper_bet,
    get_paper_ledger_summary,
    scan_upcoming_and_log_paper_bets,
)
from betscout.telegram_bot import notify_new_picks_to_discord


def _db(tmp_path, matches=()):
    db = tmp_path / "ledger.db"
    with sqlite3.connect(db) as conn:
        conn.executescript(SCHEMA)
        conn.executescript(PAPER_SCHEMA)
        for league, event_id, home_score, away_score, outcome in matches:
            conn.execute(
                "INSERT INTO matches (league, event_id, sport, kickoff, home, away, home_score, away_score, outcome) "
                "VALUES (?, ?, 'soccer', '2026-12-01T12:00Z', 'Home', 'Away', ?, ?, ?)",
                (league, event_id, home_score, away_score, outcome),
            )
    return db


def _pick(event_id, side="H", tier="top_15pct", **extra):
    kickoff = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%MZ")
    return {
        "league": "eng.1", "event_id": event_id, "kickoff": kickoff, "home": "Home", "away": "Away",
        "side": side, "tier": tier, "score": 0.3, "p_mkt": 0.6, "open_odds": 1.5, "best_odds": 1.5,
        "primary_odds": 1.5, "close_odds": 1.5, "synthetic_dc_odds": None, "factors_tanh_z": {}, **extra,
    }


def test_withdrawn_pick_stays_visible_and_is_graded(tmp_path):
    db = _db(tmp_path)
    now = datetime.now(timezone.utc).isoformat()
    _upsert_paper_bet(db, _pick("1"), now)
    _upsert_paper_bet(db, _pick("1::OVER_2_5", side="OVER_GOALS_2.5", tier="totals_over"), now)

    with sqlite3.connect(db) as conn:
        # A secondary market without a bookmaker quote is never published
        assert conn.execute("SELECT event_id, price_source FROM paper_bets").fetchall() == [("1", "bookmaker")]
        conn.execute("UPDATE paper_bets SET pick_notified_at = ? WHERE event_id = '1'", (now,))
        with ledger.reason(conn, "xi_or_injury_veto"):
            conn.execute("DELETE FROM paper_bets WHERE event_id = '1'")
        conn.commit()
        conn.execute(
            "INSERT INTO matches (league, event_id, sport, kickoff, home, away, home_score, away_score, outcome) "
            "VALUES ('eng.1', '1', 'soccer', '2026-12-01T12:00Z', 'Home', 'Away', 0, 2, 'A')"
        )
        events = [r[0] for r in conn.execute("SELECT event FROM prediction_events WHERE key = 'eng.1|1' ORDER BY id")]
        assert events == ["CREATED", "PUBLISHED", "WITHDRAWN"]
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM prediction_events")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE prediction_events SET reason = NULL")

    report = ledger.ledger_report(db)
    assert report["withdrawn"]["by_reason"]["xi_or_injury_veto"]["losses"] == 1
    assert report["notified"]["profit_u"] == -1.0
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM paper_bets WHERE event_id = '1'").fetchone()[0] == 0


def test_old_unverified_secondary_picks_are_not_announced(tmp_path):
    db = _db(tmp_path)
    now = datetime.now(timezone.utc).isoformat()
    _upsert_paper_bet(db, _pick("1"), now)
    _upsert_paper_bet(db, _pick("2::OVER_2_5", side="OVER_GOALS_2.5", tier="totals_over", price_source="bookmaker"), now)
    with sqlite3.connect(db) as conn:
        # Rows logged before price provenance existed have no source
        conn.execute("UPDATE paper_bets SET price_source = NULL WHERE event_id = '2::OVER_2_5'")

    assert notify_new_picks_to_discord(db, dry_run=True)["notified_picks_count"] == 1


def test_rescan_keeps_already_issued_unverified_picks(tmp_path):
    db = _db(tmp_path)
    with sqlite3.connect(db) as conn:
        conn.executescript(DETAILS_SCHEMA)
    now = datetime.now(timezone.utc).isoformat()
    _upsert_paper_bet(db, _pick("1", league="nhl"), now)
    _upsert_paper_bet(db, _pick("2::FADE_PUCKLINE_P1.5_H", league="nhl", tier="fade_trap", price_source="bookmaker"), now)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE paper_bets SET price_source = NULL WHERE tier = 'fade_trap'")

    model = (None, {}, {}, {}, None, {})
    with patch("betscout.paper_bet.scan_upcoming_tennis", return_value=[]), \
         patch("betscout.paper_bet.scan_upcoming_other_sports", return_value=[]), \
         patch("betscout.paper_bet.build_frozen_model_and_team_state", return_value=model), \
         patch("betscout.paper_bet._build_team_player_attack_history", return_value={}), \
         patch("betscout.paper_bet._fetch_live_json", return_value={}):
        scan_upcoming_and_log_paper_bets(db, leagues=())

    with sqlite3.connect(db) as conn:
        # The match winner no longer qualifies and is withdrawn; the issued fade stays
        assert conn.execute("SELECT event_id FROM paper_bets").fetchall() == [("2::FADE_PUCKLINE_P1.5_H",)]


def test_purged_losses_are_restored_to_the_summary(tmp_path):
    purged = ledger.PURGED_LOSS_KEYS[:12]
    db = _db(tmp_path, [(lg, eid.split("::")[0], 0, 1, "A") for lg, eid in dict.fromkeys(purged)])
    summary = get_paper_ledger_summary(db)
    assert summary["recovered_losses"] == len(ledger.PURGED_LOSS_KEYS)
    assert summary["settled_losses"] == len(ledger.PURGED_LOSS_KEYS)
    assert summary["settled_profit_u"] == -float(len(ledger.PURGED_LOSS_KEYS))
    assert get_paper_ledger_summary(db)["settled_losses"] == summary["settled_losses"]


def test_new_ledger_without_that_history_recovers_nothing(tmp_path):
    db = _db(tmp_path)
    assert get_paper_ledger_summary(db)["recovered_losses"] == 0
