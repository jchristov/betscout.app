"""Interactive Web App Server & Social Publishing Addon (`src/betscout/webapp.py`).

Serves:
  - `GET  /`                  -> Enhanced Quant Desk Web App (`data/dashboard.html`) with live controls
  - `GET  /api/data`          -> JSON payload of `recommendations.json` + live `paper_ledger` + `best_bets`
  - `GET  /api/stream`        -> Server-Sent Events (SSE) live stream pushing ledger, live scores & best bets
  - `GET  /api/best-bets.csv` -> Downloadable CSV (with header) of current best bets
  - `GET  /api/settled.csv`   -> Downloadable CSV (with header) of settled paper bets
  - `POST /api/settle`        -> Trigger immediate live settlement against ESPN & refresh `dashboard.html`
  - `POST /api/sync`          -> Sync & settle ledger + optionally rescan live/upcoming fixtures
  - `POST /api/telegram`      -> Preview or post the formatted Telegram Channel digest (`send_telegram_message`)
"""

from __future__ import annotations

import hmac
import json
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .dashboard import (
    DEFAULT_LOCAL_TZ,
    _format_local_time,
    _league_to_sport_cat,
    _match_day_key,
    build_best_bets_summary,
    generate_dashboard_html,
)
from . import gcs_sync, intelligence, ledger
from .espn import LEAGUE_LABELS, resolve_competition_label
from .paper_bet import (
    get_paper_ledger_summary,
    refresh_t60_starting_xi_gates,
    scan_upcoming_and_log_paper_bets,
    settle_pending_paper_bets,
)
from .telegram_bot import (
    ensure_daily_free_teaser_sent,
    format_discord_digest,
    format_telegram_digest,
    get_discord_env_config,
    get_telegram_env_config,
    notify_inplay_rebound_edges_to_discord,
    notify_new_picks_to_discord,
    notify_new_settlements_to_discord,
    notify_t60_reminders_to_discord,
    send_discord_message,
    send_telegram_message,
)
from .universal_ingest import ingest_universal

_PIPELINE_STATUS: dict[str, Any] = {
    "running": False,
    "step": "Idle",
    "updated_at": None,
    "inplay_alerts_enabled": False,
    "inplay_alert_items": {},
}
_SYNC_EXEC_LOCK = threading.Lock()
# One poller iteration is exposed via POST /api/tick so Cloud Scheduler can drive it when Cloud Run
# runs with request-based CPU billing (background threads are throttled between requests).
_AUTO_POLL_TICK: list[Any] = [None]
_AUTO_POLL_READY = threading.Event()
_AUTO_POLL_LOCK = threading.Lock()


_LAST_AUTO_INGEST_TS: list[float] = [0.0]


def _atomic_write_json(path: Path, payload: Any) -> None:
    """Atomically write JSON via a temp file + POSIX rename so concurrent readers never see truncated output."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(path)


def _atomic_flush_to_gcs(data_dir: Path, db_path: Path) -> None:
    """Prune the cache, then persist local state: generation-guarded API uploads on GCP, else a FUSE/volume copy."""
    import os
    import shutil

    syncer = gcs_sync.syncer_from_env(data_dir)
    gcs_dir = Path(os.environ.get("GCS_MOUNT_DIR") or "/mnt/gcs")
    if syncer is None and not gcs_dir.is_dir():
        return
    if db_path.is_file():
        try:
            src_c = sqlite3.connect(db_path, timeout=30.0)
            try:
                src_c.execute("DELETE FROM gismo_http_cache WHERE expires_at < ?", (time.time() - 3600.0,))
                src_c.commit()
                fl_cnt = int((src_c.execute("PRAGMA freelist_count").fetchone() or [0])[0])
                if fl_cnt >= 5000:
                    src_c.execute("VACUUM")
            finally:
                src_c.close()
        except Exception:
            pass
    if syncer is not None:
        syncer.flush()
        return
    if db_path.is_file():
        local_bak = data_dir / ".betscout.db.backup.tmp"
        tmp_dst = gcs_dir / "betscout.db.sync.tmp"
        try:
            src_c = sqlite3.connect(db_path, timeout=30.0)
            dst_c = sqlite3.connect(local_bak)
            try:
                src_c.backup(dst_c)
            finally:
                dst_c.close()
                src_c.close()
            shutil.copy2(local_bak, tmp_dst)
            os.replace(tmp_dst, gcs_dir / "betscout.db")
        except Exception:
            tmp_dst.unlink(missing_ok=True)
        finally:
            local_bak.unlink(missing_ok=True)
    for fname in ("recommendations.json", "webapp_settings.json", "best_bets.json", "best_bets.csv", "dashboard.html"):
        src_f = data_dir / fname
        if src_f.is_file():
            tmp_dst = gcs_dir / f"{fname}.sync.tmp"
            try:
                shutil.copy2(src_f, tmp_dst)
                os.replace(tmp_dst, gcs_dir / fname)
            except Exception:
                tmp_dst.unlink(missing_ok=True)


from . import load_dotenv as _load_dotenv_once

_load_dotenv_once(override=False)


def get_firebase_auth_config() -> dict[str, Any]:
    """Return Firebase Auth & Cloud Run RBAC configuration from environment variables.
    In local desktop mode (when `K_SERVICE` is not set and `FIREBASE_WEB_API_KEY` is not explicitly exported),
    `enabled` is `False` so local usage requires zero sign-in friction."""
    import os

    is_cloud = bool(os.environ.get("K_SERVICE") or os.environ.get("FIREBASE_AUTH_REQUIRED"))
    api_key = (
        os.environ.get("FIREBASE_WEB_API_KEY")
        or (os.environ.get("VITE_FIREBASE_API_KEY") if is_cloud else "")
        or ""
    ).strip()
    project_id = (
        os.environ.get("FIREBASE_PROJECT_ID")
        or os.environ.get("VITE_FIREBASE_PROJECT_ID")
        or ""
    ).strip()
    auth_domain = (
        os.environ.get("FIREBASE_AUTH_DOMAIN")
        or os.environ.get("VITE_FIREBASE_AUTH_DOMAIN")
        or (f"{project_id}.firebaseapp.com" if project_id else "")
    ).strip()
    raw_admins = (
        os.environ.get("FIREBASE_ADMIN_EMAILS")
        or (os.environ.get("BETSCOUT_ADMIN_EMAILS") if (is_cloud or os.environ.get("FIREBASE_WEB_API_KEY")) else "")
        or ""
    ).strip()
    admin_emails = [x.strip().lower() for x in raw_admins.split(",") if x.strip()]
    cron_secret = (os.environ.get("BETSCOUT_CRON_SECRET") or "").strip()
    return {
        "enabled": bool(api_key and admin_emails),
        "api_key": api_key,
        "project_id": project_id,
        "auth_domain": auth_domain,
        "admin_emails": admin_emails,
        "has_cron_secret": bool(cron_secret),
    }


def verify_admin_request_auth(auth_header: str | None) -> tuple[bool, str | None, str]:
    """Verify an incoming `Authorization: Bearer <token>` header for Admin POST endpoints.
    Returns `(authorized, email_or_actor, error_message)`:
      1. If Firebase Auth RBAC is not enabled (`FIREBASE_WEB_API_KEY` + `FIREBASE_ADMIN_EMAILS` unset),
         returns `(True, 'local_admin', '')` so local desktop usage requires zero login friction.
      2. If `BETSCOUT_CRON_SECRET` is configured and matches the Bearer token, returns `(True, 'cloud_scheduler', '')`.
      3. Otherwise verifies the Firebase ID Token via Google Identity Toolkit (`accounts:lookup`)
         and checks that the verified email is in `FIREBASE_ADMIN_EMAILS`."""
    import os
    import subprocess

    cfg = get_firebase_auth_config()
    if not cfg["enabled"]:
        return True, "local_admin", ""
    role, actor, err = resolve_request_role(Path("data/betscout.db"), auth_header=auth_header)
    return (role == "admin"), actor, err


def resolve_request_role(
    db_path: Path,
    auth_header: str | None = None,
    api_key_header: str | None = None,
    query_token: str | None = None,
    cookie_header: str | None = None,
) -> tuple[str, str | None, str]:
    """Resolve the caller's role (`'admin'`, `'pro'`, or `'free'`), email/actor, and optional error message."""
    import os
    import subprocess
    from urllib.parse import unquote
    from .monetization import check_is_active_subscriber, get_monetization_config, validate_and_meter_api_key

    fb_cfg = get_firebase_auth_config()
    mon_cfg = get_monetization_config(db_path.parent if db_path else None)
    if not fb_cfg["enabled"] and not mon_cfg["enabled"]:
        return "admin", "local_admin", ""

    cookie_token = ""
    cookie_api_k = ""
    if cookie_header:
        for chunk in cookie_header.split(";"):
            part = chunk.strip()
            if part.startswith("__session="):
                cookie_token = unquote(part.split("=", 1)[1].strip())
            elif part.startswith("bs_id_token=") and not cookie_token:
                cookie_token = unquote(part.split("=", 1)[1].strip())
            elif part.startswith("bs_api_key="):
                cookie_api_k = unquote(part.split("=", 1)[1].strip())

    raw_api_k = (api_key_header or cookie_api_k or "").strip()
    if not raw_api_k and auth_header and "bs_live_" in auth_header:
        raw_api_k = auth_header.split()[-1].strip()
    if not raw_api_k and query_token and query_token.startswith("bs_live_"):
        raw_api_k = query_token.strip()
    if raw_api_k.startswith("bs_live_"):
        ok_k, k_info, _, _ = validate_and_meter_api_key(db_path, raw_api_k, required_tier="starter")
        if ok_k:
            return "pro", str(k_info.get("owner_email") or "api_subscriber"), ""

    token = ""
    if auth_header and len(auth_header.strip()) > 7 and auth_header.strip()[:7].lower() == "bearer ":
        token = auth_header.strip()[7:].strip()
    elif query_token and not query_token.startswith("bs_live_"):
        token = query_token.strip()
    elif cookie_token:
        token = cookie_token

    cron_secret = (os.environ.get("BETSCOUT_CRON_SECRET") or "").strip()
    if cron_secret and token and hmac.compare_digest(token.encode(), cron_secret.encode()):
        return "admin", "cloud_scheduler", ""

    if not token:
        return ("free" if mon_cfg["enabled"] else "pro"), None, "Authentication required: Sign in with your Admin Google account to perform this action."

    if not fb_cfg["api_key"]:
        return ("free" if mon_cfg["enabled"] else "pro"), None, "Invalid or unconfigured Firebase Web API key."

    url = f"https://identitytoolkit.googleapis.com/v1/accounts:lookup?key={fb_cfg['api_key']}"
    try:
        proc = subprocess.run(
            [
                "curl", "-sS", "-m", "8", "-X", "POST", url,
                "-H", "Content-Type: application/json",
                "-d", json.dumps({"idToken": token}),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(proc.stdout)
        users = data.get("users") or []
        if not users:
            return "free", None, "Invalid or expired Firebase ID token. Please sign in again."
        u0 = users[0]
        email = str(u0.get("email") or "").strip().lower()
        email_verified = bool(u0.get("emailVerified", True))
        if not email or not email_verified:
            return "free", email, "Verified email address required."
        if email in fb_cfg["admin_emails"]:
            return "admin", email, ""
        is_sub, _tier = check_is_active_subscriber(db_path, email)
        if is_sub or not mon_cfg["enabled"]:
            return "pro", email, f"Read-only account ({email}): only authorized admins can modify server state."
        return "free", email, f"Free account ({email}): upgrade to BetScout Pro to unlock all picks."
    except Exception as exc:
        return "free", None, f"Token verification failed: {exc}"


def verify_admin_request_auth(auth_header: str | None, db_path: Path | None = None) -> tuple[bool, str | None, str]:
    import os
    import subprocess

    cfg = get_firebase_auth_config()
    if not cfg["enabled"]:
        return True, "local_admin", ""

    token = ""
    if auth_header and auth_header.strip().lower().startswith("bearer "):
        token = auth_header.strip()[7:].strip()
    if not token:
        return False, None, "Authentication required: Sign in with your Admin Google account to perform this action."

    cron_secret = (os.environ.get("BETSCOUT_CRON_SECRET") or "").strip()
    if cron_secret and hmac.compare_digest(token.encode(), cron_secret.encode()):
        return True, "cloud_scheduler", ""

    url = f"https://identitytoolkit.googleapis.com/v1/accounts:lookup?key={cfg['api_key']}"
    try:
        proc = subprocess.run(
            [
                "curl", "-sS", "-m", "8", "-X", "POST", url,
                "-H", "Content-Type: application/json",
                "-d", json.dumps({"idToken": token}),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(proc.stdout)
        users = data.get("users") or []
        if not users:
            return False, None, "Invalid or expired Firebase ID token. Please sign in again."
        u0 = users[0]
        email = str(u0.get("email") or "").strip().lower()
        email_verified = bool(u0.get("emailVerified", True))
        if not email or not email_verified:
            return False, email, "Verified email address required."
        if email not in cfg["admin_emails"]:
            return False, email, f"Read-only account ({email}): only authorized admins can modify server state."
        return True, email, ""
    except Exception as exc:
        return False, None, f"Token verification failed: {exc}"


def _load_webapp_settings(data_dir: Path) -> dict[str, Any]:
    import os
    cfg_file = data_dir / "webapp_settings.json"
    env_default = (os.environ.get("INPLAY_ALERTS_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")
    defaults: dict[str, Any] = {
        "inplay_alerts_enabled": env_default,
        "inplay_alert_items": {},
        "settlement_alerts_enabled": True,
        "bankroll_eur": 1000.0,
        "default_bet_budget_eur": 100.0,
        "default_risk_mode": "balanced",
        "default_sort": "time",
        "min_odds": 1.10,
        "tennis_banker_min_prob": 0.70,
        "mispricing_min_edge_pp": 2.0,
        "mispricing_min_ev_pct": 2.0,
        "daily_digest_hour": (os.environ.get("DAILY_DIGEST_HOUR") or "").strip(),
        "disabled_sports": [],
        "sport_webhooks": {},
        "telegram_sport_chats": {},
    }
    if cfg_file.exists():
        try:
            d = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                defaults.update(d)
        except Exception:
            pass
    _PIPELINE_STATUS["inplay_alerts_enabled"] = bool(defaults.get("inplay_alerts_enabled", False))
    raw_items = defaults.get("inplay_alert_items")
    _PIPELINE_STATUS["inplay_alert_items"] = dict(raw_items) if isinstance(raw_items, dict) else {}
    defaults["inplay_alerts_enabled"] = _PIPELINE_STATUS["inplay_alerts_enabled"]
    defaults["inplay_alert_items"] = _PIPELINE_STATUS["inplay_alert_items"]
    if not isinstance(defaults.get("disabled_sports"), list):
        defaults["disabled_sports"] = []
    else:
        defaults["disabled_sports"] = [str(x).lower().strip() for x in defaults["disabled_sports"] if x]
    if not isinstance(defaults.get("sport_webhooks"), dict):
        defaults["sport_webhooks"] = {}
    if not isinstance(defaults.get("telegram_sport_chats"), dict):
        defaults["telegram_sport_chats"] = {}
    return defaults


def _save_webapp_settings(
    data_dir: Path,
    inplay_alerts_enabled: bool | None = None,
    item_key: str | None = None,
    item_enabled: bool | None = None,
    updates: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cur = _load_webapp_settings(data_dir)
    if updates and isinstance(updates, dict):
        for k in (
            "inplay_alerts_enabled",
            "settlement_alerts_enabled",
            "bankroll_eur",
            "default_bet_budget_eur",
            "default_risk_mode",
            "default_sort",
            "min_odds",
            "tennis_banker_min_prob",
            "mispricing_min_edge_pp",
            "mispricing_min_ev_pct",
            "daily_digest_hour",
        ):
            if k in updates and updates[k] is not None:
                cur[k] = updates[k]
        if isinstance(updates.get("disabled_sports"), list):
            cur["disabled_sports"] = [str(x).lower().strip() for x in updates["disabled_sports"] if x]
            # Remove any uncompleted pre-match PENDING paper_bets for disabled sports while keeping SETTLED rows in the ledger
            db_f = data_dir / "betscout.db"
            if db_f.exists() and cur["disabled_sports"]:
                try:
                    dis_set = set(cur["disabled_sports"])
                    c_dis = sqlite3.connect(db_f, timeout=15.0)
                    c_dis.row_factory = sqlite3.Row
                    with ledger.reason(c_dis, "sport_disabled"):
                        for r_p in c_dis.execute("SELECT league, event_id FROM paper_bets WHERE status = 'PENDING' AND (is_live = 0 OR is_live IS NULL)").fetchall():
                            if _league_to_sport_cat(r_p["league"]) in dis_set or str(r_p["league"]).lower() in dis_set:
                                c_dis.execute("DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND status = 'PENDING'", (r_p["league"], r_p["event_id"]))
                    c_dis.commit()
                    c_dis.close()
                except Exception:
                    pass
        if isinstance(updates.get("sport_webhooks"), dict):
            sw = dict(cur.get("sport_webhooks") or {})
            for sk, sv in updates["sport_webhooks"].items():
                sw[str(sk).lower()] = str(sv or "").strip()
            cur["sport_webhooks"] = sw
        if isinstance(updates.get("telegram_sport_chats"), dict):
            tc = dict(cur.get("telegram_sport_chats") or {})
            for sk, sv in updates["telegram_sport_chats"].items():
                tc[str(sk).lower()] = str(sv or "").strip()
            cur["telegram_sport_chats"] = tc
    if inplay_alerts_enabled is not None:
        cur["inplay_alerts_enabled"] = bool(inplay_alerts_enabled)
    items_map = dict(cur.get("inplay_alert_items") or {})
    if item_key:
        items_map[str(item_key).lower()] = bool(item_enabled)
    cur["inplay_alert_items"] = items_map
    _PIPELINE_STATUS["inplay_alerts_enabled"] = bool(cur.get("inplay_alerts_enabled", False))
    _PIPELINE_STATUS["inplay_alert_items"] = items_map
    cfg_file = data_dir / "webapp_settings.json"
    try:
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        cfg_file.write_text(json.dumps(cur, indent=2), encoding="utf-8")
    except Exception:
        pass
    return cur


_TOTAL_MATCHES_CACHE: dict[str, tuple[float, int]] = {}


def _get_cached_total_matches(db_path: Path) -> int:
    key = str(db_path)
    now = time.monotonic()
    hit = _TOTAL_MATCHES_CACHE.get(key)
    if hit and (now - hit[0]) < 300.0:
        return hit[1]
    cnt = 59062
    if db_path.exists():
        try:
            conn = sqlite3.connect(db_path, timeout=10.0)
            cnt = int(conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0] or cnt)
            conn.close()
        except Exception:
            pass
    _TOTAL_MATCHES_CACHE[key] = (now, cnt)
    return cnt


def _build_live_snapshot(
    rec_path: Path,
    db_path: Path,
    min_odds: float = 1.10,
    sport: str = "all",
    run_settle: bool = False,
    role: str = "admin",
) -> dict[str, Any]:
    from .paper_bet import build_recommended_2leg_doubles

    newly_settled = 0
    if run_settle and db_path.exists():
        try:
            newly_settled = settle_pending_paper_bets(db_path)
            if newly_settled > 0:
                notify_new_settlements_to_discord(db_path)
        except Exception:
            newly_settled = 0

    cfg_now = _load_webapp_settings(db_path.parent)
    dis_sports = set(cfg_now.get("disabled_sports") or [])
    rec = json.loads(rec_path.read_text(encoding="utf-8")) if rec_path.exists() else {}
    raw_soccer_all = rec.get("qualifying_picks") or []
    vetoed_bets_n = sum(1 for p in raw_soccer_all if str(p.get("action") or "").startswith("VETOED"))
    ledger = get_paper_ledger_summary(db_path) if db_path.exists() else {}
    filtered_bets = []
    for tr in ledger.get("bets") or []:
        tr["kickoff_local"] = _format_local_time(tr.get("kickoff") or "", DEFAULT_LOCAL_TZ)
        tr["announced_local"] = _format_local_time(tr.get("logged_at") or rec.get("generated_at") or "", DEFAULT_LOCAL_TZ)
        tr["ended_local"] = (
            _format_local_time(tr.get("ended_at") or tr.get("updated_at") or "", DEFAULT_LOCAL_TZ)
            if tr.get("status") == "SETTLED" and (tr.get("ended_at") or tr.get("updated_at"))
            else ""
        )
        tr["day_key"] = _match_day_key(tr.get("kickoff") or "", DEFAULT_LOCAL_TZ)
        tr["league_label"] = resolve_competition_label(
            tr["league"], tr.get("home") or "", tr.get("away") or ""
        )
        tr["sport_cat"] = _league_to_sport_cat(tr["league"])
        # Keep completed (SETTLED) bets in the ledger even if their sport is toggled off; exclude non-settled bets for disabled sports
        if tr.get("status") != "SETTLED" and tr["sport_cat"] in dis_sports:
            continue
        filtered_bets.append(tr)
    if ledger:
        ledger["bets"] = filtered_bets
        ledger["pending_count"] = sum(1 for t in filtered_bets if t.get("status") == "PENDING" and not t.get("is_live"))
        ledger["live_count"] = sum(1 for t in filtered_bets if t.get("status") in ("PENDING", "LIVE") and t.get("is_live"))
    rec["paper_ledger"] = ledger
    if role == "free":
        from .monetization import get_monetization_config, redact_recommendations_for_free_tier

        mon_cfg = get_monetization_config(db_path.parent)
        if mon_cfg["enabled"]:
            rec = redact_recommendations_for_free_tier(rec, free_preview_count=mon_cfg["free_preview_picks_count"])
            ledger = rec.get("paper_ledger") or ledger
    best_bets = build_best_bets_summary(rec, min_odds=min_odds, sport_filter=sport, disabled_sports=dis_sports)
    doubles_list = (
        rec.get("recommended_doubles")
        or build_recommended_2leg_doubles(
            rec.get("qualifying_picks") or [],
            rec.get("tennis_picks") or [],
            rec.get("other_sport_picks") or [],
            max_doubles=8,
        )
    )
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "ok": True,
        "server_time_utc": now_utc,
        "server_time_local": _format_local_time(now_utc, DEFAULT_LOCAL_TZ),
        "generated_at": rec.get("generated_at"),
        "generated_at_local": _format_local_time(rec.get("generated_at") or "", DEFAULT_LOCAL_TZ),
        "timezone": DEFAULT_LOCAL_TZ,
        "role": role,
        "total_matches": _get_cached_total_matches(db_path),
        "vetoed_bets": vetoed_bets_n,
        "settings": cfg_now,
        "discord_env": get_discord_env_config(custom_sport_webhooks=cfg_now.get("sport_webhooks")),
        "telegram_env": get_telegram_env_config(),
        "pipeline_status": dict(_PIPELINE_STATUS),
        "newly_settled": newly_settled,
        "paper_ledger": ledger,
        "best_bets_count": len(best_bets),
        "best_bets": best_bets,
        "recommended_doubles": doubles_list,
        "backtest_risk": rec.get("backtest_risk") or {},
        "qualifying_picks": rec.get("qualifying_picks", []),
        "tennis_picks": rec.get("tennis_picks", []),
        "other_sport_picks": rec.get("other_sport_picks", []),
    }


_MATCHUP_DETAIL_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_ANALYZE_LIVE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _lookup_matchup_detail(db_path: Path, rec_path: Path, home: str, away: str, league: str = "") -> dict[str, Any]:
    """Return H2H history, Last-6 form for both sides, and Exact-Score / Set-Score breakdown for the Matchup Inspector modal."""
    h = (home or "").strip()
    a = (away or "").strip()
    lg = (league or "").strip().lower()
    cache_key = f"{db_path}:{h.lower()}:{a.lower()}:{lg}"
    now_ts = time.time()
    cached_hit = _MATCHUP_DETAIL_CACHE.get(cache_key)
    if cached_hit and (now_ts - cached_hit[0] < 180.0):
        return cached_hit[1]

    h2h_rows: list[dict[str, Any]] = []
    form_home: list[dict[str, Any]] = []
    form_away: list[dict[str, Any]] = []
    if db_path.exists() and h and a:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        for r in conn.execute(
            """
            SELECT league, kickoff, home, away, home_score, away_score, outcome
            FROM matches
            WHERE outcome IS NOT NULL AND ((home = ? AND away = ?) OR (home = ? AND away = ?))
            ORDER BY kickoff DESC LIMIT 8
            """,
            (h, a, a, h),
        ).fetchall():
            sc = f"{int(r['home_score'])}-{int(r['away_score'])}" if r["home_score"] is not None and r["away_score"] is not None else r["outcome"]
            h2h_rows.append({"date": str(r["kickoff"])[:10], "league": r["league"], "home": r["home"], "away": r["away"], "score": sc, "outcome": r["outcome"]})

        for team_name, bucket in ((h, form_home), (a, form_away)):
            for r in conn.execute(
                """
                SELECT league, kickoff, home, away, home_score, away_score, outcome
                FROM matches
                WHERE outcome IS NOT NULL AND (home = ? OR away = ?)
                ORDER BY kickoff DESC LIMIT 6
                """,
                (team_name, team_name),
            ).fetchall():
                is_h = r["home"] == team_name
                opp = r["away"] if is_h else r["home"]
                res = "D" if r["outcome"] == "D" else ("W" if ((is_h and r["outcome"] == "H") or (not is_h and r["outcome"] == "A")) else "L")
                sc = f"{int(r['home_score'])}-{int(r['away_score'])}" if r["home_score"] is not None and r["away_score"] is not None else r["outcome"]
                bucket.append({"date": str(r["kickoff"])[:10], "opp": opp, "venue": "H" if is_h else "A", "result": res, "score": sc})
        conn.close()

    model_pick_detail: dict[str, Any] = {}
    sr_mid_hint: str | None = None
    match_date_hint: str | None = None
    if rec_path.exists():
        try:
            rec = json.loads(rec_path.read_text(encoding="utf-8"))
            for p in rec.get("qualifying_picks") or []:
                if p.get("home") == h and p.get("away") == a:
                    model_pick_detail = p
                    match_date_hint = str(p.get("kickoff") or "")[:10] or None
                    break
            if not model_pick_detail:
                for tp in rec.get("tennis_picks") or []:
                    if tp.get("player_1") == h and tp.get("player_2") == a:
                        model_pick_detail = tp
                        match_date_hint = str(tp.get("kickoff") or "")[:10] or None
                        break
            if not model_pick_detail:
                for op in rec.get("other_sport_picks") or []:
                    if op.get("home") == h and op.get("away") == a:
                        model_pick_detail = op
                        match_date_hint = str(op.get("kickoff") or "")[:10] or None
                        if str(op.get("event_id") or "").startswith("sr_"):
                            sr_mid_hint = str(op["event_id"]).replace("sr_", "")
                        break
        except Exception:
            pass
    if db_path.exists():
        try:
            conn_pt = sqlite3.connect(db_path)
            conn_pt.row_factory = sqlite3.Row
            pt_r = conn_pt.execute(
                "SELECT * FROM paper_bets WHERE home = ? AND away = ? ORDER BY kickoff DESC LIMIT 1",
                (h, a),
            ).fetchone()
            conn_pt.close()
            if pt_r:
                if str(pt_r["event_id"] or "").startswith("sr_"):
                    sr_mid_hint = str(pt_r["event_id"]).replace("sr_", "")
                if not match_date_hint and pt_r["kickoff"]:
                    match_date_hint = str(pt_r["kickoff"])[:10]
                if not model_pick_detail:
                    model_pick_detail = {
                        "league": pt_r["league"],
                        "league_label": resolve_competition_label(pt_r["league"], h, a),
                        "event_id": pt_r["event_id"],
                        "kickoff": pt_r["kickoff"],
                        "side": pt_r["side"],
                        "pick": h if pt_r["side"] == "H" else a,
                        "tier": pt_r["tier"],
                        "score": pt_r["composite_score"],
                        "p_mkt": pt_r["p_mkt"],
                        "best_odds": pt_r["logged_best_odds"],
                        "open_odds": pt_r["open_odds"],
                        "close_odds": pt_r["latest_close_odds"],
                        "clv_pct": round(float(pt_r["clv_pct"] or 0.0) * 100.0, 2),
                        "status": pt_r["status"],
                        "settled_score": pt_r["settled_score"],
                        "settled_outcome": pt_r["settled_outcome"],
                        "pnl_best": pt_r["pnl_best"],
                        "exact_score_pred": pt_r["exact_score_pred"],
                        "factors": json.loads(pt_r["factor_breakdown_json"] or "{}"),
                    }
                else:
                    for extra_k in ("status", "settled_score", "settled_outcome", "pnl_best", "exact_score_pred"):
                        if pt_r[extra_k] is not None and extra_k not in model_pick_detail:
                            model_pick_detail[extra_k] = pt_r[extra_k]
        except Exception:
            pass

    if model_pick_detail:
        raw_pk = str(model_pick_detail.get("pick") or "").strip()
        raw_side = str(model_pick_detail.get("side") or (raw_pk if raw_pk in ("H", "A", "D") else "")).strip()
        if not raw_pk or raw_pk in ("H", "A", "D"):
            model_pick_detail["pick"] = model_pick_detail.get("pick_name") or (h if raw_side == "H" else a)
        if not model_pick_detail.get("side") and raw_side:
            model_pick_detail["side"] = raw_side

    statshub_intel: dict[str, Any] = {}
    try:
        from .sportradar_statshub import (
            fetch_player_lastx_form,
            fetch_statshub_gismo,
            lookup_statshub_match_intel,
        )

        inferred_lg = (
            lg
            or str(model_pick_detail.get("tour") or model_pick_detail.get("league") or model_pick_detail.get("sport") or "")
            or (str(h2h_rows[0].get("league") or "") if h2h_rows else "")
        ).lower()
        sp_hint = _league_to_sport_cat(inferred_lg) if inferred_lg else "soccer"
        sh_res = lookup_statshub_match_intel(h, a, sport=sp_hint, date_ymd=match_date_hint)
        if not sh_res.get("found") and sp_hint == "soccer":
            sh_res_t = lookup_statshub_match_intel(h, a, sport="tennis", date_ymd=match_date_hint)
            if sh_res_t.get("found"):
                sh_res = sh_res_t
                sp_hint = "tennis"
        if sh_res.get("found"):
            statshub_intel = sh_res
            if not form_home and sh_res.get("home_uid"):
                form_home = fetch_player_lastx_form(sh_res["home_uid"], limit=6)
            if not form_away and sh_res.get("away_uid"):
                form_away = fetch_player_lastx_form(sh_res["away_uid"], limit=6)
            if not h2h_rows and sh_res.get("h2h_rows"):
                h2h_rows = list(sh_res["h2h_rows"])

        if sr_mid_hint and (not form_home or not form_away or not h2h_rows or model_pick_detail.get("settled_score")):
            info_sr = fetch_statshub_gismo("match_info_statshub", sr_mid_hint, client_alias="sportradar", ttl_sec=600) or {}
            m_sr = info_sr.get("match") or {}
            t_sr = m_sr.get("teams") or {}
            h_uid_sr = (t_sr.get("home") or {}).get("uid") or (t_sr.get("home") or {}).get("_id")
            a_uid_sr = (t_sr.get("away") or {}).get("uid") or (t_sr.get("away") or {}).get("_id")
            # Enrich settled_score with interim period/set/half-time scores if not already present
            cur_sc = str(model_pick_detail.get("settled_score") or "").strip()
            periods_sr = m_sr.get("periods") or {}
            if cur_sc and "(" not in cur_sc and isinstance(periods_sr, dict):
                p_list = [
                    f"{periods_sr[pk]['home']}-{periods_sr[pk]['away']}"
                    for pk in ("p1", "p2", "p3", "p4", "p5")
                    if isinstance(periods_sr.get(pk), dict)
                    and periods_sr[pk].get("home") is not None
                    and periods_sr[pk].get("away") is not None
                ]
                if p_list:
                    model_pick_detail["settled_score"] = f"{cur_sc} ({', '.join(p_list)})"
            if h_uid_sr and not form_home:
                form_home = fetch_player_lastx_form(h_uid_sr, limit=6)
            if a_uid_sr and not form_away:
                form_away = fetch_player_lastx_form(a_uid_sr, limit=6)
            if h_uid_sr and a_uid_sr and not h2h_rows:
                vs_sr = fetch_statshub_gismo("stats_team_versus", f"{h_uid_sr}/{a_uid_sr}/8", client_alias="common", ttl_sec=600) or {}
                for vm in (vs_sr.get("matches") or [])[:8]:
                    res_v = vm.get("result") or {}
                    if res_v.get("home") is None or res_v.get("away") is None:
                        continue
                    vh_n = ((vm.get("teams") or {}).get("home") or {}).get("name") or h
                    va_n = ((vm.get("teams") or {}).get("away") or {}).get("name") or a
                    v_dt = (vm.get("time") or {}).get("date") or ""
                    vp = vm.get("periods") or {}
                    vp_list = [
                        f"{vp[pk]['home']}-{vp[pk]['away']}"
                        for pk in ("p1", "p2", "p3", "p4", "p5")
                        if isinstance(vp.get(pk), dict) and vp[pk].get("home") is not None and vp[pk].get("away") is not None
                    ]
                    v_sc_str = f"{res_v['home']}-{res_v['away']}" + (f" ({', '.join(vp_list)})" if vp_list else "")
                    h2h_rows.append({
                        "date": v_dt,
                        "league": lg or sp_hint,
                        "home": vh_n,
                        "away": va_n,
                        "score": v_sc_str,
                        "outcome": "H" if int(res_v["home"]) > int(res_v["away"]) else ("A" if int(res_v["away"]) > int(res_v["home"]) else "D"),
                    })
    except Exception:
        statshub_intel = {}

    # Compute H2H Edge summary bar (home_wins, draws, away_wins, home_win_pct, draw_pct, away_win_pct)
    h2h_home_w = 0
    h2h_draws = 0
    h2h_away_w = 0
    h_low = h.lower()
    a_low = a.lower()
    for hm in h2h_rows:
        out_c = str(hm.get("outcome") or "").upper()
        mh_low = str(hm.get("home") or "").lower()
        if out_c == "D":
            h2h_draws += 1
        elif out_c in ("H", "A"):
            winner_is_mh = out_c == "H"
            mh_is_main_home = (mh_low == h_low) or (h_low in mh_low) or (mh_low in h_low)
            if (winner_is_mh and mh_is_main_home) or (not winner_is_mh and not mh_is_main_home):
                h2h_home_w += 1
            else:
                h2h_away_w += 1
    h2h_tot = h2h_home_w + h2h_draws + h2h_away_w
    h2h_h_pct = round((h2h_home_w / h2h_tot) * 100) if h2h_tot > 0 else 0
    h2h_d_pct = round((h2h_draws / h2h_tot) * 100) if h2h_tot > 0 else 0
    h2h_a_pct = max(0, 100 - h2h_h_pct - h2h_d_pct) if h2h_tot > 0 else 0
    h2h_edge_bar = {
        "total_meetings": h2h_tot,
        "home_wins": h2h_home_w,
        "draws": h2h_draws,
        "away_wins": h2h_away_w,
        "home_win_pct": h2h_h_pct,
        "draw_pct": h2h_d_pct,
        "away_win_pct": h2h_a_pct,
    }

    # Compute 2-Way / 3-Way Win Probability bar from live markets or model_pick_detail
    # For 2-way sports (Tennis, Basketball, Hockey, NFL, Table Tennis, Darts, Volleyball, Baseball), draw_pct is strictly 0.0
    # and home_pct + away_pct always sum to 100.0%.
    is_three_way_sport = sp_hint in ("soccer", "handball") and not model_pick_detail.get("tour")
    pm = (statshub_intel.get("primary_markets") or {}) if isinstance(statshub_intel, dict) else {}
    cm = (statshub_intel.get("consensus_markets") or {}) if isinstance(statshub_intel, dict) else {}
    oh = pm.get("odds_home") or cm.get("odds_home")
    od = (pm.get("odds_draw") or cm.get("odds_draw")) if is_three_way_sport else None
    oa = pm.get("odds_away") or cm.get("odds_away")
    win_prob_bar: dict[str, Any] | None = None
    if oh and oa and float(oh) > 1.0 and float(oa) > 1.0:
        inv1 = 1.0 / float(oh)
        invx = (1.0 / float(od)) if (od and float(od) > 1.0 and is_three_way_sport) else 0.0
        inv2 = 1.0 / float(oa)
        inv_s = inv1 + invx + inv2
        hp_pct = round((inv1 / inv_s) * 100.0, 1)
        if invx > 0:
            ap_pct = round((inv2 / inv_s) * 100.0, 1)
            dp_pct = round(max(0.0, 100.0 - hp_pct - ap_pct), 1)
        else:
            dp_pct = 0.0
            ap_pct = round(max(0.0, 100.0 - hp_pct), 1)
        win_prob_bar = {
            "home_pct": hp_pct,
            "draw_pct": dp_pct,
            "away_pct": ap_pct,
            "odds_home": round(float(oh), 2),
            "odds_draw": round(float(od), 2) if (od and invx > 0) else None,
            "odds_away": round(float(oa), 2),
        }
    elif model_pick_detail:
        p_fav = float(model_pick_detail.get("p_model") or model_pick_detail.get("win_prob") or model_pick_detail.get("p_mkt") or 0.0)
        if p_fav > 0.0:
            side_p = str(model_pick_detail.get("side") or "H").upper()
            fav_pct = round(p_fav * 100.0, 1)
            if is_three_way_sport and model_pick_detail.get("synthetic_dc_odds"):
                d_est = round(min(22.0, max(8.0, (100.0 - fav_pct) * 0.45)), 1)
                dog_pct = round(max(2.0, 100.0 - fav_pct - d_est), 1)
                d_final = round(max(0.0, 100.0 - fav_pct - dog_pct), 1)
            else:
                d_final = 0.0
                dog_pct = round(max(0.0, 100.0 - fav_pct), 1)
            hp_pct = fav_pct if side_p == "H" else dog_pct
            ap_pct = dog_pct if side_p == "H" else fav_pct
            fav_o = float(model_pick_detail.get("best_odds") or model_pick_detail.get("odds") or round(1.0 / max(p_fav, 0.08), 2))
            win_prob_bar = {
                "home_pct": hp_pct,
                "draw_pct": d_final,
                "away_pct": ap_pct,
                "odds_home": round(fav_o, 2) if side_p == "H" else None,
                "odds_draw": None,
                "odds_away": round(fav_o, 2) if side_p == "A" else None,
            }

    resolved_sr_mid = (statshub_intel.get("sr_match_id") if isinstance(statshub_intel, dict) else None) or sr_mid_hint
    is_individual_sport = sp_hint in ("tennis", "table_tennis", "darts", "snooker", "mma") or bool(model_pick_detail.get("tour"))
    home_img_url = str(model_pick_detail.get("home_logo") or "").strip()
    away_img_url = str(model_pick_detail.get("away_logo") or "").strip()
    try:
        from betscout_sdk import get_team_logo_url, resolve_player_headshot_url

        h_uid_val = statshub_intel.get("home_uid") if isinstance(statshub_intel, dict) else None
        a_uid_val = statshub_intel.get("away_uid") if isinstance(statshub_intel, dict) else None
        if not home_img_url:
            if not is_individual_sport and h_uid_val:
                home_img_url = get_team_logo_url(h_uid_val, size="big")
            elif is_individual_sport:
                home_img_url = resolve_player_headshot_url(h)
        if not away_img_url:
            if not is_individual_sport and a_uid_val:
                away_img_url = get_team_logo_url(a_uid_val, size="big")
            elif is_individual_sport:
                away_img_url = resolve_player_headshot_url(a)
    except Exception:
        pass

    # Enrich soccer matchups with FunStats.fyi + OLBG + SportyTrader intelligence
    # (long-term 20-match H2H, 300+-field standings splits, 133k-match calibration, streaks, xG, consensus)
    funstats_intel: dict[str, Any] | None = None
    if not is_individual_sport and sp_hint in ("soccer", "football", ""):
        try:
            from .funstats import lookup_funstats_match_intel

            funstats_intel = lookup_funstats_match_intel(h, a, league_hint=lg or None)
            if isinstance(funstats_intel, dict) and funstats_intel.get("available"):
                if not home_img_url and (funstats_intel.get("home_team") or {}).get("logo"):
                    home_img_url = str(funstats_intel["home_team"]["logo"])
                if not away_img_url and (funstats_intel.get("away_team") or {}).get("logo"):
                    away_img_url = str(funstats_intel["away_team"]["logo"])
                lt_h2h = funstats_intel.get("h2h_long_term") or {}
                if not h2h_rows and isinstance(lt_h2h.get("meetings"), list) and lt_h2h["meetings"]:
                    for fm in lt_h2h["meetings"][:10]:
                        fh_g = fm.get("home_goals")
                        fa_g = fm.get("away_goals")
                        if fh_g is None or fa_g is None:
                            continue
                        f_out = "H" if int(fh_g) > int(fa_g) else ("A" if int(fa_g) > int(fh_g) else "D")
                        h2h_rows.append({
                            "date": str(fm.get("date") or "")[:10],
                            "league": str(fm.get("league") or lg or "soccer"),
                            "home": str(fm.get("home") or h),
                            "away": str(fm.get("away") or a),
                            "score": f"{int(fh_g)}-{int(fa_g)}",
                            "outcome": f_out,
                        })
                    h2h_edge_bar = {
                        "total_meetings": int(lt_h2h.get("total_meetings") or len(h2h_rows)),
                        "home_wins": int(lt_h2h.get("home_wins") or 0),
                        "draws": int(lt_h2h.get("draws") or 0),
                        "away_wins": int(lt_h2h.get("away_wins") or 0),
                        "home_win_pct": round(float(lt_h2h.get("home_win_pct") or 0)),
                        "draw_pct": round(float(lt_h2h.get("draw_pct") or 0)),
                        "away_win_pct": round(float(lt_h2h.get("away_win_pct") or 0)),
                    }
                lt_h2h = funstats_intel.get("h2h_long_term")
                if isinstance(lt_h2h, dict) and int(lt_h2h.get("total_meetings") or 0) > len(h2h_rows):
                    h2h_rows = []
                    for m in (lt_h2h.get("meetings") or [])[:15]:
                        gh_m = int(m.get("home_goals") or 0)
                        ga_m = int(m.get("away_goals") or 0)
                        out_code = "H" if gh_m > ga_m else ("A" if ga_m > gh_m else "D")
                        h2h_rows.append(
                            {
                                "date": m.get("date"),
                                "home": m.get("home"),
                                "away": m.get("away"),
                                "score": m.get("score"),
                                "outcome": out_code,
                                "winner": m.get("winner_for_matchup"),
                                "league": m.get("league"),
                            }
                        )
                    tot_m = int(lt_h2h.get("total_meetings") or 0)
                    if tot_m > 0:
                        hw = int(lt_h2h.get("home_wins") or 0)
                        dr = int(lt_h2h.get("draws") or 0)
                        aw = int(lt_h2h.get("away_wins") or 0)
                        h2h_edge_bar = {
                            "total": tot_m,
                            "home_wins": hw,
                            "draws": dr,
                            "away_wins": aw,
                            "home_pct": round(100.0 * hw / tot_m, 1),
                            "draw_pct": round(100.0 * dr / tot_m, 1),
                            "away_pct": round(100.0 * aw / tot_m, 1),
                            "avg_total_goals": lt_h2h.get("avg_total_goals"),
                            "btts_pct": lt_h2h.get("btts_pct"),
                            "over_25_pct": lt_h2h.get("over_25_pct"),
                            "span_years": lt_h2h.get("span_years"),
                        }
        except Exception:
            funstats_intel = None

    result_payload = {
        "ok": True,
        "home": h,
        "away": a,
        "league": lg,
        "sr_match_id": int(resolved_sr_mid) if resolved_sr_mid and str(resolved_sr_mid).isdigit() else None,
        "home_headshot_url": home_img_url,
        "away_headshot_url": away_img_url,
        "home_is_club": not is_individual_sport,
        "away_is_club": not is_individual_sport,
        "h2h": h2h_rows,
        "h2h_edge": h2h_edge_bar,
        "win_prob_bar": win_prob_bar,
        "form_home": form_home,
        "form_away": form_away,
        "pick_detail": model_pick_detail,
        "live_intel": statshub_intel,
        "statshub": statshub_intel,
        "player_props": (statshub_intel.get("player_props") if isinstance(statshub_intel, dict) else None)
        or {"top_scorers": [], "top_card_recipients": []},
        "deep_stats": funstats_intel,
    }
    _MATCHUP_DETAIL_CACHE[cache_key] = (now_ts, result_payload)
    return result_payload


def _build_match_center_dossier_payload(
    db_path: Path,
    rec_path: Path,
    match_id: str | int | None = None,
    home: str = "",
    away: str = "",
    league: str = "",
) -> dict[str, Any]:
    """Build the full 3-tab Match Center dossier payload for `/api/match-center` and `/match/:id`.
    Combines `BetScoutClient.get_match_center_dossier` with local BetScout `pick_detail`, `win_prob_bar`, and `h2h_edge`."""
    from betscout_sdk import (
        get_country_flag_url,
        get_team_logo_url,
        resolve_competition_crest_url,
        resolve_player_headshot_url,
    )
    from .sportradar_statshub import get_sdk_client

    local_detail: dict[str, Any] = {}
    resolved_mid: int | None = int(match_id) if (match_id is not None and str(match_id).isdigit()) else None

    if home and away:
        local_detail = _lookup_matchup_detail(db_path, rec_path, home, away, league)
        if not resolved_mid and local_detail.get("sr_match_id"):
            resolved_mid = int(local_detail["sr_match_id"])

    sdk = get_sdk_client()
    dossier: dict[str, Any] = {}
    if resolved_mid:
        try:
            dossier = sdk.get_match_center_dossier(resolved_mid) or {}
        except Exception:
            dossier = {}

    mi_match = ((dossier.get("match_info") or {}).get("match")) or (
        (dossier.get("timeline_delta") or {}).get("match")
    ) or {}
    teams = mi_match.get("teams") or {}
    h_team = teams.get("home") or {}
    a_team = teams.get("away") or {}

    if not local_detail and h_team.get("name") and a_team.get("name"):
        h_n = str(h_team.get("name") or "")
        a_n = str(a_team.get("name") or "")
        if "," in h_n:
            p1, p2 = [x.strip() for x in h_n.split(",", 1)]
            h_n = f"{p2} {p1}"
        if "," in a_n:
            p1, p2 = [x.strip() for x in a_n.split(",", 1)]
            a_n = f"{p2} {p1}"
        sp_arg = "tennis" if int(dossier.get("sport_id") or 1) == 5 else "soccer"
        local_detail = _lookup_matchup_detail(db_path, rec_path, h_n, a_n, sp_arg)

    if h_team.get("name") or a_team.get("name"):
        h_uid = h_team.get("uid") or h_team.get("_id")
        a_uid = a_team.get("uid") or a_team.get("_id")
        rc_iso = (((dossier.get("match_info") or {}).get("realcategory") or {}).get("cc") or {}).get("a2")
        h_iso = (
            (h_team.get("cc") or {}).get("a2")
            or (h_team.get("countrycode") or {}).get("a2")
            or (((dossier.get("home_profile") or {}).get("countrycode") or {}).get("a2"))
            or rc_iso
            or "int"
        )
        a_iso = (
            (a_team.get("cc") or {}).get("a2")
            or (a_team.get("countrycode") or {}).get("a2")
            or (((dossier.get("away_profile") or {}).get("countrycode") or {}).get("a2"))
            or rc_iso
            or "int"
        )
        tour_obj = (dossier.get("match_info") or {}).get("tournament") or {}
        tour_iso = (tour_obj.get("tennisinfo") or {}).get("a2") or rc_iso or "int"
        tour_name = ((dossier.get("match_info") or {}).get("season") or {}).get("name") or tour_obj.get("name")

        h_img = (
            get_team_logo_url(h_uid, size="big")
            if (h_team.get("haslogo") and h_uid)
            else resolve_player_headshot_url(h_team.get("name"))
        )
        a_img = (
            get_team_logo_url(a_uid, size="big")
            if (a_team.get("haslogo") and a_uid)
            else resolve_player_headshot_url(a_team.get("name"))
        )
        return {
            "ok": True,
            **dossier,
            "home_is_club": bool(h_team.get("haslogo")),
            "away_is_club": bool(a_team.get("haslogo")),
            "home_flag_url": get_country_flag_url(h_iso, fmt="svg", ratio="4x3"),
            "away_flag_url": get_country_flag_url(a_iso, fmt="svg", ratio="4x3"),
            "home_headshot_url": h_img,
            "away_headshot_url": a_img,
            "tournament_flag_url": get_country_flag_url(tour_iso, fmt="svg", ratio="4x3"),
            "tournament_crest_url": resolve_competition_crest_url(tour_name),
            "local_detail": local_detail,
            "deep_stats": local_detail.get("deep_stats") if isinstance(local_detail, dict) else None,
        }

    # Fallback when match is in local DB (`local_detail`) without a live Sportradar match_id
    if local_detail and (local_detail.get("home") or home):
        h_name = str(local_detail.get("home") or home)
        a_name = str(local_detail.get("away") or away)
        sp_cat = _league_to_sport_cat(str(local_detail.get("league") or league))
        is_ten = sp_cat == "tennis"
        return {
            "ok": True,
            "match_id": resolved_mid or 0,
            "sport_id": 5 if is_ten else 1,
            "sport_name": "Tennis" if is_ten else sp_cat.capitalize(),
            "home_is_club": not is_ten,
            "away_is_club": not is_ten,
            "home_headshot_url": local_detail.get("home_headshot_url") or resolve_player_headshot_url(h_name),
            "away_headshot_url": local_detail.get("away_headshot_url") or resolve_player_headshot_url(a_name),
            "home_flag_url": "",
            "away_flag_url": "",
            "tournament_flag_url": "",
            "tournament_crest_url": resolve_competition_crest_url(str(local_detail.get("league") or league or "League")),
            "match_info": {
                "season": {"name": resolve_competition_label(str(local_detail.get("league") or league), h_name, a_name)},
                "match": {
                    "_id": resolved_mid or 0,
                    "status": {"name": str((local_detail.get("pick_detail") or {}).get("status") or "Scheduled")},
                    "teams": {
                        "home": {"name": h_name, "abbr": h_name[:3].upper()},
                        "away": {"name": a_name, "abbr": a_name[:3].upper()},
                    },
                },
            },
            "home_last_matches": [
                {
                    "time": {"date": m.get("date")},
                    "teams": {"home": {"name": m.get("home")}, "away": {"name": m.get("away")}},
                    "result": {
                        "home": int(str(m.get("score") or "0-0").split("-")[0]) if "-" in str(m.get("score") or "") and str(m.get("score") or "").split("-")[0].strip().isdigit() else 0,
                        "away": int(str(m.get("score") or "0-0").split("-")[1].split()[0]) if "-" in str(m.get("score") or "") and str(m.get("score") or "").split("-")[1].split()[0].strip().isdigit() else 0,
                        "winner": ("home" if m.get("result") == "W" else ("away" if m.get("result") == "L" else None))
                        if str(m.get("home") or "").lower() == h_name.lower()
                        else ("away" if m.get("result") == "W" else ("home" if m.get("result") == "L" else None)),
                    },
                }
                for m in (local_detail.get("form_home") or [])
            ],
            "away_last_matches": [
                {
                    "time": {"date": m.get("date")},
                    "teams": {"home": {"name": m.get("home")}, "away": {"name": m.get("away")}},
                    "result": {
                        "home": int(str(m.get("score") or "0-0").split("-")[0]) if "-" in str(m.get("score") or "") and str(m.get("score") or "").split("-")[0].strip().isdigit() else 0,
                        "away": int(str(m.get("score") or "0-0").split("-")[1].split()[0]) if "-" in str(m.get("score") or "") and str(m.get("score") or "").split("-")[1].split()[0].strip().isdigit() else 0,
                        "winner": ("home" if m.get("result") == "W" else ("away" if m.get("result") == "L" else None))
                        if str(m.get("home") or "").lower() == a_name.lower()
                        else ("away" if m.get("result") == "W" else ("home" if m.get("result") == "L" else None)),
                    },
                }
                for m in (local_detail.get("form_away") or [])
            ],
            "h2h_edge": local_detail.get("h2h_edge"),
            "win_prob_bar": local_detail.get("win_prob_bar"),
            "local_detail": local_detail,
            "deep_stats": local_detail.get("deep_stats"),
        }

    return {"ok": False, "error": f"Match dossier not found for matchId={match_id} ({home} vs {away})."}


def _analyze_single_entity(db_path: Path, rec_path: Path, query: str) -> dict[str, Any]:
    """On-demand quantitative scouting dossier for an individual Team or Player (`GET /api/analyze-entity?q=TeamOrPlayer`).
    Computes live Elo rating, overall & Last-10 / Last-5 form, current streak, Home/Away splits, scoring & dominance profile,
    recent match history, active upcoming BetScout picks, and settled Paper-Bet Ledger performance."""
    import math
    from collections import defaultdict, deque
    from .elo import Elo
    from .espn import resolve_competition_label

    raw_q = (query or "").strip()
    if not raw_q:
        return {"ok": False, "mode": "entity", "error": "Enter a team or player name (e.g. 'Sporting CP', 'Daniil Medvedev', 'Bayern Munich')."}

    cache_key = f"entity:{db_path}:{raw_q.lower()}"
    now_ts = time.time()
    cached_hit = _ANALYZE_LIVE_CACHE.get(cache_key)
    if cached_hit and (now_ts - cached_hit[0] < 180.0):
        return cached_hit[1]

    entity_name = raw_q
    detected_league = "soccer"
    detected_sport = "soccer"
    logo_url: str | None = None

    if db_path.exists():
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        tl = raw_q.lower()
        # 1. Exact or word-boundary match in matches
        rows_wb = conn.execute(
            """
            SELECT name, league, COUNT(*) AS cnt, MAX(kickoff) AS ko FROM (
                SELECT home AS name, league, kickoff FROM matches
                WHERE lower(home) = ? OR lower(home) LIKE ? OR lower(home) LIKE ? OR lower(home) LIKE ?
                UNION ALL
                SELECT away AS name, league, kickoff FROM matches
                WHERE lower(away) = ? OR lower(away) LIKE ? OR lower(away) LIKE ? OR lower(away) LIKE ?
            ) GROUP BY name, league ORDER BY (lower(name) = ?) DESC, ko DESC, cnt DESC LIMIT 5
            """,
            (tl, f"% {tl}", f"{tl} %", f"% {tl} %", tl, f"% {tl}", f"{tl} %", f"% {tl} %", tl),
        ).fetchall()
        if not rows_wb:
            rows_wb = conn.execute(
                """
                SELECT name, league, COUNT(*) AS cnt, MAX(kickoff) AS ko FROM (
                    SELECT home AS name, league, kickoff FROM matches WHERE lower(home) LIKE ?
                    UNION ALL
                    SELECT away AS name, league, kickoff FROM matches WHERE lower(away) LIKE ?
                ) GROUP BY name, league ORDER BY ko DESC, cnt DESC LIMIT 5
                """,
                (f"%{tl}%", f"%{tl}%"),
            ).fetchall()
        if rows_wb:
            entity_name = str(rows_wb[0]["name"])
            detected_league = str(rows_wb[0]["league"] or "eng.1").lower()
            detected_sport = "tennis" if detected_league in ("atp", "wta") else _league_to_sport_cat(detected_league)
        else:
            # Check paper_bets if only in upcoming/recent paper_bets
            pb_row = conn.execute(
                """
                SELECT home, away, league, home_logo, away_logo FROM paper_bets
                WHERE lower(home) LIKE ? OR lower(away) LIKE ?
                ORDER BY kickoff DESC LIMIT 1
                """,
                (f"%{tl}%", f"%{tl}%"),
            ).fetchone()
            if pb_row:
                if tl in str(pb_row["home"] or "").lower():
                    entity_name = str(pb_row["home"])
                    logo_url = pb_row["home_logo"]
                else:
                    entity_name = str(pb_row["away"])
                    logo_url = pb_row["away_logo"]
                detected_league = str(pb_row["league"] or "eng.1").lower()
                detected_sport = "tennis" if detected_league in ("atp", "wta") else _league_to_sport_cat(detected_league)

        # Look up logo from paper_bets if not yet set
        if not logo_url:
            lg_row = conn.execute(
                """
                SELECT home, away, home_logo, away_logo FROM paper_bets
                WHERE (home = ? AND home_logo IS NOT NULL) OR (away = ? AND away_logo IS NOT NULL)
                ORDER BY kickoff DESC LIMIT 1
                """,
                (entity_name, entity_name),
            ).fetchone()
            if lg_row:
                logo_url = lg_row["home_logo"] if lg_row["home"] == entity_name else lg_row["away_logo"]
        conn.close()

    # Compute live Elo, splits, and recent matches from betscout.db
    elo_rating = 1500.0
    game_elo_rating: float | None = None
    game_win_share_pct: float | None = None
    decider_win_pct: float | None = None
    avg_sot_diff: float | None = None
    total_matches = 0
    wins_all = 0
    draws_all = 0
    losses_all = 0
    home_w = home_d = home_l = 0
    away_w = away_d = away_l = 0
    scored_list: list[float] = []
    conceded_list: list[float] = []
    recent_matches: list[dict[str, Any]] = []
    rest_hours_since_last: float | None = None

    if db_path.exists():
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        fav_n = 0
        fav_wins = 0
        fav_exp_wins = 0.0
        fav_pnl_u = 0.0
        has_details = bool(conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='match_details'").fetchone())
        if detected_sport == "tennis":
            ea = Elo(k=28.0, home_adv=0.0)
            eg = Elo(k=28.0, home_adv=0.0)
            gh: deque = deque(maxlen=10)
            dh: deque = deque(maxlen=10)
            q_elo = (
                "SELECT m.kickoff, m.home, m.away, m.outcome, d.home_games, d.away_games FROM matches m LEFT JOIN match_details d ON m.league = d.league AND m.event_id = d.event_id WHERE m.league = ? AND m.outcome IS NOT NULL ORDER BY m.kickoff"
                if has_details
                else "SELECT kickoff, home, away, outcome, NULL as home_games, NULL as away_games FROM matches WHERE league = ? AND outcome IS NOT NULL ORDER BY kickoff"
            )
            for r in conn.execute(q_elo, (detected_league,)):
                wh = 1.0 if r["outcome"] == "H" else 0.0
                if str(r["kickoff"] or "") >= "2025-07-01" and entity_name in (r["home"], r["away"]):
                    p_eh = ea.p_home_win_or_draw_free(r["home"], r["away"])
                    p_my = p_eh if r["home"] == entity_name else (1.0 - p_eh)
                    if p_my >= 0.60:
                        fav_n += 1
                        fav_exp_wins += p_my
                        won_t = (r["home"] == entity_name and wh == 1.0) or (r["away"] == entity_name and wh == 0.0)
                        if won_t:
                            fav_wins += 1
                            fav_pnl_u += (0.955 / p_my) - 1.0
                        else:
                            fav_pnl_u -= 1.0
                ea.update(r["home"], r["away"], wh)
                hg, ag = r["home_games"], r["away_games"]
                if hg is not None and ag is not None and (hg + ag) > 0:
                    gs = float(hg) / float(hg + ag)
                    eg.update(r["home"], r["away"], 1.0 / (1.0 + math.exp(-6.0 * (gs - 0.5))))
                    if r["home"] == entity_name:
                        gh.append(gs)
                        if (hg + ag) >= 26:
                            dh.append(wh)
                    elif r["away"] == entity_name:
                        gh.append(1.0 - gs)
                        if (hg + ag) >= 26:
                            dh.append(1.0 - wh)
                else:
                    eg.update(r["home"], r["away"], wh)
            elo_rating = round(float(ea.ratings[entity_name]), 1)
            game_elo_rating = round(float(eg.ratings[entity_name]), 1)
            if gh:
                game_win_share_pct = round((sum(gh) / len(gh)) * 100.0, 1)
            if dh:
                decider_win_pct = round((sum(dh) / len(dh)) * 100.0, 1)
        else:
            es = Elo(k=20.0, home_adv=(0.0 if detected_sport in ("handball", "darts", "table_tennis", "curling") else 45.0))
            sot_q: deque = deque(maxlen=6)
            q_elo = (
                "SELECT m.home, m.away, m.outcome, d.home_sot, d.away_sot FROM matches m LEFT JOIN match_details d ON m.league = d.league AND m.event_id = d.event_id WHERE m.league = ? AND m.outcome IS NOT NULL ORDER BY m.kickoff"
                if has_details
                else "SELECT home, away, outcome, NULL as home_sot, NULL as away_sot FROM matches WHERE league = ? AND outcome IS NOT NULL ORDER BY kickoff"
            )
            for r in conn.execute(q_elo, (detected_league,)):
                sc = {"H": 1.0, "D": 0.5, "A": 0.0}.get(r["outcome"], 0.5)
                es.update(r["home"], r["away"], sc)
                if r["home_sot"] is not None and r["away_sot"] is not None:
                    sd = float(r["home_sot"]) - float(r["away_sot"])
                    if r["home"] == entity_name:
                        sot_q.append(sd)
                    elif r["away"] == entity_name:
                        sot_q.append(-sd)
            elo_rating = round(float(es.ratings[entity_name]), 1)
            if sot_q:
                avg_sot_diff = round(float(sum(sot_q) / len(sot_q)), 2)

        # Fetch all completed matches for entity_name (including opening/closing odds from match_details when table exists)
        has_details_tbl = bool(conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='match_details'").fetchone())
        q_ent = (
            """
            SELECT m.*, d.open_home, d.open_draw, d.open_away, d.close_home, d.close_draw, d.close_away
            FROM matches m
            LEFT JOIN match_details d ON m.league = d.league AND m.event_id = d.event_id
            WHERE (m.home = ? OR m.away = ?) AND m.outcome IS NOT NULL
            ORDER BY m.kickoff DESC
            """
            if has_details_tbl
            else """
            SELECT m.*, NULL as open_home, NULL as open_draw, NULL as open_away,
                   NULL as close_home, NULL as close_draw, NULL as close_away
            FROM matches m
            WHERE (m.home = ? OR m.away = ?) AND m.outcome IS NOT NULL
            ORDER BY m.kickoff DESC
            """
        )
        ent_rows = conn.execute(q_ent, (entity_name, entity_name)).fetchall()
        total_matches = len(ent_rows)
        if ent_rows:
            try:
                last_ko = datetime.fromisoformat(str(ent_rows[0]["kickoff"]).replace("Z", "+00:00"))
                diff_h = (datetime.now(timezone.utc) - last_ko).total_seconds() / 3600.0
                if diff_h >= 0:
                    rest_hours_since_last = round(diff_h, 1)
            except Exception:
                pass
        for idx_m, m in enumerate(ent_rows):
            is_h = m["home"] == entity_name
            opp = m["away"] if is_h else m["home"]
            hs = float(m["home_score"]) if m["home_score"] is not None else 0.0
            as_ = float(m["away_score"]) if m["away_score"] is not None else 0.0
            my_sc = hs if is_h else as_
            op_sc = as_ if is_h else hs
            if idx_m < 10:
                scored_list.append(my_sc)
                conceded_list.append(op_sc)
            out_m = m["outcome"]
            if (is_h and out_m == "H") or (not is_h and out_m == "A"):
                res_c = "W"
                wins_all += 1
                if is_h:
                    home_w += 1
                else:
                    away_w += 1
            elif out_m == "D":
                res_c = "D"
                draws_all += 1
                if is_h:
                    home_d += 1
                else:
                    away_d += 1
            else:
                res_c = "L"
                losses_all += 1
                if is_h:
                    home_l += 1
                else:
                    away_l += 1
            m_keys = m.keys()
            o_for_open = (
                (m["open_home"] if ("open_home" in m_keys and m["open_home"]) else (m["odds_home"] if "odds_home" in m_keys else None))
                if is_h
                else (m["open_away"] if ("open_away" in m_keys and m["open_away"]) else (m["odds_away"] if "odds_away" in m_keys else None))
            )
            o_ag_open = (
                (m["open_away"] if ("open_away" in m_keys and m["open_away"]) else (m["odds_away"] if "odds_away" in m_keys else None))
                if is_h
                else (m["open_home"] if ("open_home" in m_keys and m["open_home"]) else (m["odds_home"] if "odds_home" in m_keys else None))
            )
            o_dr_open = m["open_draw"] if ("open_draw" in m_keys and m["open_draw"]) else (m["odds_draw"] if "odds_draw" in m_keys else None)
            if o_for_open and o_ag_open and float(o_for_open) > 1.01 and float(o_ag_open) > 1.01:
                inv_f = 1.0 / float(o_for_open)
                inv_a = 1.0 / float(o_ag_open)
                inv_d = (1.0 / float(o_dr_open)) if (o_dr_open and float(o_dr_open) > 1.01) else 0.0
                p_open_f = inv_f / (inv_f + inv_a + inv_d)
                if p_open_f >= 0.55 and float(o_for_open) <= 1.85:
                    fav_n += 1
                    fav_exp_wins += p_open_f
                    if res_c == "W":
                        fav_wins += 1
                        fav_pnl_u += float(o_for_open) - 1.0
                    else:
                        fav_pnl_u -= 1.0
            if idx_m < 10:
                o_for = (m["odds_home"] if "odds_home" in m_keys else None) if is_h else (m["odds_away"] if "odds_away" in m_keys else None)
                o_ag = (m["odds_away"] if "odds_away" in m_keys else None) if is_h else (m["odds_home"] if "odds_home" in m_keys else None)
                recent_matches.append({
                    "date": str(m["kickoff"] or "")[:10],
                    "league": str(m["league"] or ""),
                    "league_label": resolve_competition_label(str(m["league"] or ""), m["home"], m["away"]),
                    "opponent": opp,
                    "is_home": is_h,
                    "venue_tag": "vs" if is_h else "@",
                    "score": f"{int(hs)}-{int(as_)}" if m["home_score"] is not None and m["away_score"] is not None else res_c,
                    "result": res_c,
                    "odds_for": round(float(o_for), 2) if o_for else None,
                    "odds_against": round(float(o_ag), 2) if o_ag else None,
                })
        conn.close()

    # Fallback to Sportradar `stats_team_lastx` if fewer than 3 matches in SQLite
    if len(recent_matches) < 3:
        try:
            from .sportradar_statshub import fetch_statshub_gismo, get_daily_tipico_match_index

            flat_idx = get_daily_tipico_match_index(sport=detected_sport)
            ent_uid = None
            for entry in flat_idx:
                if entity_name.lower() in entry["home"].lower():
                    ent_uid = ((entry["match_obj"].get("teams") or {}).get("home") or {}).get("uid")
                    break
                if entity_name.lower() in entry["away"].lower():
                    ent_uid = ((entry["match_obj"].get("teams") or {}).get("away") or {}).get("uid")
                    break
            if ent_uid:
                lx = fetch_statshub_gismo("stats_team_lastx", f"{ent_uid}/10", ttl_sec=1800.0) or {}
                for mx in (lx.get("matches") or [])[:10]:
                    res_x = mx.get("result") or {}
                    if res_x.get("home") is None or res_x.get("away") is None:
                        continue
                    tms_x = mx.get("teams") or {}
                    h_x = (tms_x.get("home") or {}).get("name") or ""
                    a_x = (tms_x.get("away") or {}).get("name") or ""
                    is_hx = ((tms_x.get("home") or {}).get("uid") == ent_uid)
                    hs_x, as_x = int(res_x["home"]), int(res_x["away"])
                    my_s = hs_x if is_hx else as_x
                    op_s = as_x if is_hx else hs_x
                    rc_x = "W" if my_s > op_s else ("D" if my_s == op_s else "L")
                    scored_list.append(float(my_s))
                    conceded_list.append(float(op_s))
                    recent_matches.append({
                        "date": str((mx.get("time") or {}).get("date") or ""),
                        "league": detected_league,
                        "league_label": resolve_competition_label(detected_league, h_x, a_x),
                        "opponent": a_x if is_hx else h_x,
                        "is_home": is_hx,
                        "venue_tag": "vs" if is_hx else "@",
                        "score": f"{hs_x}-{as_x}",
                        "result": rc_x,
                        "odds_for": None,
                        "odds_against": None,
                    })
                total_matches = max(total_matches, len(recent_matches))
                wins_all = sum(1 for x in recent_matches if x["result"] == "W")
                draws_all = sum(1 for x in recent_matches if x["result"] == "D")
                losses_all = sum(1 for x in recent_matches if x["result"] == "L")
        except Exception:
            pass

    last10 = recent_matches[:10]
    last5 = recent_matches[:5]
    l10_w = sum(1 for x in last10 if x["result"] == "W")
    l10_d = sum(1 for x in last10 if x["result"] == "D")
    l10_l = sum(1 for x in last10 if x["result"] == "L")
    l5_w = sum(1 for x in last5 if x["result"] == "W")
    win_rate_all_pct = round((wins_all / max(1, total_matches)) * 100.0, 1) if total_matches else 50.0
    win_rate_last10_pct = round((l10_w / max(1, len(last10))) * 100.0, 1) if last10 else win_rate_all_pct
    win_rate_last5_pct = round((l5_w / max(1, len(last5))) * 100.0, 1) if last5 else win_rate_last10_pct

    # Compute current streak
    streak_type = last10[0]["result"] if last10 else "W"
    streak_len = 0
    for x in last10:
        if x["result"] == streak_type:
            streak_len += 1
        else:
            break
    current_streak = f"{streak_len}{streak_type}" if streak_len > 0 else "—"

    avg_scored = round(sum(scored_list) / len(scored_list), 2) if scored_list else 0.0
    avg_conceded = round(sum(conceded_list) / len(conceded_list), 2) if conceded_list else 0.0
    avg_margin = round(avg_scored - avg_conceded, 2)

    home_tot = home_w + home_d + home_l
    away_tot = away_w + away_d + away_l
    is_3way = detected_sport in ("soccer", "handball")
    home_record_str = (
        f"{home_w}W-{home_d}D-{home_l}L ({round(home_w/max(1,home_tot)*100)}%)"
        if is_3way
        else f"{home_w}W-{home_l}L ({round(home_w/max(1,home_tot)*100)}%)"
    ) if home_tot else "—"
    away_record_str = (
        f"{away_w}W-{away_d}D-{away_l}L ({round(away_w/max(1,away_tot)*100)}%)"
        if is_3way
        else f"{away_w}W-{away_l}L ({round(away_w/max(1,away_tot)*100)}%)"
    ) if away_tot else "—"

    # Check active upcoming picks in recommendations.json and paper_bets
    upcoming_picks: list[dict[str, Any]] = []
    if rec_path.exists():
        try:
            rec_d = json.loads(rec_path.read_text(encoding="utf-8"))
            all_b = build_best_bets_summary(rec_d, min_odds=1.05, sport_filter="all")
            for b in all_b:
                if entity_name.lower() in str(b.get("match") or "").lower():
                    upcoming_picks.append({
                        "match": b.get("match"),
                        "competition": b.get("competition") or b.get("sport_league"),
                        "date_local": b.get("date_local") or b.get("date"),
                        "pick_name": b.get("pick_name") or b.get("pick"),
                        "odds": b.get("odds"),
                        "odds_display": b.get("odds_display"),
                        "win_prob_pct": round(float(b.get("win_prob") or 0.70) * 100.0, 1),
                        "min_fair_odds": b.get("min_fair_odds"),
                        "tier": b.get("tier"),
                        "exact_score_pick": b.get("exact_score_pick"),
                    })
        except Exception:
            pass

    # Check BetScout Paper-Bet Ledger history involving this entity
    ledger_wins = 0
    ledger_losses = 0
    ledger_profit_u = 0.0
    ledger_rows: list[dict[str, Any]] = []
    if db_path.exists():
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        from .paper_bet import format_paper_bet_pick_label

        for pb in conn.execute(
            """
            SELECT league, event_id, kickoff, home, away, side, logged_best_odds, status, settled_outcome, pnl_best, settled_score
            FROM paper_bets
            WHERE (home = ? OR away = ?) AND status = 'SETTLED'
            ORDER BY kickoff DESC LIMIT 8
            """,
            (entity_name, entity_name),
        ).fetchall():
            pnl_v = float(pb["pnl_best"] or 0.0)
            if pnl_v > 0:
                ledger_wins += 1
            elif pnl_v < 0:
                ledger_losses += 1
            ledger_profit_u += pnl_v
            ledger_rows.append({
                "date": str(pb["kickoff"] or "")[:10],
                "match": f"{pb['home']} vs {pb['away']}",
                "pick_label": format_paper_bet_pick_label(pb["home"], pb["away"], pb["side"]),
                "odds": round(float(pb["logged_best_odds"] or 1.0), 2),
                "score": pb["settled_score"] or pb["settled_outcome"] or "—",
                "pnl_u": round(pnl_v, 2),
                "won": pnl_v > 0,
            })
        conn.close()

    # Build quantitative strengths, risks & scouting verdict
    strengths: list[str] = []
    risks: list[str] = []
    if win_rate_last10_pct >= 70.0:
        strengths.append(f"Elite Last-10 momentum: {l10_w}W-{l10_d}D-{l10_l}L ({win_rate_last10_pct:.0f}% win rate, current streak {current_streak}).")
    elif win_rate_last10_pct >= 55.0:
        strengths.append(f"Positive Last-10 form: {l10_w}W-{l10_d}D-{l10_l}L ({win_rate_last10_pct:.0f}% win rate).")
    else:
        risks.append(f"Sub-par recent form: only {win_rate_last10_pct:.0f}% win rate over last {len(last10)} matches ({current_streak} streak).")

    if avg_margin > 0.35:
        strengths.append(f"Strong scoring differential: averaging {avg_scored:.2f} scored vs {avg_conceded:.2f} conceded ({avg_margin:+.2f}/match).")
    elif avg_margin < -0.15:
        risks.append(f"Negative scoring margin: averaging {avg_scored:.2f} scored vs {avg_conceded:.2f} conceded ({avg_margin:+.2f}/match).")

    if avg_sot_diff is not None:
        if avg_sot_diff >= 1.5:
            strengths.append(f"Dominant Shot-on-Target creation: +{avg_sot_diff:.1f} SoT/match differential over last 6 games.")
        elif avg_sot_diff < 0.0:
            risks.append(f"Negative Shot-on-Target differential ({avg_sot_diff:+.1f} SoT/match) — vulnerable to regression.")

    if game_win_share_pct is not None:
        if game_win_share_pct >= 53.5:
            strengths.append(f"High surface game dominance: winning {game_win_share_pct:.1f}% of all games played (Game-Elo {game_elo_rating}).")
        elif game_win_share_pct < 49.5:
            risks.append(f"Negative rolling game-win share ({game_win_share_pct:.1f}%) — prone to extended tiebreak sets.")

    if ledger_wins + ledger_losses > 0:
        strengths.append(f"Verified BetScout Ledger track record: {ledger_wins}W–{ledger_losses}L ({ledger_profit_u:+.2f}u net profit).")

    if rest_hours_since_last is not None and rest_hours_since_last <= 28.0:
        risks.append(f"Short turnaround window: last completed match was {rest_hours_since_last:.1f}h ago.")

    favorite_reliability: dict[str, Any] | None = None
    if fav_n >= 4:
        fav_wr_pct = round((fav_wins / fav_n) * 100.0, 1)
        fav_exp_pct = round((fav_exp_wins / fav_n) * 100.0, 1)
        fav_gap_pp = round(fav_wr_pct - fav_exp_pct, 1)
        fav_roi_pct = round((fav_pnl_u / fav_n) * 100.0, 1)
        favorite_reliability = {
            "matches_as_fav": fav_n,
            "wins": fav_wins,
            "losses": fav_n - fav_wins,
            "actual_win_pct": fav_wr_pct,
            "implied_open_pct": fav_exp_pct,
            "gap_pp": fav_gap_pp,
            "roi_pct": fav_roi_pct,
            "is_overestimated": bool(fav_gap_pp <= -10.0 and fav_roi_pct <= -15.0),
        }
        if fav_gap_pp <= -10.0:
            risks.append(
                f"Overestimated Favorite Trap: {fav_wins}W-{fav_n - fav_wins}L ({fav_wr_pct:.1f}% actual vs {fav_exp_pct:.1f}% opening implied, {fav_gap_pp:+.1f}pp, ROI {fav_roi_pct:+.1f}%)."
            )
        elif fav_gap_pp >= 6.0 and fav_roi_pct > 0.0:
            strengths.append(
                f"Reliable Market Favorite: {fav_wins}W-{fav_n - fav_wins}L ({fav_wr_pct:.1f}% actual vs {fav_exp_pct:.1f}% opening implied, {fav_gap_pp:+.1f}pp, ROI {fav_roi_pct:+.1f}%)."
            )

    if win_rate_last10_pct >= 70.0 and avg_margin >= 0.30 and not (streak_type == "L" and streak_len >= 2):
        verdict = f"✅ TIER-1 BANKER PROFILE — {entity_name} ({win_rate_last10_pct:.0f}% L10 Win Rate · Streak {current_streak} · Elo {elo_rating:.0f})"
        verdict_level = "strong_bet"
        best_markets = (
            f"{entity_name} Moneyline & 2:0 Straight Sets / +1.5 Sets Handicap"
            if detected_sport == "tennis"
            else f"{entity_name} Moneyline / Double Chance (1X/X2) & Over Team Totals"
        )
    elif win_rate_last10_pct >= 55.0 and avg_margin >= 0.0:
        verdict = f"⚖️ SOLID CONTENDER PROFILE — {entity_name} ({win_rate_last10_pct:.0f}% L10 Win Rate · Elo {elo_rating:.0f})"
        verdict_level = "lean_bet"
        best_markets = (
            f"Prefer {entity_name} +1.5 Sets Handicap or selective matchup spots"
            if detected_sport == "tennis"
            else f"Prefer {entity_name} Draw No Bet (DNB) / Double Chance (1X/X2)"
        )
    else:
        verdict = f"⚠️ CAUTION / FADE CHALK — {entity_name} ({win_rate_last10_pct:.0f}% L10 Win Rate · Streak {current_streak})"
        verdict_level = "no_bet"
        best_markets = f"Avoid backing {entity_name} at short chalk odds; look for opponent Handicap or Totals"

    funstats_team_intel: dict[str, Any] | None = None
    if detected_sport == "soccer":
        try:
            from .funstats import lookup_funstats_team_intel

            funstats_team_intel = lookup_funstats_team_intel(entity_name, league_hint=detected_league)
            if isinstance(funstats_team_intel, dict):
                if not logo_url and funstats_team_intel.get("team_logo"):
                    logo_url = str(funstats_team_intel["team_logo"])
                xg_prof = funstats_team_intel.get("xg_profile")
                if isinstance(xg_prof, dict):
                    gmx = float(xg_prof.get("goals_minus_xg") or 0.0)
                    if gmx <= -3.0:
                        strengths.append(
                            f"xG Underperformance: {xg_prof.get('goals_for')}G scored off {xg_prof.get('xg_for')} xG ({gmx:+.2f}G — positive regression candidate)."
                        )
                    elif gmx >= 4.0:
                        risks.append(
                            f"xG Overperformance: {xg_prof.get('goals_for')}G scored off {xg_prof.get('xg_for')} xG ({gmx:+.2f}G — negative regression watch)."
                        )
        except Exception:
            funstats_team_intel = None

    _ANALYZE_LIVE_CACHE[cache_key] = (now_ts, out_ent := {
        "ok": True,
        "mode": "entity",
        "entity_name": entity_name,
        "sport": detected_sport,
        "league": detected_league,
        "league_label": resolve_competition_label(detected_league, entity_name, ""),
        "logo_url": logo_url,
        "elo_rating": elo_rating,
        "game_elo_rating": game_elo_rating,
        "game_win_share_pct": game_win_share_pct,
        "decider_win_pct": decider_win_pct,
        "avg_sot_diff": avg_sot_diff,
        "total_matches": total_matches,
        "wins_all": wins_all,
        "draws_all": draws_all,
        "losses_all": losses_all,
        "win_rate_all_pct": win_rate_all_pct,
        "last10_record": f"{l10_w}W-{l10_d}D-{l10_l}L" if is_3way else f"{l10_w}W-{l10_l}L",
        "win_rate_last10_pct": win_rate_last10_pct,
        "win_rate_last5_pct": win_rate_last5_pct,
        "last5_strip": [x["result"] for x in last5],
        "current_streak": current_streak,
        "home_record": home_record_str,
        "away_record": away_record_str,
        "avg_scored": avg_scored,
        "avg_conceded": avg_conceded,
        "avg_margin": avg_margin,
        "rest_hours_since_last": rest_hours_since_last,
        "recent_matches": recent_matches[:8],
        "upcoming_picks": upcoming_picks,
        "ledger_record": {
            "settled": ledger_wins + ledger_losses,
            "wins": ledger_wins,
            "losses": ledger_losses,
            "profit_u": round(ledger_profit_u, 2),
            "rows": ledger_rows,
        },
        "favorite_reliability": favorite_reliability,
        "strengths": strengths,
        "risks": risks,
        "best_markets": best_markets,
        "verdict": verdict,
        "verdict_level": verdict_level,
        "deep_team_stats": funstats_team_intel,
    })
    return out_ent


def _analyze_live_matchup(db_path: Path, rec_path: Path, query: str) -> dict[str, Any]:
    """On-demand live matchup analyzer (`GET /api/analyze-live?q=Player1 vs Player2`).
    Works for ANY Tennis or Football matchup (even sub-70% non-bankers), combining live 8-Feature Tennis Elo /
    7-Factor Football state from `betscout.db` with live SofaScore bookmaker odds, all-level (ATP/WTA/Challenger)
    Last-5 form, rest/turnaround hours, and 3 explicit market verdicts (Moneyline/1X2, Handicap/Shield, Totals)."""
    import math
    from collections import defaultdict, deque
    from .elo import Elo
    from .exact_score import predict_soccer_exact_scores, predict_tennis_set_scores
    from .paper_bet import _fetch_sofascore_tennis_odds

    raw_q = (query or "").strip()
    cache_key = f"{db_path}:{raw_q.lower()}"
    now_ts = time.time()
    cached_hit = _ANALYZE_LIVE_CACHE.get(cache_key)
    if cached_hit and (now_ts - cached_hit[0] < 180.0):
        return cached_hit[1]
    if " vs " in raw_q.lower():
        idx_v = raw_q.lower().index(" vs ")
        p1_q, p2_q = raw_q[:idx_v].strip(), raw_q[idx_v + 4:].strip()
    elif " - " in raw_q and len(raw_q.split(" - ")) == 2:
        p1_q, p2_q = [x.strip() for x in raw_q.split(" - ", 1)]
    else:
        return _analyze_single_entity(db_path, rec_path, raw_q)

    if not p1_q or not p2_q:
        return {"ok": False, "error": "Enter two players or teams separated by 'vs' (e.g. 'Medvedev vs Bublik')"}

    h_name, a_name = p1_q, p2_q
    detected_sport = "tennis"
    detected_league = "atp"
    if db_path.exists():
        conn = sqlite3.connect(db_path)

        def _find_team_candidates(tok: str) -> list[tuple[str, str]]:
            tl = tok.strip().lower()
            # 1. Exact or word-boundary match first (e.g. "Paul" -> "Tommy Paul" before "Paula Badosa")
            rows_wb = conn.execute(
                """
                SELECT name, league, MAX(kickoff) AS ko FROM (
                    SELECT home AS name, league, kickoff FROM matches
                    WHERE lower(home) = ? OR lower(home) LIKE ? OR lower(home) LIKE ? OR lower(home) LIKE ?
                    UNION ALL
                    SELECT away AS name, league, kickoff FROM matches
                    WHERE lower(away) = ? OR lower(away) LIKE ? OR lower(away) LIKE ? OR lower(away) LIKE ?
                ) GROUP BY name, league ORDER BY ko DESC LIMIT 5
                """,
                (tl, f"% {tl}", f"{tl} %", f"% {tl} %", tl, f"% {tl}", f"{tl} %", f"% {tl} %"),
            ).fetchall()
            if rows_wb:
                return [(str(r[0]), str(r[1] or "atp").lower()) for r in rows_wb if r[0]]
            # 2. Substring fallback
            rows_sub = conn.execute(
                """
                SELECT name, league, MAX(kickoff) AS ko FROM (
                    SELECT home AS name, league, kickoff FROM matches WHERE lower(home) LIKE ?
                    UNION ALL
                    SELECT away AS name, league, kickoff FROM matches WHERE lower(away) LIKE ?
                ) GROUP BY name, league ORDER BY ko DESC LIMIT 5
                """,
                (f"%{tl}%", f"%{tl}%"),
            ).fetchall()
            return [(str(r[0]), str(r[1] or "atp").lower()) for r in rows_sub if r[0]]

        cands_1 = _find_team_candidates(p1_q)
        cands_2 = _find_team_candidates(p2_q)
        if cands_1 and cands_2:
            # Prefer a pair sharing the same league
            matched_pair = None
            for n1, lg1 in cands_1:
                for n2, lg2 in cands_2:
                    if lg1 == lg2:
                        matched_pair = (n1, n2, lg1)
                        break
                if matched_pair:
                    break
            if matched_pair:
                h_name, a_name, detected_league = matched_pair
            else:
                h_name, detected_league = cands_1[0]
                a_name = cands_2[0][0]
            detected_sport = "tennis" if detected_league in ("atp", "wta") else _league_to_sport_cat(detected_league)
        elif cands_1:
            h_name, detected_league = cands_1[0]
            detected_sport = "tennis" if detected_league in ("atp", "wta") else _league_to_sport_cat(detected_league)
        elif cands_2:
            a_name, detected_league = cands_2[0]
            detected_sport = "tennis" if detected_league in ("atp", "wta") else _league_to_sport_cat(detected_league)
        conn.close()
    else:
        # When `betscout.db` is not present locally, check if `h_name` / `a_name` are football clubs on FunStats
        try:
            from .funstats import _search_funstats_team

            fs_t1 = _search_funstats_team(h_name)
            fs_t2 = _search_funstats_team(a_name)
            if fs_t1 or fs_t2:
                detected_sport = "soccer"
                detected_league = str((fs_t1 or fs_t2 or {}).get("league_id") or "soccer")
        except Exception:
            pass

    base_detail = _lookup_matchup_detail(db_path, rec_path, h_name, a_name, detected_league)
    pk_existing = base_detail.get("pick_detail") or {}

    # Compute live Elo & rolling stats from betscout.db for the detected sport
    elo_diff_1 = 0.0
    game_elo_diff_1 = 0.0
    surf_elo_diff_1 = 0.0
    game_share_diff_1 = 0.0
    sot_diff_1 = 0.0
    vol_diff_1 = 0.0
    co_diff_1 = 0.0
    tov_diff_1 = 0.0
    h_gf_avg: float | None = None
    a_gf_avg: float | None = None
    h_ga_avg: float | None = None
    a_ga_avg: float | None = None
    h_goal_diff: float | None = None
    a_goal_diff: float | None = None
    h_last_margin: float | None = None
    a_last_margin: float | None = None
    h_wr3: float | None = None
    a_wr3: float | None = None
    h_ga3: float | None = None
    a_ga3: float | None = None
    h_sv_pct: float | None = None
    a_sv_pct: float | None = None
    h_ss_rate: float | None = None
    a_ss_rate: float | None = None
    h_steal_rate: float | None = None
    a_steal_rate: float | None = None
    decider_diff_1 = 0.0
    latest_odds_h: float | None = None
    latest_odds_a: float | None = None
    latest_line_total: float | None = None
    latest_odds_over: float | None = None
    latest_odds_under: float | None = None
    detected_surface = "hard"
    comb_sot_for: float | None = None
    comb_sot_ag: float | None = None
    comb_sh_for: float | None = None
    comb_sh_ag: float | None = None

    if db_path.exists():
        try:
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            has_details = bool(conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='match_details'").fetchone())
            if detected_sport == "tennis":
                ea = Elo(k=28.0, home_adv=0.0)
                eg = Elo(k=28.0, home_adv=0.0)
                es_surf: dict[str, Elo] = defaultdict(lambda: Elo(k=28.0, home_adv=0.0))
                gh: dict[str, deque] = defaultdict(lambda: deque(maxlen=10))
                dh_t: dict[str, deque] = defaultdict(lambda: deque(maxlen=10))
                ss_q: dict[str, deque] = defaultdict(lambda: deque(maxlen=12))
                st_q: dict[str, deque] = defaultdict(lambda: deque(maxlen=12))
                last_dt_t: dict[str, datetime] = {}
                q_sql = (
                    "SELECT m.kickoff, m.home, m.away, m.home_score, m.away_score, m.outcome, m.odds_home, m.odds_away, m.line_total, d.surface, d.home_games, d.away_games FROM matches m LEFT JOIN match_details d ON m.league = d.league AND m.event_id = d.event_id WHERE m.league = ? AND m.outcome IS NOT NULL ORDER BY m.kickoff"
                    if has_details
                    else "SELECT kickoff, home, away, home_score, away_score, outcome, odds_home, odds_away, line_total, 'hard' as surface, NULL as home_games, NULL as away_games FROM matches WHERE league = ? AND outcome IS NOT NULL ORDER BY kickoff"
                )
                for r in conn.execute(q_sql, (detected_league,)):
                    wh = 1.0 if r["outcome"] == "H" else 0.0
                    surf_r = str(r["surface"] or "hard").lower()
                    if r["home"] in (h_name, a_name) or r["away"] in (h_name, a_name):
                        detected_surface = surf_r
                        try:
                            dt_r = datetime.fromisoformat(str(r["kickoff"]).replace("Z", "+00:00"))
                            if r["home"] in (h_name, a_name):
                                last_dt_t[r["home"]] = dt_r
                            if r["away"] in (h_name, a_name):
                                last_dt_t[r["away"]] = dt_r
                        except Exception:
                            pass
                    ea.update(r["home"], r["away"], wh)
                    es_surf[surf_r].update(r["home"], r["away"], wh)
                    hs_v, as_v = r["home_score"], r["away_score"]
                    if hs_v is not None and as_v is not None and max(int(hs_v), int(as_v)) == 2 and min(int(hs_v), int(as_v)) in (0, 1):
                        sh_i, sa_i = int(hs_v), int(as_v)
                        if sh_i == 2:
                            ss_q[r["home"]].append(1.0 if sa_i == 0 else 0.0)
                            st_q[r["away"]].append(1.0 if sa_i == 1 else 0.0)
                        else:
                            ss_q[r["away"]].append(1.0 if sh_i == 0 else 0.0)
                            st_q[r["home"]].append(1.0 if sh_i == 1 else 0.0)
                    hg, ag = r["home_games"], r["away_games"]
                    if hg is not None and ag is not None and (hg + ag) > 0:
                        gs = float(hg) / float(hg + ag)
                        eg.update(r["home"], r["away"], 1.0 / (1.0 + math.exp(-6.0 * (gs - 0.5))))
                        gh[r["home"]].append(gs)
                        gh[r["away"]].append(1.0 - gs)
                        if (hg + ag) >= 26:
                            dh_t[r["home"]].append(wh)
                            dh_t[r["away"]].append(1.0 - wh)
                    else:
                        eg.update(r["home"], r["away"], wh)
                elo_diff_1 = round(ea.ratings[h_name] - ea.ratings[a_name], 1)
                game_elo_diff_1 = round(eg.ratings[h_name] - eg.ratings[a_name], 1)
                surf_elo_diff_1 = round(es_surf[detected_surface].ratings[h_name] - es_surf[detected_surface].ratings[a_name], 1)
                g1 = float(sum(gh[h_name]) / len(gh[h_name])) if gh[h_name] else 0.50
                g2 = float(sum(gh[a_name]) / len(gh[a_name])) if gh[a_name] else 0.50
                game_share_diff_1 = round(g1 - g2, 3)
                d1_r = float(sum(dh_t[h_name]) / len(dh_t[h_name])) if len(dh_t[h_name]) >= 3 else 0.50
                d2_r = float(sum(dh_t[a_name]) / len(dh_t[a_name])) if len(dh_t[a_name]) >= 3 else 0.50
                decider_diff_1 = round(d1_r - d2_r, 3)
                h_ss_rate = round(float(sum(ss_q[h_name]) / len(ss_q[h_name])), 3) if len(ss_q[h_name]) >= 3 else None
                a_ss_rate = round(float(sum(ss_q[a_name]) / len(ss_q[a_name])), 3) if len(ss_q[a_name]) >= 3 else None
                h_steal_rate = round(float(sum(st_q[h_name]) / len(st_q[h_name])), 3) if len(st_q[h_name]) >= 3 else None
                a_steal_rate = round(float(sum(st_q[a_name]) / len(st_q[a_name])), 3) if len(st_q[a_name]) >= 3 else None
            else:
                sport_home_adv_map = {"nba": 45.0, "wnba": 40.0, "ncaam": 55.0, "ncaaw": 50.0, "nbl": 45.0, "fiba": 30.0, "nhl": 25.0, "nfl": 40.0, "mlb": 20.0}
                es = Elo(k=20.0, home_adv=sport_home_adv_map.get(detected_league, 55.0))
                box_q: dict[str, deque] = defaultdict(lambda: deque(maxlen=6))
                q_sql = (
                    "SELECT m.kickoff, m.home, m.away, m.home_score, m.away_score, m.outcome, m.odds_home, m.odds_away, m.line_total, m.odds_over, m.odds_under, d.home_sot, d.away_sot, d.home_shots, d.away_shots, d.home_corners, d.away_corners, d.home_fouls, d.away_fouls FROM matches m LEFT JOIN match_details d ON m.league = d.league AND m.event_id = d.event_id WHERE m.league = ? AND m.outcome IS NOT NULL ORDER BY m.kickoff"
                    if has_details
                    else "SELECT kickoff, home, away, home_score, away_score, outcome, odds_home, odds_away, line_total, odds_over, odds_under, NULL as home_sot, NULL as away_sot, NULL as home_shots, NULL as away_shots, NULL as home_corners, NULL as away_corners, NULL as home_fouls, NULL as away_fouls FROM matches WHERE league = ? AND outcome IS NOT NULL ORDER BY kickoff"
                )
                for r in conn.execute(q_sql, (detected_league,)):
                    sc = {"H": 1.0, "D": 0.5, "A": 0.0}.get(r["outcome"], 0.5)
                    es.update(r["home"], r["away"], sc)
                    if r["home"] == h_name and r["away"] == a_name and r["odds_home"] and r["odds_away"]:
                        latest_odds_h = float(r["odds_home"])
                        latest_odds_a = float(r["odds_away"])
                        if r["line_total"]:
                            latest_line_total = float(r["line_total"])
                        if r["odds_over"]:
                            latest_odds_over = float(r["odds_over"])
                        if r["odds_under"]:
                            latest_odds_under = float(r["odds_under"])
                    elif r["home"] == a_name and r["away"] == h_name and r["odds_home"] and r["odds_away"]:
                        latest_odds_h = float(r["odds_away"])
                        latest_odds_a = float(r["odds_home"])
                        if r["line_total"]:
                            latest_line_total = float(r["line_total"])
                    if r["home_score"] is not None and r["away_score"] is not None:
                        hs_f = float(r["home_score"])
                        as_f = float(r["away_score"])
                        sot_h = float(r["home_sot"]) if r["home_sot"] is not None else 0.0
                        sot_a = float(r["away_sot"]) if r["away_sot"] is not None else 0.0
                        sh_h = float(r["home_shots"]) if r["home_shots"] is not None else 0.0
                        sh_a = float(r["away_shots"]) if r["away_shots"] is not None else 0.0
                        co_h = float(r["home_corners"]) if r["home_corners"] is not None else 0.0
                        co_a = float(r["away_corners"]) if r["away_corners"] is not None else 0.0
                        fo_h = float(r["home_fouls"]) if r["home_fouls"] is not None else 0.0
                        fo_a = float(r["away_fouls"]) if r["away_fouls"] is not None else 0.0
                        box_q[r["home"]].append({
                            "gf": hs_f, "ga": as_f, "won": 1.0 if r["outcome"] == "H" else 0.0,
                            "sot_d": sot_h - sot_a, "sh_d": sh_h - sh_a, "co_d": co_h - co_a, "fo_d": fo_h - fo_a,
                            "sot_for": sot_h, "sot_ag": sot_a, "sh_for": sh_h, "sh_ag": sh_a,
                        })
                        box_q[r["away"]].append({
                            "gf": as_f, "ga": hs_f, "won": 1.0 if r["outcome"] == "A" else 0.0,
                            "sot_d": sot_a - sot_h, "sh_d": sh_a - sh_h, "co_d": co_a - co_h, "fo_d": fo_a - fo_h,
                            "sot_for": sot_a, "sot_ag": sot_h, "sh_for": sh_a, "sh_ag": sh_h,
                        })
                elo_diff_1 = round(es.ratings[h_name] - es.ratings[a_name], 1)
                hq_b, aq_b = box_q[h_name], box_q[a_name]
                if hq_b and aq_b:
                    sot_diff_1 = round(float(sum(x["sot_d"] for x in hq_b) / len(hq_b) - sum(x["sot_d"] for x in aq_b) / len(aq_b)), 2)
                    vol_diff_1 = round(float(sum(x["sh_d"] for x in hq_b) / len(hq_b) - sum(x["sh_d"] for x in aq_b) / len(aq_b)), 2)
                    co_diff_1 = round(float(sum(x["co_d"] for x in hq_b) / len(hq_b) - sum(x["co_d"] for x in aq_b) / len(aq_b)), 2)
                    tov_diff_1 = round(float(-(sum(x["fo_d"] for x in hq_b) / len(hq_b) - sum(x["fo_d"] for x in aq_b) / len(aq_b))), 2)
                    h_gf_avg = round(float(sum(x["gf"] for x in hq_b) / len(hq_b)), 2)
                    a_gf_avg = round(float(sum(x["gf"] for x in aq_b) / len(aq_b)), 2)
                    h_ga_avg = round(float(sum(x["ga"] for x in hq_b) / len(hq_b)), 2)
                    a_ga_avg = round(float(sum(x["ga"] for x in aq_b) / len(aq_b)), 2)
                    h_goal_diff = round(h_gf_avg - h_ga_avg, 2)
                    a_goal_diff = round(a_gf_avg - a_ga_avg, 2)
                    h_last_margin = round(float(hq_b[-1]["gf"] - hq_b[-1]["ga"]), 1)
                    a_last_margin = round(float(aq_b[-1]["gf"] - aq_b[-1]["ga"]), 1)
                    h_wr3 = round(float(sum(x["won"] for x in list(hq_b)[-3:]) / min(3, len(hq_b))), 3)
                    a_wr3 = round(float(sum(x["won"] for x in list(aq_b)[-3:]) / min(3, len(aq_b))), 3)
                    h_ga3 = round(float(sum(x["ga"] for x in list(hq_b)[-3:]) / min(3, len(hq_b))), 2)
                    a_ga3 = round(float(sum(x["ga"] for x in list(aq_b)[-3:]) / min(3, len(aq_b))), 2)
                    comb_sot_for = round(float(sum(x["sot_for"] for x in hq_b) / len(hq_b) + sum(x["sot_for"] for x in aq_b) / len(aq_b)), 2)
                    comb_sot_ag = round(float(sum(x["sot_ag"] for x in hq_b) / len(hq_b) + sum(x["sot_ag"] for x in aq_b) / len(aq_b)), 2)
                    comb_sh_for = round(float(sum(x["sh_for"] for x in hq_b) / len(hq_b) + sum(x["sh_for"] for x in aq_b) / len(aq_b)), 1)
                    comb_sh_ag = round(float(sum(x["sh_ag"] for x in hq_b) / len(hq_b) + sum(x["sh_ag"] for x in aq_b) / len(aq_b)), 1)
                    if detected_league == "nhl":
                        h_sv_pct = round(100.0 * (1.0 - sum(x["ga"] for x in hq_b) / max(1.0, sum(x["sot_ag"] for x in hq_b))), 1)
                        a_sv_pct = round(100.0 * (1.0 - sum(x["ga"] for x in aq_b) / max(1.0, sum(x["sot_ag"] for x in aq_b))), 1)
            conn.close()
        except Exception:
            pass

    sf_odds = (
        _fetch_sofascore_tennis_odds(h_name, a_name, datetime.now(timezone.utc).strftime("%Y%m%d"))
        if detected_sport == "tennis"
        else {}
    )
    sh_intel = base_detail.get("statshub") or {}
    if not sh_intel.get("found"):
        try:
            from .sportradar_statshub import lookup_statshub_match_intel

            sh_intel = lookup_statshub_match_intel(h_name, a_name, sport=detected_sport)
        except Exception:
            sh_intel = {}
    sh_mkts = sh_intel.get("tipico_markets") or sh_intel.get("consensus_markets") or {}
    sr_daily: dict[str, Any] = {}
    if detected_sport != "tennis":
        try:
            from .sportradar_statshub import lookup_sportradar_daily_odds

            sr_daily = lookup_sportradar_daily_odds(h_name, a_name, sport=detected_sport) or {}
        except Exception:
            sr_daily = {}

    o1 = (
        sf_odds.get("odds_p1")
        or sh_mkts.get("odds_home")
        or sr_daily.get("odds_home")
        or (pk_existing.get("best_odds") if pk_existing.get("side") == "H" else None)
        or latest_odds_h
    )
    o2 = (
        sf_odds.get("odds_p2")
        or sh_mkts.get("odds_away")
        or sr_daily.get("odds_away")
        or (pk_existing.get("best_odds") if pk_existing.get("side") == "A" else None)
        or latest_odds_a
    )
    line_tot_live = (
        sf_odds.get("games_line")
        or sh_mkts.get("total_line")
        or sr_daily.get("line_total")
        or latest_line_total
    )
    odds_over_live = sh_mkts.get("odds_over") or sr_daily.get("odds_over") or latest_odds_over
    odds_under_live = sh_mkts.get("odds_under") or sr_daily.get("odds_under") or latest_odds_under

    p1_f5 = sf_odds.get("p1_last5_win_rate")
    p2_f5 = sf_odds.get("p1_last5_win_rate") if False else sf_odds.get("p2_last5_win_rate")
    p1_rest = sf_odds.get("p1_rest_hours")
    p2_rest = sf_odds.get("p2_rest_hours")
    p1_tourn = sf_odds.get("p1_last_tourn")
    p2_tourn = sf_odds.get("p2_last_tourn")

    h2h_list = base_detail.get("h2h") or []
    h_wins = sum(
        1
        for m in h2h_list
        if m.get("winner") == "home"
        or (m.get("home") == h_name and m.get("outcome") == "H")
        or (m.get("away") == h_name and m.get("outcome") == "A")
    )
    a_wins = sum(
        1
        for m in h2h_list
        if m.get("winner") == "away"
        or (m.get("home") == a_name and m.get("outcome") == "H")
        or (m.get("away") == a_name and m.get("outcome") == "A")
    )

    if p1_f5 is None and base_detail.get("form_home"):
        fh = base_detail["form_home"]
        p1_f5 = round(sum(1 for x in fh if x["result"] == "W") / len(fh), 3)
    if p2_f5 is None and base_detail.get("form_away"):
        fa = base_detail["form_away"]
        p2_f5 = round(sum(1 for x in fa if x["result"] == "W") / len(fa), 3)

    p_elo_1 = 1.0 / (
        1.0
        + 10.0
        ** (
            -(
                (0.45 * elo_diff_1 + 0.30 * game_elo_diff_1 + 0.25 * surf_elo_diff_1)
                if detected_sport == "tennis"
                else elo_diff_1
            )
            / 400.0
        )
    )
    if o1 and o2 and float(o1) > 1.01 and float(o2) > 1.01:
        i1, i2 = 1.0 / float(o1), 1.0 / float(o2)
        p_mkt_1 = i1 / (i1 + i2)
    else:
        p_mkt_1 = p_elo_1

    f_diff = (float(p1_f5 if p1_f5 is not None else 0.5) - float(p2_f5 if p2_f5 is not None else 0.5))
    h2h_diff = ((h_wins + 1.0) / (h_wins + a_wins + 2.0)) - 0.5
    p_model_1 = min(
        max(0.50 * p_mkt_1 + 0.26 * p_elo_1 + 0.14 * (0.5 + 0.45 * f_diff) + 0.10 * (0.5 + 0.60 * h2h_diff), 0.08),
        0.92,
    )
    fav_is_1 = p_model_1 >= 0.50
    fav_side = "H" if fav_is_1 else "A"
    fav_name = h_name if fav_is_1 else a_name
    dog_name = a_name if fav_is_1 else h_name
    fav_prob = p_model_1 if fav_is_1 else (1.0 - p_model_1)
    fav_mkt_prob = p_mkt_1 if fav_is_1 else (1.0 - p_mkt_1)
    fav_elo_prob = p_elo_1 if fav_is_1 else (1.0 - p_elo_1)
    fav_odds = (o1 if fav_is_1 else o2)
    fav_edge_pp = round((fav_prob - fav_mkt_prob) * 100.0, 2)
    fav_ev_pct = round((fav_prob * float(fav_odds) - 1.0) * 100.0, 2) if fav_odds and float(fav_odds) > 1.01 else None
    is_mispriced_live = bool(fav_ev_pct is not None and fav_ev_pct >= 2.0 and fav_edge_pp >= 2.0)
    fav_f5 = p1_f5 if fav_is_1 else p2_f5
    opp_f5 = p2_f5 if fav_is_1 else p1_f5
    fav_rest = p1_rest if fav_is_1 else p2_rest
    sgn_fav = 1.0 if fav_is_1 else -1.0

    warnings: list[str] = []
    if is_mispriced_live:
        warnings.append(
            f"💎 CONFIRMED BOOKMAKER MISPRICING: Model gives {fav_name} {fav_prob*100:.1f}% vs Market {fav_mkt_prob*100:.1f}% ({fav_edge_pp:+.1f}pp Edge · EV {fav_ev_pct:+.1f}% @ {float(fav_odds):.2f} vs Fair {1.0/fav_prob:.2f})!"
        )
    if fav_f5 is not None and opp_f5 is not None and fav_f5 <= 0.25 and opp_f5 >= 0.60:
        warnings.append(f"⚠️ Form Divergence Alert: {fav_name} is {int(round(fav_f5*5))}-{5-int(round(fav_f5*5))} in Last 5 while {dog_name} is {int(round(opp_f5*5))}-{5-int(round(opp_f5*5))}!")
    if isinstance(fav_rest, (int, float)) and fav_rest <= 36.0:
        warnings.append(f"⚠️ Short Turnaround Alert: {fav_name} played just {fav_rest:.0f}h ago ({p1_tourn if fav_is_1 else p2_tourn}).")

    h_inj = sh_intel.get("home_injuries") or []
    a_inj = sh_intel.get("away_injuries") or []
    if len(h_inj) >= 3 and fav_is_1:
        warnings.append(f"⚠️ Squad Availability Alert: {h_name} has {len(h_inj)} players missing ({', '.join(h_inj[:3])}).")
    elif len(a_inj) >= 3 and not fav_is_1:
        warnings.append(f"⚠️ Squad Availability Alert: {a_name} has {len(a_inj)} players missing ({', '.join(a_inj[:3])}).")

    sport_metrics: list[dict[str, str]] = []
    set_score_distribution: dict[str, float] | None = None
    secondary_opportunities: list[dict[str, Any]] = []

    if detected_sport == "tennis":
        from .sport_models import evaluate_tennis_gate, evaluate_tennis_secondary_markets

        fav_surf_elo = round(sgn_fav * surf_elo_diff_1, 1)
        fav_game_elo = round(sgn_fav * game_elo_diff_1, 1)
        fav_gw_diff = round(sgn_fav * game_share_diff_1, 3)
        fav_dec_diff = round(sgn_fav * decider_diff_1, 3)
        if fav_prob < 0.76 and fav_surf_elo < 0.0:
            warnings.append(f"⛔ Surface-Elo Deficit Gate: {fav_name} trails in {detected_surface.capitalize()} Surface Elo ({fav_surf_elo:+.1f}).")
        if fav_prob < 0.80 and fav_dec_diff <= -0.20:
            warnings.append(f"⛔ Decider Resilience Alert: {fav_name} trails by {fav_dec_diff*100:+.0f}% in 3-set decider win rate.")

        set_pred = predict_tennis_set_scores(
            win_prob=fav_prob,
            side=fav_side,
            game_win_pct_diff=fav_gw_diff,
            form_6m_diff=sgn_fav * f_diff,
            best_of=3,
            tour=detected_league.upper(),
            surface=detected_surface,
            fav_straight_sets_rate=(h_ss_rate if fav_is_1 else a_ss_rate),
            dog_set_steal_rate=(a_steal_rate if fav_is_1 else h_steal_rate),
            decider_diff=fav_dec_diff,
        )
        set_score_distribution = set_pred.get("distribution")
        p_plus15_fav = float(set_pred.get("plus_1_5_sets_prob") or round(min(0.97, fav_prob + (1.0 - fav_prob) * 0.52), 3))
        p_dogfight = float(set_pred.get("three_set_dogfight_prob") or 0.35)
        p_plus15_dog = round(min(0.88, (1.0 - fav_prob) + float(set_pred.get("decider_sets_prob") or 0.22)), 3)
        g_line = float(line_tot_live or (21.5 if fav_prob >= 0.74 else 22.5))
        is_dogfight = bool(warnings or fav_prob < 0.64 or p_dogfight >= 0.43)
        mkt_1 = (
            f"Skip {fav_name} ML ({fav_prob*100:.1f}%, Fair @{1.0/fav_prob:.2f})"
            if warnings or fav_prob < 0.58
            else f"{fav_name} ML ({fav_prob*100:.1f}%, Fair @{1.0/fav_prob:.2f}" + (f", Book @{float(fav_odds):.2f})" if fav_odds else ")")
        )
        mkt_2 = (
            f"{dog_name} +1.5 Sets ({p_plus15_dog*100:.1f}%, Fair @{1.0/max(p_plus15_dog,0.1):.2f})"
            if is_dogfight
            else f"{fav_name} {set_pred['straight_sets_score']} Sets ({set_pred['straight_sets_prob']*100:.1f}%) · {fav_name} +1.5 Sets ({p_plus15_fav*100:.1f}%)"
        )
        mkt_3 = (
            f"Over {g_line} Games ({p_dogfight*100:.0f}% 3-Set Prob)"
            if is_dogfight
            else f"Under {g_line} Games · Under 2.5 Sets ({(1.0 - p_dogfight)*100:.0f}%)"
        )
        secondary_opportunities = evaluate_tennis_secondary_markets(
            player_1=h_name,
            player_2=a_name,
            side=fav_side,
            win_prob=fav_prob,
            game_win_pct_diff=fav_gw_diff,
            form_6m_diff=sgn_fav * f_diff,
            game_elo_diff=fav_game_elo,
            set_score_pred=set_pred,
            totals_market={"games_line": g_line, "prob": round(1.0 - p_dogfight * 0.85, 3)},
            surf_elo_diff=fav_surf_elo,
        )
        sport_metrics = [
            {"label": f"Surface Elo ({detected_surface.capitalize()})", "value": f"{surf_elo_diff_1:+.1f} (GameElo {game_elo_diff_1:+.1f})"},
            {"label": "Game-Win Share Diff", "value": f"{game_share_diff_1*100:+.1f}% (3-Set Decider {decider_diff_1*100:+.0f}%)"},
            {"label": "Exact Set Distribution", "value": " · ".join(f"{k}: {v*100:.0f}%" for k, v in (set_score_distribution or {}).items())},
            {"label": "Bookmaker Odds / Line", "value": f"{o1 or '—'} / {o2 or '—'} (O/U {g_line})"},
        ]
    elif detected_sport == "basketball" or detected_league in ("nba", "wnba", "ncaam", "ncaaw", "nbl", "fiba"):
        from .sport_models import evaluate_nba_gate, evaluate_nba_secondary_markets

        fav_fg_d = round(sgn_fav * sot_diff_1, 2)
        fav_3pt_d = round(sgn_fav * co_diff_1, 2)
        fav_tov_d = round(sgn_fav * tov_diff_1, 2)
        fav_gd = h_goal_diff if fav_is_1 else a_goal_diff
        fav_lm = h_last_margin if fav_is_1 else a_last_margin
        opp_wr3 = a_wr3 if fav_is_1 else h_wr3
        opp_lm = a_last_margin if fav_is_1 else h_last_margin
        exp_pts = round((h_gf_avg + h_ga_avg + a_gf_avg + a_ga_avg) * 0.5, 1) if (h_gf_avg and a_gf_avg and h_ga_avg and a_ga_avg) else 226.5
        tot_ln_b = float(line_tot_live or round(exp_pts + 0.5, 1))
        if fav_gd is not None and fav_gd < 0.0:
            warnings.append(f"⚠️ Negative Net Rating Alert: {fav_name} has a {fav_gd:+.1f} PPG point differential over last 6 games.")
        if fav_lm is not None and fav_lm <= -18.0:
            warnings.append(f"⚠️ Blowout Loss Hangover: {fav_name} lost its previous game by {abs(fav_lm):.0f} points.")
        if opp_lm is not None and opp_lm >= 20.0:
            warnings.append(f"⚠️ Surging Opponent Alert: {dog_name} won its previous game by +{opp_lm:.0f} points!")
        if fav_3pt_d < -1.5 and fav_tov_d < -1.5:
            warnings.append(f"⛔ 3PT & Turnover Deficit Gate: {fav_name} trails in both 3PT made ({fav_3pt_d:+.1f}/gm) and turnover margin ({fav_tov_d:+.1f}/gm).")

        secondary_opportunities = evaluate_nba_secondary_markets(
            home=h_name,
            away=a_name,
            side=fav_side,
            p_mkt=fav_mkt_prob,
            p_elo=fav_elo_prob,
            fg_pct_diff=fav_fg_d,
            rest_for_pick=0.0,
            three_pt_diff=fav_3pt_d,
            tov_margin_diff=fav_tov_d,
            line_total=tot_ln_b,
            odds_over=odds_over_live,
            exp_total_pts=exp_pts,
        )
        p_dog75 = 0.720 if fav_fg_d <= -1.0 else round(min(0.80, max(0.60, (1.0 - fav_prob) + 0.24)), 3)
        hcp_nba_dog = "0:7.5" if fav_is_1 else "7.5:0"
        mkt_1 = f"{fav_name} ML ({fav_prob*100:.1f}%, Fair @{1.0/fav_prob:.2f}" + (f", Book @{float(fav_odds):.2f})" if fav_odds else ")")
        mkt_2 = f"{dog_name} +7.5 ({hcp_nba_dog}) ({p_dog75*100:.1f}%, Fair @{1.0/p_dog75:.2f})"
        mkt_3 = (
            f"Over {tot_ln_b} Pts (Exp {exp_pts:.1f})"
            if exp_pts >= tot_ln_b or tot_ln_b >= 232.5
            else f"Under {tot_ln_b} Pts (Exp {exp_pts:.1f})"
        )
        sport_metrics = [
            {"label": "FG% & 3PT Differential", "value": f"FG {sot_diff_1:+.1f}% · 3PT {co_diff_1:+.1f}/gm"},
            {"label": "Rolling Net Margin (PPG)", "value": f"{h_name}: {h_goal_diff or 0:+.1f} vs {a_name}: {a_goal_diff or 0:+.1f}"},
            {"label": "Turnover Margin & Last Gm", "value": f"TOV {tov_diff_1:+.1f}/gm · Last: {h_last_margin or 0:+.0f} / {a_last_margin or 0:+.0f}"},
            {"label": "Projected Total Points", "value": f"Exp {exp_pts:.1f} Pts (Line {tot_ln_b})"},
        ]
    elif detected_sport == "hockey" or detected_league == "nhl":
        from .sport_models import evaluate_nhl_gate, evaluate_nhl_totals_market

        fav_sv_d = round(sgn_fav * sot_diff_1, 2)
        fav_sog_d = round(sgn_fav * vol_diff_1, 2)
        if fav_sv_d == 0.0 and fav_sog_d != 0.0:
            fav_sv_d = fav_sog_d
        fav_gd = h_goal_diff if fav_is_1 else a_goal_diff
        fav_ga = h_ga_avg if fav_is_1 else a_ga_avg
        fav_lm = h_last_margin if fav_is_1 else a_last_margin
        opp_wr3 = a_wr3 if fav_is_1 else h_wr3
        opp_ga3 = a_ga3 if fav_is_1 else h_ga3
        exp_goals_nhl = round(((h_gf_avg or 3.0) + (h_ga_avg or 3.0) + (a_gf_avg or 3.0) + (a_ga_avg or 3.0)) * 0.5, 2)
        tot_ln_nhl = float(line_tot_live or 6.0)
        if fav_ga is not None and fav_ga >= 3.30:
            warnings.append(f"⛔ Leaky Defense Gate: {fav_name} concedes {fav_ga:.2f} goals/game over its last 6 games (>=3.30 threshold).")
        if fav_lm is not None and fav_lm <= -3.0 and fav_prob < 0.66:
            warnings.append(f"⚠️ Blowout Defeat Alert: {fav_name} lost its previous game by {abs(fav_lm):.0f} goals.")
        if opp_wr3 is not None and opp_wr3 >= 0.67 and opp_ga3 is not None and opp_ga3 <= 1.50:
            warnings.append(f"⛔ Surging Goalie-Wall Opponent: {dog_name} is {int(round(opp_wr3*3))}-0 in Last 3 allowing just {opp_ga3:.2f} GPG!")

        secondary_opportunities = evaluate_nhl_totals_market(
            home=h_name,
            away=a_name,
            line_total=tot_ln_nhl,
            odds_over=odds_over_live,
            exp_total_goals=exp_goals_nhl,
            combined_shots=float(comb_sot_for or 57.0),
            odds_under=odds_under_live,
            combined_shots_against=float(comb_sot_ag or 57.0),
            side=fav_side,
            p_mkt=fav_mkt_prob,
            p_elo=fav_elo_prob,
            sog_diff=fav_sv_d,
            vol_diff=fav_sog_d,
            rest_for_pick=0.0,
        )
        p_pl15 = round(min(0.88, max(0.80, fav_mkt_prob + 0.22)), 3)
        dc_nhl_fav = "1X" if fav_is_1 else "X2"
        mkt_1 = f"{fav_name} ML ({fav_prob*100:.1f}%, Fair @{1.0/fav_prob:.2f}" + (f", Book @{float(fav_odds):.2f})" if fav_odds else ")")
        mkt_2 = f"{fav_name} {dc_nhl_fav} / +1.5 ({p_pl15*100:.1f}%, Fair @{1.0/p_pl15:.2f})"
        mkt_3 = (
            f"Under {tot_ln_nhl} Goals (Exp {exp_goals_nhl:.2f}G · {comb_sot_for or 54.0:.1f} SOG)"
            if exp_goals_nhl <= tot_ln_nhl - 0.30
            else f"Over {tot_ln_nhl} Goals (Exp {exp_goals_nhl:.2f}G · {comb_sot_for or 60.0:.1f} SOG)"
        )
        sport_metrics = [
            {"label": "Goalie Save% (Last 6)", "value": f"{h_name}: {h_sv_pct or 90.5:.1f}% vs {a_name}: {a_sv_pct or 90.0:.1f}%"},
            {"label": "Shots on Goal (SOG) Diff", "value": f"{vol_diff_1:+.1f} SOG/gm (Comb {comb_sot_for or 57.0:.1f} SOG)"},
            {"label": "Goals Against & Net GPG", "value": f"GA: {h_ga_avg or 2.8:.2f} vs {a_ga_avg or 2.9:.2f} (Net {h_goal_diff or 0:+.2f} / {a_goal_diff or 0:+.2f})"},
            {"label": "Projected Total Goals", "value": f"Exp {exp_goals_nhl:.2f} Goals (Line {tot_ln_nhl})"},
        ]
    elif detected_sport == "football" or detected_league == "nfl":
        from .sport_models import evaluate_nfl_gate, evaluate_nfl_secondary_markets

        fav_ypp_d = round(sgn_fav * sot_diff_1, 2)
        fav_yds_d = round(sgn_fav * vol_diff_1, 1)
        comb_pa = round((h_ga_avg or 20.0) + (a_ga_avg or 20.0), 1)
        exp_pts_nfl = round(((h_gf_avg or 22.0) + (h_ga_avg or 21.0) + (a_gf_avg or 21.0) + (a_ga_avg or 21.0)) * 0.5, 1)
        tot_ln_nfl = float(line_tot_live or 44.5)
        if fav_ypp_d < 0.50 or fav_yds_d < 35.0:
            warnings.append(f"⚠️ Modest Trench Separation: {fav_name} has {fav_ypp_d:+.2f} YPP and {fav_yds_d:+.1f} Yards/gm edge (Banker gate requires +0.80 YPP & +60 Yds).")

        secondary_opportunities = evaluate_nfl_secondary_markets(
            home=h_name,
            away=a_name,
            side=fav_side,
            p_mkt=fav_mkt_prob,
            p_elo=fav_elo_prob,
            ypp_diff=fav_ypp_d,
            yards_diff=fav_yds_d,
            line_total=tot_ln_nfl,
            odds_over=odds_over_live,
            odds_under=odds_under_live,
            comb_yards_for=comb_sh_for,
            comb_ypp_for=comb_sot_for,
            comb_ga_avg=comb_pa,
            comb_yards_allowed=comb_sh_ag,
        )
        p_m25 = 0.895 if (fav_ypp_d >= 0.80 and fav_yds_d >= 55.0) else round(max(0.55, fav_prob - 0.04), 3)
        p_dog75_nfl = 0.833 if fav_ypp_d <= -0.25 else round(min(0.82, max(0.62, (1.0 - fav_prob) + 0.24)), 3)
        hcp_nfl_fav = "0:2.5" if fav_is_1 else "2.5:0"
        hcp_nfl_dog = "0:7.5" if fav_is_1 else "7.5:0"
        mkt_1 = f"{fav_name} ML ({fav_prob*100:.1f}%, Fair @{1.0/fav_prob:.2f}" + (f", Book @{float(fav_odds):.2f})" if fav_odds else ")")
        mkt_2 = (
            f"Over 3.5 TDs (85.4% WR) · {fav_name} Over 2.5 TDs (72.7% WR)"
            if fav_mkt_prob > 0.72
            else (
                f"{fav_name} -2.5 ({hcp_nfl_fav}) ({p_m25*100:.1f}% WR)"
                if fav_ypp_d >= 0.80 and fav_yds_d >= 55.0
                else f"{dog_name} +7.5 ({hcp_nfl_dog}) ({p_dog75_nfl*100:.1f}%, Fair @{1.0/p_dog75_nfl:.2f})"
            )
        )
        mkt_3 = (
            f"Under {tot_ln_nfl} Pts ({comb_pa:.1f} PA/Gm) · Over 2.5 FGs (70% WR)"
            if comb_pa <= 39.5
            else f"Over {tot_ln_nfl} Pts · Over 2.5 FGs (70% WR)"
        )
        sport_metrics = [
            {"label": "Yards Per Play (YPP) Diff", "value": f"{sot_diff_1:+.2f} YPP (Comb {comb_sot_for or 11.0:.1f} YPP)"},
            {"label": "Total Yards / Game Diff", "value": f"{vol_diff_1:+.1f} Yds/Gm (Comb {comb_sh_for or 660:.0f} Yds)"},
            {"label": "Points Allowed & Turnover Diff", "value": f"Comb PA {comb_pa:.1f}/Gm · TOV {tov_diff_1:+.1f}/Gm"},
            {"label": "Projected Total Points", "value": f"Exp {exp_pts_nfl:.1f} Pts (Line {tot_ln_nfl})"},
        ]
    elif detected_sport == "baseball" or detected_league in ("mlb", "baseball"):
        from .sport_models import evaluate_mlb_secondary_markets

        fav_hits_d = round(sgn_fav * sot_diff_1, 2)
        fav_rd_d = float((h_goal_diff if fav_is_1 else a_goal_diff) or 0.0)
        fav_ga_b = h_ga_avg if fav_is_1 else a_ga_avg
        exp_runs_mlb = round(((h_gf_avg or 4.4) + (h_ga_avg or 4.3) + (a_gf_avg or 4.3) + (a_ga_avg or 4.4)) * 0.5, 1)
        tot_ln_mlb = float(line_tot_live or 8.5)
        if fav_ga_b is not None and fav_ga_b > 4.5:
            warnings.append(f"⚠️ Bullpen & ERA Alert: {fav_name} concedes {fav_ga_b:.2f} runs/game over its last 6 games (>4.50 threshold).")
        if fav_hits_d < 0.0:
            warnings.append(f"⚠️ Batting Contact Deficit: {fav_name} trails in rolling hits/game ({fav_hits_d:+.1f} hits/gm).")

        secondary_opportunities = evaluate_mlb_secondary_markets(
            home=h_name,
            away=a_name,
            side=fav_side,
            p_mkt=fav_mkt_prob,
            p_elo=fav_elo_prob,
            hits_diff=fav_hits_d,
            run_diff=fav_rd_d,
            runs_allowed_5=fav_ga_b,
            line_total=tot_ln_mlb,
            odds_over=odds_over_live,
            odds_under=odds_under_live,
            exp_total_runs=exp_runs_mlb,
            comb_hits_for=comb_sot_for,
        )
        p_rl15 = 0.810 if fav_prob >= 0.56 else round(min(0.84, fav_prob + 0.16), 3)
        hcp_bb_fav = "1.5:0" if fav_is_1 else "0:1.5"
        mkt_1 = f"{fav_name} ML ({fav_prob*100:.1f}%, Fair @{1.0/fav_prob:.2f}" + (f", Book @{float(fav_odds):.2f})" if fav_odds else ")")
        mkt_2 = f"{fav_name} +1.5 ({hcp_bb_fav}) ({p_rl15*100:.1f}%, Fair @{1.0/p_rl15:.2f})"
        mkt_3 = (
            f"Under {tot_ln_mlb} Runs (Exp {exp_runs_mlb:.1f})"
            if exp_runs_mlb <= tot_ln_mlb - 0.30
            else f"Over {tot_ln_mlb} Runs (Exp {exp_runs_mlb:.1f} · {comb_sot_for or 17.2:.1f} Hits/Gm)"
        )
        sport_metrics = [
            {"label": "Batting Hits / Game Diff", "value": f"{sot_diff_1:+.2f} Hits/Gm (Comb {comb_sot_for or 16.8:.1f} Hits)"},
            {"label": "Run Differential / Game", "value": f"{h_name}: {h_goal_diff or 0:+.2f} vs {a_name}: {a_goal_diff or 0:+.2f} RPG"},
            {"label": "Pitching K & Runs Allowed", "value": f"RA: {h_ga_avg or 4.1:.2f} vs {a_ga_avg or 4.2:.2f} · K Diff {vol_diff_1:+.1f}/Gm"},
            {"label": "Projected Total Runs", "value": f"Exp {exp_runs_mlb:.1f} Runs (Line {tot_ln_mlb})"},
        ]
    else:
        sc_pred = predict_soccer_exact_scores(
            ph=p_model_1 * 0.78,
            pd=0.22,
            pa=(1.0 - p_model_1) * 0.78,
            side=fav_side,
            line_total=float(line_tot_live or 2.5),
            p_model=fav_prob,
            sot_z=max(-1.0, min(1.0, sgn_fav * sot_diff_1 / 3.0)),
        )
        dc_lbl = f"{fav_name} or Draw ({'1X' if fav_is_1 else 'X2'})"
        dc_prob = min(0.95, fav_prob + 0.18)
        mkt_1 = f"{fav_name} 1X2 ({fav_prob*100:.1f}%, Fair @{1.0/fav_prob:.2f})"
        mkt_2 = f"{dc_lbl} ({dc_prob*100:.1f}%, Fair @{1.0/dc_prob:.2f})"
        mkt_3 = f"Over 1.5 Goals · [{sc_pred['cluster_3_scores']}] ({sc_pred['cluster_3_prob']*100:.1f}%, Fair @{sc_pred['cluster_3_fair_odds']:.2f})"
        sport_metrics = [
            {"label": "Shots on Target (SoT) Diff", "value": f"{sot_diff_1:+.2f} SoT/Gm (Comb {comb_sot_for or 8.5:.1f} SoT)"},
            {"label": "Expected Goals (λ vs μ)", "value": f"{h_name} {sc_pred['lambda_home']:.2f}G vs {a_name} {sc_pred['mu_away']:.2f}G"},
            {"label": "Top Exact Score & 3-Cluster", "value": f"{sc_pred['top_exact_score']} ({sc_pred['top_exact_prob']*100:.1f}%) · [{sc_pred['cluster_3_scores']}]"},
            {"label": "Corners & Discipline Diff", "value": f"Corners {co_diff_1:+.1f}/Gm · Fouls {tov_diff_1:+.1f}/Gm"},
        ]

    if warnings or fav_prob < 0.58:
        verdict = f"⛔ NO-BET / HIGH VARIANCE — {mkt_2} or {mkt_3}"
        verdict_level = "no_bet"
    elif fav_prob >= 0.70:
        verdict = f"✅ STRONG BANKER — {mkt_1}"
        verdict_level = "strong_bet"
    else:
        verdict = f"⚖️ SOLID VALUE LEAN — {mkt_1}"
        verdict_level = "lean_bet"

    funstats_live = base_detail.get("deep_stats") if isinstance(base_detail, dict) else None
    h2h_sum_str = f"{h_name} {h_wins} – {a_wins} {a_name}"
    if isinstance(funstats_live, dict) and isinstance(funstats_live.get("h2h_long_term"), dict):
        lt = funstats_live["h2h_long_term"]
        if int(lt.get("total_meetings") or 0) > (h_wins + a_wins):
            h2h_sum_str = (
                f"{h_name} {lt.get('home_wins', 0)}W – {lt.get('draws', 0)}D – {lt.get('away_wins', 0)}W {a_name} "
                f"({lt.get('total_meetings')} meetings, {lt.get('span_years')})"
            )

    verdict_tier_bonus = 12.0 if verdict_level == "strong_bet" else (8.0 if verdict_level == "lean_bet" else -10.0)
    live_edge_score = int(
        round(
            max(
                35.0,
                min(
                    99.0,
                    22.0
                    + max(0.0, min(55.0, (fav_prob - 0.45) * 115.0))
                    + max(-8.0, min(22.0, float(fav_ev_pct or 0.0) * 1.4))
                    + max(-6.0, min(11.0, float(fav_edge_pp or 0.0) * 1.2))
                    + verdict_tier_bonus,
                ),
            )
        )
    )

    _ANALYZE_LIVE_CACHE[cache_key] = (now_ts, out_res := {
        **base_detail,
        "ok": True,
        "mode": "matchup",
        "sport": detected_sport,
        "league": detected_league,
        "home": h_name,
        "away": a_name,
        "h2h_summary": h2h_sum_str,
        "elo_diff_home": elo_diff_1,
        "game_elo_diff_home": game_elo_diff_1,
        "game_share_diff_home": game_share_diff_1,
        "sot_diff_home": sot_diff_1,
        "odds_home": o1,
        "odds_away": o2,
        "games_line": sf_odds.get("games_line"),
        "p1_last5_pct": round(p1_f5 * 100.0, 1) if p1_f5 is not None else None,
        "p2_last5_pct": round(p2_f5 * 100.0, 1) if p2_f5 is not None else None,
        "p1_rest_hours": p1_rest,
        "p2_rest_hours": p2_rest,
        "p1_last_tourn": p1_tourn,
        "p2_last_tourn": p2_tourn,
        "fav_name": fav_name,
        "fav_prob_pct": round(fav_prob * 100.0, 1),
        "fav_mkt_prob_pct": round(fav_mkt_prob * 100.0, 1),
        "fav_edge_pp": fav_edge_pp,
        "fav_ev_pct": fav_ev_pct,
        "edge_score": live_edge_score,
        "is_mispriced": is_mispriced_live,
        "fav_fair_odds": round(1.0 / max(fav_prob, 0.05), 2),
        "fav_book_odds": fav_odds,
        "market_recommendations": {
            "moneyline": mkt_1,
            "handicap_shield": mkt_2,
            "totals_cluster": mkt_3,
        },
        "sport_metrics": sport_metrics,
        "set_score_distribution": set_score_distribution,
        "secondary_opportunities": secondary_opportunities,
        "player_props": (sh_intel.get("player_props") if isinstance(sh_intel, dict) else None)
        or (base_detail.get("player_props") if isinstance(base_detail, dict) else None)
        or {"top_scorers": [], "top_card_recipients": []},
        "warnings": warnings,
        "verdict": verdict,
        "verdict_level": verdict_level,
        "deep_stats": funstats_live,
    })
    return out_res


def _refresh_inplay_timelinedelta(db_path: Path) -> int:
    """Fast 5-second delta poller for active in-play matches (`status = 'PENDING' AND is_live = 1`).
    Queries Sportradar's 3-second `match_timelinedelta/{matchId}` stream so point-by-point tennis scores (`gamescore: 15-30`, server `🎾`),
    live soccer goals, and 1st-Half / Late-Goal (`76-90m`) timing edges update in real time over the SSE `/api/stream`."""
    if not db_path.exists():
        return 0
    from .sportradar_statshub import evaluate_inplay_goal_timing_edge, fetch_live_match_timelinedelta

    conn = sqlite3.connect(db_path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    live_rows = [
        dict(r)
        for r in conn.execute("SELECT league, event_id, home, away, side, live_score, live_momentum_json FROM paper_bets WHERE status = 'PENDING' AND is_live = 1").fetchall()
    ]
    conn.close()
    if not live_rows:
        return 0

    updated = 0
    for r in live_rows:
        lg = str(r["league"] or "").lower()
        sp = "tennis" if lg in ("atp", "wta") else _league_to_sport_cat(lg)
        delta = fetch_live_match_timelinedelta(r["home"], r["away"], sport=sp)
        if not delta:
            continue
        new_sc = delta.get("score_str")
        mom_dict: dict[str, Any] = {}
        try:
            mom_dict = json.loads(r.get("live_momentum_json") or "{}")
        except Exception:
            mom_dict = {}
        if sp == "soccer" and delta.get("sr_season_id") and delta.get("home_uid") and delta.get("away_uid"):
            gt_edge = evaluate_inplay_goal_timing_edge(
                season_id=delta["sr_season_id"],
                h_uid=delta["home_uid"],
                a_uid=delta["away_uid"],
                match_id=delta.get("sr_match_id"),
                status_id=int(delta.get("status_id") or 0),
                home_score=int(delta.get("home_score") or 0),
                away_score=int(delta.get("away_score") or 0),
            )
            if gt_edge.get("badge_label"):
                mom_dict["goal_timing_badge"] = gt_edge["badge_label"]
                mom_dict["goal_timing_signal"] = gt_edge["signal"]
        new_mom_json = json.dumps(mom_dict) if mom_dict else r.get("live_momentum_json")
        if (new_sc and new_sc != r.get("live_score")) or (new_mom_json != r.get("live_momentum_json")):
            c_up = sqlite3.connect(db_path, timeout=10.0)
            c_up.execute(
                "UPDATE paper_bets SET live_score = ?, live_momentum_json = ? WHERE league = ? AND event_id = ?",
                (new_sc or r.get("live_score"), new_mom_json, r["league"], r["event_id"]),
            )
            c_up.commit()
            c_up.close()
            updated += 1
    return updated


def _ensure_baseball_db_backfill(db_path: Path) -> int:
    """Ensure `betscout.db` contains recent completed Sportradar Baseball (`sport_id=3`) matches alongside MLB."""
    if not db_path.exists():
        return 0
    try:
        conn = sqlite3.connect(db_path, timeout=20.0)
        bb_cnt = int((conn.execute("SELECT COUNT(*) FROM matches WHERE sport = 'baseball'").fetchone() or [0])[0])
        if bb_cnt >= 300:
            conn.close()
            return 0
        from .sportradar_statshub import fetch_statshub_gismo

        now_dt = datetime.now(timezone.utc)
        added = 0
        for offset in range(-12, 1):
            d_ymd = (now_dt + timedelta(days=offset)).strftime("%Y-%m-%d")
            u = fetch_statshub_gismo("unified_sport_matches", f"3/{d_ymd}/0", ttl_sec=3600.0) or {}
            mu = (fetch_statshub_gismo("unified_sport_matches_markets", f"3/{d_ymd}/0", client_alias="sportradar", ttl_sec=3600.0) or {}).get("matches") or {}
            for rc in (u.get("sport") or {}).get("realcategories") or []:
                for t in rc.get("tournaments") or []:
                    for m in t.get("matches") or []:
                        res = m.get("result") or {}
                        rh, ra = res.get("home"), res.get("away")
                        if rh is None or ra is None:
                            continue
                        mid = str(m.get("_id") or "")
                        if not mid:
                            continue
                        tms = m.get("teams") or {}
                        hn = str((tms.get("home") or {}).get("name") or "").strip()
                        an = str((tms.get("away") or {}).get("name") or "").strip()
                        dt_uts = ((m.get("_dt") or m.get("time") or {}).get("uts")) or 0
                        if not hn or not an or not dt_uts:
                            continue
                        ko_iso = datetime.fromtimestamp(int(dt_uts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
                        hs, as_ = float(rh), float(ra)
                        if hs == as_:
                            continue
                        out_c = "H" if hs > as_ else "A"
                        oh = oa = None
                        for mk in ((mu.get(mid) or {}).get("markets") or []):
                            if mk.get("_marketId") in (251, 1):
                                for o_item in (mk.get("outcomes") or []):
                                    if o_item.get("name") == "{$competitor1}":
                                        oh = float(o_item.get("odds") or 0) or oh
                                    elif o_item.get("name") == "{$competitor2}":
                                        oa = float(o_item.get("odds") or 0) or oa
                        conn.execute(
                            "INSERT OR REPLACE INTO matches (event_id, league, sport, kickoff, home, away, home_score, away_score, outcome, odds_home, odds_draw, odds_away, odds_provider, odds_dc_1x, odds_dc_x2, odds_dc_12, line_total, odds_over, odds_under) VALUES (?,?,?,?,?,?,?,?,?,?,NULL,?,?,NULL,NULL,NULL,NULL,NULL,NULL)",
                            (f"sr_{mid}", "baseball", "baseball", ko_iso, hn, an, hs, as_, out_c, oh, oa, "Sportradar"),
                        )
                        added += 1
        conn.commit()
        conn.close()
        _TOTAL_MATCHES_CACHE.clear()
        return added
    except Exception:
        return 0


def _start_background_auto_poller(root_dir: Path, interval_sec: int = 90) -> threading.Thread:
    """Start a daemon background thread that periodically settles finished/in-play matches
    and evaluates T-60m starting XI gates for upcoming soccer fixtures."""
    import os

    env_data_dir = (os.environ.get("BETSCOUT_DATA_DIR") or "").strip()
    data_dir = Path(env_data_dir) if env_data_dir else (root_dir / "data")
    db_path = data_dir / "betscout.db"
    rec_path = data_dir / "recommendations.json"
    dash_path = data_dir / "dashboard.html"
    last_digest_ymd: list[str] = [""]
    _load_webapp_settings(data_dir)

    def _loop() -> None:
        import os
        from zoneinfo import ZoneInfo
        from .paper_bet import _upsert_paper_bet

        _ensure_baseball_db_backfill(db_path)
        if db_path.exists() and rec_path.exists():
            try:
                rec_boot = json.loads(rec_path.read_text(encoding="utf-8"))
                now_boot_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                for p_b in rec_boot.get("qualifying_picks") or []:
                    if p_b.get("action") == "PAPER_BET" and not p_b.get("suppress_primary_ml"):
                        if not (float(p_b.get("best_odds") or 0.0) > 1.85 and (p_b.get("secondary_opportunities") or [])):
                            _upsert_paper_bet(db_path, p_b, now_boot_iso)
                # Ensure live Fade Trap & US Sport picks are populated on boot if not yet present
                if not any(x.get("tier") == "fade_trap" for x in (rec_boot.get("other_sport_picks") or [])):
                    from .paper_bet import scan_upcoming_other_sports

                    op_boot = scan_upcoming_other_sports(db_path, days_ahead=2)
                    fades_boot = [x for x in op_boot if x.get("tier") == "fade_trap"]
                    if fades_boot:
                        existing_op_eids = {str(x.get("event_id")) for x in (rec_boot.get("other_sport_picks") or [])}
                        for fb in fades_boot:
                            if str(fb["event_id"]) not in existing_op_eids:
                                rec_boot.setdefault("other_sport_picks", []).append(fb)
                            _upsert_paper_bet(
                                db_path,
                                {
                                    "league": fb["league"].lower(),
                                    "event_id": fb["event_id"],
                                    "kickoff": fb["kickoff"],
                                    "time_valid": fb.get("time_valid", True),
                                    "competition_logo": fb.get("competition_logo"),
                                    "home": fb["home"],
                                    "away": fb["away"],
                                    "home_logo": fb.get("home_logo"),
                                    "away_logo": fb.get("away_logo"),
                                    "side": fb["side"],
                                    "tier": "fade_trap",
                                    "score": fb["p_model"],
                                    "p_mkt": fb["p_mkt"],
                                    "open_odds": fb["best_odds"],
                                    "best_odds": fb["best_odds"],
                                    "primary_odds": fb["best_odds"],
                                    "close_odds": fb["best_odds"],
                                    "synthetic_dc_odds": None,
                                    "factors_tanh_z": {"p_model": fb["p_model"], "p_mkt": fb["p_mkt"], "ev_pct": fb["ev_pct"]},
                                    "news_signal": {"backend": "paper_tiger_fade"},
                                },
                                now_boot_iso,
                            )
                        rec_boot["other_sport_picks_count"] = len(rec_boot.get("other_sport_picks") or [])
                        _atomic_write_json(rec_path, rec_boot)
                settle_pending_paper_bets(db_path)
                # If recommendations.json on boot is >= 4 hours old, immediately run a fresh multi-sport scan
                gen_iso_boot = str(rec_boot.get("generated_at") or "").strip()
                boot_stale = True
                if gen_iso_boot:
                    try:
                        gen_dt_b = datetime.fromisoformat(gen_iso_boot.replace("Z", "+00:00"))
                        boot_stale = ((datetime.now(timezone.utc) - gen_dt_b).total_seconds() / 3600.0) >= 4.0
                    except Exception:
                        boot_stale = True
                if boot_stale:
                    scan_upcoming_and_log_paper_bets(db_path=db_path, days_ahead=4, export_json_path=rec_path)
                    generate_dashboard_html(rec_path, db_path, dash_path, min_odds=1.10)
            except Exception:
                pass
        def _tick() -> bool:
            if _PIPELINE_STATUS.get("running") or not db_path.exists():
                return False
            if not _AUTO_POLL_LOCK.acquire(blocking=False):
                return False
            try:
                settled_n = settle_pending_paper_bets(db_path)
                vetoes = refresh_t60_starting_xi_gates(db_path)
                cfg_now = _load_webapp_settings(data_dir)
                if cfg_now.get("inplay_alerts_enabled") or any(cfg_now.get("inplay_alert_items", {}).values()):
                    notify_inplay_rebound_edges_to_discord(
                        db_path,
                        global_enabled=bool(cfg_now.get("inplay_alerts_enabled", False)),
                        item_overrides=cfg_now.get("inplay_alert_items") or {},
                    )
                if settled_n > 0:
                    notify_new_settlements_to_discord(db_path)
                notify_new_picks_to_discord(db_path)
                notify_t60_reminders_to_discord(db_path)
                ensure_daily_free_teaser_sent(db_path)
                if vetoes:
                    lines = ["🚨 **BETSCOUT — T-60m STARTING XI VETO ALERT**", ""]
                    for v in vetoes:
                        lines.append(
                            f"⛔ **{v['home']} vs {v['away']}** ({v['league'].upper()}) — "
                            f"`{v['status']}` (Attack Share: {v['attack_share']*100:.0f}%) -> Removed from active Paper-Bets!"
                        )
                    send_discord_message("\n".join(lines))
                if settled_n > 0 or vetoes:
                    if rec_path.exists():
                        try:
                            rec_obj = json.loads(rec_path.read_text(encoding="utf-8"))
                            rec_obj["paper_ledger"] = get_paper_ledger_summary(db_path)
                            _atomic_write_json(rec_path, rec_obj)
                        except Exception:
                            pass
                    generate_dashboard_html(rec_path, db_path, dash_path, min_odds=1.10)

                # Automatic Upcoming Slate Refresh: if `recommendations.json` is > 4 hours old,
                # or has no upcoming picks for today/tomorrow, automatically run a fresh 4-day incremental ingest + multi-sport scan!
                should_auto_scan = False
                if not rec_path.exists():
                    should_auto_scan = True
                else:
                    try:
                        age_hours = (time.time() - rec_path.stat().st_mtime) / 3600.0
                        if age_hours >= 4.0:
                            should_auto_scan = True
                        else:
                            rec_chk = json.loads(rec_path.read_text(encoding="utf-8"))
                            gen_iso = str(rec_chk.get("generated_at") or "").strip()
                            if gen_iso:
                                gen_dt = datetime.fromisoformat(gen_iso.replace("Z", "+00:00"))
                                gen_age_h = (datetime.now(timezone.utc) - gen_dt).total_seconds() / 3600.0
                                if gen_age_h >= 4.0:
                                    should_auto_scan = True
                    except Exception:
                        pass
                if should_auto_scan:
                    try:
                        from .universal_ingest import ingest_universal

                        ingest_universal(
                            db_path=db_path,
                            cache_dir=data_dir / "cache",
                            config_path=root_dir / "ingestion_config.json",
                            mode="days",
                            days_back=4,
                            workers=8,
                        )
                    except Exception:
                        pass
                    scan_upcoming_and_log_paper_bets(db_path=db_path, days_ahead=3, export_json_path=rec_path)
                    generate_dashboard_html(rec_path, db_path, dash_path, min_odds=1.10)

                try:
                    intelligence.daily_tick(db_path)
                except Exception as exc:
                    print(f"[intelligence] daily tick failed: {exc}", flush=True)

                # Optional Morning Daily Digest Scheduler (set DAILY_DIGEST_HOUR=9 in model/.env; default disabled unless configured)
                digest_hr_str = (os.environ.get("DAILY_DIGEST_HOUR") or "").strip()
                if digest_hr_str.isdigit():
                    now_loc = datetime.now(ZoneInfo(DEFAULT_LOCAL_TZ))
                    today_str = now_loc.strftime("%Y-%m-%d")
                    if now_loc.hour == int(digest_hr_str) and last_digest_ymd[0] != today_str:
                        last_digest_ymd[0] = today_str
                        scan_upcoming_and_log_paper_bets(db_path=db_path, days_ahead=3, export_json_path=rec_path)
                        generate_dashboard_html(rec_path, db_path, dash_path, min_odds=1.10)
                        rec_d = json.loads(rec_path.read_text(encoding="utf-8")) if rec_path.exists() else {}
                        msg_d = format_discord_digest(rec=rec_d, db_path=db_path, min_odds=1.15, day_filter="today")
                        send_discord_message(msg_d)
            except Exception:
                pass
            finally:
                _AUTO_POLL_LOCK.release()
            return True

        _AUTO_POLL_TICK[0] = _tick
        _AUTO_POLL_READY.set()
        while True:
            time.sleep(interval_sec)
            _tick()

    t = threading.Thread(target=_loop, name="vektorpulse-auto-poller", daemon=True)
    t.start()
    return t


def build_webapp_handler(root_dir: Path) -> type[BaseHTTPRequestHandler]:
    import os

    env_data_dir = (os.environ.get("BETSCOUT_DATA_DIR") or "").strip()
    data_dir = Path(env_data_dir) if env_data_dir else (root_dir / "data")
    data_dir.mkdir(parents=True, exist_ok=True)
    rec_path = data_dir / "recommendations.json"
    db_path = data_dir / "betscout.db"
    dash_path = data_dir / "dashboard.html"
    best_csv_path = data_dir / "best_bets.csv"
    best_json_path = data_dir / "best_bets.json"
    settled_csv_path = data_dir / "settled_bets.csv"

    class QuantDeskRequestHandler(BaseHTTPRequestHandler):
        def _send_json(self, payload: dict[str, Any] | list[Any], status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
            body = json.dumps(payload, indent=2).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                if extra_headers:
                    for hk, hv in extra_headers.items():
                        self.send_header(hk, hv)
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                return

        def handle_one_request(self) -> None:
            try:
                super().handle_one_request()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, OSError):
                self.close_connection = True

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-API-Key")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            min_odds = float((qs.get("min_odds") or ["1.10"])[0])
            sport = (qs.get("sport") or ["all"])[0]

            spa_dist_dir = (
                (root_dir / "app" / "dist")
                if (root_dir / "app" / "dist").is_dir()
                else (root_dir.parent / "app" / "dist")
            )
            spa_index = spa_dist_dir / "index.html"

            if parsed.path.startswith("/assets/") and spa_dist_dir.is_dir():
                rel_asset = parsed.path.lstrip("/")
                asset_path = (spa_dist_dir / rel_asset).resolve()
                if str(asset_path).startswith(str(spa_dist_dir.resolve())) and asset_path.is_file():
                    ext = asset_path.suffix.lower()
                    mime_map = {
                        ".js": "application/javascript; charset=utf-8",
                        ".css": "text/css; charset=utf-8",
                        ".svg": "image/svg+xml; charset=utf-8",
                        ".png": "image/png",
                        ".woff2": "font/woff2",
                    }
                    content_b = asset_path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", mime_map.get(ext, "application/octet-stream"))
                    self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                    self.send_header("Content-Length", str(len(content_b)))
                    self.end_headers()
                    self.wfile.write(content_b)
                    return

            docs_dir = (root_dir / "docs") if (root_dir / "docs").is_dir() else (root_dir.parent / "docs")
            if parsed.path in ("/notification-cards.html", "/docs/notification-cards.html", "/docs/png-notification-cards.html", "/cards"):
                cards_candidates = [
                    docs_dir / "notification-cards.html",
                    spa_dist_dir / "notification-cards.html",
                    spa_dist_dir / "docs" / "notification-cards.html",
                ]
                cards_f = next((p for p in cards_candidates if p.is_file()), None)
                if cards_f:
                    cb = cards_f.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Content-Length", str(len(cb)))
                    self.end_headers()
                    self.wfile.write(cb)
                    return

            if spa_index.is_file() and (
                parsed.path in ("/", "/index.html", "/app", "/docs", "/landing", "/landing.html", "/pricing", "/pricing.html")
                or parsed.path.startswith("/app/")
                or parsed.path.startswith("/match/")
            ):
                spa_bytes = spa_index.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
                self.send_header("Content-Length", str(len(spa_bytes)))
                self.end_headers()
                self.wfile.write(spa_bytes)
                return

            if parsed.path in ("/landing", "/landing.html", "/pricing", "/pricing.html"):
                from .landing import render_landing_page_html

                l_html = render_landing_page_html(db_path=db_path, rec_path=rec_path).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "public, max-age=120")
                self.send_header("Content-Length", str(len(l_html)))
                self.end_headers()
                self.wfile.write(l_html)
                return

            if parsed.path in ("/", "/index.html", "/dashboard.html"):
                req_host = (
                    self.headers.get("X-Forwarded-Host")
                    or self.headers.get("Host")
                    or ""
                ).lower()
                is_landing_domain = any(
                    d in req_host
                    for d in ("betscout-ai.com", "betscout.vip", "betscout.vop", "betscout-landing")
                ) or ((qs.get("view") or [""])[0].lower() == "landing")
                if is_landing_domain and parsed.path in ("/", "/index.html"):
                    from .landing import render_landing_page_html

                    l_html = render_landing_page_html(db_path=db_path, rec_path=rec_path).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "public, max-age=120")
                    self.send_header("Content-Length", str(len(l_html)))
                    self.end_headers()
                    self.wfile.write(l_html)
                    return

                from .monetization import get_monetization_config

                mon_cfg_g = get_monetization_config(data_dir)
                role_g, _act_g, _ = resolve_request_role(
                    db_path,
                    auth_header=self.headers.get("Authorization"),
                    api_key_header=self.headers.get("X-API-Key"),
                    query_token=(qs.get("token") or [""])[0],
                    cookie_header=self.headers.get("Cookie"),
                )
                target_dash_path = (data_dir / "dashboard_free.html") if role_g == "free" else dash_path
                generate_dashboard_html(
                    rec_path,
                    db_path,
                    target_dash_path,
                    min_odds=min_odds,
                    sport_filter=sport,
                    csv_export_path=best_csv_path if role_g != "free" else None,
                    json_export_path=best_json_path if role_g != "free" else None,
                    role=role_g,
                    free_preview_count=int(mon_cfg_g.get("free_preview_picks_count") or 0),
                    run_settle=False,
                )
                html_bytes = target_dash_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "private, no-store, must-revalidate")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.end_headers()
                self.wfile.write(html_bytes)
                return

            if parsed.path == "/manifest.webmanifest":
                manifest = {
                    "name": "BetScout — Sports Edge & Score Intelligence",
                    "short_name": "BetScout",
                    "description": "Out-of-Sample Multi-Sport Quantitative Edge, Exact-Score & Paper-Betting Intelligence",
                    "start_url": "/",
                    "scope": "/",
                    "display": "standalone",
                    "orientation": "any",
                    "background_color": "#0b0f17",
                    "theme_color": "#0f172a",
                    "categories": ["sports", "finance", "utilities"],
                    "icons": [
                        {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
                        {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
                        {"src": "/betscout-logo.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"},
                    ],
                }
                body_m = json.dumps(manifest, indent=2).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/manifest+json; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(body_m)))
                self.end_headers()
                self.wfile.write(body_m)
                return

            if parsed.path.startswith("/sport-icons/") and parsed.path.endswith(".png"):
                sp_fname = Path(parsed.path).name
                pkg_icon = Path(__file__).resolve().parent / "assets" / "sport_icons" / sp_fname
                sp_candidates = [
                    pkg_icon,
                    root_dir / "app" / "dist" / "sport-icons" / sp_fname,
                    root_dir / "app" / "public" / "sport-icons" / sp_fname,
                    root_dir.parent / "app" / "dist" / "sport-icons" / sp_fname,
                    root_dir.parent / "app" / "public" / "sport-icons" / sp_fname,
                ]
                sp_file = next((p for p in sp_candidates if p.is_file()), None)
                if sp_file:
                    png_b = sp_file.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Cache-Control", "public, max-age=86400")
                    self.send_header("Content-Length", str(len(png_b)))
                    self.end_headers()
                    self.wfile.write(png_b)
                    return

            if parsed.path in ("/icon-192.png", "/icon-512.png", "/apple-touch-icon.png", "/betscout-logo.png"):
                from .pick_card import render_logo_png

                sz = 192 if "192" in parsed.path else (180 if "apple" in parsed.path else 512)
                logo_candidates = [
                    root_dir / "app" / "dist" / "betscout-logo.png",
                    root_dir / "app" / "public" / "betscout-logo.png",
                    root_dir.parent / "app" / "dist" / "betscout-logo.png",
                    root_dir.parent / "app" / "public" / "betscout-logo.png",
                    root_dir / "betscout-logo.png",
                    root_dir.parent / "betscout-logo.png",
                ]
                logo_file = next((p for p in logo_candidates if p.exists()), logo_candidates[0])
                png_bytes = logo_file.read_bytes() if (sz == 512 and logo_file.exists()) else render_logo_png(size=sz)
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Cache-Control", "public, max-age=86400")
                self.send_header("Content-Length", str(len(png_bytes)))
                self.end_headers()
                self.wfile.write(png_bytes)
                return

            if parsed.path in ("/betscout-logo.svg", "/favicon.svg"):
                svg_candidates = [
                    root_dir / "app" / "dist" / "betscout-logo.svg",
                    root_dir / "app" / "public" / "betscout-logo.svg",
                    root_dir.parent / "app" / "dist" / "betscout-logo.svg",
                    root_dir.parent / "app" / "public" / "betscout-logo.svg",
                    root_dir / "betscout-logo.svg",
                    root_dir.parent / "betscout-logo.svg",
                ]
                svg_file = next((p for p in svg_candidates if p.exists()), svg_candidates[0])
                svg_bytes = svg_file.read_bytes() if svg_file.exists() else b"<svg xmlns='http://www.w3.org/2000/svg'/>"
                self.send_response(200)
                self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(svg_bytes)))
                self.end_headers()
                self.wfile.write(svg_bytes)
                return

            if parsed.path == "/api/version":
                pkg_dir = Path(__file__).resolve().parent
                code_files = [
                    pkg_dir / "dashboard.py",
                    pkg_dir / "webapp.py",
                    pkg_dir / "paper_bet.py",
                    pkg_dir / "sport_models.py",
                ]
                code_mtime = max((int(p.stat().st_mtime) for p in code_files if p.exists()), default=0)
                rec_gen = ""
                if rec_path.exists():
                    try:
                        rec_gen = str(json.loads(rec_path.read_text(encoding="utf-8")).get("generated_at") or "")
                    except Exception:
                        rec_gen = ""
                build_hash = f"0.4.1-{code_mtime}-{rec_gen}"
                self._send_json({
                    "ok": True,
                    "version": "0.4.1",
                    "build_id": build_hash,
                    "generated_at": rec_gen,
                    "updated_epoch": code_mtime,
                })
                return

            if parsed.path == "/sw.js":
                sw_ver = "betscout-pwa-v0.4.1"
                sw_js = f"""const CACHE_NAME = '{sw_ver}';
const SHELL_ASSETS = ['/manifest.webmanifest', '/icon-192.png', '/icon-512.png', '/betscout-logo.svg'];

self.addEventListener('install', (event) => {{
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS)).catch(() => {{}})
  );
}});

self.addEventListener('activate', (event) => {{
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(
      keys.filter((k) => k !== CACHE_NAME && k.startsWith('betscout-pwa-')).map((k) => caches.delete(k))
    )).then(() => self.clients.claim())
  );
}});

self.addEventListener('message', (event) => {{
  if (event.data && event.data.type === 'SKIP_WAITING') {{
    self.skipWaiting();
  }}
}});

self.addEventListener('fetch', (event) => {{
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.pathname.startsWith('/api/') || url.pathname === '/' || url.pathname === '/index.html' || url.pathname === '/dashboard.html') return;
  event.respondWith(
    caches.match(req).then((cached) => {{
      const netFetch = fetch(req).then((resp) => {{
        const clone = resp.clone();
        caches.open(CACHE_NAME).then((c) => c.put(req, clone)).catch(() => {{}});
        return resp;
      }}).catch(() => cached);
      return cached || netFetch;
    }})
  );
}});
"""
                sw_bytes = sw_js.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/javascript; charset=utf-8")
                self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
                self.send_header("Service-Worker-Allowed", "/")
                self.send_header("Content-Length", str(len(sw_bytes)))
                self.end_headers()
                self.wfile.write(sw_bytes)
                return

            if parsed.path in ("/api/docs", "/api/v1/docs", "/mcp/docs"):
                from .monetization import build_swagger_ui_html

                swagger_b = build_swagger_ui_html().encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "public, max-age=300")
                self.send_header("Content-Length", str(len(swagger_b)))
                self.end_headers()
                self.wfile.write(swagger_b)
                return

            if parsed.path in ("/api/openapi.json", "/api/v1/openapi.json"):
                from .monetization import build_openapi_v1_spec

                self._send_json(build_openapi_v1_spec())
                return

            if parsed.path.startswith("/api/v1/"):
                from .monetization import validate_and_meter_api_key
                from .paper_bet import build_recommended_2leg_doubles

                raw_k = self.headers.get("X-API-Key") or (qs.get("api_key") or [""])[0]
                if not raw_k and self.headers.get("Authorization", "").lower().startswith("bearer "):
                    raw_k = self.headers.get("Authorization", "")[7:].strip()

                req_tier = "starter" if parsed.path in ("/api/v1/picks", "/api/v1/ledger") else "pro"
                ok_k, k_info, rl_headers, http_st = validate_and_meter_api_key(db_path, raw_k, required_tier=req_tier)
                if not ok_k:
                    self._send_json(k_info, status=http_st, extra_headers=rl_headers)
                    return

                snap_v1 = _build_live_snapshot(rec_path, db_path, min_odds=min_odds, sport=sport, run_settle=False, role="pro")
                if parsed.path == "/api/v1/picks":
                    mkt_f = ((qs.get("market_filter") or qs.get("market") or ["all"])[0]).strip().lower()
                    raw_picks_v1 = snap_v1["best_bets"]
                    if mkt_f != "all":
                        def _v1_mkt_ok(b: dict[str, Any]) -> bool:
                            mt = str(b.get("market_type") or "").upper()
                            tr = str(b.get("tier") or "").lower()
                            is_sec = bool(mt) or tr in ("dc_shield", "dnb_shield", "set_shield", "totals_over", "totals_under", "straight_sets")
                            if mkt_f == "moneyline":
                                return not is_sec
                            if mkt_f == "secondary":
                                return is_sec
                            if mkt_f == "shield":
                                return tr in ("dc_shield", "dnb_shield", "set_shield") or mt.startswith(("DC_", "DNB_", "SET_HANDICAP"))
                            if mkt_f == "totals":
                                return tr in ("totals_over", "totals_under", "straight_sets") or mt.startswith(("OVER_", "UNDER_", "SETS_"))
                            return True
                        raw_picks_v1 = [b for b in raw_picks_v1 if _v1_mkt_ok(b)]
                    self._send_json(
                        {
                            "ok": True,
                            "plan_tier": k_info.get("plan_tier"),
                            "generated_at": snap_v1.get("generated_at"),
                            "market_filter": mkt_f,
                            "count": len(raw_picks_v1),
                            "picks": raw_picks_v1,
                        },
                        extra_headers=rl_headers,
                    )
                    return
                if parsed.path == "/api/v1/ledger":
                    self._send_json(
                        {
                            "ok": True,
                            "plan_tier": k_info.get("plan_tier"),
                            "ledger": snap_v1["paper_ledger"],
                        },
                        extra_headers=rl_headers,
                    )
                    return
                if parsed.path == "/api/v1/dutching":
                    dutch_items = [
                        {
                            "match": b["match"],
                            "sport_cat": b["sport_cat"],
                            "competition": b["competition"],
                            "kickoff": b["date"],
                            "main_pick": b["pick_name"],
                            "main_win_prob": b["win_prob"],
                            "exact_score_summary": b["exact_score_pick"],
                            "score_cluster_items": b.get("score_cluster_items") or [],
                        }
                        for b in snap_v1["best_bets"]
                        if b.get("score_cluster_items")
                    ]
                    self._send_json({"ok": True, "count": len(dutch_items), "dutching_matrices": dutch_items}, extra_headers=rl_headers)
                    return
                if parsed.path == "/api/v1/combos":
                    combos_v1 = build_recommended_2leg_doubles(
                        snap_v1.get("qualifying_picks") or [],
                        snap_v1.get("tennis_picks") or [],
                        snap_v1.get("other_sport_picks") or [],
                        max_doubles=8,
                    )
                    self._send_json({"ok": True, "count": len(combos_v1), "combos": combos_v1}, extra_headers=rl_headers)
                    return
                if parsed.path == "/api/v1/mispriced":
                    mis_v1 = [b for b in snap_v1["best_bets"] if b.get("is_mispriced")]
                    self._send_json({"ok": True, "count": len(mis_v1), "mispriced_edges": mis_v1}, extra_headers=rl_headers)
                    return
                if parsed.path == "/api/v1/analyze":
                    q_v1 = (qs.get("q") or [""])[0]
                    res_v1 = _analyze_live_matchup(db_path, rec_path, q_v1)
                    self._send_json(res_v1, status=(200 if res_v1.get("ok") else 400), extra_headers=rl_headers)
                    return
                if parsed.path in ("/api/v1/deep-stats", "/api/v1/funstats"):
                    from .funstats import lookup_funstats_match_intel, lookup_funstats_team_intel

                    home_fs = (qs.get("home") or [""])[0].strip()
                    away_fs = (qs.get("away") or [""])[0].strip()
                    team_fs = (qs.get("team") or qs.get("q") or [""])[0].strip()
                    lg_fs = (qs.get("league") or [""])[0].strip() or None
                    if home_fs and away_fs:
                        intel = lookup_funstats_match_intel(home_fs, away_fs, league_hint=lg_fs)
                        self._send_json({"ok": bool(intel), "deep_stats": intel}, extra_headers=rl_headers)
                        return
                    if " vs " in team_fs.lower():
                        p1, p2 = [x.strip() for x in re.split(r"\s+vs\s+", team_fs, maxsplit=1, flags=re.IGNORECASE)]
                        intel = lookup_funstats_match_intel(p1, p2, league_hint=lg_fs)
                        self._send_json({"ok": bool(intel), "deep_stats": intel}, extra_headers=rl_headers)
                        return
                    if team_fs:
                        t_intel = lookup_funstats_team_intel(team_fs, league_hint=lg_fs)
                        self._send_json({"ok": bool(t_intel), "deep_team_stats": t_intel}, extra_headers=rl_headers)
                        return
                    self._send_json({"ok": False, "error": "Provide ?home=...&away=... or ?team=..."}, status=400, extra_headers=rl_headers)
                    return
                self._send_json({"ok": False, "error": "Unknown /api/v1 endpoint"}, status=404, extra_headers=rl_headers)
                return

            if parsed.path in ("/api/data", "/api/snapshot"):
                from .funstats import get_funstats_cache_stats
                from .monetization import get_monetization_config, list_api_keys, list_subscriber_webhooks, list_subscribers
                from .sportradar_statshub import get_gismo_cache_stats

                fb_cfg_d = get_firebase_auth_config()
                mon_cfg_d = get_monetization_config(data_dir)
                role_d, act_d, _ = resolve_request_role(
                    db_path,
                    auth_header=self.headers.get("Authorization"),
                    api_key_header=self.headers.get("X-API-Key"),
                    query_token=(qs.get("token") or [""])[0],
                    cookie_header=self.headers.get("Cookie"),
                )
                is_admin_d = role_d == "admin"
                snap = _build_live_snapshot(rec_path, db_path, min_odds=min_odds, sport=sport, run_settle=False, role=role_d)
                snap["auth"] = {
                    "enabled": fb_cfg_d["enabled"],
                    "api_key": fb_cfg_d["api_key"],
                    "project_id": fb_cfg_d["project_id"],
                    "auth_domain": fb_cfg_d["auth_domain"],
                    "role": role_d,
                    "is_admin": is_admin_d,
                    "is_pro": role_d in ("admin", "pro"),
                    "actor": act_d,
                }
                snap["monetization"] = {
                    **mon_cfg_d,
                    "api_keys": list_api_keys(db_path) if is_admin_d else [],
                    "subscribers": list_subscribers(db_path) if is_admin_d else [],
                    "subscriber_webhooks": list_subscriber_webhooks(db_path, active_only=False) if is_admin_d else [],
                }
                snap["gismo_cache"] = get_gismo_cache_stats()
                snap["deep_stats_cache"] = get_funstats_cache_stats()
                self._send_json(snap)
                return

            if parsed.path in ("/api/deep-stats", "/api/funstats"):
                from .funstats import lookup_funstats_match_intel, lookup_funstats_team_intel

                home_fs = (qs.get("home") or [""])[0].strip()
                away_fs = (qs.get("away") or [""])[0].strip()
                team_fs = (qs.get("team") or qs.get("q") or [""])[0].strip()
                lg_fs = (qs.get("league") or [""])[0].strip() or None
                if home_fs and away_fs:
                    intel = lookup_funstats_match_intel(home_fs, away_fs, league_hint=lg_fs)
                    self._send_json({"ok": bool(intel), "deep_stats": intel})
                    return
                if " vs " in team_fs.lower():
                    p1, p2 = [x.strip() for x in re.split(r"\s+vs\s+", team_fs, maxsplit=1, flags=re.IGNORECASE)]
                    intel = lookup_funstats_match_intel(p1, p2, league_hint=lg_fs)
                    self._send_json({"ok": bool(intel), "deep_stats": intel})
                    return
                if team_fs:
                    t_intel = lookup_funstats_team_intel(team_fs, league_hint=lg_fs)
                    self._send_json({"ok": bool(t_intel), "deep_team_stats": t_intel})
                    return
                self._send_json({"ok": False, "error": "Provide ?home=...&away=... or ?team=..."}, status=400)
                return

            if parsed.path == "/api/matchup":
                home_q = (qs.get("home") or [""])[0]
                away_q = (qs.get("away") or [""])[0]
                lg_q = (qs.get("league") or [""])[0]
                self._send_json(_lookup_matchup_detail(db_path, rec_path, home_q, away_q, lg_q))
                return

            if parsed.path == "/api/match-center":
                mid_q = (qs.get("matchId") or qs.get("match_id") or [""])[0]
                home_mc = (qs.get("home") or [""])[0]
                away_mc = (qs.get("away") or [""])[0]
                lg_mc = (qs.get("league") or qs.get("sport") or [""])[0]
                self._send_json(
                    _build_match_center_dossier_payload(
                        db_path, rec_path, match_id=mid_q or None, home=home_mc, away=away_mc, league=lg_mc
                    )
                )
                return

            if parsed.path in ("/api/analyze-live", "/api/analyze-entity"):
                q_str = (qs.get("q") or [""])[0]
                mode_a = (qs.get("mode") or [""])[0].strip().lower()
                if parsed.path == "/api/analyze-entity" or mode_a == "entity":
                    self._send_json(_analyze_single_entity(db_path, rec_path, q_str))
                else:
                    self._send_json(_analyze_live_matchup(db_path, rec_path, q_str))
                return

            if parsed.path == "/api/pick-card.png":
                from .pick_card import render_digest_slate_png, render_pick_card_png

                mode_q = (qs.get("mode") or ["single"])[0]
                if mode_q == "slate":
                    rec_d = json.loads(rec_path.read_text(encoding="utf-8")) if rec_path.exists() else {}
                    b_list = build_best_bets_summary(rec_d, min_odds=min_odds, sport_filter=sport)
                    png_data = render_digest_slate_png(b_list[:10])
                else:
                    match_q = (qs.get("match") or [""])[0]
                    rec_d = json.loads(rec_path.read_text(encoding="utf-8")) if rec_path.exists() else {}
                    b_list = build_best_bets_summary(rec_d, min_odds=1.01, sport_filter="all")
                    found_b = next((x for x in b_list if x.get("match") == match_q), None)
                    p_payload = dict(found_b) if found_b else {}
                    for k in ("match", "pick", "pick_name", "odds_display", "date_local", "sport_cat", "competition", "tier", "exact_score_pick"):
                        if qs.get(k):
                            p_payload[k] = qs[k][0]
                    if qs.get("win_prob"):
                        try:
                            p_payload["win_prob"] = float(qs["win_prob"][0])
                        except Exception:
                            pass
                    if qs.get("odds"):
                        try:
                            p_payload["odds"] = float(qs["odds"][0])
                        except Exception:
                            pass
                    png_data = render_pick_card_png(p_payload)
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(png_data)))
                self.end_headers()
                self.wfile.write(png_data)
                return

            if parsed.path in ("/api/healthz", "/healthz", "/api/cache-stats"):
                from .funstats import get_funstats_cache_stats
                from .sportradar_statshub import get_gismo_cache_stats

                self._send_json({
                    "ok": True,
                    "status": "healthy",
                    "db_exists": db_path.exists(),
                    "data_dir": str(data_dir),
                    "firebase_auth_enabled": get_firebase_auth_config()["enabled"],
                    "gismo_cache": get_gismo_cache_stats(),
                    "deep_stats_cache": get_funstats_cache_stats(),
                })
                return

            if parsed.path in ("/mcp", "/api/mcp"):
                from .mcp_server import (
                    MCP_PROMPTS_CATALOG,
                    MCP_PROTOCOL_VERSION,
                    MCP_RESOURCES_CATALOG,
                    MCP_SERVER_INFO,
                    MCP_TOOLS_CATALOG,
                )

                self._send_json({
                    "ok": True,
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "serverInfo": MCP_SERVER_INFO,
                    "transport": "streamable-http",
                    "endpoint": "/mcp",
                    "toolsCount": len(MCP_TOOLS_CATALOG),
                    "tools": MCP_TOOLS_CATALOG,
                    "promptsCount": len(MCP_PROMPTS_CATALOG),
                    "prompts": MCP_PROMPTS_CATALOG,
                    "resourcesCount": len(MCP_RESOURCES_CATALOG),
                    "resources": MCP_RESOURCES_CATALOG,
                })
                return

            if parsed.path == "/api/billing/checkout":
                from .monetization import create_stripe_checkout_session

                tier_q = (qs.get("tier") or ["tier2"])[0]
                cyc_q = (qs.get("cycle") or ["monthly"])[0]
                em_q = (qs.get("email") or [""])[0] or None
                proto = self.headers.get("X-Forwarded-Proto") or "http"
                host_h = self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "betscout.app"
                origin_url = f"{proto}://{host_h}"
                res_chk = create_stripe_checkout_session(tier=tier_q, cycle=cyc_q, customer_email=em_q, origin=origin_url)
                if res_chk.get("ok") and (qs.get("redirect") or [""])[0] in ("1", "true", "yes"):
                    self.send_response(303)
                    self.send_header("Location", str(res_chk["checkout_url"]))
                    self.end_headers()
                    return
                self._send_json(res_chk, status=(200 if res_chk.get("ok") else 400))
                return

            if parsed.path == "/api/billing/verify-session":
                from .monetization import verify_and_provision_stripe_session

                sid_q = (qs.get("session_id") or [""])[0]
                res_ver = verify_and_provision_stripe_session(db_path, sid_q)
                self._send_json(res_ver, status=(200 if res_ver.get("ok") else 400))
                return

            if parsed.path == "/api/auth/config":
                from .monetization import get_monetization_config

                fb_cfg = get_firebase_auth_config()
                mon_cfg = get_monetization_config(data_dir)
                role_c, actor_email, _ = resolve_request_role(
                    db_path,
                    auth_header=self.headers.get("Authorization"),
                    api_key_header=self.headers.get("X-API-Key"),
                    cookie_header=self.headers.get("Cookie"),
                )
                self._send_json({
                    "ok": True,
                    "enabled": fb_cfg["enabled"],
                    "api_key": fb_cfg["api_key"],
                    "project_id": fb_cfg["project_id"],
                    "auth_domain": fb_cfg["auth_domain"],
                    "role": role_c,
                    "is_admin": role_c == "admin",
                    "is_pro": role_c in ("admin", "pro"),
                    "actor": actor_email,
                    "monetization": mon_cfg,
                })
                return

            if parsed.path in ("/api/admin/ledger", "/api/admin/intelligence"):
                role_l, _, _ = resolve_request_role(
                    db_path,
                    auth_header=self.headers.get("Authorization"),
                    api_key_header=self.headers.get("X-API-Key"),
                    cookie_header=self.headers.get("Cookie"),
                )
                if role_l != "admin":
                    self._send_json({"ok": False, "error": "admin only"}, status=403)
                    return
                if parsed.path == "/api/admin/ledger":
                    self._send_json({"ok": True, **ledger.ledger_report(db_path)})
                else:
                    refresh = (qs.get("refresh") or ["0"])[0] == "1"
                    self._send_json({"ok": True, **intelligence.latest_report(db_path, refresh=refresh)})
                return

            if parsed.path in ("/api/telegram/status", "/api/social/status", "/api/discord/status", "/api/settings"):
                from .monetization import get_monetization_config, list_api_keys, list_subscriber_webhooks, list_subscribers

                cfg_s = _load_webapp_settings(data_dir)
                fb_cfg = get_firebase_auth_config()
                mon_cfg = get_monetization_config(data_dir)
                role_s, actor_email, _ = resolve_request_role(
                    db_path,
                    auth_header=self.headers.get("Authorization"),
                    api_key_header=self.headers.get("X-API-Key"),
                    cookie_header=self.headers.get("Cookie"),
                )
                is_admin = role_s == "admin"
                self._send_json({
                    "ok": True,
                    "discord": get_discord_env_config(custom_sport_webhooks=cfg_s.get("sport_webhooks")),
                    "telegram": get_telegram_env_config(custom_sport_chats=cfg_s.get("telegram_sport_chats")),
                    "settings": cfg_s,
                    "inplay_alerts_enabled": bool(cfg_s.get("inplay_alerts_enabled", False)),
                    "inplay_alert_items": cfg_s.get("inplay_alert_items") or {},
                    "auth": {
                        "enabled": fb_cfg["enabled"],
                        "api_key": fb_cfg["api_key"],
                        "project_id": fb_cfg["project_id"],
                        "auth_domain": fb_cfg["auth_domain"],
                        "role": role_s,
                        "is_admin": is_admin,
                        "is_pro": role_s in ("admin", "pro"),
                        "actor": actor_email,
                    },
                    "monetization": {
                        **mon_cfg,
                        "api_keys": list_api_keys(db_path) if is_admin else [],
                        "subscribers": list_subscribers(db_path) if is_admin else [],
                        "subscriber_webhooks": list_subscriber_webhooks(db_path, active_only=False) if is_admin else [],
                    },
                })
                return

            if parsed.path == "/api/stream":
                role_st, _act_st, _ = resolve_request_role(
                    db_path,
                    auth_header=self.headers.get("Authorization"),
                    api_key_header=self.headers.get("X-API-Key"),
                    query_token=(qs.get("token") or [""])[0],
                    cookie_header=self.headers.get("Cookie"),
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                try:
                    tick_idx = 0
                    while True:
                        if tick_idx % 1 == 0:
                            try:
                                _refresh_inplay_timelinedelta(db_path)
                            except Exception:
                                pass
                        snap = _build_live_snapshot(
                            rec_path,
                            db_path,
                            min_odds=min_odds,
                            sport=sport,
                            run_settle=False,
                            role=role_st,
                        )
                        msg = f"event: update\ndata: {json.dumps(snap)}\n\n"
                        self.wfile.write(msg.encode("utf-8"))
                        self.wfile.flush()
                        tick_idx += 1
                        time.sleep(6)
                except (BrokenPipeError, ConnectionResetError, Exception):
                    return

            if parsed.path == "/api/best-bets.csv":
                if not best_csv_path.exists():
                    generate_dashboard_html(rec_path, db_path, dash_path, min_odds=min_odds, csv_export_path=best_csv_path)
                data = best_csv_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="best_bets.csv"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            if parsed.path == "/api/settled.csv" and settled_csv_path.exists():
                data = settled_csv_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="settled_bets.csv"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            self._send_json({"error": "Not found"}, status=404)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length") or "0")
            raw_bytes = self.rfile.read(length) if length > 0 else b"{}"
            raw_body = raw_bytes.decode("utf-8", errors="replace")

            if parsed.path in ("/mcp", "/api/mcp"):
                from .mcp_server import handle_mcp_jsonrpc_request

                try:
                    rpc_payload = json.loads(raw_body) if raw_body.strip() else {}
                except json.JSONDecodeError:
                    self._send_json(
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {"code": -32700, "message": "Parse error: invalid JSON payload."},
                        },
                        status=400,
                    )
                    return

                rpc_resp = handle_mcp_jsonrpc_request(
                    rpc_payload,
                    db_path=db_path,
                    rec_path=rec_path,
                    api_key=self.headers.get("X-API-Key"),
                    auth_header=self.headers.get("Authorization"),
                )
                if rpc_resp is None:
                    self.send_response(202)
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    return
                self._send_json(rpc_resp, status=200)
                return

            # Stripe Billing Webhook & Public Checkout Session Creation
            if parsed.path == "/api/billing/webhook":
                from .monetization import handle_stripe_webhook_event

                res_wh = handle_stripe_webhook_event(db_path, raw_bytes, self.headers.get("Stripe-Signature"))
                self._send_json(res_wh, status=(200 if res_wh.get("ok") else 400))
                return

            if parsed.path == "/api/billing/checkout":
                from .monetization import create_stripe_checkout_session

                try:
                    chk_body = json.loads(raw_body) if raw_body.strip() else {}
                except Exception:
                    chk_body = {}
                proto = self.headers.get("X-Forwarded-Proto") or "http"
                host_h = self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "betscout.app"
                origin_url = str(chk_body.get("origin") or f"{proto}://{host_h}")
                res_chk = create_stripe_checkout_session(
                    tier=str(chk_body.get("tier") or "tier2"),
                    cycle=str(chk_body.get("cycle") or "monthly"),
                    customer_email=str(chk_body.get("email") or "").strip() or None,
                    origin=origin_url,
                )
                self._send_json(res_chk, status=(200 if res_chk.get("ok") else 400))
                return

            is_authorized, _actor, auth_err = verify_admin_request_auth(self.headers.get("Authorization"), db_path=db_path)
            if not is_authorized:
                self._send_json({"ok": False, "error": auth_err, "auth_required": True}, status=403)
                return

            try:
                body = json.loads(raw_body) if raw_body.strip() else {}
            except Exception:
                body = {}

            if parsed.path.startswith("/api/admin/"):
                from .monetization import (
                    add_subscriber_webhook,
                    create_api_key,
                    list_api_keys,
                    list_subscriber_webhooks,
                    list_subscribers,
                    revoke_api_key,
                    upsert_subscriber,
                )

                if parsed.path == "/api/admin/apikeys":
                    act = str(body.get("action") or "create")
                    if act == "revoke":
                        ok_rev = revoke_api_key(db_path, str(body.get("key_id") or ""))
                        self._send_json({"ok": ok_rev, "api_keys": list_api_keys(db_path)})
                    else:
                        created = create_api_key(
                            db_path,
                            owner_email=str(body.get("email") or "client@betscout.app"),
                            plan_tier=str(body.get("tier") or "pro"),
                            label=str(body.get("label") or ""),
                            daily_limit=int(body["daily_limit"]) if body.get("daily_limit") else None,
                        )
                        self._send_json({**created, "api_keys": list_api_keys(db_path)})
                    return
                if parsed.path == "/api/admin/subscribers":
                    sub = upsert_subscriber(
                        db_path,
                        email=str(body.get("email") or ""),
                        plan_tier=str(body.get("tier") or "pro"),
                        status=str(body.get("status") or "active"),
                    )
                    self._send_json({**sub, "subscribers": list_subscribers(db_path)})
                    return
                if parsed.path == "/api/admin/webhooks":
                    wh = add_subscriber_webhook(
                        db_path,
                        owner_email=str(body.get("email") or "syndicate@betscout.app"),
                        channel_type=str(body.get("channel_type") or "discord"),
                        target_url_or_chat=str(body.get("target") or ""),
                        sports_filter=str(body.get("sports") or "all"),
                    )
                    self._send_json({**wh, "subscriber_webhooks": list_subscriber_webhooks(db_path, active_only=False)})
                    return

            if parsed.path in ("/api/settings", "/api/settings/inplay-alerts"):
                item_k = body.get("item_key")
                if item_k:
                    saved = _save_webapp_settings(data_dir, item_key=str(item_k), item_enabled=bool(body.get("enabled", False)))
                elif parsed.path == "/api/settings":
                    saved = _save_webapp_settings(data_dir, updates=body)
                else:
                    saved = _save_webapp_settings(data_dir, inplay_alerts_enabled=bool(body.get("enabled", False)))
                self._send_json({
                    "ok": True,
                    "settings": saved,
                    "discord": get_discord_env_config(custom_sport_webhooks=saved.get("sport_webhooks")),
                    **saved,
                })
                return

            if parsed.path in ("/api/track-live", "/api/untrack-live"):
                if parsed.path == "/api/untrack-live" or body.get("action") == "untrack":
                    ev_id = str(body.get("event_id") or "")
                    lg_id = str(body.get("league") or "")
                    c_del = sqlite3.connect(db_path, timeout=10.0)
                    with ledger.reason(c_del, "user_untracked"):
                        if ev_id and lg_id:
                            c_del.execute("DELETE FROM paper_bets WHERE league = ? AND event_id = ? AND tier = 'tracked_live'", (lg_id, ev_id))
                        elif ev_id:
                            c_del.execute("DELETE FROM paper_bets WHERE event_id = ? AND tier = 'tracked_live'", (ev_id,))
                    c_del.commit()
                    c_del.close()
                    snap = _build_live_snapshot(rec_path, db_path, min_odds=1.10, sport="all", run_settle=False)
                    self._send_json({"ok": True, **snap})
                    return

                q_str = str(body.get("query") or "").strip()
                h_in = str(body.get("home") or "").strip()
                a_in = str(body.get("away") or "").strip()
                sp_in = str(body.get("sport") or "").strip()
                if q_str and not (h_in and a_in):
                    for sep in (" vs. ", " vs ", " v ", " - ", " @ ", "/"):
                        if sep in q_str.lower():
                            idx = q_str.lower().find(sep)
                            h_in = q_str[:idx].strip()
                            a_in = q_str[idx + len(sep) :].strip()
                            break
                if not h_in or not a_in:
                    self._send_json({"ok": False, "error": "Please enter 'Home vs Away' (e.g. 'Mpetshi Perricard vs Kovacevic' or 'Arsenal vs Chelsea')."}, status=400)
                    return

                from .paper_bet import _ensure_paper_table
                from .sportradar_statshub import evaluate_inplay_goal_timing_edge, fetch_live_match_timelinedelta

                res_a = _analyze_live_matchup(db_path, h_in, a_in, sport=sp_in)
                if not res_a.get("ok"):
                    self._send_json(res_a, status=400)
                    return

                sp_cat = str(res_a.get("sport") or "tennis").lower()
                h_canon = str(res_a.get("home") or h_in)
                a_canon = str(res_a.get("away") or a_in)
                lg_code = "atp" if sp_cat == "tennis" else ("eng.1" if sp_cat == "soccer" else sp_cat)
                ev_id = f"tracked_{re.sub(r'[^a-z0-9]+', '_', (h_canon + '_' + a_canon).lower()).strip('_')}"

                delta = fetch_live_match_timelinedelta(h_canon, a_canon, sport=sp_cat)
                is_live_flag = 1 if (delta and delta.get("state") == "in") else 1
                live_sc = (delta or {}).get("score_str") or ("Live Tracking" if is_live_flag else "")
                rec_mkt = (res_a.get("market_recommendations") or {}).get("moneyline") or f"{res_a.get('fav_name', h_canon)} Match Winner"
                fav_prob = float(res_a.get("fav_prob_pct") or 55.0) / 100.0
                fav_odds = float(res_a.get("fav_book_odds") or res_a.get("fav_fair_odds") or 1.80)
                now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

                mom_dict: dict[str, Any] = {
                    "signal": "TRACKED_LIVE",
                    "action": f"📌 Ad-Hoc Tracked · {res_a.get('verdict', 'Live Telemetry Active')}",
                    "score": live_sc,
                }
                if sp_cat == "soccer" and delta and delta.get("sr_season_id") and delta.get("home_uid") and delta.get("away_uid"):
                    gt_edge = evaluate_inplay_goal_timing_edge(
                        season_id=delta["sr_season_id"],
                        h_uid=delta["home_uid"],
                        a_uid=delta["away_uid"],
                        match_id=delta.get("sr_match_id"),
                        status_id=int(delta.get("status_id") or 0),
                        home_score=int(delta.get("home_score") or 0),
                        away_score=int(delta.get("away_score") or 0),
                    )
                    if gt_edge.get("badge_label"):
                        mom_dict["goal_timing_badge"] = gt_edge["badge_label"]
                        mom_dict["goal_timing_signal"] = gt_edge["signal"]

                c_ins = sqlite3.connect(db_path, timeout=10.0)
                _ensure_paper_table(c_ins)
                c_ins.execute(
                    """
                    INSERT OR REPLACE INTO paper_bets
                    (created_at, league, event_id, match_date, home, away, market_group, side,
                     prob, fair_odds, book_odds, tier, status, is_live, live_score, live_momentum_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'tracked_live', 'PENDING', ?, ?, ?)
                    """,
                    (
                        now_iso,
                        lg_code,
                        ev_id,
                        now_iso,
                        h_canon,
                        a_canon,
                        "Tracked Live",
                        rec_mkt,
                        round(fav_prob, 4),
                        round(float(res_a.get("fav_fair_odds") or 1.80), 2),
                        round(fav_odds, 2),
                        is_live_flag,
                        live_sc,
                        json.dumps(mom_dict),
                    ),
                )
                c_ins.commit()
                c_ins.close()
                snap = _build_live_snapshot(rec_path, db_path, min_odds=1.10, sport="all", run_settle=False)
                self._send_json({"ok": True, "tracked_event_id": ev_id, "analysis": res_a, **snap})
                return

            if parsed.path == "/api/tick":
                # Wait for the poller's boot phase so CPU stays allocated while this request is open.
                if not _AUTO_POLL_READY.wait(timeout=240):
                    self._send_json({"ok": True, "ran": False, "reason": "poller_booting"})
                    return
                tick_fn = _AUTO_POLL_TICK[0]
                self._send_json({"ok": True, "ran": bool(tick_fn and tick_fn())})
                return

            if parsed.path in ("/api/settle", "/api/sync", "/api/pipeline"):
                is_full_pipeline = parsed.path == "/api/pipeline" or bool(body.get("full_pipeline", False))
                rescan = is_full_pipeline or bool(body.get("rescan", False))
                min_odds = float(body.get("min_odds") or 1.10)
                if not _SYNC_EXEC_LOCK.acquire(blocking=False):
                    snap_busy = _build_live_snapshot(rec_path, db_path, min_odds=min_odds, sport="all", run_settle=False)
                    snap_busy["already_running"] = True
                    snap_busy["newly_settled"] = 0
                    snap_busy["new_ingested_count"] = 0
                    self._send_json({"ok": True, **snap_busy})
                    return
                new_ingested_count = 0
                try:
                    _PIPELINE_STATUS["running"] = True
                    if is_full_pipeline:
                        _PIPELINE_STATUS["step"] = "[1/4] Running incremental config-driven ingestion & quality check..."
                        cfg_p = (
                            (root_dir / "ingestion_config.json")
                            if (root_dir / "ingestion_config.json").exists()
                            else (root_dir / "api" / "ingestion_config.json")
                        )
                        ing_res = ingest_universal(
                            db_path=db_path,
                            cache_dir=data_dir / "cache",
                            config_path=cfg_p,
                            mode="incremental",
                        )
                        new_ingested_count = sum(ing_res.get("new_ingested", {}).values())
                    if rescan:
                        if not is_full_pipeline and (time.time() - _LAST_AUTO_INGEST_TS[0]) >= 6 * 3600:
                            _PIPELINE_STATUS["step"] = "[1/4] Refreshing completed match boxscores (last 2 days)..."
                            try:
                                from .espn import ALL_LEAGUES

                                cfg_p = (
                                    (root_dir / "ingestion_config.json")
                                    if (root_dir / "ingestion_config.json").exists()
                                    else (root_dir / "api" / "ingestion_config.json")
                                )
                                active_keys = {
                                    "eng.1", "esp.1", "ger.1", "ita.1", "fra.1",
                                    "ned.1", "por.1", "eng.2", "aut.1",
                                    "uefa.champions", "uefa.europa", "uefa.europa.conf", "uefa.nations",
                                    "atp", "wta", "nba", "nhl", "nfl", "ncaam", "ncaaw",
                                }
                                lg_objs_inc = [lg for lg in ALL_LEAGUES if lg.key in active_keys]
                                ing_inc = ingest_universal(
                                    db_path=db_path,
                                    cache_dir=data_dir / "cache",
                                    config_path=cfg_p,
                                    leagues=lg_objs_inc,
                                    mode="days",
                                    days_back=2,
                                    workers=6,
                                )
                                new_ingested_count += sum((ing_inc.get("new_ingested") or {}).values())
                                _LAST_AUTO_INGEST_TS[0] = time.time()
                            except Exception:
                                pass
                        _PIPELINE_STATUS["step"] = "[2/4] Settling paper bets & scanning upcoming fixtures across all sports..."
                        scan_upcoming_and_log_paper_bets(
                            db_path=db_path,
                            days_ahead=int(body.get("days") or 3),
                            export_json_path=rec_path,
                        )
                        newly_settled = 0
                    else:
                        _PIPELINE_STATUS["step"] = "Syncing & settling paper-betting ledger against live scores..."
                        if rec_path.exists() and db_path.exists():
                            try:
                                from .paper_bet import _upsert_paper_bet

                                rec_sync = json.loads(rec_path.read_text(encoding="utf-8"))
                                now_sync_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                                for p_s in rec_sync.get("qualifying_picks") or []:
                                    if p_s.get("action") == "PAPER_BET":
                                        suppress_ml = bool(
                                            p_s.get("suppress_primary_ml")
                                            or (
                                                float(p_s.get("best_odds") or 0.0) > 1.85
                                                and (p_s.get("secondary_opportunities") or [])
                                            )
                                        )
                                        if not suppress_ml:
                                            _upsert_paper_bet(db_path, p_s, now_sync_iso)
                                        for sec_s in (p_s.get("secondary_opportunities") or [])[:1]:
                                            sec_eid_s = f"{p_s['event_id']}::{sec_s.get('market_type')}"
                                            sec_o_s = float(sec_s.get("odds") or 0.0)
                                            if sec_o_s > 1.12:
                                                _upsert_paper_bet(
                                                    db_path,
                                                    {
                                                        **p_s,
                                                        "event_id": f"{p_s['event_id']}::{sec_s.get('market_type')}",
                                                        "side": str(sec_s.get("side") or "DC_1X"),
                                                        "tier": str(sec_s.get("tier") or "dc_shield"),
                                                        "score": float(sec_s.get("win_prob") or 0.78),
                                                        "p_mkt": float(sec_s.get("win_prob") or 0.78),
                                                        "open_odds": sec_o_s,
                                                        "best_odds": sec_o_s,
                                                        "primary_odds": float(sec_s.get("min_fair_odds") or sec_o_s),
                                                        "close_odds": sec_o_s,
                                                        "price_source": sec_s.get("price_source") or "estimated",
                                                    },
                                                    now_sync_iso,
                                                )
                                for tp_s in rec_sync.get("tennis_picks") or []:
                                    t_o_s = float(tp_s.get("best_odds") or tp_s.get("target_ev3_odds") or 0.0)
                                    if tp_s.get("win_prob", 0.0) >= 0.70 and t_o_s > 1.10:
                                        t_side_s = "H" if tp_s["pick"] == tp_s["player_1"] else "A"
                                        _upsert_paper_bet(
                                            db_path,
                                            {
                                                "league": tp_s["tour"].lower(),
                                                "event_id": tp_s["event_id"],
                                                "kickoff": tp_s["kickoff"],
                                                "time_valid": tp_s.get("time_valid", True),
                                                "competition_logo": tp_s.get("competition_logo"),
                                                "home": tp_s["player_1"],
                                                "away": tp_s["player_2"],
                                                "home_logo": tp_s.get("home_logo") or tp_s.get("home_flag"),
                                                "away_logo": tp_s.get("away_logo") or tp_s.get("away_flag"),
                                                "side": t_side_s,
                                                "tier": tp_s.get("tier") or "banker_70pct",
                                                "score": tp_s["win_prob"],
                                                "p_mkt": tp_s["win_prob"],
                                                "open_odds": float(tp_s.get("open_odds") or t_o_s),
                                                "best_odds": t_o_s,
                                                "primary_odds": tp_s.get("min_fair_odds") or t_o_s,
                                                "close_odds": t_o_s,
                                                "synthetic_dc_odds": None,
                                                "exact_score_pred": None,
                                                "factors_tanh_z": tp_s.get("factors") or {},
                                                "news_signal": {"backend": "tennis_surface_game_model"},
                                            },
                                            now_sync_iso,
                                        )
                                        for sec_t in (tp_s.get("secondary_opportunities") or [])[:1]:
                                            sec_to = float(sec_t.get("odds") or 0.0)
                                            if sec_to > 1.12:
                                                _upsert_paper_bet(
                                                    db_path,
                                                    {
                                                        "league": tp_s["tour"].lower(),
                                                        "event_id": f"{tp_s['event_id']}::{sec_t.get('market_type')}",
                                                        "kickoff": tp_s["kickoff"],
                                                        "time_valid": tp_s.get("time_valid", True),
                                                        "competition_logo": tp_s.get("competition_logo"),
                                                        "home": tp_s["player_1"],
                                                        "away": tp_s["player_2"],
                                                        "home_logo": tp_s.get("home_logo") or tp_s.get("home_flag"),
                                                        "away_logo": tp_s.get("away_logo") or tp_s.get("away_flag"),
                                                        "side": str(sec_t.get("side") or f"PLUS15_{t_side_s}"),
                                                        "tier": str(sec_t.get("tier") or "set_shield"),
                                                        "score": float(sec_t.get("win_prob") or 0.85),
                                                        "p_mkt": float(sec_t.get("win_prob") or 0.85),
                                                        "open_odds": sec_to,
                                                        "best_odds": sec_to,
                                                        "primary_odds": float(sec_t.get("min_fair_odds") or sec_to),
                                                        "close_odds": sec_to,
                                                        "synthetic_dc_odds": None,
                                                        "exact_score_pred": None,
                                                        "factors_tanh_z": tp_s.get("factors") or {},
                                                        "news_signal": {"backend": "tennis_secondary_market"},
                                                    },
                                                    now_sync_iso,
                                                )
                            except Exception:
                                pass
                        newly_settled = settle_pending_paper_bets(db_path)
                        try:
                            xi_vetoes = refresh_t60_starting_xi_gates(db_path)
                            if xi_vetoes:
                                xi_lines = ["🚨 **BETSCOUT — T-60m STARTING XI VETO ALERT**", ""]
                                for v in xi_vetoes:
                                    xi_lines.append(
                                        f"⛔ **{v['home']} vs {v['away']}** ({v['league'].upper()}) — "
                                        f"`{v['status']}` (Attack Share: {v['attack_share']*100:.0f}%) -> Removed from active Paper-Bets!"
                                    )
                                send_discord_message("\n".join(xi_lines))
                        except Exception:
                            pass
                        # Persist updated paper_ledger into recommendations.json so settled matches are immediately excluded from active slates
                        if rec_path.exists():
                            try:
                                rec_obj = json.loads(rec_path.read_text(encoding="utf-8"))
                                rec_obj["paper_ledger"] = get_paper_ledger_summary(db_path)
                                _atomic_write_json(rec_path, rec_obj)
                            except Exception:
                                pass

                    _PIPELINE_STATUS["step"] = "[3/4] Sending Discord settlement, new pick & T-60m reminder alerts & regenerating dashboard..."
                    notify_new_settlements_to_discord(db_path)
                    notify_new_picks_to_discord(db_path)
                    notify_t60_reminders_to_discord(db_path)
                    ensure_daily_free_teaser_sent(db_path)
                    generate_dashboard_html(
                        rec_path,
                        db_path,
                        dash_path,
                        min_odds=min_odds,
                        csv_export_path=best_csv_path,
                        json_export_path=best_json_path,
                        run_settle=False,
                    )
                    _atomic_flush_to_gcs(data_dir, db_path)
                finally:
                    _PIPELINE_STATUS["running"] = False
                    _PIPELINE_STATUS["step"] = "Idle"
                    _SYNC_EXEC_LOCK.release()

                snap = _build_live_snapshot(rec_path, db_path, min_odds=min_odds, sport="all", run_settle=False)
                snap["newly_settled"] = newly_settled
                snap["new_ingested_count"] = new_ingested_count
                self._send_json({"ok": True, **snap})
                return

            if parsed.path == "/api/daily-digest":
                import os
                import shutil
                from .pick_card import render_digest_slate_png
                from .telegram_bot import resolve_discord_webhook_for_sport, send_free_teaser_to_discord

                min_odds_d = float(body.get("min_odds") or 1.15)
                days_d = int(body.get("days") or 3)
                day_f_d = str(body.get("day") or "today")
                dry_run_d = bool(body.get("dry_run", False))
                try:
                    _PIPELINE_STATUS["running"] = True
                    _PIPELINE_STATUS["step"] = "[1/4] Settling overnight paper bets..."
                    settle_pending_paper_bets(db_path)
                    notify_new_settlements_to_discord(db_path, dry_run=dry_run_d)
                    if not rec_path.exists() or bool(body.get("force_rescan", False)):
                        scan_upcoming_and_log_paper_bets(
                            db_path=db_path,
                            days_ahead=days_d,
                            export_json_path=rec_path,
                        )
                    elif db_path.exists():
                        try:
                            rec_obj = json.loads(rec_path.read_text(encoding="utf-8"))
                            rec_obj["paper_ledger"] = get_paper_ledger_summary(db_path)
                            _atomic_write_json(rec_path, rec_obj)
                        except Exception:
                            pass
                    _PIPELINE_STATUS["step"] = "[2/4] Regenerating dashboard & flushing state to persistent storage..."
                    generate_dashboard_html(
                        rec_path,
                        db_path,
                        dash_path,
                        min_odds=1.10,
                        csv_export_path=best_csv_path,
                        json_export_path=best_json_path,
                        run_settle=False,
                    )

                    _PIPELINE_STATUS["step"] = "[3/4] Broadcasting Morning Daily Digest & Free Teaser to Discord & Telegram..."
                    cfg_d = _load_webapp_settings(data_dir)
                    rec = json.loads(rec_path.read_text(encoding="utf-8")) if rec_path.exists() else {}
                    msg_disc = format_discord_digest(
                        rec=rec,
                        db_path=db_path,
                        min_odds=min_odds_d,
                        sport_filter="all",
                        day_filter=day_f_d,
                        max_picks=12,
                    )
                    b_slate = build_best_bets_summary(rec, min_odds=min_odds_d, sport_filter="all")
                    slate_png = render_digest_slate_png(b_slate[:10]) if b_slate else None
                    disc_res = send_discord_message(
                        text=msg_disc,
                        dry_run=dry_run_d,
                        sport="all",
                        custom_sport_webhooks=cfg_d.get("sport_webhooks"),
                        image_bytes=slate_png,
                    )
                    teaser_res = send_free_teaser_to_discord(rec=rec, db_path=db_path, dry_run=dry_run_d)
                    # Mark active PENDING picks as notified so notify_new_picks_to_discord does not duplicate the morning slate
                    if not dry_run_d and disc_res.get("ok") and db_path.exists():
                        try:
                            c_mk = sqlite3.connect(db_path, timeout=15.0)
                            cols_mk = {r[1] for r in c_mk.execute("PRAGMA table_info(paper_bets)").fetchall()}
                            if "pick_notified_at" not in cols_mk:
                                c_mk.execute("ALTER TABLE paper_bets ADD COLUMN pick_notified_at TEXT")
                            now_mk = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                            c_mk.execute("UPDATE paper_bets SET pick_notified_at = ? WHERE status = 'PENDING' AND pick_notified_at IS NULL", (now_mk,))
                            c_mk.commit()
                            c_mk.close()
                        except Exception:
                            pass
                    _atomic_flush_to_gcs(data_dir, db_path)

                    # Route per-sport morning digests to dedicated sport webhooks
                    global_wh = resolve_discord_webhook_for_sport(None, custom_sport_webhooks=cfg_d.get("sport_webhooks"))
                    sport_sent = 0
                    for sp_cat_k in ("soccer", "tennis", "basketball", "volleyball", "hockey", "football", "baseball", "handball", "darts", "table_tennis", "curling"):
                        sp_wh = resolve_discord_webhook_for_sport(sp_cat_k, custom_sport_webhooks=cfg_d.get("sport_webhooks"))
                        if sp_wh and sp_wh != global_wh:
                            sp_bets = build_best_bets_summary(rec, min_odds=min_odds_d, sport_filter=sp_cat_k)
                            if sp_bets:
                                sp_msg = format_discord_digest(
                                    rec=rec,
                                    db_path=db_path,
                                    min_odds=min_odds_d,
                                    sport_filter=sp_cat_k,
                                    day_filter=day_f_d,
                                    max_picks=12,
                                    include_settled=False,
                                )
                                sp_img = render_digest_slate_png(sp_bets[:10], title=f"{sp_cat_k.upper()} HIGH-CONVICTION PICKS")
                                send_discord_message(
                                    text=sp_msg,
                                    webhook_url=sp_wh,
                                    dry_run=dry_run_d,
                                    image_bytes=sp_img,
                                    also_send_to_global=False,
                                )
                                sport_sent += 1

                    # Also broadcast to Telegram (global + per-sport channels) if configured
                    from .telegram_bot import resolve_telegram_chat_for_sport

                    tg_cfg = get_telegram_env_config(custom_sport_chats=cfg_d.get("telegram_sport_chats"))
                    tg_res = {"ok": False, "skipped": True}
                    if tg_cfg.get("configured"):
                        msg_tg = format_telegram_digest(
                            rec=rec,
                            db_path=db_path,
                            min_odds=min_odds_d,
                            sport_filter="all",
                            day_filter=day_f_d,
                            max_picks=12,
                        )
                        tg_res = send_telegram_message(
                            text=msg_tg,
                            dry_run=dry_run_d,
                            sport="all",
                            custom_sport_chats=cfg_d.get("telegram_sport_chats"),
                            image_bytes=slate_png,
                        )
                        global_tg = resolve_telegram_chat_for_sport(None, custom_sport_chats=cfg_d.get("telegram_sport_chats"))
                        for sp_cat_k in ("soccer", "tennis", "basketball", "volleyball", "hockey", "football", "baseball", "handball", "darts", "table_tennis", "curling"):
                            sp_tg_chat = resolve_telegram_chat_for_sport(sp_cat_k, custom_sport_chats=cfg_d.get("telegram_sport_chats"))
                            if sp_tg_chat and sp_tg_chat != global_tg:
                                sp_bets = build_best_bets_summary(rec, min_odds=min_odds_d, sport_filter=sp_cat_k)
                                if sp_bets:
                                    sp_tg_msg = format_telegram_digest(
                                        rec=rec,
                                        db_path=db_path,
                                        min_odds=min_odds_d,
                                        sport_filter=sp_cat_k,
                                        day_filter=day_f_d,
                                        max_picks=12,
                                        include_settled=False,
                                    )
                                    sp_img = render_digest_slate_png(sp_bets[:10], title=f"{sp_cat_k.upper()} HIGH-CONVICTION PICKS")
                                    send_telegram_message(
                                        text=sp_tg_msg,
                                        chat_id=sp_tg_chat,
                                        dry_run=dry_run_d,
                                        image_bytes=sp_img,
                                        also_send_to_global=False,
                                    )
                finally:
                    _PIPELINE_STATUS["running"] = False
                    _PIPELINE_STATUS["step"] = "Idle"

                self._send_json({
                    "ok": True,
                    "active_picks_count": len(b_slate),
                    "discord_vip": disc_res,
                    "discord_free_teaser": teaser_res,
                    "sport_channels_sent": sport_sent,
                    "telegram": tg_res,
                })
                return

            if parsed.path == "/api/discord":
                from .pick_card import render_digest_slate_png, render_pick_card_png

                cfg_d = _load_webapp_settings(data_dir)
                rec = json.loads(rec_path.read_text(encoding="utf-8")) if rec_path.exists() else {}
                custom_text = (body.get("text") or "").strip()
                sp_f = str(body.get("sport") or "all")
                msg = custom_text or format_discord_digest(
                    rec=rec,
                    db_path=db_path,
                    min_odds=float(body.get("min_odds") or 1.15),
                    sport_filter=sp_f,
                    day_filter=str(body.get("day") or "today"),
                    max_picks=int(body.get("max_picks") or 12),
                )
                img_bytes: bytes | None = None
                if body.get("include_image", True):
                    try:
                        pick_card_meta = body.get("pick_card")
                        if isinstance(pick_card_meta, dict) and (pick_card_meta.get("match") or pick_card_meta.get("pick")):
                            b_all = build_best_bets_summary(rec, min_odds=1.01, sport_filter="all")
                            matched_row = next((x for x in b_all if x.get("match") == pick_card_meta.get("match")), {})
                            merged_meta = {**matched_row, **{k: v for k, v in pick_card_meta.items() if v}}
                            img_bytes = render_pick_card_png(merged_meta)
                        else:
                            b_slate = build_best_bets_summary(rec, min_odds=float(body.get("min_odds") or 1.10), sport_filter=sp_f)
                            if b_slate:
                                img_bytes = render_digest_slate_png(b_slate[:10])
                    except Exception:
                        img_bytes = None
                res = send_discord_message(
                    text=msg,
                    webhook_url=body.get("webhook_url"),
                    bot_token=body.get("bot_token"),
                    channel_id=body.get("channel_id"),
                    dry_run=bool(body.get("dry_run", False)),
                    sport=sp_f,
                    custom_sport_webhooks=cfg_d.get("sport_webhooks"),
                    image_bytes=img_bytes,
                )
                # Also route daily digest picks per sport to any dedicated sport webhooks configured in .env
                if sp_f == "all" and not body.get("webhook_url") and not body.get("pick_card"):
                    from .telegram_bot import resolve_discord_webhook_for_sport, send_free_teaser_to_discord

                    try:
                        send_free_teaser_to_discord(rec=rec, db_path=db_path, dry_run=bool(body.get("dry_run", False)))
                    except Exception:
                        pass

                    global_wh = resolve_discord_webhook_for_sport(None, custom_sport_webhooks=cfg_d.get("sport_webhooks"))
                    for sp_cat_k in ("soccer", "tennis", "basketball", "volleyball", "hockey", "football", "baseball", "handball", "darts", "table_tennis", "curling"):
                        sp_wh = resolve_discord_webhook_for_sport(sp_cat_k, custom_sport_webhooks=cfg_d.get("sport_webhooks"))
                        if sp_wh and sp_wh != global_wh:
                            sp_bets = build_best_bets_summary(rec, min_odds=float(body.get("min_odds") or 1.15), sport_filter=sp_cat_k)
                            if sp_bets:
                                sp_msg = format_discord_digest(
                                    rec=rec,
                                    db_path=db_path,
                                    min_odds=float(body.get("min_odds") or 1.15),
                                    sport_filter=sp_cat_k,
                                    day_filter=str(body.get("day") or "today"),
                                    max_picks=int(body.get("max_picks") or 12),
                                    include_settled=False,
                                )
                                sp_img = render_digest_slate_png(sp_bets[:10], title=f"{sp_cat_k.upper()} HIGH-CONVICTION PICKS") if body.get("include_image", True) else None
                                send_discord_message(
                                    text=sp_msg,
                                    webhook_url=sp_wh,
                                    dry_run=bool(body.get("dry_run", False)),
                                    image_bytes=sp_img,
                                    also_send_to_global=False,
                                )
                self._send_json({**res, "formatted_message": msg})
                return

            if parsed.path == "/api/telegram":
                from .pick_card import render_digest_slate_png, render_pick_card_png
                from .telegram_bot import resolve_telegram_chat_for_sport

                cfg_tg = _load_webapp_settings(data_dir)
                rec = json.loads(rec_path.read_text(encoding="utf-8")) if rec_path.exists() else {}
                custom_text = (body.get("text") or "").strip()
                sp_f_tg = str(body.get("sport") or "all")
                msg = custom_text or format_telegram_digest(
                    rec=rec,
                    db_path=db_path,
                    min_odds=float(body.get("min_odds") or 1.15),
                    sport_filter=sp_f_tg,
                    day_filter=str(body.get("day") or "today"),
                    max_picks=int(body.get("max_picks") or 12),
                )
                tg_img_bytes: bytes | None = None
                if body.get("include_image", True):
                    try:
                        pick_card_meta = body.get("pick_card")
                        if isinstance(pick_card_meta, dict) and (pick_card_meta.get("match") or pick_card_meta.get("pick")):
                            b_all = build_best_bets_summary(rec, min_odds=1.01, sport_filter="all")
                            matched_row = next((x for x in b_all if x.get("match") == pick_card_meta.get("match")), {})
                            merged_meta = {**matched_row, **{k: v for k, v in pick_card_meta.items() if v}}
                            tg_img_bytes = render_pick_card_png(merged_meta)
                        else:
                            b_slate = build_best_bets_summary(rec, min_odds=float(body.get("min_odds") or 1.10), sport_filter=sp_f_tg)
                            if b_slate:
                                tg_img_bytes = render_digest_slate_png(b_slate[:10])
                    except Exception:
                        tg_img_bytes = None
                res = send_telegram_message(
                    text=msg,
                    bot_token=body.get("bot_token"),
                    chat_id=body.get("chat_id"),
                    dry_run=bool(body.get("dry_run", False)),
                    sport=sp_f_tg,
                    custom_sport_chats=cfg_tg.get("telegram_sport_chats"),
                    image_bytes=tg_img_bytes,
                )
                if sp_f_tg == "all" and not body.get("chat_id") and not body.get("pick_card"):
                    global_tg = resolve_telegram_chat_for_sport(None, custom_sport_chats=cfg_tg.get("telegram_sport_chats"))
                    for sp_cat_k in ("soccer", "tennis", "basketball", "volleyball", "hockey", "football", "baseball", "handball", "darts", "table_tennis", "curling"):
                        sp_tg_chat = resolve_telegram_chat_for_sport(sp_cat_k, custom_sport_chats=cfg_tg.get("telegram_sport_chats"))
                        if sp_tg_chat and sp_tg_chat != global_tg:
                            sp_bets = build_best_bets_summary(rec, min_odds=float(body.get("min_odds") or 1.15), sport_filter=sp_cat_k)
                            if sp_bets:
                                sp_tg_msg = format_telegram_digest(
                                    rec=rec,
                                    db_path=db_path,
                                    min_odds=float(body.get("min_odds") or 1.15),
                                    sport_filter=sp_cat_k,
                                    day_filter=str(body.get("day") or "today"),
                                    max_picks=int(body.get("max_picks") or 12),
                                    include_settled=False,
                                )
                                sp_img = render_digest_slate_png(sp_bets[:10], title=f"{sp_cat_k.upper()} HIGH-CONVICTION PICKS") if body.get("include_image", True) else None
                                send_telegram_message(
                                    text=sp_tg_msg,
                                    chat_id=sp_tg_chat,
                                    dry_run=bool(body.get("dry_run", False)),
                                    image_bytes=sp_img,
                                    also_send_to_global=False,
                                )
                self._send_json({**res, "formatted_message": msg})
                return

            self._send_json({"error": "Unknown endpoint"}, status=404)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    return QuantDeskRequestHandler


class _DaemonThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        _, exc, _ = sys.exc_info()
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, OSError)):
            return
        super().handle_error(request, client_address)


def run_webapp_server(root_dir: Path, host: str = "127.0.0.1", port: int = 8090) -> None:
    import os

    env_port = (os.environ.get("PORT") or "").strip()
    if env_port.isdigit() and port == 8090:
        port = int(env_port)
    env_host = (os.environ.get("HOST") or "").strip()
    if env_host and host == "127.0.0.1":
        host = env_host
    elif env_port.isdigit() and host == "127.0.0.1":
        # In Cloud Run / container environments where PORT is injected, bind to 0.0.0.0 automatically
        host = "0.0.0.0"

    _start_background_auto_poller(root_dir, interval_sec=90)
    handler_cls = build_webapp_handler(root_dir)
    server = _DaemonThreadingHTTPServer((host, port), handler_cls)
    print(f"🚀 BetScout Web App, Auto-Poller & Social Addon running at http://{host}:{port}")
    print(f"   - Dashboard UI:       http://{host}:{port}/")
    print(f"   - Live SSE Stream:    http://{host}:{port}/api/stream")
    print(f"   - Sync & Settle API:  http://{host}:{port}/api/sync")
    print(f"   - Discord POST API:   http://{host}:{port}/api/discord")
    print(f"   - Telegram POST API:  http://{host}:{port}/api/telegram")
    print("   (Press Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n👋 Shutting down BetScout Quant Desk Web App server...")
    finally:
        server.server_close()
