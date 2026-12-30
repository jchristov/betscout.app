"""Nothing a free visitor or an unauthenticated Stripe caller does may reveal picks or grant access."""

import json
import sqlite3
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from betscout.enrich import DETAILS_SCHEMA
from betscout.ingest import SCHEMA
from betscout.monetization import (
    check_is_active_subscriber,
    create_stripe_checkout_session,
    handle_stripe_webhook_event,
    public_dossier,
    verify_and_provision_stripe_session,
)
from betscout.paper_bet import PAPER_SCHEMA, _upsert_paper_bet
from betscout.webapp import _build_live_snapshot, build_webapp_handler


def test_free_snapshot_contains_no_pick_identity(tmp_path, monkeypatch):
    monkeypatch.setenv("MONETIZATION_ENABLED", "1")
    monkeypatch.setenv("FREE_PREVIEW_PICKS_COUNT", "0")
    db = tmp_path / "betscout.db"
    with sqlite3.connect(db) as conn:
        conn.executescript(SCHEMA)
        conn.executescript(PAPER_SCHEMA)
        conn.executescript(DETAILS_SCHEMA)
    kickoff = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%MZ")
    pick = {
        "league": "eng.1", "event_id": "777001", "kickoff": kickoff, "home": "Secretford", "away": "Hiddenham",
        "side": "H", "tier": "top_10pct", "score": 0.4, "p_mkt": 0.66, "p_model": 0.71, "open_odds": 1.47,
        "best_odds": 1.47, "primary_odds": 1.47, "close_odds": 1.47, "synthetic_dc_odds": 1.12,
        "factors_tanh_z": {}, "action": "PAPER_BET",
        "secondary_opportunities": [{"market_type": "DC_1X", "pick_name": "Secretford or Draw (1X)", "side": "DC_1X",
                                     "tier": "dc_shield", "win_prob": 0.9, "odds": 1.16, "price_source": "bookmaker"}],
    }
    _upsert_paper_bet(db, pick, datetime.now(timezone.utc).isoformat())
    (tmp_path / "recommendations.json").write_text(json.dumps({"qualifying_picks": [pick]}))
    with sqlite3.connect(db) as conn:
        # A combo already lost on its first leg still has an unplayed second leg
        conn.execute(
            "INSERT INTO paper_combos (combo_id, combo_type, combo_label, kickoff, leg1_json, leg2_json, combined_prob,"
            " combined_odds, min_fair_odds, ev_pct, status, leg1_hit, pnl, logged_at, updated_at)"
            " VALUES ('c', 'T', 'T', ?, ?, ?, 0.5, 2.0, 2.0, 0, 'SETTLED', 0, -1, ?, ?)",
            (kickoff, json.dumps({"match": "Lost vs Leg", "pick": "Lost"}),
             json.dumps({"match": "Secretford vs Hiddenham", "pick": "Secretford", "event_id": "777001"}), kickoff, kickoff),
        )

    snapshot = _build_live_snapshot(tmp_path / "recommendations.json", db, role="free")

    text = json.dumps(snapshot)
    for secret in ("Secretford", "Hiddenham", "777001", "1.47", "1.16", "DC_1X"):
        assert secret not in text, secret
    assert snapshot["best_bets"] and all(b["locked_pro"] for b in snapshot["best_bets"])
    assert "Secretford" in json.dumps(_build_live_snapshot(tmp_path / "recommendations.json", db, role="admin"))


def test_routes_over_http_refuse_picks_to_anonymous(tmp_path, monkeypatch):
    monkeypatch.setenv("MONETIZATION_ENABLED", "1")
    monkeypatch.setenv("FIREBASE_AUTH_REQUIRED", "1")
    (tmp_path / "data").mkdir()
    monkeypatch.setenv("BETSCOUT_DATA_DIR", str(tmp_path / "data"))
    with sqlite3.connect(tmp_path / "data" / "betscout.db") as conn:
        conn.executescript(SCHEMA)
        conn.executescript(PAPER_SCHEMA)
        conn.executescript(DETAILS_SCHEMA)
    server = ThreadingHTTPServer(("127.0.0.1", 0), build_webapp_handler(tmp_path))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def status(path):
        try:
            with urllib.request.urlopen(base + path, timeout=20) as r:
                return r.status, r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            return e.code, ""

    try:
        for path in ("/api/best-bets.csv", "/api/pick-card.png", "/api/analyze-live?q=A+vs+B",
                     "/api/analyze-entity?q=A"):
            assert status(path)[0] == 403, path
        code, content_type = status("/api/stream")
        assert code == 200 and content_type.startswith("text/event-stream")
    finally:
        server.shutdown()
        server.server_close()


def test_public_dossier_drops_model_output():
    payload = {
        "ok": True, "win_prob_bar": {"home": 71},
        "match_info": {"match": {"status": {"name": "PENDING"}}},
        "local_detail": {"home": "A", "pick_detail": {"side": "H"}, "win_prob_bar": {}, "h2h": []},
    }
    out = public_dossier(payload)
    assert "pick_detail" not in out["local_detail"] and "win_prob_bar" not in out
    assert out["match_info"]["match"]["status"]["name"] == "Scheduled"
    assert payload["match_info"]["match"]["status"]["name"] == "PENDING"


def _event(ev_type, obj, livemode=True):
    return {"id": "evt_1", "type": ev_type, "livemode": livemode, "data": {"object": obj}}


def _post(db, event, stripe_copy):
    with patch("betscout.monetization._stripe_api_call", return_value=stripe_copy):
        return handle_stripe_webhook_event(db, json.dumps(event).encode())


def test_webhook_trusts_only_events_stripe_confirms(tmp_path, monkeypatch):
    monkeypatch.delenv("STRIPE_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("STRIPE_ALLOW_TEST_MODE", raising=False)
    db = tmp_path / "m.db"
    paid = {"customer_email": "buyer@example.com", "payment_status": "paid", "subscription": "sub_1",
            "customer": "cus_1", "metadata": {"plan_tier": "enterprise"}}
    forged = _event("checkout.session.completed", paid)

    assert _post(db, forged, {"error": {"message": "No such event"}})["ok"] is False
    assert _post(db, forged, _event("checkout.session.completed", paid, livemode=False))["action"] == "ignored_test_mode"
    assert check_is_active_subscriber(db, "buyer@example.com")[0] is False

    result = _post(db, forged, forged)
    assert result["action"] == "provisioned" and "api_key" not in result
    assert check_is_active_subscriber(db, "buyer@example.com")[0] is True

    cancel = _event("customer.subscription.deleted", {"id": "sub_1", "customer": "cus_1", "status": "canceled"})
    assert _post(db, cancel, cancel)["action"] == "cancelled"
    assert check_is_active_subscriber(db, "buyer@example.com")[0] is False


def test_checkout_session_verification_and_redirect(tmp_path, monkeypatch):
    monkeypatch.delenv("STRIPE_ALLOW_TEST_MODE", raising=False)
    test_session = {"status": "complete", "payment_status": "paid", "livemode": False}
    with patch("betscout.monetization._stripe_api_call", return_value=test_session):
        assert verify_and_provision_stripe_session(tmp_path / "m.db", "cs_test_1")["ok"] is False

    with patch("betscout.monetization._stripe_api_call", return_value={"url": "u", "id": "cs_1"}) as call:
        create_stripe_checkout_session(origin="https://evil.example")
    assert dict(call.call_args.args[2])["success_url"].startswith("https://betscout.app/app")
