"""MenthorQ GEX / DEX for the short scan (ZZ 2026-12-03: "以后gex dex vex用menthorq取的，不要用uw api的").

Read through the logged-in MenthorQ dashboard tab in DICloak with workspace-claw-general/menthorq_gex/mq_api.py: every
request is made by that tab with the dashboard's own session (Apple Events), nothing is copied out of the browser.
Needs the MenthorQ DICloak profile open and logged in, with View > Developer > Allow JavaScript from Apple Events on.

One snapshot per ticker, of the session D:
- eod when MenthorQ's close snapshot (16:00 ET) is D; otherwise, while D is still today, the latest intraday snapshot
  of D (every 5 minutes, 08:00 then 09:35-15:55 ET). Anything older is refused (MQUnavailable): MenthorQ keeps only
  the newest per-strike numbers, so a past session cannot be re-read.
- `/options/matrix/{T}`: spot, totals (net / abs GEX and DEX). abs = sum over expiry x strike of |call| + |put|, so the
  call side is (abs + net) / 2 and the put side -(abs - net) / 2 (UW's call_gamma / put_gamma).
- `/gamma-levels/{T}/{eod|intraday}`: Call Resistance, Put Support, HVL (MenthorQ's gamma flip), their 0DTE versions,
  gex_1..10, 1-day range.
- `/options/net-gex-all-exp/{T}`: per strike over all expirations: net / abs GEX, net / abs DEX, call / put OI.
- `/metrics/{T}/gex-dex/eod?limit=6`: total net GEX / DEX per close with 1y percentiles (the day-over-day series).
Units: dollars. DEX = OI x delta x 100 x spot, calls +, puts - (holder's sign, as UW's).

VEX: MenthorQ's "VEX" is vega exposure (the dashboard: "Net VEX - Net vega exposure"), not vanna. It is only in its
by-participant ("tagged") data, which covers index names like SPX; for single stocks net_vex / abs_vex are null
(IBM / SPX standard matrix, 2026-12-03). The scan reads no VEX.
"""
from __future__ import annotations

import importlib.util
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple
from zoneinfo import ZoneInfo

MQ_API = os.environ.get("UWSF_MQ_API", "/Users/yuwang/.openclaw/workspace-claw-general/menthorq_gex/mq_api.py")
NY = ZoneInfo("America/New_York")
SERIES_DAYS = 6
STRIKE_BAND = 0.3   # per-strike rows kept: spot +/- 30% (the brief's ±20% nodes and the DEX zone up to +30%)
LEVEL_KEYS = ("call_resistance", "put_support", "hvl", "call_resistance_0dte", "put_support_0dte", "hvl_0dte",
              "gamma_wall_0dte", "max_1d", "min_1d") + tuple(f"gex_{i}" for i in range(1, 11))
STRIKE_COLUMNS = ["strike", "net_gex", "abs_gex", "net_dex", "abs_dex", "oi_call", "oi_put"]


class MQUnavailable(Exception):
    """MenthorQ could not give D's numbers (DICloak / tab / login / stale snapshot); the reason is the message."""


_mod = None
_client = None


def _api():
    global _mod
    if _mod is None:
        if not os.path.exists(MQ_API):
            raise MQUnavailable(f"mq_api.py not found at {MQ_API}")
        spec = importlib.util.spec_from_file_location("_uwsf_mq_api", MQ_API)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["_uwsf_mq_api"] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        _mod = mod
    return _mod


def _get(paths: Dict[str, str]) -> Dict[str, Any]:
    global _client
    mq = _api()
    try:
        if _client is None:
            _client = mq.MenthorQ(verbose=False)
        return _client.get_many(paths, timeout=120)
    except mq.MQError as e:   # NoTab / NotLoggedIn / API errors all derive from MQError
        raise MQUnavailable(str(e)) from None


def et_of(ts: Optional[str]) -> Optional[datetime]:
    """MenthorQ snapshot times are UTC without a zone ("2026-12-02T21:00:00" = 16:00 ET)."""
    if not ts:
        return None
    dt = datetime.fromisoformat(str(ts).replace("Z", "")[:19]).replace(tzinfo=timezone.utc)
    return dt.astimezone(NY)


def _paths(T: str, freq: str) -> Dict[str, str]:
    return {"matrix": f"/options/matrix/{T}?frequency={freq}",
            "levels": f"/gamma-levels/{T}/{freq}",
            "strikes": f"/options/net-gex-all-exp/{T}?frequency={freq}"}


def snapshot(T: str, D: str, today: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(MenthorQ's GEX / DEX for T on session D, the responses as received); see the module doc."""
    raw = _get({**_paths(T, "eod"), "series": f"/metrics/{T}/gex-dex/eod?limit={SERIES_DAYS}"})
    freq = "eod"
    snap_et = et_of((raw.get("matrix") or {}).get("timestamp"))
    if (snap_et is None or snap_et.date().isoformat() != D) and D == today:
        raw.update(_get(_paths(T, "intraday")))   # D's close snapshot not out yet: the latest one of D
        freq = "intraday"
        snap_et = et_of((raw.get("matrix") or {}).get("timestamp"))
    if snap_et is None or snap_et.date().isoformat() != D:
        raise MQUnavailable(f"MenthorQ's newest {freq} snapshot is {snap_et:%Y-%m-%d %H:%M} ET, not {D}"
                            if snap_et else f"MenthorQ gave no {freq} snapshot time")
    return parse(raw, D, freq, snap_et), raw


def parse(raw: Dict[str, Any], D: str, freq: str, snap_et: datetime) -> Dict[str, Any]:
    matrix, levels = raw.get("matrix") or {}, raw.get("levels") or {}
    tot = matrix.get("totals") or {}
    net, ab = tot.get("net_gex"), tot.get("abs_gex")
    spot = matrix.get("spot_price")
    strikes = []
    for s in (raw.get("strikes") or {}).get("strikes") or []:
        k = s.get("strike_price")
        if k is None or (spot and not spot * (1 - STRIKE_BAND) <= k <= spot * (1 + STRIKE_BAND)):
            continue
        strikes.append([k, s.get("net_gex"), s.get("abs_gex"), s.get("net_dex"), s.get("abs_dex"),
                        s.get("oi_call"), s.get("oi_put")])
    strikes.sort(key=lambda r: r[0])
    series = []
    for x in (raw.get("series") or {}).get("data") or []:
        m = x.get("metrics") or {}
        if x.get("date") and x["date"] <= D:
            series.append({"date": x["date"], "net_gex": m.get("net_gex"), "net_dex": m.get("net_dex"),
                           "net_gex_percentile_1y": m.get("net_gex_percentile_1y")})
    series.sort(key=lambda r: r["date"])
    if freq == "intraday":   # D's own row = this snapshot (the eod series ends the session before)
        series = [r for r in series if r["date"] < D] + [{"date": D, "net_gex": net, "net_dex": tot.get("net_dex"),
                                                          "intraday": f"{snap_et:%H:%M}"}]
    return {
        "source": "menthorq", "frequency": freq, "snapshot_et": f"{snap_et:%Y-%m-%d %H:%M}", "spot": spot,
        "totals": {"net_gex": net, "abs_gex": ab, "net_dex": tot.get("net_dex"), "abs_dex": tot.get("abs_dex"),
                   "call_gex": (ab + net) / 2 if (ab is not None and net is not None) else None,
                   "put_gex": -(ab - net) / 2 if (ab is not None and net is not None) else None},
        "levels": {k: levels.get(k) for k in LEVEL_KEYS},
        "net_gex_series": series[-SERIES_DAYS:],
        "strikes": {"columns": STRIKE_COLUMNS, "rows": strikes,
                    "band": f"spot +/- {STRIKE_BAND:.0%}", "basis": "open interest, all expirations"},
    }
