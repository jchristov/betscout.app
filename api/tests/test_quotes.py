from betscout.quotes import apply_quotes, parse_quotes, quote_key


def _market(market_id, outcomes, **spec):
    return {"_marketId": market_id, "specifiers": spec,
            "outcomes": [{"name": n, "odds": o} for n, o in outcomes]}


def test_quote_keys_only_cover_markets_the_feed_carries():
    assert quote_key("FADE_DC_X2") == ("DC_X2",)
    assert quote_key("UNDER_2_5") == ("UNDER", 2.5)
    assert quote_key("OVER_227.5_POINTS") == ("OVER", 227.5)
    assert quote_key("ASIAN_HCAP_M1.0_A") == ("HCP", "A", -1.0)
    assert quote_key("FADE_PUCKLINE_P1.5_H") == ("HCP", "H", 1.5)
    for unquoted in ("UNDER_2_5_SETS", "2H_OVER_0_5", "TEAM_OVER_1_5_H", "DC_OVER_1_5_A", "CORNERS_OVER_8_5",
                     "OVER_3.5_TDS", "BTTS_YES", "SET_HANDICAP_PLUS_1_5", "WIN_OVER_1_5_H"):
        assert quote_key(unquoted) is None


def test_reversed_fixture_swaps_sides_and_handicap_sign():
    markets = [
        _market(10, [("{$competitor1} or draw", 1.2), ("draw or {$competitor2}", 2.6)]),
        _market(410, [("{$competitor1} ({+hcp})", 1.6), ("{$competitor2} ({-hcp})", 2.4)], hcp="1.5"),
        _market(18, [("over {total}", 1.9), ("under {total}", 1.9)], total="5.5"),  # regulation-only for hockey
        _market(412, [("over {total}", 1.8), ("under {total}", 2.0)], total="6.5"),
    ]
    quoted = parse_quotes(markets, "ice_hockey", flipped=True)
    assert quoted[("DC_X2",)] == 1.2 and quoted[("DC_1X",)] == 2.6
    assert quoted[("HCP", "A", 1.5)] == 1.6 and quoted[("HCP", "H", -1.5)] == 2.4
    assert ("OVER", 5.5) not in quoted and quoted[("UNDER", 6.5)] == 2.0


def test_only_quotes_at_or_above_fair_odds_are_published():
    opps = [
        {"market_type": "DC_1X", "win_prob": 0.80, "odds": 1.30, "price_source": "derived"},
        {"market_type": "DC_X2", "win_prob": 0.80, "odds": 1.30, "price_source": "derived"},
        {"market_type": "OVER_2_5", "win_prob": 0.60, "odds": 1.80, "price_source": "estimated"},
    ]
    priced = apply_quotes(opps, {("DC_1X",): (1.28, "bookmaker_retail"), ("DC_X2",): (1.20, "consensus")})
    # DC_X2 at 1.20 is below fair 1.25 and dropped; the unquoted total stays estimated
    assert [(o["market_type"], o["odds"], o["price_source"]) for o in priced] == [
        ("DC_1X", 1.28, "bookmaker"), ("OVER_2_5", 1.80, "estimated")
    ]
    assert priced[0]["ev_pct"] == 2.4
