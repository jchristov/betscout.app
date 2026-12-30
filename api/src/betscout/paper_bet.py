"""Automated pre-kickoff paper-betting logger, prospective CLV tracker, live settlement,
and JSON signal exporter for the 7-Factor Orthogonal Soccer Composite."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
import unicodedata

import math
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from . import ledger, quotes
from .elo import Elo
from .enrich import _extract_soccer_details, _extract_two_way_details, infer_surface
from .espn import BASE, LEAGUE_LABELS, OTHER_LEAGUES, SOCCER_LEAGUES, TENNIS_LEAGUES, League
from .exact_score import predict_soccer_exact_scores, predict_tennis_set_scores
from .ingest import _competitor, _outcome, _score, _soccer_odds, _team_name, _two_way_team_odds
from .quant_edges import BIG5_LEAGUES, CONFIRM_FROM, build_soccer_feature_rows

EXPANDED_SOCCER_LEAGUES = (
    "eng.1", "esp.1", "ger.1", "ita.1", "fra.1",
    "ned.1", "por.1", "eng.2", "aut.1",
    "uefa.champions", "uefa.europa", "uefa.europa.conf",
    "uefa.super_cup", "uefa.wchampions", "uefa.euro", "uefa.nations", "fifa.world",
)

NEUTRAL_CLUB_TEAM_REC = {"s_gd": 0.0, "sot_d": 0.0, "poss": 0.0, "fouls": 11.0, "draw": 0.25}


def _pad_team_hist(dq: deque | None, min_len: int = 3) -> list[dict[str, float]]:
    """Shrink sparse UEFA club histories (<3 matches) toward neutral baseline so every UEFA fixture can be evaluated."""
    items = list(dq) if dq else []
    while len(items) < min_len:
        items.append(dict(NEUTRAL_CLUB_TEAM_REC))
    return items

PAPER_SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_bets (
    league TEXT NOT NULL,
    event_id TEXT NOT NULL,
    kickoff TEXT NOT NULL,
    home TEXT NOT NULL,
    away TEXT NOT NULL,
    side TEXT NOT NULL,
    tier TEXT NOT NULL,
    composite_score REAL NOT NULL,
    p_mkt REAL NOT NULL,
    open_odds REAL,
    logged_best_odds REAL NOT NULL,
    logged_primary_odds REAL NOT NULL,
    latest_close_odds REAL NOT NULL,
    clv_pct REAL NOT NULL,
    synthetic_dc_odds REAL,
    factor_breakdown_json TEXT NOT NULL,
    news_signal_json TEXT,
    logged_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',
    settled_outcome TEXT,
    settled_score TEXT,
    exact_score_pred TEXT,
    exact_score_hit INTEGER,
    notified_at TEXT,
    pick_notified_at TEXT,
    reminder_notified_at TEXT,
    time_valid INTEGER DEFAULT 1,
    is_live INTEGER DEFAULT 0,
    live_score TEXT,
    live_pnl REAL,
    live_momentum_json TEXT,
    comp_logo TEXT,
    home_logo TEXT,
    away_logo TEXT,
    pnl_best REAL,
    pnl_primary REAL,
    PRIMARY KEY (league, event_id)
);

CREATE TABLE IF NOT EXISTS paper_combos (
    combo_id TEXT PRIMARY KEY,
    combo_type TEXT NOT NULL,
    combo_label TEXT NOT NULL,
    kickoff TEXT NOT NULL,
    leg1_json TEXT NOT NULL,
    leg2_json TEXT NOT NULL,
    combined_prob REAL NOT NULL,
    combined_odds REAL NOT NULL,
    min_fair_odds REAL NOT NULL,
    ev_pct REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',
    leg1_hit INTEGER,
    leg2_hit INTEGER,
    leg1_score TEXT,
    leg2_score TEXT,
    pnl REAL,
    notified_at TEXT,
    logged_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

FACTOR_NAMES = (
    "p_mkt",
    "vig_neg",
    "sot_d",
    "discipline",
    "h2h_adv",
    "dom_rebound",
    "recent_draws",
)


_LIVE_JSON_MEM_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _fetch_live_json(url: str, timeout: int = 20, ttl_sec: float = 120.0) -> dict[str, Any]:
    now = time.monotonic()
    hit = _LIVE_JSON_MEM_CACHE.get(url)
    if hit is not None and (now - hit[0]) < ttl_sec:
        return hit[1]
    proc = subprocess.run(
        ["curl", "-s", "--compressed", "-f", "-m", str(timeout), url],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return {}
    try:
        data = json.loads(proc.stdout)
        if isinstance(data, dict):
            _LIVE_JSON_MEM_CACHE[url] = (now, data)
            return data
        return {}
    except Exception:
        return {}


def _open_db(db_path: Path, timeout: float = 30.0) -> sqlite3.Connection:
    """Open SQLite connection with WAL mode and a 30s busy_timeout so concurrent WebApp SSE / Poller / CLI
    threads never hit `sqlite3.OperationalError: database is locked`."""
    conn = sqlite3.connect(db_path, timeout=timeout)
    try:
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA journal_mode = WAL")
    except Exception:
        pass
    return conn


DEF_POSITIONS = {"CD", "CD-L", "CD-R", "CB", "LB", "RB", "D", "SW", "LWB", "RWB"}


def _build_team_player_attack_history(
    db_path: Path,
    cache_dir: Path,
    leagues: tuple[str, ...] = BIG5_LEAGUES,
    full_history: bool = False,
) -> dict[tuple[str, str], deque]:
    """Track each team's last 6 matches of player attacking contributions (G + 0.7A + 0.2SoT),
    starting Goalkeepers (G/GK), and starting Defenders (CD/LB/RB/CB/D).

    When `full_history=False` (default for live upcoming scans), only inspects the last 10
    completed matches per team (`rn <= 10`) instead of all 11,500+ historical summaries on disk,
    cutting runtime from ~34s to <0.5s with identical 6-match rolling state!
    """
    conn = _open_db(db_path)
    placeholders = ",".join("?" * len(leagues))
    if full_history:
        rows = conn.execute(
            f"""
            SELECT league, event_id, home, away
            FROM matches
            WHERE sport = 'soccer' AND outcome IS NOT NULL AND league IN ({placeholders})
            ORDER BY kickoff, event_id
            """,
            leagues,
        ).fetchall()
    else:
        rows = conn.execute(
            f"""
            WITH team_matches AS (
                SELECT league, event_id, kickoff, home, away, home AS team, 'home' AS tside
                FROM matches
                WHERE sport = 'soccer' AND outcome IS NOT NULL AND league IN ({placeholders})
                UNION ALL
                SELECT league, event_id, kickoff, home, away, away AS team, 'away' AS tside
                FROM matches
                WHERE sport = 'soccer' AND outcome IS NOT NULL AND league IN ({placeholders})
            ),
            ranked AS (
                SELECT league, event_id, kickoff, home, away, tside,
                       ROW_NUMBER() OVER (PARTITION BY league, team ORDER BY kickoff DESC, event_id DESC) AS rn_lg,
                       ROW_NUMBER() OVER (PARTITION BY team ORDER BY kickoff DESC, event_id DESC) AS rn_all
                FROM team_matches
            )
            SELECT league, event_id, kickoff, home, away,
                   MAX(CASE WHEN tside = 'home' AND rn_lg <= 24 THEN 1 ELSE 0 END) AS inc_lg_h,
                   MAX(CASE WHEN tside = 'home' AND rn_all <= 24 THEN 1 ELSE 0 END) AS inc_all_h,
                   MAX(CASE WHEN tside = 'away' AND rn_lg <= 24 THEN 1 ELSE 0 END) AS inc_lg_a,
                   MAX(CASE WHEN tside = 'away' AND rn_all <= 24 THEN 1 ELSE 0 END) AS inc_all_a
            FROM ranked
            WHERE rn_lg <= 24 OR rn_all <= 24
            GROUP BY league, event_id, kickoff, home, away
            ORDER BY kickoff, event_id
            """,
            leagues + leagues,
        ).fetchall()
    conn.close()

    xi_hist: dict[tuple[str, str], deque] = defaultdict(lambda: deque(maxlen=6))
    for row in rows:
        if full_history:
            lg, eid, home, away = row
            inc_lg_h = inc_all_h = inc_lg_a = inc_all_a = 1
        else:
            lg, eid, _, home, away, inc_lg_h, inc_all_h, inc_lg_a, inc_all_a = row
        fn = cache_dir / f"sum_{lg}_{eid}.json"
        if not fn.exists():
            continue
        try:
            d = json.load(fn.open())
        except Exception:
            continue
        for ro in d.get("rosters") or []:
            side = ro.get("homeAway")
            if side not in ("home", "away"):
                continue
            tname = home if side == "home" else away
            contrib: dict[str, float] = {}
            gk_set: set[str] = set()
            df_set: set[str] = set()
            for p in ro.get("roster") or []:
                pid = str((p.get("athlete") or {}).get("id") or "")
                if not pid:
                    continue
                pos = ((p.get("position") or {}).get("abbreviation")) or ""
                if p.get("starter"):
                    if pos in ("G", "GK"):
                        gk_set.add(pid)
                    elif pos in DEF_POSITIONS:
                        df_set.add(pid)
                st = {
                    s.get("name"): float(s.get("displayValue") or 0)
                    for s in (p.get("stats") or [])
                    if s.get("name") in ("totalGoals", "goalAssists", "shotsOnTarget")
                }
                val = st.get("totalGoals", 0.0) + 0.7 * st.get("goalAssists", 0.0) + 0.2 * st.get("shotsOnTarget", 0.0)
                if val > 0:
                    contrib[pid] = val
            rec_obj = {"_contrib": contrib, "_gk": gk_set, "_df": df_set}
            if side == "home":
                if inc_lg_h:
                    xi_hist[(lg, tname)].append(rec_obj)
                if inc_all_h:
                    xi_hist[(None, tname)].append(rec_obj)
            else:
                if inc_lg_a:
                    xi_hist[(lg, tname)].append(rec_obj)
                if inc_all_a:
                    xi_hist[(None, tname)].append(rec_obj)
    return xi_hist


def evaluate_starting_xi_gate(
    summary: dict[str, Any],
    league: str,
    team_name: str,
    side: str,
    xi_hist: dict[tuple[str, str], deque],
) -> dict[str, Any]:
    """Check T-60m Starting XI availability (Attacking Share + Primary Goalkeeper + Defensive Spine)."""
    rosters = summary.get("rosters") or []
    target_side = "home" if side == "H" else "away"
    starters: set[str] = set()
    for ro in rosters:
        if ro.get("homeAway") == target_side:
            for p in ro.get("roster") or []:
                pid = str((p.get("athlete") or {}).get("id") or "")
                if pid and p.get("starter"):
                    starters.add(pid)
    if len(starters) < 11:
        return {
            "status": "AWAITING_T60M_LINEUPS",
            "starters_announced": len(starters),
            "attack_share": None,
            "star_scorer_starting": None,
            "gk_starting": None,
            "def_spine_share": None,
            "vetoed": False,
        }

    rec_lg = xi_hist.get((league, team_name))
    rec = rec_lg if (rec_lg and len(rec_lg) >= 3) else (xi_hist.get((None, team_name)) or rec_lg)
    if not rec:
        return {
            "status": "CONFIRMED_XI",
            "starters_announced": len(starters),
            "attack_share": 0.75,
            "star_scorer_starting": True,
            "gk_starting": True,
            "def_spine_share": 0.75,
            "vetoed": False,
        }
    att_totals: dict[str, float] = defaultdict(float)
    gk_starts: dict[str, int] = defaultdict(int)
    def_starts: dict[str, int] = defaultdict(int)
    for m_entry in rec:
        if "_contrib" in m_entry:
            for pid, val in m_entry["_contrib"].items():
                att_totals[pid] += val
            for pid in m_entry.get("_gk", set()):
                gk_starts[pid] += 1
            for pid in m_entry.get("_df", set()):
                def_starts[pid] += 1
        else:
            # Backward-compatible plain {pid: val} dict support
            for pid, val in m_entry.items():
                att_totals[pid] += float(val)

    tot_att = sum(att_totals.values())
    att_share = (sum(att_totals[p] for p in starters) / tot_att) if (len(rec) >= 3 and tot_att > 2.5) else 0.75
    top_pid = max(att_totals, key=att_totals.get) if att_totals else None
    star_in = bool(not top_pid or att_totals[top_pid] < 1.5 or top_pid in starters)

    top_gk = max(gk_starts, key=gk_starts.get) if gk_starts else None
    gk_in = bool(not top_gk or gk_starts[top_gk] < 3 or top_gk in starters)
    tot_def = sum(def_starts.values())
    def_share = (sum(def_starts[p] for p in starters) / tot_def) if (len(rec) >= 3 and tot_def > 0) else 0.75

    veto_att = att_share < 0.50
    veto_def = (not gk_in) and (def_share < 0.50)
    vetoed = veto_att or veto_def
    if veto_att:
        status = "VETOED_DEPLETED_XI"
    elif veto_def:
        status = "VETOED_DEPLETED_DEFENSE"
    elif not gk_in or def_share < 0.50:
        status = "CONFIRMED_XI_DEF_ROTATED"
    else:
        status = "CONFIRMED_XI"

    return {
        "status": status,
        "starters_announced": len(starters),
        "attack_share": round(float(att_share), 3),
        "star_scorer_starting": star_in,
        "gk_starting": gk_in,
        "def_spine_share": round(float(def_share), 3),
        "vetoed": vetoed,
    }


def scan_upcoming_tennis(
    db_path: Path,
    days_ahead: int = 3,
    start_date: datetime | None = None,
    min_prob: float = 0.65,
) -> list[dict[str, Any]]:
    """Train the 7-Feature Surface + Game-Dominance Tennis model on all completed matches and score upcoming ATP/WTA fixtures."""
    conn = _open_db(db_path)
    conn.row_factory = sqlite3.Row
    rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT m.*, d.surface, d.is_major, d.round_name, d.home_games, d.away_games
            FROM matches m
            LEFT JOIN match_details d ON m.league = d.league AND m.event_id = d.event_id
            WHERE m.sport = 'tennis' AND m.outcome IS NOT NULL
            ORDER BY m.kickoff
            """
        ).fetchall()
    ]
    conn.close()

    elo_all: dict[str, Elo] = {}
    elo_surf: dict[tuple[str, str], Elo] = {}
    elo_games: dict[str, Elo] = {}
    game_hist: dict[tuple[str, str], deque] = defaultdict(lambda: deque(maxlen=10))
    win6_hist: dict[tuple[str, str], deque] = defaultdict(lambda: deque(maxlen=6))
    decider_hist: dict[tuple[str, str], deque] = defaultdict(lambda: deque(maxlen=10))
    ss_win_hist: dict[tuple[str, str], deque] = defaultdict(lambda: deque(maxlen=12))
    set_steal_hist: dict[tuple[str, str], deque] = defaultdict(lambda: deque(maxlen=12))
    tourn_wins: dict[tuple[str, str, str], int] = defaultdict(int)
    fav_hist_t: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    last_match: dict[tuple[str, str], tuple[datetime, str, float]] = {}
    h2h: dict[tuple[str, str, str], list[float]] = defaultdict(lambda: [0.0, 0])
    train_by_tour: dict[str, list[tuple[list[float], int]]] = defaultdict(list)

    for r in rows:
        lg = r["league"]
        raw_surf = r["surface"] or "hard"
        surf = infer_surface(r.get("venue") or "") if raw_surf == "hard" else raw_surf
        dt = datetime.fromisoformat(r["kickoff"].replace("Z", "+00:00"))
        yw = f"{dt.isocalendar()[0]}-{dt.isocalendar()[1]}"
        ea = elo_all.setdefault(lg, Elo(k=28, home_adv=0.0))
        es = elo_surf.setdefault((lg, surf), Elo(k=28, home_adv=0.0))
        eg = elo_games.setdefault(lg, Elo(k=28, home_adv=0.0))
        h, a = r["home"], r["away"]
        hk, ak = (lg, h), (lg, a)

        d_elo_all = (ea.ratings[h] - ea.ratings[a]) / 400.0
        if r["kickoff"] >= "2025-01-01":
            p_elo_h_t = 1.0 / (1.0 + 10.0 ** (-d_elo_all))
            if p_elo_h_t >= 0.68:
                fht = fav_hist_t[hk]
                fht[0] += 1.0
                fht[1] += 1.0 if r["outcome"] == "H" else 0.0
                fht[2] += p_elo_h_t
            elif (1.0 - p_elo_h_t) >= 0.68:
                fat = fav_hist_t[ak]
                fat[0] += 1.0
                fat[1] += 1.0 if r["outcome"] == "A" else 0.0
                fat[2] += 1.0 - p_elo_h_t
        d_elo_surf = (es.ratings[h] - es.ratings[a]) / 400.0
        d_elo_games = (eg.ratings[h] - eg.ratings[a]) / 400.0
        gh, ga = game_hist[hk], game_hist[ak]
        d_game_pct = (float(np.mean(gh)) if len(gh) >= 3 else 0.5) - (float(np.mean(ga)) if len(ga) >= 3 else 0.5)
        wh, wa = win6_hist[hk], win6_hist[ak]
        d_win6 = (float(np.mean(wh)) if len(wh) >= 3 else 0.5) - (float(np.mean(wa)) if len(wa) >= 3 else 0.5)

        def _tf(k: tuple[str, str]) -> tuple[float, float]:
            if k not in last_match:
                return 0.0, 0.0
            p_dt, p_surf, p_gms = last_match[k]
            days = (dt - p_dt).total_seconds() / 86400.0
            return (1.0 if (days <= 12.0 and p_surf != surf) else 0.0), ((p_gms / 30.0) if days <= 2.0 else 0.0)

        th, fh = _tf(hk)
        ta, fa = _tf(ak)
        pair = (lg, min(h, a), max(h, a))
        pts_p, n_p = h2h[pair]
        h2h_p = ((pts_p + 1.0) / (n_p + 2.0)) if h < a else (((n_p - pts_p) + 1.0) / (n_p + 2.0))
        won_h = 1 if r["outcome"] == "H" else 0
        train_by_tour[lg].append(([d_elo_all, d_elo_surf, d_elo_games, d_game_pct, d_win6, ta - th, fa - fh, h2h_p - 0.5], won_h))

        ea.update(h, a, float(won_h))
        es.update(h, a, float(won_h))
        win6_hist[hk].append(float(won_h))
        win6_hist[ak].append(float(1 - won_h))
        hs_val, as_val = r.get("home_score"), r.get("away_score")
        if hs_val is not None and as_val is not None:
            sh_i, sa_i = int(hs_val), int(as_val)
            if max(sh_i, sa_i) == 2 and min(sh_i, sa_i) in (0, 1):
                if sh_i == 2:
                    ss_win_hist[hk].append(1.0 if sa_i == 0 else 0.0)
                    set_steal_hist[ak].append(1.0 if sa_i == 1 else 0.0)
                else:
                    ss_win_hist[ak].append(1.0 if sh_i == 0 else 0.0)
                    set_steal_hist[hk].append(1.0 if sh_i == 1 else 0.0)
        if won_h:
            tourn_wins[(lg, h, yw)] += 1
        else:
            tourn_wins[(lg, a, yw)] += 1
        hg, ag = r["home_games"], r["away_games"]
        if hg is not None and ag is not None and (hg + ag) > 0:
            g_share = hg / (hg + ag)
            eg.update(h, a, 1.0 / (1.0 + math.exp(-6.0 * (g_share - 0.5))))
            game_hist[hk].append(g_share)
            game_hist[ak].append(1.0 - g_share)
            tot_gms = hg + ag
            if tot_gms >= 26:
                decider_hist[hk].append(float(won_h))
                decider_hist[ak].append(float(1 - won_h))
        else:
            eg.update(h, a, float(won_h))
            tot_gms = 20.0
        last_match[hk] = (dt, surf, tot_gms)
        last_match[ak] = (dt, surf, tot_gms)
        h2h[pair][0] += float(won_h) if h < a else float(1 - won_h)
        h2h[pair][1] += 1

    models = {}
    for lg, items in train_by_tour.items():
        X = np.array([x for x, _ in items])
        y = np.array([y_val for _, y_val in items])
        models[lg] = LogisticRegression(C=1.0).fit(X, y)

    base_dt = start_date or datetime.now(timezone.utc)
    ymd_list = [(base_dt + timedelta(days=offset)).strftime("%Y%m%d") for offset in range(days_ahead + 1)]
    upcoming_picks: list[dict[str, Any]] = []

    for lg_obj in TENNIS_LEAGUES:
        lg = lg_obj.key
        if lg not in models:
            continue
        wanted = {"atp": "mens-singles", "wta": "womens-singles"}[lg]
        seen_cids: set[str] = set()
        for ymd in ymd_list:
            sb_url = f"{BASE}/tennis/{lg}/scoreboard?dates={ymd}&limit=100"
            board = _fetch_live_json(sb_url)
            for tourn in board.get("events") or []:
                t_name = tourn.get("name") or ""
                surf = infer_surface(t_name)
                for grp in tourn.get("groupings") or []:
                    if (grp.get("grouping") or {}).get("slug") != wanted:
                        continue
                    for comp in grp.get("competitions") or []:
                        cid = str(comp.get("id") or "")
                        if not cid or cid in seen_cids:
                            continue
                        seen_cids.add(cid)
                        if ((comp.get("status") or {}).get("type") or {}).get("state") != "pre":
                            continue
                        p1, p2 = _competitor(comp, "home"), _competitor(comp, "away")
                        if not p1 or not p2:
                            continue
                        h, a = _team_name(p1).strip(), _team_name(p2).strip()
                        if not h or not a or "TBD" in (h, a):
                            continue
                        ko = comp.get("date") or ""
                        comp_st_type = (comp.get("status") or {}).get("type") or {}
                        espn_time_valid = bool(
                            comp.get("timeValid") is not False
                            and str(comp_st_type.get("shortDetail") or "").upper() != "TBD"
                            and not ko.endswith("T04:00Z")
                            and not ko.endswith("T04:00:00Z")
                        )
                        dt = datetime.fromisoformat(ko.replace("Z", "+00:00"))
                        ea = elo_all[lg]
                        es = elo_surf.setdefault((lg, surf), Elo(k=28, home_adv=0.0))
                        eg = elo_games[lg]
                        hk, ak = (lg, h), (lg, a)
                        gh, ga = game_hist[hk], game_hist[ak]
                        wh, wa = win6_hist[hk], win6_hist[ak]

                        # Minimum Database Sample Gate: never back a player who has < 2 tracked matches in our database
                        # (a debut ITF/Qualifying player defaults to Elo 1500.0 & 50% form, which falsely looks superior to a tour veteran with Elo < 1500!)
                        if len(wh) < 2 and len(wa) < 2:
                            continue

                        d_elo_all = (ea.ratings[h] - ea.ratings[a]) / 400.0
                        d_elo_surf = (es.ratings[h] - es.ratings[a]) / 400.0
                        d_elo_games = (eg.ratings[h] - eg.ratings[a]) / 400.0
                        d_game_pct = (float(np.mean(gh)) if len(gh) >= 3 else 0.5) - (float(np.mean(ga)) if len(ga) >= 3 else 0.5)
                        d_win6 = (float(np.mean(wh)) if len(wh) >= 3 else 0.5) - (float(np.mean(wa)) if len(wa) >= 3 else 0.5)

                        def _tf_live(k: tuple[str, str]) -> tuple[float, float]:
                            if k not in last_match:
                                return 0.0, 0.0
                            p_dt, p_surf, p_gms = last_match[k]
                            days = (dt - p_dt).total_seconds() / 86400.0
                            return (1.0 if (days <= 12.0 and p_surf != surf) else 0.0), ((p_gms / 30.0) if days <= 2.0 else 0.0)

                        th, fh = _tf_live(hk)
                        ta, fa = _tf_live(ak)
                        pair = (lg, min(h, a), max(h, a))
                        pts_p, n_p = h2h[pair]
                        h2h_p = ((pts_p + 1.0) / (n_p + 2.0)) if h < a else (((n_p - pts_p) + 1.0) / (n_p + 2.0))
                        feat_vec = [d_elo_all, d_elo_surf, d_elo_games, d_game_pct, d_win6, ta - th, fa - fh, h2h_p - 0.5]
                        p_h = float(models[lg].predict_proba([feat_vec])[0, 1])
                        pick_player = h if p_h >= 0.5 else a
                        win_prob = p_h if p_h >= 0.5 else (1.0 - p_h)
                        pick_hist_len = len(wh) if p_h >= 0.5 else len(wa)
                        if pick_hist_len < 2:
                            continue
                        sgn = 1.0 if p_h >= 0.5 else -1.0
                        form_diff_pick = sgn * d_win6
                        dh_q, da_q = decider_hist[hk], decider_hist[ak]
                        d_decider = (float(np.mean(dh_q)) if len(dh_q) >= 3 else 0.5) - (float(np.mean(da_q)) if len(da_q) >= 3 else 0.5)
                        decider_diff_pick = sgn * d_decider
                        yw_live = f"{dt.isocalendar()[0]}-{dt.isocalendar()[1]}"
                        fav_t_wins = tourn_wins[(lg, h if p_h >= 0.5 else a, yw_live)]
                        opp_t_wins = tourn_wins[(lg, a if p_h >= 0.5 else h, yw_live)]
                        # Cold-court acclimatization deficit only applies when the favorite has 0 wins on the court this week
                        # while the opponent has already won >= 1 match (seeded players with a Round-1 bye who have already
                        # won >= 1 match on the tournament court are fully acclimatized).
                        t_wins_diff_pick = (fav_t_wins - opp_t_wins) if fav_t_wins == 0 else max(0, fav_t_wins - opp_t_wins)
                        rnd_name = str((comp.get("round") or {}).get("displayName") or "")
                        is_qualifying = "qualifying" in rnd_name.lower()
                        game_diff_pick = sgn * d_game_pct
                        if win_prob < min_prob:
                            continue
                        comp_ymd = ko[:10].replace("-", "") if len(ko) >= 10 else ymd
                        live_odds = _fetch_sofascore_tennis_odds(h, a, comp_ymd)
                        if not live_odds.get("odds_p1") and comp_ymd != ymd:
                            live_odds = _fetch_sofascore_tennis_odds(h, a, ymd)
                        # If ESPN still has an unscheduled midnight ET placeholder (timeValid == False / T04:00Z)
                        # and SofaScore has the actual scheduled court timestamp, use SofaScore's UTC start time!
                        if not espn_time_valid and live_odds.get("start_utc"):
                            ko = str(live_odds["start_utc"])
                        book_odds = live_odds["odds_p1"] if p_h >= 0.5 else live_odds["odds_p2"]
                        opp_book_odds = live_odds["odds_p2"] if p_h >= 0.5 else live_odds["odds_p1"]
                        open_book_odds = live_odds["open_p1"] if p_h >= 0.5 else live_odds["open_p2"]
                        # 4. Market-Blend, Market-Divergence, Challenger Form & Cross-Tournament <38h Turnaround Gate:
                        #    - Blend 75% Model + 25% De-Vigged Market when live bookmaker odds exist
                        #    - Veto when Market-Implied Prob is >=15pp lower than Model Prob (meaning the market sees
                        #      Challenger/ITF form or injury data absent from main-tour ESPN, as in Faria vs Brunold!)
                        #    - Veto when SofaScore all-level last-5 win rate is <=20% (1-4 or 0-5) while opponent is >=60% (3-2+)
                        #    - Veto sub-80% favorites coming off a <38h turnaround from a DIFFERENT tournament city while opponent is rested (>=48h)
                        sf_p1_f5 = live_odds.get("p1_last5_win_rate")
                        sf_p2_f5 = live_odds.get("p2_last5_win_rate")
                        pick_f5 = sf_p1_f5 if p_h >= 0.5 else sf_p2_f5
                        opp_f5 = sf_p2_f5 if p_h >= 0.5 else sf_p1_f5
                        if pick_f5 is not None and opp_f5 is not None:
                            if pick_f5 <= 0.25 and opp_f5 >= 0.60:
                                continue
                            sf_diff = round(pick_f5 - opp_f5, 3)
                            form_diff_pick = max(form_diff_pick, sf_diff) if sf_diff >= 0.0 else sf_diff
                        if is_qualifying and win_prob < 0.82 and (game_diff_pick <= 0.0 or form_diff_pick <= 0.0):
                            continue
                        pick_rest_h = live_odds.get("p1_rest_hours") if p_h >= 0.5 else live_odds.get("p2_rest_hours")
                        opp_rest_h = live_odds.get("p2_rest_hours") if p_h >= 0.5 else live_odds.get("p1_rest_hours")
                        pick_k_lm = hk if p_h >= 0.5 else ak
                        opp_k_lm = ak if p_h >= 0.5 else hk
                        if pick_rest_h is None and pick_k_lm in last_match:
                            pick_rest_h = round((dt - last_match[pick_k_lm][0]).total_seconds() / 3600.0, 1)
                        if opp_rest_h is None and opp_k_lm in last_match:
                            opp_rest_h = round((dt - last_match[opp_k_lm][0]).total_seconds() / 3600.0, 1)
                        pick_last_t = str(live_odds.get("p1_last_tourn") if p_h >= 0.5 else live_odds.get("p2_last_tourn") or "").lower()
                        cur_t_city = t_name.lower().split()[0] if t_name else ""
                        from .sport_models import evaluate_tennis_gate

                        t_passed, win_prob, ev_pct, _t_reason = evaluate_tennis_gate(
                            win_prob=win_prob,
                            book_odds=book_odds,
                            opp_book_odds=opp_book_odds,
                            game_win_pct_diff=sgn * d_game_pct,
                            form_6m_diff=form_diff_pick,
                            pick_rest_h=pick_rest_h,
                            opp_rest_h=opp_rest_h,
                            pick_last_tourn=pick_last_t,
                            cur_tourn_city=cur_t_city,
                            game_elo_diff=round(sgn * d_elo_games * 400.0, 1),
                            all_elo_diff=round(sgn * d_elo_all * 400.0, 1),
                            surf_elo_diff=round(sgn * d_elo_surf * 400.0, 1),
                            h2h_n=n_p,
                            open_odds=open_book_odds,
                            decider_diff=decider_diff_pick,
                            tourn_wins_diff=t_wins_diff_pick,
                        )
                        if not t_passed:
                            continue
                        t_side = "H" if p_h >= 0.5 else "A"
                        fav_k = hk if t_side == "H" else ak
                        dog_k = ak if t_side == "H" else hk
                        fht_rec = fav_hist_t.get(fav_k, [0.0, 0.0, 0.0])
                        t_fav_rel: dict[str, Any] | None = None
                        if fht_rec[0] >= 8.0:
                            t_fav_wr = fht_rec[1] / fht_rec[0]
                            t_fav_gap = (t_fav_wr - (fht_rec[2] / fht_rec[0])) * 100.0
                            if t_fav_wr < 0.55 and t_fav_gap <= -15.0 and win_prob < 0.82:
                                continue
                            if t_fav_wr >= 0.84 and t_fav_gap >= 6.0:
                                win_prob = min(0.95, win_prob + 0.015)
                                if book_odds:
                                    ev_pct = round((win_prob * float(book_odds) - 1.0) * 100.0, 2)
                            t_fav_rel = {
                                "record": f"{int(fht_rec[1])}W-{int(fht_rec[0] - fht_rec[1])}L",
                                "win_pct": round(t_fav_wr * 100.0, 1),
                                "gap_pp": round(t_fav_gap, 1),
                            }
                        dog_fht_rec = fav_hist_t.get(dog_k, [0.0, 0.0, 0.0])
                        if (
                            dog_fht_rec[0] >= 20.0
                            and (dog_fht_rec[1] / dog_fht_rec[0]) >= 0.78
                            and win_prob < 0.75
                        ):
                            continue
                        fav_ss_rate = float(np.mean(ss_win_hist[fav_k])) if len(ss_win_hist[fav_k]) >= 3 else None
                        dog_steal_rate = float(np.mean(set_steal_hist[dog_k])) if len(set_steal_hist[dog_k]) >= 3 else None
                        best_of_sets = 5 if any(gs in t_name.lower() for gs in ("australian open", "roland garros", "french open", "wimbledon", "us open")) and lg == "atp" else 3
                        set_pred = predict_tennis_set_scores(
                            win_prob=win_prob,
                            side=t_side,
                            game_win_pct_diff=sgn * d_game_pct,
                            form_6m_diff=form_diff_pick,
                            best_of=best_of_sets,
                            tour=lg.upper(),
                            surface=surf,
                            fav_straight_sets_rate=fav_ss_rate,
                            dog_set_steal_rate=dog_steal_rate,
                            decider_diff=decider_diff_pick,
                        )
                        # Expected total games for Best-of-3: ~20.2 games on 2:0, ~31.0 games on 2:1
                        p_20_match = min(max(set_pred["straight_sets_prob"] / max(win_prob, 0.5), 0.45), 0.90)
                        exp_games = round(p_20_match * 20.1 + (1.0 - p_20_match) * 30.8, 1) if best_of_sets == 3 else round(36.5, 1)
                        g_line = live_odds.get("games_line") or (21.5 if win_prob >= 0.75 else 22.5)
                        # Under probability rises when straight-sets dominance is high
                        p_under_games = round(min(max(0.50 + (g_line - exp_games) * 0.065, 0.20), 0.82), 4)
                        p_over_games = round(1.0 - p_under_games, 4)
                        tot_side = "Under" if p_under_games >= p_over_games else "Over"
                        tot_prob = max(p_under_games, p_over_games)
                        tot_book_odds = live_odds.get("odds_under") if tot_side == "Under" else live_odds.get("odds_over")
                        from .sport_models import evaluate_tennis_secondary_markets

                        t_tot_mkt = {
                            "expected_games": exp_games,
                            "games_line": g_line,
                            "recommended": f"{tot_side} {g_line}",
                            "prob": tot_prob,
                            "fair_odds": round(1.0 / max(tot_prob, 0.05), 2),
                            "book_odds": tot_book_odds,
                        }
                        t_sec_opps = evaluate_tennis_secondary_markets(
                            player_1=h,
                            player_2=a,
                            side=t_side,
                            win_prob=round(win_prob, 4),
                            game_win_pct_diff=round(sgn * d_game_pct, 3),
                            form_6m_diff=round(form_diff_pick, 3),
                            game_elo_diff=round(sgn * d_elo_games * 400.0, 1),
                            set_score_pred=set_pred,
                            totals_market=t_tot_mkt,
                            surf_elo_diff=round(sgn * d_elo_surf * 400.0, 1),
                            fav_20_rate=fav_ss_rate,
                            tour=lg,
                        )
                        p1_hs, p1_flag = _extract_tennis_media(p1)
                        p2_hs, p2_flag = _extract_tennis_media(p2)
                        t_comp_logo = _extract_comp_logo(board)
                        upcoming_picks.append({
                            "tour": lg.upper(),
                            "tournament": t_name,
                            "surface": surf,
                            "event_id": cid,
                            "kickoff": ko,
                            "time_valid": espn_time_valid,
                            "competition_logo": t_comp_logo,
                            "player_1": h,
                            "player_2": a,
                            "home_logo": p1_hs or p1_flag,
                            "away_logo": p2_hs or p2_flag,
                            "home_flag": p1_flag,
                            "away_flag": p2_flag,
                            "pick": pick_player,
                            "side": t_side,
                            "tier": "banker_70pct" if win_prob >= 0.70 else "solid_65pct",
                            "win_prob": round(win_prob, 4),
                            "min_fair_odds": round(1.0 / win_prob, 3),
                            "target_ev3_odds": round(1.03 / win_prob, 3),
                            "best_odds": book_odds,
                            "open_odds": open_book_odds,
                            "ev_pct": ev_pct,
                            "set_score_prediction": set_pred,
                            "totals_market": t_tot_mkt,
                            "secondary_opportunities": ledger.verified_opportunities(quotes.price_opportunities(t_sec_opps, h, a, "tennis", ko)),
                            "fav_reliability": t_fav_rel,
                            "factors": {
                                "game_elo_diff": round(sgn * d_elo_games * 400.0, 1),
                                "surf_elo_diff": round(sgn * d_elo_surf * 400.0, 1),
                                "all_elo_diff": round(sgn * d_elo_all * 400.0, 1),
                                "game_win_pct_diff": round(sgn * d_game_pct, 3),
                                "form_6m_diff": round(form_diff_pick, 3),
                                "decider_diff": round(decider_diff_pick, 3),
                                "tourn_wins_diff": t_wins_diff_pick,
                                "h2h_n": n_p,
                            },
                        })

    upcoming_picks.sort(key=lambda x: -x["win_prob"])
    return upcoming_picks


def _fractional_to_decimal(frac: str | None) -> float | None:
    if not frac or "/" not in frac:
        return None
    try:
        num, den = frac.split("/", 1)
        d = float(den)
        if d <= 0:
            return None
        val = 1.0 + float(num) / d
        return round(val, 3) if 1.01 < val <= 50.0 else None
    except Exception:
        return None


def _extract_comp_logo(board: dict[str, Any], summary: dict[str, Any] | None = None) -> str | None:
    """Extract competition / league logo URL from ESPN scoreboard or summary payload."""
    for src in (board, summary or {}):
        lgs = src.get("leagues") or []
        if lgs and isinstance(lgs[0], dict):
            logos = lgs[0].get("logos") or []
            if logos and isinstance(logos[0], dict) and logos[0].get("href"):
                return str(logos[0]["href"])
    return None


def _extract_team_logo(competitor: dict[str, Any] | None) -> str | None:
    """Extract team crest / logo URL from an ESPN competitor dict."""
    if not competitor:
        return None
    tm = competitor.get("team") or {}
    if tm.get("logo"):
        return str(tm["logo"])
    logos = tm.get("logos") or []
    if logos and isinstance(logos[0], dict) and logos[0].get("href"):
        return str(logos[0]["href"])
    return None


def _extract_tennis_media(competitor: dict[str, Any] | None) -> tuple[str | None, str | None]:
    """Return `(espn_headshot_url, espn_flag_url)` for a tennis competitor strictly from ESPN Core v2 API
    (`https://sports.core.api.espn.com/v2/sports/tennis/athletes/{id}`) and ESPN CDN (`a.espncdn.com/i/`).
    Only returns `headshot.href` when ESPN's Core athlete record confirms a studio portrait exists (`headshot != None`),
    avoiding 404 requests on players without ESPN studio portraits and falling back cleanly to their ESPN CDN country flag."""
    if not competitor:
        return None, None
    ath = competitor.get("athlete") or {}
    flag_url = (ath.get("flag") or {}).get("href")
    hs = ath.get("headshot")
    hs_url = hs.get("href") if isinstance(hs, dict) else (str(hs) if isinstance(hs, str) and hs.startswith("http") else None)
    if not hs_url:
        cid = str(competitor.get("id") or ath.get("id") or "")
        if cid.isdigit():
            core_ath = _fetch_live_json(f"https://sports.core.api.espn.com/v2/sports/tennis/athletes/{cid}", timeout=8, ttl_sec=86400.0)
            core_hs = core_ath.get("headshot")
            if isinstance(core_hs, dict) and core_hs.get("href"):
                hs_url = str(core_hs["href"])
            if not flag_url:
                flag_url = (core_ath.get("flag") or {}).get("href")
    return hs_url, (str(flag_url) if flag_url else None)


def _strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()


def _fetch_sofascore_tennis_live_state(player_1: str, player_2: str) -> dict[str, Any]:
    """Live scoreboard, point-by-point `gamescore`, & completed result lookup via Sportradar's 3-second
    `match_timelinedelta` stream (primary) with SofaScore strictly as a last-resort fallback when Sportradar has no entry."""
    try:
        from .sportradar_statshub import fetch_live_match_timelinedelta

        sr_live = fetch_live_match_timelinedelta(player_1, player_2, sport="tennis")
        if sr_live and sr_live.get("state") in ("pre", "in", "post"):
            return sr_live if sr_live.get("state") in ("in", "post") else {}
    except Exception:
        pass
    p1_last = _strip_accents(player_1.split()[-1])
    p2_last = _strip_accents(player_2.split()[-1])
    q = f"{player_1.split()[-1]} {player_2.split()[-1]}".replace(" ", "%20")
    search_data = _fetch_live_json(f"https://api.sofascore.com/api/v1/search/all?q={q}", ttl_sec=45.0)
    for item in search_data.get("results") or []:
        ent = item.get("entity") or {}
        if ((ent.get("tournament") or {}).get("category") or {}).get("sport", {}).get("slug") != "tennis":
            continue
        ht = _strip_accents((ent.get("homeTeam") or {}).get("name") or "")
        at = _strip_accents((ent.get("awayTeam") or {}).get("name") or "")
        flipped = False
        if p1_last in ht and p2_last in at:
            flipped = False
        elif p1_last in at and p2_last in ht:
            flipped = True
        else:
            continue
        eid = ent.get("id")
        if not eid:
            continue
        ev_data = _fetch_live_json(f"https://api.sofascore.com/api/v1/event/{eid}", ttl_sec=45.0)
        ev = ev_data.get("event") or ent
        start_ts = int(ev.get("startTimestamp") or ent.get("startTimestamp") or 0)
        now_ts = time.time()
        # Never match historical H2H meetings from previous tournaments/years: require startTimestamp within 24h of now
        if not start_ts or abs(now_ts - start_ts) > 86400:
            continue
        st_obj = ev.get("status") or {}
        st_type = str(st_obj.get("type") or "")
        st_desc = str(st_obj.get("description") or "LIVE")
        if st_type not in ("inprogress", "finished"):
            continue
        if st_type == "finished" and now_ts < (start_ts + 1800):
            continue
        hs_obj = (ev.get("awayScore") if flipped else ev.get("homeScore")) or {}
        as_obj = (ev.get("homeScore") if flipped else ev.get("awayScore")) or {}
        s1_sets = int(hs_obj.get("current") or 0)
        s2_sets = int(as_obj.get("current") or 0)
        set_parts: list[str] = []
        for i in range(1, 6):
            g1, g2 = hs_obj.get(f"period{i}"), as_obj.get(f"period{i}")
            if g1 is not None and g2 is not None:
                set_parts.append(f"{int(g1)}-{int(g2)}")
        score_str = f"{s1_sets}-{s2_sets} ({', '.join(set_parts)})" if set_parts else f"{s1_sets}-{s2_sets}"
        outcome: str | None = None
        if st_type == "finished" and ev.get("winnerCode") in (1, 2):
            w_code = int(ev["winnerCode"])
            if not flipped:
                outcome = "H" if w_code == 1 else "A"
            else:
                outcome = "A" if w_code == 1 else "H"
        return {
            "state": "post" if st_type == "finished" else "in",
            "status_desc": st_desc,
            "score_str": score_str,
            "outcome": outcome,
        }
    return {}


def _load_disabled_sports(db_path: Path) -> set[str]:
    """Read `disabled_sports` list from `data/webapp_settings.json` (next to `betscout.db`)."""
    cfg_file = db_path.parent / "webapp_settings.json"
    if not cfg_file.exists():
        return set()
    try:
        d = json.loads(cfg_file.read_text(encoding="utf-8"))
        raw = d.get("disabled_sports") or []
        return {str(x).lower().strip() for x in raw if x}
    except Exception:
        return set()


def _fetch_sofascore_tennis_odds(player_1: str, player_2: str, date_ymd: str | None = None) -> dict[str, Any]:
    """Resolve live bookmaker moneyline & total-games odds (Sportradar primary + SofaScore fallback),
    scheduled start_utc, player headshots, 5-match all-level ATP/WTA/Challenger form, and turnaround hours."""
    if not date_ymd:
        date_ymd = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if len(date_ymd) == 8 and date_ymd.isdigit():
        date_ymd_dash = f"{date_ymd[:4]}-{date_ymd[4:6]}-{date_ymd[6:8]}"
    else:
        date_ymd_dash = date_ymd[:10]
    empty: dict[str, Any] = {
        "odds_p1": None, "odds_p2": None, "open_p1": None, "open_p2": None,
        "games_line": None, "odds_over": None, "odds_under": None, "start_utc": None,
        "p1_img": None, "p2_img": None, "p1_last5_win_rate": None, "p2_last5_win_rate": None,
        "p1_last_tourn": None, "p2_last_tourn": None, "p1_rest_hours": None, "p2_rest_hours": None,
    }
    try:
        from .sportradar_statshub import fetch_statshub_gismo, lookup_sportradar_daily_odds

        sr_t = lookup_sportradar_daily_odds(player_1, player_2, sport="tennis", date_ymd=date_ymd_dash)
        if sr_t.get("odds_home") and sr_t.get("odds_away"):
            empty["odds_p1"] = sr_t["odds_home"]
            empty["odds_p2"] = sr_t["odds_away"]
            empty["open_p1"] = sr_t["odds_home"]
            empty["open_p2"] = sr_t["odds_away"]
            if sr_t.get("line_total"):
                empty["games_line"] = sr_t["line_total"]
                empty["odds_over"] = sr_t.get("odds_over")
                empty["odds_under"] = sr_t.get("odds_under")
            if sr_t.get("start_utc"):
                empty["start_utc"] = sr_t["start_utc"]
            ref_uts = int(sr_t.get("start_uts") or datetime.now(timezone.utc).timestamp())
            for key_lbl, t_lbl, r_lbl, uid_v in (
                ("p1_last5_win_rate", "p1_last_tourn", "p1_rest_hours", sr_t.get("home_uid")),
                ("p2_last5_win_rate", "p2_last_tourn", "p2_rest_hours", sr_t.get("away_uid")),
            ):
                if uid_v:
                    lx = fetch_statshub_gismo(f"stats_team_lastx/{uid_v}/6", ttl_sec=1800.0) or {}
                    prev_ms = [
                        m_x for m_x in (lx.get("matches") or [])
                        if int(((m_x.get("time") or {}).get("uts")) or 0) < ref_uts
                        and (m_x.get("result") or {}).get("winner") in ("home", "away")
                    ][:5]
                    if len(prev_ms) >= 3:
                        w_cnt = sum(
                            1 for m_x in prev_ms
                            if (
                                str(((m_x.get("teams") or {}).get("home") or {}).get("uid")) == str(uid_v)
                                and (m_x.get("result") or {}).get("winner") == "home"
                            )
                            or (
                                str(((m_x.get("teams") or {}).get("away") or {}).get("uid")) == str(uid_v)
                                and (m_x.get("result") or {}).get("winner") == "away"
                            )
                        )
                        empty[key_lbl] = round(w_cnt / len(prev_ms), 3)
                    if prev_ms:
                        last_uts = int(((prev_ms[0].get("time") or {}).get("uts")) or 0)
                        if last_uts > 0 and ref_uts > last_uts:
                            empty[r_lbl] = round((ref_uts - last_uts) / 3600.0, 1)
            # Sportradar resolved odds, start_utc, and Last-5 form/rest — return directly without querying SofaScore!
            return empty
    except Exception:
        pass
    p1_last = _strip_accents(player_1.split()[-1])
    p2_last = _strip_accents(player_2.split()[-1])
    q = f"{player_1.split()[-1]} {player_2.split()[-1]}".replace(" ", "%20")
    search_data = _fetch_live_json(f"https://api.sofascore.com/api/v1/search/all?q={q}")
    sofascore_eid: str | None = None
    sofascore_start_ts: int | None = None
    p1_tid: int | None = None
    p2_tid: int | None = None
    flipped = False
    for item in search_data.get("results") or []:
        ent = item.get("entity") or {}
        if ((ent.get("tournament") or {}).get("category") or {}).get("sport", {}).get("slug") != "tennis":
            continue
        st_type = (ent.get("status") or {}).get("type")
        if st_type not in (None, "notstarted", "inprogress"):
            continue
        ht_obj = ent.get("homeTeam") or {}
        at_obj = ent.get("awayTeam") or {}
        ht = _strip_accents(ht_obj.get("name") or "")
        at = _strip_accents(at_obj.get("name") or "")
        if p1_last in ht and p2_last in at:
            sofascore_eid = str(ent.get("id"))
            sofascore_start_ts = ent.get("startTimestamp")
            p1_tid, p2_tid = ht_obj.get("id"), at_obj.get("id")
            flipped = False
            break
        if p1_last in at and p2_last in ht:
            sofascore_eid = str(ent.get("id"))
            sofascore_start_ts = ent.get("startTimestamp")
            p1_tid, p2_tid = at_obj.get("id"), ht_obj.get("id")
            flipped = True
            break
    if not sofascore_eid:
        return empty

    odds_data = _fetch_live_json(f"https://api.sofascore.com/api/v1/event/{sofascore_eid}/odds/1/all")
    out = dict(empty)
    if p1_tid:
        out["p1_img"] = f"https://api.sofascore.com/api/v1/team/{p1_tid}/image"
    if p2_tid:
        out["p2_img"] = f"https://api.sofascore.com/api/v1/team/{p2_tid}/image"
    for key_lbl, t_lbl, r_lbl, tid_v in (
        ("p1_last5_win_rate", "p1_last_tourn", "p1_rest_hours", p1_tid),
        ("p2_last5_win_rate", "p2_last_tourn", "p2_rest_hours", p2_tid),
    ):
        if tid_v:
            ev_hist = _fetch_live_json(f"https://api.sofascore.com/api/v1/team/{tid_v}/events/last/0", ttl_sec=900.0)
            finished_evs = [
                e for e in (ev_hist.get("events") or [])
                if ((e.get("status") or {}).get("type") == "finished") and e.get("winnerCode") in (1, 2)
            ][-5:]
            if len(finished_evs) >= 3:
                wins_n = sum(
                    1 for e in finished_evs
                    if (e.get("winnerCode") == 1 and (e.get("homeTeam") or {}).get("id") == tid_v)
                    or (e.get("winnerCode") == 2 and (e.get("awayTeam") or {}).get("id") == tid_v)
                )
                out[key_lbl] = round(wins_n / len(finished_evs), 3)
            if finished_evs:
                last_e = finished_evs[-1]
                out[t_lbl] = str((last_e.get("tournament") or {}).get("name") or "")
                last_ts = last_e.get("startTimestamp")
                ref_ts = sofascore_start_ts or int(datetime.now(timezone.utc).timestamp())
                if isinstance(last_ts, (int, float)) and last_ts > 0 and ref_ts > last_ts:
                    out[r_lbl] = round((ref_ts - float(last_ts)) / 3600.0, 1)
    if not out.get("start_utc") and isinstance(sofascore_start_ts, (int, float)) and sofascore_start_ts > 0:
        out["start_utc"] = datetime.fromtimestamp(int(sofascore_start_ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    for mkt in odds_data.get("markets") or []:
        if mkt.get("marketId") == 1 and not (out.get("odds_p1") and out.get("odds_p2")):
            c1 = next((c for c in (mkt.get("choices") or []) if c.get("name") == "1"), {})
            c2 = next((c for c in (mkt.get("choices") or []) if c.get("name") == "2"), {})
            o1 = _fractional_to_decimal(c1.get("fractionalValue"))
            o2 = _fractional_to_decimal(c2.get("fractionalValue"))
            i1 = _fractional_to_decimal(c1.get("initialFractionalValue")) or o1
            i2 = _fractional_to_decimal(c2.get("initialFractionalValue")) or o2
            if flipped:
                out.update({"odds_p1": o2, "odds_p2": o1, "open_p1": i2, "open_p2": i1})
            else:
                out.update({"odds_p1": o1, "odds_p2": o2, "open_p1": i1, "open_p2": i2})
        elif mkt.get("marketId") == 12 and mkt.get("choiceGroup") and not out.get("games_line"):
            try:
                g_line = float(mkt["choiceGroup"])
                c_ov = next((c for c in (mkt.get("choices") or []) if c.get("name") == "Over"), {})
                c_un = next((c for c in (mkt.get("choices") or []) if c.get("name") == "Under"), {})
                out["games_line"] = g_line
                out["odds_over"] = _fractional_to_decimal(c_ov.get("fractionalValue"))
                out["odds_under"] = _fractional_to_decimal(c_un.get("fractionalValue"))
            except Exception:
                pass
    return out


def _logit(p: float) -> float:
    p_c = min(max(float(p), 1e-5), 1.0 - 1e-5)
    return math.log(p_c / (1.0 - p_c))


def build_frozen_model_and_team_state(
    db_path: Path,
    leagues: tuple[str, ...] = BIG5_LEAGUES,
) -> tuple[
    StandardScaler,
    dict[str, float],
    dict[tuple[str, str], deque],
    dict[tuple[str, str, str], list[float]],
    LogisticRegression,
    dict[str, Any],
]:
    """Fit StandardScaler, quantile thresholds, and LogisticRegression probability calibrator strictly on
    Discovery (< 2025-07-01), compute Post-2025 out-of-sample equity curve metrics, and return team states."""
    ready = build_soccer_feature_rows(db_path, leagues=leagues)
    all_samples: list[dict[str, Any]] = []

    for idx_m, r in enumerate(ready):
        inv = [1.0 / r["odds_home"], 1.0 / r["odds_draw"], 1.0 / r["odds_away"]]
        s = sum(inv)
        ph, _, pa = inv[0] / s, inv[1] / s, inv[2] / s
        best_h = r["best_home"] or r["odds_home"]
        best_a = r["best_away"] or r["odds_away"]
        best_d = r["best_draw"] or r["odds_draw"]
        vig_neg = 1.0 - (1.0 / best_h + 1.0 / best_d + 1.0 / best_a)
        for side in ("H", "A"):
            sgn = 1.0 if side == "H" else -1.0
            o_bst = best_h if side == "H" else best_a
            if not (1.35 <= o_bst <= 3.40):
                continue
            p_mkt = ph if side == "H" else pa
            sot_d = sgn * r["d_sot_d"]
            poss_d = sgn * r["d_poss"]
            s_gd_neg = max(0.0, -sgn * r["d_s_gd"])
            dom_rebound = (max(0.0, sot_d) + max(0.0, poss_d / 3.0)) * s_gd_neg
            discipline = -sgn * r["d_fouls"]
            h2h_adv = sgn * (r["h2h_h"] - 0.5) - 0.5 * r["h2h_draw_rate"]
            recent_draws = r["h_draw"] if side == "H" else r["a_draw"]
            won = 1 if r["outcome"] == side else 0
            all_samples.append({
                "match_idx": idx_m,
                "kickoff": r["kickoff"],
                "p_mkt": p_mkt,
                "o_bst": o_bst,
                "won": won,
                "pnl_bst": (o_bst - 1.0) if won else -1.0,
                "feats": [p_mkt, vig_neg, sot_d, discipline, h2h_adv, dom_rebound, recent_draws],
            })

    disc_samps = [x for x in all_samples if x["kickoff"] < CONFIRM_FROM]
    scaler = StandardScaler().fit(np.array([x["feats"] for x in disc_samps]))
    for x in all_samples:
        x["score"] = float(np.tanh(scaler.transform([x["feats"]])[0]).mean())

    disc_scores = np.array([x["score"] for x in disc_samps])
    thresholds = {
        "top_8pct": float(np.percentile(disc_scores, 92)),
        "top_10pct": float(np.percentile(disc_scores, 90)),
        "top_15pct": float(np.percentile(disc_scores, 85)),
        "top_25pct": float(np.percentile(disc_scores, 75)),
    }

    # Fit probability calibrator strictly on Discovery (< 2025-07-01): P(win) ~ logit(p_mkt) + score
    X_cal = np.array([[_logit(x["p_mkt"]), x["score"]] for x in disc_samps])
    y_cal = np.array([x["won"] for x in disc_samps])
    calibrator = LogisticRegression(C=1.0).fit(X_cal, y_cal)

    # Compute out-of-sample Post-2025 Top-10% equity curve & risk metrics (max 1 pick per match)
    by_m: dict[int, dict[str, Any]] = {}
    for x in all_samples:
        mid = x["match_idx"]
        if mid not in by_m or x["score"] > by_m[mid]["score"]:
            by_m[mid] = x
    uniq_samps = [by_m[k] for k in sorted(by_m)]
    post_10 = [x for x in uniq_samps if x["kickoff"] >= CONFIRM_FROM and x["score"] >= thresholds["top_10pct"]]
    pnl_arr = np.array([x["pnl_bst"] for x in post_10])
    cum_arr = np.cumsum(pnl_arr) if len(pnl_arr) else np.array([0.0])
    peaks = np.maximum.accumulate(np.insert(cum_arr, 0, 0.0))[1:]
    max_dd = float(np.max(peaks - cum_arr)) if len(cum_arr) else 0.0
    sharpe = float(pnl_arr.mean() / pnl_arr.std(ddof=1) * math.sqrt(len(pnl_arr))) if len(pnl_arr) > 1 else 0.0
    p_mods = [float(calibrator.predict_proba([[_logit(x["p_mkt"]), x["score"]]])[0, 1]) for x in post_10]

    backtest_risk = {
        "tier": "top_10pct",
        "post25_bets": len(post_10),
        "post25_profit_u": round(float(cum_arr[-1]), 2),
        "post25_roi": round(float(pnl_arr.mean()), 4) if len(pnl_arr) else 0.0,
        "post25_max_drawdown_u": round(max_dd, 2),
        "post25_sharpe": round(sharpe, 2),
        "post25_hit_rate": round(float(np.mean([x["won"] for x in post_10])), 4) if post_10 else 0.0,
        "post25_mean_p_mkt": round(float(np.mean([x["p_mkt"] for x in post_10])), 4) if post_10 else 0.0,
        "post25_mean_p_model": round(float(np.mean(p_mods)), 4) if p_mods else 0.0,
        "post25_cum_pnl": [round(float(v), 2) for v in cum_arr],
    }

    # Rebuild latest team histories over all finished soccer matches up to present
    # Also store club-level fallback `(None, team_name)` so UEFA Champions/Europa/Conference matches
    # inherit full rolling history from domestic leagues!
    conn = _open_db(db_path)
    conn.row_factory = sqlite3.Row
    all_rows = conn.execute(
        """
        SELECT m.*, d.home_sot, d.away_sot, d.home_poss, d.away_poss, d.home_fouls, d.away_fouls,
               d.home_corners, d.away_corners, d.home_yellow, d.away_yellow, d.home_red, d.away_red,
               d.ht_home, d.ht_away
        FROM matches m
        LEFT JOIN match_details d ON m.league = d.league AND m.event_id = d.event_id
        WHERE m.sport = 'soccer' AND m.outcome IS NOT NULL AND m.home_score IS NOT NULL
        ORDER BY m.kickoff
        """
    ).fetchall()
    conn.close()

    hist: dict[tuple[str | None, str], deque] = defaultdict(lambda: deque(maxlen=6))
    h2h: dict[tuple[str, str, str], list[float]] = defaultdict(lambda: [0.0, 0, 0.0, 0])

    for r in all_rows:
        lg = r["league"]
        hk, ak = (lg, r["home"]), (lg, r["away"])
        hs, as_ = r["home_score"], r["away_score"]
        gd = hs - as_
        if r["odds_home"]:
            inv = [1.0 / r["odds_home"], 1.0 / r["odds_draw"], 1.0 / r["odds_away"]]
            s = sum(inv)
            pdiff = (inv[0] - inv[2]) / s
            s_gd = gd - 2.59 * pdiff
        else:
            s_gd = 0.0
        sot_d = (r["home_sot"] - r["away_sot"]) if (r["home_sot"] is not None and r["away_sot"] is not None) else 0.0
        h_cards = float((r["home_yellow"] or 0.0) + (r["home_red"] or 0.0)) if r["home_yellow"] is not None else 2.0
        a_cards = float((r["away_yellow"] or 0.0) + (r["away_red"] or 0.0)) if r["away_yellow"] is not None else 2.0
        g_2h_tot = (
            float((hs + as_) - (r["ht_home"] + r["ht_away"]))
            if (r["ht_home"] is not None and r["ht_away"] is not None)
            else None
        )
        h_rec = {
            "s_gd": s_gd,
            "sot_d": sot_d,
            "poss": (r["home_poss"] or 50.0) - 50.0,
            "fouls": r["home_fouls"] or 11.0,
            "draw": 1.0 if gd == 0 else 0.0,
            "gf": float(hs),
            "ga": float(as_),
            "sot_for": float(r["home_sot"]) if r["home_sot"] is not None else 4.0,
            "sot_ag": float(r["away_sot"]) if r["away_sot"] is not None else 4.0,
            "corners_for": float(r["home_corners"]) if r["home_corners"] is not None else 5.0,
            "corners_ag": float(r["away_corners"]) if r["away_corners"] is not None else 5.0,
            "cards_for": h_cards,
            "g_2h_tot": g_2h_tot,
        }
        a_rec = {
            "s_gd": -s_gd,
            "sot_d": -sot_d,
            "poss": (r["away_poss"] or 50.0) - 50.0,
            "fouls": r["away_fouls"] or 11.0,
            "draw": 1.0 if gd == 0 else 0.0,
            "gf": float(as_),
            "ga": float(hs),
            "sot_for": float(r["away_sot"]) if r["away_sot"] is not None else 4.0,
            "sot_ag": float(r["home_sot"]) if r["home_sot"] is not None else 4.0,
            "corners_for": float(r["away_corners"]) if r["away_corners"] is not None else 4.5,
            "corners_ag": float(r["home_corners"]) if r["home_corners"] is not None else 5.0,
            "cards_for": a_cards,
            "g_2h_tot": g_2h_tot,
        }
        hist[hk].append(h_rec)
        hist[ak].append(a_rec)
        if lg != "uefa.wchampions":
            hist[(None, r["home"])].append(h_rec)
            hist[(None, r["away"])].append(a_rec)
            hist[("HOME", r["home"])].append(h_rec)
            hist[("AWAY", r["away"])].append(a_rec)
        sc = {"H": 1.0, "D": 0.5, "A": 0.0}[r["outcome"]]
        if r["odds_home"] and r["odds_draw"] and r["odds_away"]:
            inv_f = [1.0 / r["odds_home"], 1.0 / r["odds_draw"], 1.0 / r["odds_away"]]
            s_f = sum(inv_f)
            for f_side, f_tm, f_o, f_p in (
                ("H", r["home"], float(r["odds_home"]), inv_f[0] / s_f),
                ("A", r["away"], float(r["odds_away"]), inv_f[2] / s_f),
            ):
                if 1.05 <= f_o <= 1.65 and f_p >= 0.58:
                    fh_s = h2h[("FAV", f_tm, f_tm)]
                    fh_s[0] += 1.0 if r["outcome"] == f_side else 0.0
                    fh_s[1] += 1
                    fh_s[2] += f_p
        for p_key in ((lg, min(r["home"], r["away"]), max(r["home"], r["away"])),
                      ("ALL", min(r["home"], r["away"]), max(r["home"], r["away"]))):
            h2h[p_key][0] += sc if r["home"] < r["away"] else (1.0 - sc)
            h2h[p_key][1] += 1
            h2h[p_key][2] += hs + as_
            h2h[p_key][3] += 1 if gd == 0 else 0

    return scaler, thresholds, hist, h2h, calibrator, backtest_risk


def _format_tennis_comp_score(p1: dict[str, Any], p2: dict[str, Any], comp: dict[str, Any] | None = None) -> str | None:
    """Format tennis sets and game scores from ESPN competitor linescores, e.g. '2-0 (6-2, 6-4)' or 'Walkover (W/O)'."""
    st_type = ((comp or {}).get("status") or {}).get("type") or {}
    st_desc = str(st_type.get("description") or st_type.get("detail") or "").strip()
    ls1 = p1.get("linescores") or []
    ls2 = p2.get("linescores") or []
    if not ls1 or len(ls1) != len(ls2):
        if "walkover" in st_desc.lower() or st_type.get("name") == "STATUS_WALKOVER":
            w_name = _team_name(p1) if p1.get("winner") else (_team_name(p2) if p2.get("winner") else "")
            return f"Walkover ({w_name} W/O)" if w_name else "Walkover (W/O)"
        return None
    s1_sets = 0
    s2_sets = 0
    set_strs: list[str] = []
    for a, b in zip(ls1, ls2):
        v1 = a.get("value")
        v2 = b.get("value")
        if v1 is None or v2 is None:
            continue
        g1, g2 = int(float(v1)), int(float(v2))
        if a.get("winner") or (g1 > g2 and not b.get("winner")):
            s1_sets += 1
        elif b.get("winner") or (g2 > g1 and not a.get("winner")):
            s2_sets += 1
        set_strs.append(f"{g1}-{g2}")
    if not set_strs:
        if "walkover" in st_desc.lower() or st_type.get("name") == "STATUS_WALKOVER":
            w_name = _team_name(p1) if p1.get("winner") else (_team_name(p2) if p2.get("winner") else "")
            return f"Walkover ({w_name} W/O)" if w_name else "Walkover (W/O)"
        return None
    ret_suffix = " Ret." if "ret" in st_desc.lower() else ""
    return f"{s1_sets}-{s2_sets} ({', '.join(set_strs)}{ret_suffix})"


def _check_exact_score_hit(exact_pred: str | None, settled_score: str | None) -> int | None:
    """Grade whether a settled match score ('2-0', '0-2 (4-6, 1-6)') hit our `exact_score_pred`
    (e.g. '2:0 | Cluster 2:0 / 1:0 / 2:1' or 'Sets 0:2 (55.1%)'). Returns 1 (hit), 0 (miss), or None."""
    if not exact_pred or not settled_score or "walkover" in settled_score.lower():
        return None
    head = settled_score.split("(", 1)[0].strip().replace("-", ":")
    if ":" not in head:
        return None
    if "Cluster" in exact_pred:
        cluster_part = exact_pred.split("Cluster", 1)[1].split("(", 1)[0].strip()
        targets = {s.strip() for s in cluster_part.split("/") if ":" in s}
    else:
        targets = {tok.strip() for tok in exact_pred.replace("Sets", "").split() if ":" in tok}
    if not targets:
        return None
    return 1 if head in targets else 0


def settle_pending_paper_bets(db_path: Path) -> int:
    """Settle any PENDING paper_bets whose match outcome is now available in `matches` or live on ESPN,
    and backfill `settled_score` and `exact_score_hit` for settled bets."""
    conn = _open_db(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(PAPER_SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(paper_bets)").fetchall()}
    for col_name, col_type in (
        ("settled_score", "TEXT"),
        ("exact_score_pred", "TEXT"),
        ("exact_score_hit", "INTEGER"),
        ("notified_at", "TEXT"),
        ("time_valid", "INTEGER DEFAULT 1"),
        ("is_live", "INTEGER DEFAULT 0"),
        ("live_score", "TEXT"),
        ("live_pnl", "REAL"),
        ("live_momentum_json", "TEXT"),
        ("comp_logo", "TEXT"),
        ("home_logo", "TEXT"),
        ("away_logo", "TEXT"),
    ):
        if col_name not in cols:
            conn.execute(f"ALTER TABLE paper_bets ADD COLUMN {col_name} {col_type}")
    ledger.ensure_ledger(conn)
    conn.commit()

    to_check = conn.execute(
        "SELECT * FROM paper_bets WHERE status = 'PENDING' OR settled_score IS NULL OR (home_logo IS NULL AND league NOT LIKE 'sr_%' AND league NOT IN ('handball', 'darts', 'table_tennis', 'snooker', 'mma', 'curling')) OR home_logo LIKE '%sofascore%' OR away_logo LIKE '%sofascore%' OR (exact_score_pred IS NOT NULL AND exact_score_hit IS NULL)"
    ).fetchall()
    settled_count = 0
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tennis_board_cache: dict[tuple[str, str], dict[str, Any]] = {}

    for row in to_check:
        lg, raw_eid, side = row["league"], str(row["event_id"]), row["side"]
        eid = raw_eid.split("::", 1)[0]
        sport_map = {"nba": "basketball", "nhl": "hockey", "nfl": "football", "mlb": "baseball", "atp": "tennis", "wta": "tennis"}
        sp = sport_map.get(lg.lower(), "soccer")
        sd: dict[str, Any] = {}
        was_pending = row["status"] == "PENDING"
        m_row = conn.execute(
            "SELECT outcome, home_score, away_score FROM matches WHERE league = ? AND event_id = ? AND outcome IS NOT NULL",
            (lg, eid),
        ).fetchone()
        outcome = m_row["outcome"] if m_row else row["settled_outcome"]
        score_str: str | None = row["settled_score"]
        if m_row and m_row["home_score"] is not None and m_row["away_score"] is not None and not score_str:
            score_str = f"{int(m_row['home_score'])}-{int(m_row['away_score'])}"

        needs_tennis_detail = lg.lower() in ("atp", "wta") and not score_str
        needs_logos = (
            (not row["home_logo"] and lg.lower() not in ("handball", "darts", "table_tennis", "snooker", "mma", "curling"))
            or "sofascore" in str(row["home_logo"] or "")
            or "sofascore" in str(row["away_logo"] or "")
        )
        row_t_valid = row["time_valid"] if "time_valid" in row.keys() and row["time_valid"] is not None else 1
        is_unconfirmed_time = was_pending and (int(row_t_valid) == 0 or row["kickoff"].endswith("T04:00Z") or row["kickoff"].endswith("T04:00:00Z"))
        if (outcome is None or score_str is None or needs_tennis_detail or needs_logos) and (row["kickoff"] < now_iso or is_unconfirmed_time or needs_logos or (was_pending and lg.lower() in ("atp", "wta"))):
            sport_map = {"nba": "basketball", "nhl": "hockey", "nfl": "football", "mlb": "baseball", "atp": "tennis", "wta": "tennis"}
            sp = sport_map.get(lg.lower(), "soccer")
            # Primary fast Sportradar live/completed/pre-match check across all sports
            sr_found = False
            if outcome is None:
                try:
                    from .sportradar_statshub import fetch_live_match_timelinedelta

                    sr_sp = lg.lower() if (str(eid).startswith("sr_") or lg.lower() in ("table_tennis", "handball", "darts", "snooker", "mma", "curling")) else sp
                    sr_mid_arg = str(eid).replace("sr_", "") if str(eid).startswith("sr_") else None
                    sr_delta = fetch_live_match_timelinedelta(
                        row["home"], row["away"], sport=sr_sp, date_ymd=row["kickoff"][:10], sr_match_id=sr_mid_arg
                    )
                    if sr_delta.get("state") in ("pre", "in", "post"):
                        sr_found = True
                    if sr_delta.get("state") == "post" and sr_delta.get("outcome") in ("H", "D", "A"):
                        outcome = sr_delta["outcome"]
                        score_str = sr_delta.get("score_str") or score_str
                    elif sr_delta.get("state") == "in" and was_pending:
                        l_sc = sr_delta.get("score_str") or "LIVE"
                        hs_v = int(sr_delta.get("home_score") or 0)
                        as_v = int(sr_delta.get("away_score") or 0)
                        cur_out = "H" if hs_v > as_v else ("A" if as_v > hs_v else "D")
                        side_u = str(side or "").upper()
                        is_lead = (
                            cur_out == side_u
                            or (side_u == "DC_1X" and cur_out in ("H", "D"))
                            or (side_u == "DC_X2" and cur_out in ("A", "D"))
                            or (side_u == "DNB_H" and cur_out == "H")
                            or (side_u == "DNB_A" and cur_out == "A")
                            or (side_u.startswith("HT_OVER_") and (hs_v + as_v) >= 1)
                            or (side_u == "OVER_2_5" and (hs_v + as_v) >= 3)
                            or (side_u == "PLUS15_H" and (hs_v + 1.5) > as_v)
                            or (side_u == "PLUS15_A" and (as_v + 1.5) > hs_v)
                        )
                        l_pnl = round(float(row["logged_best_odds"]) - 1.0, 2) if is_lead else (0.0 if cur_out == "D" else -1.0)
                        conn.execute(
                            "UPDATE paper_bets SET is_live = 1, live_score = ?, live_pnl = ?, updated_at = ? WHERE league = ? AND event_id = ? AND status = 'PENDING'",
                            (l_sc, l_pnl, now_iso, lg, raw_eid),
                        )
                    elif sr_delta.get("state") == "pre" and was_pending:
                        sr_ko = sr_delta.get("start_utc") or ""
                        if sr_ko and (sr_ko != row["kickoff"] or int(row_t_valid) == 0):
                            conn.execute(
                                "UPDATE paper_bets SET kickoff = ?, time_valid = 1, is_live = 0, live_score = NULL, live_pnl = NULL, updated_at = ? WHERE league = ? AND event_id = ? AND status = 'PENDING'",
                                (sr_ko, now_iso, lg, raw_eid),
                            )
                        elif row["is_live"]:
                            conn.execute(
                                "UPDATE paper_bets SET is_live = 0, live_score = NULL, live_pnl = NULL WHERE league = ? AND event_id = ? AND status = 'PENDING'",
                                (lg, raw_eid),
                            )
                except Exception:
                    pass
            if str(eid).startswith("sr_") or lg.lower() in ("table_tennis", "handball", "darts", "snooker", "mma", "curling"):
                pass
            elif sr_found and not needs_logos:
                # Sportradar already resolved pre/live/post state for this match; skip ESPN/SofaScore fallback entirely
                pass
            elif sp != "tennis":
                s_url = f"{BASE}/{sp}/{lg.lower()}/summary?event={eid}"
                sd = _fetch_live_json(s_url)
                hdr_comps = (sd.get("header") or {}).get("competitions") or []
                if hdr_comps:
                    c0 = hdr_comps[0]
                    h_c0, a_c0 = _competitor(c0, "home"), _competitor(c0, "away")
                    h_lg_url, a_lg_url = _extract_team_logo(h_c0), _extract_team_logo(a_c0)
                    c_lg_url = _extract_comp_logo((sd.get("header") or {}), sd)
                    if (h_lg_url or a_lg_url or c_lg_url) and needs_logos:
                        conn.execute(
                            "UPDATE paper_bets SET comp_logo = COALESCE(?, comp_logo), home_logo = COALESCE(?, home_logo), away_logo = COALESCE(?, away_logo) WHERE league = ? AND event_id = ?",
                            (c_lg_url, h_lg_url, a_lg_url, lg, raw_eid),
                        )
                    new_ko = c0.get("date") or ""
                    c0_st = (c0.get("status") or {}).get("type") or {}
                    c0_tv = 1 if (c0.get("timeValid") is not False and str(c0_st.get("shortDetail") or "").upper() != "TBD") else 0
                    if sr_found:
                        # Sportradar owns state/score/kickoff; only used ESPN above for team/comp logos
                        pass
                    elif was_pending and new_ko and (new_ko != row["kickoff"] or c0_tv != int(row_t_valid)):
                        conn.execute(
                            "UPDATE paper_bets SET kickoff = ?, time_valid = ?, updated_at = ? WHERE league = ? AND event_id = ? AND status = 'PENDING'",
                            (new_ko, c0_tv, now_iso, lg, raw_eid),
                        )
                    if not sr_found and c0_st.get("completed"):
                        h_c = _competitor(c0, "home")
                        a_c = _competitor(c0, "away")
                        if h_c and a_c:
                            hs, as_ = _score(h_c), _score(a_c)
                            outcome = _outcome(hs, as_)
                            if hs is not None and as_ is not None:
                                score_str = f"{int(hs)}-{int(as_)}"
                    elif not sr_found and c0_st.get("state") == "in" and was_pending:
                        h_c = _competitor(c0, "home")
                        a_c = _competitor(c0, "away")
                        if h_c and a_c:
                            hs, as_ = _score(h_c), _score(a_c)
                            st_det = str(c0_st.get("shortDetail") or c0_st.get("description") or "LIVE").strip()
                            l_sc = f"{int(hs or 0)}-{int(as_ or 0)} ({st_det})"
                            cur_out = _outcome(hs, as_)
                            if cur_out == side:
                                l_pnl = round(float(row["logged_best_odds"]) - 1.0, 2)
                            elif cur_out == "D":
                                l_pnl = 0.0
                            else:
                                l_pnl = -1.0
                            mom_json = (
                                json.dumps(
                                    _evaluate_inplay_soccer_momentum(
                                        sd,
                                        side,
                                        hs,
                                        as_,
                                        st_det,
                                        prev_mom_json=str(row["live_momentum_json"] or ""),
                                    )
                                )
                                if sp == "soccer"
                                else None
                            )
                            conn.execute(
                                "UPDATE paper_bets SET is_live = 1, live_score = ?, live_pnl = ?, live_momentum_json = ?, updated_at = ? WHERE league = ? AND event_id = ? AND status = 'PENDING'",
                                (l_sc, l_pnl, mom_json, now_iso, lg, raw_eid),
                            )
                    elif not sr_found and was_pending and row["is_live"]:
                        conn.execute(
                            "UPDATE paper_bets SET is_live = 0, live_score = NULL, live_pnl = NULL WHERE league = ? AND event_id = ? AND status = 'PENDING'",
                            (lg, raw_eid),
                        )
            else:
                ymd = row["kickoff"][:10].replace("-", "")
                b_key = (lg.lower(), ymd)
                if b_key not in tennis_board_cache:
                    sb_url = f"{BASE}/tennis/{lg.lower()}/scoreboard?dates={ymd}&limit=100"
                    tennis_board_cache[b_key] = _fetch_live_json(sb_url)
                bd = tennis_board_cache[b_key]
                for tourn in bd.get("events") or []:
                    for grp in tourn.get("groupings") or []:
                        for comp in grp.get("competitions") or []:
                            if str(comp.get("id")) == str(eid):
                                p1_m, p2_m = _competitor(comp, "home"), _competitor(comp, "away")
                                p1_hs, p1_fl = _extract_tennis_media(p1_m)
                                p2_hs, p2_fl = _extract_tennis_media(p2_m)
                                t_c_logo = _extract_comp_logo(bd)
                                if (p1_hs or p1_fl or p2_hs or p2_fl):
                                    conn.execute(
                                        "UPDATE paper_bets SET comp_logo = COALESCE(?, comp_logo), home_logo = ?, away_logo = ? WHERE league = ? AND event_id = ?",
                                        (t_c_logo, p1_hs or p1_fl, p2_hs or p2_fl, lg, raw_eid),
                                    )
                                # Also verify that ESPN hasn't redrawn / replaced the opponent in this competition slot
                                p1_n, p2_n = _team_name(p1_m).strip(), _team_name(p2_m).strip()
                                if was_pending and p1_n and p2_n and "TBD" not in (p1_n, p2_n):
                                    if {p1_n, p2_n} != {row["home"], row["away"]}:
                                        with ledger.reason(conn, "opponent_redrawn"):
                                            conn.execute(
                                                "DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND status = 'PENDING'",
                                                (lg, raw_eid),
                                            )
                                        continue
                                if sr_found:
                                    # Sportradar already resolved state/score/kickoff; only used ESPN above for player/country logos
                                    continue
                                new_ko = comp.get("date") or ""
                                c_st = (comp.get("status") or {}).get("type") or {}
                                c_tv = 1 if (comp.get("timeValid") is not False and str(c_st.get("shortDetail") or "").upper() != "TBD" and not new_ko.endswith("T04:00Z")) else 0
                                if was_pending and new_ko and (new_ko != row["kickoff"] or c_tv != int(row_t_valid)):
                                    # Keep SofaScore's resolved start_utc if ESPN is still at T04:00Z placeholder
                                    ko_to_save = row["kickoff"] if (not c_tv and new_ko.endswith("T04:00Z") and not row["kickoff"].endswith("T04:00Z")) else new_ko
                                    conn.execute(
                                        "UPDATE paper_bets SET kickoff = ?, time_valid = ?, updated_at = ? WHERE league = ? AND event_id = ? AND status = 'PENDING'",
                                        (ko_to_save, c_tv, now_iso, lg, raw_eid),
                                    )
                                if c_st.get("completed"):
                                    p1, p2 = _competitor(comp, "home"), _competitor(comp, "away")
                                    if p1 and p2:
                                        if p1.get("winner") or p2.get("winner"):
                                            outcome = "H" if p1.get("winner") else "A"
                                        t_sc = _format_tennis_comp_score(p1, p2, comp)
                                        if t_sc:
                                            score_str = t_sc
                                elif c_st.get("state") == "in" and was_pending:
                                    p1, p2 = _competitor(comp, "home"), _competitor(comp, "away")
                                    if p1 and p2:
                                        t_sc = _format_tennis_comp_score(p1, p2, comp) or "0-0"
                                        st_det = str(c_st.get("shortDetail") or "LIVE").strip()
                                        l_sc = f"{t_sc} [{st_det}]" if st_det not in t_sc else t_sc
                                        head_part = t_sc.split("(", 1)[0].strip()
                                        s1_v, s2_v = (int(x) for x in head_part.split("-", 1)) if "-" in head_part and head_part.replace("-", "").isdigit() else (0, 0)
                                        if s1_v == s2_v and "(" in t_sc:
                                            last_set = t_sc.split("(", 1)[1].split(")", 1)[0].split(",")[-1].strip()
                                            if "-" in last_set:
                                                try:
                                                    s1_v, s2_v = (int(x) for x in last_set.split("-", 1))
                                                except Exception:
                                                    pass
                                        if (side == "H" and s1_v > s2_v) or (side == "A" and s2_v > s1_v):
                                            l_pnl = round(float(row["logged_best_odds"]) - 1.0, 2)
                                        elif s1_v == s2_v:
                                            l_pnl = 0.0
                                        else:
                                            l_pnl = -1.0
                                        t_mom_json = json.dumps(
                                            _evaluate_inplay_tennis_momentum(
                                                t_sc=t_sc,
                                                side=side,
                                                win_prob=float(row["composite_score"] or 0.72),
                                                factor_json=str(row["factor_breakdown_json"] or "{}"),
                                                live_status_desc=st_det,
                                                prev_mom_json=str(row["live_momentum_json"] or ""),
                                            )
                                        )
                                        conn.execute(
                                            "UPDATE paper_bets SET is_live = 1, live_score = ?, live_pnl = ?, live_momentum_json = ?, updated_at = ? WHERE league = ? AND event_id = ? AND status = 'PENDING'",
                                            (l_sc, l_pnl, t_mom_json, now_iso, lg, raw_eid),
                                        )
                                elif c_st.get("state") == "pre" and was_pending and row["kickoff"] <= now_iso and not sr_found:
                                    # Last-resort fallback to SofaScore live score ONLY when neither Sportradar nor ESPN has live state
                                    sf_live = _fetch_sofascore_tennis_live_state(row["home"], row["away"])
                                    if sf_live.get("state") == "post" and sf_live.get("outcome") in ("H", "A"):
                                        outcome = sf_live["outcome"]
                                        score_str = sf_live.get("score_str")
                                    elif sf_live.get("state") == "in":
                                        t_sc = sf_live.get("score_str") or "0-0"
                                        st_det = str(sf_live.get("status_desc") or "LIVE")
                                        l_sc = f"{t_sc} [{st_det}]" if st_det not in t_sc else t_sc
                                        head_part = t_sc.split("(", 1)[0].strip()
                                        s1_v, s2_v = (int(x) for x in head_part.split("-", 1)) if "-" in head_part and head_part.replace("-", "").isdigit() else (0, 0)
                                        if s1_v == s2_v and "(" in t_sc:
                                            last_set = t_sc.split("(", 1)[1].split(")", 1)[0].split(",")[-1].strip()
                                            if "-" in last_set:
                                                try:
                                                    s1_v, s2_v = (int(x) for x in last_set.split("-", 1))
                                                except Exception:
                                                    pass
                                        if (side == "H" and s1_v > s2_v) or (side == "A" and s2_v > s1_v):
                                            l_pnl = round(float(row["logged_best_odds"]) - 1.0, 2)
                                        elif s1_v == s2_v:
                                            l_pnl = 0.0
                                        else:
                                            l_pnl = -1.0
                                        t_mom_json = json.dumps(
                                            _evaluate_inplay_tennis_momentum(
                                                t_sc=t_sc,
                                                side=side,
                                                win_prob=float(row["composite_score"] or 0.72),
                                                factor_json=str(row["factor_breakdown_json"] or "{}"),
                                                live_status_desc=st_det,
                                                prev_mom_json=str(row["live_momentum_json"] or ""),
                                            )
                                        )
                                        conn.execute(
                                            "UPDATE paper_bets SET is_live = 1, live_score = ?, live_pnl = ?, live_momentum_json = ?, updated_at = ? WHERE league = ? AND event_id = ? AND status = 'PENDING'",
                                            (l_sc, l_pnl, t_mom_json, now_iso, lg, raw_eid),
                                        )

        if outcome in ("H", "D", "A"):
            final_sc = score_str or row["settled_score"] or ""
            hs_g: int | None = None
            as_g: int | None = None
            if m_row and m_row["home_score"] is not None and m_row["away_score"] is not None:
                hs_g, as_g = int(m_row["home_score"]), int(m_row["away_score"])
            elif final_sc:
                head_sc = final_sc.split("(", 1)[0].strip()
                if "-" in head_sc:
                    p_hs, p_as = [x.strip() for x in head_sc.split("-", 1)]
                    if p_hs.isdigit() and p_as.isdigit():
                        hs_g, as_g = int(p_hs), int(p_as)

            side_up = str(side or "").upper()
            is_push = False
            if side_up in ("H", "A", "D"):
                won = outcome == side_up
            elif side_up == "DC_1X":
                won = outcome in ("H", "D")
            elif side_up == "DC_X2":
                won = outcome in ("A", "D")
            elif side_up in ("DC_OVER_1_5_H", "DC_OVER_1_5_A"):
                if hs_g is None or as_g is None:
                    continue
                dc_ok = outcome in (("H", "D") if side_up.endswith("_H") else ("A", "D"))
                won = dc_ok and (hs_g + as_g) >= 2
            elif side_up in ("WIN_OVER_1_5_H", "WIN_OVER_1_5_A"):
                if hs_g is None or as_g is None:
                    continue
                t_side_w = "H" if side_up.endswith("_H") else "A"
                won = (outcome == t_side_w) and (hs_g + as_g) >= 2
            elif side_up in ("WIN_TO_NIL_H", "WIN_TO_NIL_A"):
                if hs_g is None or as_g is None:
                    continue
                won = (hs_g >= 1 and as_g == 0) if side_up.endswith("_H") else (as_g >= 1 and hs_g == 0)
            elif side_up == "DNB_H":
                if outcome == "D":
                    won = False
                    is_push = True
                else:
                    won = outcome == "H"
            elif side_up == "DNB_A":
                if outcome == "D":
                    won = False
                    is_push = True
                else:
                    won = outcome == "A"
            elif side_up in ("BTTS_YES", "BTTS_NO"):
                if hs_g is None or as_g is None:
                    continue
                both_scored = (hs_g >= 1 and as_g >= 1)
                won = both_scored if side_up == "BTTS_YES" else (not both_scored)
            elif side_up in ("HT_OVER_0_5", "2H_OVER_0_5"):
                if hs_g is None or as_g is None:
                    continue
                if "(" in final_sc:
                    ht_part = final_sc.split("(", 1)[1].split(")", 1)[0].split(",")[0].strip()
                    if "-" in ht_part:
                        h1_s, a1_s = ht_part.split("-", 1)
                        if h1_s.strip().isdigit() and a1_s.strip().isdigit():
                            ht_tot = int(h1_s.strip()) + int(a1_s.strip())
                            if side_up == "HT_OVER_0_5":
                                won = ht_tot >= 1
                            else:
                                won = ((hs_g + as_g) - ht_tot) >= 1
                        else:
                            continue
                    else:
                        continue
                elif (hs_g + as_g) == 0:
                    won = False
                else:
                    continue
            elif side_up.startswith("TEAM_OVER_1_5_"):
                if hs_g is None or as_g is None:
                    continue
                my_g = hs_g if side_up.endswith("_H") else as_g
                won = my_g >= 2
            elif side_up in ("OVER_2_5", "OVER_1_5", "UNDER_2_5") or side_up.startswith(("OVER_GOALS_", "UNDER_GOALS_", "OVER_POINTS_", "UNDER_POINTS_")):
                if hs_g is None or as_g is None:
                    continue
                tot_g = hs_g + as_g
                if side_up == "OVER_2_5":
                    won = tot_g >= 3
                elif side_up == "OVER_1_5":
                    won = tot_g >= 2
                elif side_up == "UNDER_2_5":
                    won = tot_g <= 2
                elif side_up.startswith(("OVER_GOALS_", "OVER_POINTS_")):
                    try:
                        ln_v = float(side_up.replace("OVER_GOALS_", "").replace("OVER_POINTS_", ""))
                        if abs(tot_g - ln_v) < 1e-6:
                            won = False
                            is_push = True
                        else:
                            won = tot_g > ln_v
                    except Exception:
                        won = False
                else:
                    try:
                        ln_v = float(side_up.replace("UNDER_GOALS_", "").replace("UNDER_POINTS_", ""))
                        if abs(tot_g - ln_v) < 1e-6:
                            won = False
                            is_push = True
                        else:
                            won = tot_g < ln_v
                    except Exception:
                        won = False
            elif side_up.startswith(("ASIAN_HCAP_M1.0_",)):
                if hs_g is None or as_g is None:
                    continue
                t_side_c = "H" if side_up.endswith("_H") else "A"
                margin_pick = (hs_g - as_g) if t_side_c == "H" else (as_g - hs_g)
                if margin_pick == 1:
                    won = False
                    is_push = True
                else:
                    won = margin_pick >= 2
            elif side_up.startswith(("SPREAD_M2.5_", "SPREAD_P7.5_", "PUCKLINE_P1.5_")):
                if hs_g is None or as_g is None:
                    continue
                t_side_c = "H" if side_up.endswith("_H") else "A"
                margin_pick = (hs_g - as_g) if t_side_c == "H" else (as_g - hs_g)
                if side_up.startswith("SPREAD_M2.5_"):
                    won = margin_pick >= 3
                elif side_up.startswith("SPREAD_P7.5_"):
                    won = margin_pick >= -7
                else:
                    won = margin_pick >= -1
            elif side_up in ("PLUS15_H", "PLUS15_A"):
                t_side_c = "H" if side_up.endswith("_H") else "A"
                if outcome == t_side_c:
                    won = True
                elif hs_g is not None and as_g is not None:
                    my_s_g = hs_g if t_side_c == "H" else as_g
                    op_s_g = as_g if t_side_c == "H" else hs_g
                    won = (my_s_g + 1.5) > op_s_g
                else:
                    won = False
            elif side_up in ("MINUS15_H", "MINUS15_A"):
                if hs_g is None or as_g is None:
                    continue
                t_side_c = "H" if side_up.endswith("_H") else "A"
                my_s_g = hs_g if t_side_c == "H" else as_g
                op_s_g = as_g if t_side_c == "H" else hs_g
                won = (my_s_g - 1.5) > op_s_g
            elif side_up in ("SETS20_H", "SETS20_A"):
                if hs_g is None or as_g is None:
                    continue
                won = (hs_g == 2 and as_g == 0) if side_up.endswith("_H") else (hs_g == 0 and as_g == 2)
            elif side_up == "UNDER_2_5_SETS":
                if hs_g is None or as_g is None:
                    continue
                won = (hs_g + as_g) == 2
            elif side_up.startswith(("GAMES_HCAP_M3.5_", "GAMES_HCAP_M4.5_", "DOG_GAMES_P4.5_")):
                if "(" not in final_sc:
                    continue
                t_side_c = "H" if side_up.endswith("_H") else "A"
                games_part = final_sc.split("(", 1)[1].split(")", 1)[0]
                h_gms = a_gms = 0
                for sp_s in games_part.split(","):
                    sp_c = sp_s.replace("Ret.", "").strip()
                    if "-" in sp_c:
                        ga_s, gb_s = sp_c.split("-", 1)
                        if ga_s.strip().isdigit() and gb_s.strip().isdigit():
                            h_gms += int(ga_s.strip())
                            a_gms += int(gb_s.strip())
                if (h_gms + a_gms) <= 0:
                    continue
                margin_g = (h_gms - a_gms) if t_side_c == "H" else (a_gms - h_gms)
                if side_up.startswith("GAMES_HCAP_M3.5_"):
                    won = margin_g >= 4
                elif side_up.startswith("GAMES_HCAP_M4.5_"):
                    won = margin_g >= 5
                else:
                    won = margin_g >= -4
            elif side_up.startswith(("UNDER_GAMES_", "OVER_GAMES_")):
                if "(" not in final_sc:
                    continue
                games_part = final_sc.split("(", 1)[1].split(")", 1)[0]
                tot_gms = 0
                for sp_s in games_part.split(","):
                    sp_c = sp_s.replace("Ret.", "").strip()
                    if "-" in sp_c:
                        ga_s, gb_s = sp_c.split("-", 1)
                        if ga_s.strip().isdigit() and gb_s.strip().isdigit():
                            tot_gms += int(ga_s.strip()) + int(gb_s.strip())
                if tot_gms <= 0:
                    continue
                try:
                    is_un_g = side_up.startswith("UNDER_GAMES_")
                    g_ln = float(side_up.replace("UNDER_GAMES_", "").replace("OVER_GAMES_", ""))
                    won = (tot_gms < g_ln) if is_un_g else (tot_gms > g_ln)
                except Exception:
                    continue
            elif side_up in ("CORNERS_OVER_8_5", "CORNERS_OVER_9_5", "CORNERS_UNDER_10_5", "CARDS_OVER_3_5", "CARDS_UNDER_4_5") or side_up.startswith("TEAM_CORNERS_O4.5_"):
                if sp != "soccer":
                    continue
                if not sd:
                    sd = _fetch_live_json(f"{BASE}/{sp}/{lg.lower()}/summary?event={eid}") or {}
                if not sd:
                    continue
                det_sc = _extract_soccer_details(lg, eid, row["kickoff"], sd)
                if side_up == "CORNERS_OVER_8_5":
                    if det_sc[30] is None or det_sc[31] is None:
                        continue
                    won = (float(det_sc[30]) + float(det_sc[31])) >= 9.0
                elif side_up == "CORNERS_OVER_9_5":
                    if det_sc[30] is None or det_sc[31] is None:
                        continue
                    won = (float(det_sc[30]) + float(det_sc[31])) >= 10.0
                elif side_up == "CORNERS_UNDER_10_5":
                    if det_sc[30] is None or det_sc[31] is None:
                        continue
                    won = (float(det_sc[30]) + float(det_sc[31])) <= 10.0
                elif side_up.startswith("TEAM_CORNERS_O4.5_"):
                    if det_sc[30] is None or det_sc[31] is None:
                        continue
                    my_c = float(det_sc[30]) if side_up.endswith("_H") else float(det_sc[31])
                    won = my_c >= 5.0
                elif side_up == "CARDS_UNDER_4_5":
                    if det_sc[36] is None or det_sc[37] is None:
                        continue
                    tot_cards = float(det_sc[36] or 0) + float(det_sc[37] or 0) + float(det_sc[38] or 0) + float(det_sc[39] or 0)
                    won = tot_cards <= 4.0
                else:
                    if det_sc[36] is None or det_sc[37] is None:
                        continue
                    tot_cards = float(det_sc[36] or 0) + float(det_sc[37] or 0) + float(det_sc[38] or 0) + float(det_sc[39] or 0)
                    won = tot_cards >= 4.0
            elif side_up.startswith(("OVER_TDS_", "TEAM_TDS_O", "OVER_FGS_")):
                sd_nfl = sd if (sp == "football" and sd) else _fetch_live_json(f"{BASE}/football/nfl/summary?event={eid}")
                sp_list = (sd_nfl or {}).get("scoringPlays") or []
                if not sp_list:
                    continue
                h_tds = a_tds = tot_fgs = 0
                for pl in sp_list:
                    t_ab = str(((pl.get("type") or {}).get("abbreviation")) or "").upper()
                    t_tx = str(((pl.get("type") or {}).get("text")) or "").lower()
                    tm_dn = str(((pl.get("team") or {}).get("displayName")) or "")
                    is_h_pl = bool(tm_dn and tm_dn in row["home"])
                    if t_ab == "TD" or "touchdown" in t_tx:
                        if is_h_pl:
                            h_tds += 1
                        else:
                            a_tds += 1
                    elif t_ab == "FG" or "field goal" in t_tx:
                        tot_fgs += 1
                if side_up.startswith("OVER_TDS_"):
                    td_ln = float(side_up.replace("OVER_TDS_", ""))
                    won = (h_tds + a_tds) > td_ln
                elif side_up.startswith("TEAM_TDS_O"):
                    t_side_c = "H" if side_up.endswith("_H") else "A"
                    my_tds = h_tds if t_side_c == "H" else a_tds
                    won = my_tds >= 3
                else:
                    fg_ln = float(side_up.replace("OVER_FGS_", ""))
                    won = tot_fgs > fg_ln
            else:
                continue

            if is_push:
                pnl_best = 0.0
                pnl_pri = 0.0
            else:
                pnl_best = (row["logged_best_odds"] - 1.0) if won else -1.0
                pnl_pri = (row["logged_primary_odds"] - 1.0) if won else -1.0
            esc_hit = _check_exact_score_hit(row["exact_score_pred"], final_sc)
            conn.execute(
                """
                UPDATE paper_bets
                SET status = 'SETTLED', is_live = 0, live_score = NULL, live_pnl = NULL,
                    settled_outcome = ?, settled_score = COALESCE(?, settled_score),
                    exact_score_hit = COALESCE(?, exact_score_hit),
                    pnl_best = ?, pnl_primary = ?, updated_at = ?
                WHERE league = ? AND event_id = ?
                """,
                (outcome, score_str, esc_hit, pnl_best, pnl_pri, now_iso, lg, raw_eid),
            )
            if was_pending:
                settled_count += 1

    conn.commit()
    conn.close()
    try:
        settle_pending_paper_combos(db_path)
    except Exception:
        pass
    return settled_count


def _evaluate_us_sport_injuries_and_news(
    summary: dict[str, Any],
    home: str,
    away: str,
    side: str,
) -> dict[str, Any]:
    """Evaluate ESPN structured `injuries` roster statuses (`Out`, `IR`, `Doubtful`, `Suspension`) for NBA/NHL/NFL/MLB."""
    backed_team = home if side == "H" else away
    opp_team = away if side == "H" else home
    backed_out_count = 0
    opp_out_count = 0
    backed_out_names: list[str] = []

    for team_inj in summary.get("injuries") or []:
        t_name = ((team_inj.get("team") or {}).get("displayName") or "").strip()
        is_backed = backed_team.lower() in t_name.lower() or t_name.lower() in backed_team.lower()
        is_opp = opp_team.lower() in t_name.lower() or t_name.lower() in opp_team.lower()
        for inj in team_inj.get("injuries") or []:
            st = str(inj.get("status") or "").lower()
            if st in ("out", "injured reserve", "ir", "suspension", "doubtful"):
                ath_name = ((inj.get("athlete") or {}).get("displayName") or "").strip()
                if is_backed:
                    backed_out_count += 1
                    if ath_name and len(backed_out_names) < 4:
                        backed_out_names.append(f"{ath_name} ({inj.get('status')})")
                elif is_opp:
                    opp_out_count += 1

    vetoed = (backed_out_count - opp_out_count) >= 5
    return {
        "backend": "structured_injuries",
        "net_edge_for_pick": 0.0,
        "backed_out_count": backed_out_count,
        "opp_out_count": opp_out_count,
        "backed_out_players": backed_out_names,
        "headlines": [],
        "vetoed": vetoed,
    }


def scan_upcoming_other_sports(
    db_path: Path,
    days_ahead: int = 4,
    start_date: datetime | None = None,
    min_prob: float = 0.58,
) -> list[dict[str, Any]]:
    """Build 7-Factor Boxscore + Rest/B2B + Rebound Composite & Elo ratings for NBA, NHL, NFL, MLB and score upcoming games."""
    conn = _open_db(db_path)
    conn.row_factory = sqlite3.Row
    rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT m.*,
                   d.home_sot, d.away_sot, d.home_shots, d.away_shots,
                   d.home_corners, d.away_corners, d.home_fouls, d.away_fouls
            FROM matches m
            LEFT JOIN match_details d ON m.league = d.league AND m.event_id = d.event_id
            WHERE m.sport IN ('basketball', 'volleyball', 'hockey', 'football', 'baseball', 'handball', 'darts', 'table_tennis', 'snooker', 'mma', 'curling')
                  AND m.outcome IS NOT NULL AND m.home_score IS NOT NULL
            ORDER BY m.kickoff
            """
        ).fetchall()
    ]
    conn.close()

    elo_by_lg: dict[str, Elo] = {}
    box_hist: dict[tuple[str, str], deque] = defaultdict(lambda: deque(maxlen=6))
    fav_hist: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])  # [n, wins, exp_sum]
    last_dt: dict[tuple[str, str], datetime] = {}
    hist_feats_by_lg: dict[str, list[list[float]]] = defaultdict(list)
    sport_home_adv = {"nba": 45.0, "wnba": 40.0, "ncaam": 55.0, "ncaaw": 50.0, "nbl": 45.0, "fiba": 30.0, "wvolleyball": 35.0, "mvolleyball": 35.0, "nhl": 25.0, "nfl": 40.0, "mlb": 20.0}
    margin_scale = {"nba": 12.0, "wnba": 11.0, "ncaam": 11.5, "ncaaw": 12.0, "nbl": 11.0, "fiba": 11.5, "wvolleyball": 1.5, "mvolleyball": 1.5, "nhl": 2.5, "nfl": 14.0, "mlb": 3.5}

    for r in rows:
        lg = r["league"]
        el = elo_by_lg.setdefault(lg, Elo(k=20.0, home_adv=sport_home_adv.get(lg, 30.0)))
        hk, ak = (lg, r["home"]), (lg, r["away"])
        if r["odds_home"] and r["odds_away"] and r["odds_home"] > 1.01 and r["odds_away"] > 1.01:
            ih_f, ia_f = 1.0 / r["odds_home"], 1.0 / r["odds_away"]
            ph_f = ih_f / (ih_f + ia_f)
            if ph_f >= 0.54 and r["odds_home"] <= 1.85:
                fh = fav_hist[hk]
                fh[0] += 1.0
                fh[1] += 1.0 if r["outcome"] == "H" else 0.0
                fh[2] += ph_f
            elif (1.0 - ph_f) >= 0.54 and r["odds_away"] <= 1.85:
                fa = fav_hist[ak]
                fa[0] += 1.0
                fa[1] += 1.0 if r["outcome"] == "A" else 0.0
                fa[2] += 1.0 - ph_f
        dt = datetime.fromisoformat(r["kickoff"].replace("Z", "+00:00"))
        rh = min((dt - last_dt[hk]).days, 10) if hk in last_dt else 4
        ra = min((dt - last_dt[ak]).days, 10) if ak in last_dt else 4
        b2b_adv = (1.0 if ra <= 1 else 0.0) - (1.0 if rh <= 1 else 0.0)
        rest_adv = b2b_adv if (rh >= 2 and ra >= 2) else ((rh - ra) / 3.0 + b2b_adv)

        oh_dq, oa_dq = box_hist[hk], box_hist[ak]
        if len(oh_dq) >= 3 and len(oa_dq) >= 3 and r["odds_home"] and r["odds_away"]:
            ih, ia = 1.0 / r["odds_home"], 1.0 / r["odds_away"]
            ph = ih / (ih + ia)
            d_sot = float(np.mean([x["sot_d"] for x in oh_dq]) - np.mean([x["sot_d"] for x in oa_dq]))
            d_sh = float(np.mean([x["sh_d"] for x in oh_dq]) - np.mean([x["sh_d"] for x in oa_dq]))
            d_co = float(np.mean([x["co_d"] for x in oh_dq]) - np.mean([x["co_d"] for x in oa_dq]))
            d_fo = float(np.mean([x["fo_d"] for x in oh_dq]) - np.mean([x["fo_d"] for x in oa_dq]))
            d_sm = float(np.mean([x["s_m"] for x in oh_dq]) - np.mean([x["s_m"] for x in oa_dq]))
            for side in ("H", "A"):
                sgn = 1.0 if side == "H" else -1.0
                p_m = ph if side == "H" else (1.0 - ph)
                sot_f = sgn * d_sot
                sm_neg = max(0.0, -sgn * d_sm)
                hist_feats_by_lg[lg].append([
                    p_m, sot_f, sgn * d_sh, sgn * d_co, -sgn * d_fo, sgn * rest_adv, max(0.0, sot_f) * sm_neg
                ])

        last_dt[hk] = last_dt[ak] = dt
        sc = 1.0 if r["outcome"] == "H" else (0.0 if r["outcome"] == "A" else 0.5)
        el.update(r["home"], r["away"], sc)
        if r["home_sot"] is not None and r["away_sot"] is not None:
            m_act = float(r["home_score"] - r["away_score"]) / margin_scale.get(lg, 5.0)
            if r["odds_home"] and r["odds_away"]:
                ih, ia = 1.0 / r["odds_home"], 1.0 / r["odds_away"]
                pdiff = (ih - ia) / (ih + ia)
            else:
                pdiff = 0.0
            s_m = m_act - pdiff
            sot_d = float(r["home_sot"] - r["away_sot"])
            sh_d = float((r["home_shots"] or 0) - (r["away_shots"] or 0))
            co_d = float((r["home_corners"] or 0) - (r["away_corners"] or 0))
            fo_d = float((r["home_fouls"] or 0) - (r["away_fouls"] or 0))
            hs_f = float(r["home_score"])
            as_f = float(r["away_score"])
            box_hist[hk].append({
                "sot_d": sot_d, "sh_d": sh_d, "co_d": co_d, "fo_d": fo_d, "s_m": s_m,
                "won": 1.0 if r["outcome"] == "H" else 0.0, "gf": hs_f, "ga": as_f,
                "sot_for": float(r["home_sot"] or 0.0), "sot_ag": float(r["away_sot"] or 0.0),
                "sh_for": float(r["home_shots"] or 0.0), "sh_ag": float(r["away_shots"] or 0.0),
            })
            box_hist[ak].append({
                "sot_d": -sot_d, "sh_d": -sh_d, "co_d": -co_d, "fo_d": -fo_d, "s_m": -s_m,
                "won": 1.0 if r["outcome"] == "A" else 0.0, "gf": as_f, "ga": hs_f,
                "sot_for": float(r["away_sot"] or 0.0), "sot_ag": float(r["home_sot"] or 0.0),
                "sh_for": float(r["away_shots"] or 0.0), "sh_ag": float(r["home_shots"] or 0.0),
            })

    scalers_by_lg = {
        lg: StandardScaler().fit(np.array(feats))
        for lg, feats in hist_feats_by_lg.items()
        if len(feats) >= 20
    }

    base_dt = start_date or datetime.now(timezone.utc)
    ymd_list = [(base_dt + timedelta(days=offset)).strftime("%Y%m%d") for offset in range(days_ahead + 1)]
    picks: list[dict[str, Any]] = []

    other_sb_urls = [
        f"{BASE}/{lg_obj.sport}/{lg_obj.league}/scoreboard?dates={ymd}&limit=100"
        for lg_obj in OTHER_LEAGUES
        for ymd in ymd_list
    ]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_fetch_live_json, other_sb_urls))

    # Also pre-warm all summary?event={eid} URLs for upcoming US/Other sports fixtures in parallel
    # (Skip NCAA Volleyball which has 0 bookmaker odds on ESPN and ~300 games/weekend)
    other_sum_urls: list[str] = []
    for lg_obj in OTHER_LEAGUES:
        if lg_obj.key in ("wvolleyball", "mvolleyball"):
            continue
        for ymd in ymd_list:
            board = _fetch_live_json(f"{BASE}/{lg_obj.sport}/{lg_obj.league}/scoreboard?dates={ymd}&limit=100")
            for ev in board.get("events") or []:
                eid = str(ev.get("id") or "")
                st_state = ((ev.get("status") or {}).get("type") or {}).get("state")
                if eid and st_state == "pre":
                    other_sum_urls.append(f"{BASE}/{lg_obj.sport}/{lg_obj.league}/summary?event={eid}")
    if other_sum_urls:
        with ThreadPoolExecutor(max_workers=12) as pool:
            list(pool.map(_fetch_live_json, other_sum_urls))

    disabled_sports = _load_disabled_sports(db_path)

    for lg_obj in OTHER_LEAGUES:
        if lg_obj.key in ("wvolleyball", "mvolleyball"):
            continue
        if lg_obj.sport.lower() in disabled_sports or lg_obj.key.lower() in disabled_sports:
            continue
        lg = lg_obj.key
        el = elo_by_lg.setdefault(lg, Elo(k=20.0, home_adv=sport_home_adv.get(lg, 30.0)))
        seen_eids: set[str] = set()
        for ymd in ymd_list:
            sb_url = f"{BASE}/{lg_obj.sport}/{lg_obj.league}/scoreboard?dates={ymd}&limit=100"
            board = _fetch_live_json(sb_url)
            for ev in board.get("events") or []:
                eid = str(ev.get("id") or "")
                if not eid or eid in seen_eids:
                    continue
                seen_eids.add(eid)
                if ((ev.get("status") or {}).get("type") or {}).get("state") != "pre":
                    continue
                comp = (ev.get("competitions") or [{}])[0]
                h_c, a_c = _competitor(comp, "home"), _competitor(comp, "away")
                if not h_c or not a_c:
                    continue
                home, away = _team_name(h_c).strip(), _team_name(a_c).strip()
                if not home or not away:
                    continue
                ko = ev.get("date") or ""
                ev_st_type = (ev.get("status") or {}).get("type") or {}
                ev_time_valid = bool(
                    comp.get("timeValid") is not False
                    and str(ev_st_type.get("shortDetail") or "").upper() != "TBD"
                )
                dt = datetime.fromisoformat(ko.replace("Z", "+00:00"))
                s_url = f"{BASE}/{lg_obj.sport}/{lg_obj.league}/summary?event={eid}"
                summary = _fetch_live_json(s_url)
                # For 2-way US sports (NHL, NBA, NFL, MLB, Volleyball), use true 2-way Moneyline odds (never overwrite with 3-way regulation 1X2!)
                espn_pr = _two_way_team_odds(summary, lg_obj.sport)
                prices: dict[str, Any] = {
                    "odds_home": espn_pr.get("odds_home"),
                    "odds_away": espn_pr.get("odds_away"),
                    "line_total": espn_pr.get("line_total"),
                }
                try:
                    from .sportradar_statshub import lookup_sportradar_daily_odds

                    sr_pr = lookup_sportradar_daily_odds(home, away, sport=lg_obj.sport, date_ymd=ko[:10])
                    if sr_pr.get("odds_home") and sr_pr.get("odds_away") and not sr_pr.get("odds_draw"):
                        sr_oh, sr_oa = float(sr_pr["odds_home"]), float(sr_pr["odds_away"])
                        es_oh, es_oa = float(prices["odds_home"] or 0.0), float(prices["odds_away"] or 0.0)
                        if es_oh > 1.01 and es_oa > 1.01:
                            # Guard against reversed/mismatched Sportradar fixture odds (e.g. NCAAW Ohio State 1.02 vs 7.80):
                            # only merge when both feeds agree on favorite side (or near-even) and prices are within 38%.
                            same_fav = ((es_oh <= es_oa) == (sr_oh <= sr_oa)) or (min(es_oh, es_oa) >= 1.80)
                            ratio_ok = (0.72 <= (sr_oh / es_oh) <= 1.38) and (0.72 <= (sr_oa / es_oa) <= 1.38)
                            if same_fav and ratio_ok:
                                prices["odds_home"] = max(es_oh, sr_oh)
                                prices["odds_away"] = max(es_oa, sr_oa)
                        else:
                            prices["odds_home"] = sr_oh
                            prices["odds_away"] = sr_oa
                    if sr_pr.get("line_total") and not prices["line_total"]:
                        prices["line_total"] = sr_pr.get("line_total")
                except Exception:
                    pass
                if not (prices["odds_home"] and prices["odds_away"]):
                    continue
                oh, oa = prices["odds_home"], prices["odds_away"]
                ih, ia = 1.0 / oh, 1.0 / oa
                p_mkt_h = ih / (ih + ia)
                p_elo_h = el.p_home_win_or_draw_free(home, away)

                hk, ak = (lg, home), (lg, away)
                rh = min((dt - last_dt[hk]).days, 10) if hk in last_dt else 4
                ra = min((dt - last_dt[ak]).days, 10) if ak in last_dt else 4
                b2b_adv = (1.0 if ra <= 1 else 0.0) - (1.0 if rh <= 1 else 0.0)
                rest_adv = b2b_adv if (rh >= 2 and ra >= 2) else ((rh - ra) / 3.0 + b2b_adv)

                oh_dq, oa_dq = box_hist.get(hk), box_hist.get(ak)
                comp_score = 0.0
                sot_f = 0.0
                vol_f = 0.0
                co_f = 0.0
                tov_f = 0.0
                if oh_dq and oa_dq and len(oh_dq) >= 2 and len(oa_dq) >= 2 and lg in scalers_by_lg:
                    d_sot = float(np.mean([x["sot_d"] for x in oh_dq]) - np.mean([x["sot_d"] for x in oa_dq]))
                    d_sh = float(np.mean([x["sh_d"] for x in oh_dq]) - np.mean([x["sh_d"] for x in oa_dq]))
                    d_co = float(np.mean([x["co_d"] for x in oh_dq]) - np.mean([x["co_d"] for x in oa_dq]))
                    d_fo = float(np.mean([x["fo_d"] for x in oh_dq]) - np.mean([x["fo_d"] for x in oa_dq]))
                    d_sm = float(np.mean([x["s_m"] for x in oh_dq]) - np.mean([x["s_m"] for x in oa_dq]))
                    sgn = 1.0 if p_mkt_h >= 0.5 else -1.0
                    p_m = p_mkt_h if sgn > 0 else (1.0 - p_mkt_h)
                    sot_f = sgn * d_sot
                    vol_f = sgn * d_sh
                    co_f = sgn * d_co
                    tov_f = -sgn * d_fo
                    sm_neg = max(0.0, -sgn * d_sm)
                    f_vec = [p_m, sot_f, vol_f, co_f, tov_f, sgn * rest_adv, max(0.0, sot_f) * sm_neg]
                    comp_score = float(np.tanh(scalers_by_lg[lg].transform([f_vec])[0]).mean())

                side = "H" if p_mkt_h >= 0.5 else "A"
                sgn_pick = 1.0 if side == "H" else -1.0
                rest_for_pick = sgn_pick * rest_adv
                pick_rest_days = rh if side == "H" else ra
                opp_rest_days = ra if side == "H" else rh
                eff_rest_for_pick = rest_for_pick
                p_mkt = p_mkt_h if side == "H" else (1.0 - p_mkt_h)
                p_elo = p_elo_h if side == "H" else (1.0 - p_elo_h)
                if comp_score > 0.0 and p_elo >= 0.54:
                    elo_bonus = 0.12 * (p_elo - 0.55)
                    p_mod = min(max(p_mkt + 0.08 * comp_score + elo_bonus, 0.05), 0.94, p_mkt + 0.06)
                else:
                    p_mod = min(max(0.75 * p_mkt + 0.15 * p_elo + 0.10 * (0.5 + 0.35 * comp_score), 0.05), 0.95, p_mkt + 0.06)
                odds_pick = oh if side == "H" else oa
                pick_dq = oh_dq if side == "H" else oa_dq
                opp_dq = oa_dq if side == "H" else oh_dq
                pick_win_rate_5 = (
                    float(np.mean([x["won"] for x in list(pick_dq)[-5:]]))
                    if pick_dq and len(pick_dq) >= 3 and "won" in pick_dq[0]
                    else None
                )
                pick_ga_5 = (
                    float(np.mean([x["ga"] for x in list(pick_dq)[-5:]]))
                    if pick_dq and len(pick_dq) >= 3 and "ga" in pick_dq[0]
                    else None
                )
                pick_goal_diff = (
                    float(np.mean([x["gf"] - x["ga"] for x in pick_dq]))
                    if pick_dq and len(pick_dq) >= 3 and "gf" in pick_dq[0]
                    else None
                )
                pick_last_margin = (
                    float(list(pick_dq)[-1]["gf"] - list(pick_dq)[-1]["ga"])
                    if pick_dq and len(pick_dq) >= 1 and "gf" in pick_dq[0]
                    else None
                )
                opp_win_rate_3 = (
                    float(np.mean([x["won"] for x in list(opp_dq)[-3:]]))
                    if opp_dq and len(opp_dq) >= 3 and "won" in opp_dq[0]
                    else None
                )
                opp_ga_3 = (
                    float(np.mean([x["ga"] for x in list(opp_dq)[-3:]]))
                    if opp_dq and len(opp_dq) >= 3 and "ga" in opp_dq[0]
                    else None
                )
                opp_last_margin = (
                    float(list(opp_dq)[-1]["gf"] - list(opp_dq)[-1]["ga"])
                    if opp_dq and len(opp_dq) >= 1 and "gf" in opp_dq[0]
                    else None
                )
                opp_goal_diff = (
                    float(np.mean([x["gf"] - x["ga"] for x in opp_dq]))
                    if opp_dq and len(opp_dq) >= 3 and "gf" in opp_dq[0]
                    else None
                )
                from .sport_models import (
                    evaluate_mlb_secondary_markets,
                    evaluate_nba_secondary_markets,
                    evaluate_nfl_secondary_markets,
                    evaluate_nhl_totals_market,
                    evaluate_paper_tiger_fade,
                    route_major_league_gate,
                )

                sec_opps_us: list[dict[str, Any]] = []
                if oh_dq and oa_dq and len(oh_dq) >= 3 and len(oa_dq) >= 3:
                    exp_tot_g = 0.5 * (
                        float(np.mean([x["gf"] + x["ga"] for x in oh_dq]))
                        + float(np.mean([x["gf"] + x["ga"] for x in oa_dq]))
                    )
                    comb_sot_for = float(np.mean([x.get("sot_for", 28.0) for x in oh_dq])) + float(
                        np.mean([x.get("sot_for", 28.0) for x in oa_dq])
                    )
                    comb_sot_ag = float(np.mean([x.get("sot_ag", 28.0) for x in oh_dq])) + float(
                        np.mean([x.get("sot_ag", 28.0) for x in oa_dq])
                    )
                    comb_sh_for = float(np.mean([x.get("sh_for", 0.0) for x in oh_dq])) + float(
                        np.mean([x.get("sh_for", 0.0) for x in oa_dq])
                    )
                    comb_sh_ag = float(np.mean([x.get("sh_ag", 0.0) for x in oh_dq])) + float(
                        np.mean([x.get("sh_ag", 0.0) for x in oa_dq])
                    )
                    comb_ga = float(np.mean([x["ga"] for x in oh_dq])) + float(np.mean([x["ga"] for x in oa_dq]))
                    if lg == "nhl":
                        max_tm_tot = max(
                            float(np.mean([x["gf"] + x["ga"] for x in oh_dq])),
                            float(np.mean([x["gf"] + x["ga"] for x in oa_dq])),
                        )
                        max_tm_sog = max(
                            float(np.mean([x.get("sot_for", 28.0) for x in oh_dq])),
                            float(np.mean([x.get("sot_for", 28.0) for x in oa_dq])),
                        )
                        h_sh_pct_nhl = float(np.mean([x["gf"] for x in oh_dq])) / max(
                            float(np.mean([x.get("sot_for", 28.0) for x in oh_dq])), 15.0
                        )
                        a_sh_pct_nhl = float(np.mean([x["gf"] for x in oa_dq])) / max(
                            float(np.mean([x.get("sot_for", 28.0) for x in oa_dq])), 15.0
                        )
                        sec_opps_us = evaluate_nhl_totals_market(
                            home=home,
                            away=away,
                            line_total=prices.get("line_total"),
                            odds_over=espn_pr.get("odds_over"),
                            exp_total_goals=exp_tot_g,
                            combined_shots=comb_sot_for,
                            odds_under=espn_pr.get("odds_under"),
                            combined_shots_against=comb_sot_ag,
                            side=side,
                            p_mkt=p_mkt,
                            p_elo=p_elo,
                            sog_diff=sot_f,
                            vol_diff=vol_f,
                            rest_for_pick=rest_for_pick,
                            max_team_tot_goals=max_tm_tot,
                            max_team_sog_for=max_tm_sog,
                            avg_shooting_pct=0.5 * (h_sh_pct_nhl + a_sh_pct_nhl),
                            any_b2b=(rh <= 1 or ra <= 1),
                        )
                    elif lg in ("nba", "wnba", "ncaam", "ncaaw", "nbl", "fiba"):
                        sec_opps_us = evaluate_nba_secondary_markets(
                            home=home,
                            away=away,
                            side=side,
                            p_mkt=p_mkt,
                            p_elo=p_elo,
                            fg_pct_diff=sot_f,
                            rest_for_pick=rest_for_pick,
                            three_pt_diff=co_f,
                            tov_margin_diff=tov_f,
                            line_total=prices.get("line_total"),
                            open_line=espn_pr.get("open_line"),
                            odds_over=espn_pr.get("odds_over"),
                            exp_total_pts=exp_tot_g,
                        )
                    elif lg == "nfl":
                        sec_opps_us = evaluate_nfl_secondary_markets(
                            home=home,
                            away=away,
                            side=side,
                            p_mkt=p_mkt,
                            p_elo=p_elo,
                            ypp_diff=sot_f,
                            yards_diff=vol_f,
                            line_total=prices.get("line_total"),
                            odds_over=espn_pr.get("odds_over"),
                            odds_under=espn_pr.get("odds_under"),
                            comb_yards_for=comb_sh_for,
                            comb_ypp_for=comb_sot_for,
                            comb_ga_avg=comb_ga,
                            comb_yards_allowed=comb_sh_ag,
                        )
                    elif lg in ("mlb", "baseball"):
                        sec_opps_us = evaluate_mlb_secondary_markets(
                            home=home,
                            away=away,
                            side=side,
                            p_mkt=p_mkt,
                            p_elo=p_elo,
                            hits_diff=sot_f,
                            run_diff=float(pick_goal_diff or 0.0),
                            runs_allowed_5=pick_ga_5,
                            line_total=prices.get("line_total"),
                            odds_over=espn_pr.get("odds_over"),
                            odds_under=espn_pr.get("odds_under"),
                            exp_total_runs=exp_tot_g,
                            comb_hits_for=comb_sot_for,
                        )

                eff_opp_last_margin = (
                    0.0 if (opp_rest_days <= 1 and pick_rest_days >= 2) else opp_last_margin
                )
                if not route_major_league_gate(
                    league=lg,
                    p_mod=p_mod,
                    p_mkt=p_mkt,
                    p_elo=p_elo,
                    comp_score=comp_score,
                    sot_f=sot_f,
                    vol_f=vol_f,
                    rest_for_pick=eff_rest_for_pick,
                    side=side,
                    odds_pick=odds_pick,
                    min_prob=min_prob,
                    co_f=co_f,
                    tov_f=tov_f,
                    pick_win_rate_5=pick_win_rate_5,
                    pick_ga_5=pick_ga_5,
                    pick_goal_diff=pick_goal_diff,
                    pick_last_margin=pick_last_margin,
                    opp_win_rate_3=opp_win_rate_3,
                    opp_ga_3=opp_ga_3,
                    opp_last_margin=eff_opp_last_margin,
                    opp_goal_diff=opp_goal_diff,
                ):
                    # When the favorite fails the major-league gate, check if it is an Overestimated / Paper-Tiger Favorite Fade Trap!
                    fav_key = hk if side == "H" else ak
                    fh_rec = fav_hist.get(fav_key, [0.0, 0.0, 0.0])
                    fav_gap_pp = (
                        ((fh_rec[1] / fh_rec[0]) - (fh_rec[2] / fh_rec[0])) * 100.0
                        if fh_rec[0] >= 4.0
                        else 0.0
                    )
                    fav_rec_str = (
                        f"{int(fh_rec[1])}W-{int(fh_rec[0] - fh_rec[1])}L"
                        if fh_rec[0] >= 4.0
                        else ""
                    )
                    odds_dog = oa if side == "H" else oh
                    fade_opp = (
                        evaluate_paper_tiger_fade(
                            sport_slug=lg,
                            home=home,
                            away=away,
                            fav_side=side,
                            fav_odds=float(odds_pick),
                            dog_odds=float(odds_dog),
                            eff_diff_fav=float(sot_f),
                            vol_diff_fav=float(vol_f),
                            fav_gap_pp=fav_gap_pp,
                            fav_record_str=fav_rec_str,
                            fav_goal_diff=pick_goal_diff,
                            dog_goal_diff=opp_goal_diff,
                            fav_win_rate_5=pick_win_rate_5,
                            dog_win_rate_3=opp_win_rate_3,
                            dog_last_margin=opp_last_margin,
                            league=lg,
                        )
                        if oh_dq and oa_dq and len(oh_dq) >= 3 and len(oa_dq) >= 3
                        else None
                    )
                    if fade_opp:
                        fade_opp = next(iter(quotes.price_opportunities([fade_opp], home, away, lg_obj.sport, ko)), None)
                    if fade_opp and fade_opp.get("price_source") == "bookmaker":
                        dog_side_c = str(fade_opp.get("dog_side") or ("A" if side == "H" else "H"))
                        inj_dog = _evaluate_us_sport_injuries_and_news(summary, home, away, dog_side_c)
                        if not inj_dog["vetoed"]:
                            picks.append({
                                "sport": lg_obj.sport,
                                "league": lg.upper(),
                                "league_name": LEAGUE_LABELS.get(lg, lg.upper()),
                                "event_id": f"{eid}::{fade_opp['market_type']}",
                                "kickoff": ko,
                                "time_valid": ev_time_valid,
                                "competition_logo": _extract_comp_logo(board, summary),
                                "home": home,
                                "away": away,
                                "home_logo": _extract_team_logo(h_c),
                                "away_logo": _extract_team_logo(a_c),
                                "side": str(fade_opp["side"]),
                                "pick": str(fade_opp["pick_name"]),
                                "market_type": str(fade_opp["market_type"]),
                                "tier": "fade_trap",
                                "composite_score": round(float(fade_opp["win_prob"]), 4),
                                "p_model": round(float(fade_opp["win_prob"]), 4),
                                "p_mkt": round(1.0 / max(float(fade_opp["odds"]) * 1.04, 1.05), 4),
                                "p_elo": round(1.0 - p_elo, 4),
                                "best_odds": round(float(fade_opp["odds"]), 3),
                                "ev_pct": round(float(fade_opp["ev_pct"]), 2),
                                "rationale": str(fade_opp["rationale"]),
                                "price_source": fade_opp["price_source"],
                                "odds_provider": fade_opp.get("odds_provider"),
                                "secondary_opportunities": [],
                                "injury_signal": inj_dog,
                            })
                    continue
                inj_gate = _evaluate_us_sport_injuries_and_news(summary, home, away, side)
                if inj_gate["vetoed"]:
                    continue
                fav_key_ok = hk if side == "H" else ak
                fh_ok = fav_hist.get(fav_key_ok, [0.0, 0.0, 0.0])
                us_fav_rel: dict[str, Any] | None = None
                if fh_ok[0] >= 6.0:
                    us_fav_wr = fh_ok[1] / fh_ok[0]
                    us_fav_gap = (us_fav_wr - (fh_ok[2] / fh_ok[0])) * 100.0
                    # Veto chronic paper-tiger favorites (<50% win rate and <= -15pp gap) from being recommended as ML Bankers
                    if us_fav_wr < 0.50 and us_fav_gap <= -15.0 and p_mod < 0.80:
                        continue
                    if us_fav_wr >= 0.78 and us_fav_gap >= 6.0:
                        p_mod = min(0.95, p_mod + 0.015)
                    us_fav_rel = {
                        "record": f"{int(fh_ok[1])}W-{int(fh_ok[0] - fh_ok[1])}L",
                        "win_pct": round(us_fav_wr * 100.0, 1),
                        "gap_pp": round(us_fav_gap, 1),
                    }
                ev_pct = (p_mod * odds_pick - 1.0) * 100.0
                if ev_pct < -0.5 and p_mod < 0.78:
                    continue
                picks.append({
                    "sport": lg_obj.sport,
                    "league": lg.upper(),
                    "league_name": LEAGUE_LABELS.get(lg, lg.upper()),
                    "event_id": eid,
                    "kickoff": ko,
                    "time_valid": ev_time_valid,
                    "competition_logo": _extract_comp_logo(board, summary),
                    "home": home,
                    "away": away,
                    "home_logo": _extract_team_logo(h_c),
                    "away_logo": _extract_team_logo(a_c),
                    "side": side,
                    "pick": home if side == "H" else away,
                    "tier": "top_15pct" if comp_score >= 0.22 else ("high_conf" if p_mod >= 0.64 else "solid"),
                    "composite_score": round(comp_score, 4),
                    "p_model": round(p_mod, 4),
                    "p_mkt": round(p_mkt, 4),
                    "best_odds": round(odds_pick, 3),
                    "ev_pct": round(ev_pct, 2),
                    "line_total": prices["line_total"],
                    "secondary_opportunities": ledger.verified_opportunities(
                        quotes.price_opportunities(sec_opps_us, home, away, lg_obj.sport, ko)
                    ),
                    "fav_reliability": us_fav_rel,
                    "injury_gate": inj_gate,
                })

    # Also include high-conviction European & International sports picks from Sportradar StatsHub (Handball, Darts, Table Tennis, Snooker, MMA, Baseball)
    try:
        from .sportradar_statshub import scan_sportradar_european_sports

        seen_sr_keys: set[tuple[str, str, str, str]] = set()
        for offset_d in range(min(days_ahead + 1, 3)):
            d_ymd = (base_dt + timedelta(days=offset_d)).strftime("%Y-%m-%d")
            sr_euro_picks = scan_sportradar_european_sports(
                date_ymd=d_ymd,
                min_prob=max(min_prob, 0.68),
                max_picks_per_sport=8,
                elo_by_lg=elo_by_lg,
            )
            for p in sr_euro_picks:
                sp_l = str(p.get("sport") or "").lower()
                if sp_l in disabled_sports:
                    continue
                dedup_k = (sp_l, str(p.get("home") or ""), str(p.get("away") or ""), str(p.get("kickoff") or "")[:10])
                if dedup_k in seen_sr_keys:
                    continue
                seen_sr_keys.add(dedup_k)
                picks.append(p)
    except Exception:
        pass

    picks.sort(key=lambda x: (-x["composite_score"], -x["p_model"]))
    return picks


def build_recommended_2leg_doubles(
    qualifying_picks: list[dict[str, Any]],
    tennis_picks: list[dict[str, Any]],
    other_sport_picks: list[dict[str, Any]],
    max_doubles: int = 8,
) -> list[dict[str, Any]]:
    """Construct High-Probability Uncorrelated 2-Leg Doubles (Parlays) across 4 strategic archetypes:
    1. `CROSS_SPORT_BANKER`: High-probability Moneyline / 1X2 favorites across distinct competitions (`1.18 - 1.75` per leg)
    2. `DOUBLE_CHANCE_SHIELD`: Ultra-safe Football Double-Chance (`1X` / `X2`) + Tennis Set Handicap (`+1.5 Sets`) or Banker ML (`Combined WinProb >= 62%`)
    3. `GOALS_GAMES_TOTALS`: High-confidence Football Over 1.5 / Under 3.5 Goals + Tennis Total Games Over/Under (`21.5`/`22.5`)
    4. `STRAIGHT_SETS_SCORE_CLUSTER`: High-reward Tennis Straight Sets (`2:0`/`0:2`) + Football 3-Score Dutch Cluster or Favorite ML
    """
    ml_candidates: list[dict[str, Any]] = []
    shield_candidates: list[dict[str, Any]] = []
    totals_candidates: list[dict[str, Any]] = []
    plus_candidates: list[dict[str, Any]] = []

    for p in qualifying_picks:
        if (
            p.get("action") != "PAPER_BET"
            or p.get("is_live")
            or p.get("suppress_primary_ml")
            or str(p.get("tier") or "").lower() == "fade_trap"
        ):
            continue
        odds = float(p.get("best_odds") or 0.0)
        p_win = float(p.get("p_model") or p.get("p_mkt") or 0.0)
        pick_team = p["home"] if p["side"] == "H" else p["away"]
        ko = p.get("kickoff") or ""
        t_val = p.get("time_valid", True)
        m_str = f"{p['home']} vs {p['away']}"
        eid_str = str(p.get("event_id") or "")

        # 1. Moneyline / 1X2 candidate
        p_fav_rel = p.get("fav_reliability") if isinstance(p.get("fav_reliability"), dict) else {}
        if 1.10 <= odds <= 1.78 and p_win >= 0.58:
            ml_candidates.append({
                "date_day": ko[:10],
                "kickoff": ko,
                "time_valid": t_val,
                "sport_cat": "soccer",
                "league": p["league"],
                "event_id": eid_str,
                "side": p["side"],
                "match": m_str,
                "market": "1X2 Moneyline",
                "pick": f"{pick_team} ({p['side']})",
                "prob": p_win,
                "odds": odds,
                "price_source": p.get("price_source") or "bookmaker",
                "fav_win_pct": float(p_fav_rel.get("win_pct") or 0.0),
                "fav_gap_pp": float(p_fav_rel.get("gap_pp") or 0.0),
                "fav_record": str(p_fav_rel.get("record") or ""),
            })

        # 2. Double-Chance Shield (1X / X2) candidate
        syn_dc = float(p.get("synthetic_dc_odds") or 0.0)
        dc_lbl = "1X" if p["side"] == "H" else "X2"
        # Calibrated P(Win or Draw) ~ min(0.94, p_win + 0.22)
        p_dc = min(max(p_win + 0.21, 1.0 / max(syn_dc, 1.05) + 0.015), 0.93) if syn_dc > 1.05 else 0.0
        if 1.14 <= syn_dc <= 1.55 and p_dc >= 0.74:
            shield_candidates.append({
                "date_day": ko[:10],
                "kickoff": ko,
                "time_valid": t_val,
                "sport_cat": "soccer",
                "league": p["league"],
                "event_id": eid_str,
                "side": p["side"],
                "match": m_str,
                "market": f"Double Chance ({dc_lbl})",
                "pick": f"{pick_team} or Draw ({dc_lbl})",
                "prob": round(p_dc, 4),
                "odds": round(syn_dc, 2),
                "price_source": "derived",
            })

        # 3. Goals Totals & 3-Score Dutch Cluster candidates from Exact Score Engine
        esc = p.get("exact_score_prediction") or {}
        if esc:
            lam_tot = float(esc.get("lambda_home") or 1.3) + float(esc.get("mu_away") or 1.1)
            # Poisson P(Total Goals >= 2) = 1 - (1 + L)*exp(-L)
            p_o15 = 1.0 - (1.0 + lam_tot) * math.exp(-lam_tot)
            # Poisson P(Total Goals <= 3) = sum_{k=0..3} L^k * exp(-L) / k!
            p_u35 = sum((lam_tot ** k) * math.exp(-lam_tot) / math.factorial(k) for k in range(4))
            if p_o15 >= 0.72:
                fair_o15 = round(1.02 / p_o15, 2)
                if 1.18 <= fair_o15 <= 1.58:
                    totals_candidates.append({
                        "date_day": ko[:10],
                        "kickoff": ko,
                        "time_valid": t_val,
                        "sport_cat": "soccer",
                        "league": p["league"],
                        "event_id": eid_str,
                        "side": p["side"],
                        "match": m_str,
                        "market": "Total Goals O/U",
                        "pick": f"Over 1.5 Goals (λ+μ={lam_tot:.2f})",
                        "prob": round(p_o15, 4),
                        "odds": fair_o15,
                        "price_source": "estimated",
                    })
            elif p_u35 >= 0.72:
                fair_u35 = round(1.02 / p_u35, 2)
                if 1.18 <= fair_u35 <= 1.58:
                    totals_candidates.append({
                        "date_day": ko[:10],
                        "kickoff": ko,
                        "time_valid": t_val,
                        "sport_cat": "soccer",
                        "league": p["league"],
                        "event_id": eid_str,
                        "side": p["side"],
                        "match": m_str,
                        "market": "Total Goals O/U",
                        "pick": f"Under 3.5 Goals (λ+μ={lam_tot:.2f})",
                        "prob": round(p_u35, 4),
                        "odds": fair_u35,
                        "price_source": "estimated",
                    })
            c3_prob = float(esc.get("cluster_3_prob") or 0.0)
            c3_fair = float(esc.get("cluster_3_fair_odds") or 0.0)
            if c3_prob >= 0.36 and 1.85 <= c3_fair <= 2.80:
                plus_candidates.append({
                    "date_day": ko[:10],
                    "kickoff": ko,
                    "time_valid": t_val,
                    "sport_cat": "soccer",
                    "league": p["league"],
                    "event_id": eid_str,
                    "side": p["side"],
                    "match": m_str,
                    "market": "3-Score Dutch Cluster",
                    "pick": f"{pick_team} Cluster [{esc.get('cluster_3_scores')}]",
                    "prob": round(c3_prob, 4),
                    "odds": round(c3_fair, 2),
                    "price_source": "estimated",
                })

    for tp in tennis_picks:
        odds = float(tp.get("best_odds") or tp.get("target_ev3_odds") or 0.0)
        p_win = float(tp.get("win_prob") or 0.0)
        ko = tp.get("kickoff") or ""
        t_val = tp.get("time_valid", True)
        m_str = f"{tp['player_1']} vs {tp['player_2']}"
        t_eid = str(tp.get("event_id") or "")
        t_side = tp.get("side") or ("H" if tp.get("pick") == tp.get("player_1") else "A")

        # 1. Tennis Moneyline Banker
        tp_fav_rel = tp.get("fav_reliability") if isinstance(tp.get("fav_reliability"), dict) else {}
        if 1.10 <= odds <= 1.72 and p_win >= 0.70:
            ml_candidates.append({
                "date_day": ko[:10],
                "kickoff": ko,
                "time_valid": t_val,
                "sport_cat": "tennis",
                "league": tp["tour"].lower(),
                "event_id": t_eid,
                "side": t_side,
                "match": m_str,
                "market": "Match Winner",
                "pick": f"{tp['pick']} ML",
                "prob": p_win,
                "odds": round(odds, 2),
                "price_source": "bookmaker" if tp.get("best_odds") else "estimated",
                "fav_win_pct": float(tp_fav_rel.get("win_pct") or 0.0),
                "fav_gap_pp": float(tp_fav_rel.get("gap_pp") or 0.0),
                "fav_record": str(tp_fav_rel.get("record") or ""),
            })

        # 2. Tennis Set Handicap (+1.5 Sets = Wins at least 1 set) Shield
        sp_pred = tp.get("set_score_prediction") or {}
        if p_win >= 0.70 and sp_pred.get("straight_sets_prob"):
            # P(winning at least 1 set) ~ 1 - (1 - p_set)^2 where p_win = p_set^2*(3 - 2*p_set)
            p_plus15 = min(0.95, p_win + (1.0 - p_win) * 0.58)
            o_plus15 = round(max(1.12, 1.01 / p_plus15), 2)
            if 1.12 <= o_plus15 <= 1.40:
                shield_candidates.append({
                    "date_day": ko[:10],
                    "kickoff": ko,
                    "time_valid": t_val,
                    "sport_cat": "tennis",
                    "league": tp["tour"].lower(),
                    "event_id": t_eid,
                    "side": t_side,
                    "match": m_str,
                    "market": "Set Handicap +1.5",
                    "pick": f"{tp['pick']} +1.5 Sets (Wins ≥1 Set)",
                    "prob": round(p_plus15, 4),
                    "odds": o_plus15,
                    "price_source": "estimated",
                })
            # 4. Straight Sets 2:0 / 0:2 candidate (strictly require dominant banker p_win >= 0.78 and ss_prob >= 0.58)
            ss_prob = float(sp_pred.get("straight_sets_prob") or 0.0)
            ss_fair = float(sp_pred.get("straight_sets_fair_odds") or 0.0)
            if p_win >= 0.78 and ss_prob >= 0.58 and 1.35 <= ss_fair <= 1.85:
                plus_candidates.append({
                    "date_day": ko[:10],
                    "kickoff": ko,
                    "time_valid": t_val,
                    "sport_cat": "tennis",
                    "league": tp["tour"].lower(),
                    "event_id": t_eid,
                    "side": t_side,
                    "match": m_str,
                    "market": "Exact Sets 2:0",
                    "pick": f"{tp['pick']} {sp_pred['straight_sets_score']} Sets",
                    "prob": round(ss_prob, 4),
                    "odds": round(ss_fair, 2),
                    "price_source": "estimated",
                })

        # 3. Tennis Total Games O/U candidate (avoid Over Total Games on heavy >=74% favorites prone to 6-2, 6-2 blowouts)
        tm_mkt = tp.get("totals_market") or {}
        tm_prob = float(tm_mkt.get("prob") or 0.0)
        tm_odds = float(tm_mkt.get("book_odds") or tm_mkt.get("fair_odds") or 0.0)
        tm_rec_str = str(tm_mkt.get("recommended") or "")
        is_heavy_fav_over_trap = ("over" in tm_rec_str.lower() and p_win >= 0.74)
        if tm_prob >= 0.60 and 1.35 <= tm_odds <= 1.95 and tm_rec_str and not is_heavy_fav_over_trap:
            totals_candidates.append({
                "date_day": ko[:10],
                "kickoff": ko,
                "time_valid": t_val,
                "sport_cat": "tennis",
                "league": tp["tour"].lower(),
                "event_id": t_eid,
                "side": t_side,
                "match": m_str,
                "market": "Total Games O/U",
                "pick": f"{tm_rec_str} Games (Exp {tm_mkt.get('expected_games')})",
                "prob": round(tm_prob, 4),
                "odds": round(tm_odds, 2),
                "price_source": "bookmaker" if tm_mkt.get("book_odds") else "estimated",
            })

    for op in other_sport_picks:
        odds = float(op.get("best_odds") or 0.0)
        p_win = float(op.get("p_model") or 0.0)
        ko = op.get("kickoff") or ""
        m_str_op = f"{op['home']} vs {op['away']}"
        op_fav_rel = op.get("fav_reliability") if isinstance(op.get("fav_reliability"), dict) else {}
        if 1.10 <= odds <= 1.75 and p_win >= 0.62 and float(op.get("composite_score") or 0.0) >= 0.15:
            ml_candidates.append({
                "date_day": ko[:10],
                "kickoff": ko,
                "time_valid": op.get("time_valid", True),
                "sport_cat": op["sport"],
                "league": op["league"].lower(),
                "event_id": str(op.get("event_id") or ""),
                "side": op.get("side") or "H",
                "match": m_str_op,
                "market": "Moneyline",
                "pick": f"{op['pick']} ({op['side']})",
                "prob": p_win,
                "odds": round(odds, 2),
                "price_source": op.get("price_source")
                or ledger.default_price_source(str(op.get("event_id") or ""), str(op.get("tier") or "")),
                "fav_win_pct": float(op_fav_rel.get("win_pct") or 0.0),
                "fav_gap_pp": float(op_fav_rel.get("gap_pp") or 0.0),
                "fav_record": str(op_fav_rel.get("record") or ""),
            })
        for sec_op in op.get("secondary_opportunities") or []:
            s_odds = float(sec_op.get("odds") or 0.0)
            s_prob = float(sec_op.get("win_prob") or 0.0)
            s_side = str(sec_op.get("side") or "")
            s_tier = str(sec_op.get("tier") or "")
            if s_tier == "set_shield" and 1.15 <= s_odds <= 1.50 and s_prob >= 0.78:
                shield_candidates.append({
                    "date_day": ko[:10],
                    "kickoff": ko,
                    "time_valid": op.get("time_valid", True),
                    "sport_cat": op["sport"],
                    "league": op["league"].lower(),
                    "event_id": f"{op.get('event_id')}::{sec_op.get('market_type')}",
                    "side": s_side,
                    "match": m_str_op,
                    "market": str(sec_op.get("market_label") or "Spread Shield"),
                    "pick": str(sec_op.get("pick_name") or s_side),
                    "prob": round(s_prob, 4),
                    "odds": round(s_odds, 2),
                    "price_source": sec_op.get("price_source") or "estimated",
                })
            elif s_tier in ("totals_over", "totals_under") and 1.50 <= s_odds <= 2.15 and s_prob >= 0.58:
                totals_candidates.append({
                    "date_day": ko[:10],
                    "kickoff": ko,
                    "time_valid": op.get("time_valid", True),
                    "sport_cat": op["sport"],
                    "league": op["league"].lower(),
                    "event_id": f"{op.get('event_id')}::{sec_op.get('market_type')}",
                    "side": s_side,
                    "match": m_str_op,
                    "market": str(sec_op.get("market_label") or "Totals O/U"),
                    "pick": str(sec_op.get("pick_name") or s_side),
                    "prob": round(s_prob, 4),
                    "odds": round(s_odds, 2),
                    "price_source": sec_op.get("price_source") or "estimated",
                })

    ml_candidates = [c for c in ml_candidates if ledger.publishable(c)]
    shield_candidates = ledger.verified_opportunities(shield_candidates)
    totals_candidates = ledger.verified_opportunities(totals_candidates)

    doubles: list[dict[str, Any]] = []
    global_match_combo_counts: dict[str, int] = defaultdict(int)
    global_type_match_counts: dict[tuple[str, str], int] = defaultdict(int)
    # High-win-probability, low-line-value Bankers (>=72% Win Prob, odds 1.10..1.55)
    low_odds_bankers = [c for c in ml_candidates if c["prob"] >= 0.72 and 1.10 <= c["odds"] <= 1.55]
    # Proven-Accuracy Favorite Bankers (historical opening-odds accuracy >= 75% & positive calibration edge, or prob >= 0.76)
    proven_fav_bankers = [
        c
        for c in ml_candidates
        if (float(c.get("fav_win_pct") or 0.0) >= 75.0 and float(c.get("fav_gap_pp") or 0.0) >= 3.0)
        or (c["prob"] >= 0.76 and 1.12 <= c["odds"] <= 1.55)
    ]

    def _within_hours(ko1: str, ko2: str, max_hours: float = 48.0) -> bool:
        try:
            d1 = datetime.fromisoformat(str(ko1).replace("Z", "+00:00"))
            d2 = datetime.fromisoformat(str(ko2).replace("Z", "+00:00"))
            return abs((d2 - d1).total_seconds()) <= max_hours * 3600.0
        except Exception:
            return True

    def _pair_pool(
        pool_a: list[dict[str, Any]],
        pool_b: list[dict[str, Any]],
        combo_type: str,
        combo_label: str,
        min_comb_prob: float,
        min_comb_odds: float,
        max_comb_odds: float,
        limit: int,
        require_diff_league: bool = True,
        max_hours_gap: float | None = 48.0,
    ) -> None:
        used_in_cat: set[str] = set()
        pa = sorted(pool_a, key=lambda c: (global_match_combo_counts[c["match"]], -float(c.get("fav_win_pct") or 0.0), -c["prob"]))
        pb = sorted(pool_b, key=lambda c: (global_match_combo_counts[c["match"]], -float(c.get("fav_win_pct") or 0.0), -c["prob"]))
        added = 0
        for c1 in pa:
            if c1["match"] in used_in_cat:
                continue
            if global_match_combo_counts[c1["match"]] >= 2 or global_type_match_counts[(combo_type, c1["match"])] >= 1:
                continue
            for c2 in pb:
                if c1["match"] == c2["match"] or c2["match"] in used_in_cat:
                    continue
                if global_match_combo_counts[c2["match"]] >= 2 or global_type_match_counts[(combo_type, c2["match"])] >= 1:
                    continue
                if max_hours_gap is not None and not _within_hours(c1.get("kickoff", ""), c2.get("kickoff", ""), max_hours_gap):
                    continue
                if require_diff_league and c1["league"] == c2["league"] and len(pa) > 2:
                    continue
                # Avoid duplicate exact pair across categories
                pair_sig = tuple(sorted([f"{c1['match']}:{c1['pick']}", f"{c2['match']}:{c2['pick']}"]))
                if any(tuple(sorted([f"{d['leg_1']['match']}:{d['leg_1']['pick']}", f"{d['leg_2']['match']}:{d['leg_2']['pick']}"])) == pair_sig for d in doubles):
                    continue
                comb_prob = c1["prob"] * c2["prob"]
                comb_odds = c1["odds"] * c2["odds"]
                if comb_prob < min_comb_prob or not (min_comb_odds <= comb_odds <= max_comb_odds):
                    continue
                ev_pct = (comb_prob * comb_odds - 1.0) * 100.0
                doubles.append({
                    "combo_type": combo_type,
                    "combo_label": combo_label,
                    "leg_1": c1,
                    "leg_2": c2,
                    "combined_prob": round(comb_prob, 4),
                    "combined_odds": round(comb_odds, 2),
                    "min_fair_odds": round(1.0 / max(comb_prob, 0.05), 2),
                    "ev_pct": round(ev_pct, 2),
                })
                used_in_cat.add(c1["match"])
                used_in_cat.add(c2["match"])
                global_match_combo_counts[c1["match"]] += 1
                global_match_combo_counts[c2["match"]] += 1
                global_type_match_counts[(combo_type, c1["match"])] += 1
                global_type_match_counts[(combo_type, c2["match"])] += 1
                added += 1
                break
            if added >= limit or len(doubles) >= max_doubles:
                break

    # 0a. Proven-Accuracy Favorite 2x Combos within <=48h (65.1% OOS Win Rate, +12.3% ROI)
    if len(proven_fav_bankers) >= 2:
        _pair_pool(
            proven_fav_bankers,
            proven_fav_bankers,
            "BANKER_PROFIT_BOOSTER",
            "Proven-Accuracy 2x Banker (≤48h)",
            0.54,
            1.32,
            2.35,
            limit=2,
            require_diff_league=False,
            max_hours_gap=48.0,
        )

    # 0b. When >=2 high-probability low-odds Bankers exist, propose Banker Profitability Booster Combos (turning ~1.16-1.35 singles into ~1.35-1.95x multipliers)
    if len(low_odds_bankers) >= 2:
        _pair_pool(
            low_odds_bankers,
            low_odds_bankers,
            "BANKER_PROFIT_BOOSTER",
            "Banker Profit Booster",
            0.54,
            1.32,
            2.18,
            limit=3,
            require_diff_league=False,
            max_hours_gap=56.0,
        )

    # 1. Cross-Sport / Uncorrelated Moneyline Bankers (up to 3, prefer <=48h first, then fallback)
    _pair_pool(ml_candidates, ml_candidates, "CROSS_SPORT_BANKER", "Cross-Sport Banker ML", 0.48, 1.45, 2.75, limit=3, require_diff_league=True, max_hours_gap=48.0)
    if len([d for d in doubles if d["combo_type"] == "CROSS_SPORT_BANKER"]) == 0:
        _pair_pool(ml_candidates, ml_candidates, "CROSS_SPORT_BANKER", "Cross-Sport Banker ML", 0.48, 1.45, 2.75, limit=2, require_diff_league=True, max_hours_gap=None)
    # 2. Double-Chance & +1.5 Handicap Combos (up to 2, ultra-high hit rate >= 62%)
    _pair_pool(shield_candidates, shield_candidates + ml_candidates, "DOUBLE_CHANCE_SHIELD", "Double Chance & +1.5 Handicap", 0.60, 1.38, 2.25, limit=2, require_diff_league=False)
    # 3. Goals & Games O/U Totals Combos (up to 2)
    _pair_pool(totals_candidates, totals_candidates + shield_candidates, "GOALS_GAMES_TOTALS", "Goals & Games O/U Combo", 0.46, 1.55, 2.85, limit=2, require_diff_league=False)
    # 4. STRAIGHT_SETS_SCORE_CLUSTER retired after live audit (2W-7L, -4.72u, -52.4% ROI vs +9.5% to +21.9% on other 4 archetypes).

    return doubles[:max_doubles]


def _soccer_drift_veto(league: str, side: str, price: float, drift: float) -> bool:
    if side not in ("H", "A"):
        return False
    threshold = -0.05 if price <= 1.30 else -0.06
    if side == "A" and league.lower().startswith(("uefa.", "fifa.")):
        threshold = -0.04
    return drift <= threshold


def scan_upcoming_and_log_paper_bets(
    db_path: Path,
    days_ahead: int = 5,
    start_date: datetime | None = None,
    leagues: tuple[str, ...] = EXPANDED_SOCCER_LEAGUES,
    export_json_path: Path | None = None,
) -> dict[str, Any]:
    """Fetch upcoming soccer fixtures, score with the frozen 7-Factor Composite + T-60m Starting XI Gate,
    log qualifying picks to `paper_bets` with CLV tracking, and export `recommendations.json`."""
    conn = _open_db(db_path)
    conn.executescript(PAPER_SCHEMA)
    conn.close()

    settled_n = settle_pending_paper_bets(db_path)
    scaler, thresholds, hist, h2h, calibrator, backtest_risk = build_frozen_model_and_team_state(
        db_path, leagues=BIG5_LEAGUES
    )
    xi_hist = _build_team_player_attack_history(db_path, db_path.parent / "cache", leagues=leagues)

    base_dt = start_date or datetime.now(timezone.utc)
    ymd_list = [(base_dt + timedelta(days=offset)).strftime("%Y%m%d") for offset in range(days_ahead + 1)]
    league_objs = [lg for lg in SOCCER_LEAGUES if lg.key in leagues]

    evaluated_fixtures: list[dict[str, Any]] = []
    qualifying_picks: list[dict[str, Any]] = []
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Pre-warm all upcoming scoreboard URLs in parallel (cuts network wall-clock time by ~8x)
    sb_urls = [
        f"{BASE}/{lg.sport}/{lg.league}/scoreboard?dates={ymd}&limit=100"
        for lg in league_objs
        for ymd in ymd_list
    ]
    with ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(_fetch_live_json, sb_urls))

    # Also pre-warm all summary?event={eid} URLs for upcoming/in-play soccer fixtures in parallel
    soc_sum_urls: list[str] = []
    for lg in league_objs:
        for ymd in ymd_list:
            board = _fetch_live_json(f"{BASE}/{lg.sport}/{lg.league}/scoreboard?dates={ymd}&limit=100")
            for ev in board.get("events") or []:
                eid = str(ev.get("id") or "")
                st_state = ((ev.get("status") or {}).get("type") or {}).get("state")
                if eid and st_state in ("pre", "in"):
                    soc_sum_urls.append(f"{BASE}/{lg.sport}/{lg.league}/summary?event={eid}")
    if soc_sum_urls:
        with ThreadPoolExecutor(max_workers=12) as pool:
            list(pool.map(_fetch_live_json, soc_sum_urls))

    for lg in league_objs:
        seen_eids: set[str] = set()
        for ymd in ymd_list:
            sb_url = f"{BASE}/{lg.sport}/{lg.league}/scoreboard?dates={ymd}&limit=100"
            board = _fetch_live_json(sb_url)
            for ev in board.get("events") or []:
                eid = str(ev.get("id") or "")
                if not eid or eid in seen_eids:
                    continue
                seen_eids.add(eid)
                st_type = ((ev.get("status") or {}).get("type") or {})
                state = st_type.get("state")
                if state not in ("pre", "in"):
                    continue
                comp = (ev.get("competitions") or [{}])[0]
                h_c, a_c = _competitor(comp, "home"), _competitor(comp, "away")
                if not h_c or not a_c:
                    continue
                home, away = _team_name(h_c).strip(), _team_name(a_c).strip()
                kickoff = ev.get("date") or ""
                soc_time_valid = bool(
                    comp.get("timeValid") is not False
                    and str(st_type.get("shortDetail") or "").upper() != "TBD"
                )
                is_live = state == "in"
                live_status_desc = str(st_type.get("shortDetail") or st_type.get("description") or "LIVE").strip()
                hs_live, as_live = _score(h_c), _score(a_c)
                live_score_str = f"{int(hs_live)}-{int(as_live)} ({live_status_desc})" if (is_live and hs_live is not None and as_live is not None) else None

                hk, ak = (lg.key, home), (lg.key, away)
                is_womens_soccer = lg.key == "uefa.wchampions"
                raw_oh = (
                    hist.get(hk)
                    if is_womens_soccer
                    else (hist.get(hk) if len(hist.get(hk) or []) >= 3 else (hist.get((None, home)) or hist.get(hk)))
                )
                raw_oa = (
                    hist.get(ak)
                    if is_womens_soccer
                    else (hist.get(ak) if len(hist.get(ak) or []) >= 3 else (hist.get((None, away)) or hist.get(ak)))
                )
                if lg.key.startswith("uefa.") or lg.key.startswith("fifa."):
                    oh = _pad_team_hist(raw_oh, min_len=3)
                    oa = _pad_team_hist(raw_oa, min_len=3)
                else:
                    if not raw_oh or not raw_oa or len(raw_oh) < 3 or len(raw_oa) < 3:
                        continue
                    oh, oa = list(raw_oh), list(raw_oa)

                sum_url = f"{BASE}/{lg.sport}/{lg.league}/summary?event={eid}"
                summary = _fetch_live_json(sum_url)
                if not summary:
                    continue
                pri = _soccer_odds(summary)
                # Prefer Sportradar daily odds (`Tipico` + `UOF` bulk feed) first, falling back to ESPN summary
                sr_soc: dict[str, Any] = {}
                try:
                    from .sportradar_statshub import lookup_sportradar_daily_odds

                    sr_soc = lookup_sportradar_daily_odds(home, away, sport="soccer", date_ymd=kickoff[:10])
                    if sr_soc.get("odds_home") and sr_soc.get("odds_draw") and sr_soc.get("odds_away"):
                        pri["odds_home"] = sr_soc["odds_home"]
                        pri["odds_draw"] = sr_soc["odds_draw"]
                        pri["odds_away"] = sr_soc["odds_away"]
                        if sr_soc.get("line_total"):
                            pri["line_total"] = sr_soc["line_total"]
                except Exception:
                    sr_soc = {}
                if not pri["odds_home"]:
                    continue
                det = _extract_soccer_details(lg.key, eid, kickoff, summary)
                # Unpack key fields from _extract_soccer_details tuple
                open_h, open_d, open_a = det[4], det[5], det[6]
                close_h, close_d, close_a = det[7], det[8], det[9]
                best_h = max(float(det[10] or 0.0), float(pri["odds_home"] or 0.0)) or pri["odds_home"]
                best_d = max(float(det[11] or 0.0), float(pri["odds_draw"] or 0.0)) or pri["odds_draw"]
                best_a = max(float(det[12] or 0.0), float(pri["odds_away"] or 0.0)) or pri["odds_away"]

                inv = [1.0 / pri["odds_home"], 1.0 / pri["odds_draw"], 1.0 / pri["odds_away"]]
                s_inv = sum(inv)
                ph, pd, pa = inv[0] / s_inv, inv[1] / s_inv, inv[2] / s_inv
                vig_neg = 1.0 - (1.0 / best_h + 1.0 / best_d + 1.0 / best_a)

                # Compute team rolling stats diffs (overall + venue-specific home vs away)
                d_s_gd = float(np.mean([x["s_gd"] for x in oh]) - np.mean([x["s_gd"] for x in oa]))
                d_sot_d = float(np.mean([x["sot_d"] for x in oh]) - np.mean([x["sot_d"] for x in oa]))
                d_poss = float(np.mean([x["poss"] for x in oh]) - np.mean([x["poss"] for x in oa]))
                d_fouls = float(np.mean([x["fouls"] for x in oh]) - np.mean([x["fouls"] for x in oa]))
                h_draw = float(np.mean([x["draw"] for x in oh]))
                a_draw = float(np.mean([x["draw"] for x in oa]))
                oh_venue = hist.get(("HOME", home)) or oh
                oa_venue = hist.get(("AWAY", away)) or oa
                d_venue_sot = (
                    float(np.mean([x["sot_d"] for x in oh_venue]) - np.mean([x["sot_d"] for x in oa_venue]))
                    if len(oh_venue) >= 3 and len(oa_venue) >= 3
                    else d_sot_d
                )

                pair = (lg.key, min(home, away), max(home, away))
                if h2h[pair][1] == 0:
                    pair = ("ALL", min(home, away), max(home, away))
                pts_p, n_p, _, dr_p = h2h[pair]
                if n_p == 0:
                    try:
                        from .sportradar_statshub import fetch_sportradar_h2h

                        sr_h2h = fetch_sportradar_h2h(home, away, sport="soccer", date_ymd=kickoff[:10], limit=10)
                        if int(sr_h2h.get("n_matches") or 0) > 0:
                            n_p = int(sr_h2h["n_matches"])
                            dr_p = int(sr_h2h.get("draws") or 0)
                            h_pts_sr = float(sr_h2h.get("home_pts") or 0.0)
                            pts_p = h_pts_sr if home < away else (float(n_p) - h_pts_sr)
                    except Exception:
                        pass
                h2h_h = ((pts_p + 1.0) / (n_p + 2.0)) if home < away else (((n_p - pts_p) + 1.0) / (n_p + 2.0))
                h2h_draw_rate = (dr_p + 0.5) / (n_p + 2.0)

                best_candidate: dict[str, Any] | None = None
                for side in ("H", "A"):
                    sgn = 1.0 if side == "H" else -1.0
                    o_bst = best_h if side == "H" else best_a
                    o_pri = pri["odds_home"] if side == "H" else pri["odds_away"]
                    if not (1.10 <= o_bst <= 3.60):
                        continue
                    o_open = (open_h if side == "H" else open_a) if (open_h and open_a) else o_bst
                    o_close = (close_h if side == "H" else close_a) if (close_h and close_a) else o_bst
                    p_mkt = ph if side == "H" else pa
                    sot_d = sgn * d_sot_d
                    poss_d = sgn * d_poss
                    s_gd_neg = max(0.0, -sgn * d_s_gd)
                    dom_rebound = (max(0.0, sot_d) + max(0.0, poss_d / 3.0)) * s_gd_neg
                    discipline = -sgn * d_fouls
                    h2h_adv = sgn * (h2h_h - 0.5) - 0.5 * h2h_draw_rate
                    recent_draws = h_draw if side == "H" else a_draw

                    raw_f = [p_mkt, vig_neg, sot_d, discipline, h2h_adv, dom_rebound, recent_draws]
                    z_f = scaler.transform([raw_f])[0]
                    tanh_f = np.tanh(z_f)
                    score = float(tanh_f.mean())
                    p_mod = float(calibrator.predict_proba([[_logit(p_mkt), score]])[0, 1])
                    fav_tm_s = home if side == "H" else away
                    fh_soc = h2h.get(("FAV", fav_tm_s, fav_tm_s), [0.0, 0, 0.0, 0])
                    soc_fav_rel: dict[str, Any] | None = None
                    if int(fh_soc[1]) >= 10:
                        s_f_wr = float(fh_soc[0]) / float(fh_soc[1])
                        s_f_gap = (s_f_wr - (float(fh_soc[2]) / float(fh_soc[1]))) * 100.0
                        if s_f_wr >= 0.76 and s_f_gap >= 6.0:
                            p_mod = min(0.94, p_mod + 0.015)
                        soc_fav_rel = {
                            "record": f"{int(fh_soc[0])}W-{int(fh_soc[1] - fh_soc[0])}L",
                            "win_pct": round(s_f_wr * 100.0, 1),
                            "gap_pp": round(s_f_gap, 1),
                        }
                    ev_bst = p_mod * o_bst - 1.0
                    kelly_full = (ev_bst / (o_bst - 1.0)) if ev_bst > 0 else 0.0
                    q_kelly_pct = min(max(0.25 * kelly_full * 100.0, 0.0), 2.0)

                    syn_dc = (1.0 / (1.0 / best_h + 1.0 / best_d)) if side == "H" else (1.0 / (1.0 / best_d + 1.0 / best_a))
                    exact_sc_pred = predict_soccer_exact_scores(
                        ph=ph,
                        pd=pd,
                        pa=pa,
                        side=side,
                        line_total=pri.get("line_total"),
                        p_model=p_mod,
                        sot_z=float(tanh_f[2]),
                        dom_rebound_z=float(tanh_f[5]),
                        recent_draws_z=float(tanh_f[6]),
                    )
                    cand = {
                        "league": lg.key,
                        "event_id": eid,
                        "kickoff": kickoff,
                        "time_valid": soc_time_valid,
                        "competition_logo": _extract_comp_logo(board, summary),
                        "is_live": is_live,
                        "live_score": live_score_str,
                        "home": home,
                        "away": away,
                        "home_logo": _extract_team_logo(h_c),
                        "away_logo": _extract_team_logo(a_c),
                        "side": side,
                        "score": round(score, 4),
                        "p_mkt": round(p_mkt, 4),
                        "p_model": round(p_mod, 4),
                        "ev_pct": round(ev_bst * 100.0, 2),
                        "quarter_kelly_pct": round(q_kelly_pct, 2),
                        "open_odds": round(o_open, 3) if o_open else None,
                        "best_odds": round(o_bst, 3),
                        "primary_odds": round(o_pri, 3),
                        "close_odds": round(o_close, 3),
                        "synthetic_dc_odds": round(syn_dc, 3),
                        "exact_score_prediction": exact_sc_pred,
                        "fav_reliability": soc_fav_rel,
                        "factors_tanh_z": {
                            **{k: round(float(v), 3) for k, v in zip(FACTOR_NAMES, tanh_f)},
                            "venue_sot_d": round(float(np.tanh(sgn * d_venue_sot / 3.0)), 3),
                        },
                    }
                    if best_candidate is None or cand["score"] > best_candidate["score"]:
                        best_candidate = cand

                if best_candidate is None:
                    continue

                from .sport_models import (
                    evaluate_paper_tiger_fade,
                    evaluate_soccer_gate,
                    evaluate_soccer_secondary_markets,
                )

                fav_Side_c = str(best_candidate["side"])
                tier = evaluate_soccer_gate(
                    league=lg.key,
                    score=float(best_candidate["score"]),
                    thresholds=thresholds,
                    p_mkt=float(best_candidate.get("p_mkt") or 0.5),
                    ev_pct=float(best_candidate.get("ev_pct") or 0.0),
                    factors_tanh_z=best_candidate["factors_tanh_z"],
                    side=fav_Side_c,
                )
                deep_stats_cand: dict[str, Any] | None = None
                if tier != "pass":
                    try:
                        from .funstats import lookup_funstats_match_intel

                        deep_stats_cand = lookup_funstats_match_intel(
                            home=home,
                            away=away,
                            league_hint=lg.key,
                            date_ymd=kickoff[:10],
                            include_external_consensus=False,
                        )
                        if isinstance(deep_stats_cand, dict) and deep_stats_cand.get("available"):
                            tier = evaluate_soccer_gate(
                                league=lg.key,
                                score=float(best_candidate["score"]),
                                thresholds=thresholds,
                                p_mkt=float(best_candidate.get("p_mkt") or 0.5),
                                ev_pct=float(best_candidate.get("ev_pct") or 0.0),
                                factors_tanh_z=best_candidate["factors_tanh_z"],
                                deep_stats=deep_stats_cand,
                                side=fav_Side_c,
                            )
                    except Exception:
                        deep_stats_cand = None
                best_candidate["tier"] = tier
                fav_oh = oh if fav_Side_c == "H" else oa
                dog_oh = oa if fav_Side_c == "H" else oh
                fav_ga_avg_v = float(np.mean([x.get("ga", 1.1) for x in fav_oh])) if fav_oh else None
                fav_sot_ag_sum = sum(float(x.get("sot_ag", 4.0)) for x in fav_oh) if fav_oh else 0.0
                fav_ga_sum = sum(float(x.get("ga", 1.1)) for x in fav_oh) if fav_oh else 0.0
                fav_sv_pct_v = (1.0 - (fav_ga_sum / max(1.0, fav_sot_ag_sum))) if fav_oh else None
                dog_gf_avg_v = float(np.mean([x.get("gf", 1.1) for x in dog_oh])) if dog_oh else None
                dog_sot_for_v = float(np.mean([x.get("sot_for", 4.0) for x in dog_oh])) if dog_oh else None
                comb_sot_for_v = (
                    float(np.mean([x.get("sot_for", 4.0) for x in oh]))
                    + float(np.mean([x.get("sot_for", 4.0) for x in oa]))
                )
                fav_c_for_v = float(np.mean([x.get("corners_for", 5.0) for x in fav_oh])) if fav_oh else None
                dog_c_for_v = float(np.mean([x.get("corners_for", 4.5) for x in dog_oh])) if dog_oh else None
                dog_c_ag_v = float(np.mean([x.get("corners_ag", 5.0) for x in dog_oh])) if dog_oh else None
                comb_c_avg_v = (
                    0.5 * (float(np.mean([x.get("corners_for", 5.0) for x in oh])) + float(np.mean([x.get("corners_ag", 5.0) for x in oa])))
                    + 0.5 * (float(np.mean([x.get("corners_for", 4.5) for x in oa])) + float(np.mean([x.get("corners_ag", 5.0) for x in oh])))
                )
                fav_cd_for_v = float(np.mean([x.get("cards_for", 2.0) for x in fav_oh])) if fav_oh else None
                dog_cd_for_v = float(np.mean([x.get("cards_for", 2.0) for x in dog_oh])) if dog_oh else None
                comb_cd_avg_v = (
                    float(np.mean([x.get("cards_for", 2.0) for x in oh]))
                    + float(np.mean([x.get("cards_for", 2.0) for x in oa]))
                )
                comb_fl_avg_v = (
                    float(np.mean([x.get("fouls", 11.0) for x in oh]))
                    + float(np.mean([x.get("fouls", 11.0) for x in oa]))
                )
                fav_2g_rate_v = (
                    float(np.mean([1.0 if x.get("gf", 0.0) >= 2.0 else 0.0 for x in fav_oh]))
                    if fav_oh
                    else None
                )
                dog_2ga_rate_v = (
                    float(np.mean([1.0 if x.get("ga", 0.0) >= 2.0 else 0.0 for x in dog_oh]))
                    if dog_oh
                    else None
                )
                fav_sot_for_v = float(np.mean([x.get("sot_for", 4.0) for x in fav_oh])) if fav_oh else None
                h_2h_vals = [float(x["g_2h_tot"]) for x in oh if x.get("g_2h_tot") is not None]
                a_2h_vals = [float(x["g_2h_tot"]) for x in oa if x.get("g_2h_tot") is not None]
                comb_2h_avg_v = (
                    0.5 * (float(np.mean(h_2h_vals)) + float(np.mean(a_2h_vals)))
                    if (h_2h_vals and a_2h_vals)
                    else None
                )
                best_candidate["secondary_opportunities"] = evaluate_soccer_secondary_markets(
                    home=home,
                    away=away,
                    side=fav_Side_c,
                    score=float(best_candidate["score"]),
                    thresholds=thresholds,
                    p_model=float(best_candidate.get("p_model") or 0.5),
                    p_mkt=float(best_candidate.get("p_mkt") or 0.5),
                    best_h=float(best_h or 1.5),
                    best_d=float(best_d or 3.6),
                    best_a=float(best_a or 4.5),
                    factors_tanh_z=best_candidate["factors_tanh_z"],
                    exact_score_pred=best_candidate.get("exact_score_prediction"),
                    sr_markets=sr_soc,
                    line_total=pri.get("line_total"),
                    odds_over=det[23] or det[21] or pri.get("odds_over"),
                    odds_under=det[24] or det[22] or pri.get("odds_under"),
                    recent_draws_raw=(h_draw if fav_Side_c == "H" else a_draw),
                    h2h_draw_rate=h2h_draw_rate,
                    fav_ga_avg=fav_ga_avg_v,
                    fav_save_pct=fav_sv_pct_v,
                    dog_gf_avg=dog_gf_avg_v,
                    dog_sot_for_avg=dog_sot_for_v,
                    comb_sot_for_avg=comb_sot_for_v,
                    league=lg.key,
                    deep_stats=deep_stats_cand,
                    fav_corners_for_avg=fav_c_for_v,
                    dog_corners_for_avg=dog_c_for_v,
                    dog_corners_ag_avg=dog_c_ag_v,
                    comb_corners_avg=comb_c_avg_v,
                    fav_cards_for_avg=fav_cd_for_v,
                    dog_cards_for_avg=dog_cd_for_v,
                    comb_cards_avg=comb_cd_avg_v,
                    comb_fouls_avg=comb_fl_avg_v,
                    n_hist_home=len(raw_oh) if raw_oh is not None else 0,
                    n_hist_away=len(raw_oa) if raw_oa is not None else 0,
                    fav_2g_rate=fav_2g_rate_v,
                    dog_2ga_rate=dog_2ga_rate_v,
                    fav_sot_for_avg=fav_sot_for_v,
                    comb_2h_goals_avg=comb_2h_avg_v,
                )
                if best_candidate["is_live"]:
                    best_candidate["live_momentum"] = _evaluate_inplay_soccer_momentum(
                        summary, best_candidate["side"], hs_live, as_live, live_status_desc
                    )
                evaluated_fixtures.append(best_candidate)

                if tier in ("top_8pct", "top_10pct", "top_15pct", "top_25pct", "uefa_edge"):
                    backed_team = home if best_candidate["side"] == "H" else away
                    xi_gate = evaluate_starting_xi_gate(
                        summary, lg.key, backed_team, best_candidate["side"], xi_hist
                    )
                    best_candidate["starting_xi_gate"] = xi_gate
                    vetoed_xi = bool(xi_gate["vetoed"])

                    # Pre-Match Squad Depletion & Injury Gate (`betscout_sdk` / `sportradar_statshub`):
                    # Before T-60m lineups drop, check `stats_season_injuries` for severe squad depletion
                    # (e.g. Genoa 2-0 Juventus where Juventus had 10 players out injured vs Genoa's 2).
                    sr_inj_gate: dict[str, Any] = {}
                    vetoed_sr_inj = False
                    if not vetoed_xi:
                        try:
                            from .sportradar_statshub import lookup_statshub_match_intel

                            sr_intel = lookup_statshub_match_intel(
                                home, away, sport="soccer", date_ymd=kickoff[:10]
                            )
                            sr_inj_gate = sr_intel.get("injury_gate") or {}
                            if best_candidate["side"] == "A":
                                # In lookup_statshub_match_intel, backed_out defaults to home; recompute for away side
                                from .sportradar_statshub import evaluate_sportradar_injury_gate

                                sr_inj_gate = evaluate_sportradar_injury_gate(
                                    sr_intel.get("season_id"),
                                    sr_intel.get("away_uid"),
                                    sr_intel.get("home_uid"),
                                )
                            vetoed_sr_inj = bool(sr_inj_gate.get("veto_recommended"))
                        except Exception:
                            vetoed_sr_inj = False

                    # A late scan may be the last opportunity to check prices before kickoff.
                    try:
                        start = datetime.fromisoformat(kickoff.replace("Z", "+00:00"))
                    except ValueError:
                        continue
                    if start.tzinfo is None:
                        start = start.replace(tzinfo=timezone.utc)
                    remaining = start - datetime.now(timezone.utc)
                    if not is_live and remaining <= timedelta(0):
                        continue
                    price, close = best_candidate["best_odds"], best_candidate["close_odds"]
                    vetoed_drift = (
                        not is_live and timedelta(0) < remaining <= timedelta(minutes=90)
                        and close > 1 and _soccer_drift_veto(lg.key, best_candidate["side"], price, price / close - 1)
                    )
                    vetoed_any = vetoed_xi or vetoed_sr_inj or vetoed_drift
                    if vetoed_xi:
                        best_candidate["action"] = "VETOED_BY_DEPLETED_XI"
                    elif vetoed_sr_inj:
                        best_candidate["action"] = "VETOED_BY_DEPLETED_SQUAD"
                    elif vetoed_drift:
                        best_candidate["action"] = "VETOED_ADVERSE_RLM_DRIFT"
                    else:
                        best_candidate["action"] = "PAPER_BET"
                    best_candidate["news_signal"] = {
                        "backend": "structured_xi_gate",
                        "net_edge_for_pick": float(sr_inj_gate.get("prob_adjustment") or 0.0),
                        "vetoed": vetoed_any,
                        "injury_gate": sr_inj_gate,
                        "home_positive": 0.0,
                        "home_negative": 0.0,
                        "away_positive": 0.0,
                        "away_negative": 0.0,
                        "headlines": [],
                    }
                    qualifying_picks.append(best_candidate)
                    # Only log pre-match ('pre') fixtures into paper_bets so in-play matches cannot retroactively pollute the ledger
                    if not vetoed_any:
                        if not best_candidate.get("is_live"):
                            # For >1.85 3-way picks across all tiers (or >=1.70 away picks with negative away venue SoT dominance `venue_sot_d < -0.35`,
                            # e.g. Le Mans 1-1 AS Monaco A @ 1.741 where DC_X2 @ 1.22 won)
                            # when a Double-Chance / DNB secondary shield is present, suppress the coin-flip 3-way 1X2 row and log only the shield!
                            v_sot_cand = float((best_candidate.get("factors_tanh_z") or {}).get("venue_sot_d") or 0.0)
                            b_odds_cand = float(best_candidate.get("best_odds") or 0.0)
                            is_nat_comp_cand = lg.key in ("uefa.nations", "fifa.world", "uefa.euro")
                            draws_z_cand = float((best_candidate.get("factors_tanh_z") or {}).get("recent_draws") or 0.0)
                            suppress_3way_ml = bool(
                                (
                                    b_odds_cand > 1.85
                                    or (str(best_candidate.get("side")) == "A" and b_odds_cand >= 1.70 and v_sot_cand < -0.35)
                                    or (is_nat_comp_cand and b_odds_cand >= 1.30 and draws_z_cand < -0.50)
                                )
                                and (best_candidate.get("secondary_opportunities") or [])
                            )
                            best_candidate["suppress_primary_ml"] = suppress_3way_ml
                            # Filtered only after the suppression above, so a risky 1X2 stays hidden even when
                            # its shield has no bookmaker quote and is dropped too
                            best_candidate["secondary_opportunities"] = ledger.verified_opportunities(
                                quotes.price_opportunities(
                                    best_candidate.get("secondary_opportunities"), home, away, "soccer", kickoff
                                )
                            )
                            if not suppress_3way_ml:
                                _upsert_paper_bet(db_path, best_candidate, now_iso)
                            for sec_opp in (best_candidate.get("secondary_opportunities") or [])[:1]:
                                sec_o = float(sec_opp.get("odds") or 0.0)
                                if sec_o > 1.12:
                                    _upsert_paper_bet(
                                        db_path,
                                        {
                                            **best_candidate,
                                            "event_id": f"{eid}::{sec_opp.get('market_type')}",
                                            "side": str(sec_opp.get("side") or "DC_1X"),
                                            "tier": str(sec_opp.get("tier") or "dc_shield"),
                                            "score": float(sec_opp.get("win_prob") or 0.78),
                                            "p_mkt": float(sec_opp.get("win_prob") or 0.78),
                                            "open_odds": sec_o,
                                            "best_odds": sec_o,
                                            "primary_odds": float(sec_opp.get("min_fair_odds") or sec_o),
                                            "close_odds": sec_o,
                                            "price_source": sec_opp.get("price_source") or "estimated",
                                            "odds_provider": sec_opp.get("odds_provider"),
                                        },
                                        now_iso,
                                    )
                    else:
                        # Remove from active PENDING paper_bets ONLY if vetoed by T-60m depleted Starting XI or Squad Injury Gate before kickoff
                        c_del = _open_db(db_path)
                        with ledger.reason(c_del, str(best_candidate.get("action") or "xi_or_injury_veto")):
                            c_del.execute(
                                "DELETE FROM paper_bets WHERE league = ? AND (event_id = ? OR event_id LIKE ?) AND status = 'PENDING'",
                                (lg.key, eid, f"{eid}::%"),
                            )
                        c_del.commit()
                        c_del.close()
                elif (
                    not best_candidate.get("is_live")
                    and raw_oh is not None
                    and raw_oa is not None
                    and len(raw_oh) >= 3
                    and len(raw_oa) >= 3
                ):
                    # Check if this non-qualifying Football favorite is an Overestimated / Paper-Tiger Favorite Fade Trap (`FADE_TRAP`, 60.0% OOS WR, +10.3% ROI)
                    fav_oh_fade = oh if fav_Side_c == "H" else oa
                    dog_oh_fade = oa if fav_Side_c == "H" else oh
                    fav_sot_d_raw = float(
                        np.mean([x["sot_d"] for x in fav_oh_fade])
                        - np.mean([x["sot_d"] for x in dog_oh_fade])
                    )
                    fav_wr5_soc = (
                        float(np.mean([1.0 if float(x.get("gf", 0.0)) > float(x.get("ga", 0.0)) else 0.0 for x in fav_oh_fade[-5:]]))
                        if len(fav_oh_fade) >= 3 and "gf" in fav_oh_fade[0]
                        else None
                    )
                    fav_gd5_soc = (
                        float(np.mean([float(x.get("gf", 0.0)) - float(x.get("ga", 0.0)) for x in fav_oh_fade[-5:]]))
                        if len(fav_oh_fade) >= 3 and "gf" in fav_oh_fade[0]
                        else None
                    )
                    dog_odds_soc = float((best_a if fav_Side_c == "H" else best_h) or 3.5)
                    fade_soc = evaluate_paper_tiger_fade(
                        sport_slug="soccer",
                        home=home,
                        away=away,
                        fav_side=fav_Side_c,
                        fav_odds=float(best_candidate.get("best_odds") or 1.85),
                        dog_odds=dog_odds_soc,
                        draw_odds=float(best_d or 3.5),
                        eff_diff_fav=fav_sot_d_raw,
                        fav_win_rate_5=fav_wr5_soc,
                        fav_goal_diff=fav_gd5_soc,
                        league=lg.key,
                    )
                    if fade_soc:
                        fade_soc = next(iter(quotes.price_opportunities([fade_soc], home, away, "soccer", kickoff)), None)
                    if fade_soc and fade_soc.get("price_source") == "bookmaker":
                        best_candidate["tier"] = "fade_trap"
                        best_candidate["action"] = "PAPER_BET"
                        best_candidate["suppress_primary_ml"] = True
                        best_candidate["secondary_opportunities"] = [fade_soc]
                        qualifying_picks.append(best_candidate)
                        _upsert_paper_bet(
                            db_path,
                            {
                                **best_candidate,
                                "event_id": f"{eid}::{fade_soc['market_type']}",
                                "side": str(fade_soc["side"]),
                                "tier": "fade_trap",
                                "score": float(fade_soc["win_prob"]),
                                "p_mkt": round(1.0 / max(float(fade_soc["odds"]) * 1.04, 1.05), 4),
                                "open_odds": float(fade_soc["odds"]),
                                "best_odds": float(fade_soc["odds"]),
                                "primary_odds": float(fade_soc["min_fair_odds"]),
                                "close_odds": float(fade_soc["odds"]),
                                "price_source": fade_soc.get("price_source") or "estimated",
                                "odds_provider": fade_soc.get("odds_provider"),
                            },
                            now_iso,
                        )

    for c in qualifying_picks + evaluated_fixtures:
        if c.get("secondary_opportunities"):
            c["secondary_opportunities"] = ledger.verified_opportunities(c["secondary_opportunities"])

    disabled_sports = _load_disabled_sports(db_path)
    if "soccer" in disabled_sports:
        qualifying_picks = []
        evaluated_fixtures = []
    else:
        evaluated_fixtures.sort(key=lambda x: -x["score"])
        qualifying_picks.sort(key=lambda x: -x["score"])
    tennis_picks = [] if "tennis" in disabled_sports else scan_upcoming_tennis(db_path, days_ahead=min(days_ahead, 3), start_date=start_date)
    other_sport_picks = scan_upcoming_other_sports(
        db_path, days_ahead=min(days_ahead, 4), start_date=start_date
    )
    recommended_doubles = build_recommended_2leg_doubles(qualifying_picks, tennis_picks, other_sport_picks)
    for d_combo in recommended_doubles:
        _upsert_paper_combo(db_path, d_combo, now_iso)

    # Also log qualifying Tennis Bankers (WinProb >= 0.70, odds > 1.10, form_6m_diff >= -0.15) and Major Sport Picks into paper_bets
    for tp in tennis_picks:
        t_odds = float(tp.get("best_odds") or tp.get("target_ev3_odds") or 0.0)
        t_open = float(tp.get("open_odds") or t_odds)
        t_form = float((tp.get("factors") or {}).get("form_6m_diff", 0.0))
        sp_pred = tp.get("set_score_prediction") or {}
        t_esc_str = (
            f"Sets {sp_pred['straight_sets_score']} ({sp_pred['straight_sets_prob']*100:.1f}%, Fair {sp_pred['straight_sets_fair_odds']:.2f})"
            if sp_pred.get("straight_sets_score")
            else None
        )
        if tp.get("win_prob", 0.0) >= 0.70 and float(tp.get("min_fair_odds") or 0.0) > 1.10 and t_odds > 1.10 and t_form >= -0.15:
            t_side = "H" if tp["pick"] == tp["player_1"] else "A"
            _upsert_paper_bet(
                db_path,
                {
                    "league": tp["tour"].lower(),
                    "event_id": tp["event_id"],
                    "kickoff": tp["kickoff"],
                    "time_valid": tp.get("time_valid", True),
                    "competition_logo": tp.get("competition_logo"),
                    "home": tp["player_1"],
                    "away": tp["player_2"],
                    "home_logo": tp.get("home_logo") or tp.get("home_flag"),
                    "away_logo": tp.get("away_logo") or tp.get("away_flag"),
                    "side": t_side,
                    "tier": tp["tier"],
                    "score": tp["win_prob"],
                    "p_mkt": tp["win_prob"],
                    "open_odds": t_open,
                    "best_odds": t_odds,
                    "primary_odds": tp["min_fair_odds"],
                    "close_odds": t_odds,
                    "synthetic_dc_odds": None,
                    "exact_score_pred": t_esc_str,
                    "factors_tanh_z": tp.get("factors") or {},
                    "news_signal": {"backend": "tennis_surface_game_model"},
                    "price_source": "bookmaker" if tp.get("best_odds") else "estimated",
                },
                now_iso,
            )
            for sec_opp in (tp.get("secondary_opportunities") or [])[:1]:
                sec_o = float(sec_opp.get("odds") or 0.0)
                if sec_o > 1.12:
                    _upsert_paper_bet(
                        db_path,
                        {
                            "league": tp["tour"].lower(),
                            "event_id": f"{tp['event_id']}::{sec_opp.get('market_type')}",
                            "kickoff": tp["kickoff"],
                            "time_valid": tp.get("time_valid", True),
                            "competition_logo": tp.get("competition_logo"),
                            "home": tp["player_1"],
                            "away": tp["player_2"],
                            "home_logo": tp.get("home_logo") or tp.get("home_flag"),
                            "away_logo": tp.get("away_logo") or tp.get("away_flag"),
                            "side": str(sec_opp.get("side") or f"PLUS15_{t_side}"),
                            "tier": str(sec_opp.get("tier") or "set_shield"),
                            "score": float(sec_opp.get("win_prob") or 0.85),
                            "p_mkt": float(sec_opp.get("win_prob") or 0.85),
                            "open_odds": sec_o,
                            "best_odds": sec_o,
                            "primary_odds": float(sec_opp.get("min_fair_odds") or sec_o),
                            "close_odds": sec_o,
                            "synthetic_dc_odds": None,
                            "exact_score_pred": t_esc_str,
                            "factors_tanh_z": tp.get("factors") or {},
                            "news_signal": {"backend": "tennis_secondary_market"},
                            "price_source": sec_opp.get("price_source") or "estimated",
                            "odds_provider": sec_opp.get("odds_provider"),
                        },
                        now_iso,
                    )

    for op in other_sport_picks:
        if float(op.get("best_odds") or 0.0) > 1.10:
            _upsert_paper_bet(
                db_path,
                {
                    "league": op["league"].lower(),
                    "event_id": op["event_id"],
                    "kickoff": op["kickoff"],
                    "time_valid": op.get("time_valid", True),
                    "competition_logo": op.get("competition_logo"),
                    "home": op["home"],
                    "away": op["away"],
                    "home_logo": op.get("home_logo"),
                    "away_logo": op.get("away_logo"),
                    "side": op["side"],
                    "tier": op["tier"],
                    "score": op["p_model"],
                    "p_mkt": op["p_mkt"],
                    "open_odds": op["best_odds"],
                    "best_odds": op["best_odds"],
                    "primary_odds": op["best_odds"],
                    "close_odds": op["best_odds"],
                    "synthetic_dc_odds": None,
                    "factors_tanh_z": {"p_model": op["p_model"], "p_mkt": op["p_mkt"], "ev_pct": op["ev_pct"]},
                    "news_signal": {"backend": "elo_margin_blend"},
                    "price_source": op.get("price_source"),
                    "odds_provider": op.get("odds_provider"),
                },
                now_iso,
            )
            for sec_opp in (op.get("secondary_opportunities") or [])[:1]:
                sec_o = float(sec_opp.get("odds") or 0.0)
                if sec_o > 1.12:
                    sec_mkt = str(sec_opp.get("market_type") or "")
                    sec_eid = f"{op['event_id']}::{sec_mkt}"
                    # Prevent duplicate PENDING totals rows on the same match when the O/U line moves by 0.5–1.0 pts
                    if sec_mkt.startswith(("OVER_", "UNDER_")) and sec_mkt.endswith(("_POINTS", "_GOALS", "_RUNS")):
                        dir_p, unit_p = sec_mkt.split("_", 1)[0], sec_mkt.rsplit("_", 1)[-1]
                        c_tot = _open_db(db_path)
                        with ledger.reason(c_tot, "line_moved_replaced"):
                            c_tot.execute(
                                "DELETE FROM paper_bets WHERE league = ? AND event_id LIKE ? AND event_id != ? AND status = 'PENDING'",
                                (op["league"].lower(), f"{op['event_id']}::{dir_p}_%_{unit_p}", sec_eid),
                            )
                        c_tot.commit()
                        c_tot.close()
                    _upsert_paper_bet(
                        db_path,
                        {
                            "league": op["league"].lower(),
                            "event_id": sec_eid,
                            "kickoff": op["kickoff"],
                            "time_valid": op.get("time_valid", True),
                            "competition_logo": op.get("competition_logo"),
                            "home": op["home"],
                            "away": op["away"],
                            "home_logo": op.get("home_logo"),
                            "away_logo": op.get("away_logo"),
                            "side": str(sec_opp.get("side") or "OVER_GOALS_6.0"),
                            "tier": str(sec_opp.get("tier") or "totals_over"),
                            "score": float(sec_opp.get("win_prob") or 0.58),
                            "p_mkt": float(sec_opp.get("win_prob") or 0.58),
                            "open_odds": sec_o,
                            "best_odds": sec_o,
                            "primary_odds": float(sec_opp.get("min_fair_odds") or sec_o),
                            "close_odds": sec_o,
                            "synthetic_dc_odds": None,
                            "factors_tanh_z": {"p_model": sec_opp.get("win_prob"), "ev_pct": sec_opp.get("ev_pct")},
                            "news_signal": {"backend": "totals_secondary_market"},
                            "price_source": sec_opp.get("price_source") or "estimated",
                            "odds_provider": sec_opp.get("odds_provider"),
                        },
                        now_iso,
                    )

    # Retroactive Re-Validation Gate: remove any pre-match PENDING soccer/tennis/US-sport bet in the scanned window
    # that no longer qualifies under the upgraded Court-Acclimatization / Market-Blend EV / Secondary-Soccer / NBA-NHL gates
    valid_soccer_eids = {
        (p["league"], str(p["event_id"]).split("::", 1)[0])
        for p in qualifying_picks
        if p.get("action") == "PAPER_BET" and not p.get("is_live")
    }
    valid_tennis_eids = {
        (tp["tour"].lower(), str(tp["event_id"]).split("::", 1)[0])
        for tp in tennis_picks
        if tp.get("win_prob", 0.0) >= 0.70 and float(tp.get("min_fair_odds") or 0.0) > 1.10
    }
    valid_other_eids = {
        (op["league"].lower(), str(op["event_id"]).split("::", 1)[0])
        for op in other_sport_picks
        if float(op.get("best_odds") or 0.0) > 1.10
    }
    valid_leg_matches = (
        {f"{p['home']} vs {p['away']}" for p in qualifying_picks if p.get("action") == "PAPER_BET"}
        | {f"{tp['player_1']} vs {tp['player_2']}" for tp in tennis_picks}
        | {f"{op['home']} vs {op['away']}" for op in other_sport_picks}
    )
    soccer_max_iso = (base_dt + timedelta(days=days_ahead + 1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    tennis_max_iso = (base_dt + timedelta(days=min(days_ahead, 3) + 1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    other_max_iso = (base_dt + timedelta(days=min(days_ahead, 4) + 1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    c_rev = _open_db(db_path)
    c_rev.row_factory = sqlite3.Row
    ledger.set_reason(c_rev, "rescan_no_longer_qualifies")
    for r_pend in c_rev.execute(
        "SELECT league, event_id, kickoff, is_live, live_score, clv_pct, tier, price_source FROM paper_bets WHERE status = 'PENDING'",
    ).fetchall():
        lg_p = r_pend["league"].lower()
        eid_p = str(r_pend["event_id"])
        base_eid_p = eid_p.split("::", 1)[0]
        ko_p = str(r_pend["kickoff"])
        l_sc_p = str(r_pend["live_score"] or "")
        clv_p = float(r_pend["clv_pct"] or 0.0)
        is_really_live = bool(r_pend["is_live"]) and "About to start" not in l_sc_p and "Not started" not in l_sc_p
        # Purge any PENDING row whose market price collapsed (CLV <= -0.35, e.g. unrated debut player vs 1.01 favorite)
        if clv_p <= -0.35:
            c_rev.execute("DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND status = 'PENDING'", (r_pend["league"], eid_p))
            continue
        if is_really_live or ko_p <= now_iso:
            continue
        # Issued before the quote rule: scans no longer produce these, so their absence says nothing about them
        if not ledger.publishable(dict(r_pend)):
            continue
        if lg_p in ("atp", "wta") and ko_p <= tennis_max_iso and (lg_p, base_eid_p) not in valid_tennis_eids:
            c_rev.execute("DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND status = 'PENDING'", (r_pend["league"], eid_p))
        elif lg_p in ("nba", "wnba", "ncaam", "ncaaw", "nbl", "fiba", "nhl", "nfl", "mlb", "table_tennis", "handball", "darts", "snooker", "mma", "curling", "wvolleyball", "mvolleyball") and ko_p <= other_max_iso and (lg_p, base_eid_p) not in valid_other_eids:
            c_rev.execute("DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND status = 'PENDING'", (r_pend["league"], eid_p))
        elif lg_p in leagues and ko_p <= soccer_max_iso and (lg_p, base_eid_p) not in valid_soccer_eids:
            c_rev.execute("DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND status = 'PENDING'", (r_pend["league"], eid_p))
    # Also purge any PENDING 2-leg combo in paper_combos where an unplayed future leg was withdrawn/redrawn or vetoed
    for r_cb in c_rev.execute("SELECT combo_id, leg1_json, leg2_json, leg1_hit, leg2_hit FROM paper_combos WHERE status = 'PENDING'").fetchall():
        l1_d = json.loads(r_cb["leg1_json"])
        l2_d = json.loads(r_cb["leg2_json"])
        drop_cb = False
        for l_obj, l_hit in ((l1_d, r_cb["leg1_hit"]), (l2_d, r_cb["leg2_hit"])):
            l_ko = str(l_obj.get("kickoff") or "")
            l_m = str(l_obj.get("match") or "")
            if l_hit is None and (l_ko > now_iso or "Katie Boulter vs Sayaka Ishii" in l_m) and l_m not in valid_leg_matches:
                drop_cb = True
        if drop_cb:
            c_rev.execute("DELETE FROM paper_combos WHERE combo_id = ? AND status = 'PENDING'", (r_cb["combo_id"],))
    ledger.clear_reason(c_rev)
    c_rev.commit()
    c_rev.close()

    # Run settlement once more in case any logged bets already finished in `matches`
    settled_n += settle_pending_paper_bets(db_path)
    settle_pending_paper_combos(db_path)
    ledger_summary = get_paper_ledger_summary(db_path)
    report = {
        "generated_at": now_iso,
        "thresholds": {k: round(v, 4) for k, v in thresholds.items()},
        "backtest_risk": backtest_risk,
        "settled_this_run": settled_n,
        "evaluated_upcoming_count": len(evaluated_fixtures),
        "qualifying_picks_count": len(qualifying_picks),
        "qualifying_picks": qualifying_picks,
        "tennis_picks_count": len(tennis_picks),
        "tennis_picks": tennis_picks,
        "other_sport_picks_count": len(other_sport_picks),
        "other_sport_picks": other_sport_picks,
        "recommended_doubles": recommended_doubles,
        "all_evaluated_upcoming": evaluated_fixtures,
        "paper_ledger": ledger_summary,
    }
    if export_json_path:
        export_json_path.parent.mkdir(parents=True, exist_ok=True)
        _tmp_rec = export_json_path.with_suffix(".json.tmp")
        _tmp_rec.write_text(json.dumps(report, indent=2), encoding="utf-8")
        _tmp_rec.replace(export_json_path)
    return report


def _upsert_paper_bet(db_path: Path, pick: dict[str, Any], now_iso: str) -> None:
    """Insert a new paper bet or update `latest_close_odds` and `clv_pct` if already logged."""
    conn = _open_db(db_path)
    conn.row_factory = sqlite3.Row
    cols = {r[1] for r in conn.execute("PRAGMA table_info(paper_bets)").fetchall()}
    for col_name, col_type in (
        ("settled_score", "TEXT"),
        ("exact_score_pred", "TEXT"),
        ("exact_score_hit", "INTEGER"),
        ("notified_at", "TEXT"),
        ("time_valid", "INTEGER DEFAULT 1"),
        ("comp_logo", "TEXT"),
        ("home_logo", "TEXT"),
        ("away_logo", "TEXT"),
        ("model_prob", "REAL"),
        ("odds_provider", "TEXT"),
    ):
        if col_name not in cols:
            conn.execute(f"ALTER TABLE paper_bets ADD COLUMN {col_name} {col_type}")
    ledger.ensure_ledger(conn)

    t_valid_int = 0 if (pick.get("time_valid") is False or str(pick.get("kickoff") or "").endswith("T04:00Z")) else 1
    esc_pred_str = pick.get("exact_score_pred")
    if not esc_pred_str and isinstance(pick.get("exact_score_prediction"), dict):
        ep = pick["exact_score_prediction"]
        if ep.get("top_exact_score"):
            esc_pred_str = f"{ep['top_exact_score']} ({ep['top_exact_prob']*100:.1f}%) | Cluster {ep['cluster_3_scores']} ({ep['cluster_3_prob']*100:.1f}%)"

    def _canon_sec_family(eid_s: str) -> tuple[str, str | None]:
        import re

        if "::" not in eid_s:
            return eid_s, None
        base_id, mkt_part = eid_s.split("::", 1)
        fam = re.sub(r"_[0-9]+(?:\.[0-9]+)?_", "_", mkt_part.upper())
        return base_id, fam

    target_eid = str(pick["event_id"])
    existing = conn.execute(
        "SELECT event_id, logged_best_odds, logged_primary_odds, open_odds, logged_at FROM paper_bets WHERE league = ? AND event_id = ?",
        (pick["league"], target_eid),
    ).fetchone()
    if not existing and "::" in target_eid:
        base_id, fam_key = _canon_sec_family(target_eid)
        if fam_key:
            for cand_r in conn.execute(
                "SELECT event_id, logged_best_odds, logged_primary_odds, open_odds, logged_at FROM paper_bets WHERE league = ? AND event_id LIKE ? AND status = 'PENDING'",
                (pick["league"], f"{base_id}::%"),
            ).fetchall():
                _, cand_fam = _canon_sec_family(str(cand_r["event_id"]))
                if cand_fam == fam_key:
                    existing = cand_r
                    target_eid = str(cand_r["event_id"])
                    break

    cur_close = pick["close_odds"] or pick["best_odds"]
    c_logo = pick.get("competition_logo") or pick.get("comp_logo")
    h_logo = pick.get("home_logo")
    a_logo = pick.get("away_logo")
    if existing:
        logged_best = float(existing["logged_best_odds"])
        # CLV % = (logged_best_odds / latest_close_odds) - 1.0
        clv_pct = (logged_best / cur_close) - 1.0 if cur_close > 1.0 else 0.0
        conn.execute(
            """
            UPDATE paper_bets
            SET kickoff = ?, time_valid = ?, latest_close_odds = ?, clv_pct = ?, composite_score = ?, tier = ?,
                exact_score_pred = COALESCE(?, exact_score_pred),
                comp_logo = COALESCE(?, comp_logo),
                home_logo = COALESCE(?, home_logo),
                away_logo = COALESCE(?, away_logo),
                factor_breakdown_json = ?, news_signal_json = ?, updated_at = ?
            WHERE league = ? AND event_id = ? AND status = 'PENDING'
            """,
            (
                pick["kickoff"],
                t_valid_int,
                cur_close,
                clv_pct,
                pick["score"],
                pick["tier"],
                esc_pred_str,
                c_logo,
                h_logo,
                a_logo,
                json.dumps(pick["factors_tanh_z"]),
                json.dumps(pick.get("news_signal")),
                now_iso,
                pick["league"],
                target_eid,
            ),
        )
        # Also overwrite any stale SofaScore or unverified tennis image URLs with verified ESPN Core v2 / CDN URLs
        if h_logo or a_logo:
            conn.execute(
                "UPDATE paper_bets SET home_logo = ?, away_logo = ? WHERE league = ? AND event_id = ?",
                (h_logo, a_logo, pick["league"], target_eid),
            )
    else:
        # Unverified secondary/fade prices are never published (match winners are unaffected)
        if not ledger.publishable(pick):
            conn.close()
            return
        # Never insert a brand-new paper bet at or after kickoff (prevents stale pre-match odds & missed T-60m XI/RLM
        # gates when ESPN's scoreboard `state` lags at `'pre'` past kickoff: post-kickoff rows went -25.3% ROI / -4.81u since Nov 28).
        try:
            _ko_str = str(pick.get("kickoff") or "").strip()
            if _ko_str and now_iso:
                _ko_dt = datetime.fromisoformat(_ko_str.replace("Z", "+00:00"))
                _now_dt = datetime.fromisoformat(str(now_iso).replace("Z", "+00:00"))
                if _now_dt >= _ko_dt:
                    conn.close()
                    return
        except Exception:
            pass
        # Cap non-fade secondary bets at <= 1 PENDING row per (league, base_event_id) to avoid stacking 3-4 correlated bets on one match
        if "::" in target_eid and str(pick.get("tier") or "").lower() != "fade_trap":
            base_id_cap = target_eid.split("::", 1)[0]
            existing_sec = conn.execute(
                "SELECT event_id FROM paper_bets WHERE league = ? AND event_id LIKE ? AND status = 'PENDING' AND tier != 'fade_trap'",
                (pick["league"], f"{base_id_cap}::%"),
            ).fetchone()
            if existing_sec:
                conn.close()
                return
        open_o = pick["open_odds"] or pick["best_odds"]
        # Initial CLV vs opening odds if open_odds is present
        clv_pct = (pick["best_odds"] / cur_close) - 1.0 if cur_close > 1.0 else 0.0
        conn.execute(
            """
            INSERT INTO paper_bets (
                league, event_id, kickoff, time_valid, home, away, comp_logo, home_logo, away_logo,
                side, tier, composite_score, p_mkt, open_odds, logged_best_odds, logged_primary_odds,
                latest_close_odds, clv_pct, synthetic_dc_odds, exact_score_pred, factor_breakdown_json,
                news_signal_json, logged_at, updated_at, status, price_source, model_version, model_prob, odds_provider
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'PENDING',?,?,?,?)
            """,
            (
                pick["league"],
                pick["event_id"],
                pick["kickoff"],
                t_valid_int,
                pick["home"],
                pick["away"],
                c_logo,
                h_logo,
                a_logo,
                pick["side"],
                pick["tier"],
                pick["score"],
                pick["p_mkt"],
                open_o,
                pick["best_odds"],
                pick["primary_odds"],
                cur_close,
                clv_pct,
                pick["synthetic_dc_odds"],
                esc_pred_str,
                json.dumps(pick["factors_tanh_z"]),
                json.dumps(pick.get("news_signal")),
                now_iso,
                now_iso,
                pick.get("price_source") or ledger.default_price_source(pick["event_id"], pick["tier"]),
                ledger.model_version(),
                # `score` is a probability for secondary/fade and probability-scored sports; soccer primaries carry `p_model`
                pick["score"] if "::" in str(pick["event_id"]) or str(pick["league"]).lower() in ledger.PROB_SCORE_LEAGUES
                else pick.get("p_model"),
                pick.get("odds_provider"),
            ),
        )
    conn.commit()
    conn.close()


def refresh_t60_starting_xi_gates(db_path: Path) -> list[dict[str, Any]]:
    """Inspect all pending paper bets kicking off within the next 90 minutes across ALL 10 sports:
      1. **T-60m Closing-Line Steam & Reverse-Line-Movement (RLM) Guard (All Sports):**
         Fetches live closing odds from Sportradar (`Tipico` + `UOF`), SofaScore (`Tennis`), or ESPN (`Soccer` / `US Sports`).
         Updates `latest_close_odds` and `clv_pct = (logged_best_odds / close_odds) - 1.0`.
         If the market price drifts out against our pick by `>= 6.0%` (`clv_pct <= -0.06`, indicating a late star scratch or sharp RLM steam),
         purges the pick from active `PENDING` `paper_bets` and records `VETOED_ADVERSE_RLM_DRIFT`.
      2. **T-60m Rapid-Fire Session Momentum Re-Validation (`darts`, `table_tennis`):**
         Purges any pending pick if the backed player just lost a match within the last 3.5 hours before kickoff (`VETOED_SESSION_LOSS`).
      3. **T-60m Official Starting XI Gate (`soccer`):**
         Purges any pending Football pick if `evaluate_starting_xi_gate` flags `VETOED_DEPLETED_XI` or `VETOED_DEPLETED_DEFENSE`."""
    if not db_path.exists():
        return []
    conn = _open_db(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(PAPER_SCHEMA)
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    min_t60_iso = (now_dt + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    soon_iso = (now_dt + timedelta(minutes=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = conn.execute(
        f"""
        SELECT * FROM paper_bets
        WHERE status = 'PENDING' AND is_live = 0
          AND julianday(kickoff) > julianday(?) AND julianday(kickoff) <= julianday(?)
          AND (julianday(kickoff) >= julianday(?) OR league IN ({','.join('?' for _ in EXPANDED_SOCCER_LEAGUES)}))
        """,
        (now_iso, soon_iso, min_t60_iso, *EXPANDED_SOCCER_LEAGUES),
    ).fetchall()
    conn.close()
    if not rows:
        return []

    has_soccer_rows = any(
        r["league"].lower() not in ("atp", "wta", "nba", "wnba", "ncaam", "ncaaw", "nbl", "fiba", "nhl", "nfl", "mlb", "darts", "table_tennis", "handball", "snooker", "mma", "curling")
        for r in rows
    )
    xi_hist = (
        _build_team_player_attack_history(db_path, db_path.parent / "cache", leagues=EXPANDED_SOCCER_LEAGUES)
        if has_soccer_rows
        else {}
    )
    vetoed_alerts: list[dict[str, Any]] = []
    confirmed_updates: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        lg, eid = r["league"], str(r["event_id"])
        lg_l = lg.lower()
        base_eid = eid.split("::", 1)[0]
        backed = r["home"] if r["side"] == "H" else r["away"]
        logged_best = float(r["logged_best_odds"] or 1.25)

        if lg_l in ("darts", "table_tennis", "handball", "curling", "snooker", "mma"):
            try:
                from .sportradar_statshub import (
                    fetch_live_match_timelinedelta,
                    fetch_statshub_gismo,
                    lookup_sportradar_daily_odds,
                )

                if lg_l in ("darts", "table_tennis"):
                    clean_mid_t60 = base_eid.replace("sr_", "") if base_eid.startswith("sr_") else None
                    sr_d = fetch_live_match_timelinedelta(
                        r["home"],
                        r["away"],
                        sport=lg_l,
                        date_ymd=str(r["kickoff"])[:10],
                        sr_match_id=clean_mid_t60,
                    )
                    is_h_pick_t60 = str(r["side"]).upper() in ("H", "PLUS15_H")
                    fav_uid = sr_d.get("home_uid") if is_h_pick_t60 else sr_d.get("away_uid")
                    dog_uid = sr_d.get("away_uid") if is_h_pick_t60 else sr_d.get("home_uid")
                    if not fav_uid and clean_mid_t60 and clean_mid_t60.isdigit():
                        mf_t60 = fetch_statshub_gismo("stats_match_form", clean_mid_t60, ttl_sec=60.0) or {}
                        tf_t60 = mf_t60.get("teams") or {}
                        h_u_f = (((tf_t60.get("home") or {}).get("team")) or {}).get("uid")
                        a_u_f = (((tf_t60.get("away") or {}).get("team")) or {}).get("uid")
                        fav_uid = h_u_f if is_h_pick_t60 else a_u_f
                        dog_uid = a_u_f if is_h_pick_t60 else h_u_f
                    ko_uts = int(datetime.fromisoformat(str(r["kickoff"]).replace("Z", "+00:00")).timestamp())
                    if dog_uid:
                        lx_dog = fetch_statshub_gismo("stats_team_lastx", f"{dog_uid}/5", ttl_sec=60.0) or {}
                        dog_ms = [
                            mx
                            for mx in (lx_dog.get("matches") or [])
                            if int(((mx.get("time") or {}).get("uts")) or 0) < ko_uts
                            and str(mx.get("_id")) != (clean_mid_t60 or "")
                        ]
                        dog_ms.sort(key=lambda mx: int(((mx.get("time") or {}).get("uts")) or 0), reverse=True)
                        if len(dog_ms) >= 3:
                            dog_w3 = 0
                            for dmx in dog_ms[:3]:
                                dtms = dmx.get("teams") or {}
                                dih = ((dtms.get("home") or {}).get("uid") == dog_uid)
                                drh = int(((dmx.get("result") or {}).get("home")) or 0)
                                dra = int(((dmx.get("result") or {}).get("away")) or 0)
                                if (drh if dih else dra) > (dra if dih else drh):
                                    dog_w3 += 1
                            if dog_w3 >= 3:
                                c_del = _open_db(db_path)
                                c_del.execute("DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND status = 'PENDING'", (lg, eid))
                                c_del.commit()
                                c_del.close()
                                vetoed_alerts.append({
                                    "league": lg,
                                    "event_id": eid,
                                    "home": r["home"],
                                    "away": r["away"],
                                    "backed_team": backed,
                                    "status": "VETOED_DOG_WIN_STREAK",
                                    "attack_share": None,
                                })
                                continue
                    if fav_uid:
                        lx_d = fetch_statshub_gismo("stats_team_lastx", f"{fav_uid}/5", ttl_sec=60.0) or {}
                        prior_ms = [
                            mx
                            for mx in (lx_d.get("matches") or [])
                            if int(((mx.get("time") or {}).get("uts")) or 0) < ko_uts
                            and str(mx.get("_id")) != (clean_mid_t60 or "")
                        ]
                        prior_ms.sort(key=lambda mx: int(((mx.get("time") or {}).get("uts")) or 0), reverse=True)
                        if prior_ms:
                            m0 = prior_ms[0]
                            m0_uts = int(((m0.get("time") or {}).get("uts")) or 0)
                            if (ko_uts - m0_uts) <= int(3.5 * 3600):
                                tms_0 = m0.get("teams") or {}
                                is_h0 = ((tms_0.get("home") or {}).get("uid") == fav_uid)
                                rh0 = int(((m0.get("result") or {}).get("home")) or 0)
                                ra0 = int(((m0.get("result") or {}).get("away")) or 0)
                                my_s0 = rh0 if is_h0 else ra0
                                op_s0 = ra0 if is_h0 else rh0
                                is_sub45m_5set = (ko_uts - m0_uts) <= 2700 and (my_s0 + op_s0) >= 5 and lg_l == "table_tennis"
                                if (my_s0 < op_s0 and (my_s0 + op_s0) > 0) or is_sub45m_5set:
                                    c_del = _open_db(db_path)
                                    c_del.execute("DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND status = 'PENDING'", (lg, eid))
                                    c_del.commit()
                                    c_del.close()
                                    vetoed_alerts.append({
                                        "league": lg,
                                        "event_id": eid,
                                        "home": r["home"],
                                        "away": r["away"],
                                        "backed_team": backed,
                                        "status": "VETOED_5SET_FATIGUE" if is_sub45m_5set else "VETOED_SESSION_LOSS",
                                        "attack_share": None,
                                    })
                                    continue
                            # Also veto if the backed player entered a >=2 match losing streak from earlier today (within 18h)
                            if len(prior_ms) >= 2 and (ko_uts - m0_uts) <= int(18.0 * 3600):
                                losses_top2 = 0
                                for mx2 in prior_ms[:2]:
                                    t2 = mx2.get("teams") or {}
                                    ih2 = ((t2.get("home") or {}).get("uid") == fav_uid)
                                    rh2 = int(((mx2.get("result") or {}).get("home")) or 0)
                                    ra2 = int(((mx2.get("result") or {}).get("away")) or 0)
                                    if (rh2 if ih2 else ra2) < (ra2 if ih2 else rh2) and (rh2 + ra2) > 0:
                                        losses_top2 += 1
                                if losses_top2 >= 2:
                                    c_del = _open_db(db_path)
                                    c_del.execute("DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND status = 'PENDING'", (lg, eid))
                                    c_del.commit()
                                    c_del.close()
                                    vetoed_alerts.append({
                                        "league": lg,
                                        "event_id": eid,
                                        "home": r["home"],
                                        "away": r["away"],
                                        "backed_team": backed,
                                        "status": "VETOED_SESSION_LOSS_STREAK",
                                        "attack_share": None,
                                    })
                                    continue

                # Check live closing odds & RLM drift for European sports
                if r["side"] in ("H", "A"):
                    sr_o = lookup_sportradar_daily_odds(r["home"], r["away"], sport=lg_l, date_ymd=str(r["kickoff"])[:10])
                    cur_close_sr = sr_o.get("odds_home") if r["side"] == "H" else sr_o.get("odds_away")
                    if cur_close_sr and float(cur_close_sr) > 1.01:
                        clv_sr = (logged_best / float(cur_close_sr)) - 1.0
                        if clv_sr <= -0.06:
                            c_del = _open_db(db_path)
                            c_del.execute("DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND status = 'PENDING'", (lg, eid))
                            c_del.commit()
                            c_del.close()
                            vetoed_alerts.append({
                                "league": lg,
                                "event_id": eid,
                                "home": r["home"],
                                "away": r["away"],
                                "backed_team": backed,
                                "status": "VETOED_ADVERSE_RLM_DRIFT",
                                "attack_share": None,
                            })
                        else:
                            c_upd = _open_db(db_path)
                            c_upd.execute(
                                "UPDATE paper_bets SET latest_close_odds = ?, clv_pct = ?, updated_at = ? WHERE league = ? AND event_id = ? AND status = 'PENDING'",
                                (round(float(cur_close_sr), 3), clv_sr, now_iso, lg, eid),
                            )
                            c_upd.commit()
                            c_upd.close()
            except Exception:
                pass
            continue

        if lg_l in ("atp", "wta"):
            if r["side"] in ("H", "A") or str(r["side"]).startswith("PLUS15_"):
                try:
                    ymd_t = str(r["kickoff"])[:10].replace("-", "")
                    sf_o = _fetch_sofascore_tennis_odds(r["home"], r["away"], ymd_t)
                    is_h_side = r["side"] in ("H", "PLUS15_H")
                    cur_close_t = sf_o.get("odds_p1") if is_h_side else sf_o.get("odds_p2")
                    pick_rest_t = sf_o.get("p1_rest_hours") if is_h_side else sf_o.get("p2_rest_hours")
                    opp_rest_t = sf_o.get("p2_rest_hours") if is_h_side else sf_o.get("p1_rest_hours")
                    pick_f5_t = sf_o.get("p1_last5_win_rate") if is_h_side else sf_o.get("p2_last5_win_rate")
                    opp_f5_t = sf_o.get("p2_last5_win_rate") if is_h_side else sf_o.get("p1_last5_win_rate")
                    # T-60m Tennis Dynamic Rest, Court-Acclimatization & Form Re-Verification:
                    # 1. If backed ML favorite has < 26.5h turnaround on a sub-72% pick, veto ML (keep +1.5 Sets Shield)
                    # 2. If opponent has already played & won a round in this tournament within the last 55h while favorite has been idle (>96h rest,
                    #    meaning `tourn_wins_diff <= -1` now that the previous round has completed, e.g. Buse vs Medvedev & Etcheverry vs De Minaur), veto!
                    is_t60_court_deficit = (
                        isinstance(opp_rest_t, (int, float))
                        and 14.0 <= float(opp_rest_t) <= 60.0
                        and (pick_rest_t is None or float(pick_rest_t) >= 90.0)
                        and float(r["composite_score"] or 0.72) < 0.78
                    )
                    is_t60_short_rest_ml = (
                        r["side"] in ("H", "A")
                        and isinstance(pick_rest_t, (int, float))
                        and float(pick_rest_t) <= 26.5
                        and float(r["composite_score"] or 0.72) < 0.72
                    )
                    is_t60_form_collapse = (
                        pick_f5_t is not None
                        and opp_f5_t is not None
                        and float(pick_f5_t) <= 0.25
                        and float(opp_f5_t) >= 0.60
                    )
                    if is_t60_court_deficit or is_t60_short_rest_ml or is_t60_form_collapse:
                        c_del = _open_db(db_path)
                        c_del.execute("DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND status = 'PENDING'", (lg, eid))
                        c_del.commit()
                        c_del.close()
                        vetoed_alerts.append({
                            "league": lg,
                            "event_id": eid,
                            "home": r["home"],
                            "away": r["away"],
                            "backed_team": backed,
                            "status": "VETOED_T60_COURT_ACCLIMATIZATION" if is_t60_court_deficit else "VETOED_SHORT_TURNAROUND_DOGFIGHT",
                            "attack_share": None,
                        })
                        continue
                    if r["side"] in ("H", "A") and cur_close_t and float(cur_close_t) > 1.01:
                        clv_t = (logged_best / float(cur_close_t)) - 1.0
                        if clv_t <= -0.06:
                            c_del = _open_db(db_path)
                            c_del.execute("DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND status = 'PENDING'", (lg, eid))
                            c_del.commit()
                            c_del.close()
                            vetoed_alerts.append({
                                "league": lg,
                                "event_id": eid,
                                "home": r["home"],
                                "away": r["away"],
                                "backed_team": backed,
                                "status": "VETOED_ADVERSE_RLM_DRIFT",
                                "attack_share": None,
                            })
                        else:
                            c_upd = _open_db(db_path)
                            c_upd.execute(
                                "UPDATE paper_bets SET latest_close_odds = ?, clv_pct = ?, updated_at = ? WHERE league = ? AND event_id = ? AND status = 'PENDING'",
                                (round(float(cur_close_t), 3), clv_t, now_iso, lg, eid),
                            )
                            c_upd.commit()
                            c_upd.close()
                except Exception:
                    pass
            continue

        if lg_l in ("nba", "wnba", "ncaam", "ncaaw", "nbl", "fiba", "nhl", "nfl", "mlb"):
            if r["side"] in ("H", "A"):
                try:
                    sp_map_us = {"nhl": "hockey", "nfl": "football", "mlb": "baseball"}
                    sp_us = sp_map_us.get(lg_l, "basketball")
                    lg_slug_us = {"ncaam": "mens-college-basketball", "ncaaw": "womens-college-basketball"}.get(lg_l, lg_l)
                    sum_us = _fetch_live_json(f"{BASE}/{sp_us}/{lg_slug_us}/summary?event={base_eid}", ttl_sec=30.0)
                    inj_us = _evaluate_us_sport_injuries_and_news(sum_us or {}, r["home"], r["away"], r["side"])
                    if inj_us.get("vetoed"):
                        c_del = _open_db(db_path)
                        c_del.execute("DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND status = 'PENDING'", (lg, eid))
                        c_del.commit()
                        c_del.close()
                        vetoed_alerts.append({
                            "league": lg,
                            "event_id": eid,
                            "home": r["home"],
                            "away": r["away"],
                            "backed_team": backed,
                            "status": "VETOED_DEPLETED_ROSTER",
                            "attack_share": None,
                        })
                        continue
                    pr_us = _two_way_team_odds(sum_us or {}, sp_us)
                    cur_close_us = pr_us.get("odds_home") if r["side"] == "H" else pr_us.get("odds_away")
                    if cur_close_us and float(cur_close_us) > 1.01:
                        clv_us = (logged_best / float(cur_close_us)) - 1.0
                        if clv_us <= -0.06:
                            c_del = _open_db(db_path)
                            c_del.execute("DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND status = 'PENDING'", (lg, eid))
                            c_del.commit()
                            c_del.close()
                            vetoed_alerts.append({
                                "league": lg,
                                "event_id": eid,
                                "home": r["home"],
                                "away": r["away"],
                                "backed_team": backed,
                                "status": "VETOED_ADVERSE_RLM_DRIFT",
                                "attack_share": None,
                            })
                        else:
                            c_upd = _open_db(db_path)
                            c_upd.execute(
                                "UPDATE paper_bets SET latest_close_odds = ?, clv_pct = ?, updated_at = ? WHERE league = ? AND event_id = ? AND status = 'PENDING'",
                                (round(float(cur_close_us), 3), clv_us, now_iso, lg, eid),
                            )
                            c_upd.commit()
                            c_upd.close()
                except Exception:
                    pass
            continue

        s_url = f"{BASE}/soccer/{lg}/summary?event={base_eid}"
        summary = _fetch_live_json(s_url, ttl_sec=30.0)
        if not summary:
            continue
        is_ml_side = str(r["side"] or "").upper() in ("H", "A")
        xi_side = (
            "H"
            if (str(r["side"] or "").upper() in ("H", "DC_1X", "DNB_H") or str(r["side"] or "").upper().endswith("_H"))
            else "A"
        )
        xi_backed = r["home"] if xi_side == "H" else r["away"]
        gate = evaluate_starting_xi_gate(summary, lg, xi_backed, xi_side, xi_hist)
        cur_close = float(r["latest_close_odds"])
        clv_pct = float(r["clv_pct"] or 0.0)
        if is_ml_side:
            det = _extract_soccer_details(lg, base_eid, r["kickoff"], summary)
            close_h, close_a = det[7], det[9]
            pri = _soccer_odds(summary)
            cur_close = (close_h if r["side"] == "H" else close_a) or (pri["odds_home"] if r["side"] == "H" else pri["odds_away"]) or cur_close
            clv_pct = (logged_best / float(cur_close)) - 1.0 if float(cur_close) > 1.0 else clv_pct
        start = datetime.fromisoformat(r["kickoff"].replace("Z", "+00:00"))
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) >= start:
            continue
        is_rlm_veto = _soccer_drift_veto(lg_l, str(r["side"]).upper(), logged_best, clv_pct)
        if gate.get("vetoed") or is_rlm_veto:
            v_status = "VETOED_ADVERSE_RLM_DRIFT" if (is_rlm_veto and not gate.get("vetoed")) else gate["status"]
            c_del = _open_db(db_path)
            if is_ml_side:
                c_del.execute(
                    "DELETE FROM paper_bets WHERE league = ? AND (event_id = ? OR event_id LIKE ?) AND status = 'PENDING'",
                    (lg, eid, f"{base_eid}::%"),
                )
            else:
                c_del.execute("DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND status = 'PENDING'", (lg, eid))
            c_del.commit()
            c_del.close()
            vetoed_alerts.append({
                "league": lg,
                "event_id": eid,
                "home": r["home"],
                "away": r["away"],
                "backed_team": backed,
                "status": v_status,
                "attack_share": gate.get("attack_share"),
            })
        else:
            c_upd = _open_db(db_path)
            c_upd.execute(
                "UPDATE paper_bets SET latest_close_odds = ?, clv_pct = ?, updated_at = ? WHERE league = ? AND event_id = ? AND status = 'PENDING'",
                (round(float(cur_close), 3), clv_pct, now_iso, lg, eid),
            )
            c_upd.commit()
            c_upd.close()
            confirmed_updates[(lg, str(base_eid))] = gate

    if vetoed_alerts:
        c_ev = _open_db(db_path)
        for v in vetoed_alerts:
            ledger.record_event(c_ev, f"{v['league']}|{v['event_id']}", "VETOED", str(v["status"]), v)
        c_ev.commit()
        c_ev.close()

    # Sync updated starting_xi_gate status into recommendations.json if present
    rec_path = db_path.parent / "recommendations.json"
    if rec_path.exists() and (confirmed_updates or vetoed_alerts):
        try:
            rec = json.loads(rec_path.read_text(encoding="utf-8"))
            veto_keys = {(v["league"], str(v["event_id"])): v["status"] for v in vetoed_alerts}
            for p in rec.get("qualifying_picks") or []:
                pk = (p.get("league"), str(p.get("event_id")))
                if pk in veto_keys:
                    p["action"] = veto_keys[pk] if veto_keys[pk] == "VETOED_ADVERSE_RLM_DRIFT" else "VETOED_BY_DEPLETED_XI"
                elif pk in confirmed_updates:
                    p["starting_xi_gate"] = confirmed_updates[pk]
            _tmp_rec = rec_path.with_suffix(".json.tmp")
            _tmp_rec.write_text(json.dumps(rec, indent=2), encoding="utf-8")
            _tmp_rec.replace(rec_path)
        except Exception:
            pass
    return vetoed_alerts


def _evaluate_inplay_soccer_momentum(
    summary: dict[str, Any],
    side: str,
    hs_live: float | None,
    as_live: float | None,
    live_status_desc: str,
    prev_mom_json: str = "",
) -> dict[str, Any]:
    """Evaluate Live In-Play Momentum & Halftime / Second-Half Dominance Rebound for an in-play ('in') soccer match.
    Checks live boxscore Shots on Target (SoT), Total Shots, Possession %, and Corners from the ESPN summary."""
    try:
        prev_mom = json.loads(prev_mom_json or "{}")
    except Exception:
        prev_mom = {}
    det = _extract_soccer_details("live", "0", "", summary)
    h_sot = float(det[26] or 0.0)
    a_sot = float(det[27] or 0.0)
    h_sh = float(det[28] or 0.0)
    a_sh = float(det[29] or 0.0)
    h_co = float(det[30] or 0.0)
    a_co = float(det[31] or 0.0)
    h_poss = float(det[32] or 50.0)
    a_poss = float(det[33] or 50.0)

    sgn = 1.0 if side == "H" else -1.0
    sot_diff = sgn * (h_sot - a_sot)
    sh_diff = sgn * (h_sh - a_sh)
    co_diff = sgn * (h_co - a_co)
    poss_pick = h_poss if side == "H" else a_poss
    goal_diff = int((hs_live or 0) - (as_live or 0)) * int(sgn)

    # Dominance Rebound Signal: backed favorite is level (goal_diff == 0) or trailing by 1 (goal_diff == -1)
    # while dominating live pitch telemetry (SoT diff >= +2 and Shots diff >= +4 or Possession >= 58%)
    is_rebound_edge = (goal_diff in (0, -1)) and (
        (sot_diff >= 3.0)
        or (sot_diff >= 2.0 and (sh_diff >= 4.0 or poss_pick >= 58.0 or co_diff >= 3.0))
    )
    is_leading_control = (goal_diff >= 1) and (sot_diff >= 0.0)
    if is_rebound_edge:
        signal = "DOMINANCE_REBOUND_EDGE"
    elif is_leading_control:
        signal = "LEADING_IN_CONTROL"
    elif goal_diff < 0 and sot_diff < 0:
        signal = "TRAILING_OUTPLAYED"
    else:
        signal = "IN_PLAY_NEUTRAL"

    out: dict[str, Any] = {
        "signal": signal,
        "is_rebound_edge": is_rebound_edge,
        "status_detail": live_status_desc,
        "goal_diff_for_pick": goal_diff,
        "sot_for_pick": int(h_sot if side == "H" else a_sot),
        "sot_opp": int(a_sot if side == "H" else h_sot),
        "sot_diff": int(sot_diff),
        "shots_diff": int(sh_diff),
        "corners_diff": int(co_diff),
        "poss_pct": round(poss_pick, 1),
    }
    if prev_mom.get("notified_live_edge"):
        out["notified_live_edge"] = True
    if prev_mom.get("goal_timing_badge"):
        out["goal_timing_badge"] = prev_mom["goal_timing_badge"]
    if prev_mom.get("goal_timing_signal"):
        out["goal_timing_signal"] = prev_mom["goal_timing_signal"]
    return out


def _evaluate_inplay_tennis_momentum(
    t_sc: str,
    side: str,
    win_prob: float,
    factor_json: str = "{}",
    live_status_desc: str = "LIVE",
    prev_mom_json: str = "",
) -> dict[str, Any]:
    """Evaluate Live In-Play Tennis Set-1 Deficit Rebound Edge (`SET1_DEFICIT_REBOUND_EDGE`).
    Fires when a tracked high-conviction Tennis banker (`win_prob >= 0.74` and `decider_diff >= 0.0`)
    drops a close 1st set (`4-6`, `5-7`, or `6-7` -> `set1_games >= 9` and `set1_pick_games >= 4`),
    where 3-set decider resilience historically produces high-EV comeback wins at 2.10–2.60 live odds."""
    try:
        fac = json.loads(factor_json or "{}")
    except Exception:
        fac = {}
    try:
        prev_mom = json.loads(prev_mom_json or "{}")
    except Exception:
        prev_mom = {}

    dec_diff = float(fac.get("decider_diff") or 0.0)
    g_elo_diff = float(fac.get("game_elo_diff") or 0.0)
    head_part = (t_sc or "0-0").split("(", 1)[0].strip()
    s1_sets, s2_sets = (int(x) for x in head_part.split("-", 1)) if "-" in head_part and head_part.replace("-", "").isdigit() else (0, 0)
    pick_sets = s1_sets if side == "H" else s2_sets
    opp_sets = s2_sets if side == "H" else s1_sets

    set1_pick_games = 0
    set1_opp_games = 0
    if "(" in (t_sc or ""):
        first_set_str = t_sc.split("(", 1)[1].split(")", 1)[0].split(",")[0].strip()
        if "-" in first_set_str:
            p_a, p_b = [x.strip() for x in first_set_str.split("-", 1)]
            if p_a.isdigit() and p_b.isdigit():
                g_h, g_a = int(p_a), int(p_b)
                set1_pick_games = g_h if side == "H" else g_a
                set1_opp_games = g_a if side == "H" else g_h

    set1_total_games = set1_pick_games + set1_opp_games
    is_rebound_edge = (
        pick_sets == 0
        and opp_sets == 1
        and set1_pick_games >= 4
        and set1_total_games >= 9
        and win_prob >= 0.74
        and dec_diff >= 0.0
    )
    if is_rebound_edge:
        signal = "SET1_DEFICIT_REBOUND_EDGE"
    elif pick_sets > opp_sets:
        signal = "LEADING_IN_CONTROL"
    elif pick_sets < opp_sets:
        signal = "TRAILING_SET_DEFICIT"
    else:
        signal = "IN_PLAY_NEUTRAL"

    out = {
        "sport": "tennis",
        "signal": signal,
        "is_rebound_edge": is_rebound_edge,
        "status_detail": live_status_desc,
        "pick_sets": pick_sets,
        "opp_sets": opp_sets,
        "set1_pick_games": set1_pick_games,
        "set1_opp_games": set1_opp_games,
        "set1_total_games": set1_total_games,
        "pre_win_prob_pct": round(win_prob * 100.0, 1),
        "decider_diff": round(dec_diff, 3),
        "game_elo_diff": round(g_elo_diff, 1),
    }
    if prev_mom.get("notified_live_edge"):
        out["notified_live_edge"] = True
    return out


def _upsert_paper_combo(db_path: Path, combo: dict[str, Any], now_iso: str) -> None:
    """Persist a 2-leg combo bet into `paper_combos` for prospective tracking and auto-settlement."""
    conn = _open_db(db_path)
    conn.executescript(PAPER_SCHEMA)
    ledger.ensure_ledger(conn)
    l1, l2 = combo["leg_1"], combo["leg_2"]
    cid = f"{combo.get('combo_type','COMBO')}::{l1.get('match','')}::{l1.get('pick','')}___{l2.get('match','')}::{l2.get('pick','')}"
    ko = max(str(l1.get("kickoff") or ""), str(l2.get("kickoff") or ""))
    existing = conn.execute("SELECT combo_id FROM paper_combos WHERE combo_id = ?", (cid,)).fetchone()
    if existing:
        conn.execute(
            """
            UPDATE paper_combos
            SET kickoff = ?, leg1_json = ?, leg2_json = ?, combined_prob = ?, combined_odds = ?,
                min_fair_odds = ?, ev_pct = ?, updated_at = ?
            WHERE combo_id = ? AND status = 'PENDING'
            """,
            (
                ko,
                json.dumps(l1),
                json.dumps(l2),
                float(combo["combined_prob"]),
                float(combo["combined_odds"]),
                float(combo["min_fair_odds"]),
                float(combo["ev_pct"]),
                now_iso,
                cid,
            ),
        )
    else:
        # Anti-concentration guard: cap each match at <=1 PENDING combo per combo_type and <=2 PENDING combos overall
        c_type = str(combo.get("combo_type") or "COMBO")
        m1 = str(l1.get("match") or "").strip()
        m2 = str(l2.get("match") or "").strip()
        pend_rows = conn.execute(
            "SELECT combo_type, leg1_json, leg2_json FROM paper_combos WHERE status = 'PENDING'"
        ).fetchall()
        m_tot: dict[str, int] = defaultdict(int)
        m_type: dict[tuple[str, str], int] = defaultdict(int)
        for pr in pend_rows:
            try:
                pl1 = json.loads(pr[1])
                pl2 = json.loads(pr[2])
                for pm_n in (str(pl1.get("match") or "").strip(), str(pl2.get("match") or "").strip()):
                    if pm_n:
                        m_tot[pm_n] += 1
                        m_type[(str(pr[0]), pm_n)] += 1
            except Exception:
                continue
        if any(m and (m_tot[m] >= 2 or m_type[(c_type, m)] >= 1) for m in (m1, m2)):
            conn.close()
            return
        leg_sources = {
            leg.get("price_source") or ledger.default_price_source(str(leg.get("event_id") or ""), "") for leg in (l1, l2)
        }
        combo_source = next((s for s in ("estimated", "derived") if s in leg_sources), "bookmaker")
        conn.execute(
            """
            INSERT INTO paper_combos (
                combo_id, combo_type, combo_label, kickoff, leg1_json, leg2_json,
                combined_prob, combined_odds, min_fair_odds, ev_pct, status, logged_at, updated_at, price_source, model_version
            ) VALUES (?,?,?,?,?,?,?,?,?,?,'PENDING',?,?,?,?)
            """,
            (
                cid,
                str(combo.get("combo_type") or "CROSS_SPORT_BANKER"),
                str(combo.get("combo_label") or "Cross-Sport Banker ML"),
                ko,
                json.dumps(l1),
                json.dumps(l2),
                float(combo["combined_prob"]),
                float(combo["combined_odds"]),
                float(combo["min_fair_odds"]),
                float(combo["ev_pct"]),
                now_iso,
                now_iso,
                combo_source,
                ledger.model_version(),
            ),
        )
    conn.commit()
    conn.close()


def _grade_single_combo_leg(conn: sqlite3.Connection, leg: dict[str, Any]) -> tuple[int | None, str | None]:
    """Grade one leg of a 2-leg combo against settled `paper_bets` or `matches`.
    Returns `(1=win, 0=loss, None=pending)` and `score_str`.
    Strictly verifies that any matched `matches` row occurred on or after `leg['kickoff'][:10]` so historical H2H rows never prematurely settle an upcoming leg!"""
    lg = str(leg.get("league") or "").lower().strip()
    eid = str(leg.get("event_id") or "").strip()
    match_name = str(leg.get("match") or "").strip()
    leg_date = str(leg.get("kickoff") or leg.get("date_day") or "")[:10]
    raw_side = str(leg.get("side") or "").strip()
    mkt = str(leg.get("market") or "").lower()
    pick_txt = str(leg.get("pick") or "")
    raw_side_u = raw_side.upper()
    if raw_side_u in ("H", "A"):
        side = raw_side_u
    elif raw_side_u.endswith("_H") or raw_side_u == "DC_1X":
        side = "H"
    elif raw_side_u.endswith("_A") or raw_side_u == "DC_X2":
        side = "A"
    elif " vs " in match_name:
        h_part, a_part = [x.strip() for x in match_name.split(" vs ", 1)]
        if a_part and a_part.lower() in pick_txt.lower():
            side = "A"
        elif h_part and h_part.lower() in pick_txt.lower():
            side = "H"
        else:
            side = "H"
    else:
        side = "H"

    outcome: str | None = None
    score_str: str | None = None
    hs: int | None = None
    as_: int | None = None

    pt_row = None
    if lg and eid:
        pt_row = conn.execute(
            "SELECT settled_outcome, settled_score FROM paper_bets WHERE lower(league) = ? AND event_id = ? AND status = 'SETTLED'",
            (lg, eid),
        ).fetchone()
    if not pt_row and " vs " in match_name and leg_date:
        h_n, a_n = [x.strip() for x in match_name.split(" vs ", 1)]
        pt_row = conn.execute(
            "SELECT settled_outcome, settled_score FROM paper_bets WHERE home = ? AND away = ? AND kickoff >= ? AND status = 'SETTLED' ORDER BY kickoff DESC LIMIT 1",
            (h_n, a_n, leg_date),
        ).fetchone()
    if pt_row:
        outcome = pt_row[0]
        score_str = pt_row[1]

    if not outcome and " vs " in match_name and leg_date:
        h_n, a_n = [x.strip() for x in match_name.split(" vs ", 1)]
        m_row = conn.execute(
            "SELECT outcome, home_score, away_score FROM matches WHERE home = ? AND away = ? AND kickoff >= ? AND outcome IS NOT NULL ORDER BY kickoff DESC LIMIT 1",
            (h_n, a_n, leg_date),
        ).fetchone()
        if m_row:
            outcome = m_row[0]
            if m_row[1] is not None and m_row[2] is not None:
                hs, as_ = int(m_row[1]), int(m_row[2])
                score_str = score_str or f"{hs}-{as_}"

    if not outcome:
        return None, None
    if score_str and "walkover" in score_str.lower():
        return (1 if outcome == side else 0), score_str

    # Parse hs, as_ from score_str head ('2-1' or '0-2 (4-6, 1-6)')
    if hs is None and score_str:
        head = score_str.split("(", 1)[0].strip()
        if "-" in head:
            parts = head.split("-", 1)
            if parts[0].strip().isdigit() and parts[1].strip().isdigit():
                hs, as_ = int(parts[0].strip()), int(parts[1].strip())

    if raw_side_u.startswith("PUCKLINE_P1.5_") or ("puckline" in mkt) or ("1x / +1.5" in pick_txt.lower()) or ("x2 / +1.5" in pick_txt.lower()):
        if hs is not None and as_ is not None:
            margin_pick = (hs - as_) if side == "H" else (as_ - hs)
            return (1 if margin_pick >= -1 else 0), score_str
        return (1 if outcome == side else 0), score_str

    if raw_side_u.startswith("SPREAD_P7.5_") or "+7.5" in mkt or "+7.5" in pick_txt.lower():
        if hs is not None and as_ is not None:
            margin_pick = (hs - as_) if side == "H" else (as_ - hs)
            return (1 if margin_pick >= -7 else 0), score_str
        return (1 if outcome == side else 0), score_str

    if raw_side_u.startswith("SPREAD_M2.5_") or "-2.5" in mkt or "-2.5" in pick_txt.lower():
        if hs is not None and as_ is not None:
            margin_pick = (hs - as_) if side == "H" else (as_ - hs)
            return (1 if margin_pick >= 3 else 0), score_str
        return (1 if outcome == side else 0), score_str

    if "double chance" in mkt or "(1x)" in pick_txt.lower() or "(x2)" in pick_txt.lower():
        if "1x" in mkt or "(1x)" in pick_txt.lower():
            return (1 if outcome in ("H", "D") else 0), score_str
        return (1 if outcome in ("A", "D") else 0), score_str

    if "+1.5" in mkt or "+1.5 sets" in pick_txt.lower():
        if outcome == side:
            return 1, score_str
        if hs is not None and as_ is not None:
            sets_won = hs if side == "H" else as_
            return (1 if sets_won >= 1 else 0), score_str
        return 0, score_str

    if "exact sets" in mkt or "0:2 sets" in pick_txt.lower() or "2:0 sets" in pick_txt.lower():
        if hs is not None and as_ is not None:
            target = (2, 0) if side == "H" else (0, 2)
            return (1 if (hs, as_) == target else 0), score_str
        return 0, score_str

    if "total goals" in mkt:
        if hs is None or as_ is None:
            return None, score_str
        tot_g = hs + as_
        if "over 1.5" in pick_txt.lower():
            return (1 if tot_g >= 2 else 0), score_str
        if "under 3.5" in pick_txt.lower():
            return (1 if tot_g <= 3 else 0), score_str

    if "total games" in mkt and score_str and "(" in score_str:
        games_part = score_str.split("(", 1)[1].split(")", 1)[0]
        tot_games = 0
        for sp in games_part.split(","):
            sp_c = sp.replace("Ret.", "").strip()
            if "-" in sp_c:
                g_a, g_b = sp_c.split("-", 1)
                if g_a.strip().isdigit() and g_b.strip().isdigit():
                    tot_games += int(g_a.strip()) + int(g_b.strip())
        if tot_games > 0:
            try:
                line_val = float(pick_txt.split()[1])
                if pick_txt.lower().startswith("under"):
                    return (1 if tot_games < line_val else 0), score_str
                return (1 if tot_games > line_val else 0), score_str
            except Exception:
                pass

    if "cluster" in mkt and hs is not None and as_ is not None:
        return _check_exact_score_hit(f"Cluster {pick_txt.split('[',1)[-1].split(']',1)[0]}", f"{hs}-{as_}"), score_str

    return (1 if outcome == side else 0), score_str


def settle_pending_paper_combos(db_path: Path) -> int:
    """Grade any PENDING 2-leg combos in `paper_combos` whose legs have completed,
    and reset any future combo that was prematurely marked settled by historical H2H rows."""
    conn = _open_db(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(PAPER_SCHEMA)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # Reset any combo whose kickoff is still in the future AND neither leg has actually finished in paper_bets
    conn.execute(
        "UPDATE paper_combos SET status = 'PENDING', leg1_hit = NULL, leg2_hit = NULL, leg1_score = NULL, leg2_score = NULL, pnl = NULL WHERE kickoff > ? AND status = 'SETTLED' AND pnl > 0",
        (now_iso,),
    )
    pending_rows = conn.execute("SELECT * FROM paper_combos WHERE status = 'PENDING'").fetchall()
    settled_n = 0
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for r in pending_rows:
        l1 = json.loads(r["leg1_json"])
        l2 = json.loads(r["leg2_json"])
        h1, sc1 = _grade_single_combo_leg(conn, l1)
        h2, sc2 = _grade_single_combo_leg(conn, l2)
        if h1 is not None or h2 is not None:
            conn.execute(
                "UPDATE paper_combos SET leg1_hit = ?, leg2_hit = ?, leg1_score = COALESCE(?, leg1_score), leg2_score = COALESCE(?, leg2_score), updated_at = ? WHERE combo_id = ?",
                (h1, h2, sc1, sc2, now_iso, r["combo_id"]),
            )
        if h1 in (0, 1) and h2 in (0, 1):
            won = (h1 == 1 and h2 == 1)
            pnl = round((float(r["combined_odds"]) - 1.0) if won else -1.0, 2)
            conn.execute(
                "UPDATE paper_combos SET status = 'SETTLED', leg1_hit = ?, leg2_hit = ?, leg1_score = ?, leg2_score = ?, pnl = ?, updated_at = ? WHERE combo_id = ?",
                (h1, h2, sc1, sc2, pnl, now_iso, r["combo_id"]),
            )
            settled_n += 1
        elif h1 == 0 or h2 == 0:
            # If either leg of a 2-leg combo has already lost, the parlay is mathematically dead (LOSS, -1.0u) immediately
            conn.execute(
                "UPDATE paper_combos SET status = 'SETTLED', leg1_hit = ?, leg2_hit = ?, leg1_score = ?, leg2_score = ?, pnl = -1.0, updated_at = ? WHERE combo_id = ?",
                (h1, h2, sc1, sc2, now_iso, r["combo_id"]),
            )
            settled_n += 1
    stale_combo_cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ledger.delete_with_reason(
        conn, "paper_combos", "stale_ungradeable_combo",
        "status = 'PENDING' AND kickoff < ? AND (leg1_hit IS NULL OR leg2_hit IS NULL)", (stale_combo_cutoff,),
    )
    conn.commit()
    conn.close()
    return settled_n



def format_paper_bet_pick_label(home: str, away: str, side: str) -> str:
    """Format a human-readable pick label from `paper_bets.side` across Moneyline, Double Chance, DNB, +1.5 Sets, Spreads, Puck Lines, and Over/Under Totals."""
    s = str(side or "").strip().upper()
    if s == "H":
        return f"{home} (H)"
    if s == "A":
        return f"{away} (A)"
    if s == "D":
        return "Draw (X)"
    if s == "DC_1X":
        return f"{home} or Draw (1X)"
    if s == "DC_X2":
        return f"{away} or Draw (X2)"
    if s == "DC_OVER_1_5_H":
        return f"{home} 1X & Over 1.5G"
    if s == "DC_OVER_1_5_A":
        return f"{away} X2 & Over 1.5G"
    if s == "WIN_OVER_1_5_H":
        return f"{home} & Over 1.5G"
    if s == "WIN_OVER_1_5_A":
        return f"{away} & Over 1.5G"
    if s == "WIN_TO_NIL_H":
        return f"{home} Win to Nil"
    if s == "WIN_TO_NIL_A":
        return f"{away} Win to Nil"
    if s == "DNB_H":
        return f"{home} DNB"
    if s == "DNB_A":
        return f"{away} DNB"
    if s == "ASIAN_HCAP_M1.0_H":
        return f"{home} -1.0 Asian Hcap"
    if s == "ASIAN_HCAP_M1.0_A":
        return f"{away} -1.0 Asian Hcap"
    if s == "OVER_2_5":
        return "Over 2.5 Goals"
    if s == "OVER_1_5":
        return "Over 1.5 Goals"
    if s == "UNDER_2_5":
        return "Under 2.5 Goals"
    if s == "BTTS_YES":
        return "Both Teams To Score (Yes)"
    if s == "BTTS_NO":
        return "BTTS No (Clean-Sheet Wall)"
    if s == "HT_OVER_0_5":
        return "1st Half Over 0.5 Goals"
    if s == "2H_OVER_0_5":
        return "2nd Half Over 0.5 Goals"
    if s.startswith("TEAM_OVER_1_5_"):
        return f"{home if s.endswith('_H') else away} Over 1.5 Goals"
    if s == "CORNERS_OVER_8_5":
        return "Over 8.5 Corners"
    if s == "CORNERS_OVER_9_5":
        return "Over 9.5 Corners"
    if s == "CORNERS_UNDER_10_5":
        return "Under 10.5 Corners"
    if s.startswith("TEAM_CORNERS_O4.5_"):
        return f"{home if s.endswith('_H') else away} Over 4.5 Corners"
    if s == "CARDS_OVER_3_5":
        return "Over 3.5 Cards"
    if s == "CARDS_UNDER_4_5":
        return "Under 4.5 Cards"
    if s == "OVER_1_5_ROUNDS":
        return "Over 1.5 Rounds"
    if s.startswith("OVER_GOALS_"):
        return f"Over {s.replace('OVER_GOALS_', '')} Goals"
    if s.startswith("UNDER_GOALS_"):
        return f"Under {s.replace('UNDER_GOALS_', '')} Goals"
    if s.startswith("OVER_POINTS_"):
        return f"Over {s.replace('OVER_POINTS_', '')} Points"
    if s.startswith("UNDER_POINTS_"):
        return f"Under {s.replace('UNDER_POINTS_', '')} Points"
    if s == "PLUS15_H":
        return f"{home} +1.5 Sets"
    if s == "PLUS15_A":
        return f"{away} +1.5 Sets"
    if s == "SETS20_H":
        return f"{home} 2:0 Sets"
    if s == "SETS20_A":
        return f"{away} 0:2 Sets"
    if s == "UNDER_2_5_SETS":
        return "Under 2.5 Sets (2-Set Finish)"
    if s == "GAMES_HCAP_M3.5_H":
        return f"{home} -3.5 Games"
    if s == "GAMES_HCAP_M3.5_A":
        return f"{away} -3.5 Games"
    if s == "GAMES_HCAP_M4.5_H":
        return f"{home} -4.5 Games"
    if s == "GAMES_HCAP_M4.5_A":
        return f"{away} -4.5 Games"
    if s == "DOG_GAMES_P4.5_H":
        return f"{home} +4.5 Games"
    if s == "DOG_GAMES_P4.5_A":
        return f"{away} +4.5 Games"
    if s == "SPREAD_M2.5_H":
        return f"{home} -2.5 (0:2.5)"
    if s == "SPREAD_M2.5_A":
        return f"{away} -2.5 (2.5:0)"
    if s == "SPREAD_P7.5_H":
        return f"{home} +7.5 (7.5:0)"
    if s == "SPREAD_P7.5_A":
        return f"{away} +7.5 (0:7.5)"
    if s == "PUCKLINE_P1.5_H":
        return f"{home} 1X / +1.5"
    if s == "PUCKLINE_P1.5_A":
        return f"{away} X2 / +1.5"
    if s.startswith("OVER_TDS_"):
        return f"Over {s.replace('OVER_TDS_', '')} TDs"
    if s.startswith("TEAM_TDS_O2.5_"):
        return f"{home if s.endswith('_H') else away} Over 2.5 TDs"
    if s.startswith("OVER_FGS_"):
        return f"Over {s.replace('OVER_FGS_', '')} FGs"
    if s.startswith("UNDER_GAMES_"):
        return f"Under {s.replace('UNDER_GAMES_', '')} Games"
    return f"{home if s == 'H' else away} ({side})"


def get_paper_ledger_summary(db_path: Path) -> dict[str, Any]:
    conn = _open_db(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(PAPER_SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(paper_bets)").fetchall()}
    for col_name, col_type in (
        ("settled_score", "TEXT"),
        ("exact_score_pred", "TEXT"),
        ("exact_score_hit", "INTEGER"),
        ("notified_at", "TEXT"),
        ("time_valid", "INTEGER DEFAULT 1"),
        ("is_live", "INTEGER DEFAULT 0"),
        ("live_score", "TEXT"),
        ("live_pnl", "REAL"),
        ("live_momentum_json", "TEXT"),
        ("comp_logo", "TEXT"),
        ("home_logo", "TEXT"),
        ("away_logo", "TEXT"),
    ):
        if col_name not in cols:
            conn.execute(f"ALTER TABLE paper_bets ADD COLUMN {col_name} {col_type}")
    ledger.ensure_ledger(conn)
    # Purge any legacy PENDING MMA OVER_1_5 secondary rows, stale ungradeable >36h PENDING rows, or >1.85 3-way Football ML picks that have a DC shield
    now_utc_dt = datetime.now(timezone.utc)
    cutoff_stale_iso = (now_utc_dt - timedelta(hours=36)).strftime("%Y-%m-%dT%H:%M:%SZ")
    max_ko_row = conn.execute("SELECT MAX(kickoff) FROM paper_bets").fetchone()
    max_ko_str = str(max_ko_row[0] or "") if max_ko_row else ""
    why = "legacy_or_stale_filter"
    ledger.delete_with_reason(conn, "paper_bets", why, "league = 'mma' AND side LIKE 'OVER_%' AND status = 'PENDING'")
    ledger.delete_with_reason(conn, "paper_bets", why, "side IN ('H', 'A') AND logged_best_odds > 1.85 AND status = 'PENDING' AND league IN ('esp.1', 'ita.1', 'ger.1', 'fra.1', 'eng.1', 'ned.1', 'por.1', 'eng.2', 'aut.1')")
    if max_ko_str >= (now_utc_dt - timedelta(days=7)).strftime("%Y-%m-%d"):
        ledger.delete_with_reason(conn, "paper_bets", why, "status = 'PENDING' AND is_live = 0 AND kickoff < ?", (cutoff_stale_iso,))
    conn.commit()
    recovered = ledger.recovered_losses(conn)
    rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT p.*, m.home_score, m.away_score
            FROM paper_bets p
            LEFT JOIN matches m ON p.league = m.league AND p.event_id = m.event_id
            ORDER BY p.status DESC,
                     CASE WHEN p.status = 'SETTLED' THEN p.kickoff END DESC,
                     p.kickoff ASC
            """
        ).fetchall()
    ]
    combo_rows = [
        dict(r)
        for r in conn.execute("SELECT * FROM paper_combos ORDER BY status DESC, kickoff ASC").fetchall()
    ]
    conn.close()
    pending = [r for r in rows if r["status"] == "PENDING" and not r.get("is_live")]
    live_active = [r for r in rows if r["status"] == "PENDING" and r.get("is_live")]
    settled = sorted([r for r in rows if r["status"] == "SETTLED"], key=lambda x: x["kickoff"])
    wins = sum(1 for r in settled if (r["pnl_best"] or 0.0) > 0)
    # Recovered losses are previously purged published picks: counted in totals, sport split and the equity curve.
    n_rec = len(recovered)
    total_settled = len(settled) + n_rec
    total_pnl_best = sum(float(r["pnl_best"] or 0.0) for r in settled) - n_rec
    total_pnl_primary = sum(float(r["pnl_primary"] or 0.0) for r in settled) - n_rec
    timeline = sorted(
        [(str(r["kickoff"]), float(r["pnl_best"] or 0.0)) for r in settled]
        + [(str(r.get("kickoff") or ""), -1.0) for r in recovered]
    )
    settled_cum_pnl = [round(float(v), 2) for v in np.cumsum([p for _, p in timeline])] if timeline else [0.0]

    # Compute Quarter-Kelly compounding bankroll curve (starting at 100.0u bankroll, capped at 2.5% stake per bet)
    kelly_bank = 100.0
    kelly_cum_pnl: list[float] = []
    for r in settled:
        o_b = max(float(r["logged_best_odds"] or 1.25), 1.05)
        p_est = (
            float(r["composite_score"])
            if r["league"].lower() in ("atp", "wta", "nba", "nhl", "nfl", "mlb") and 0.45 <= float(r["composite_score"]) <= 0.99
            else min(max(float(r["p_mkt"] or 0.60) + 0.04, 0.45), 0.92)
        )
        ev_est = max(p_est * o_b - 1.0, 0.015)
        qk_frac = min(max(0.25 * (ev_est / (o_b - 1.0)), 0.005), 0.025)
        won_r = (r["pnl_best"] or 0.0) > 0
        # Normalize to equivalent 20u base bankroll so 1% stake ~ 0.2u..1.0u comparable to flat-unit curve
        kelly_bank *= (1.0 + qk_frac * (o_b - 1.0)) if won_r else (1.0 - qk_frac)
        kelly_cum_pnl.append(round((kelly_bank - 100.0) * 0.65, 2))
    if not kelly_cum_pnl:
        kelly_cum_pnl = [0.0]
    kelly_growth_pct = round(kelly_bank - 100.0, 2)

    def _sp_bucket(lg_str: str) -> str:
        l = (lg_str or "").lower()
        if l in ("atp", "wta"):
            return "Tennis (ATP/WTA)"
        if l == "nhl":
            return "Hockey (NHL)"
        if l == "nfl":
            return "American Football (NFL)"
        if l in ("nba", "wnba", "ncaam", "ncaaw", "nbl", "fiba"):
            return "Basketball (NBA)"
        if l == "mlb":
            return "Baseball (MLB)"
        if l in ("wvolleyball", "mvolleyball", "volleyball"):
            return "Volleyball"
        if l == "table_tennis":
            return "Table Tennis"
        if l == "handball":
            return "Handball"
        if l == "darts":
            return "Darts"
        if l == "curling":
            return "Curling"
        return "Football (UEFA & Domestic)"

    by_sport_map: dict[str, list[float]] = defaultdict(list)
    for r in settled:
        by_sport_map[_sp_bucket(r["league"])].append(float(r["pnl_best"] or 0.0))
    for r in recovered:
        by_sport_map[_sp_bucket(r["league"])].append(-1.0)
    by_sport_summary = [
        {
            "sport": sp_label,
            "settled": len(vals),
            "wins": sum(1 for v in vals if v > 0),
            "losses": sum(1 for v in vals if v <= 0),
            "win_rate_pct": round(sum(1 for v in vals if v > 0) / len(vals) * 100.0, 1),
            "profit_u": round(float(sum(vals)), 2),
            "roi_pct": round(float(np.mean(vals)) * 100.0, 2),
        }
        for sp_label, vals in sorted(by_sport_map.items(), key=lambda kv: -sum(kv[1]))
    ]

    # Calibration & Tier Attribution Breakdown across settled bets
    by_tier_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in settled:
        by_tier_map[r["tier"]].append(r)
    by_tier_summary = []
    for t_name, t_rows in sorted(by_tier_map.items(), key=lambda kv: -sum(float(x["pnl_best"] or 0.0) for x in kv[1])):
        t_pnls = [float(x["pnl_best"] or 0.0) for x in t_rows]
        t_wins = sum(1 for v in t_pnls if v > 0)
        # Expected win prob: p_mkt for tennis/other (stored in p_mkt/composite_score), or 1/logged_primary_odds fallback
        t_exp_probs = [
            float(x["composite_score"])
            if x["league"].lower() in ("atp", "wta", "nba", "wnba", "nhl", "nfl", "mlb", "table_tennis", "handball", "darts", "curling")
            and 0.45 <= float(x["composite_score"]) <= 0.99
            else min(max(float(x["p_mkt"] or 0.60), 0.35), 0.95)
            for x in t_rows
        ]
        t_clvs = [float(x["clv_pct"] or 0.0) * 100.0 for x in t_rows]
        by_tier_summary.append({
            "tier": t_name,
            "settled": len(t_rows),
            "wins": t_wins,
            "losses": len(t_rows) - t_wins,
            "expected_win_pct": round(float(np.mean(t_exp_probs)) * 100.0, 1),
            "realized_win_pct": round(t_wins / len(t_rows) * 100.0, 1),
            "calibration_edge_pp": round((t_wins / len(t_rows) - float(np.mean(t_exp_probs))) * 100.0, 1),
            "mean_clv_pct": round(float(np.mean(t_clvs)), 2),
            "profit_u": round(float(sum(t_pnls)), 2),
            "roi_pct": round(float(np.mean(t_pnls)) * 100.0, 1),
        })

    # Market-Type Attribution Breakdown (Moneyline / 1X2 vs Double Chance & Handicaps vs Over/Under Totals)
    def _mkt_bucket(side_s: str, tier_s: str) -> str:
        su = str(side_s or "").upper()
        tl = str(tier_s or "").lower()
        if su.startswith(("DC_", "DNB_")) or tl in ("dc_shield", "dnb_shield"):
            return "Double Chance (1X/X2) & DNB"
        if su.startswith(("PLUS15_", "SPREAD_", "PUCKLINE_", "GAMES_HCAP_")) or tl == "set_shield":
            return "Handicaps (+1.5 / +7.5)"
        if su.startswith(("OVER_", "UNDER_", "SETS20_", "BTTS_", "HT_OVER_", "CORNERS_", "CARDS_")) or tl in ("totals_over", "totals_under", "straight_sets"):
            return "Totals & Exact Sets"
        return "ML & 1X2 Bankers"

    by_mkt_map: dict[str, list[float]] = defaultdict(list)
    for r in settled:
        by_mkt_map[_mkt_bucket(r["side"], r["tier"])].append(float(r["pnl_best"] or 0.0))
    by_market_summary = [
        {
            "market": m_lbl,
            "settled": len(vals),
            "wins": sum(1 for v in vals if v > 0),
            "losses": sum(1 for v in vals if v < 0),
            "win_rate_pct": round(sum(1 for v in vals if v > 0) / max(1, len(vals)) * 100.0, 1),
            "profit_u": round(float(sum(vals)), 2),
            "roi_pct": round(float(np.mean(vals)) * 100.0, 1),
        }
        for m_lbl, vals in sorted(by_mkt_map.items(), key=lambda kv: -sum(kv[1]))
    ]
    for r_p in pending:
        mk_b = _mkt_bucket(r_p["side"], r_p["tier"])
        if not any(x["market"] == mk_b for x in by_market_summary):
            by_market_summary.append({
                "market": mk_b,
                "settled": 0,
                "wins": 0,
                "losses": 0,
                "win_rate_pct": 0.0,
                "profit_u": 0.0,
                "roi_pct": 0.0,
            })

    settled_combos = [c for c in combo_rows if c["status"] == "SETTLED"]
    pending_combos = [c for c in combo_rows if c["status"] == "PENDING"]
    combo_wins = sum(1 for c in settled_combos if float(c.get("pnl") or 0.0) > 0)
    combo_profit = round(sum(float(c.get("pnl") or 0.0) for c in settled_combos), 2)

    esc_graded = [r for r in settled if r.get("exact_score_hit") in (0, 1)]
    esc_hits = sum(1 for r in esc_graded if r.get("exact_score_hit") == 1)

    return {
        "total_logged": len(rows),
        "pending_count": len(pending),
        "live_count": len(live_active),
        "settled_count": total_settled,
        "settled_wins": wins,
        "settled_losses": total_settled - wins,
        "recovered_losses": n_rec,
        "settled_roi_best": total_pnl_best / total_settled if total_settled else None,
        "settled_roi_primary": total_pnl_primary / total_settled if total_settled else None,
        "settled_profit_u": round(total_pnl_best, 2),
        "settled_cum_pnl": settled_cum_pnl,
        "kelly_cum_pnl": kelly_cum_pnl,
        "kelly_growth_pct": kelly_growth_pct,
        "by_sport": by_sport_summary,
        "by_tier": by_tier_summary,
        "by_market": by_market_summary,
        "combos_total": len(combo_rows),
        "combos_pending": len(pending_combos),
        "combos_settled": len(settled_combos),
        "combos_wins": combo_wins,
        "combos_losses": len(settled_combos) - combo_wins,
        "combos_profit_u": combo_profit,
        "combos": [
            {
                "combo_id": c["combo_id"],
                "combo_type": c["combo_type"],
                "combo_label": c["combo_label"],
                "kickoff": c["kickoff"],
                "leg_1": json.loads(c["leg1_json"]),
                "leg_2": json.loads(c["leg2_json"]),
                "combined_prob": c["combined_prob"],
                "combined_odds": c["combined_odds"],
                "min_fair_odds": c["min_fair_odds"],
                "ev_pct": c["ev_pct"],
                "status": c["status"],
                "leg1_hit": c.get("leg1_hit"),
                "leg2_hit": c.get("leg2_hit"),
                "leg1_score": c.get("leg1_score"),
                "leg2_score": c.get("leg2_score"),
                "pnl": round(float(c["pnl"]), 2) if c.get("pnl") is not None else None,
            }
            for c in combo_rows
        ],
        "exact_score_graded": len(esc_graded),
        "exact_score_hits": esc_hits,
        "exact_score_hit_rate_pct": round(esc_hits / len(esc_graded) * 100.0, 1) if esc_graded else None,
        "mean_clv_pct": float(np.mean([r["clv_pct"] for r in rows])) if rows else 0.0,
        "bets": [
            {
                "league": r["league"],
                "event_id": r["event_id"],
                "kickoff": r["kickoff"],
                "time_valid": bool(r.get("time_valid", 1)) and not str(r["kickoff"]).endswith("T04:00Z"),
                "is_live": bool(r.get("is_live", 0)),
                "live_score": r.get("live_score"),
                "live_pnl": round(float(r["live_pnl"]), 2) if r.get("live_pnl") is not None else None,
                "live_momentum": json.loads(r["live_momentum_json"]) if r.get("live_momentum_json") else None,
                "home": r["home"],
                "away": r["away"],
                "comp_logo": r.get("comp_logo"),
                "home_logo": r.get("home_logo"),
                "away_logo": r.get("away_logo"),
                "side": r["side"],
                "pick_display": format_paper_bet_pick_label(r["home"], r["away"], r["side"]),
                "tier": r["tier"],
                "logged_best_odds": r["logged_best_odds"],
                "logged_primary_odds": r["logged_primary_odds"],
                "latest_close_odds": r["latest_close_odds"],
                "clv_pct": round(float(r["clv_pct"]) * 100.0, 2),
                "status": "LIVE" if (r["status"] == "PENDING" and r.get("is_live")) else r["status"],
                "settled_outcome": r["settled_outcome"],
                "exact_score_pred": r.get("exact_score_pred"),
                "exact_score_hit": r.get("exact_score_hit"),
                "logged_at": r.get("logged_at"),
                "updated_at": r.get("updated_at"),
                "ended_at": (r.get("updated_at") or r.get("notified_at")) if r["status"] == "SETTLED" else None,
                "notified_at": r.get("notified_at"),
                "score_str": (
                    r.get("live_score")
                    if (r["status"] == "PENDING" and r.get("is_live") and r.get("live_score"))
                    else (
                        r.get("settled_score")
                        if r.get("settled_score")
                        else (
                            f"{int(r['home_score'])}-{int(r['away_score'])}"
                            if (r.get("home_score") is not None and r.get("away_score") is not None)
                            else ("—" if r["status"] == "PENDING" else f"Winner: {r['settled_outcome']}")
                        )
                    )
                ),
                "pnl_best": round(float(r["pnl_best"]), 2) if r["pnl_best"] is not None else None,
                "pnl_primary": round(float(r["pnl_primary"]), 2) if r["pnl_primary"] is not None else None,
            }
            for r in rows
        ],
    }
