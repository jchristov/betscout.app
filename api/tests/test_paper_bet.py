import json
import sqlite3
import subprocess
from pathlib import Path
from unittest.mock import patch

from collections import deque
from betscout.dashboard import generate_dashboard_html
from betscout.paper_bet import (
    PAPER_SCHEMA,
    _evaluate_us_sport_injuries_and_news,
    _upsert_paper_bet,
    evaluate_starting_xi_gate,
    get_paper_ledger_summary,
    settle_pending_paper_bets,
)


def test_late_soccer_drift_veto(tmp_path):
    import json
    from datetime import datetime, timedelta, timezone
    from unittest.mock import patch
    from betscout.paper_bet import refresh_t60_starting_xi_gates

    db = tmp_path / 'late.db'
    now = datetime.now(timezone.utc)
    with sqlite3.connect(db) as conn:
        conn.executescript(PAPER_SCHEMA)
    for eid, minutes, side in [('late', 5, 'A'), ('late::DC_X2', 5, 'DC_X2'), ('started', -1, 'A')]:
        _upsert_paper_bet(db, {
            'league': 'eng.1', 'event_id': eid, 'home': 'Hull', 'away': 'Liverpool',
            'kickoff': (now + timedelta(minutes=minutes)).isoformat(timespec='minutes'),
            'side': side, 'tier': 'top_15pct', 'score': 0.3, 'p_mkt': 0.6,
            'open_odds': 1.5, 'best_odds': 1.5, 'primary_odds': 1.5, 'close_odds': 1.5,
            'synthetic_dc_odds': None, 'factors_tanh_z': {},
        }, (now - timedelta(hours=1)).isoformat())
    rec = tmp_path / 'recommendations.json'
    rec.write_text(json.dumps({'qualifying_picks': [{'league': 'eng.1', 'event_id': 'late', 'action': 'PAPER_BET'}]}))
    with patch('betscout.paper_bet._build_team_player_attack_history', return_value={}), \
         patch('betscout.paper_bet._fetch_live_json', return_value={'rosters': []}), \
         patch('betscout.paper_bet._extract_soccer_details', return_value=[None] * 9 + [1.606]), \
         patch('betscout.paper_bet._soccer_odds', return_value={}):
        alerts = refresh_t60_starting_xi_gates(db)
    assert [a['event_id'] for a in alerts] == ['late']
    assert json.loads(rec.read_text())['qualifying_picks'][0]['action'] == 'VETOED_ADVERSE_RLM_DRIFT'
    with sqlite3.connect(db) as conn:
        assert conn.execute('SELECT event_id FROM paper_bets').fetchall() == [('started',)]


def test_us_sport_structured_injuries_gate():
    summary_healthy = {
        "injuries": [
            {"team": {"displayName": "Boston Celtics"}, "injuries": [{"status": "Out", "athlete": {"displayName": "Player A"}}]},
            {"team": {"displayName": "New York Knicks"}, "injuries": [{"status": "Out", "athlete": {"displayName": "Player B"}}]},
        ]
    }
    res_ok = _evaluate_us_sport_injuries_and_news(summary_healthy, "Boston Celtics", "New York Knicks", "H")
    assert res_ok["vetoed"] is False and res_ok["backed_out_count"] == 1 and res_ok["opp_out_count"] == 1

    summary_depleted = {
        "injuries": [
            {
                "team": {"displayName": "Boston Celtics"},
                "injuries": [{"status": "Out", "athlete": {"displayName": f"Star {i}"}} for i in range(6)],
            },
            {"team": {"displayName": "New York Knicks"}, "injuries": []},
        ]
    }
    res_veto = _evaluate_us_sport_injuries_and_news(summary_depleted, "Boston Celtics", "New York Knicks", "H")
    assert res_veto["vetoed"] is True and res_veto["backed_out_count"] == 6


def test_paper_bet_upsert_clv_and_settlement(tmp_path: Path):
    db = tmp_path / "pt.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE matches (
            event_id TEXT, league TEXT, sport TEXT, kickoff TEXT,
            home TEXT, away TEXT, home_score REAL, away_score REAL, outcome TEXT
        );
        """
        + PAPER_SCHEMA
    )
    conn.commit()
    conn.close()

    pick = {
        "league": "ita.1",
        "event_id": "999",
        "kickoff": "2026-10-25T19:45Z",
        "home": "Udinese",
        "away": "AC Milan",
        "side": "A",
        "tier": "top_10pct",
        "score": 0.35,
        "p_mkt": 0.58,
        "open_odds": 1.60,
        "best_odds": 1.65,
        "primary_odds": 1.62,
        "close_odds": 1.65,
        "synthetic_dc_odds": 1.15,
        "factors_tanh_z": {"p_mkt": 0.7, "sot_d": 0.8},
        "news_signal": {"backend": "ms-decision-1", "net_edge_for_pick": 0.79},
    }
    _upsert_paper_bet(db, pick, "2026-10-21T20:00:00Z")

    # Simulate closing line steaming from 1.65 down to 1.50 before kickoff (positive CLV!)
    pick_steamed = {**pick, "close_odds": 1.50}
    _upsert_paper_bet(db, pick_steamed, "2026-10-25T19:40:00Z")

    summary = get_paper_ledger_summary(db)
    assert summary["total_logged"] == 1
    assert summary["pending_count"] == 1
    # CLV = 1.65 / 1.50 - 1.0 = +0.10 (+10%)
    assert round(summary["mean_clv_pct"], 4) == 0.1000

    # Now insert finished match outcome 'A' into `matches` and run settlement
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO matches VALUES ('999','ita.1','soccer','2026-10-25T19:45Z','Udinese','AC Milan',0,2,'A')")
    conn.commit()
    conn.close()

    settled_n = settle_pending_paper_bets(db)
    assert settled_n == 1
    summary_after = get_paper_ledger_summary(db)
    assert summary_after["settled_count"] == 1
    assert summary_after["pending_count"] == 0
    assert round(summary_after["settled_roi_best"], 2) == 0.65
    assert round(summary_after["settled_roi_primary"], 2) == 0.62


def test_starting_xi_gate_and_dashboard(tmp_path: Path):
    # 1. When rosters have < 11 starters announced, status is AWAITING_T60M_LINEUPS
    xi_hist = {("eng.1", "Arsenal"): deque([{"p1": 3.0, "p2": 1.0}], maxlen=6)}
    g_wait = evaluate_starting_xi_gate({"rosters": []}, "eng.1", "Arsenal", "H", xi_hist)
    assert g_wait["status"] == "AWAITING_T60M_LINEUPS" and not g_wait["vetoed"]

    # 2. When 11 starters are announced but star scorer p1 (75% of attack) is missing -> VETOED_DEPLETED_XI
    xi_hist_3 = {("eng.1", "Arsenal"): deque([{"p1": 3.0, "p2": 1.0}] * 3, maxlen=6)}
    roster_missing_star = [{"athlete": {"id": f"p{i}"}, "starter": True} for i in range(2, 13)]
    g_veto = evaluate_starting_xi_gate(
        {"rosters": [{"homeAway": "home", "roster": roster_missing_star}]},
        "eng.1", "Arsenal", "H", xi_hist_3,
    )
    assert g_veto["status"] == "VETOED_DEPLETED_XI" and g_veto["vetoed"] is True

    # 2b. Position-specific GK + Defensive Spine continuity veto:
    # Even if attack share is 100% (p1 & p2 start), if primary GK (gk1) AND >=50% of defensive spine (d1..d4) are missing -> VETOED_DEPLETED_XI
    xi_hist_pos = {
        ("eng.1", "Arsenal"): deque(
            [
                {"_contrib": {"p1": 3.0, "p2": 1.0}, "_gk": {"gk1"}, "_df": {"d1", "d2", "d3", "d4"}},
                {"_contrib": {"p1": 2.0, "p2": 1.0}, "_gk": {"gk1"}, "_df": {"d1", "d2", "d3", "d4"}},
                {"_contrib": {"p1": 2.0, "p2": 1.0}, "_gk": {"gk1"}, "_df": {"d1", "d2", "d3", "d4"}},
            ],
            maxlen=6,
        )
    }
    roster_backup_gk_and_depleted_def = [
        {"athlete": {"id": "p1"}, "starter": True},
        {"athlete": {"id": "p2"}, "starter": True},
        {"athlete": {"id": "gk_backup"}, "starter": True},
        {"athlete": {"id": "d1"}, "starter": True},
        *[
            {"athlete": {"id": f"sub_{i}"}, "starter": True}
            for i in range(7)
        ],
    ]
    g_def_veto = evaluate_starting_xi_gate(
        {"rosters": [{"homeAway": "home", "roster": roster_backup_gk_and_depleted_def}]},
        "eng.1", "Arsenal", "H", xi_hist_pos,
    )
    assert g_def_veto["status"] == "VETOED_DEPLETED_DEFENSE" and g_def_veto["vetoed"] is True
    assert g_def_veto["gk_starting"] is False and g_def_veto["def_spine_share"] == 0.25

    # 3. Dashboard generation smoke test (including soft min_odds filter and sorted Best Bets table)
    db = tmp_path / "d.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript("CREATE TABLE matches (id TEXT, league TEXT, event_id TEXT, kickoff TEXT, home TEXT, away TEXT, outcome TEXT, home_score REAL, away_score REAL);" + PAPER_SCHEMA)
    conn.commit()
    conn.close()
    rec_json = tmp_path / "rec.json"
    rec_json.write_text(
        '{"generated_at": "2026-10-22T06:00:00Z", "backtest_risk": {"post25_bets": 4, "post25_cum_pnl": [0.0, 0.5, 1.2, 2.0]}, '
        '"qualifying_picks": ['
        '  {"league": "ita.1", "home": "Udinese", "away": "AC Milan", "side": "A", "tier": "top_10pct", "action": "PAPER_BET", "kickoff": "2026-10-25T19:45Z", "score": 0.33, "p_mkt": 0.57, "p_model": 0.63, "ev_pct": 3.95, "quarter_kelly_pct": 0.46, "best_odds": 1.65, "primary_odds": 1.65, "synthetic_dc_odds": 1.15, "factors_tanh_z": {"sot_d": 0.85, "dom_rebound": 0.62}}'
        '], '
        '"tennis_picks": ['
        '  {"tour": "WTA", "tournament": "Tokyo", "surface": "hard", "kickoff": "2026-10-22T11:00Z", "player_1": "Rybakina", "player_2": "Kudermetova", "pick": "Rybakina", "tier": "banker_70pct", "win_prob": 0.92, "min_fair_odds": 1.08, "target_ev3_odds": 1.12, "factors": {}},'
        '  {"tour": "ATP", "tournament": "Basel", "surface": "hard", "kickoff": "2026-10-22T13:30Z", "player_1": "Herbert", "player_2": "Fritz", "pick": "Fritz", "tier": "banker_70pct", "win_prob": 0.82, "min_fair_odds": 1.22, "target_ev3_odds": 1.26, "factors": {}}'
        '], '
        '"other_sport_picks": ['
        '  {"sport": "basketball", "league": "NBA", "league_name": "NBA", "kickoff": "2026-10-23T00:00Z", "home": "Celtics", "away": "Knicks", "side": "H", "pick": "Celtics", "tier": "high_conf", "p_model": 0.66, "p_mkt": 0.64, "best_odds": 1.52, "ev_pct": 0.3}'
        '], '
        '"paper_ledger": {}}'
    )
    out_html = tmp_path / "dashboard.html"
    out_csv = tmp_path / "best_bets.csv"
    out_json = tmp_path / "best_bets.json"
    generate_dashboard_html(rec_json, db, out_html, min_odds=1.10, csv_export_path=out_csv, json_export_path=out_json)
    html_text = out_html.read_text()
    assert "Best Bets Summary Table" in html_text
    assert "Export CSV (with Header)" in html_text
    assert "Filter by Sport:" in html_text
    assert 'data-sport-btn="tennis"' in html_text
    assert 'class="sortable-table"' in html_text
    assert 'onclick="sortTable(this)"' in html_text
    assert "Competition" in html_text
    assert 'class="sport-icon"' in html_text
    assert "Win Prob" in html_text
    assert "Min Fair Odds" in html_text
    assert "Score Projection" in html_text
    assert "Odds / CLV" in html_text
    assert 'id="liveBetsTable"' in html_text
    # Ensure embedded <script> block in dashboard.html has zero JavaScript syntax errors!
    script_body = html_text.split("<script>", 1)[1].split("</script>", 1)[0]
    node_chk = subprocess.run(["node", "--check"], input=script_body, text=True, capture_output=True)
    assert node_chk.returncode == 0, f"Dashboard JS syntax error: {node_chk.stderr}"
    # Rybakina (1.08 <= 1.10) must be filtered out by the soft filter!
    assert "Rybakina" not in html_text
    # Fritz (2026-10-22T13:30Z) must appear BEFORE Celtics (2026-10-23T00:00Z) and AC Milan (2026-10-25T19:45Z) in Best Bets table!
    bt_section = html_text.split("id=\"bestBetsTable\"", 1)[1]
    assert bt_section.index("Fritz") < bt_section.index("Celtics") < bt_section.index("AC Milan")

    # Test sport_filter='tennis' exports only tennis bets
    out_tennis_csv = tmp_path / "tennis_bets.csv"
    generate_dashboard_html(rec_json, db, out_html, min_odds=1.10, sport_filter="tennis", csv_export_path=out_tennis_csv)
    t_lines = out_tennis_csv.read_text().strip().splitlines()
    assert len(t_lines) == 2 and "Fritz" in t_lines[1]

    # Verify exported CSV (with header) and JSON
    csv_lines = out_csv.read_text().strip().splitlines()
    assert csv_lines[0] == "date,date_local,sport_league,match,pick,odds,odds_display"
    assert len(csv_lines) == 4  # header + 3 bets (Fritz, Celtics, AC Milan)
    assert "Fritz" in csv_lines[1] and "Celtics" in csv_lines[2] and "AC Milan" in csv_lines[3]
    assert "2026-10-22 15:30 CEST" in csv_lines[1]

    import json as _json
    exported_json = _json.loads(out_json.read_text())
    assert len(exported_json) == 3
    assert [r["date"] for r in exported_json] == ["2026-10-22T13:30Z", "2026-10-23T00:00Z", "2026-10-25T19:45Z"]

    # 4. Discord & Telegram digest formatter, .env loader & dry-run publisher test
    from betscout import load_dotenv
    from betscout.telegram_bot import (
        format_discord_digest,
        format_telegram_digest,
        get_discord_env_config,
        get_telegram_env_config,
        send_discord_message,
        send_telegram_message,
    )

    env_file = tmp_path / ".env"
    env_file.write_text(
        'DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/111222333/secret_webhook_tok"\n'
        'TELEGRAM_BOT_TOKEN="123456789:ABCDEF_test_token"\n'
        'TELEGRAM_CHAT_ID="@test_quant_channel"\n'
    )
    loaded = load_dotenv(env_path=env_file, override=True)
    assert loaded["TELEGRAM_CHAT_ID"] == "@test_quant_channel"
    d_cfg = get_discord_env_config(env_path=env_file)
    assert d_cfg["configured"] is True and d_cfg["mode"] == "webhook"
    tg_cfg = get_telegram_env_config(env_path=env_file)
    assert tg_cfg["configured"] is True and tg_cfg["chat_id"] == "@test_quant_channel"

    d_msg = format_discord_digest(_json.loads(rec_json.read_text()), min_odds=1.10, day_filter="all")
    assert "**BETSCOUT" in d_msg and "Fritz" in d_msg and "`2026-10-22 15:30 CEST`" in d_msg
    assert "BetScout · Sports Edge & Score Intelligence" in d_msg
    d_res = send_discord_message(d_msg, dry_run=True, env_path=env_file)
    assert d_res["ok"] is True and d_res["dry_run"] is True and d_res["configured"] is True

    # Verify day_filter='2026-10-22' only includes 2026-10-22 picks (Fritz) and excludes 2026-10-25 (AC Milan)
    d_msg_day = format_discord_digest(_json.loads(rec_json.read_text()), min_odds=1.10, day_filter="2026-10-22")
    assert "Fritz" in d_msg_day and "AC Milan" not in d_msg_day

    # 5. Exact Score & Set-Score Engine unit test
    from betscout.exact_score import predict_soccer_exact_scores, predict_tennis_set_scores

    s_pred = predict_soccer_exact_scores(
        ph=0.58, pd=0.24, pa=0.18, side="H", line_total=2.5, p_model=0.62, sot_z=0.75, dom_rebound_z=0.40
    )
    assert ":" in s_pred["top_exact_score"]
    assert s_pred["cluster_3_prob"] > s_pred["cluster_2_prob"] > s_pred["top_exact_prob"] > 0.08
    assert len(s_pred["top_3_breakdown"]) == 3

    t_pred_bo3 = predict_tennis_set_scores(win_prob=0.80, side="A", game_win_pct_diff=0.08, form_6m_diff=0.15, best_of=3)
    assert t_pred_bo3["straight_sets_score"] == "0:2"
    assert t_pred_bo3["decider_sets_score"] == "1:2"
    assert round(t_pred_bo3["straight_sets_prob"] + t_pred_bo3["decider_sets_prob"], 4) == 0.80

    t_pred_bo5 = predict_tennis_set_scores(win_prob=0.82, side="H", game_win_pct_diff=0.10, form_6m_diff=0.10, best_of=5)
    assert t_pred_bo5["straight_sets_score"] == "3:0" and t_pred_bo5["best_of"] == 5

    # 6. Exact-score hit grader, 2-leg doubles builder & automated settlement notification deduplication test
    from betscout.paper_bet import _check_exact_score_hit, build_recommended_2leg_doubles
    from betscout.telegram_bot import notify_new_settlements_to_discord

    assert _check_exact_score_hit("2:0 (14.0%) | Cluster 2:0 / 1:0 / 2:1 (38.0%)", "2-0") == 1
    assert _check_exact_score_hit("Sets 0:2 (60.0%, Fair 1.67)", "0-2 (4-6, 1-6)") == 1
    assert _check_exact_score_hit("Sets 0:2 (60.0%, Fair 1.67)", "1-2 (6-4, 2-6, 4-6)") == 0

    doubles = build_recommended_2leg_doubles(
        [{
            "league": "ita.1", "home": "Udinese", "away": "AC Milan", "side": "A", "action": "PAPER_BET",
            "best_odds": 1.65, "synthetic_dc_odds": 1.24, "p_model": 0.64, "kickoff": "2026-10-25T19:45Z",
            "exact_score_prediction": {"lambda_home": 1.0, "mu_away": 1.9, "cluster_3_scores": "0:1 / 0:2 / 1:2", "cluster_3_prob": 0.42, "cluster_3_fair_odds": 2.38},
        }],
        [{
            "tour": "ATP", "player_1": "Herbert", "player_2": "Fritz", "pick": "Fritz", "win_prob": 0.82,
            "best_odds": 1.26, "kickoff": "2026-10-25T13:30Z",
            "set_score_prediction": {"straight_sets_score": "0:2", "straight_sets_prob": 0.56, "straight_sets_fair_odds": 1.79},
            "totals_market": {"expected_games": 20.1, "games_line": 21.5, "recommended": "Under 21.5", "prob": 0.62, "fair_odds": 1.61},
        }],
        [{
            "sport": "hockey", "league": "NHL", "home": "Oilers", "away": "Flames", "side": "H", "pick": "Oilers",
            "p_model": 0.72, "best_odds": 1.48, "composite_score": 0.28, "kickoff": "2026-10-25T21:00Z",
            "secondary_opportunities": [
                {"market_type": "OVER_5.5_GOALS", "market_label": "Totals O/U", "pick_name": "Over 5.5 Goals", "side": "OVER_GOALS_5.5", "tier": "totals_over", "win_prob": 0.62, "odds": 1.85, "price_source": "bookmaker"},
                {"market_type": "PUCKLINE_P1.5_H", "market_label": "Puck Line", "pick_name": "Oilers +1.5", "side": "PUCKLINE_P1.5_H", "tier": "set_shield", "win_prob": 0.84, "odds": 1.30, "price_source": "bookmaker"},
            ],
        }, {
            "sport": "basketball", "league": "NBA", "home": "Celtics", "away": "Knicks", "side": "H", "pick": "Celtics",
            "p_model": 0.66, "best_odds": 1.54, "composite_score": 0.26, "kickoff": "2026-10-25T23:00Z",
            "secondary_opportunities": [{"market_type": "OVER_225.5_POINTS", "market_label": "Totals O/U", "pick_name": "Over 225.5 Pts", "side": "OVER_POINTS_225.5", "tier": "totals_over", "win_prob": 0.63, "odds": 1.90, "price_source": "bookmaker"}],
        }],
    )
    assert len(doubles) >= 3
    assert all(d["combined_odds"] >= 1.32 and d["combined_prob"] >= 0.44 for d in doubles)
    combo_types = {d["combo_type"] for d in doubles}
    assert "CROSS_SPORT_BANKER" in combo_types
    assert "GOALS_GAMES_TOTALS" in combo_types
    # The 1X2-derived double chance and formula-priced +1.5 sets / games total are not bookmaker quotes
    legs = [leg for d in doubles for leg in (d["leg_1"], d["leg_2"])]
    assert not any(
        leg["market"].startswith(("Double Chance", "Set Handicap", "Total Games", "Exact Sets")) for leg in legs
    )

    # 7. Bit-for-bit Equivalence Regression Test for Performance Optimizations
    import numpy as np
    from betscout.goals import fit_rates, markets, score_grid
    from betscout.paper_bet import _build_team_player_attack_history

    def _fit_rates_scalar_ref(total_goals_line: float, home_p: float, away_p: float, draw_p: float, rho: float = -0.1):
        best, best_err = (1.3, 1.1), float("inf")
        for lam in np.arange(0.2, 3.6, 0.1):
            for mu in np.arange(0.2, 3.6, 0.1):
                m = markets(score_grid(lam, mu, rho))
                err = (m["home"] - home_p) ** 2 + (m["draw"] - draw_p) ** 2 + (m["away"] - away_p) ** 2
                if total_goals_line is not None:
                    err += 0.25 * (lam + mu - total_goals_line) ** 2 / (total_goals_line**2)
                if err < best_err:
                    best, best_err = (float(lam), float(mu)), err
        return best

    for line_v, ph_v, pa_v, pd_v, rho_v in [
        (2.5, 0.55, 0.20, 0.25, -0.10),
        (2.75, 0.68, 0.14, 0.18, -0.14),
        (2.25, 0.35, 0.35, 0.30, -0.08),
    ]:
        assert fit_rates(line_v, ph_v, pa_v, pd_v, rho_v) == _fit_rates_scalar_ref(line_v, ph_v, pa_v, pd_v, rho_v)

    real_db = (
        (Path(__file__).resolve().parents[2] / "data" / "betscout.db")
        if (Path(__file__).resolve().parents[2] / "data" / "betscout.db").exists()
        else (Path(__file__).resolve().parents[1] / "data" / "betscout.db")
    )
    if real_db.exists():
        xi_fast = _build_team_player_attack_history(real_db, real_db.parent / "cache", leagues=("eng.1", "uefa.champions"), full_history=False)
        xi_full = _build_team_player_attack_history(real_db, real_db.parent / "cache", leagues=("eng.1", "uefa.champions"), full_history=True)
        assert set(xi_fast.keys()) == set(xi_full.keys())
        for k in xi_full:
            assert list(xi_fast[k]) == list(xi_full[k]), f"Mismatch on {k}"

    # 8. Provisional / Unconfirmed Kickoff Time (`*` indicator + auto-update from provisional to confirmed)
    from betscout.dashboard import _format_local_time, _match_day_key, _time_span
    from betscout.paper_bet import _upsert_paper_bet, get_paper_ledger_summary

    assert _format_local_time("2026-10-23T12:00Z", time_valid=True) == "2026-10-23 14:00 CEST"
    assert _format_local_time("2026-10-24T09:30Z", time_valid=False) == "2026-10-24 11:30 CEST*"
    assert _format_local_time("2026-10-24T04:00Z", time_valid=False) == "2026-10-24 06:00 CEST* (TBD)"
    assert "*" in _time_span("2026-10-24T09:30Z", time_valid=False)
    # Verify 04:00 AM local slate cutoff keeps Boston Bruins vs San Jose Sharks (2026-10-24T23:00Z -> 2026-10-25 01:00 CEST) on 2026-10-24 ("Today")
    assert _match_day_key("2026-10-24T23:00Z") == "2026-10-24"
    assert _match_day_key("2026-10-25T11:30Z") == "2026-10-25"

    # First log with provisional time (`time_valid=False`, `2026-10-23T04:00Z`)
    _upsert_paper_bet(
        db,
        {
            "league": "atp",
            "event_id": "999001",
            "kickoff": "2026-10-23T04:00Z",
            "time_valid": False,
            "home": "Clement Chidekh",
            "away": "Francisco Cerundolo",
            "side": "A",
            "tier": "banker_70pct",
            "score": 0.80,
            "p_mkt": 0.80,
            "open_odds": 1.30,
            "best_odds": 1.32,
            "primary_odds": 1.25,
            "close_odds": 1.32,
            "synthetic_dc_odds": None,
            "factors_tanh_z": {"form_6m_diff": 0.15},
            "news_signal": {"backend": "tennis"},
        },
        "2026-10-22T20:00:00Z",
    )
    sum1 = get_paper_ledger_summary(db)
    tr1 = next(t for t in sum1["bets"] if t["event_id"] == "999001")
    assert tr1["kickoff"] == "2026-10-23T04:00Z" and tr1["time_valid"] is False

    # Now ESPN confirms the official court time (`2026-10-23T12:00Z`, `time_valid=True`): verify `_upsert_paper_bet` updates it!
    _upsert_paper_bet(
        db,
        {
            "league": "atp",
            "event_id": "999001",
            "kickoff": "2026-10-23T12:00Z",
            "time_valid": True,
            "home": "Clement Chidekh",
            "away": "Francisco Cerundolo",
            "side": "A",
            "tier": "banker_70pct",
            "score": 0.80,
            "p_mkt": 0.80,
            "open_odds": 1.30,
            "best_odds": 1.32,
            "primary_odds": 1.25,
            "close_odds": 1.30,
            "synthetic_dc_odds": None,
            "factors_tanh_z": {"form_6m_diff": 0.15},
            "news_signal": {"backend": "tennis"},
        },
        "2026-10-23T08:00:00Z",
    )
    sum2 = get_paper_ledger_summary(db)
    tr2 = next(t for t in sum2["bets"] if t["event_id"] == "999001")
    assert tr2["kickoff"] == "2026-10-23T12:00Z" and tr2["time_valid"] is True

    # 9. Prospective 2-Leg Combo Ledger (`paper_combos`), Auto-Grader, Calibration Attribution & Matchup Inspector
    from betscout.paper_bet import _upsert_paper_combo, settle_pending_paper_combos
    from betscout.webapp import _lookup_matchup_detail

    for d_c in doubles[:2]:
        d_c_past = {
            **d_c,
            "leg_1": {**d_c["leg_1"], "kickoff": "2026-10-20T19:45Z", "date_day": "2026-10-20"},
            "leg_2": {**d_c["leg_2"], "kickoff": "2026-10-20T13:30Z", "date_day": "2026-10-20"},
        }
        _upsert_paper_combo(db, d_c_past, "2026-10-20T08:00:00Z")
    sum_c1 = get_paper_ledger_summary(db)
    assert sum_c1["combos_total"] >= 2 and sum_c1["combos_pending"] >= 2

    # Insert settled outcomes for Udinese vs AC Milan (0-2 -> Away Win, X2 hit, Over 1.5 hit) and Herbert vs Fritz (0-2 -> Fritz Win, +1.5 Sets hit)
    conn_c = sqlite3.connect(db)
    conn_c.execute(
        "INSERT OR REPLACE INTO matches (id, league, event_id, kickoff, home, away, outcome, home_score, away_score) VALUES ('m1', 'ita.1', 'e1', '2026-10-20T19:45Z', 'Udinese', 'AC Milan', 'A', 0, 2)"
    )
    conn_c.execute(
        "INSERT OR REPLACE INTO paper_bets (league, event_id, kickoff, home, away, side, tier, composite_score, p_mkt, logged_best_odds, logged_primary_odds, latest_close_odds, clv_pct, factor_breakdown_json, logged_at, updated_at, status, settled_outcome, settled_score, pnl_best, pnl_primary) "
        "VALUES ('ita.1', 'e1', '2026-10-20T19:45Z', 'Udinese', 'AC Milan', 'A', 'top_10pct', 0.64, 0.58, 1.65, 1.65, 1.58, 0.044, '{}', '2026-10-20T08:00Z', '2026-10-20T22:00Z', 'SETTLED', 'A', '0-2', 0.65, 0.65)"
    )
    conn_c.execute(
        "INSERT OR REPLACE INTO paper_bets (league, event_id, kickoff, home, away, side, tier, composite_score, p_mkt, logged_best_odds, logged_primary_odds, latest_close_odds, clv_pct, factor_breakdown_json, logged_at, updated_at, status, settled_outcome, settled_score, pnl_best, pnl_primary) "
        "VALUES ('atp', 'e2', '2026-10-20T13:30Z', 'Herbert', 'Fritz', 'A', 'banker_70pct', 0.82, 0.82, 1.26, 1.22, 1.24, 0.016, '{}', '2026-10-20T08:00Z', '2026-10-20T16:00Z', 'SETTLED', 'A', '0-2 (4-6, 3-6)', 0.26, 0.22)"
    )
    conn_c.execute(
        "INSERT OR REPLACE INTO paper_bets (league, event_id, kickoff, home, away, side, tier, composite_score, p_mkt, logged_best_odds, logged_primary_odds, latest_close_odds, clv_pct, factor_breakdown_json, logged_at, updated_at, status, settled_outcome, settled_score, pnl_best, pnl_primary) "
        "VALUES ('nhl', 'e3', '2026-10-20T21:00Z', 'Oilers', 'Flames', 'H', 'top_15pct', 0.72, 0.70, 1.48, 1.48, 1.45, 0.02, '{}', '2026-10-20T08:00Z', '2026-10-20T23:55Z', 'SETTLED', 'H', '4-2', 0.48, 0.48)"
    )
    conn_c.execute(
        "INSERT OR REPLACE INTO paper_bets (league, event_id, kickoff, home, away, side, tier, composite_score, p_mkt, logged_best_odds, logged_primary_odds, latest_close_odds, clv_pct, factor_breakdown_json, logged_at, updated_at, status, settled_outcome, settled_score, pnl_best, pnl_primary) "
        "VALUES ('nba', 'e4', '2026-10-20T23:00Z', 'Celtics', 'Knicks', 'H', 'top_15pct', 0.66, 0.64, 1.54, 1.54, 1.50, 0.02, '{}', '2026-10-20T08:00Z', '2026-10-21T02:00Z', 'SETTLED', 'H', '118-105', 0.54, 0.54)"
    )
    conn_c.commit()
    conn_c.close()

    settled_combos_n = settle_pending_paper_combos(db)
    assert settled_combos_n >= 2
    sum_c2 = get_paper_ledger_summary(db)
    assert sum_c2["combos_settled"] >= 2 and sum_c2["combos_wins"] >= 2 and sum_c2["combos_profit_u"] > 0
    assert len(sum_c2["by_tier"]) >= 2

    m_detail = _lookup_matchup_detail(db, rec_json, "Udinese", "AC Milan", "ita.1")
    assert m_detail["ok"] is True and m_detail["home"] == "Udinese"

    # 10. Concurrent settlement notification deduplication test (atomically claims notified_at so concurrent threads send at most once)
    import threading
    from unittest.mock import patch

    conn_n = sqlite3.connect(db)
    conn_n.execute("UPDATE paper_bets SET notified_at = NULL WHERE status = 'SETTLED'")
    conn_n.commit()
    conn_n.close()

    send_calls = []

    def _fake_send_discord(msg_txt, **kwargs):
        import time
        time.sleep(0.05)
        send_calls.append(msg_txt)
        return {"ok": True, "dry_run": False, "message_id": "m1"}

    with patch("betscout.telegram_bot.send_discord_message", side_effect=_fake_send_discord):
        threads = [threading.Thread(target=notify_new_settlements_to_discord, args=(db,)) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    assert len(send_calls) >= 1 and sum(
        1 for m in send_calls if "NEW SETTLED PAPER-BET ALERT (" in m and "BETSCOUT (" not in m and "Unlock all daily VIP picks" not in m
    ) == 1, (
        f"Expected exactly 1 global Discord notification across 4 concurrent threads, got {len(send_calls)}"
    )

    # 11. Diacritic-insensitive SofaScore tennis matching & Indoor Hard surface split test
    from betscout.enrich import infer_surface
    from betscout.paper_bet import _strip_accents
    assert _strip_accents("Jiri Lehečka") == "jiri lehecka"
    assert _strip_accents("Tomáš Macháč") == "tomas machac"
    assert infer_surface("Swiss Indoors Basel") == "hard_indoor"
    assert infer_surface("Erste Bank Open Vienna") == "hard_indoor"
    assert infer_surface("Australian Open") == "hard"
    assert infer_surface("Roland Garros") == "clay"
    assert infer_surface("Wimbledon") == "grass"
    assert len(sum_c2["kelly_cum_pnl"]) == sum_c2["settled_count"]

    # 12. Live In-Play Momentum & Halftime / Second-Half Dominance Rebound Scanner test
    from betscout.paper_bet import _evaluate_inplay_soccer_momentum

    fake_live_summary = {
        "boxscore": {
            "teams": [
                {
                    "homeAway": "home",
                    "statistics": [
                        {"name": "shotsOnTarget", "displayValue": "6"},
                        {"name": "totalShots", "displayValue": "14"},
                        {"name": "wonCorners", "displayValue": "7"},
                        {"name": "possessionPct", "displayValue": "64.2"},
                    ],
                },
                {
                    "homeAway": "away",
                    "statistics": [
                        {"name": "shotsOnTarget", "displayValue": "1"},
                        {"name": "totalShots", "displayValue": "4"},
                        {"name": "wonCorners", "displayValue": "1"},
                        {"name": "possessionPct", "displayValue": "35.8"},
                    ],
                },
            ]
        }
    }
    mom = _evaluate_inplay_soccer_momentum(fake_live_summary, "H", 0, 0, "HT")
    assert mom["is_rebound_edge"] is True and mom["signal"] == "DOMINANCE_REBOUND_EDGE" and mom["sot_diff"] == 5

    # 13. Calibration Monitor & Live In-Play Dominance Rebound Discord Notifier test
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from calibration_report import compute_calibration_report
    from betscout.telegram_bot import notify_inplay_rebound_edges_to_discord

    cal_rep = compute_calibration_report(db)
    assert cal_rep["settled_count"] >= 2 and "brier_skill_vs_market" in cal_rep and "ece" in cal_rep

    conn_rb = sqlite3.connect(db)
    conn_rb.execute(
        "INSERT OR REPLACE INTO paper_bets (league, event_id, kickoff, home, away, side, tier, composite_score, p_mkt, logged_best_odds, logged_primary_odds, latest_close_odds, clv_pct, factor_breakdown_json, logged_at, updated_at, status, is_live, live_score, live_pnl, live_momentum_json) "
        "VALUES ('eng.2', 'live99', '2026-10-23T19:00Z', 'Bolton', 'Middlesbrough', 'A', 'top_8pct', 0.48, 0.62, 1.59, 1.59, 1.55, 0.025, '{}', '2026-10-23T10:00Z', '2026-10-23T19:45Z', 'PENDING', 1, '0-0 (HT)', 0.0, '{\"is_rebound_edge\": true, \"sot_for_pick\": 6, \"sot_opp\": 1, \"sot_diff\": 5, \"shots_diff\": 10, \"corners_diff\": 5, \"poss_pct\": 64.0}')"
    )
    conn_rb.commit()
    conn_rb.close()

    rb_res = notify_inplay_rebound_edges_to_discord(db, dry_run=True, global_enabled=True)
    assert rb_res["ok"] is True and rb_res["notified_count"] == 1
    # Also verify that _evaluate_inplay_soccer_momentum preserves notified_live_edge across subsequent polls!
    soc_mom_after = _evaluate_inplay_soccer_momentum(
        fake_live_summary, "H", 0, 0, "HT", prev_mom_json='{"notified_live_edge": true}'
    )
    assert soc_mom_after.get("notified_live_edge") is True
    assert "smartBetPlannerSection" in html_text and "buildSmartBetPlan" in html_text
    assert "custom-bet-chk" in html_text and "recalcModalDutching" in html_text

    # 14. Tennis Live Set-1 Deficit Rebound Edge test
    from betscout.paper_bet import _evaluate_inplay_tennis_momentum

    t_mom = _evaluate_inplay_tennis_momentum(
        t_sc="1-0 (7-6, 1-1)",
        side="A",
        win_prob=0.80,
        factor_json='{"decider_diff": 0.15, "game_elo_diff": 115.0}',
        live_status_desc="2nd Set",
    )
    assert t_mom["is_rebound_edge"] is True and t_mom["signal"] == "SET1_DEFICIT_REBOUND_EDGE"
    assert t_mom["set1_pick_games"] == 6 and t_mom["set1_opp_games"] == 7
    assert "liveAnalyzerModal" in html_text and "switchWorkspaceTab" in html_text and "walkForwardAuditPanel" in html_text

    from betscout.webapp import _analyze_live_matchup, _analyze_single_entity
    with patch("betscout.paper_bet._fetch_sofascore_tennis_odds", return_value={
        "odds_p1": 1.44, "odds_p2": 2.75, "games_line": 22.5,
        "p1_last5_win_rate": 0.80, "p2_last5_win_rate": 0.60,
        "p1_rest_hours": 28.0, "p2_rest_hours": 24.0,
        "p1_last_tourn": "Almaty", "p2_last_tourn": "Almaty",
    }):
        an_res = _analyze_live_matchup(db, rec_json, "Udinese vs AC Milan")
        assert an_res["ok"] is True and an_res["mode"] == "matchup" and "verdict" in an_res and "market_recommendations" in an_res
        ent_res = _analyze_single_entity(db, rec_json, "AC Milan")
        assert ent_res["ok"] is True and ent_res["mode"] == "entity" and "elo_rating" in ent_res and "verdict" in ent_res
        auto_ent = _analyze_live_matchup(db, rec_json, "AC Milan")
        assert auto_ent["ok"] is True and auto_ent["mode"] == "entity"
    assert "mispricingRadarSection" in html_text and "printSmartBetTicket" in html_text and "saveSlipPrefsToStorage" in html_text
    assert "inplayAlertsToggleBtn" in html_text and "🔕 Live Alerts: OFF" in html_text

    from betscout.telegram_bot import resolve_discord_webhook_for_sport
    from betscout.webapp import _load_webapp_settings, _save_webapp_settings
    assert _load_webapp_settings(tmp_path)["inplay_alerts_enabled"] is False
    _save_webapp_settings(tmp_path, inplay_alerts_enabled=True)
    assert _load_webapp_settings(tmp_path)["inplay_alerts_enabled"] is True
    _save_webapp_settings(tmp_path, inplay_alerts_enabled=False, item_key="ger.1:401884763", item_enabled=True)
    cfg_after = _load_webapp_settings(tmp_path)
    assert cfg_after["inplay_alerts_enabled"] is False and cfg_after["inplay_alert_items"]["ger.1:401884763"] is True
    assert "toggleInplayItemAlert" in html_text
    assert "exactScoreSplitterSection" in html_text and "recalcStandaloneDutchSplitter" in html_text
    assert "settingsModal" in html_text and "openSettingsModal" in html_text
    assert "EMBEDDED_MATCHUP_DETAILS" in html_text
    assert "Monthly Walk-Forward Profit &amp; Consistency" in html_text
    assert "pageLoadingOverlay" in html_text and "topLoadingBar" in html_text and "showPageLoader" in html_text
    assert "pickCardCanvas" in html_text and "renderCanvasPickCard" in html_text and "attachPngCardChk" in html_text

    # Test PNG Pick Card & Slate rendering + dry-run attachment in Discord/Telegram
    from betscout.pick_card import render_digest_slate_png, render_pick_card_png

    single_png = render_pick_card_png({
        "sport_cat": "tennis",
        "competition": "ATP Tour · Erste Bank Open",
        "date_local": "2026-10-25 14:00 CET",
        "match": "Alexander Zverev vs Martin Landaluce",
        "pick_name": "Alexander Zverev (Win Prob 88.1%)",
        "tier": "banker_70pct",
        "win_prob": 0.8808,
        "min_fair_odds": 1.14,
        "odds": 1.18,
        "odds_display": "1.18",
        "exact_score_pick": "Sets 2:0 (65.6%, Fair 1.52)",
    })
    assert single_png.startswith(b"\x89PNG\r\n\x1a\n") and len(single_png) > 4000
    slate_png = render_digest_slate_png([
        {"date_local": "2026-10-25 14:00", "match": "Zverev vs Landaluce", "pick_name": "Zverev", "win_prob": 0.88, "odds_display": "1.18"},
        {"date_local": "2026-10-25 19:45", "match": "Udinese vs AC Milan", "pick_name": "AC Milan", "win_prob": 0.63, "odds_display": "1.65"},
    ])
    assert slate_png.startswith(b"\x89PNG\r\n\x1a\n") and len(slate_png) > 4000
    d_img_res = send_discord_message("Test with PNG", dry_run=True, env_path=env_file, image_bytes=single_png)
    assert d_img_res["ok"] is True and d_img_res["has_image"] is True
    tg_img_res = send_telegram_message("Test with PNG", dry_run=True, env_path=env_file, image_bytes=single_png)
    assert tg_img_res["ok"] is True and tg_img_res["has_image"] is True

    # Test Sportradar StatsHub (Tipico) prematch markets & 28-score Correct Score parser
    from betscout.sportradar_statshub import SR_ALL_SPORTS_CATALOG, parse_tipico_prematch_markets

    assert len(SR_ALL_SPORTS_CATALOG) == 56 and SR_ALL_SPORTS_CATALOG[1] == "Soccer" and SR_ALL_SPORTS_CATALOG[5] == "Tennis"
    parsed_sr = parse_tipico_prematch_markets([
        {"_marketId": 1, "outcomes": [{"name": "{$competitor1}", "odds": 1.32}, {"name": "draw", "odds": 5.5}, {"name": "{$competitor2}", "odds": 8.2}]},
        {"_marketId": 10, "outcomes": [{"name": "{$competitor1} or draw", "odds": 1.03}, {"name": "draw or {$competitor2}", "odds": 3.3}]},
        {"_marketId": 11, "outcomes": [{"name": "{$competitor1}", "odds": 1.10}, {"name": "{$competitor2}", "odds": 6.5}]},
        {"_marketId": 41, "outcomes": [{"_id": "sr:outcome:114", "odds": 12.0}, {"_id": "sr:outcome:116", "odds": 8.2}, {"_id": "sr:outcome:130", "odds": 7.8}]},
    ])
    assert parsed_sr["odds_home"] == 1.32 and parsed_sr["double_chance_1x"] == 1.03 and parsed_sr["draw_no_bet_home"] == 1.10
    assert parsed_sr["correct_score_odds"]["1:0"] == 12.0 and parsed_sr["correct_score_odds"]["2:0"] == 8.2 and parsed_sr["correct_score_odds"]["2:1"] == 7.8

    # Test Sportradar Injury Gate, 15-Min Goal Intervals & European Sports Scanner
    from betscout.sportradar_statshub import (
        evaluate_sportradar_injury_gate,
        fetch_live_match_situations_pressure,
        fetch_team_goal_intervals,
    )
    with patch("betscout.sportradar_statshub.fetch_statshub_gismo") as mock_gismo:
        mock_gismo.return_value = [
            {"uniqueteam": {"_id": 100}, "player": {"name": "Star Striker 1", "position": {"shortname": "FWD"}}, "status": {"name": "Injured"}},
            {"uniqueteam": {"_id": 100}, "player": {"name": "Star Striker 2", "position": {"shortname": "FWD"}}, "status": {"name": "Injured"}},
            {"uniqueteam": {"_id": 100}, "player": {"name": "Starting GK", "position": {"shortname": "GK"}}, "status": {"name": "Injured"}},
        ]
        ig_res = evaluate_sportradar_injury_gate(140782, 100, 200)
        assert ig_res["veto_recommended"] is True and ig_res["backed_fwd_out"] == 2 and ig_res["prob_adjustment"] < 0

        mock_gismo.return_value = {
            "stats": {
                "totalmatches": {"total": 7},
                "scoring": {
                    "goalsscoredfirsthalfaverage": {"total": 1.25},
                    "scoringathalftimeaverage": {"total": 0.72},
                    "bothteamsscoredaverage": {"total": 0.65},
                    "goalsbyminutes": {"76-90": {"total": 0.75}, "0-15": {"total": 0.40}},
                },
                "conceding": {
                    "goalsconcededfirsthalfaverage": {"total": 0.50},
                    "goalsbyminutes": {"76-90": {"total": 0.25}, "0-15": {"total": 0.20}},
                },
            }
        }
        gi_res = fetch_team_goal_intervals(140782, 100, limit=10)
        assert gi_res["scoring_in_1h_pct"] == 72.0 and gi_res["late_76_90_total_avg"] == 1.0

        mock_gismo.return_value = {
            "situations": [
                {"team": "home", "situation": "dangerous_attack"},
                {"team": "home", "situation": "dangerous_attack"},
                {"team": "away", "situation": "dangerous_attack"},
            ]
        }
        lp_res = fetch_live_match_situations_pressure(71945334)
        assert lp_res["home_dangerous_attacks"] == 2 and lp_res["home_danger_share_pct"] == 66.7

    # Test PWA manifest, service worker, install button & version update toast in dashboard.html
    assert 'rel="manifest" href="/manifest.webmanifest"' in html_text
    assert "pwaInstallBtn" in html_text and "triggerPwaInstall" in html_text
    assert "pwaUpdateToast" in html_text and "applyPwaUpdateNow" in html_text and "initPwaAndVersionWatcher" in html_text
    assert "cfgDefaultSortSelect" in html_text and "applyGlobalDefaultSort" in html_text
    assert "event-stream-dot" in html_text and "triggerStreamPulseDots" in html_text


    # Test 3-second real-time match_timelinedelta parser (sets, games, point score & serving indicator)
    from betscout.sportradar_statshub import fetch_live_match_timelinedelta
    with patch("betscout.sportradar_statshub.get_daily_tipico_match_index", return_value=[
        {"home": "Mpetshi Perricard, Giovanni", "away": "Kovacevic, Aleksandar", "tournament": "ATP Basel", "match_obj": {"_id": 75992888}}
    ]), patch("betscout.sportradar_statshub.fetch_statshub_gismo", return_value={
        "match": {
            "_id": 75992888,
            "status": {"_id": 8, "name": "1st set", "shortName": "S1"},
            "result": {"home": 0, "away": 0, "winner": None},
            "periods": {"p1": {"home": 6, "away": 5}},
            "gamescore": {"home": 0, "away": 15, "service": "2"},
        },
        "events": [{"type": "score_change_tennis"}],
    }):
        td_live = fetch_live_match_timelinedelta("Giovanni Mpetshi Perricard", "Aleksandar Kovacevic", sport="tennis")
        assert td_live["state"] == "in" and "6-5" in td_live["score_str"] and "Pt 0-15🎾" in td_live["score_str"]









    # Test per-sport Discord webhook & Telegram multi-channel resolution via .env and UI overrides
    from betscout.telegram_bot import resolve_telegram_chat_for_sport

    env_file.write_text(
        'DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/111/global_wh"\n'
        'DISCORD_WEBHOOK_URL_TENNIS="https://discord.com/api/webhooks/222/tennis_wh"\n'
        'DISCORD_WEBHOOK_URL_SOCCER="https://discord.com/api/webhooks/333/soccer_wh"\n'
        'DISCORD_WEBHOOK_URL_HOCKEY=""\n'
        'DISCORD_WEBHOOK_URL_NHL=""\n'
        'DISCORD_WEBHOOK_URL_US_SPORTS=""\n'
        'TELEGRAM_BOT_TOKEN="123456:ABC_TEST_TOKEN"\n'
        'TELEGRAM_CHAT_ID="@betscout_global"\n'
        'TELEGRAM_CHAT_ID_TENNIS="@betscout_tennis"\n'
        'TELEGRAM_CHAT_ID_FOOTBALL="@betscout_football"\n'
        'TELEGRAM_CHAT_ID_HOCKEY=""\n'
        'TELEGRAM_CHAT_ID_US_SPORTS=""\n'
    )
    assert resolve_discord_webhook_for_sport("wta", env_path=env_file) == "https://discord.com/api/webhooks/222/tennis_wh"
    assert resolve_discord_webhook_for_sport("ger.1", env_path=env_file) == "https://discord.com/api/webhooks/333/soccer_wh"
    assert resolve_discord_webhook_for_sport("nhl", env_path=env_file) == "https://discord.com/api/webhooks/111/global_wh"
    assert resolve_discord_webhook_for_sport(
        "nhl", env_path=env_file, custom_sport_webhooks={"hockey": "https://discord.com/api/webhooks/444/hockey_ui"}
    ) == "https://discord.com/api/webhooks/444/hockey_ui"
    assert resolve_telegram_chat_for_sport("wta", env_path=env_file) == "@betscout_tennis"
    assert resolve_telegram_chat_for_sport("ger.1", env_path=env_file) == "@betscout_football"
    assert resolve_telegram_chat_for_sport("nhl", env_path=env_file) == "@betscout_global"
    assert resolve_telegram_chat_for_sport(
        "nhl", env_path=env_file, custom_sport_chats={"hockey": "@betscout_nhl_ui"}
    ) == "@betscout_nhl_ui"
    tg_env_cfg = get_telegram_env_config(env_path=env_file)
    assert tg_env_cfg["configured"] is True and tg_env_cfg["sport_chats"]["tennis"]["has_dedicated"] is True
    load_dotenv(override=True)


def test_per_sport_isolated_gates():
    from betscout.sport_models import (
        evaluate_european_sport_gate,
        evaluate_nfl_gate,
        evaluate_soccer_gate,
        evaluate_tennis_gate,
    )

    thrs = {"top_8pct": 0.3661, "top_10pct": 0.3246, "top_15pct": 0.2565, "top_25pct": 0.1579}

    # 1. Soccer: Toulouse vs Troyes stalemate-draw trap is vetoed ('pass')
    assert (
        evaluate_soccer_gate(
            "fra.1",
            0.344,
            thrs,
            0.5914,
            1.5,
            {"p_mkt": 0.908, "vig_neg": 0.286, "sot_d": 0.584, "discipline": -0.79, "h2h_adv": 0.941, "dom_rebound": -0.408, "recent_draws": 0.887},
        )
        == "pass"
    )
    # 2. Soccer: Sporting CP vs Académico de Viseu (por.1 secondary domestic with negative h2h_adv=-0.189) is vetoed ('pass') even at top_8pct score
    assert (
        evaluate_soccer_gate(
            "por.1",
            0.4572,
            thrs,
            0.7558,
            -1.2,
            {"p_mkt": 0.993, "vig_neg": -0.8, "sot_d": 0.924, "discipline": 0.889, "h2h_adv": -0.189, "dom_rebound": 0.944, "recent_draws": 0.438},
        )
        == "pass"
    )
    # 3. Soccer: Bayern Munich at Freiburg (ger.1) passes at top_10pct; Villarreal vs Espanyol (p_mkt=0.6736 < 0.68, dom_rebound=-0.408, recent_draws=-0.436) & Strasbourg vs Auxerre (sot_d=-0.463 < 0) are vetoed
    assert (
        evaluate_soccer_gate(
            "ger.1",
            0.3261,
            thrs,
            0.6886,
            2.1,
            {"p_mkt": 0.914, "vig_neg": -0.965, "sot_d": 0.934, "discipline": -0.459, "h2h_adv": 0.984, "dom_rebound": 0.437, "recent_draws": 0.438},
        )
        == "top_10pct"
    )
    assert (
        evaluate_soccer_gate(
            "esp.1",
            0.4751,
            thrs,
            0.6736,
            2.5,
            {"p_mkt": 0.971, "vig_neg": 0.31, "sot_d": 0.924, "discipline": 0.972, "h2h_adv": 0.993, "dom_rebound": -0.408, "recent_draws": -0.436},
        )
        == "pass"
    )
    assert (
        evaluate_soccer_gate(
            "fra.1",
            0.1699,
            thrs,
            0.5273,
            1.2,
            {"p_mkt": 0.554, "vig_neg": 0.556, "sot_d": -0.463, "discipline": 0.481, "h2h_adv": 0.824, "dom_rebound": -0.327, "recent_draws": -0.436},
        )
        == "pass"
    )

    # 4. Tennis: Samsonova vs Watson (game_win_pct_diff=-0.01, form_6m_diff=0.0) and Valentova vs Pohankova (win_prob=0.710, game_elo_diff=72.3, game_win_pct_diff=0.016, form_6m_diff=0.0) are vetoed by stale-form gate
    t_ok, _, _, t_reason = evaluate_tennis_gate(0.80, 1.30, 3.50, game_win_pct_diff=-0.01, form_6m_diff=0.0)
    assert t_ok is False and t_reason == "VETO_STALE_TENNIS_FORM"
    t_val_ok, _, _, t_val_reason = evaluate_tennis_gate(
        0.710, 1.40, 2.80, game_win_pct_diff=0.016, form_6m_diff=0.0, game_elo_diff=72.3, all_elo_diff=157.0
    )
    assert t_val_ok is False and t_val_reason == "VETO_STALE_TENNIS_FORM"
    # Paula Badosa vs Young Suh Lee (win_prob=0.741, game_elo_diff=78.2, game_win_pct_diff=0.062, form_6m_diff=0.0) still passes!
    t_bad_ok, _, _, _ = evaluate_tennis_gate(
        0.741, 1.346, None, game_win_pct_diff=0.062, form_6m_diff=0.0, game_elo_diff=78.2, all_elo_diff=172.9
    )
    assert t_bad_ok is True

    # 5. NFL: Steelers (+69.2 yds, +1.22 ypp, comp=0.425) and Vikings (+68.7 yds, +1.20 ypp, comp=0.595) pass;
    #    Texans (1.20 odds, +18 yds, -14.9pp Elo gap) and Jets (-11.4pp Elo gap) are vetoed
    assert evaluate_nfl_gate(0.60, 0.593, 0.589, 0.425, 1.22, 69.2, 1.571) is True
    assert evaluate_nfl_gate(0.72, 0.741, 0.690, 0.595, 1.20, 68.7, 1.360) is True
    assert evaluate_nfl_gate(0.77, 0.804, 0.655, 0.503, 0.98, 18.0, 1.200) is False
    assert evaluate_nfl_gate(0.64, 0.657, 0.543, 0.378, 1.08, 72.0, 1.420) is False

    # 6. Table Tennis: <1.28 negative-EV chalk or losing-streak favorite (Klocek vs Rudomina) is vetoed; 1.36 favorite with +0.30 form diff & Elo edge passes
    tt_bad, _, _ = evaluate_european_sport_gate("table_tennis", 0.78, 0.50, 0.0, 1.20, False, 5, 5)
    # 6. Table Tennis: <1.28 negative-EV chalk, losing-streak favorite (Klocek vs Rudomina), or >48h cold-session rust (Warzecha vs Pyrek 107.8h) is vetoed; 1.36 warmed-up favorite passes
    tt_bad, _, _ = evaluate_european_sport_gate("table_tennis", 0.78, 0.50, 0.0, 1.20, False, 5, 5)
    tt_streak_bad, _, _ = evaluate_european_sport_gate(
        "table_tennis", 0.7119, 0.50, 0.10, 1.38, False, 10, 10, recent3_diff_fav=-1.0, fav_loss_streak=3, dog_win_streak=4
    )
    tt_cold_bad, _, _ = evaluate_european_sport_gate(
        "table_tennis", 0.7432, 0.55, 0.30, 1.32, False, 10, 10, recent3_diff_fav=0.333, fav_loss_streak=0, dog_win_streak=0, fav_hours_since_last=107.8, dog_hours_since_last=83.5
    )
    tt_good, p_mod_tt, ev_tt = evaluate_european_sport_gate(
        "table_tennis", 0.72, 0.62, 0.30, 1.36, True, 5, 5, recent3_diff_fav=0.333, fav_loss_streak=0, dog_win_streak=0, fav_hours_since_last=1.5, dog_hours_since_last=1.2
    )
    assert tt_bad is False and tt_streak_bad is False and tt_cold_bad is False
    assert tt_good is True and p_mod_tt >= 0.72 and ev_tt >= 0.0

    # 6b. Tennis Career-Elo Inflation vs Modest Game-Share Veto (Alves vs Grabher), Adverse Line Drift Veto (Laura Samson vs Alice Tubello), & Sub-72% Negative Game-Share Veto (Xinran Sun vs Claire Liu)
    t_alves, _, _, t_alves_reason = evaluate_tennis_gate(
        0.8244, 1.249, 3.80, game_win_pct_diff=0.045, form_6m_diff=0.5, game_elo_diff=88.9, all_elo_diff=254.7, h2h_n=0
    )
    assert t_alves is False and t_alves_reason == "VETO_CAREER_ELO_GAME_DIVERGENCE"
    t_samson, _, _, t_samson_reason = evaluate_tennis_gate(
        0.7135, 1.47, 2.55, game_win_pct_diff=0.063, form_6m_diff=0.4, game_elo_diff=53.9, all_elo_diff=170.2, h2h_n=0, open_odds=1.383
    )
    assert t_samson is False and t_samson_reason == "VETO_ADVERSE_LINE_DRIFT"
    t_liu, _, _, t_liu_reason = evaluate_tennis_gate(
        0.7012, 1.52, 2.35, game_win_pct_diff=-0.04, form_6m_diff=0.0, game_elo_diff=76.5, all_elo_diff=130.3, h2h_n=0, decider_diff=-0.10, tourn_wins_diff=1
    )
    assert t_liu is False and t_liu_reason == "VETO_STALE_TENNIS_FORM"
    # Francesca Jones vs Nauhany Vitoria Leme Da Silva (win_prob=0.761, pick_rest_h=25.8, opp_rest_h=45.4, decider_diff=-0.05) -> Vetoed by Fatigue/Decider Deficit!
    t_jones, _, _, t_jones_reason = evaluate_tennis_gate(
        0.761, 1.28, 3.60, game_win_pct_diff=0.075, form_6m_diff=0.2, pick_rest_h=25.8, opp_rest_h=45.4, game_elo_diff=87.4, all_elo_diff=173.1, h2h_n=0, decider_diff=-0.05, tourn_wins_diff=0
    )
    assert t_jones is False and t_jones_reason == "VETO_FATIGUE_DECIDER_DEFICIT"
    # Cameron Norrie vs Daniil Medvedev (pick_rest_h=23.8, opp_rest_h=43.2, decider_diff=+0.40) -> Passes!
    t_med, _, _, _ = evaluate_tennis_gate(
        0.76, 1.17, 4.80, game_win_pct_diff=0.09, form_6m_diff=0.3, pick_rest_h=23.8, opp_rest_h=43.2, game_elo_diff=110.0, all_elo_diff=195.0, h2h_n=4, decider_diff=0.40, tourn_wins_diff=0
    )
    assert t_med is True

    # 7. NBA & NHL gates (vetoes Denver vs GSW comp=0.112, 3pt=-2.67, tov=-3.67; vetoes Dallas Stars vs Montreal Canadiens p_mod=0.5886 after 1-5 blowout vs 3-0 goalie wall; vetoes Savehof vs Amo non-Tipico handball loss-streak chalk)
    from betscout.dashboard import build_best_bets_summary
    from betscout.sport_models import evaluate_nba_gate, evaluate_nhl_gate

    assert evaluate_nba_gate(0.683, 0.692, 0.734, 0.112, 8.17, 0.0, 1.38, three_pt_diff=-2.67, tov_margin_diff=-3.67) is False
    assert evaluate_nba_gate(0.763, 0.783, 0.785, 0.242, 3.17, 0.0, 1.22, three_pt_diff=0.0, tov_margin_diff=1.50) is True
    assert evaluate_nba_gate(0.65, 0.66, 0.66, 0.24, -2.1, 1.33, 1.49) is True
    # Dallas Mavericks vs Houston Rockets (side="A", p_mod=0.6739 < 0.72, rest_for_pick=0.0, opp_win_rate_3=0.67, opp_last_margin=24.0) -> Vetoed!
    assert (
        evaluate_nba_gate(
            0.6739,
            0.675,
            0.6543,
            0.28,
            3.83,
            0.0,
            1.541,
            three_pt_diff=6.67,
            tov_margin_diff=2.50,
            side="A",
            opp_win_rate_3=0.67,
            opp_last_margin=24.0,
        )
        is False
    )
    # New Orleans Pelicans vs Denver Nuggets (side="A", p_mod=0.65, rest_for_pick=1.67 > 0.0, opp_win_rate_3=0.33, opp_last_margin=12.0) -> Passes!
    assert (
        evaluate_nba_gate(
            0.65,
            0.64,
            0.609,
            0.22,
            1.17,
            1.67,
            1.47,
            three_pt_diff=2.0,
            tov_margin_diff=-1.0,
            side="A",
            opp_win_rate_3=0.33,
            opp_last_margin=12.0,
        )
        is True
    )
    # Table Tennis: Krejci vs Hradecky (best_odds=1.48 >= 1.44, fav_wr=0.60 < 0.75, form_diff=0.40 < 0.45) -> Vetoed!
    tt_hrad_bad, _, _ = evaluate_european_sport_gate(
        "table_tennis", 0.6621, 0.55, 0.40, 1.48, False, 10, 10, recent3_diff_fav=0.333, fav_loss_streak=0, dog_win_streak=0, fav_wr=0.60
    )
    assert tt_hrad_bad is False
    # Table Tennis: Sedlak vs Just (best_odds=1.50 >= 1.44, fav_wr=0.90 >= 0.75, form_diff=0.60 >= 0.45, recent3_diff=0.667) -> Passes!
    tt_sed_ok, _, _ = evaluate_european_sport_gate(
        "table_tennis", 0.6536, 0.58, 0.60, 1.50, False, 10, 10, recent3_diff_fav=0.667, fav_loss_streak=0, dog_win_streak=0, fav_wr=0.90
    )
    assert tt_sed_ok is True
    # Dallas Stars vs Montreal Canadiens (p_mod=0.5886, p_elo=0.5391, p_mkt=0.5934, last_margin=-4.0, opp_wr3=1.0, opp_ga3=0.67) -> Vetoed!
    assert (
        evaluate_nhl_gate(
            0.5886,
            0.3644,
            9.33,
            12.0,
            0.0,
            "H",
            1.617,
            p_elo=0.5391,
            p_mkt=0.5934,
            pick_win_rate_5=0.80,
            pick_ga_5=2.40,
            pick_goal_diff=1.50,
            pick_last_margin=-4.0,
            opp_win_rate_3=1.0,
            opp_ga_3=0.67,
        )
        is False
    )
    # Tampa Bay Lightning vs Winnipeg Jets (p_mod=0.6659, p_elo=0.645, p_mkt=0.675, last_margin=-1.0, opp_wr3=0.0, opp_ga3=3.33) -> Passes!
    assert (
        evaluate_nhl_gate(
            0.6659,
            0.2291,
            6.83,
            6.67,
            0.0,
            "H",
            1.408,
            p_elo=0.645,
            p_mkt=0.675,
            pick_win_rate_5=0.80,
            pick_ga_5=2.20,
            pick_goal_diff=1.50,
            pick_last_margin=-1.0,
            opp_win_rate_3=0.0,
            opp_ga_3=3.33,
        )
        is True
    )
    # Savehof vs Amo (handball, is_tipico=False, fav_loss_streak=1) -> Vetoed!
    hb_bad, _, _ = evaluate_european_sport_gate(
        "handball", 0.8096, 0.50, 0.20, 1.21, False, 10, 10, recent3_diff_fav=0.0, fav_loss_streak=1
    )
    assert hb_bad is False
    # BM Caserio Ciudad Real vs Logrono (handball, side="A", best_odds=1.60, p_mkt=0.6107, recent3_diff_fav=0.0, fav_recent_draws=2) -> Vetoed!
    hb_draw_bad, _, _ = evaluate_european_sport_gate(
        "handball", 0.6107, 0.50, 0.20, 1.60, True, 10, 10, recent3_diff_fav=0.0, fav_loss_streak=0, fav_wr=0.60, fav_recent_draws=2, side="A"
    )
    assert hb_draw_bad is False
    # Goppingen vs Gummersbach (handball, side="A", best_odds=1.45, p_mkt=0.66, recent3_diff_fav=0.333, fav_recent_draws=0) -> Passes!
    hb_gum_ok, _, _ = evaluate_european_sport_gate(
        "handball", 0.66, 0.55, 0.30, 1.45, True, 10, 10, recent3_diff_fav=0.333, fav_loss_streak=0, fav_wr=0.70, fav_recent_draws=0, side="A"
    )
    assert hb_gum_ok is True
    # Beveridge, Darren vs Wiles, Michael (darts, is_tipico=False, best_odds=1.37 > 1.32, fav_loss_streak=1, fav_last_lost_5set=True) -> Vetoed!
    darts_bev_bad, _, _ = evaluate_european_sport_gate(
        "darts", 0.6889, 0.50, 0.20, 1.37, False, 10, 10, recent3_diff_fav=-0.333, fav_loss_streak=1, dog_win_streak=2, fav_wr=0.60, fav_last_lost_5set=True
    )
    assert darts_bev_bad is False
    # Greaves, Beau vs Warner, Adam (darts, p_mkt=0.7745, best_odds=1.25, form_diff=0.40, fav_wr=0.80, recent3_diff_fav=0.667, fav_loss_streak=0) -> Passes!
    darts_grv_ok, _, _ = evaluate_european_sport_gate(
        "darts", 0.7745, 0.58, 0.40, 1.25, False, 10, 10, recent3_diff_fav=0.667, fav_loss_streak=0, dog_win_streak=0, fav_wr=0.80
    )
    assert darts_grv_ok is True
    # Curling: Austria vs Germany (Germany @ 1.24, fav_wr=0.10, form_diff=0.0, recent3_diff=0.0) & Scotland vs Italy (5-6 loss where form_diff=0.20 < 0.30, recent3_diff=0.0 < 0.33) -> Vetoed!
    curl_ger_bad, _, _ = evaluate_european_sport_gate(
        "curling", 0.75, 0.50, 0.0, 1.24, False, 10, 10, recent3_diff_fav=0.0, fav_loss_streak=1, dog_win_streak=0, fav_wr=0.10
    )
    assert curl_ger_bad is False
    curl_sco_bad, _, _ = evaluate_european_sport_gate(
        "curling", 0.72, 0.58, 0.20, 1.33, False, 10, 10, recent3_diff_fav=0.0, fav_loss_streak=0, dog_win_streak=0, fav_wr=0.90
    )
    assert curl_sco_bad is False
    # Czechia vs Sweden (Sweden @ 1.33, fav_wr=0.90, form_diff=0.50, recent3_diff=0.333) -> Passes!
    curl_swe_ok, _, _ = evaluate_european_sport_gate(
        "curling", 0.72, 0.62, 0.50, 1.33, False, 10, 10, recent3_diff_fav=0.333, fav_loss_streak=0, dog_win_streak=0, fav_wr=0.90
    )
    assert curl_swe_ok is True

    # 7b. Secondary Market Opportunity Evaluators (Double Chance 1X/X2, DNB, Over 2.5/1.5 Goals, Under 2.5 Defense-Wall, Tennis +1.5 Sets, Under 21.5 Games, 2:0 Sets, NHL Goalie-Wall Under / Attack Over / +1.5 Puck Line, NBA Sharp-Pace Over / +7.5 Shield, NFL -2.5 FG / +7.5 Shield / Defense-Wall Under / High-Yards Over)
    from betscout.sport_models import (
        evaluate_nba_secondary_markets,
        evaluate_nfl_secondary_markets,
        evaluate_nhl_totals_market,
        evaluate_soccer_secondary_markets,
        evaluate_tennis_secondary_markets,
    )

    soc_sec = evaluate_soccer_secondary_markets(
        home="Bayern Munich",
        away="Borussia Dortmund",
        side="H",
        score=0.41,
        thresholds=thrs,
        p_model=0.69,
        p_mkt=0.65,
        best_h=1.55,
        best_d=4.30,
        best_a=5.60,
        factors_tanh_z={"sot_d": 0.62, "dom_rebound": 0.40, "recent_draws": -0.20},
        exact_score_pred={"lambda_home": 2.15, "mu_away": 0.95},
        recent_draws_raw=0.0,
        h2h_draw_rate=0.15,
    )
    soc_sec_types = {x["market_type"] for x in soc_sec}
    assert "DC_1X" in soc_sec_types and "DNB_H" in soc_sec_types and "OVER_2_5" in soc_sec_types

    soc_def_wall = evaluate_soccer_secondary_markets(
        home="Internazionale",
        away="Venezia",
        side="H",
        score=0.38,
        thresholds=thrs,
        p_model=0.72,
        p_mkt=0.68,
        best_h=1.36,
        best_d=4.80,
        best_a=8.50,
        factors_tanh_z={"sot_d": 0.70, "dom_rebound": 0.20, "recent_draws": -0.20},
        exact_score_pred={"lambda_home": 1.65, "mu_away": 0.55},
        odds_under=1.95,
        fav_ga_avg=0.50,
        fav_save_pct=0.82,
        dog_gf_avg=0.67,
        dog_sot_for_avg=2.5,
    )
    assert any(x["market_type"] == "UNDER_2_5" for x in soc_def_wall)

    ten_sec = evaluate_tennis_secondary_markets(
        player_1="Tommy Paul",
        player_2="Luciano Darderi",
        side="H",
        win_prob=0.82,
        game_win_pct_diff=0.068,
        form_6m_diff=0.35,
        game_elo_diff=112.0,
        set_score_pred={"best_of": 3, "straight_sets_score": "2:0", "straight_sets_prob": 0.69, "straight_sets_fair_odds": 1.45, "three_set_dogfight_prob": 0.25},
        totals_market={"expected_games": 20.1, "games_line": 21.5, "prob": 0.64, "book_odds": 1.76},
        surf_elo_diff=45.0,
    )
    ten_sec_types = {x["market_type"] for x in ten_sec}
    assert {"SET_HANDICAP_PLUS_1_5", "UNDER_21.5_GAMES", "SETS_2_0", "GAMES_HCAP_M3.5_H", "UNDER_2_5_SETS"}.issubset(ten_sec_types)

    nhl_sec = evaluate_nhl_totals_market("Tampa Bay Lightning", "Winnipeg Jets", 6.0, 1.88, 6.75, 65.5)
    assert len(nhl_sec) >= 1 and nhl_sec[0]["tier"] == "totals_over"
    nhl_under_sec = evaluate_nhl_totals_market(
        "Minnesota Wild", "Seattle Kraken", 6.0, 1.90, 5.20, 52.0, odds_under=1.91, combined_shots_against=53.5, side="H", p_mkt=0.60, p_elo=0.61, sog_diff=4.5, vol_diff=5.0
    )
    nhl_u_types = {x["market_type"] for x in nhl_under_sec}
    assert "UNDER_6.0_GOALS" in nhl_u_types and "PUCKLINE_P1.5_H" in nhl_u_types

    nba_sec = evaluate_nba_secondary_markets(
        home="Boston Celtics",
        away="Indiana Pacers",
        side="H",
        p_mkt=0.66,
        p_elo=0.67,
        fg_pct_diff=3.2,
        rest_for_pick=0.0,
        line_total=235.5,
        odds_over=1.91,
        exp_total_pts=228.0,
    )
    nba_types = {x["market_type"] for x in nba_sec}
    assert "OVER_235.5_POINTS" in nba_types and "SPREAD_P7.5_H" not in nba_types

    nfl_sec = evaluate_nfl_secondary_markets(
        home="Minnesota Vikings",
        away="Indianapolis Colts",
        side="H",
        p_mkt=0.68,
        p_elo=0.66,
        ypp_diff=1.15,
        yards_diff=68.0,
        line_total=44.5,
        odds_under=1.91,
        comb_ga_avg=35.5,
        comb_yards_allowed=595.0,
    )
    nfl_types = {x["market_type"] for x in nfl_sec}
    assert "SPREAD_M2.5_H" in nfl_types and "SPREAD_P7.5_H" not in nfl_types and "UNDER_44.5_POINTS" in nfl_types

    # 7b-2. Test Football Bayern vs Dortmund Top-25% Indiscipline/Draw-Trap Veto, Tennis Vacherot vs Fritz Decider Veto, and 4-Outcome Tennis Set-Score Distribution
    from betscout.exact_score import predict_tennis_set_scores

    assert (
        evaluate_soccer_gate(
            "ger.1",
            0.223,
            thrs,
            0.711,
            1.8,
            {"p_mkt": 0.96, "vig_neg": -0.738, "sot_d": 0.905, "discipline": -0.296, "h2h_adv": 0.289, "dom_rebound": -0.408, "recent_draws": 0.438},
        )
        == "pass"
    )
    t_fritz_ok, _, _, t_fritz_reason = evaluate_tennis_gate(
        0.7285, 1.27, 3.60, game_win_pct_diff=0.049, form_6m_diff=0.333, game_elo_diff=66.0, all_elo_diff=153.2, h2h_n=1, decider_diff=-0.20, tourn_wins_diff=0
    )
    assert t_fritz_ok is False and t_fritz_reason == "VETO_WEAK_DECIDER_RESILIENCE"
    t_fern_ok, _, _, _ = evaluate_tennis_gate(
        0.7277, 1.383, 3.10, game_win_pct_diff=0.027, form_6m_diff=0.20, game_elo_diff=77.0, all_elo_diff=131.2, surf_elo_diff=149.8, h2h_n=2, decider_diff=-0.20, tourn_wins_diff=1
    )
    assert t_fern_ok is True
    # Ignacio Buse vs Zizou Bergs (Bergs @ 1.28, win_prob=0.7157 < 0.76, surf_elo_diff=-14.6 < 0.0) -> Vetoed by VETO_NEGATIVE_SURFACE_ELO!
    t_bergs_ok, _, _, t_bergs_reason = evaluate_tennis_gate(
        0.7157, 1.28, 3.60, game_win_pct_diff=0.06, form_6m_diff=0.20, game_elo_diff=67.8, all_elo_diff=113.6, surf_elo_diff=-14.6, h2h_n=1, decider_diff=0.0, tourn_wins_diff=0
    )
    assert t_bergs_ok is False and t_bergs_reason == "VETO_NEGATIVE_SURFACE_ELO"
    # Lorenzo Musetti vs Luca Van Assche (Musetti @ 1.305, win_prob=0.692 < 0.72, pick_rest_h=25.8 <= 26.5, tourn_wins_diff=0) -> Vetoed by VETO_SHORT_TURNAROUND_DOGFIGHT!
    t_mus_ok, _, _, t_mus_reason = evaluate_tennis_gate(
        0.692, 1.305, 3.40, game_win_pct_diff=0.106, form_6m_diff=0.20, pick_rest_h=25.8, opp_rest_h=27.0, game_elo_diff=99.3, all_elo_diff=255.0, surf_elo_diff=80.0, h2h_n=2, decider_diff=0.0, tourn_wins_diff=0
    )
    assert t_mus_ok is False and t_mus_reason == "VETO_SHORT_TURNAROUND_DOGFIGHT"

    # Deep Football xG Regression & 20-Match Long-Term H2H Gate + UEFA Secondary Market Shield
    assert (
        evaluate_soccer_gate(
            "eng.1",
            0.22,
            thrs,
            0.64,
            2.1,
            {"p_mkt": 0.85, "vig_neg": 0.20, "sot_d": 0.55, "discipline": 0.30, "h2h_adv": 0.40, "dom_rebound": -0.25, "recent_draws": -0.10},
            deep_stats={"available": True, "xg_comparison": {"home": {"goals_minus_xg": 6.2}}},
            side="H",
        )
        == "pass"
    )
    uefa_sec = evaluate_soccer_secondary_markets(
        home="Sunderland",
        away="Dinamo Zagreb",
        side="H",
        score=0.21,
        thresholds=thrs,
        p_model=0.69,
        p_mkt=0.65,
        best_h=1.60,
        best_d=4.20,
        best_a=5.40,
        factors_tanh_z={"sot_d": 0.55, "dom_rebound": 0.30, "recent_draws": -0.20},
        exact_score_pred={"lambda_home": 1.95, "mu_away": 1.05},
        recent_draws_raw=0.10,
        h2h_draw_rate=0.15,
        league="uefa.europa",
        deep_stats={
            "available": True,
            "team_splits": {
                "home": {
                    "goals_Toggle": {"over_25_pct": 66.0, "btts_pct": 65.0},
                    "half_splits": {"ht_over_05_pct": 80.0},
                    "corners_and_cards": {"corners_per_game": 11.2, "corners_over_95_pct": 68.0, "cards_per_game": 4.8, "cards_over_35_pct": 66.0},
                },
                "away": {
                    "goals_Toggle": {"over_25_pct": 64.0, "btts_pct": 62.0},
                    "half_splits": {"ht_over_05_pct": 78.0},
                    "corners_and_cards": {"corners_per_game": 10.6, "corners_over_95_pct": 64.0, "cards_per_game": 4.6, "cards_over_35_pct": 65.0},
                },
            },
        },
    )
    uefa_types = {x["market_type"] for x in uefa_sec}
    assert {"DC_1X", "OVER_2_5", "BTTS_YES", "HT_OVER_0_5", "CORNERS_OVER_9_5", "CARDS_OVER_3_5"}.issubset(uefa_types)

    from betscout.sport_models import evaluate_european_secondary_markets

    hb_sec = evaluate_european_secondary_markets(
        sport_slug="handball",
        home="Goppingen",
        away="Gummersbach",
        side="A",
        p_model=0.72,
        p_mkt=0.68,
        best_odds=1.45,
        form_diff_fav=0.35,
        recent3_diff_fav=0.333,
        parsed_markets={"total_line": 58.5, "odds_over": 1.85},
    )
    assert {x["market_type"] for x in hb_sec} == {"DC_X2", "OVER_58.5_GOALS"}

    tt_sec = evaluate_european_secondary_markets(
        sport_slug="table_tennis",
        home="Wagner, Mark Robin",
        away="Nohejl, Vaclav (2005)",
        side="A",
        p_model=0.78,
        p_mkt=0.74,
        best_odds=1.32,
        form_diff_fav=0.40,
        fav_wr=0.80,
    )
    assert any(x["market_type"] == "SET_HANDICAP_PLUS_1_5" and x["side"] == "PLUS15_A" for x in tt_sec)

    mma_sec = evaluate_european_secondary_markets(
        sport_slug="mma",
        home="Mkhwanazi, Godfrey",
        away="Hinda, Veja",
        side="A",
        p_model=0.76,
        p_mkt=0.73,
        best_odds=1.37,
        form_diff_fav=0.30,
    )
    # UEFA Away-Draw & Indiscipline Veto (e.g. AGF 0-0 Braga @ 2.05 where p_mkt=0.5405 < 0.60,
    # and Lincoln Red Imps 1-0 Hajduk Split where away favorite had extreme indiscipline disc_z=-0.95 and recent_draws=-0.733)
    assert (
        evaluate_soccer_gate(
            "uefa.europa.conf",
            0.12,
            thrs,
            0.5405,
            2.1,
            {"p_mkt": 0.65, "vig_neg": 0.20, "sot_d": 0.55, "discipline": 0.10, "h2h_adv": 0.0, "dom_rebound": 0.25, "recent_draws": 0.10},
            side="A",
        )
        == "pass"
    )
    assert (
        evaluate_soccer_gate(
            "uefa.europa.conf",
            0.18,
            thrs,
            0.7472,
            2.5,
            {"p_mkt": 0.988, "vig_neg": 0.53, "sot_d": 0.976, "discipline": -0.95, "h2h_adv": -0.189, "dom_rebound": -0.408, "recent_draws": -0.733},
            side="A",
        )
        == "pass"
    )
    assert mma_sec == []
    assert "ASIAN_HCAP_M1.0_H" in soc_sec_types

    set_dist_h = predict_tennis_set_scores(
        win_prob=0.76,
        side="H",
        game_win_pct_diff=0.065,
        form_6m_diff=0.35,
        best_of=3,
        tour="ATP",
        surface="hard",
        fav_straight_sets_rate=0.78,
        dog_set_steal_rate=0.22,
        decider_diff=0.25,
    )
    dist_map = set_dist_h["distribution"]
    assert set(dist_map.keys()) == {"2:0", "2:1", "1:2", "0:2"}
    assert abs(sum(dist_map.values()) - 1.0) <= 0.01
    assert set_dist_h["straight_sets_prob"] == dist_map["2:0"]
    assert set_dist_h["plus_1_5_sets_prob"] >= 0.85
    assert "three_set_dogfight_prob" in set_dist_h

    # 7c. Test T-60m 1-Hour Pre-Match Reminder Notification (text-only with emojis, no PNG attachment)
    import sqlite3
    import tempfile
    from datetime import datetime, timedelta, timezone
    from pathlib import Path
    from betscout.paper_bet import PAPER_SCHEMA
    from betscout.telegram_bot import notify_t60_reminders_to_discord

    with tempfile.TemporaryDirectory() as tmp_d:
        rem_db = Path(tmp_d) / "rem_test.db"
        c_rem = sqlite3.connect(rem_db)
        c_rem.executescript(PAPER_SCHEMA)
        ko_in_45m = (datetime.now(timezone.utc) + timedelta(minutes=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
        c_rem.execute(
            """
            INSERT INTO paper_bets (
                league, event_id, kickoff, time_valid, home, away, side, tier,
                composite_score, p_mkt, open_odds, logged_best_odds, logged_primary_odds,
                latest_close_odds, clv_pct, exact_score_pred, factor_breakdown_json,
                logged_at, updated_at, status
            ) VALUES ('esp.1', '999888', ?, 1, 'Villarreal', 'Espanyol', 'H', 'top_8pct',
                      0.74, 0.69, 1.44, 1.44, 1.44, 1.40, 0.0286, '2:0 | Cluster 2:0/1:0/2:1', '{}',
                      ?, ?, 'PENDING')
            """,
            (ko_in_45m, ko_in_45m, ko_in_45m),
        )
        c_rem.commit()
        c_rem.close()
        rem_res = notify_t60_reminders_to_discord(rem_db, webhook_url="https://discord.com/api/webhooks/111/test", dry_run=True)
        assert rem_res["ok"] is True and rem_res["reminded_count"] == 1 and rem_res.get("has_image") is not True
        assert "1-HOUR PRE-MATCH REMINDER" in rem_res["preview"] and "⏳ **T-" in rem_res["preview"] and "Villarreal vs Espanyol" in rem_res["preview"]

        # 7d. Test Prospective Secondary-Market Grading (OVER_2_5, DC_X2, PLUS15_H) & by_market ledger attribution
        from betscout.paper_bet import get_paper_ledger_summary, settle_pending_paper_bets

        c_sec = sqlite3.connect(rem_db)
        c_sec.execute(
            "CREATE TABLE IF NOT EXISTS matches (event_id TEXT, league TEXT, sport TEXT, kickoff TEXT, home TEXT, away TEXT, home_score REAL, away_score REAL, outcome TEXT, PRIMARY KEY (league, event_id))"
        )
        c_sec.execute(
            "INSERT OR REPLACE INTO matches VALUES ('999888', 'esp.1', 'soccer', '2026-10-20T20:00:00Z', 'Villarreal', 'Espanyol', 3, 1, 'H')"
        )
        c_sec.execute(
            """
            INSERT OR REPLACE INTO paper_bets (
                league, event_id, kickoff, time_valid, home, away, side, tier,
                composite_score, p_mkt, open_odds, logged_best_odds, logged_primary_odds,
                latest_close_odds, clv_pct, factor_breakdown_json, logged_at, updated_at, status
            ) VALUES ('esp.1', '999888::OVER_2_5', '2026-10-20T20:00:00Z', 1, 'Villarreal', 'Espanyol', 'OVER_2_5', 'totals_over',
                      0.82, 0.78, 1.52, 1.52, 1.52, 1.52, 0.0, '{}', '2026-10-20T10:00:00Z', '2026-10-20T10:00:00Z', 'PENDING')
            """
        )
        c_sec.commit()
        c_sec.close()
        settled_sec_n = settle_pending_paper_bets(rem_db)
        assert settled_sec_n >= 1
        sum_sec = get_paper_ledger_summary(rem_db)
        ov_bet = next(b for b in sum_sec["bets"] if b["event_id"] == "999888::OVER_2_5")
        assert ov_bet["status"] == "SETTLED" and ov_bet["pnl_best"] == 0.52 and ov_bet["pick_display"] == "Over 2.5 Goals"
        assert any(m["market"] in ("Totals & Exact Sets", "Over/Under Totals & Straight Sets") and m["wins"] == 1 for m in sum_sec["by_market"])

        # 7e. Test Overestimated Favorite Fade (`evaluate_paper_tiger_fade`) & Hybrid Football Combos (`DC_OVER_1_5`, `WIN_OVER_1_5`)
        from betscout.sport_models import evaluate_paper_tiger_fade, evaluate_soccer_secondary_markets

        nfl_fade = evaluate_paper_tiger_fade(
            sport_slug="nfl",
            home="New Orleans Saints",
            away="Cleveland Browns",
            fav_side="H",
            fav_odds=1.59,
            dog_odds=2.42,
            eff_diff_fav=-1.27,
            vol_diff_fav=-45.0,
            fav_gap_pp=-33.3,
            fav_record_str="1W-3L",
        )
        assert nfl_fade is not None and nfl_fade["tier"] == "fade_trap" and "Cleveland Browns +7.5" in nfl_fade["pick_name"]

        nhl_fade = evaluate_paper_tiger_fade(
            sport_slug="nhl",
            home="Anaheim Ducks",
            away="Pittsburgh Penguins",
            fav_side="H",
            fav_odds=1.83,
            dog_odds=2.00,
            vol_diff_fav=-2.33,
            fav_gap_pp=-20.5,
            fav_record_str="6W-9L",
        )
        assert nhl_fade is not None and nhl_fade["tier"] == "fade_trap" and "Pittsburgh Penguins X2 / +1.5" in nhl_fade["pick_name"]

        soc_sec = evaluate_soccer_secondary_markets(
            home="Bayer Leverkusen",
            away="Bochum",
            side="H",
            score=0.45,
            thresholds={"top_10pct": 0.32, "top_15pct": 0.25, "top_25pct": 0.15},
            p_model=0.72,
            p_mkt=0.68,
            best_h=1.42,
            best_d=4.50,
            best_a=7.00,
            factors_tanh_z={"sot_d": 0.65, "dom_rebound": 0.35},
            exact_score_pred={"lambda_home": 2.15, "mu_away": 0.95},
            recent_draws_raw=0.0,
            fav_corners_for_avg=6.6,
            dog_corners_ag_avg=5.8,
            comb_corners_avg=11.0,
            comb_cards_avg=4.8,
            comb_fouls_avg=25.5,
        )
        sec_types = {x["market_type"] for x in soc_sec}
        assert "DC_OVER_1_5_H" in sec_types and "WIN_OVER_1_5_H" in sec_types
        assert "TEAM_CORNERS_O4.5_H" in sec_types and "CORNERS_OVER_8_5" in sec_types and "CARDS_OVER_3_5" in sec_types

        # 7f. Test Tennis Short-Turnaround (<22.5h) + Negative Decider Exhaustion Veto (Blinkova vs Lansere)
        from betscout.sport_models import evaluate_tennis_gate

        t_ok_blinkova, _, _, t_reason_blinkova = evaluate_tennis_gate(
            win_prob=0.814,
            book_odds=1.25,
            opp_book_odds=3.30,
            game_win_pct_diff=0.023,
            form_6m_diff=0.0,
            pick_rest_h=19.5,
            opp_rest_h=22.0,
            pick_last_tourn="angola",
            cur_tourn_city="angola",
            game_elo_diff=103.7,
            all_elo_diff=233.7,
            surf_elo_diff=212.4,
            h2h_n=0,
            open_odds=1.25,
            decider_diff=-0.075,
            tourn_wins_diff=0,
        )
        assert t_ok_blinkova is False and t_reason_blinkova == "VETO_SHORT_TURNAROUND_EXHAUSTION"
    sample_rec = {
        "qualifying_picks": [],
        "tennis_picks": [],
        "other_sport_picks": [
            {"sport": "basketball", "league": "NBA", "league_name": "NBA", "kickoff": "2026-10-26T23:30Z", "home": "Celtics", "away": "Bulls", "side": "H", "pick": "Celtics", "tier": "high_conf", "p_model": 0.82, "p_mkt": 0.84, "best_odds": 1.16, "ev_pct": 1.2},
            {"sport": "hockey", "league": "NHL", "league_name": "NHL", "kickoff": "2026-10-26T23:00Z", "home": "Stars", "away": "Islanders", "side": "H", "pick": "Stars", "tier": "solid", "p_model": 0.65, "p_mkt": 0.64, "best_odds": 1.50, "ev_pct": 1.5},
        ],
    }
    all_bb = build_best_bets_summary(sample_rec, min_odds=1.10)
    dis_bb = build_best_bets_summary(sample_rec, min_odds=1.10, disabled_sports={"basketball"})
    assert len(all_bb) == 2 and len(dis_bb) == 1 and dis_bb[0]["sport_cat"] == "hockey"

    # 8. Option D Cloud Run & Firebase Auth RBAC verification
    import os
    from betscout.webapp import get_firebase_auth_config, verify_admin_request_auth

    # Default local mode (no FIREBASE_WEB_API_KEY / FIREBASE_ADMIN_EMAILS): all requests allowed
    os.environ.pop("FIREBASE_WEB_API_KEY", None)
    os.environ.pop("VITE_FIREBASE_API_KEY", None)
    os.environ.pop("FIREBASE_ADMIN_EMAILS", None)
    os.environ.pop("BETSCOUT_ADMIN_EMAILS", None)
    assert get_firebase_auth_config()["enabled"] is False
    ok_local, actor_local, _ = verify_admin_request_auth(None)
    assert ok_local is True and actor_local == "local_admin"

    # Cloud Run mode with FIREBASE_WEB_API_KEY + FIREBASE_ADMIN_EMAILS + BETSCOUT_CRON_SECRET
    os.environ["FIREBASE_WEB_API_KEY"] = "AIzaSy_test_key"
    os.environ["FIREBASE_ADMIN_EMAILS"] = "support@betscout.app"
    os.environ["BETSCOUT_CRON_SECRET"] = "secret_scheduler_token_123"
    try:
        assert get_firebase_auth_config()["enabled"] is True
        ok_unauth, _, err_unauth = verify_admin_request_auth(None)
        assert ok_unauth is False and "Authentication required" in err_unauth
        ok_cron, actor_cron, _ = verify_admin_request_auth("Bearer secret_scheduler_token_123")
        assert ok_cron is True and actor_cron == "cloud_scheduler"
    finally:
        os.environ.pop("FIREBASE_WEB_API_KEY", None)
        os.environ.pop("FIREBASE_ADMIN_EMAILS", None)
        os.environ.pop("BETSCOUT_CRON_SECRET", None)


def test_monetization_api_keys_subscribers_and_redaction(tmp_path: Path):
    from betscout.monetization import (
        add_subscriber_webhook,
        build_openapi_v1_spec,
        check_is_active_subscriber,
        create_api_key,
        handle_stripe_webhook_event,
        list_api_keys,
        list_subscriber_webhooks,
        redact_recommendations_for_free_tier,
        revoke_api_key,
        upsert_subscriber,
        validate_and_meter_api_key,
    )

    db_m = tmp_path / "betscout.db"
    # 1. API Key creation, tier enforcement, metering, and revocation
    created = create_api_key(db_m, owner_email="client@syndicate.io", plan_tier="starter", daily_limit=2)
    assert created["ok"] is True and created["api_key"].startswith("bs_live_")
    raw_k = created["api_key"]

    # Starter key passes starter endpoint (1/2 used)
    ok1, info1, hdr1, st1 = validate_and_meter_api_key(db_m, raw_k, required_tier="starter")
    assert ok1 is True and st1 == 200 and hdr1["X-RateLimit-Remaining"] == "1"

    # Starter key rejected on 'pro' endpoint (403)
    ok_pro, err_pro, _, st_pro = validate_and_meter_api_key(db_m, raw_k, required_tier="pro")
    assert ok_pro is False and st_pro == 403 and "requires 'pro'" in err_pro["error"]

    # 2nd starter call succeeds (2/2 used); 3rd call hits 429 quota limit
    ok2, _, hdr2, st2 = validate_and_meter_api_key(db_m, raw_k, required_tier="starter")
    assert ok2 is True and st2 == 200 and hdr2["X-RateLimit-Remaining"] == "0"
    ok3, err3, _, st3 = validate_and_meter_api_key(db_m, raw_k, required_tier="starter")
    assert ok3 is False and st3 == 429 and "Daily API quota exceeded" in err3["error"]

    # Revoke key
    assert revoke_api_key(db_m, created["key_id"]) is True
    ok_rev, _, _, st_rev = validate_and_meter_api_key(db_m, raw_k, required_tier="starter")
    assert ok_rev is False and st_rev == 401
    assert len(list_api_keys(db_m)) == 1

    # 2. Subscribers & Stripe Webhook auto-provisioning
    upsert_subscriber(db_m, email="pro_user@gmail.com", plan_tier="pro", status="active")
    is_sub, tier_sub = check_is_active_subscriber(db_m, "pro_user@gmail.com")
    assert is_sub is True and tier_sub == "pro"

    stripe_payload = b'{"id": "evt_123", "livemode": true, "type": "checkout.session.completed", "data": {"object": {"customer_email": "buyer@quant.com", "customer": "cus_123", "subscription": "sub_456", "payment_status": "paid", "metadata": {"plan_tier": "api_pro"}}}}'
    with patch("betscout.monetization._stripe_api_call", return_value=json.loads(stripe_payload)):
        wh_res = handle_stripe_webhook_event(db_m, stripe_payload)
    assert wh_res["ok"] is True and wh_res["action"] == "provisioned"
    assert check_is_active_subscriber(db_m, "buyer@quant.com")[0] is True

    # 3. B2B Subscriber Webhooks
    add_subscriber_webhook(db_m, "buyer@quant.com", "discord", "https://discord.com/api/webhooks/999/b2b_wh", "tennis")
    assert len(list_subscriber_webhooks(db_m)) == 1

    # 4. Server-side Free-tier Redaction (keeps settled rows & N preview picks, locks remaining picks)
    raw_rec = {
        "qualifying_picks": [
            {"action": "PAPER_BET", "kickoff": "2026-10-26T12:00Z", "home": "Team A", "away": "Team B", "best_odds": 1.45},
            {"action": "PAPER_BET", "kickoff": "2026-10-26T18:00Z", "home": "Secret Team C", "away": "Secret Team D", "best_odds": 1.65,
             "news_signal": {"injury_gate": {"backed_out": ["Secret Striker"]}},
             "secondary_opportunities": [{"pick_name": "Secret Team C or Draw (1X)", "rationale": "Protects Secret Team C"}]},
        ],
        "tennis_picks": [
            {"kickoff": "2026-10-26T20:00Z", "player_1": "Secret Player E", "player_2": "Secret Player F", "pick": "Secret Player E", "win_prob": 0.82},
        ],
        "other_sport_picks": [],
        "recommended_doubles": [{"leg_1": {"match": "Secret C vs D", "pick": "Secret C"}, "leg_2": {"match": "Secret E vs F", "pick": "Secret E"}}],
        "paper_ledger": {
            "bets": [
                {"status": "SETTLED", "home": "Bayern Munich", "away": "Freiburg", "logged_best_odds": 1.38},
                {"status": "PENDING", "home": "Secret Team C", "away": "Secret Team D", "logged_best_odds": 1.65},
            ]
        },
    }
    redacted = redact_recommendations_for_free_tier(raw_rec, free_preview_count=1)
    # 1st earliest pick (Team A vs Team B) stays unlocked
    assert redacted["qualifying_picks"][0]["home"] == "Team A"
    # 2nd pick & tennis pick are server-side redacted
    assert "🔒 Pro" in redacted["qualifying_picks"][1]["home"]
    assert "Secret" not in str(redacted["qualifying_picks"][1])
    assert "🔒 Pro" in redacted["tennis_picks"][0]["player_1"]
    # Settled ledger row remains 100% visible, while pending non-preview row is redacted
    assert redacted["paper_ledger"]["bets"][0]["home"] == "Bayern Munich"
    assert "🔒 Pro" in redacted["paper_ledger"]["bets"][1]["home"]
    assert build_openapi_v1_spec()["openapi"] == "3.1.0"


def test_nhl_table_tennis_and_tennis_loss_veto_gates():
    from betscout.sport_models import (
        evaluate_european_sport_gate,
        evaluate_nhl_gate,
        evaluate_tennis_gate,
        route_major_league_gate,
    )

    # 1. NHL Leaky-Defense & Slumping-Form Veto (Anaheim Ducks vs Vancouver Canucks: 1W-4L last 5, GA5=4.00, GoalDiff=-0.50, EV=-6.58%)
    assert (
        evaluate_nhl_gate(
            p_mod=0.6579,
            comp_score=0.12,
            save_pct_diff=8.0,
            shots_diff=5.0,
            rest_for_pick=0.33,
            side="H",
            odds_pick=1.42,
            p_elo=0.52,
            p_mkt=0.6468,
            pick_win_rate_5=0.20,
            pick_ga_5=4.00,
            pick_goal_diff=-0.50,
        )
        is False
    )
    assert (
        route_major_league_gate(
            league="nhl",
            p_mod=0.6579,
            p_mkt=0.6468,
            p_elo=0.62,
            comp_score=0.18,
            sot_f=8.0,
            vol_f=5.0,
            rest_for_pick=0.33,
            side="H",
            odds_pick=1.42,
            pick_win_rate_5=0.60,
            pick_ga_5=2.40,
            pick_goal_diff=1.20,
        )
        is False  # EV = (0.6579 * 1.42 - 1) * 100 = -6.58% < -3.5%
    )
    # Strong NHL favorite with solid defense & fair 2-way price passes
    assert (
        route_major_league_gate(
            league="nhl",
            p_mod=0.66,
            p_mkt=0.64,
            p_elo=0.62,
            comp_score=0.18,
            sot_f=8.0,
            vol_f=5.0,
            rest_for_pick=0.33,
            side="H",
            odds_pick=1.52,
            pick_win_rate_5=0.60,
            pick_ga_5=2.40,
            pick_goal_diff=1.20,
        )
        is True
    )

    # 2. Table Tennis Session Workload (>=13 sets in 3.5h) & 5-Set Decider Hangover Veto (Machelski vs Nocun 22:05Z)
    passed_tt_loss, _, _ = evaluate_european_sport_gate(
        sport_slug="table_tennis",
        p_mkt=0.7524,
        p_elo_fav=0.55,
        form_diff_fav=0.30,
        best_odds=1.30,
        is_tipico=True,
        n_form_home=10,
        n_form_away=10,
        recent3_diff_fav=0.0,
        fav_wr=0.60,
        fav_session_sets_3h=14,
        fav_last_lost_5set=True,
    )
    assert passed_tt_loss is False

    # Rested next-session rematch (9 sets in 3.5h, no 5-set decider loss, positive Last-3 form) passes
    passed_tt_win, _, _ = evaluate_european_sport_gate(
        sport_slug="table_tennis",
        p_mkt=0.762,
        p_elo_fav=0.55,
        form_diff_fav=0.25,
        best_odds=1.29,
        is_tipico=True,
        n_form_home=10,
        n_form_away=10,
        recent3_diff_fav=0.333,
        fav_wr=0.60,
        fav_session_sets_3h=9,
        fav_last_lost_5set=False,
    )
    assert passed_tt_win is True

    # 3. Tennis Court-Acclimatization Veto (Griekspoor vs Lehecka: win_prob=0.754 < 0.80, tourn_wins_diff=-1)
    t_ok, _, _, t_reason = evaluate_tennis_gate(
        win_prob=0.7542,
        book_odds=1.372,
        opp_book_odds=3.10,
        game_win_pct_diff=0.102,
        form_6m_diff=0.333,
        game_elo_diff=72.6,
        all_elo_diff=182.1,
        h2h_n=0,
        decider_diff=0.0,
        tourn_wins_diff=-1,
    )
    # 4. Darts Immediate H2H Loss Veto (Coulson, Derek vs Davies, David: Davies beat Coulson 4-2 in their immediately preceding match)
    passed_darts_loss, _, _ = evaluate_european_sport_gate(
        sport_slug="darts",
        p_mkt=0.6575,
        p_elo_fav=0.55,
        form_diff_fav=0.30,
        best_odds=1.35,
        is_tipico=True,
        n_form_home=10,
        n_form_away=10,
        recent3_diff_fav=0.0,
        fav_loss_streak=1,
        dog_win_streak=1,
        fav_lost_last_h2h=True,
    )
    assert passed_darts_loss is False

    # 5. Handball Fresh-Defeat & Consensus-Only Heavy Chalk Veto (Savehof vs Amo: Savehof lost prior match, fav_loss_streak=1, is_tipico=False)
    passed_hb_loss, _, _ = evaluate_european_sport_gate(
        sport_slug="handball",
        p_mkt=0.8096,
        p_elo_fav=0.55,
        form_diff_fav=0.30,
        best_odds=1.21,
        is_tipico=False,
        n_form_home=10,
        n_form_away=10,
        recent3_diff_fav=0.0,
        fav_loss_streak=1,
        dog_win_streak=0,
        fav_wr=0.80,
    )
    assert passed_hb_loss is False

    # 6. Football Stalemate-Draw & Weak-Shot-Dominance Vetoes (Bayern Munich W vs Real Madrid W 2-2 & AC Milan vs Bologna 2-4)
    from betscout.sport_models import evaluate_soccer_gate

    thresholds_sample = {"top_8pct": 0.36, "top_10pct": 0.31, "top_15pct": 0.26, "top_25pct": 0.17}
    assert (
        evaluate_soccer_gate(
            league="uefa.wchampions",
            score=0.244,
            thresholds=thresholds_sample,
            p_mkt=0.6277,
            ev_pct=2.5,
            factors_tanh_z={
                "p_mkt": 0.904,
                "vig_neg": -0.925,
                "sot_d": 0.982,
                "discipline": -0.673,
                "h2h_adv": 0.941,
                "dom_rebound": -0.408,
                "recent_draws": 0.887,
            },
        )
        == "pass"
    )
    assert (
        evaluate_soccer_gate(
            league="ita.1",
            score=0.3436,
            thresholds=thresholds_sample,
            p_mkt=0.5818,
            ev_pct=1.8,
            factors_tanh_z={
                "p_mkt": 0.766,
                "vig_neg": -0.167,
                "sot_d": 0.226,
                "discipline": 0.481,
                "h2h_adv": 0.621,
                "dom_rebound": -0.408,
                "recent_draws": 0.887,
            },
        )
        == "pass"
    )



def test_notify_new_picks_to_discord_dry_run(tmp_path: Path):
    from betscout.telegram_bot import notify_new_picks_to_discord

    db = tmp_path / "picks_notify.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE matches (
            event_id TEXT, league TEXT, sport TEXT, kickoff TEXT,
            home TEXT, away TEXT, home_score REAL, away_score REAL, outcome TEXT
        );
        """
        + PAPER_SCHEMA
    )
    conn.commit()
    conn.close()

    _upsert_paper_bet(
        db,
        {
            "league": "ita.1",
            "event_id": "401874988",
            "kickoff": "2026-10-28T19:45Z",
            "home": "Genoa",
            "away": "Juventus",
            "side": "A",
            "tier": "top_8pct",
            "score": 0.5016,
            "p_mkt": 0.60,
            "open_odds": 1.65,
            "best_odds": 1.65,
            "primary_odds": 1.65,
            "close_odds": 1.65,
            "synthetic_dc_odds": 1.15,
            "factors_tanh_z": {"p_mkt": 0.77, "sot_d": 0.868},
            "news_signal": {"backend": "none"},
            "exact_score_pred": "0:2 (16.2%) · Cluster 0:1 / 0:2 / 1:2",
        },
        "2026-10-28T08:00:00Z",
    )

    res = notify_new_picks_to_discord(db, webhook_url="https://discord.com/api/webhooks/123/abc", dry_run=True)
    assert res["ok"] is True and res["notified_picks_count"] == 1
    assert "NEW HIGH-CONVICTION PRE-MATCH PICK" in res["preview"]
    assert "Genoa vs Juventus" in res["preview"]


def test_mma_zero_sample_debut_and_loss_streak_veto_and_edge_score():
    from betscout.dashboard import build_best_bets_summary
    from betscout.sport_models import (
        evaluate_european_sport_gate,
        evaluate_soccer_gate,
        evaluate_tennis_gate,
        evaluate_tennis_secondary_markets,
    )

    # 1. MMA Zero-Sample Debut Veto (Zhou, Jiaqiang vs Usubyan, Mamuka @ 1.46 where Usubyan had n_form_away=0)
    ok_usubyan, _, _ = evaluate_european_sport_gate(
        sport_slug="mma",
        p_mkt=0.66,
        p_elo_fav=0.50,
        form_diff_fav=0.50,
        best_odds=1.46,
        is_tipico=False,
        n_form_home=1,
        n_form_away=0,
        fav_wr=None,
        fav_loss_streak=0,
        side="A",
    )
    assert ok_usubyan is False

    # 2. MMA Losing-Streak Veto (Djabrailov vs Bortoluzzi @ 1.39 with fav_loss_streak=1)
    ok_djab, _, _ = evaluate_european_sport_gate(
        sport_slug="mma",
        p_mkt=0.70,
        p_elo_fav=0.52,
        form_diff_fav=0.50,
        best_odds=1.39,
        is_tipico=False,
        n_form_home=4,
        n_form_away=3,
        fav_wr=0.50,
        fav_loss_streak=1,
        side="H",
    )
    assert ok_djab is False

    # 3. MMA Undefeated Verified Fighter Passes (Kondratavicius vs Petroski @ 1.35, 4-0 form)
    ok_kond, p_kond, _ = evaluate_european_sport_gate(
        sport_slug="mma",
        p_mkt=0.71,
        p_elo_fav=0.55,
        form_diff_fav=0.60,
        best_odds=1.35,
        is_tipico=False,
        n_form_home=4,
        n_form_away=10,
        fav_wr=1.0,
        fav_loss_streak=0,
        side="H",
    )
    assert ok_kond is True and p_kond >= 0.74

    # 4. Tennis QF/SF Confirmed Tour Banker with Equal 80%-vs-80% Streak (Shelton vs Van Assche)
    t_ok, t_prob, _, t_reason = evaluate_tennis_gate(
        win_prob=0.772,
        book_odds=1.25,
        opp_book_odds=3.80,
        game_win_pct_diff=0.073,
        form_6m_diff=0.0,
        pick_rest_h=24.5,
        opp_rest_h=22.2,
        game_elo_diff=78.0,
        all_elo_diff=142.0,
        surf_elo_diff=118.0,
        h2h_n=0,
        decider_diff=0.0,
        tourn_wins_diff=0,
    )
    assert t_ok is True and t_reason == "PASS" and t_prob >= 0.75
    t_sec = evaluate_tennis_secondary_markets(
        player_1="Luca Van Assche",
        player_2="Ben Shelton",
        side="A",
        win_prob=t_prob,
        game_win_pct_diff=0.073,
        form_6m_diff=0.0,
        game_elo_diff=78.0,
    )
    assert any(s["market_type"] == "SET_HANDICAP_PLUS_1_5" for s in t_sec)

    # 5. Football Venue-Specific Shot-on-Target Deficit Veto in sub-top_10pct
    thresholds = {"top_8pct": 0.366, "top_10pct": 0.325, "top_15pct": 0.256, "top_25pct": 0.158}
    assert (
        evaluate_soccer_gate(
            league="esp.1",
            score=0.28,
            thresholds=thresholds,
            p_mkt=0.58,
            ev_pct=3.5,
            factors_tanh_z={
                "sot_d": 0.48,
                "venue_sot_d": -0.55,
                "discipline": 0.20,
                "h2h_adv": 0.25,
                "dom_rebound": 0.25,
                "recent_draws": 0.10,
            },
            side="A",
        )
        == "pass"
    )

    # 6. build_best_bets_summary suppresses sub-top_10pct >1.85 3-way row when DC shield exists and computes edge_score
    bb = build_best_bets_summary(
        {
            "generated_at": "2026-11-07T09:00:00Z",
            "qualifying_picks": [
                {
                    "league": "esp.1",
                    "event_id": "401882811",
                    "kickoff": "2026-11-07T17:30Z",
                    "home": "Osasuna",
                    "away": "Athletic Club",
                    "side": "A",
                    "tier": "top_15pct",
                    "action": "PAPER_BET",
                    "p_model": 0.5041,
                    "p_mkt": 0.46,
                    "best_odds": 2.05,
                    "ev_pct": 3.33,
                    "secondary_opportunities": [
                        {
                            "market_type": "DOUBLE_CHANCE",
                            "pick_name": "Athletic Club or Draw (X2)",
                            "side": "DC_X2",
                            "tier": "dc_shield",
                            "win_prob": 0.8063,
                            "min_fair_odds": 1.24,
                            "odds": 1.28,
                            "ev_pct": 3.21,
                        }
                    ],
                }
            ],
        }
    )
    assert len(bb) == 1
    assert bb[0]["pick_name"] == "Athletic Club or Draw (X2)"
    assert 60 <= bb[0]["edge_score"] <= 99

    # 7. Baseball (MLB & International) Gate, Secondary Markets & Sportradar Extra-Innings Market Parsing
    from betscout.sport_models import evaluate_mlb_or_volleyball_gate, evaluate_mlb_secondary_markets
    from betscout.sportradar_statshub import parse_tipico_prematch_markets

    assert (
        evaluate_mlb_or_volleyball_gate(
            league="mlb",
            p_mod=0.66,
            p_mkt=0.62,
            p_elo=0.60,
            comp_score=0.18,
            sot_f=1.2,
            odds_pick=1.55,
            pick_ga_5=3.6,
            pick_goal_diff=0.8,
        )
        is True
    )
    assert (
        evaluate_mlb_or_volleyball_gate(
            league="mlb",
            p_mod=0.66,
            p_mkt=0.62,
            p_elo=0.60,
            comp_score=0.18,
            sot_f=1.2,
            odds_pick=1.55,
            pick_ga_5=5.2,
            pick_goal_diff=0.8,
        )
        is False
    )
    mlb_sec = evaluate_mlb_secondary_markets(
        home="Los Angeles Dodgers",
        away="Milwaukee Brewers",
        side="H",
        p_mkt=0.66,
        p_elo=0.62,
        hits_diff=1.6,
        run_diff=1.2,
        runs_allowed_5=3.4,
        line_total=8.5,
        exp_total_runs=9.4,
        comb_hits_for=18.2,
    )
    assert any(m["market_type"] == "RUNLINE_P1.5_H" for m in mlb_sec)
    assert any(m["market_type"] == "RUNLINE_M1.5_H" for m in mlb_sec)
    assert any(m["market_type"] == "OVER_8.5_RUNS" for m in mlb_sec)

    parsed_bb = parse_tipico_prematch_markets(
        [
            {
                "_marketId": 1,
                "name": "1x2",
                "outcomes": [
                    {"name": "{$competitor1}", "odds": 2.45},
                    {"name": "draw", "odds": 10.9},
                    {"name": "{$competitor2}", "odds": 1.92},
                ],
            },
            {
                "_marketId": 251,
                "name": "Winner (incl. extra innings)",
                "outcomes": [
                    {"name": "{$competitor1}", "odds": 2.20},
                    {"name": "{$competitor2}", "odds": 1.77},
                ],
            },
            {
                "_marketId": 258,
                "name": "Total (incl. extra innings)",
                "specifiers": {"total": "9.5"},
                "outcomes": [
                    {"name": "over {total}", "odds": 2.00},
                    {"name": "under {total}", "odds": 1.67},
                ],
            },
        ]
    )
    assert parsed_bb["odds_home"] == 2.20 and parsed_bb["odds_away"] == 1.77 and parsed_bb["odds_draw"] is None
    assert parsed_bb["total_line"] == 9.5 and parsed_bb["odds_over"] == 2.00 and parsed_bb["odds_under"] == 1.67


def test_moving_line_dedup_and_nov2026_gate_optimizations(tmp_path: Path) -> None:
    import sqlite3

    from betscout.dashboard import build_best_bets_summary
    from betscout.paper_bet import PAPER_SCHEMA, _upsert_paper_bet
    from betscout.sport_models import evaluate_nba_secondary_markets, evaluate_soccer_gate

    db = tmp_path / "dedup.db"
    conn = sqlite3.connect(db)
    conn.executescript(PAPER_SCHEMA)
    conn.execute("CREATE TABLE IF NOT EXISTS matches (league TEXT, sport TEXT, event_id TEXT, kickoff TEXT, home TEXT, away TEXT, outcome TEXT, home_score REAL, away_score REAL)")
    conn.close()

    # 1. Moving totals lines (243.5 -> 242.5 -> 241.5) on the same match must update the single pending row instead of stacking 3 bets
    for ln, odds_v, ts in (
        (243.5, 1.95, "2026-11-16T18:00:00Z"),
        (242.5, 1.89, "2026-11-16T21:00:00Z"),
        (241.5, 1.88, "2026-11-16T23:00:00Z"),
    ):
        _upsert_paper_bet(
            db,
            {
                "league": "nba",
                "event_id": f"401909995::OVER_{ln}_POINTS",
                "kickoff": "2026-11-17T00:00:00Z",
                "home": "Cleveland Cavaliers",
                "away": "Chicago Bulls",
                "side": f"OVER_POINTS_{ln}",
                "tier": "totals_over",
                "score": 0.645,
                "p_mkt": 0.645,
                "open_odds": odds_v,
                "best_odds": odds_v,
                "primary_odds": odds_v,
                "close_odds": odds_v,
                "synthetic_dc_odds": None,
                "factors_tanh_z": {"p_model": 0.645},
                "price_source": "bookmaker",
            },
            ts,
        )
    c_chk = sqlite3.connect(db)
    rows = c_chk.execute("SELECT event_id, logged_best_odds, latest_close_odds FROM paper_bets WHERE league = 'nba'").fetchall()
    c_chk.close()
    assert len(rows) == 1
    assert rows[0][0] == "401909995::OVER_243.5_POINTS"
    assert rows[0][1] == 1.95 and rows[0][2] == 1.88

    # 2. Nosebleed >=240.0 NBA lines are excluded from sharp-pace OVER_POINTS
    assert (
        evaluate_nba_secondary_markets(
            home="Cleveland Cavaliers",
            away="Chicago Bulls",
            side="H",
            p_mkt=0.66,
            p_elo=0.67,
            fg_pct_diff=2.0,
            rest_for_pick=0.0,
            line_total=243.5,
            odds_over=1.91,
            exp_total_pts=231.0,
        )
        == []
    )

    # 3. Low-EV / sub-top_25pct UEFA chalk is rejected rather than leaking into negative-EV uefa_edge
    thrs = {"top_8pct": 0.355, "top_10pct": 0.3246, "top_15pct": 0.2565, "top_25pct": 0.1579}
    assert (
        evaluate_soccer_gate(
            "uefa.nations",
            0.0979,
            thrs,
            0.6497,
            -2.1,
            {"p_mkt": 0.92, "vig_neg": 0.20, "sot_d": 0.55, "discipline": 0.10, "h2h_adv": 0.0, "dom_rebound": 0.10, "recent_draws": -0.20},
            side="A",
        )
        == "pass"
    )

    # 4. Tennis secondary market (> min_odds) is retained even when primary ML fair odds <= min_odds (e.g. Alcaraz 1.069 ML + Under 21.5 Games @ 1.70)
    bb_ten = build_best_bets_summary(
        {
            "generated_at": "2026-11-18T08:00:00Z",
            "tennis_picks": [
                {
                    "tour": "ATP",
                    "tournament": "Davis Cup Finals",
                    "surface": "hard_indoor",
                    "event_id": "187510",
                    "kickoff": "2026-11-20T05:00:00Z",
                    "player_1": "Carlos Alcaraz",
                    "player_2": "Flavio Cobolli",
                    "pick": "Carlos Alcaraz",
                    "side": "H",
                    "tier": "banker_70pct",
                    "win_prob": 0.9356,
                    "min_fair_odds": 1.069,
                    "target_ev3_odds": 1.101,
                    "best_odds": None,
                    "ev_pct": None,
                    "secondary_opportunities": [
                        {
                            "market_type": "UNDER_21.5_GAMES",
                            "market_label": "Under 21.5 Games",
                            "pick_name": "Under 21.5 Games",
                            "side": "UNDER_GAMES_21.5",
                            "tier": "totals_under",
                            "win_prob": 0.625,
                            "min_fair_odds": 1.60,
                            "odds": 1.70,
                            "ev_pct": 6.25,
                            "rationale": "62.5% WR · Straight-sets dominance",
                        }
                    ],
                }
            ],
        },
        min_odds=1.10,
    )
    assert len(bb_ten) == 1
    assert bb_ten[0]["pick_name"] == "Under 21.5 Games"
    assert bb_ten[0]["odds"] == 1.70

    # 5. Regression test: notify_new_picks_to_discord calling ensure_daily_free_teaser_sent with DISCORD_WEBHOOK_URL_FREE_TEASER set must not self-deadlock on _SETTLEMENT_NOTIFY_LOCK
    import os
    from betscout.telegram_bot import notify_new_picks_to_discord

    old_teaser = os.environ.get("DISCORD_WEBHOOK_URL_FREE_TEASER")
    os.environ["DISCORD_WEBHOOK_URL_FREE_TEASER"] = "https://discord.com/api/webhooks/123/test_teaser"
    try:
        res_not = notify_new_picks_to_discord(db, dry_run=True)
        assert res_not.get("notified_picks_count") == 1
    finally:
        if old_teaser is None:
            os.environ.pop("DISCORD_WEBHOOK_URL_FREE_TEASER", None)
        else:
            os.environ["DISCORD_WEBHOOK_URL_FREE_TEASER"] = old_teaser

    # 6. Anti-concentration guard in build_recommended_2leg_doubles & _upsert_paper_combo + stale >7d combo pruning
    from betscout.paper_bet import _upsert_paper_combo, build_recommended_2leg_doubles, settle_pending_paper_combos

    bankers_in = [
        {"league": "nba", "event_id": "1", "kickoff": "2026-11-21T01:00:00Z", "home": "A1", "away": "B1", "side": "H", "pick": "A1", "p_model": 0.82, "p_mkt": 0.78, "best_odds": 1.25, "composite_score": 0.35},
        {"league": "nhl", "event_id": "2", "kickoff": "2026-11-21T02:00:00Z", "home": "A2", "away": "B2", "side": "H", "pick": "A2", "p_model": 0.80, "p_mkt": 0.76, "best_odds": 1.28, "composite_score": 0.30},
        {"league": "nfl", "event_id": "3", "kickoff": "2026-11-21T18:00:00Z", "home": "A3", "away": "B3", "side": "H", "pick": "A3", "p_model": 0.78, "p_mkt": 0.74, "best_odds": 1.32, "composite_score": 0.32},
    ]
    doubles_out = build_recommended_2leg_doubles([], [], [{"sport": "basketball", **b} for b in bankers_in], max_doubles=8)
    from collections import Counter

    m_counts = Counter()
    for d_c in doubles_out:
        m_counts[d_c["leg_1"]["match"]] += 1
        m_counts[d_c["leg_2"]["match"]] += 1
        _upsert_paper_combo(db, d_c, "2026-11-20T10:00:00Z")
    assert all(cnt <= 2 for cnt in m_counts.values())

    # Attempting to insert a 3rd PENDING combo containing 'A1 vs B1' must be blocked by _upsert_paper_combo
    _upsert_paper_combo(
        db,
        {
            "combo_type": "DOUBLE_CHANCE_SHIELD",
            "combo_label": "Double Chance & +1.5 Handicap",
            "leg_1": {"league": "nba", "event_id": "1", "kickoff": "2026-11-21T01:00:00Z", "match": "A1 vs B1", "pick": "A1 (H)", "prob": 0.82, "odds": 1.25},
            "leg_2": {"league": "nba", "event_id": "4", "kickoff": "2026-11-21T03:00:00Z", "match": "A4 vs B4", "pick": "A4 (H)", "prob": 0.79, "odds": 1.30},
            "combined_prob": 0.6478,
            "combined_odds": 1.63,
            "min_fair_odds": 1.54,
            "ev_pct": 5.59,
        },
        "2026-11-20T10:05:00Z",
    )
    c_cb = sqlite3.connect(db)
    a1_combos = c_cb.execute("SELECT COUNT(*) FROM paper_combos WHERE status='PENDING' AND (leg1_json LIKE '%A1 vs B1%' OR leg2_json LIKE '%A1 vs B1%')").fetchone()[0]
    assert a1_combos <= 2
    # Stale >7d PENDING combo with ungradeable legs is pruned on settle_pending_paper_combos
    c_cb.execute(
        "INSERT INTO paper_combos (combo_id, combo_type, combo_label, kickoff, leg1_json, leg2_json, combined_prob, combined_odds, min_fair_odds, ev_pct, status, logged_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("STALE::1", "CROSS_SPORT_BANKER", "Stale", "2026-11-01T10:00:00Z", '{"match":"X1 vs Y1","pick":"X1"}', '{"match":"X2 vs Y2","pick":"X2"}', 0.6, 1.5, 1.66, 0.0, "PENDING", "2026-11-01T09:00:00Z", "2026-11-01T09:00:00Z"),
    )
    c_cb.commit()
    c_cb.close()
    settle_pending_paper_combos(db)
    c_cb2 = sqlite3.connect(db)
    assert c_cb2.execute("SELECT COUNT(*) FROM paper_combos WHERE combo_id='STALE::1'").fetchone()[0] == 0
    c_cb2.close()

    # 7. NHL UNDER_GOALS blocks track-meet teams (>=6.10 tot goals & >=31.0 SOG/gm, e.g. Carolina vs Edmonton 7-4)
    from betscout.sport_models import evaluate_nhl_totals_market

    nhl_tm = evaluate_nhl_totals_market(
        "Carolina Hurricanes",
        "Edmonton Oilers",
        6.5,
        1.90,
        5.50,
        54.2,
        odds_under=1.87,
        combined_shots_against=46.2,
        max_team_tot_goals=6.33,
        max_team_sog_for=32.7,
    )
    assert not any(m["side"].startswith("UNDER_GOALS_") for m in nhl_tm)

    # 8. _upsert_paper_bet caps non-fade secondary bets at <= 1 PENDING row per (league, base_event_id)
    for mkt_s, side_s in (("OVER_3.5_TDS", "OVER_TDS_3.5"), ("OVER_2.5_FGS", "OVER_FGS_2.5")):
        _upsert_paper_bet(
            db,
            {
                "league": "nfl",
                "event_id": f"401873072::{mkt_s}",
                "kickoff": "2026-11-22T18:00:00Z",
                "home": "Detroit Lions",
                "away": "Tampa Bay Buccaneers",
                "side": side_s,
                "tier": "totals_over",
                "score": 0.85,
                "p_mkt": 0.85,
                "open_odds": 1.30,
                "best_odds": 1.30,
                "primary_odds": 1.30,
                "close_odds": 1.30,
                "synthetic_dc_odds": None,
                "factors_tanh_z": {"p_model": 0.85},
                "price_source": "bookmaker",
            },
            "2026-11-22T09:00:00Z",
        )
    c_sec = sqlite3.connect(db)
    nfl_secs = c_sec.execute("SELECT event_id FROM paper_bets WHERE league='nfl' AND event_id LIKE '401873072::%' AND status='PENDING'").fetchall()
    c_sec.close()
    assert len(nfl_secs) == 1

    # 9. Soccer FADE_DC blocks fading hot favorites (fav_win_rate_5 >= 0.60 or fav_goal_diff >= 0.50, e.g. AC Milan 5-1 Frosinone)
    from betscout.sport_models import evaluate_nfl_secondary_markets, evaluate_paper_tiger_fade

    assert (
        evaluate_paper_tiger_fade(
            "soccer",
            "AC Milan",
            "Frosinone",
            "H",
            1.65,
            4.80,
            draw_odds=3.90,
            eff_diff_fav=-2.3,
            fav_win_rate_5=0.67,
            fav_goal_diff=0.67,
            league="ita.1",
        )
        is None
    )
    assert (
        evaluate_paper_tiger_fade(
            "soccer",
            "Lens",
            "Toulouse",
            "H",
            1.80,
            4.20,
            draw_odds=3.60,
            eff_diff_fav=-1.8,
            fav_win_rate_5=0.40,
            fav_goal_diff=-0.20,
            league="fra.1",
        )
        is not None
    )

    # 10. NFL OVER_2.5_FGS does not fire in high-TD shootouts (comb_ypp_for >= 10.6 or line_total > 45.5)
    nfl_shootout = evaluate_nfl_secondary_markets(
        "Detroit Lions",
        "Tampa Bay Buccaneers",
        "H",
        0.72,
        0.74,
        1.5,
        85.0,
        line_total=48.5,
        comb_yards_for=710.0,
        comb_ypp_for=11.2,
    )
    assert not any(m["market_type"] == "OVER_2.5_FGS" for m in nfl_shootout)

    # 11. UEFA Away T-60m <= -4.0% RLM drift cascades to delete both ML and paired DC_X2 secondary bet (e.g. Lille vs Bayern / Iberia vs Getafe)
    from datetime import datetime, timedelta, timezone
    from unittest.mock import patch
    from betscout.paper_bet import refresh_t60_starting_xi_gates

    ko_t45 = (datetime.now(timezone.utc) + timedelta(minutes=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for eid_u, side_u, tier_u, o_u in (
        ("401915377", "A", "top_8pct", 1.57),
        ("401915377::DC_X2", "DC_X2", "dc_shield", 1.16),
    ):
        _upsert_paper_bet(
            db,
            {
                "league": "uefa.champions",
                "event_id": eid_u,
                "kickoff": ko_t45,
                "home": "Lille",
                "away": "Bayern Munich",
                "side": side_u,
                "tier": tier_u,
                "score": 0.40,
                "p_mkt": 0.60,
                "open_odds": o_u,
                "best_odds": o_u,
                "primary_odds": o_u,
                "close_odds": o_u,
                "synthetic_dc_odds": 1.16,
                "factors_tanh_z": {"sot_d": 0.8},
            },
            "2026-11-25T18:00:00Z",
        )
    mock_sum = {
        "rosters": [],
        "odds": [
            {
                "provider": {"name": "DraftKings"},
                "bettingOdds": {
                    "teamOdds": {
                        "preMatchFullTimeResultHome": {"value": "4/1"},
                        "preMatchFullTimeResultDraw": {"value": "16/5"},
                        "preMatchFullTimeResultAway": {"value": "13/20"},
                    }
                },
            }
        ],
    }
    with patch("betscout.paper_bet._fetch_live_json", return_value=mock_sum):
        vetoed_u = refresh_t60_starting_xi_gates(db)
    assert any(v["event_id"] == "401915377" and v["status"] == "VETOED_ADVERSE_RLM_DRIFT" for v in vetoed_u)
    c_u = sqlite3.connect(db)
    rem_u = c_u.execute("SELECT event_id FROM paper_bets WHERE league='uefa.champions' AND event_id LIKE '401915377%'").fetchall()
    c_u.close()
    assert rem_u == []

    # 12. NHL fade_trap restricts fades to overestimated HOME favorites (f_side == "H") and rejects Road favorites (e.g. Ducks 3-5 Kings)
    assert (
        evaluate_paper_tiger_fade(
            "nhl",
            "Anaheim Ducks",
            "Los Angeles Kings",
            "A",
            1.65,
            2.30,
            vol_diff_fav=-4.5,
            fav_goal_diff=-0.10,
            fav_win_rate_5=0.60,
            dog_win_rate_3=0.33,
            dog_last_margin=7.0,
            league="nhl",
        )
        is None
    )
    assert (
        evaluate_paper_tiger_fade(
            "nhl",
            "Boston Bruins",
            "Toronto Maple Leafs",
            "H",
            1.68,
            2.25,
            vol_diff_fav=-4.2,
            fav_goal_diff=-0.20,
            fav_win_rate_5=0.40,
            dog_win_rate_3=0.67,
            dog_last_margin=2.0,
            league="nhl",
        )
        is not None
    )

    # 13. _grade_single_combo_leg accurately grades PUCKLINE_P1.5 (loss on 3-5) and SPREAD_P7.5 (win on 102-99)
    from betscout.paper_bet import _grade_single_combo_leg

    c_gr = sqlite3.connect(db)
    c_gr.execute(
        "INSERT OR REPLACE INTO matches (league, sport, event_id, kickoff, home, away, outcome, home_score, away_score) VALUES ('nhl','hockey','401892804','2026-11-27T21:00Z','Anaheim Ducks','Los Angeles Kings','A',3,5)"
    )
    c_gr.execute(
        "INSERT OR REPLACE INTO matches (league, sport, event_id, kickoff, home, away, outcome, home_score, away_score) VALUES ('nba','basketball','401909943','2026-11-08T02:00Z','Phoenix Suns','Houston Rockets','H',102,99)"
    )
    c_gr.commit()
    h_puck, _ = _grade_single_combo_leg(
        c_gr,
        {
            "league": "nhl",
            "event_id": "401892804::FADE_PUCKLINE_P1.5_H",
            "kickoff": "2026-11-27T21:00Z",
            "match": "Anaheim Ducks vs Los Angeles Kings",
            "side": "PUCKLINE_P1.5_H",
            "market": "Moneyline",
            "pick": "Anaheim Ducks 1X / +1.5 (Fade Los Angeles Kings) (PUCKLINE_P1.5_H)",
        },
    )
    h_spr, _ = _grade_single_combo_leg(
        c_gr,
        {
            "league": "nba",
            "event_id": "401909943::SPREAD_P7.5_A",
            "kickoff": "2026-11-08T02:00Z",
            "match": "Phoenix Suns vs Houston Rockets",
            "side": "SPREAD_P7.5_A",
            "market": "Spread Shield",
            "pick": "Houston Rockets +7.5 Spread Shield",
        },
    )
    c_gr.close()
    assert h_puck == 0
    assert h_spr == 1

    # 14. build_recommended_2leg_doubles skips fade_trap / suppress_primary_ml soccer picks (never back trap favorite in combos)
    from betscout.paper_bet import build_recommended_2leg_doubles

    trap_soccer = {
        "action": "PAPER_BET",
        "league": "fra.1",
        "event_id": "401876377",
        "kickoff": "2026-12-06T14:00Z",
        "home": "Troyes",
        "away": "Lyon",
        "side": "A",
        "tier": "fade_trap",
        "suppress_primary_ml": True,
        "best_odds": 1.65,
        "p_model": 0.62,
        "p_mkt": 0.60,
        "synthetic_dc_odds": 1.25,
        "exact_score_prediction": {"lambda_home": 1.1, "mu_away": 1.8},
    }
    valid_soccer = {
        "action": "PAPER_BET",
        "league": "ger.1",
        "event_id": "401884799",
        "kickoff": "2026-12-06T16:30Z",
        "home": "Bayern Munich",
        "away": "Mainz",
        "side": "H",
        "tier": "top_8pct",
        "best_odds": 1.35,
        "p_model": 0.76,
        "p_mkt": 0.72,
        "synthetic_dc_odds": 1.18,
    }
    doubles_fade_check = build_recommended_2leg_doubles([trap_soccer, valid_soccer], [], [])
    for dbl in doubles_fade_check:
        assert dbl["leg1"]["event_id"] != "401876377" and dbl["leg2"]["event_id"] != "401876377"

    # 15. Soccer BTTS_YES blocks heavy-favorite mismatches (p_mkt > 0.68, e.g. Bayern 1-0 Paderborn @ 1.20)
    from betscout.sport_models import evaluate_soccer_secondary_markets

    sec_heavy = evaluate_soccer_secondary_markets(
        home="Bayern Munich",
        away="SC Paderborn 07",
        side="H",
        score=0.45,
        thresholds={"top_10pct": 0.32, "top_15pct": 0.25, "top_25pct": 0.15},
        p_model=0.82,
        p_mkt=0.80,
        best_h=1.20,
        best_d=8.00,
        best_a=10.00,
        factors_tanh_z={"sot_d": 0.80},
        exact_score_pred={"lambda_home": 2.90, "mu_away": 1.05},
        recent_draws_raw=0.05,
        comb_sot_for_avg=11.0,
    )
    assert all(m["market_type"] != "BTTS_YES" for m in sec_heavy)
    sec_comp = evaluate_soccer_secondary_markets(
        home="RB Leipzig",
        away="Eintracht Frankfurt",
        side="H",
        score=0.35,
        thresholds={"top_10pct": 0.32, "top_15pct": 0.25, "top_25pct": 0.15},
        p_model=0.64,
        p_mkt=0.60,
        best_h=1.62,
        best_d=4.10,
        best_a=4.80,
        factors_tanh_z={"sot_d": 0.50},
        exact_score_pred={"lambda_home": 1.85, "mu_away": 1.25},
        recent_draws_raw=0.10,
        comb_sot_for_avg=10.5,
    )
    assert any(m["market_type"] == "BTTS_YES" for m in sec_comp)

    # 16. NFL fade_trap blocks hot-margin favorites (fav_goal_diff > 4.0, e.g. Bears 27-9 Jaguars @ +7.6)
    assert (
        evaluate_paper_tiger_fade(
            "nfl",
            "Chicago Bears",
            "Jacksonville Jaguars",
            "H",
            1.56,
            2.51,
            eff_diff_fav=-0.40,
            vol_diff_fav=-25.0,
            fav_goal_diff=7.6,
            dog_last_margin=3.0,
            league="nfl",
        )
        is None
    )
    assert (
        evaluate_paper_tiger_fade(
            "nfl",
            "Chicago Bears",
            "Jacksonville Jaguars",
            "H",
            1.56,
            2.51,
            eff_diff_fav=-0.40,
            vol_diff_fav=-25.0,
            fav_goal_diff=2.0,
            dog_last_margin=3.0,
            league="nfl",
        )
        is not None
    )

    # 17. Dec 7 Secondary Market Edges: Soccer (CARDS_UNDER_4_5, CORNERS_UNDER_10_5, TEAM_OVER_1_5, 2H_OVER_0_5),
    #     Tennis (GAMES_HCAP_M4.5, DOG_GAMES_P4.5), and NHL (Shooting % regression UNDER)
    from betscout.sport_models import evaluate_tennis_secondary_markets

    sec_edges_soc = evaluate_soccer_secondary_markets(
        home="PSV Eindhoven",
        away="FC Utrecht",
        side="H",
        score=0.40,
        thresholds={"top_10pct": 0.32, "top_15pct": 0.25, "top_25pct": 0.15},
        p_model=0.72,
        p_mkt=0.68,
        best_h=1.42,
        best_d=4.60,
        best_a=7.00,
        factors_tanh_z={"sot_d": 0.65},
        exact_score_pred={"lambda_home": 2.25, "mu_away": 0.85},
        line_total=3.0,
        comb_corners_avg=8.2,
        comb_cards_avg=3.1,
        comb_fouls_avg=19.8,
        n_hist_home=8,
        n_hist_away=8,
        fav_2g_rate=0.75,
        dog_2ga_rate=0.50,
        fav_sot_for_avg=6.2,
        comb_2h_goals_avg=1.95,
    )
    soc_edge_types = {m["market_type"] for m in sec_edges_soc}
    assert "CARDS_UNDER_4_5" in soc_edge_types
    assert "CORNERS_UNDER_10_5" in soc_edge_types
    assert "TEAM_OVER_1_5_H" in soc_edge_types
    assert "2H_OVER_0_5" in soc_edge_types

    # Tennis -4.5 Games blowout crusher + ATP resilient underdog +4.5 games shield
    t_blowout = evaluate_tennis_secondary_markets(
        player_1="Carlos Alcaraz",
        player_2="Qualifier",
        side="H",
        win_prob=0.84,
        game_win_pct_diff=0.11,
        form_6m_diff=0.33,
        game_elo_diff=140.0,
        set_score_pred={"best_of": 3, "straight_sets_prob": 0.68},
        fav_20_rate=0.75,
        tour="atp",
    )
    assert any(m["market_type"] == "GAMES_HCAP_M4.5_H" for m in t_blowout)

    t_dog_shield = evaluate_tennis_secondary_markets(
        player_1="Seeded Player",
        player_2="Resilient Server",
        side="H",
        win_prob=0.67,
        game_win_pct_diff=0.01,
        form_6m_diff=0.0,
        game_elo_diff=55.0,
        set_score_pred={"best_of": 3},
        tour="atp",
    )
    assert any(m["market_type"] == "DOG_GAMES_P4.5_A" for m in t_dog_shield)

    # NHL Shooting % regression UNDER path
    nhl_sh_reg = evaluate_nhl_totals_market(
        home="Toronto Maple Leafs",
        away="Boston Bruins",
        line_total=6.5,
        odds_over=1.90,
        odds_under=1.90,
        exp_total_goals=6.2,
        combined_shots=56.0,
        avg_shooting_pct=0.138,
    )
    assert any(m["side"] == "UNDER_GOALS_6.5" and "Sh% Reg" in m["rationale"] for m in nhl_sh_reg)

    # Verify settlement for TEAM_OVER_1_5_H, 2H_OVER_0_5, GAMES_HCAP_M4.5_H, DOG_GAMES_P4.5_A
    c_s7 = sqlite3.connect(db)
    c_s7.execute(
        "INSERT OR REPLACE INTO matches (league, sport, event_id, kickoff, home, away, outcome, home_score, away_score) VALUES ('ned.1','soccer','777001','2026-12-06T14:00Z','PSV','Utrecht','H',2,1)"
    )
    c_s7.execute(
        "INSERT OR REPLACE INTO matches (league, sport, event_id, kickoff, home, away, outcome, home_score, away_score) VALUES ('atp','tennis','777002','2026-12-06T14:00Z','Alcaraz','Qual','H',2,0)"
    )
    c_s7.execute(
        "INSERT OR REPLACE INTO paper_bets (league, event_id, kickoff, home, away, side, tier, composite_score, p_mkt, open_odds, logged_best_odds, logged_primary_odds, latest_close_odds, clv_pct, factor_breakdown_json, logged_at, updated_at, status) "
        "VALUES ('ned.1','777001::TEAM_OVER_1_5_H','2026-12-06T14:00Z','PSV','Utrecht','TEAM_OVER_1_5_H','totals_over',0.74,0.68,1.50,1.50,1.50,1.50,0.0,'{}','2026-12-06T10:00Z','2026-12-06T10:00Z','PENDING')"
    )
    c_s7.commit()
    c_s7.close()
    assert settle_pending_paper_bets(db) >= 1
    c_chk = sqlite3.connect(db)
    st_t15, pnl_t15 = c_chk.execute(
        "SELECT status, pnl_best FROM paper_bets WHERE event_id = '777001::TEAM_OVER_1_5_H'"
    ).fetchone()
    c_chk.close()
    assert st_t15 == "SETTLED" and pnl_t15 == 0.5

    # 18. Dec 8 audit: NBA fade_trap is disabled (rolling FG% deficit is mean-reverting, -12.2% OOS ROI across n=94)
    assert (
        evaluate_paper_tiger_fade(
            "nba",
            "Indiana Pacers",
            "Miami Heat",
            "H",
            1.62,
            2.36,
            eff_diff_fav=-2.5,
            fav_gap_pp=-12.0,
            dog_goal_diff=2.0,
            dog_win_rate_3=0.67,
            dog_last_margin=5.0,
            league="nba",
        )
        is None
    )

    # 19. Dec 14 audit: _upsert_paper_bet refuses inserting a brand-new row at/after kickoff (blocks -25.3% ROI post-kickoff leak)
    _upsert_paper_bet(
        db,
        {
            "league": "ger.1",
            "event_id": "401884707",
            "kickoff": "2026-12-13T16:30:00Z",
            "home": "TSG Hoffenheim",
            "away": "Bayern Munich",
            "side": "A",
            "tier": "top_8pct",
            "score": 0.55,
            "p_mkt": 0.645,
            "open_odds": 1.47,
            "best_odds": 1.47,
            "primary_odds": 1.47,
            "close_odds": 1.91,
            "factors_tanh_z": {},
        },
        "2026-12-13T16:35:05Z",
    )
    c_pk = sqlite3.connect(db)
    assert c_pk.execute("SELECT COUNT(*) FROM paper_bets WHERE event_id = '401884707'").fetchone()[0] == 0
    c_pk.close()

    # 20. Dec 14 audit: STRAIGHT_SETS_SCORE_CLUSTER combo archetype is retired (-52.4% live ROI)
    tennis_ss_pick = {
        "tour": "WTA",
        "event_id": "187601",
        "kickoff": "2026-12-14T12:10:00Z",
        "player_1": "Jenny Lim",
        "player_2": "Lucrezia Stefanini",
        "pick": "Lucrezia Stefanini",
        "side": "A",
        "win_prob": 0.82,
        "best_odds": 1.27,
        "set_score_prediction": {"straight_sets_prob": 0.65, "straight_sets_fair_odds": 1.54, "straight_sets_score": "0:2"},
    }
    doubles_no_ss = build_recommended_2leg_doubles([valid_soccer], [tennis_ss_pick], [])
    assert all(d["combo_type"] != "STRAIGHT_SETS_SCORE_CLUSTER" for d in doubles_no_ss)

    # 21. Dec 19 audit: NHL Shooting % regression UNDER is blocked when either team is on a B2B (backup goalie: -16.7% ROI)
    nhl_sh_b2b = evaluate_nhl_totals_market(
        home="Pittsburgh Penguins",
        away="Seattle Kraken",
        line_total=6.5,
        odds_over=1.83,
        odds_under=2.00,
        exp_total_goals=6.3,
        combined_shots=55.0,
        avg_shooting_pct=0.138,
        any_b2b=True,
    )
    assert all(m["side"] != "UNDER_GOALS_6.5" for m in nhl_sh_b2b)

    # 22. Dec 21 audit: NBA contrarian steam-fade OVER_POINTS branch retired (-14.0% post-Oct ROI), Rule 1 kept (+22.9%)
    nba_steam_fade = evaluate_nba_secondary_markets(
        home="Miami Heat",
        away="Chicago Bulls",
        side="H",
        p_mkt=0.70,
        p_elo=0.68,
        fg_pct_diff=1.5,
        rest_for_pick=0.0,
        line_total=224.5,
        open_line=227.5,
        odds_over=1.91,
        exp_total_pts=228.0,
    )
    assert nba_steam_fade == []










