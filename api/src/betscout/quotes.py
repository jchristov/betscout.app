"""Real bookmaker prices for secondary and fade markets.

Evaluators price these markets with formulas. Before publication each opportunity is re-priced from
the per-match quote feed: the retail bookmaker first, the market-consensus feed as fallback. Only the
feed's main line is quoted, and markets it lacks (BTTS, corners, cards, props, set handicaps) stay
"estimated", so they are never published.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

BOOKMAKER = "bookmaker_retail"
CONSENSUS = "consensus"

SPORT_SLUGS = {"hockey": "ice_hockey", "football": "american_football"}
# Market ids by sport; hockey uses the overtime-inclusive totals and puck line that match settlement
TOTAL_MARKETS = {"soccer": 18, "handball": 18, "ice_hockey": 412, "basketball": 225, "american_football": 225,
                 "baseball": 258, "tennis": 189}
HANDICAP_MARKETS = {"soccer": 16, "handball": 16, "ice_hockey": 410, "basketball": 223, "american_football": 223,
                    "baseball": 256}
DOUBLE_CHANCE, DRAW_NO_BET, FIRST_HALF_TOTAL = 10, 11, 68


def quote_key(market_type: str) -> tuple | None:
    """Translate a model market type into the quote it needs, or None if the feed never carries it."""
    m = str(market_type or "").upper().removeprefix("FADE_")
    if m in ("DC_1X", "DC_X2", "DNB_H", "DNB_A"):
        return (m,)
    if m == "HT_OVER_0_5":
        return ("HT_OVER", 0.5)
    total = re.fullmatch(r"(OVER|UNDER)_(\d+(?:\.\d+)?)_(GOALS|POINTS|RUNS|GAMES)", m)
    if total:
        return (total[1], float(total[2]))
    short_total = re.fullmatch(r"(OVER|UNDER)_(\d)_5", m)
    if short_total:
        return (short_total[1], int(short_total[2]) + 0.5)
    handicap = re.fullmatch(r"(?:ASIAN_HCAP|PUCKLINE|SPREAD|RUNLINE)_([MP])(\d+(?:\.\d+)?)_([HA])", m)
    if handicap:
        return ("HCP", handicap[3], float(handicap[2]) * (-1.0 if handicap[1] == "M" else 1.0))
    return None


def _outcomes(market: dict[str, Any]) -> Iterable[tuple[str, float]]:
    for o in market.get("outcomes") or []:
        try:
            price = float(o.get("odds") or 0.0)
        except (TypeError, ValueError):
            continue
        if price > 1.0:
            yield str(o.get("name") or "").lower(), price


def parse_quotes(markets: list[dict[str, Any]], sport: str, flipped: bool = False) -> dict[tuple, float]:
    """Line-aware quotes from raw feed markets. `flipped` means the feed lists our away team first."""
    home, away = ("A", "H") if flipped else ("H", "A")
    out: dict[tuple, float] = {}
    for mkt in markets or []:
        market_id = mkt.get("_marketId")
        spec = mkt.get("specifiers") or {}
        if market_id == DOUBLE_CHANCE:
            for name, price in _outcomes(mkt):
                if "draw" in name and "competitor1" in name:
                    out[("DC_X2" if flipped else "DC_1X",)] = price
                elif "draw" in name and "competitor2" in name:
                    out[("DC_1X" if flipped else "DC_X2",)] = price
        elif market_id == DRAW_NO_BET:
            for name, price in _outcomes(mkt):
                if "competitor1" in name:
                    out[(f"DNB_{home}",)] = price
                elif "competitor2" in name:
                    out[(f"DNB_{away}",)] = price
        elif market_id in (TOTAL_MARKETS.get(sport), FIRST_HALF_TOTAL if sport == "soccer" else None):
            try:
                line = float(spec["total"])
            except (KeyError, TypeError, ValueError):
                continue
            prefix = "HT_" if market_id == FIRST_HALF_TOTAL else ""
            for name, price in _outcomes(mkt):
                if name.startswith(("over", "under")):
                    out[(prefix + ("OVER" if name.startswith("over") else "UNDER"), line)] = price
        elif market_id == HANDICAP_MARKETS.get(sport):
            try:
                line = float(spec["hcp"])  # applies to competitor1
            except (KeyError, TypeError, ValueError):
                continue
            for name, price in _outcomes(mkt):
                if "competitor1" in name:
                    out[("HCP", home, line)] = price
                elif "competitor2" in name:
                    out[("HCP", away, -line)] = price
    return out


def apply_quotes(opportunities: Iterable[dict[str, Any]], quotes: dict[tuple, tuple[float, str]]) -> list[dict[str, Any]]:
    """Re-price opportunities that have a quote and drop those whose quote is below their own fair odds."""
    out = []
    for opp in opportunities:
        quote = quotes.get(quote_key(opp.get("market_type") or "")) if quotes else None
        if not quote:
            out.append(opp)
            continue
        price, provider = quote
        edge = float(opp.get("win_prob") or 0.0) * price - 1.0
        if edge >= 0.0:
            out.append({**opp, "odds": price, "price_source": "bookmaker", "odds_provider": provider,
                        "ev_pct": round(edge * 100.0, 2)})
    return out


def price_opportunities(opportunities: Iterable[dict[str, Any]] | None, home: str, away: str,
                        sport: str, kickoff: str) -> list[dict[str, Any]]:
    """Fetch this match's quotes (only if something needs pricing) and apply them."""
    opps = list(opportunities or [])
    if not any(quote_key(o.get("market_type") or "") for o in opps):
        return opps
    from .sportradar_statshub import fetch_match_quotes

    slug = SPORT_SLUGS.get(sport, sport)
    try:
        quotes = fetch_match_quotes(home, away, slug, str(kickoff)[:10])
    except Exception as exc:
        print(f"[quotes] {home} vs {away}: {exc}", flush=True)
        quotes = {}
    return apply_quotes(opps, quotes)
