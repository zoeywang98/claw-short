"""Offline tests for the payload quirks. Run: python3 -m unittest discover -s tests"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from uwsf import layers as L  # noqa: E402
from uwsf.client import Response, UWError, _non_empty, load_token  # noqa: E402

D = "2026-09-25"
DAYS = ["2026-09-21", "2026-09-22", "2026-09-23", "2026-09-24", "2026-09-25"]


class FakeClient:
    def __init__(self, router):
        self.router, self.calls = router, []

    def get(self, path, params=None, cache_file=None):
        self.calls.append((path, dict(params or {}), cache_file))
        return Response(path, 200, self.router(path, dict(params or {})), "t", False, {})


def make_ctx(router, D=D, days=DAYS, today="2026-09-27", cutoff=None, **cfg):
    tmp = tempfile.mkdtemp()
    client = FakeClient(router)
    ctx = L.Ctx(client, "TEST", D, L.Calendar(days), L.Config(**cfg), tmp, os.path.join(tmp, "cache"), today, cutoff)
    return ctx, client


CUT = L.datetime(2026, 9, 25, 9, 35, tzinfo=L.NY)   # 13:35Z


class Helpers(unittest.TestCase):
    def test_numbers_and_timestamps(self):
        self.assertEqual(L.num("1.5"), 1.5)
        self.assertIsNone(L.num(""))
        self.assertEqual(L.inum("12000"), 12000)
        self.assertEqual(L.ny_date("2026-09-25T23:59:26Z"), "2026-09-25")          # 7:59pm ET
        self.assertEqual(L.ny_date("2026-09-26T02:00:00Z"), "2026-09-25")          # 10pm ET
        self.assertEqual(L.ny_date("2023-02-16 00:59:44 UTC"), "2023-02-15")
        self.assertEqual(L.ny_date("2026-09-25T19:59:59.15Z"), "2026-09-25")
        self.assertEqual(L.ny_date("2026-08-31"), "2026-08-31")
        self.assertTrue(L.is_rth("2026-09-25T14:00:00Z"))
        self.assertFalse(L.is_rth("2026-09-25T23:59:26Z"))

    def test_occ(self):
        self.assertEqual(L.parse_occ("NBIS261016C00240000"),
                         {"root": "NBIS", "expiry": "2026-10-16", "type": "call", "strike": 240.0})
        self.assertEqual(L.parse_occ("NBIS1261016P00012500")["root"], "NBIS1")
        self.assertEqual(L.parse_occ("NBIS1261016P00012500")["strike"], 12.5)
        self.assertEqual(L.parse_occ("SPXW261016C05800000")["strike"], 5800.0)
        self.assertIsNone(L.parse_occ("garbage"))

    def test_calendar_flags(self):
        f = L.calendar_flags(D)
        self.assertEqual(f["weekdays_to_month_end"], 3)
        self.assertEqual(f["weekdays_to_quarter_end"], 3)
        self.assertEqual(f["last_quad_witching"], "2026-09-18")
        self.assertEqual(f["days_since_quad_witching"], 7)
        self.assertEqual(L.calendar_flags("2026-12-31")["weekdays_to_quarter_end"], 0)

    def test_calendar_from_newest_first_ohlc(self):
        body = {"data": [{"date": d, "market_time": mt} for d in reversed(DAYS) for mt in ("po", "r", "pr")]}
        cal = L.Calendar.from_ohlc(body)
        self.assertEqual(cal.days, DAYS)
        self.assertEqual(cal.resolve("2026-09-27"), D)          # Sunday -> Friday
        self.assertEqual(cal.window(D, 3), DAYS[-3:])
        self.assertEqual(cal.prev(D), "2026-09-24")

    def test_pick_rr_expiry_prefers_monthly(self):
        exps = ["2026-10-09", "2026-10-16", "2026-10-23", "2026-11-20", "2026-09-26"]
        self.assertEqual(L.pick_rr_expiry(exps, D), "2026-10-16")
        self.assertIsNone(L.pick_rr_expiry(["2026-09-26"], D))

    def test_non_empty(self):
        self.assertFalse(_non_empty({"data": []}))
        self.assertTrue(_non_empty({"si": [1]}))
        self.assertTrue(_non_empty([1]))
        self.assertFalse(_non_empty({"data": None}))

    def test_load_token_from_env_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as fh:
            fh.write("# c\nexport UW_TEST_TOKEN='abc-123'\n")
        os.environ.pop("UW_TEST_TOKEN", None)
        self.assertEqual(load_token("UW_TEST_TOKEN", fh.name), "abc-123")


class Layers(unittest.TestCase):
    def test_darkpool_levels_strings_windows_centroid(self):
        def router(path, p):
            d = p["date"]
            if d == "2026-09-22":
                return {"data": [], "date": d}
            base = 100.0 + DAYS.index(d)
            return {"date": d, "data": [
                {"price": f"{base:.2f}", "dark_pool_volume": "300", "regular_volume": "100"},
                {"price": f"{base + 0.75:.2f}", "dark_pool_volume": "100", "regular_volume": "100"},
            ]}
        ctx, client = make_ctx(router)
        r = L.layer_darkpool_levels(ctx)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.rows, 2)
        w = r.data["windows"]["1D"]
        self.assertAlmostEqual(w["dp_pct"], 400 / 600)
        self.assertAlmostEqual(w["centroid_top8"], (104 * 300 + 104.75 * 100) / 400)
        self.assertEqual(r.data["windows"]["1W"]["days_present"], 4)
        self.assertEqual((r.data["windows"]["3D"]["from"], r.data["windows"]["3D"]["days_present"]), ("2026-09-23", 3))
        self.assertEqual((r.data["windows"]["2D"]["from"], r.data["windows"]["2D"]["poc"]), ("2026-09-24", 104.0))
        self.assertIn("missing days: 2026-09-22", r.notes)
        # past days pass a cache file, D (< today) too
        self.assertTrue(all(c[2] for c in client.calls))

    def test_darkpool_levels_fails_without_D(self):
        ctx, _ = make_ctx(lambda path, p: {"data": [], "date": p["date"]})
        self.assertFalse(L.layer_darkpool_levels(ctx).ok)

    def test_cache_file_is_unique_per_request(self):
        ctx, client = make_ctx(lambda path, p: {"data": [{"date": p["date"], "tape_time": f"{p['date']}T14:00:00Z"}]})
        ctx.get("same_name", "/api/x", {"date": "2026-09-24"}, cache_date="2026-09-24")
        ctx.get("same_name", "/api/x", {"date": "2026-09-25"}, cache_date="2026-09-25")
        files = [c[2] for c in client.calls]
        self.assertEqual(len(set(files)), 2)
        self.assertNotEqual(L.request_key("/api/x", {"date": "a", "source": "vol"}), L.request_key("/api/x", {"date": "a", "source": "oi"}))

    def test_wrong_date_payload_fails(self):
        ctx, _ = make_ctx(lambda path, p: {"data": [{"date": "2026-09-24", "tape_time": "2026-09-24T14:00:00Z"}]})
        self.assertIn("not for", L.layer_net_prem_ticks(ctx).reason)
        ctx, _ = make_ctx(lambda path, p: {"data": {"latest": {"trd_dt": "2026-09-24", "hr_min": "1620"}, "intraday": []}})
        self.assertFalse(L.layer_options_pulse(ctx).ok)

    def test_cache_only_for_past_days(self):
        ctx, client = make_ctx(lambda path, p: {"data": [{"price": "1", "dark_pool_volume": "1", "regular_volume": "1"}]}, today=D)
        L.layer_darkpool_levels(ctx)
        by_date = {c[1]["date"]: c[2] for c in client.calls}
        self.assertIsNone(by_date[D])
        self.assertIsNotNone(by_date["2026-09-24"])

    def test_greek_exposure_row_by_date_not_position(self):
        rows = [{"date": d, "call_gamma": "10", "put_gamma": str(-i)} for i, d in enumerate(DAYS)]
        ctx, _ = make_ctx(lambda path, p: {"data": rows})
        r = L.layer_greek_exposure(ctx)
        self.assertEqual(r.data["today"]["net_gamma"], 10 - 4)
        self.assertEqual(r.data["payload_order"], "ascending")
        ctx, _ = make_ctx(lambda path, p: {"data": rows[:-1]})
        self.assertFalse(L.layer_greek_exposure(ctx).ok)

    def test_short_volume_si_key_and_max_date(self):
        rows = [{"market_date": "2026-09-26", "short_volume_ratio": "0.9"},
                {"market_date": D, "short_volume_ratio": "0.51", "short_volume": "2", "total_volume": "4"},
                {"market_date": "2026-09-24", "short_volume_ratio": "0.40"}]
        ctx, _ = make_ctx(lambda path, p: {"si": rows})
        r = L.layer_short_volume(ctx)
        self.assertTrue(r.ok)
        self.assertEqual(r.data["latest"]["market_date"], D)
        ctx, _ = make_ctx(lambda path, p: {"data": rows})   # wrong key -> FAIL, not silent
        self.assertFalse(L.layer_short_volume(ctx).ok)

    def test_short_data_latest_timestamp_on_or_before_D(self):
        rows = [{"timestamp": "2026-09-26T14:00:00Z", "fee_rate": "9"},
                {"timestamp": "2026-09-25T15:24:50Z", "fee_rate": "0.4450", "short_shares_available": 7800000},
                {"timestamp": "2026-09-25T11:00:00Z", "fee_rate": "0.5"},
                {"timestamp": "2026-09-24T11:00:00Z", "fee_rate": "0.6"}]
        ctx, _ = make_ctx(lambda path, p: {"data": rows})
        r = L.layer_short_data(ctx)
        self.assertEqual(r.data["latest"]["fee_rate"], 0.445)
        self.assertEqual([x["date"] for x in r.data["daily_last_20d"]], [D, "2026-09-24"])

    def test_short_interest_lag(self):
        ctx, _ = make_ctx(lambda path, p: {"data": [{"market_date": "2026-08-31", "si_float": "0.2"},
                                                    {"market_date": "2026-08-15", "si_float": "0.1"}]})
        r = L.layer_short_interest(ctx)
        self.assertEqual(r.as_of, "2026-08-31")
        self.assertEqual(r.data["lag_days"], 25)

    def test_ohlc_daily_regular_rows_sorted(self):
        rows = [{"date": d, "market_time": mt, "open": "1", "high": "2", "low": "0.5", "close": str(10 + i), "volume": 5}
                for i, d in reversed(list(enumerate(DAYS))) for mt in ("po", "r", "pr")]
        ctx, _ = make_ctx(lambda path, p: {"data": rows})
        r = L.layer_ohlc_daily(ctx)
        self.assertEqual([b[0] for b in r.data["bars"]], DAYS)
        self.assertEqual(r.data["derived"]["close"], 14.0)
        ctx, _ = make_ctx(lambda path, p: {"data": [x for x in rows if x["date"] != D]})
        self.assertFalse(L.layer_ohlc_daily(ctx).ok)

    def test_flow_per_strike_bare_list(self):
        ctx, _ = make_ctx(lambda path, p: [{"date": p["date"], "strike": "240", "call_volume_ask_side": 3}])
        r = L.layer_flow_per_strike(ctx)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.data["days"][D][0][:2], [240.0, 3.0])

    def test_contract_history_chains_key(self):
        oi = L.LayerResult(ok=True, data={"contracts": [{"sym": "TEST261016C00240000", "type": "call", "strike": 240.0,
                                                         "expiry": "2026-10-16", "oi_diff": 50, "curr_oi": 500}]})
        ctx, _ = make_ctx(lambda path, p: {"chains": [{"date": D, "open_interest": 5}, {"date": "2026-09-24", "open_interest": 4}]})
        r = L.layer_contract_history(ctx, oi, None)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual([x["date"] for x in r.data["contracts"]["TEST261016C00240000"]], ["2026-09-24", D])

    def test_gex_levels_dict_payload(self):
        def router(path, p):
            return {"data": {"date": p["date"], "time": "t", "source": p["source"], "call_wall": "250",
                             "put_wall": "237.5", "gamma_flip": "238.04", "gamma_magnet": "240", "nearby_flips": ["238.04"]}}
        ctx, _ = make_ctx(router)
        r = L.layer_gex_levels(ctx)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.data["latest"]["call_wall"], 250.0)
        self.assertEqual(r.data["levels_date"], D)
        self.assertEqual(r.data["day_over_day_change"]["vol"]["call_wall"], 0.0)
        ctx, _ = make_ctx(lambda path, p: {"data": {"date": p["date"], "call_wall": None, "put_wall": None,
                                                    "gamma_flip": None, "gamma_magnet": None}})
        self.assertFalse(L.layer_gex_levels(ctx).ok)

    def test_paginate_stops_when_cursor_crosses_day(self):
        page1 = [{"executed_at": f"2026-09-25T15:{i // 60:02d}:{i % 60:02d}Z", "tracking_id": i} for i in range(500)][::-1]
        page2 = [{"executed_at": "2026-09-25T14:00:00Z", "tracking_id": 999},
                 {"executed_at": "2026-09-24T19:00:00Z", "tracking_id": 1000}]

        def router(path, p):
            return {"data": page2 if "older_than" in p else page1}
        ctx, client = make_ctx(router)
        rows, pages, truncated = L.paginate_day(ctx, "x", "/api/darkpool/TEST", {"date": D}, lambda r: r["tracking_id"])
        self.assertEqual(pages, 2)
        self.assertFalse(truncated)
        self.assertEqual(len(rows), 501)
        self.assertNotIn(1000, {r["tracking_id"] for r in rows})

    def test_option_trade_normalization(self):
        t = L.norm_option_trade({"option_chain_id": "TEST261016C00240000", "strike": "7.2727", "tags": ["bid_side", "bearish"],
                                 "report_flags": ["intermarket_sweep"], "premium": "60000", "size": 10,
                                 "volume": 50, "open_interest": 20, "executed_at": "2026-09-25T15:00:00Z"}, D)
        self.assertEqual((t["side"], t["side_src"]), ("bid", "tag"))
        self.assertTrue(t["sweep"] and t["strike_mismatch"] and t["vol_gt_oi"])
        self.assertEqual(t["strike"], 240.0)
        self.assertEqual(t["dte"], 21)
        side, src = L.trade_side({"price": "1.10", "nbbo_bid": "1.00", "nbbo_ask": "1.10"})
        self.assertEqual((side, src), ("ask", "nbbo"))
        agg = L.flow_aggregates([t])
        self.assertEqual(agg["bearish_premium"], 60000.0)
        self.assertEqual(agg["net_call_premium"], -60000.0)

    def test_condition_classes(self):
        from uwsf import conditions as C
        self.assertEqual([C.cond_class(c) for c in ("auto", "isoi", "slan", "slcn", "mlct", "tlet", "tlft", "slft", "mfsl",
                                                    "mlet", "mesl", "late", "zzzz", None)],
                         ["regular", "sweep", "sl_auction", "sl_cross", "ml_cross", "stock", "stock", "floor", "floor",
                          "multi", "multi", "late", "other", "other"])
        self.assertEqual(C.cond_class(None, ["cross_trade"]), "sl_cross")      # no code: fall back on UW's flags
        self.assertEqual(C.cond_class(None, ["futures_floor"]), "floor")
        self.assertEqual([C.flow_group(c) for c in ("regular", "sweep", "sl_auction", "multi", "sl_cross", "stock", "floor",
                                                    "late", "other")],
                         ["single"] * 3 + ["multi"] + ["unconf"] * 5)

    def test_flow_aggregates_leave_unconfirmed_prints_out_of_side_totals(self):
        """Olivia 2026-12-02: a cross / stock-tied print is direction-unconfirmed, not bullish or bearish money."""
        def mk(code, typ, side, prem, size=10, sym=None):
            return L.norm_option_trade({"option_chain_id": sym or ("TEST270115P00100000" if typ == "put" else "TEST270115C00100000"),
                                        "option_type": typ, "tags": [f"{side}_side"], "upstream_condition_detail": code,
                                        "report_flags": [], "premium": str(prem), "size": size,
                                        "executed_at": "2026-09-25T15:00:00Z"}, D)
        trades = [mk("auto", "put", "ask", 100000), mk("slan", "put", "bid", 30000),      # readable: net put +70k
                  mk("tlet", "put", "ask", 900000),                                      # stock-tied put at the ask
                  mk("slcn", "call", "none", 500000), mk("mlet", "call", "ask", 200000),  # cross, multi-leg
                  mk("isoi", "call", "bid", 60000)]
        self.assertEqual([t["cond"] for t in trades], ["regular", "sl_auction", "stock", "sl_cross", "multi", "sweep"])
        agg = L.flow_aggregates(trades)
        self.assertEqual(agg["net_put_premium"], 70000.0)
        self.assertEqual(agg["net_call_premium"], -60000.0)
        self.assertEqual((agg["bearish_premium"], agg["bullish_premium"]), (160000.0, 30000.0))
        self.assertEqual(agg["directional_prints"], 3)
        self.assertEqual(agg["all_prints"]["net_put_premium"], 970000.0)
        self.assertEqual(agg["not_directional"]["net_put_premium"], 900000.0)
        self.assertEqual({k: v["premium"] for k, v in agg["not_directional"]["by_cond"].items()},
                         {"stock": 900000.0, "sl_cross": 500000.0, "multi": 200000.0})
        put = next(c for c in agg["top_contracts"] if c["type"] == "put")
        self.assertEqual((put["ask_premium"], put["bid_premium"], put["other_premium"], put["other_conds"]),
                         (100000.0, 30000.0, 900000.0, ["stock"]))
        self.assertEqual(agg["top_contracts"][0]["sym"], put["sym"])            # ranked with the unconfirmed premium
        self.assertEqual(agg["not_directional"]["top_prints"][0]["cond"], "stock")

    def _unconf_tape(self):
        def mk(code, sym, side, prem, size, t):
            return L.norm_option_trade({"option_chain_id": sym, "tags": [f"{side}_side"], "upstream_condition_detail": code,
                                        "report_flags": [], "premium": str(prem), "size": size, "executed_at": t}, D)
        return [mk("slcn", "TEST270617C00320000", "no", 2900000, 1250, "2026-09-25T15:45:26.152000Z"),
                mk("tlet", "TEST290119P00400000", "ask", 140000, 10, "2026-09-25T14:00:00Z"),
                mk("tlet", "TEST290119P00400000", "ask", 280000, 20, "2026-09-25T19:00:00Z"),
                mk("auto", "TEST270617C00320000", "ask", 90000, 40, "2026-09-25T16:00:00Z"),     # readable: not a target
                mk("mlet", "TEST270617C00300000", "bid", 70000, 30, "2026-09-25T16:00:00Z")]     # multi-leg: not a target

    def test_unconfirmed_targets_group_by_contract_and_bucket(self):
        g = L.unconfirmed_targets(self._unconf_tape())
        self.assertEqual([(x["sym"], x["bucket"], x["contracts"], x["prints"]) for x in g],
                         [("TEST270617C00320000", "cross", 1250, 1), ("TEST290119P00400000", "stock", 30, 2)])
        self.assertEqual((g[1]["first_t"], g[1]["last_t"], g[1]["largest"]["size"], g[1]["ask_premium"]),
                         ("2026-09-25T14:00:00Z", "2026-09-25T19:00:00Z", 20, 420000.0))

    def test_flow_structure_standalone_spread_roll(self):
        cross = L.unconfirmed_targets(self._unconf_tape())[0]
        near = lambda sym, size, t="2026-09-25T15:45:26.400000Z": {"option_chain_id": sym, "size": size, "premium": "1000",
                                                                   "executed_at": t, "upstream_condition_detail": "slcn"}
        self.assertEqual(L.flow_structure(cross, [near("TEST270617C00320000", 1250),          # the print itself
                                                  near("TEST270617C00340000", 100),           # too small
                                                  near("TEST270617C00340000", 1250, "2026-09-25T15:45:29Z")])[0],   # too late
                         "standalone")
        s, comp = L.flow_structure(cross, [near("TEST270617C00340000", 700), near("TEST270617C00340000", 550)])
        self.assertEqual((s, comp[0]["contracts"], comp[0]["strike"]), ("spread", 1250, 340.0))
        self.assertEqual(L.flow_structure(cross, [near("TEST261218C00320000", 1250)])[0], "roll")

    def test_flow_iv_change_before_and_after_the_flow(self):
        cross = L.unconfirmed_targets(self._unconf_tape())[0]
        row = lambda k, t, iv: {"option_chain_id": f"TEST270617C{int(k * 1000):08d}", "executed_at": t, "implied_volatility": str(iv)}
        rows = [row(320, "2026-09-25T15:00:00Z", 0.360), row(320, "2026-09-25T15:30:00Z", 0.362),
                row(320, "2026-09-25T15:45:26.152000Z", 0.400),                               # the print's own minute: left out
                row(320, "2026-09-25T16:10:00Z", 0.381),
                row(300, "2026-09-25T15:10:00Z", 0.370), row(300, "2026-09-25T16:20:00Z", 0.372),
                row(340, "2026-09-25T15:10:00Z", 0.350),                                      # one side only: not counted
                row(300, "2026-09-25T13:00:00Z", 0.900)]                                      # outside the hour
        own, other, skew = L.flow_iv_change(cross, rows, spot=298.0)
        self.assertAlmostEqual(own["before"], 0.361)
        self.assertAlmostEqual(own["change"], 0.020)
        self.assertEqual((own["n_before"], own["n_after"], other["strikes"]), (2, 1, 1))
        self.assertAlmostEqual(other["change"], 0.002)
        # call skew = out-of-the-money calls (320) minus the strike nearest spot (300): -0.009 before, +0.009 after
        self.assertEqual((skew["atm_strike"], skew["wing_strikes"]), (300.0, 1))
        self.assertAlmostEqual(skew["change"], 0.018)
        self.assertIsNone(L.flow_iv_change(cross, rows)[2]["change"])                         # no spot: no skew
        own, other, skew = L.flow_iv_change(cross, rows[:2], spot=298.0)
        self.assertEqual((own["change"], other["change"], other["strikes"], skew["change"]), (None, None, 0, None))

    def test_follow_on_orders_ascending_buy(self):
        """Olivia 2026-12-02: 后续订单是不是 ascend buy."""
        cross = L.unconfirmed_targets(self._unconf_tape())[0]
        al = lambda t, rule, ask, bid, strike=320.0, expiry="2027-06-17", typ="call": {
            "t": t, "rule": rule, "ask_premium": ask, "bid_premium": bid, "total_premium": ask + bid, "size": 100,
            "type": typ, "strike": strike, "expiry": expiry}
        alerts = [al("2026-09-25T15:00:00Z", "RepeatedHitsAscendingFill", 9e5, 0),            # before the cross
                  al("2026-09-25T16:00:00Z", "RepeatedHitsAscendingFill", 3e5, 1e5),
                  al("2026-09-25T16:30:00Z", "RepeatedHitsAscendingFill", 1e5, 2e5),            # ascending but sold: not a buy
                  al("2026-09-25T17:00:00Z", "RepeatedHitsAscendingFill", 5e5, 0, strike=400.0, expiry="2026-12-18"),   # another strike and expiry
                  al("2026-09-25T17:00:00Z", "RepeatedHitsAscendingFill", 5e5, 0, typ="put"),
                  al("2026-09-25T18:00:00Z", "RepeatedHits", 0, 2e4, expiry="2026-12-18"),
                  al("2026-09-25T18:10:00Z", "RepeatedHitsAscendingFill", 8e5, 0, strike=370.0),   # same expiry, strike 16% away
                  al("2026-09-25T18:20:00Z", "RepeatedHits", 1e4, 0, strike=340.0)]             # same expiry, strike 6% away
        f = L.follow_on_orders(cross, alerts)
        self.assertEqual((f["alerts"], f["ascending_buy"]["alerts"], f["descending_sell"]["alerts"], f["read"]), (4, 1, 0, "ascending_buy"))
        self.assertEqual(L.follow_on_orders(cross, alerts[:1] + alerts[5:])["read"], "none")
        f = L.follow_on_orders(cross, [al("2026-09-25T16:00:00Z", "RepeatedHitsDescendingFill", 0, 4e5)])
        self.assertEqual(f["read"], "descending_sell")
        self.assertIsNone(L.follow_on_orders(cross, None))

    def test_layer_unconfirmed_prints(self):
        def router(path, p):
            if "expiry_dates[]" in p:
                self.assertEqual((p["expiry_dates[]"], p["type"]), ("2027-06-17", "call"))
                return {"data": [{"id": 1, "option_chain_id": "TEST270617C00320000", "executed_at": "2026-09-25T15:20:00Z", "implied_volatility": "0.36"},
                                 {"id": 2, "option_chain_id": "TEST270617C00320000", "executed_at": "2026-09-25T16:00:00Z", "implied_volatility": "0.39"}]}
            return {"data": [{"option_chain_id": "TEST270917C00320000", "size": 1250, "premium": "1", "executed_at": "2026-09-25T15:45:26.152000Z"},
                             {"option_chain_id": "TEST270617C00320000", "size": 1250, "price": "23.25", "nbbo_bid": "22.65", "nbbo_ask": "23.40",
                              "underlying_price": "291.97", "executed_at": "2026-09-25T15:45:26.152000Z"}]}
        ctx, client = make_ctx(router, unconfirmed_flows=1)
        tape = self._unconf_tape()
        tape[0]["price"] = 23.25
        ot = L.LayerResult(ok=True, data={"trades": tape})
        fa = L.LayerResult(ok=True, data={"alerts": [{"t": "2026-09-25T16:00:00Z", "rule": "RepeatedHitsAscendingFill", "ask_premium": 3e5,
                                                      "bid_premium": 0.0, "total_premium": 3e5, "size": 200, "type": "call",
                                                      "strike": 320.0, "expiry": "2026-12-18"}]})
        r = L.layer_unconfirmed_prints(ctx, ot, fa)
        self.assertTrue(r.ok)
        f = r.data["flows"][0]
        self.assertEqual((f["sym"], f["bucket"], f["structure"], f["largest_print"]["size"]), ("TEST270617C00320000", "cross", "roll", 1250))
        self.assertAlmostEqual(f["iv"]["change"], 0.03)
        self.assertAlmostEqual(f["largest_print"]["price_pos"], 0.8)
        self.assertEqual((f["follow_on"]["read"], f["largest_print"]["underlying_price"]), ("ascending_buy", 291.97))
        self.assertIsNone(L.layer_unconfirmed_prints(ctx, ot).data["flows"][0]["follow_on"])   # no alert layer: unknown
        self.assertEqual(len(client.calls), 4)
        self.assertFalse(L.layer_unconfirmed_prints(ctx, None).ok)
        none = L.layer_unconfirmed_prints(ctx, L.LayerResult(ok=True, data={"trades": self._unconf_tape()[3:]}))
        self.assertEqual((none.ok, none.data["flows"]), (True, []))

    def test_option_trades_only_latest_day(self):
        ctx, _ = make_ctx(lambda path, p: {"data": []}, D="2026-09-24")
        r = L.layer_option_trades(ctx)
        self.assertFalse(r.ok)
        self.assertIn("latest trading day", r.reason)

    def test_run_layer_turns_errors_into_fail(self):
        def boom(ctx):
            raise UWError(403, "u", "historic_data_access_missing", "", "too old")
        r = L.run_layer("darkpool-levels", True, boom, None)
        self.assertEqual(r.log_line(), "❌ FAIL darkpool-levels reason: HTTP 403 historic_data_access_missing - too old")
        ok = L.LayerResult(name="short-volume", ok=True, as_of=D, rows=3, extra="ratio=0.510")
        self.assertEqual(ok.log_line(), "✅ RAN short-volume as-of 2026-09-25 rows=3 ratio=0.510")

    def test_flow_iv_premium_weighted_by_side(self):
        mk = lambda side, iv, prem, flags=(), dte=30: {"type": "call", "side": side, "iv": iv, "premium": prem,
                                                      "report_flags": list(flags), "dte": dte}
        f = L.flow_iv([mk("ask", 0.40, 100.0), mk("ask", 0.50, 300.0), mk("bid", 0.30, 400.0),
                       mk("ask", 0.90, 1000.0, ["futures_floor"]), mk("ask", None, 50.0), mk("ask", 12.0, 900.0, dte=0)])
        self.assertAlmostEqual(f["call_ask"]["iv"], (0.40 * 100 + 0.50 * 300) / 400)
        self.assertEqual(f["call_ask"]["prints"], 2)
        self.assertAlmostEqual(f["call_all"]["iv"], (0.40 * 100 + 0.50 * 300 + 0.30 * 400) / 800)
        self.assertIsNone(f["put_ask"]["iv"])

    def test_chain_depth_front_monthly(self):
        mk = lambda k, e, vol=1, bid=1.0, t="2026-09-25T19:00:00Z": {"strike": k, "expiry": e, "volume": vol,
                                                                   "nbbo_bid": bid, "nbbo_ask": 1.1, "last_tape_time": t}
        c = [mk(k, "2026-10-16") for k in range(100, 150)] + [mk(99, "2026-10-16", vol=0), mk(98, "2026-10-16", bid=0),
             mk(97, "2026-10-16", t="2026-09-24T19:00:00Z")] + [mk(k, "2026-10-02") for k in range(100, 110)]
        d = L.chain_depth(c, D, 45)
        self.assertEqual((d["nstrk"], d["thin"], d["front_monthly_expiry"], d["nstrk_front_monthly"]), (50, False, "2026-10-16", 50))
        self.assertEqual(d["nstrk_by_expiry"]["2026-10-02"], 10)
        self.assertTrue(L.chain_depth(c[:40], D, 45)["thin"])

    def test_hv_series(self):
        bars = [[f"2026-09-{i:02d}", None, None, None, 100.0 * (1.01 if i % 2 else 0.99), 1] for i in range(1, 25)]
        hv = L.hv_series(bars, 20)
        self.assertEqual(len(hv), 4)   # 24 closes -> 23 returns -> 4 full 20-return windows
        self.assertEqual(hv[-1][0], "2026-09-24")
        self.assertGreater(hv[-1][1], 0.2)

    def test_iv_rv_rekeys_realized_to_window_end(self):
        rows = [{"date": "2026-08-20", "implied_volatility": "0.40", "price": "10", "realized_volatility": "0.30",
                 "unshifted_rv_date": "2026-09-18"},
                {"date": D, "implied_volatility": "0.35", "price": "11", "realized_volatility": None, "unshifted_rv_date": None},
                {"date": "2026-09-28", "implied_volatility": "0.50", "price": "12"}]
        ctx, _ = make_ctx(lambda path, p: {"data": rows})
        r = L.layer_iv_rv(ctx)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.data["iv30"][-1][:2], [D, 0.35])
        self.assertEqual(r.data["rv21_trailing"], [["2026-09-18", 0.30]])

    def test_oi_basis_walls(self):
        w = L.oi_basis_walls([[230, 0, 0, 5.0], [235, 0, 0, -9.0], [240, 0, 0, 7.0], [245, 0, 0, 3.0]], 238.0,
                             {"call_wall": 245.0, "put_wall": 230.0, "gamma_magnet": 235.0})
        self.assertEqual((w["call_wall"], w["put_wall"], w["gamma_magnet"]), (240, 230, 235))
        self.assertFalse(w["vs_gex_levels_oi"]["call_wall"]["agree"])
        self.assertTrue(w["vs_gex_levels_oi"]["put_wall"]["agree"])

    def test_block_summary_excludes_auction_prints(self):
        cfg = L.Config()
        rows = [{"executed_at": "2026-09-25T20:00:00Z", "size": 456595, "premium": "1", "sale_cond_codes": "nasdaq_official_close_price"},
                {"executed_at": "2026-09-25T20:00:00Z", "size": 8318, "premium": "1", "sale_cond_codes": "cross_trade", "trade_code": "closing_print"},
                {"executed_at": "2026-09-25T15:00:00Z", "size": 12000, "premium": "2000000"}]
        s = L._block_summary([L._stock_trade(r, cfg) for r in rows], 1_000_000)
        self.assertEqual(s["either"]["shares"], 12000)
        self.assertEqual(s["auction"]["shares"], 456595 + 8318)
        self.assertAlmostEqual(s["either"]["pct_of_day_volume"], 0.012)

    def test_contract_history_skips_expired(self):
        oi = L.LayerResult(ok=True, data={"contracts": [
            {"sym": "TEST260925C00250000", "type": "call", "strike": 250.0, "expiry": "2026-09-25", "oi_diff": 900, "curr_oi": 9000},
            {"sym": "TEST261016C00250000", "type": "call", "strike": 250.0, "expiry": "2026-10-16", "oi_diff": 10, "curr_oi": 100}]})
        gex = L.LayerResult(ok=True, data={"latest": {"call_wall": 250.0, "put_wall": None}})
        ctx, client = make_ctx(lambda path, p: {"chains": [{"date": D, "open_interest": 1}]})
        r = L.layer_contract_history(ctx, oi, gex)
        self.assertEqual(list(r.data["contracts"]), ["TEST261016C00250000"])


class Watchlist(unittest.TestCase):
    def test_default_list(self):
        from uwsf import watchlist as W
        all_t = W.tickers_of(W.resolve_groups())
        self.assertEqual(len(all_t), 25)   # AMD added 2026-11-24 (ZZ "amd加列表里"), MU 2026-11-25 (ZZ "加上mu")
        self.assertEqual(len(set(all_t)), 25)
        self.assertTrue(all(t == t.upper() for t in all_t))
        self.assertEqual(W.tickers_of(W.resolve_groups("optics,商品ETF")), ["LITE", "COHR", "AAOI", "GLW", "AEHR", "SLV"])
        self.assertEqual(W.group_of("NBIS"), "AI基建/电力")
        with self.assertRaises(SystemExit):
            W.resolve_groups("nope")

    def test_group_gamma(self):
        from uwsf.pipeline import group_gamma
        g = {x["group"]: x for x in group_gamma({"LITE": -1.0, "COHR": 2.0, "AAOI": None, "SLV": 3.0})}
        self.assertEqual((g["optics"]["negative"], g["optics"]["n"], g["optics"]["missing"]), (1, 2, ["AAOI"]))
        self.assertEqual(g["commodity_etf"]["negative"], 0)
        self.assertNotIn("pharma", g)


class PointInTime(unittest.TestCase):
    """--asof: rows after the cutoff are dropped; end-of-day sources use K = prior session."""

    def test_ctx(self):
        ctx, _ = make_ctx(lambda p, q: {}, cutoff=CUT)
        self.assertEqual((ctx.pit, ctx.K, ctx.cutoff_iso), (True, "2026-09-24", "2026-09-25T13:35:00Z"))
        self.assertTrue(ctx.known("2026-09-25T13:35:00Z"))
        self.assertFalse(ctx.known("2026-09-25T13:35:01Z"))
        self.assertFalse(ctx.known("2026-09-25T13:34:30Z", lag_seconds=60))
        full, _ = make_ctx(lambda p, q: {})
        self.assertEqual(full.K, D)
        self.assertTrue(full.known("2099-01-01T00:00:00Z"))

    def test_darkpool_levels_end_at_prior_session(self):
        ctx, client = make_ctx(lambda path, p: {"date": p["date"], "data": [{"price": "10", "dark_pool_volume": "3", "regular_volume": "1"}]}, cutoff=CUT)
        r = L.layer_darkpool_levels(ctx)
        self.assertEqual((r.ok, r.as_of, r.data["window_end"]), (True, "2026-09-24", "2026-09-24"))
        self.assertNotIn(D, [c[1]["date"] for c in client.calls])

    def test_short_layers(self):
        sv = [{"market_date": D, "short_volume_ratio": "0.9"}, {"market_date": "2026-09-24", "short_volume_ratio": "0.4"}]
        ctx, _ = make_ctx(lambda path, p: {"si": sv}, cutoff=CUT)
        self.assertEqual(L.layer_short_volume(ctx).as_of, "2026-09-24")
        sd = [{"timestamp": "2026-09-25T15:24:50Z", "fee_rate": "9"}, {"timestamp": "2026-09-25T12:00:00Z", "fee_rate": "0.5"}]
        ctx, _ = make_ctx(lambda path, p: {"data": sd}, cutoff=CUT)
        self.assertEqual(L.layer_short_data(ctx).data["latest"]["fee_rate"], 0.5)

    def test_intraday_filters(self):
        ticks = [{"tape_time": "2026-09-25T13:33:00Z", "net_call_premium": "1"},
                 {"tape_time": "2026-09-25T13:34:00Z", "net_call_premium": "2"},   # minute ends 13:35 -> kept
                 {"tape_time": "2026-09-25T13:35:00Z", "net_call_premium": "4"}]   # ends 13:36 -> dropped
        ctx, _ = make_ctx(lambda path, p: {"data": ticks}, cutoff=CUT)
        self.assertEqual(L.layer_net_prem_ticks(ctx).data["day_totals"]["net_call_premium"], 3.0)
        pulse = {"data": {"latest": {"hr_min": "1620"}, "intraday": [{"hr_min": "0940", "call_txn": 1}]}}
        ctx, _ = make_ctx(lambda path, p: pulse, cutoff=CUT)
        self.assertFalse(L.layer_options_pulse(ctx).ok)                       # first bucket ends 09:40
        ctx, _ = make_ctx(lambda path, p: pulse, cutoff=L.datetime(2026, 9, 25, 9, 40, tzinfo=L.NY))
        self.assertEqual(L.layer_options_pulse(ctx).data["latest"]["call_txn"], 1)
        spot = {"data": [{"time": "2026-09-25T13:30:00Z", "price": "1"}, {"time": "2026-09-25T13:40:00Z", "price": "2"}]}
        ctx, _ = make_ctx(lambda path, p: spot, cutoff=CUT)
        self.assertEqual(L.layer_spot_gex(ctx).data["latest"]["price"], 1.0)

    def test_ohlc_5m_bars_closed_by_cutoff(self):
        bars = [{"start_time": "2026-09-25T13:25:00Z", "end_time": "2026-09-25T13:30:00Z", "market_time": "pr", "close": "1"},
                {"start_time": "2026-09-25T13:30:00Z", "end_time": "2026-09-25T13:35:00Z", "market_time": "r", "close": "2"},
                {"start_time": "2026-09-25T13:35:00Z", "end_time": "2026-09-25T13:40:00Z", "market_time": "r", "close": "3"}]
        ctx, _ = make_ctx(lambda path, p: {"data": bars if p["date"] == D else []}, cutoff=CUT)
        r = L.layer_ohlc_5m(ctx)
        self.assertEqual([b[4] for b in r.data["days"][D]], [1.0, 2.0])

    def test_bars_4h_split_rth_at_1330(self):
        def row(utc, o, h, l, c, v, mt="r"):
            return [utc, o, h, l, c, v, mt]
        days = {"2026-10-16": [row("2026-10-16T13:25:00Z", 9, 99, 1, 9, 5, "pr"),      # 09:25 ET pre-market: skipped
                               row("2026-10-16T13:30:00Z", 10, 12, 9, 11, 100),       # 09:30 ET -> AM
                               row("2026-10-16T17:25:00Z", 11, 13, 10, 12, 50),       # 13:25 ET -> AM
                               row("2026-10-16T17:30:00Z", 12, 15, 11, 14, 70),       # 13:30 ET -> PM
                               row("2026-10-16T19:55:00Z", 14, 14, 8, 9, 30),         # 15:55 ET -> PM
                               row("2026-10-16T20:00:00Z", 9, 20, 1, 9, 5, "po")]}    # post-market: skipped
        self.assertEqual(L.bars_4h(days), [["2026-10-16", "AM", 10, 13, 9, 12, 150, 2],
                                           ["2026-10-16", "PM", 12, 15, 8, 9, 100, 2]])

    def test_finra_settlement_publication_lag(self):
        self.assertFalse(L.published_by("2026-06-30", "2026-06-30"))   # settled, not yet public
        self.assertTrue(L.published_by("2026-06-15", "2026-06-24"))    # 7 business days later
        self.assertFalse(L.published_by("2026-06-15", "2026-06-23"))

    def test_greek_exposure_strike_keeps_delta(self):
        rows = [{"date": D, "strike": "100", "call_gex": "5", "put_gex": "-7", "call_delta": "300", "put_delta": "-450"}]
        ctx, _ = make_ctx(lambda path, p: {"data": rows})
        r = L.layer_greek_exposure_strike(ctx)
        self.assertEqual(r.data["strikes"], [[100.0, 5.0, -7.0, -2.0, 300.0, -450.0, -150.0]])

    def test_flow_per_strike_rebuilds_D_from_minutes(self):
        def router(path, p):
            if path.endswith("intraday"):
                return {"data": [{"timestamp": "2026-09-25T13:31:00Z", "strike": "240", "call_volume_ask_side": 5},
                                 {"timestamp": "2026-09-25T13:32:00Z", "strike": "240", "call_volume_ask_side": 2},
                                 {"timestamp": "2026-09-25T14:00:00Z", "strike": "240", "call_volume_ask_side": 99}]}
            return [{"date": p["date"], "strike": "240", "call_volume_ask_side": 1}]
        ctx, _ = make_ctx(router, cutoff=CUT)
        r = L.layer_flow_per_strike(ctx)
        self.assertNotIn(D, r.data["days"])                                  # partial subset kept apart
        self.assertEqual(r.data["d_partial"]["strikes"][0][:2], [240.0, 7.0])
        self.assertEqual(r.data["days"]["2026-09-24"][0][:2], [240.0, 1.0])
        self.assertEqual(r.as_of, "2026-09-24")

    def test_multi_leg_drops_D_rows_after_cutoff(self):
        rows = [{"id": "a", "executed_at": "2026-09-25T13:34:00Z", "strategy": "risk_reversal"},
                {"id": "b", "executed_at": "2026-09-25T15:00:00Z", "strategy": "risk_reversal"}]
        ctx, _ = make_ctx(lambda path, p: {"data": rows if p["newer_than"].startswith("2026-09-25") else []}, cutoff=CUT)
        r = L.layer_multi_leg(ctx)
        self.assertEqual([s["id"] for s in r.data["per_day"][D]["strategies"]], ["a"])

    def test_live_only_layers_fail(self):
        ctx, _ = make_ctx(lambda path, p: {"data": [{"x": 1}]}, cutoff=CUT)
        self.assertFalse(L.layer_option_contracts(ctx).ok)
        self.assertFalse(L.layer_unusualness(ctx).ok)


def api_levels(path, p):   # API: strings; D has two buckets, the other days one each
    if p["date"] == D:
        return {"date": D, "data": [{"price": "100.0", "dark_pool_volume": "300", "regular_volume": "100"},
                                    {"price": "100.75", "dark_pool_volume": "100", "regular_volume": "50"}]}
    return {"date": p["date"], "data": [{"price": "99.0", "dark_pool_volume": "10", "regular_volume": "5"}]}


SESSIONS = {"1D": 1, "2D": 2, "3D": 3, "1W": 5, "1M": 21}


def site_rows(label, d=D, extra=0):
    """The site's table for a window ending on D (sum of api_levels over the window), as ints."""
    agg = {}
    for day in DAYS[-SESSIONS[label]:]:
        for r in api_levels("", {"date": day})["data"]:
            a = agg.setdefault(r["price"], [0, 0])
            a[0] += int(r["dark_pool_volume"]); a[1] += int(r["regular_volume"])
    rows = [{"price": str(float(k)), "dark_pool_volume": v[0], "regular_volume": v[1]} for k, v in agg.items()]
    rows[0]["dark_pool_volume"] += extra
    rows.append({"price": "120", "dark_pool_volume": 0, "regular_volume": 0})   # all-zero buckets are ignored
    if label == "1D":   # large-trades Price Group
        return {"date": d, "stock_price_vol": rows, "opt_price_vol": [{"price": "100", "call_volume": 5}]}
    return {"date": d, "data": rows}   # stock Dark Pool page, day_range = sessions - 1


class FakeWeb:
    """Stands in for uwweb.UWWeb. `rounds`: one {label: body | Exception-message str} per paired fetch."""

    def __init__(self, rounds=None, fail=None, d=D, via=None):
        self.rounds, self.fail, self.batches = rounds, fail, []
        self.d, self.via = d, via   # via None: like before 2026-11-30, the results don't say (= dicloak)

    def start(self, paths):
        from uwsf.uwweb import WebUnavailable
        self.batches.append(dict(paths))
        if self.fail:
            raise WebUnavailable(self.fail)
        return {"n": len(self.batches), "paths": paths}

    def finish(self, h, timeout=45):
        rnd = (self.rounds[min(h["n"], len(self.rounds)) - 1] if self.rounds else {})
        out = {}
        for lab in h["paths"]:
            b = rnd.get(lab, site_rows(lab, d=self.d))
            out[lab] = {"url": h["paths"][lab], "status": 200, "fetched_at": "t", "error": b if isinstance(b, str) else None,
                        "body": None if isinstance(b, str) else b}
            if self.via:
                out[lab]["via"] = self.via
        return out


class DicloakSource(unittest.TestCase):
    """ZZ 2026-11-22: price levels from DICloak (the UW site) and the API; identical -> DICloak's, per window."""

    def setUp(self):
        self._sleep, L.WEB_RETRY_SLEEP = L.WEB_RETRY_SLEEP, 0

    def tearDown(self):
        L.WEB_RETRY_SLEEP = self._sleep

    def run_layer(self, web, today="2026-09-27", cutoff=None):
        ctx, client = make_ctx(api_levels, today=today, cutoff=cutoff)
        ctx.web = web
        return L.layer_darkpool_levels(ctx), ctx

    def test_identical_uses_dicloak_for_every_window(self):
        web = FakeWeb()
        r, ctx = self.run_layer(web)
        self.assertTrue(r.ok, r.reason)
        chk = r.data["source_check"]
        self.assertEqual((chk["used"], chk["match"], chk["attempts"], chk["dicloak"]), ("dicloak", True, 1, "ok"))
        self.assertEqual({k: w["source"] for k, w in r.data["windows"].items()},
                         {k: "dicloak" for k in ("1D", "2D", "3D", "1W", "1M")})
        self.assertEqual(r.data["per_day"][D]["source"], "dicloak")
        self.assertEqual(r.data["per_day"]["2026-09-24"]["source"], "api")
        self.assertEqual(len(web.batches), 1)   # one paired fetch, all five site requests in it
        self.assertEqual(web.batches[0]["1D"], "/api/flow/levels/TEST/volume-price-group")
        self.assertEqual(web.batches[0]["2D"], "/api/flow/dark/price_levels/TEST?day_range=1")
        self.assertEqual(web.batches[0]["1W"], "/api/flow/dark/price_levels/TEST?day_range=4")
        self.assertEqual(web.batches[0]["1M"], "/api/flow/dark/price_levels/TEST?day_range=20")
        self.assertIn(f"src={D}:dicloak(=api:1D/2D/3D/1W/1M)", r.extra)
        self.assertAlmostEqual(r.data["windows"]["1D"]["centroid_top8"], (100 * 300 + 100.75 * 100) / 400)
        self.assertEqual(r.data["windows"]["2D"]["dark_total"], 410)
        self.assertTrue(os.path.exists(os.path.join(ctx.raw_dir, f"darkpool_levels_dicloak_{D}.json")))
        self.assertTrue(os.path.exists(os.path.join(ctx.raw_dir, f"darkpool_levels_{D}.json")))   # the API's too

    def test_one_window_differs_on_finished_day(self):
        web = FakeWeb([{"1W": site_rows("1W", extra=7)}])
        r, _ = self.run_layer(web)                       # today 09-27 > D: one paired fetch
        chk = r.data["source_check"]
        self.assertEqual((chk["used"], chk["match"], chk["attempts"]), ("mixed", False, 1))
        self.assertEqual(r.data["windows"]["1W"]["source"], "api")
        self.assertEqual(r.data["windows"]["2D"]["source"], "dicloak")
        self.assertEqual(r.data["windows"]["1W"]["dark_total"], 440)   # the API's sum, not the site's 447
        self.assertTrue(chk["windows"]["1W"]["compare"]["one_sided"])
        self.assertIn(f"src={D}:dicloak(1D/2D/3D/1M)+api(1W)", r.extra)
        self.assertTrue(any("1W: DICloak != API" in n for n in r.notes))

    def test_day_differs_uses_api_day(self):
        web = FakeWeb([{"1D": site_rows("1D", extra=7)}])
        r, _ = self.run_layer(web)
        self.assertEqual(r.data["per_day"][D]["source"], "api")
        self.assertEqual(r.data["windows"]["1D"]["dark_total"], 400)

    def test_live_day_retries_until_they_agree(self):
        web = FakeWeb([{"1D": site_rows("1D", extra=7), "2D": site_rows("2D", extra=7)}, {}])
        r, _ = self.run_layer(web, today=D)
        chk = r.data["source_check"]
        self.assertEqual((chk["used"], chk["attempts"]), ("dicloak", 2))
        self.assertIn(",try2)", r.extra)
        web = FakeWeb([{"1M": site_rows("1M", extra=7)}])
        r, _ = self.run_layer(web, today=D)
        self.assertEqual((r.data["source_check"]["used"], r.data["source_check"]["attempts"]), ("mixed", L.WEB_TRIES))

    def test_unavailable_other_session_or_error_uses_api(self):
        r, _ = self.run_layer(FakeWeb(fail="no unusualwhales.com tab in any open DICloak profile"))
        chk = r.data["source_check"]
        self.assertEqual((chk["used"], chk["match"]), ("api", None))
        self.assertIn("unavailable: no unusualwhales.com tab", chk["dicloak"])
        self.assertIn(f"src={D}:api", r.extra)
        self.assertTrue(r.ok)
        self.assertTrue(all(w["source"] == "api" for w in r.data["windows"].values()))
        r, _ = self.run_layer(FakeWeb(d="2026-09-28"))
        self.assertIn("latest session is 2026-09-28", r.data["source_check"]["windows"]["1D"]["dicloak"])
        self.assertEqual(r.data["source_check"]["used"], "api")
        web = FakeWeb([{"1M": "HTTP 500 from the site: 'x'"}], d=D)
        r, _ = self.run_layer(web, today=D)
        self.assertEqual((r.data["source_check"]["used"], r.data["source_check"]["attempts"]), ("mixed", 1))  # no retry
        self.assertEqual(r.data["windows"]["1M"]["source"], "api")
        self.assertTrue(any("1M: DICloak HTTP 500" in n for n in r.notes))

    def test_no_web_and_point_in_time_skip_dicloak(self):
        r, _ = self.run_layer(None)
        self.assertIsNone(r.data["source_check"])
        self.assertNotIn("src=", r.extra)
        self.assertTrue(all(w["source"] == "api" for w in r.data["windows"].values()))
        web = FakeWeb()
        r, _ = self.run_layer(web, cutoff=CUT)
        self.assertEqual(web.batches, [])

    def test_compare_levels(self):
        a = {100.0: [300.0, 100.0], 101.0: [0.0, 0.0]}
        self.assertTrue(L.compare_levels(a, {100.0: [300.0, 100.0]})["match"])   # all-zero buckets ignored
        c = L.compare_levels(a, {100.0: [290.0, 100.0], 102.0: [5.0, 0.0]})
        self.assertEqual((c["match"], c["buckets_differ"], c["one_sided"], c["only_dicloak"]), (False, 2, False, [102.0]))


class DicloakAlert(unittest.TestCase):
    """ZZ 2026-11-22 "如果有不一致的，@我提醒": one @ZZ post per fetch run, each (date, ticker, phase) once."""

    def setUp(self):
        self._sleep, L.WEB_RETRY_SLEEP = L.WEB_RETRY_SLEEP, 0
        self.state = os.path.join(tempfile.mkdtemp(), "alerts.json")
        self.sent = []

    def tearDown(self):
        L.WEB_RETRY_SLEEP = self._sleep

    def check(self, web, today="2026-09-27"):
        ctx, _ = make_ctx(api_levels, today=today)
        ctx.web = web
        return L.layer_darkpool_levels(ctx).data["source_check"]

    def notify(self, checks, now):
        from uwsf import dpalert
        return dpalert.notify(checks, D, now, state_file=self.state, sender=self.sent.append)

    def test_alert_once_per_ticker_and_phase(self):
        bad = self.check(FakeWeb([{"1W": site_rows("1W", extra=7), "1M": site_rows("1M", extra=-3)}]))
        good = self.check(FakeWeb())
        down = self.check(FakeWeb(fail="no unusualwhales.com tab"))
        close = L.datetime(2026, 9, 25, 17, 1, tzinfo=L.NY)
        note = self.notify({"AAA": bad, "BBB": good, "CCC": down}, close)
        self.assertEqual(len(self.sent), 1)
        msg = self.sent[0]
        self.assertTrue(msg.startswith("<@862859550104223764> 暗池价位 DICloak 和 API 不一致（09/25 17:01 取数）"))
        self.assertIn("- AAA 1W（截至 09/25）：", msg)
        self.assertIn("- AAA 1M（截至 09/25）：", msg)
        self.assertIn("一边比另一边新", msg)
        self.assertNotIn("BBB", msg)
        self.assertNotIn("CCC", msg)          # unavailable is not a disagreement
        self.assertIn("alerted @ZZ", note)
        self.assertIsNone(self.notify({"AAA": bad}, close))   # same day, same phase: already alerted
        self.assertEqual(len(self.sent), 1)
        self.notify({"AAA": bad}, L.datetime(2026, 9, 25, 11, 30, tzinfo=L.NY))   # 盘中 is a separate phase
        self.assertEqual(len(self.sent), 2)

    def test_failed_post_is_reported_not_raised(self):
        from uwsf import dpalert
        bad = self.check(FakeWeb([{"2D": site_rows("2D", extra=7)}]))

        def boom(text):
            raise subprocess.TimeoutExpired("openclaw", 120)
        note = dpalert.notify({"AAA": bad}, D, L.datetime(2026, 9, 25, 17, 1, tzinfo=L.NY),
                              state_file=self.state, sender=boom)
        self.assertIn("alert failed", note)
        self.assertFalse(os.path.exists(self.state))   # not marked as alerted: the next run tries again


class SiteHistory(unittest.TestCase):
    """ZZ 2026-11-22 "每天跑，保存在本地": single sessions from the site's windows, saved, used for earlier days."""

    def setUp(self):
        self._sleep, L.WEB_RETRY_SLEEP = L.WEB_RETRY_SLEEP, 0
        self.root = tempfile.mkdtemp()

    def tearDown(self):
        L.WEB_RETRY_SLEEP = self._sleep

    def test_singles_from_cumulative_windows(self):
        from uwsf import sitestore as S
        r0 = {100.0: [5.0, 1.0]}
        r1 = {100.0: [8.0, 1.0], 99.0: [2.0, 2.0]}
        r2 = {100.0: [8.0, 4.0], 99.0: [3.0, 2.0]}
        one, bad = S.singles({0: r0, 1: r1, 2: r2}, ["d1", "d2", "d3"])
        self.assertEqual(one["d3"], {100.0: [5.0, 1.0]})
        self.assertEqual(one["d2"], {100.0: [3.0, 0.0], 99.0: [2.0, 2.0]})
        self.assertEqual(one["d1"], {100.0: [0.0, 3.0], 99.0: [1.0, 0.0]})
        self.assertEqual(bad, {})
        one, bad = S.singles({0: r1, 1: r0}, ["d1", "d2"])          # a window smaller than the one before
        self.assertIn("negative", bad["d1"])
        self.assertNotIn("d1", one)

    def test_put_get_and_session_over(self):
        from uwsf import sitestore as S
        self.assertEqual(S.put("TEST", {"2026-09-24": ({99.0: [10.0, 5.0], 98.0: [0.0, 0.0]}, "t", "day_range 1-0")},
                               self.root), ["2026-09-24"])
        self.assertEqual(S.get("TEST", "2026-09-24", self.root), {99.0: [10.0, 5.0]})
        self.assertIsNone(S.get("TEST", "2026-09-23", self.root))
        self.assertEqual(S.put("TEST", {"2026-09-24": ({99.0: [10.0, 5.0]}, "t2", "x")}, self.root), [])   # unchanged
        self.assertFalse(S.session_over(D, L.datetime(2026, 9, 25, 17, 0, tzinfo=L.NY)))
        self.assertTrue(S.session_over(D, L.datetime(2026, 9, 25, 20, 30, tzinfo=L.NY)))

    def save_days(self, extra_on=None):
        from uwsf import sitestore as S
        tables = {}
        for d in DAYS[:-1]:
            lv = L._levels(api_levels("", {"date": d})["data"])
            if d == extra_on:
                lv[99.0][0] += 1
            tables[d] = (lv, "t", "day_range")
        S.put("TEST", tables, self.root)

    def layer(self, web=None, cutoff=None, today="2026-09-27"):
        ctx, _ = make_ctx(api_levels, today=today, cutoff=cutoff)
        ctx.web, ctx.store = web, self.root
        return L.layer_darkpool_levels(ctx)

    def test_earlier_days_from_saved_site_tables(self):
        self.save_days()
        r = self.layer(FakeWeb())
        self.assertEqual([r.data["per_day"][d]["source"] for d in DAYS], ["dicloak"] * 5)
        self.assertTrue(all(w["source"] == "dicloak" for w in r.data["windows"].values()))
        self.assertIn("site_days=4/4", r.extra)
        self.assertTrue(all(x["match"] for x in r.data["source_check"]["days"].values()))

    def test_saved_day_differs_uses_api_and_alerts(self):
        from uwsf import dpalert
        self.save_days(extra_on="2026-09-23")
        r = self.layer(FakeWeb())
        self.assertEqual(r.data["per_day"]["2026-09-23"]["source"], "api")
        self.assertEqual(r.data["windows"]["3D"]["source"], "dicloak")   # the site's own 3D table matched the API sum
        self.assertEqual(r.data["windows"]["2D"]["source"], "dicloak")
        self.assertIn("site_days=3/4", r.extra)
        self.assertTrue(any("2026-09-23 single day: saved DICloak table != API" in n for n in r.notes))
        items = dpalert.mismatches("TEST", r.data["source_check"])
        self.assertEqual([(i["label"], i["date"]) for i in items], [("day", "2026-09-23")])
        self.assertIn("- TEST 09/23 单日：", dpalert.message(items, "11/23 17:01"))

    def test_point_in_time_uses_saved_days_without_the_site(self):
        self.save_days()
        web = FakeWeb()
        r = self.layer(web, cutoff=CUT)   # windows end at 09-24; the site is not asked
        self.assertEqual(web.batches, [])
        self.assertEqual(r.data["windows"]["2D"]["source"], "dicloak")
        self.assertNotIn("src=", r.extra)
        self.assertIn("site_days=", r.extra)


class ZoeyChrome(unittest.TestCase):
    """ZZ 2026-11-30 "If dicloak没有开着，就去zoey chrome profile fetch uw": the site through Zoey's Chrome when DICloak
    can't, labelled by the browser it came through."""

    def setUp(self):
        from uwsf import uwweb
        self.W = uwweb
        self._sleep, L.WEB_RETRY_SLEEP = L.WEB_RETRY_SLEEP, 0
        self._saved = (uwweb._db, uwweb._chrome, uwweb._chrome_profile_dir, uwweb.OPEN_TAB_POLL)
        self._saved_launch = (uwweb._launch_zoey_window, uwweb._restore_front, uwweb.OPEN_WINDOW_WAIT)
        uwweb.OPEN_TAB_POLL = 0
        uwweb._chrome_profile_dir = lambda name: "Profile 1" if name == "Zoey" else None
        self.launched = []   # no test ever starts Chrome: opening a Zoey window is faked (see launch_adds)
        uwweb._launch_zoey_window = lambda profile_dir, url: self.launched.append((profile_dir, url))
        uwweb._restore_front = lambda front: None
        self.tmp = tempfile.mkdtemp()
        self.state = os.path.join(self.tmp, "uwweb_state.json")

    def tearDown(self):
        L.WEB_RETRY_SLEEP = self._sleep
        self.W._db, self.W._chrome, self.W._chrome_profile_dir, self.W.OPEN_TAB_POLL = self._saved
        self.W._launch_zoey_window, self.W._restore_front, self.W.OPEN_WINDOW_WAIT = self._saved_launch

    # -- fakes of dicloak_browser and nightwatch/chrome_tabs ------------------------------------------------------
    def fake_db(self, tabs=(), logged_in=True):
        import types

        class BrowserError(Exception):
            pass
        db = types.SimpleNamespace(BrowserError=BrowserError, TabGone=type("TabGone", (BrowserError,), {}),
                                   NotAuthorized=type("NotAuthorized", (BrowserError,), {}),
                                   JavaScriptOff=type("JavaScriptOff", (BrowserError,), {}),
                                   NotAnswering=type("NotAnswering", (BrowserError,), {}), codes=[])
        db.browser_pids = lambda: sorted({t.pid for t in tabs})
        db.list_tabs = lambda timeout=5: list(tabs)
        db.profile_dir = lambda pid: f"/dicloak/{pid}"

        def run_js(tab, code, timeout=30, url_prefix=""):
            db.codes.append(code)
            return "true" if logged_in else "false"
        db.run_js = run_js
        self.W._db = lambda: db
        return db

    def fake_chrome(self, tabs, zoey_windows):
        import dataclasses
        import types

        @dataclasses.dataclass(frozen=True)
        class Tab:
            window_id: int
            tab_id: int
            url: str
            title: str
            active: bool
            window_index: int
            incognito: bool

        class ChromeError(RuntimeError):
            pass
        ct = types.SimpleNamespace(Tab=Tab, ChromeError=ChromeError, JsDisabled=type("JsDisabled", (ChromeError,), {}),
                                   ChromeTimeout=type("ChromeTimeout", (ChromeError,), {}),
                                   tabs=[Tab(*t) for t in tabs], codes=[], opened=[], closed=[])
        ct.profile_windows = lambda sessions_dir: set(zoey_windows) if str(sessions_dir).endswith(
            "Profile 1/Sessions") else set()
        ct.list_tabs = lambda timeout=30: list(ct.tabs)

        def run_js(tab, js, timeout=60):
            ct.codes.append(js)
            return "true"

        def open_tab(window_id, url, timeout=15):
            ct.opened.append((window_id, url))
            ct.tabs.append(Tab(window_id, 900, url, "", False, 1, False))
            return 900
        ct.run_js, ct.open_tab = run_js, open_tab
        ct.close_tab = lambda tab, select=None, timeout=15: ct.closed.append(tab.tab_id)
        self.W._chrome = lambda: ct
        return ct

    UW, OTHER = "https://unusualwhales.com/dashboard", "https://example.com/"

    def dtab(self, url, pid=11):
        import types
        return types.SimpleNamespace(pid=pid, window="w", id="t", url=url, title="")

    # -- the browser choice ----------------------------------------------------------------------------------------
    def test_dicloak_closed_uses_zoeys_uw_tab(self):
        self.fake_db()   # DICloak has no profile open
        ct = self.fake_chrome([(2, 21, self.UW, "", True, 1, False),     # another profile's UW tab: not Zoey's
                               (1, 11, self.OTHER, "", True, 2, False),
                               (1, 12, self.UW, "", False, 2, False)], zoey_windows={1})
        w = self.W.UWWeb(state_file=self.state)
        tab = w._find_tab()
        self.assertEqual((w.via, tab.window_id, tab.tab_id), ("zoey", 1, 12))
        self.assertIn("location.href.indexOf", ct.codes[-1])   # the login check runs only while on the site
        self.assertIn(self.W.OFF_SITE, ct.codes[-1])
        self.assertEqual(ct.opened, [])

    def test_dicloak_open_is_used_first(self):
        db = self.fake_db([self.dtab(self.UW)])
        ct = self.fake_chrome([(1, 12, self.UW, "", True, 1, False)], zoey_windows={1})
        w = self.W.UWWeb(state_file=self.state)
        w._find_tab()
        self.assertEqual(w.via, "dicloak")
        self.assertEqual(ct.codes, [])
        self.assertTrue(db.codes)

    def test_dicloak_logged_out_falls_back_to_zoey(self):
        self.fake_db([self.dtab(self.UW)], logged_in=False)
        self.fake_chrome([(1, 12, self.UW, "", True, 1, False)], zoey_windows={1})
        w = self.W.UWWeb(state_file=self.state)
        w._find_tab()
        self.assertEqual(w.via, "zoey")

    def launch_adds(self, ct, window_id, tab_id):
        """Fake `open --profile-directory`: the robots.txt tab shows up in window `window_id`."""
        def launch(profile_dir, url):
            self.launched.append((profile_dir, url))
            ct.tabs.append(ct.Tab(window_id, tab_id, url, "", False, 1, False))
        self.W._launch_zoey_window = launch

    def test_both_unavailable_says_why_for_each(self):
        self.fake_db()
        self.fake_chrome([(2, 21, self.UW, "", True, 1, False)], zoey_windows=set())   # Zoey has no window open
        w = self.W.UWWeb(open_tab=False, state_file=self.state)   # not allowed to open one
        with self.assertRaises(self.W.WebUnavailable) as e:
            w.start({"r": "/x"})
        self.assertEqual(str(e.exception), "DICloak: no DICloak profile is open; Zoey Chrome: no Zoey window is open in Chrome")
        self.assertIsNone(w.via)
        with self.assertRaises(self.W.WebUnavailable):   # fails fast afterwards
            w.start({"r": "/x"})

    def test_zoey_without_uw_tab_opens_a_light_one_and_closes_it(self):
        self.fake_db()
        ct = self.fake_chrome([(1, 11, self.OTHER, "", True, 1, False)], zoey_windows={1})
        w = self.W.UWWeb(state_file=self.state)
        tab = w._find_tab()
        self.assertEqual(ct.opened, [(1, "https://unusualwhales.com/robots.txt")])
        self.assertEqual((w.via, tab.tab_id), ("zoey", 900))
        w.close()
        w.close()
        self.assertEqual(ct.closed, [900])   # only the tab we opened, once
        ct2 = self.fake_chrome([(1, 11, self.OTHER, "", True, 1, False)], zoey_windows={1})
        with self.assertRaises(self.W.WebUnavailable):
            self.W.UWWeb(open_tab=False, state_file=self.state)._find_tab()
        self.assertEqual(ct2.opened, [])

    # -- ZZ 2026-12-01 "你自己打开不行吗" → "加": no Zoey window / Chrome not running -> open one ----------------------
    def test_zoey_without_window_opens_one_and_closes_its_tab(self):
        self.fake_db()
        ct = self.fake_chrome([(2, 21, self.UW, "", True, 1, False)], zoey_windows=set())   # only another profile's window
        self.launch_adds(ct, 5, 950)
        w = self.W.UWWeb(state_file=self.state)
        tab = w._find_tab()
        self.assertEqual(self.launched, [("Profile 1", "https://unusualwhales.com/robots.txt")])
        self.assertEqual((w.via, tab.window_id, tab.tab_id), ("zoey", 5, 950))
        self.assertEqual(ct.opened, [])          # not a tab in someone else's window
        w.close()
        w.close()
        self.assertEqual(ct.closed, [950])       # only the tab we opened, once (its window goes with it)

    def test_chrome_not_running_is_started(self):
        self.fake_db()
        ct = self.fake_chrome([], zoey_windows=set())
        listed = {"n": 0}

        def list_tabs(timeout=30):
            listed["n"] += 1
            if not self.launched:
                raise ct.ChromeError("Google Chrome is not running")
            return list(ct.tabs)
        ct.list_tabs = list_tabs
        self.launch_adds(ct, 7, 970)
        w = self.W.UWWeb(state_file=self.state)
        tab = w._find_tab()
        self.assertEqual((w.via, tab.tab_id, len(self.launched)), ("zoey", 970, 1))
        ct2 = self.fake_chrome([], zoey_windows=set())

        def not_running(timeout=30):
            raise ct2.ChromeError("Google Chrome is not running")
        ct2.list_tabs = not_running
        self.launched.clear()
        with self.assertRaises(self.W.WebUnavailable):   # not allowed to open: Chrome stays closed
            self.W.UWWeb(open_tab=False, state_file=self.state)._find_tab()
        self.assertEqual(self.launched, [])

    def test_opened_window_without_the_page_gives_up(self):
        self.fake_db()
        self.fake_chrome([(2, 21, self.UW, "", True, 1, False)], zoey_windows=set())
        self.W.OPEN_WINDOW_WAIT = 0   # the launch adds nothing
        with self.assertRaises(self.W.WebUnavailable) as e:
            self.W.UWWeb(state_file=self.state)._find_tab()
        self.assertIn("opened a Zoey window in Chrome but its unusualwhales.com page did not show up", str(e.exception))
        self.assertEqual(len(self.launched), 1)

    # -- labels ----------------------------------------------------------------------------------------------------
    def test_layer_labels_windows_by_browser(self):
        ctx, _ = make_ctx(api_levels)
        ctx.web = FakeWeb(via="zoey")
        r = L.layer_darkpool_levels(ctx)
        chk = r.data["source_check"]
        self.assertEqual((chk["used"], chk["via"], chk["match"]), ("zoey", "zoey", True))
        self.assertEqual({w["source"] for w in r.data["windows"].values()}, {"zoey"})
        self.assertEqual(r.data["per_day"][D]["source"], "zoey")
        self.assertIn(f"src={D}:zoey(=api:1D/2D/3D/1W/1M)", r.extra)
        self.assertTrue(os.path.exists(os.path.join(ctx.raw_dir, f"darkpool_levels_zoey_{D}.json")))
        ctx.web = FakeWeb([{"1W": site_rows("1W", extra=7)}], via="zoey")
        r = L.layer_darkpool_levels(ctx)
        self.assertIn(f"src={D}:zoey(1D/2D/3D/1M)+api(1W)", r.extra)
        self.assertTrue(any("1W: Zoey Chrome != API" in n for n in r.notes))
        from uwsf import dpalert
        msg = dpalert.message(dpalert.mismatches("AAA", r.data["source_check"]), "11/30 17:01")
        self.assertTrue(msg.startswith("<@862859550104223764> 暗池价位 Zoey Chrome 和 API 不一致（11/30 17:01 取数）"))
        self.assertIn("Zoey Chrome 暗池量比 API", msg)

    def test_saved_days_keep_their_browser(self):
        from uwsf import dpalert
        from uwsf import sitestore as S
        root = os.path.join(self.tmp, "store")
        for d in DAYS[:-1]:
            lv = L._levels(api_levels("", {"date": d})["data"])
            if d == "2026-09-21":
                lv[99.0][0] += 1   # differs from the API
            S.put("TEST", {d: (lv, "t", "day_range")}, root, via=None if d == "2026-09-22" else "zoey")
        self.assertEqual(S.load("TEST", root)["2026-09-23"]["via"], "zoey")
        self.assertNotIn("via", S.load("TEST", root)["2026-09-22"])
        ctx, _ = make_ctx(api_levels, cutoff=CUT)   # windows end at 09-24: saved days only, the site not asked
        ctx.store = root
        r = L.layer_darkpool_levels(ctx)
        src = {d: r.data["per_day"][d]["source"] for d in DAYS[:-1]}
        self.assertEqual(src, {"2026-09-21": "api", "2026-09-22": "dicloak", "2026-09-23": "zoey", "2026-09-24": "zoey"})
        self.assertEqual(r.data["windows"]["1D"]["source"], "zoey")
        self.assertEqual(r.data["windows"]["3D"]["source"], "dicloak+zoey")
        self.assertEqual(r.data["windows"]["1W"]["source"], "api")   # 09-21 is the API's
        self.assertTrue(any("2026-09-21 single day: saved Zoey Chrome table != API" in n for n in r.notes))
        items = dpalert.mismatches("TEST", r.data["source_check"])
        self.assertEqual([(i["date"], i["via"]) for i in items], [("2026-09-21", "zoey")])
        both = items + [dpalert.item("BBB", "day", "2026-09-21", r.data["source_check"]["days"]["2026-09-21"]["compare"])]
        self.assertIn("暗池价位 DICloak / Zoey Chrome 和 API 不一致", dpalert.message(both, "11/30 20:31"))


class BriefDirectional(unittest.TestCase):
    """template_inputs.options.directional: what is taken out of UW's day net premium is capped the way UW caps it."""

    def test_removed_prints_are_capped_at_uw_cap(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
        import brief
        tr = lambda typ, side, prem, cond, code: {"type": typ, "dte": 20, "side": side, "premium": prem, "cond": cond,
                                                  "code": code, "sweep": False, "sym": "X", "size": 10, "open_interest": 5}
        layers = {
            # UW's day figure already holds the $58M floor put as -$2M (its cap) plus the regular +$0.3M and others
            "options-volume": {"data": {"series": [{"date": "2026-12-02", "net_put_premium": -1_000_000.0,
                                                    "net_call_premium": 500_000.0}]}},
            "option-trades": {"data": {"trades": [tr("put", "bid", 58_000_000.0, "floor", "slft"),
                                                  tr("put", "ask", 300_000.0, "regular", "auto"),
                                                  tr("call", "ask", 700_000.0, "sl_cross", "slcn")]}},
        }
        d = brief.template_inputs({"target_date": "2026-12-02", "derived": {}}, layers)["options"]["directional"]
        self.assertTrue(d["filtered"])
        self.assertEqual(d["removed"]["net_put_premium"], -brief.UW_NET_PREMIUM_CAP)     # not -58M
        self.assertEqual(d["net_put_premium"], 1_000_000.0)                              # -1M - (-2M)
        self.assertEqual(d["removed"]["net_call_premium"], 700_000.0)                    # under the cap: unchanged
        self.assertEqual(d["net_call_premium"], -200_000.0)


class MenthorQSource(unittest.TestCase):
    """ZZ 2026-12-03 "以后gex dex vex用menthorq取的，不要用uw api的": dealer inputs from MenthorQ, no UW fallback."""
    RAW = {
        "matrix": {"timestamp": "2026-12-02T21:00:00", "spot_price": 100.0,
                   "totals": {"net_gex": 20.0, "abs_gex": 100.0, "net_dex": 5.0, "abs_dex": 50.0, "net_vex": None}},
        "levels": {"hvl": 95.0, "call_resistance": 110.0, "put_support": 90.0, "gex_1": 100.0},
        "strikes": {"strikes": [
            {"strike_price": 60.0, "net_gex": -1.0, "abs_gex": 1.0, "net_dex": -1.0},          # outside +/-30%: dropped
            {"strike_price": 90.0, "net_gex": -8.0, "abs_gex": 12.0, "net_dex": -2.0},         # call 2, put -10
            {"strike_price": 95.0, "net_gex": -2.0, "abs_gex": 6.0, "net_dex": 1.0},           # call 2, put -4
            {"strike_price": 105.0, "net_gex": 4.0, "abs_gex": 8.0, "net_dex": -10.0},         # call 6, put -2
            {"strike_price": 110.0, "net_gex": 9.0, "abs_gex": 11.0, "net_dex": -6.0},         # call 10, put -1
            {"strike_price": 115.0, "net_gex": 1.0, "abs_gex": 1.0, "net_dex": -2.0},
            {"strike_price": 120.0, "net_gex": 1.0, "abs_gex": 1.0, "net_dex": 3.0}]},
        "series": {"data": [{"date": "2026-12-02", "metrics": {"net_gex": 20.0, "net_dex": 5.0}},
                            {"date": "2026-12-01", "metrics": {"net_gex": -3.0, "net_dex": 1.0}}]},
    }

    def parsed(self, freq="eod"):
        from uwsf import menthorq as MQ
        return MQ.parse(self.RAW, "2026-12-02", freq, MQ.et_of(self.RAW["matrix"]["timestamp"]))

    def test_parse(self):
        from uwsf import menthorq as MQ
        self.assertEqual(MQ.et_of("2026-12-02T21:00:00").strftime("%Y-%m-%d %H:%M"), "2026-12-02 16:00")
        p = self.parsed()
        self.assertEqual(p["snapshot_et"], "2026-12-02 16:00")
        self.assertEqual([r[0] for r in p["strikes"]["rows"]], [90.0, 95.0, 105.0, 110.0, 115.0, 120.0])
        self.assertEqual((p["totals"]["call_gex"], p["totals"]["put_gex"]), (60.0, -40.0))
        self.assertEqual([r["date"] for r in p["net_gex_series"]], ["2026-12-01", "2026-12-02"])
        self.assertEqual(p["levels"]["hvl"], 95.0)

    def test_intraday_row_replaces_d(self):
        p = self.parsed("intraday")
        self.assertEqual(p["net_gex_series"][-1], {"date": "2026-12-02", "net_gex": 20.0, "net_dex": 5.0, "intraday": "16:00"})
        self.assertEqual(len(p["net_gex_series"]), 2)

    def test_dealer_inputs(self):
        import brief
        layers = {"menthorq": {"status": "RAN", "data": self.parsed()}}
        d = brief.dealer_inputs(layers, 100.0)
        self.assertEqual(d["gamma_flip"]["hvl"], 95.0)
        self.assertEqual(d["walls"]["call_resistance"], 110.0)
        self.assertEqual(d["put_gamma_nodes_below_spot"][0], [90.0, -10.0])
        self.assertEqual(d["call_gamma_nodes_above_spot"][0], [110.0, 10.0])
        self.assertEqual((d["dex_above_spot"]["dense_low"], d["dex_above_spot"]["dense_high"]), (105.0, 110.0))
        self.assertEqual(d["dex_above_spot"]["first_positive_above_dense"], 120.0)
        self.assertEqual(d["net_gex_series"][-1]["net_gex"], 20.0)

    def test_missing_falls_back_to_uw(self):
        """ZZ 2026-12-07 "mq没有就用uw api": the pre-12-03 UW inputs under the MenthorQ keys."""
        import brief
        layers = {"menthorq": {"status": "FAIL", "reason": "MenthorQ: no DICloak profile is open"},
                  "greek-exposure": {"status": "RAN", "data": {
                      "today": {"net_gamma": -5.0, "call_gamma": 10.0, "put_gamma": -15.0, "net_delta": -7.0},
                      "series_21d": [{"date": "2026-12-01", "net_gamma": 3.0, "net_delta": 1.0},
                                     {"date": "2026-12-02", "net_gamma": -5.0, "net_delta": -7.0}]}},
                  "gex-levels": {"status": "RAN", "data": {
                      "latest": {"time": "2026-12-02T19:20:00Z", "gamma_flip": 97.0, "call_wall": 105.0, "put_wall": 95.0},
                      "latest_oi": {"gamma_flip": 99.0, "call_wall": 110.0, "put_wall": 90.0}}},
                  "greek-exposure-strike": {"status": "RAN", "data": {
                      "columns": ["strike", "call_gex", "put_gex", "net_gex", "call_dex", "put_dex", "net_dex"],
                      "strikes": [[90.0, 2.0, -10.0, -8.0, 0, 0, -2.0], [95.0, 2.0, -4.0, -2.0, 0, 0, 1.0],
                                  [105.0, 6.0, -2.0, 4.0, 0, 0, -10.0], [110.0, 10.0, -1.0, 9.0, 0, 0, -6.0],
                                  [115.0, 1.0, 0.0, 1.0, 0, 0, -2.0], [120.0, 1.0, 0.0, 1.0, 0, 0, 3.0]]}}}
        d = brief.dealer_inputs(layers, 100.0)
        self.assertEqual(d["source"], "uw")
        self.assertNotIn("missing", d)
        self.assertIn("DICloak", d["fallback_reason"])
        self.assertEqual(d["totals"]["net_gex"], -5.0)                       # rule 2 input: UW net gamma
        self.assertEqual((d["gamma_flip"]["hvl"], d["gamma_flip"]["uw_oi"]), (97.0, 99.0))   # rule 1: vol flip
        self.assertEqual((d["walls"]["call_resistance"], d["walls"]["put_support"]), (110.0, 90.0))
        self.assertEqual(d["net_gex_series"][-1], {"date": "2026-12-02", "net_gex": -5.0, "net_dex": -7.0})
        self.assertEqual(d["put_gamma_nodes_below_spot"][0], [90.0, -10.0])
        self.assertEqual(d["call_gamma_nodes_above_spot"][0], [110.0, 10.0])
        self.assertEqual((d["dex_above_spot"]["dense_low"], d["dex_above_spot"]["dense_high"]), (105.0, 110.0))
        self.assertEqual(d["dex_above_spot"]["first_positive_above_dense"], 120.0)
        self.assertEqual(brief.menthorq(layers), {"missing": "MenthorQ: no DICloak profile is open"})

    def test_missing_everywhere(self):
        import brief
        layers = {"menthorq": {"status": "FAIL", "reason": "MenthorQ: no DICloak profile is open"}}
        d = brief.dealer_inputs(layers, 100.0)
        self.assertIn("DICloak", d["missing"])
        self.assertEqual(d["net_gex_series"], [])
        self.assertIsNone(d["gamma_flip"]["hvl"])

    def test_layer_refuses_point_in_time(self):
        from datetime import datetime, timezone
        ctx = make_ctx(lambda p, q: {}, cutoff=datetime(2026, 9, 25, 15, 0, tzinfo=timezone.utc))[0]
        r = L.layer_menthorq(ctx)
        self.assertFalse(r.ok)
        self.assertIn("point-in-time", r.reason)

    def test_core_layers(self):
        self.assertIn("menthorq", L.CORE_LAYERS)
        self.assertNotIn("greek-exposure", L.CORE_LAYERS)
        self.assertNotIn("gex-levels", L.CORE_LAYERS)


if __name__ == "__main__":
    unittest.main()
