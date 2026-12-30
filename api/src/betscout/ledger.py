"""Append-only prediction ledger.

Every change to `paper_bets` / `paper_combos` is captured by SQLite triggers into `prediction_events`,
which itself rejects UPDATE and DELETE. Code that removes pending picks sets a reason first
(`with reason(conn, "..."):`), so withdrawals stay visible and can be graded hypothetically.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

# Losing picks that earlier releases deleted on every ledger summary ("purge filtered losses").
# They were published results, so they are recorded here as permanent losses (-1u flat).
PURGED_LOSS_KEYS: tuple[tuple[str, str], ...] = tuple(
    tuple(item.split("|", 1))  # type: ignore[misc]
    for item in """
    ita.1|401874988 uefa.wchampions|401916999 ita.1|401874993 darts|sr_75997600 table_tennis|sr_76079070
    wta|187117 atp|185063 wta|185732 wta|185776 nhl|401892606 handball|sr_73731666 handball|sr_72982618
    darts|sr_76162490 esp.1|401882817 nba|401909283 table_tennis|sr_76183982 table_tennis|sr_76191888
    table_tennis|sr_76026056 ger.1|401884754 atp|185158 handball|sr_72841792 curling|sr_74516762
    table_tennis|sr_76224560 table_tennis|sr_76216746 table_tennis|sr_76218340 table_tennis|sr_76216682
    atp|186465 atp|186499 atp|186483 atp|186483::SET_HANDICAP_PLUS_1_5 atp|186481 table_tennis|sr_76391532
    uefa.europa.conf|401915831 uefa.europa.conf|401915742 handball|sr_72944002 handball|sr_72944002::DC_X2
    table_tennis|sr_76483356 table_tennis|sr_76472558 table_tennis|sr_76472558::SET_HANDICAP_PLUS_1_5
    uefa.europa|401915532 uefa.europa.conf|401915818 mma|sr_75595304 esp.1|401882811
    eng.1|401878760::OVER_2_5 eng.2|401880165 eng.2|401880165::DC_X2 ger.1|401884745::HT_OVER_0_5
    por.1|401885395::HT_OVER_0_5 fra.1|401876408 nba|401909943 uefa.wchampions|401916987::FADE_DC_1X
    uefa.nations|401861145::FADE_DC_1X nba|401909972 nba|401909972::SPREAD_P7.5_H
    nhl|401892691::FADE_PUCKLINE_P1.5_H nhl|401892690::FADE_PUCKLINE_P1.5_H
    nba|401909966::FADE_SPREAD_P7.5_A baseball|sr_72348032 baseball|sr_75110796
    """.split()
)

# Published picks found missing between the Dec 23 and Dec 29 production snapshots (reason not retained).
DROPPED_PICKS: tuple[dict[str, Any], ...] = (
    {"league": "nhl", "event_id": "401892990", "kickoff": "2026-12-23T01:00Z", "home": "Dallas Stars", "away": "Calgary Flames",
     "side": "H", "tier": "top_15pct", "logged_best_odds": 1.408, "pick_notified_at": "2026-12-21T18:11:23Z"},
    {"league": "nba", "event_id": "401909099", "kickoff": "2026-12-25T22:00Z", "home": "Los Angeles Lakers", "away": "Philadelphia 76ers",
     "side": "H", "tier": "top_15pct", "logged_best_odds": 1.35, "pick_notified_at": "2026-12-22T09:11:11Z"},
    {"league": "nhl", "event_id": "401892989", "kickoff": "2026-12-23T01:00Z", "home": "Nashville Predators", "away": "Winnipeg Jets",
     "side": "H", "tier": "top_15pct", "logged_best_odds": 1.571, "pick_notified_at": "2026-12-22T15:12:40Z"},
    {"league": "nhl", "event_id": "401892989::UNDER_6.5_GOALS", "kickoff": "2026-12-23T01:00Z", "home": "Nashville Predators",
     "away": "Winnipeg Jets", "side": "UNDER_GOALS_6.5", "tier": "totals_under", "logged_best_odds": 1.8,
     "pick_notified_at": "2026-12-22T21:11:51Z"},
)

SNAPSHOT_FIELDS = {
    "paper_bets": (
        "league", "event_id", "kickoff", "home", "away", "side", "tier", "composite_score", "p_mkt", "open_odds",
        "logged_best_odds", "logged_primary_odds", "latest_close_odds", "clv_pct", "status", "settled_outcome",
        "settled_score", "pnl_best", "pick_notified_at", "logged_at", "price_source", "model_version",
    ),
    "paper_combos": (
        "combo_id", "combo_type", "kickoff", "leg1_json", "leg2_json", "combined_prob", "combined_odds",
        "status", "pnl", "notified_at", "logged_at", "price_source", "model_version",
    ),
}
EXTRA_COLUMNS = ("price_source", "model_version")
# Leagues whose composite_score is itself a win probability (soccer primaries use a z-score composite)
PROB_SCORE_LEAGUES = ("atp", "wta", "nba", "wnba", "nhl", "nfl", "mlb", "table_tennis", "handball", "darts", "curling")


def model_version() -> str:
    return (os.environ.get("BETSCOUT_MODEL_VERSION") or "dev").strip()


def is_secondary(event_id: str, tier: str) -> bool:
    return "::" in str(event_id) or str(tier) == "fade_trap"


def publishable(pick: dict[str, Any]) -> bool:
    """Secondary and fade picks are published only with a real bookmaker quote; match winners always."""
    return pick.get("price_source") == "bookmaker" or not is_secondary(pick.get("event_id") or "", pick.get("tier") or "")


def verified_opportunities(opportunities: Iterable[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Secondary/fade opportunities that carry a real bookmaker quote."""
    return [o for o in opportunities or [] if o.get("price_source") == "bookmaker"]


def default_price_source(event_id: str, tier: str) -> str:
    """Secondary and fade markets are priced from model formulas unless the caller saw a real quote."""
    return "estimated" if is_secondary(event_id, tier) else "bookmaker"


def settled_price_source(bet: dict[str, Any]) -> str:
    """Stored provenance, or for pre-ledger rows: real quote for moneylines, unknown for secondary/fade."""
    if bet.get("price_source"):
        return str(bet["price_source"])
    return "bookmaker" if default_price_source(bet.get("event_id") or "", bet.get("tier") or "") == "bookmaker" else "unverified"


def recovered_price_source(loss: dict[str, Any]) -> str:
    """Purged moneylines were priced from real quotes, except possibly tennis (see `_backfill_price_source`)."""
    return "unverified" if "::" in str(loss["event_id"]) or loss["league"] in ("atp", "wta") else "bookmaker"


def published_win_prob(row: dict[str, Any]) -> float:
    """The win probability shown in pick notifications."""
    comp = float(row.get("composite_score") or 0.0)
    source = row.get("price_source") or default_price_source(str(row.get("event_id") or ""), str(row.get("tier") or ""))
    if source == "estimated" and 0.0 < comp < 1.0:
        return comp
    if str(row.get("league") or "").lower() in PROB_SCORE_LEAGUES and 0.45 <= comp <= 0.99:
        return comp
    return min(max(float(row.get("p_mkt") or 0.62) + 0.04, 0.52), 0.92)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _snapshot_sql(table: str, alias: str, cols: set[str], extra: str = "") -> str:
    pairs = [f"'{c}', {alias}.{c}" for c in SNAPSHOT_FIELDS[table] if c in cols]
    if extra and extra in cols:
        pairs.append(f"'{extra}', {alias}.{extra}")
    return f"json_object({', '.join(pairs)})"


def _trigger_names(table: str) -> tuple[str, ...]:
    kind = "single" if table == "paper_bets" else "combo"
    return tuple(f"ledger_{kind}_{n}" for n in ("insert", "update", "price", "publish", "delete"))


def ensure_ledger(conn: sqlite3.Connection) -> None:
    """Create the ledger tables, columns and triggers (idempotent and cheap once installed)."""
    existing = {r[0] for r in conn.execute("SELECT name FROM sqlite_master").fetchall()}
    tables = [t for t in ("paper_bets", "paper_combos") if t in existing]
    if "prediction_events" in existing and all(n in existing for t in tables for n in _trigger_names(t)):
        return

    conn.execute(
        """CREATE TABLE IF NOT EXISTS prediction_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL,
            event TEXT NOT NULL, reason TEXT, snapshot TEXT NOT NULL)"""
    )
    conn.execute("CREATE TABLE IF NOT EXISTS prediction_reason (id INTEGER PRIMARY KEY CHECK (id = 1), reason TEXT)")
    conn.execute("CREATE INDEX IF NOT EXISTS prediction_events_key ON prediction_events (kind, key)")
    for op in ("UPDATE", "DELETE"):
        conn.execute(
            f"CREATE TRIGGER IF NOT EXISTS prediction_events_no_{op.lower()} BEFORE {op} ON prediction_events "
            "BEGIN SELECT RAISE(ABORT, 'prediction_events is append-only'); END"
        )
    now = "strftime('%Y-%m-%dT%H:%M:%SZ','now')"
    for table in tables:
        for col in EXTRA_COLUMNS:
            if col not in _columns(conn, table):
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
        cols = _columns(conn, table)
        kind = "single" if table == "paper_bets" else "combo"
        key = "{a}.league || '|' || {a}.event_id" if table == "paper_bets" else "{a}.combo_id"
        new_snap = _snapshot_sql(table, "NEW", cols, "factor_breakdown_json" if table == "paper_bets" else "")
        price_cols = [c for c in ("logged_best_odds", "side", "tier", "latest_close_odds") if c in cols]
        if table == "paper_bets":
            changed = " OR ".join(
                ["OLD.logged_best_odds IS NOT NEW.logged_best_odds", "OLD.side IS NOT NEW.side", "OLD.tier IS NOT NEW.tier",
                 "ABS(COALESCE(NEW.latest_close_odds,0) - COALESCE(OLD.latest_close_odds,0)) >= 0.02 * COALESCE(OLD.latest_close_odds,1)"]
            )
        else:
            price_cols = ["combined_odds", "combined_prob"]
            changed = "OLD.combined_odds IS NOT NEW.combined_odds"
        publish_col = "pick_notified_at" if "pick_notified_at" in cols else ("notified_at" if "notified_at" in cols else None)
        ins, upd, price, publish, delete = _trigger_names(table)
        conn.execute(
            f"CREATE TRIGGER IF NOT EXISTS {ins} AFTER INSERT ON {table} BEGIN "
            f"INSERT INTO prediction_events (at, kind, key, event, snapshot) "
            f"VALUES ({now}, '{kind}', {key.format(a='NEW')}, 'CREATED', {new_snap}); END"
        )
        conn.execute(
            f"CREATE TRIGGER IF NOT EXISTS {upd} AFTER UPDATE OF status ON {table} WHEN OLD.status IS NOT NEW.status BEGIN "
            f"INSERT INTO prediction_events (at, kind, key, event, snapshot) "
            f"VALUES ({now}, '{kind}', {key.format(a='NEW')}, NEW.status, {_snapshot_sql(table, 'NEW', cols)}); END"
        )
        conn.execute(
            f"CREATE TRIGGER IF NOT EXISTS {price} AFTER UPDATE OF {', '.join(price_cols)} ON {table} WHEN {changed} BEGIN "
            f"INSERT INTO prediction_events (at, kind, key, event, snapshot) "
            f"VALUES ({now}, '{kind}', {key.format(a='NEW')}, 'UPDATED', {_snapshot_sql(table, 'NEW', cols)}); END"
        )
        if publish_col:
            conn.execute(
                f"CREATE TRIGGER IF NOT EXISTS {publish} AFTER UPDATE OF {publish_col} ON {table} "
                f"WHEN OLD.{publish_col} IS NULL AND NEW.{publish_col} IS NOT NULL BEGIN "
                f"INSERT INTO prediction_events (at, kind, key, event, snapshot) "
                f"VALUES ({now}, '{kind}', {key.format(a='NEW')}, 'PUBLISHED', {_snapshot_sql(table, 'NEW', cols)}); END"
            )
        conn.execute(
            f"CREATE TRIGGER IF NOT EXISTS {delete} BEFORE DELETE ON {table} BEGIN "
            f"INSERT INTO prediction_events (at, kind, key, event, reason, snapshot) VALUES ({now}, '{kind}', "
            f"{key.format(a='OLD')}, CASE WHEN OLD.status = 'PENDING' THEN 'WITHDRAWN' ELSE 'DELETED_SETTLED' END, "
            f"(SELECT reason FROM prediction_reason WHERE id = 1), {_snapshot_sql(table, 'OLD', cols)}); END"
        )
    _backfill(conn, tables)


def _combo_price_source(leg1_json: str, leg2_json: str) -> str:
    """Infer provenance for combos logged before legs carried `price_source`."""
    sources = set()
    for raw in (leg1_json, leg2_json):
        leg = json.loads(raw or "{}")
        market = str(leg.get("market") or "")
        source = leg.get("price_source")
        if not source:
            if "Double Chance" in market:
                source = "derived"
            elif any(m in market for m in ("Moneyline", "Match Winner")):
                source = "bookmaker"
            else:
                source = "estimated"
        sources.add(source)
    return next((s for s in ("estimated", "derived") if s in sources), "bookmaker")


def _backfill_price_source(conn: sqlite3.Connection, table: str) -> None:
    if table == "paper_combos":
        rows = conn.execute("SELECT combo_id, leg1_json, leg2_json FROM paper_combos WHERE price_source IS NULL").fetchall()
        for combo_id, l1, l2 in rows:
            conn.execute("UPDATE paper_combos SET price_source = ? WHERE combo_id = ?", (_combo_price_source(l1, l2), combo_id))
        return
    # Tennis winners without a live quote were logged at exactly 1.03 x the model's fair odds
    conn.execute(
        "UPDATE paper_bets SET price_source = 'estimated' WHERE price_source IS NULL AND league IN ('atp', 'wta') "
        "AND event_id NOT LIKE '%::%' AND logged_primary_odds > 0 AND ABS(logged_best_odds / logged_primary_odds - 1.03) < 0.006"
    )


def _backfill(conn: sqlite3.Connection, tables: list[str]) -> None:
    for table in tables:
        kind = "single" if table == "paper_bets" else "combo"
        if conn.execute("SELECT 1 FROM prediction_events WHERE kind = ? AND event = 'BACKFILL' LIMIT 1", (kind,)).fetchone():
            continue
        _backfill_price_source(conn, table)
        cols = _columns(conn, table)
        key = "t.league || '|' || t.event_id" if table == "paper_bets" else "t.combo_id"
        conn.execute(
            f"INSERT INTO prediction_events (at, kind, key, event, snapshot) "
            f"SELECT ?, ?, {key}, 'BACKFILL', {_snapshot_sql(table, 't', cols)} FROM {table} t",
            (_now(), kind),
        )
    if "paper_bets" in tables:
        _record_history(conn)


def _record_history(conn: sqlite3.Connection) -> None:
    """Record purged losses and dropped picks once, only on a ledger that actually experienced them."""
    if conn.execute("SELECT 1 FROM prediction_events WHERE event = 'RECOVERED_LOSS' LIMIT 1").fetchone():
        return
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'matches'").fetchone():
        return
    present = []
    for league, event_id in PURGED_LOSS_KEYS:
        base = event_id.split("::", 1)[0]
        m = conn.execute("SELECT kickoff, home, away FROM matches WHERE league = ? AND event_id = ?", (league, base)).fetchone()
        present.append((league, event_id, tuple(m) if m else None))
    if sum(1 for _, _, m in present if m) < 10:
        return
    now = _now()
    for league, event_id, m in present:
        snap = {"league": league, "event_id": event_id, "kickoff": m[0] if m else None, "home": m[1] if m else None,
                "away": m[2] if m else None, "status": "SETTLED", "pnl_best": -1.0}
        conn.execute(
            "INSERT INTO prediction_events (at, kind, key, event, reason, snapshot) VALUES (?, 'single', ?, 'RECOVERED_LOSS', ?, ?)",
            (now, f"{league}|{event_id}", "removed_by_historical_filter", json.dumps(snap)),
        )
    for pick in DROPPED_PICKS:
        conn.execute(
            "INSERT INTO prediction_events (at, kind, key, event, reason, snapshot) VALUES (?, 'single', ?, 'WITHDRAWN', ?, ?)",
            (now, f"{pick['league']}|{pick['event_id']}", "dropped_between_snapshots", json.dumps(pick)),
        )


def set_reason(conn: sqlite3.Connection, text: str) -> None:
    """Attach `text` to WITHDRAWN events from later deletes until `clear_reason` (keep both in one transaction)."""
    ensure_ledger(conn)
    conn.execute("INSERT OR REPLACE INTO prediction_reason (id, reason) VALUES (1, ?)", (text,))


def clear_reason(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM prediction_reason")


@contextmanager
def reason(conn: sqlite3.Connection, text: str):
    set_reason(conn, text)
    try:
        yield conn
    finally:
        clear_reason(conn)


def delete_with_reason(conn: sqlite3.Connection, table: str, why: str, where: str, params: tuple = ()) -> None:
    """Delete matching rows with a reason; writes nothing when no row matches (avoids needless GCS uploads)."""
    if conn.execute(f"SELECT 1 FROM {table} WHERE {where} LIMIT 1", params).fetchone():
        with reason(conn, why):
            conn.execute(f"DELETE FROM {table} WHERE {where}", params)


def record_event(conn: sqlite3.Connection, key: str, event: str, why: str, snapshot: dict[str, Any], kind: str = "single") -> None:
    ensure_ledger(conn)
    conn.execute(
        "INSERT INTO prediction_events (at, kind, key, event, reason, snapshot) VALUES (?, ?, ?, ?, ?, ?)",
        (_now(), kind, key, event, why, json.dumps(snapshot)),
    )


def recovered_losses(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'prediction_events'").fetchone():
        return []
    rows = conn.execute("SELECT key, snapshot FROM prediction_events WHERE event = 'RECOVERED_LOSS'").fetchall()
    out = []
    for key, snap in rows:
        data = json.loads(snap)
        league, event_id = key.split("|", 1)
        if not conn.execute("SELECT 1 FROM paper_bets WHERE league = ? AND event_id = ?", (league, event_id)).fetchone():
            out.append(data)
    return out


def grade_hypothetical(db_path: Path, picks: Iterable[dict[str, Any]]) -> dict[str, float]:
    """Return flat-stake P&L for picks whose match has a final result, using the real settlement rules.

    The picks are inserted into a throwaway database so the live ledger is never touched.
    Keys are `league|event_id`; picks that cannot be graded are omitted.
    """
    from .paper_bet import PAPER_SCHEMA, settle_pending_paper_bets

    picks = list(picks)
    if not picks or not db_path.exists():
        return {}
    with tempfile.TemporaryDirectory() as tmp:
        sandbox = Path(tmp) / "sandbox.db"
        conn = sqlite3.connect(sandbox)
        conn.execute("ATTACH DATABASE ? AS src", (str(db_path),))
        conn.execute("CREATE TABLE matches AS SELECT * FROM src.matches WHERE 0")
        conn.executescript(PAPER_SCHEMA)
        has_details = bool(conn.execute("SELECT 1 FROM src.sqlite_master WHERE name = 'match_details'").fetchone())
        for p in picks:
            league, event_id = str(p.get("league")), str(p.get("event_id"))
            base = event_id.split("::", 1)[0]
            m = conn.execute(
                "SELECT home_score, away_score, outcome FROM src.matches WHERE league = ? AND event_id = ? AND outcome IS NOT NULL",
                (league, base),
            ).fetchone()
            if not m:
                continue
            conn.execute("INSERT INTO matches SELECT * FROM src.matches WHERE league = ? AND event_id = ?", (league, base))
            score = None
            if m[0] is not None and m[1] is not None:
                score = f"{int(m[0])}-{int(m[1])}"
                if has_details:
                    ht = conn.execute(
                        "SELECT ht_home, ht_away FROM src.match_details WHERE league = ? AND event_id = ?", (league, base)
                    ).fetchone()
                    if ht and ht[0] is not None and ht[1] is not None:
                        score += f" ({int(ht[0])}-{int(ht[1])})"
            odds = float(p.get("logged_best_odds") or 0.0)
            if odds <= 1.0 or not p.get("side"):
                continue
            conn.execute(
                """INSERT OR IGNORE INTO paper_bets (league, event_id, kickoff, home, away, side, tier, composite_score, p_mkt,
                   logged_best_odds, logged_primary_odds, latest_close_odds, clv_pct, factor_breakdown_json, logged_at,
                   updated_at, status, settled_score, home_logo, away_logo)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, 0, '{}', ?, ?, 'PENDING', ?, '-', '-')""",
                (league, event_id, p.get("kickoff") or "", p.get("home") or "", p.get("away") or "", p.get("side"),
                 p.get("tier") or "", odds, odds, odds, _now(), _now(), score),
            )
        conn.commit()
        conn.execute("DETACH DATABASE src")
        conn.close()
        settle_pending_paper_bets(sandbox)
        conn = sqlite3.connect(sandbox)
        try:
            return {
                f"{lg}|{eid}": float(pnl)
                for lg, eid, pnl in conn.execute("SELECT league, event_id, pnl_best FROM paper_bets WHERE status = 'SETTLED'")
                if pnl is not None
            }
        finally:
            conn.close()


def _summary(pnls: list[float]) -> dict[str, Any]:
    wins, losses = sum(1 for p in pnls if p > 0), sum(1 for p in pnls if p < 0)
    profit = round(sum(pnls), 3)
    return {"n": len(pnls), "wins": wins, "losses": losses, "profit_u": profit,
            "roi_pct": round(100.0 * profit / len(pnls), 2) if pnls else 0.0}


def ledger_report(db_path: Path) -> dict[str, Any]:
    """Notified vs all-result performance, withdrawn picks graded hypothetically, and results by price source."""
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        ensure_ledger(conn)
        conn.commit()
        bets = [dict(r) for r in conn.execute("SELECT * FROM paper_bets").fetchall()]
        combos = []
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'paper_combos'").fetchone():
            combos = [dict(r) for r in conn.execute("SELECT * FROM paper_combos WHERE status = 'SETTLED' AND pnl IS NOT NULL")]
        live = {f"{b['league']}|{b['event_id']}" for b in bets}
        recovered = recovered_losses(conn)
        withdrawn: dict[str, dict[str, Any]] = {}
        notified_keys = {
            r[0] for r in conn.execute("SELECT DISTINCT key FROM prediction_events WHERE kind = 'single' AND event = 'PUBLISHED'")
        }
        vetoes = {
            r["key"]: r["reason"]
            for r in conn.execute("SELECT key, reason FROM prediction_events WHERE kind = 'single' AND event = 'VETOED' ORDER BY id")
        }
        for r in conn.execute(
            "SELECT key, reason, snapshot FROM prediction_events WHERE kind = 'single' AND event = 'WITHDRAWN' ORDER BY id"
        ):
            if r["key"] in live or r["reason"] == "line_moved_replaced":
                continue
            snap = json.loads(r["snapshot"])
            if snap.get("pick_notified_at"):
                notified_keys.add(r["key"])
            # A match-level veto also removes the match's secondary picks, so fall back to the base event's veto
            snap["reason"] = r["reason"] or vetoes.get(r["key"]) or vetoes.get(r["key"].split("::", 1)[0]) or "unspecified"
            withdrawn[r["key"]] = snap
    finally:
        conn.close()

    graded = grade_hypothetical(db_path, withdrawn.values())
    settled = [b for b in bets if b["status"] == "SETTLED" and b.get("pnl_best") is not None]
    notified = [
        float(b["pnl_best"]) for b in settled
        if b.get("pick_notified_at") or f"{b['league']}|{b['event_id']}" in notified_keys
    ]
    notified += [graded[k] for k in graded if k in notified_keys]
    by_reason: dict[str, list[float]] = {}
    for key, pnl in graded.items():
        by_reason.setdefault(withdrawn[key]["reason"], []).append(pnl)
    by_source: dict[str, list[float]] = {}
    for b in settled:
        by_source.setdefault(settled_price_source(b), []).append(float(b["pnl_best"]))
    for r in recovered:
        by_source.setdefault(recovered_price_source(r), []).append(-1.0)
    combo_source: dict[str, list[float]] = {}
    for c in combos:
        source = c.get("price_source") or _combo_price_source(c["leg1_json"], c["leg2_json"])
        combo_source.setdefault(source, []).append(float(c["pnl"]))

    return {
        "all_results": _summary([float(b["pnl_best"]) for b in settled] + [-1.0] * len(recovered)),
        # Restored losses are excluded here because whether they were notified was not retained
        "notified": _summary(notified),
        "withdrawn": {
            **_summary(list(graded.values())),
            "total_withdrawn": len(withdrawn),
            "by_reason": {k: _summary(v) for k, v in sorted(by_reason.items())},
        },
        "recovered_losses": len(recovered),
        "by_price_source": {k: _summary(v) for k, v in sorted(by_source.items())},
        "combos_by_price_source": {k: _summary(v) for k, v in sorted(combo_source.items())},
    }
