"""Per-layer fetchers and normalizers.

Every layer returns a LayerResult. Layers only fetch and reshape data; they never
emit trading verdicts (squeeze veto, circuit breaker, fingerprints are phase 2).

Payload quirks handled here (SHORT_ENGINE.md §7 plus what live testing showed):
- greek-exposure / SI / short-volume / short-data: pick the row for the target
  date (max date <= D), never the first or last row.
- short-volume rows live under `si`; gex-levels `data` is a dict; flow-per-strike
  is a bare list; option-contract historic rows live under `chains`.
- ohlc/1d comes back newest-first with three rows per day (pr / r / po).
- darkpool price-levels numbers arrive as strings.
- darkpool / lit-flow ignore `date` once `older_than` is set, so pagination
  filters by New York trade date and stops when it crosses into the prior day.
- option flow strikes are cross-checked against the OCC symbol and never used
  to place walls (walls come from gex-levels only).
- spot comes from the dark pool NBBO midpoint, not `underlying_price`.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import urllib.parse
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from zoneinfo import ZoneInfo

from .client import UWError
from .conditions import REPORT_BUCKET, cond_class, flow_group, is_directional

NY = ZoneInfo("America/New_York")
PAGE = 500

# ZZ 2026-12-03 "以后gex dex vex用menthorq取的，不要用uw api的": menthorq replaced gex-levels + greek-exposure (still
# fetched as supplemental layers; nothing in the brief reads them)
CORE_LAYERS = [
    "darkpool-levels", "darkpool", "option-trades", "menthorq",
    "short-interest", "short-volume", "short-data",
]

SECTOR_ETF = {
    "Technology": "XLK", "Communication Services": "XLC", "Consumer Cyclical": "XLY",
    "Consumer Defensive": "XLP", "Energy": "XLE", "Financial Services": "XLF",
    "Healthcare": "XLV", "Industrials": "XLI", "Real Estate": "XLRE",
    "Basic Materials": "XLB", "Utilities": "XLU",
}

SCREENER_FIELDS = [
    "ticker", "date", "sector", "industry_type", "marketcap", "close",
    "one_day_perc", "one_week_perc", "one_month_perc", "three_month_perc",
    "week_52_high", "week_52_low", "atr_14", "relative_volume", "avg30_volume",
    "iv30d", "iv30d_1d", "iv30d_1w", "iv30d_1m", "iv_rank", "iv_rank_1m",
    "iv_percentile_1m", "iv_percentile_1y", "realized_volatility",
    "implied_move_perc", "implied_move_perc_30",  # short_int omitted: returns 0 while interest-float/v2 has data
    "call_open_interest", "put_open_interest", "prev_call_oi", "prev_put_oi",
    "avg_30_day_call_oi", "avg_30_day_put_oi", "call_volume", "put_volume",
    "avg_30_day_call_volume", "avg_30_day_put_volume", "net_call_premium",
    "net_put_premium", "net_premium", "bullish_premium", "bearish_premium",
    "cum_dir_delta", "cum_dir_gamma", "cum_dir_vega", "gex_daily_net_gex",
    "gex_daily_call_gex", "gex_daily_put_gex", "gex_net_change", "gex_perc_change",
    "gex_ratio", "gex_daily_net_delta", "etf_share_flow", "next_earnings_date", "er_time",
]

# Opening / closing auction reports and crosses are not negotiated block prints.
AUCTION_SALE_CONDS = {"nasdaq_official_close_price", "nasdaq_official_opening_price", "cross_trade"}
AUCTION_TRADE_CODES = {"opening_print", "closing_print"}

ROLL_SHAPES = {
    "call_vertical_spread", "put_vertical_spread", "call_diagonal_spread",
    "put_diagonal_spread", "call_calendar", "put_calendar",
}


# --------------------------------------------------------------------------- helpers
def num(x: Any) -> Optional[float]:
    if x is None or x == "":
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def inum(x: Any) -> Optional[int]:
    v = num(x)
    return int(round(v)) if v is not None else None


_TS = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(\.\d+)?\s*(Z|UTC|[+-]\d{2}(?::?\d{2})?)?$")


def parse_ts(s: Any) -> Optional[datetime]:
    if not s:
        return None
    m = _TS.match(str(s).strip())
    if not m:
        return None
    day, clock, frac, tz = m.groups()
    micro = (frac[1:7].ljust(6, "0")) if frac else "000000"
    if tz in (None, "Z", "UTC"):
        off = "+00:00"
    else:
        off = tz if ":" in tz else (tz + ":00" if len(tz) == 3 else tz[:3] + ":" + tz[3:])
    return datetime.fromisoformat(f"{day}T{clock}.{micro}{off}")


def ny_date(s: Any) -> Optional[str]:
    if s and re.match(r"^\d{4}-\d{2}-\d{2}$", str(s)):
        return str(s)
    dt = parse_ts(s)
    return dt.astimezone(NY).date().isoformat() if dt else None


def ny_clock(s: Any) -> Optional[str]:
    dt = parse_ts(s)
    return dt.astimezone(NY).strftime("%H:%M:%S") if dt else None


def is_rth(s: Any) -> Optional[bool]:
    dt = parse_ts(s)
    if not dt:
        return None
    t = dt.astimezone(NY).time()
    return dtime(9, 30) <= t < dtime(16, 0)


_OCC = re.compile(r"^(?P<root>.+?)(?P<ymd>\d{6})(?P<cp>[CP])(?P<k>\d{8})$")


def parse_occ(sym: Any) -> Optional[Dict[str, Any]]:
    m = _OCC.match(str(sym or "").strip())
    if not m:
        return None
    ymd = m.group("ymd")
    return {
        "root": m.group("root"),
        "expiry": f"20{ymd[:2]}-{ymd[2:4]}-{ymd[4:]}",
        "type": "call" if m.group("cp") == "C" else "put",
        "strike": int(m.group("k")) / 1000.0,
    }


def rows_of(body: Any, key: str = "data") -> List[Any]:
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        v = body.get(key)
        if isinstance(v, list):
            return v
    return []


def days_between(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def third_friday(y: int, m: int) -> date:
    first = date(y, m, 1)
    return first + timedelta(days=(4 - first.weekday()) % 7 + 14)


def weekdays_after(d0: date, d1: date) -> int:
    """Weekdays in (d0, d1]."""
    n, d = 0, d0
    while d < d1:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def ny_day_bounds_utc(d: str) -> Tuple[str, str]:
    day = date.fromisoformat(d)
    start = datetime.combine(day, dtime(0, 0), NY).astimezone(timezone.utc)
    end = datetime.combine(day, dtime(23, 59, 59), NY).astimezone(timezone.utc)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return start.strftime(fmt), end.strftime(fmt)


def _safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)


def request_key(path: str, params: Optional[Dict[str, Any]]) -> str:
    clean = sorted((k, str(v)) for k, v in (params or {}).items() if v is not None)
    return hashlib.sha1(f"{path}?{urllib.parse.urlencode(clean)}".encode()).hexdigest()[:12]


# --------------------------------------------------------------------------- calendar
class Calendar:
    """Trading days taken from SPY regular-session daily candles."""

    def __init__(self, days: List[str]):
        self.days = sorted(set(days))
        if not self.days:
            raise ValueError("empty trading calendar")

    @classmethod
    def from_ohlc(cls, body: Any) -> "Calendar":
        return cls([r["date"] for r in rows_of(body) if r.get("market_time") == "r" and r.get("date")])

    def latest(self) -> str:
        return self.days[-1]

    def resolve(self, d: str) -> str:
        cands = [x for x in self.days if x <= d]
        if not cands:
            raise ValueError(f"{d} is before the calendar start {self.days[0]}")
        return cands[-1]

    def window(self, d: str, n: int) -> List[str]:
        i = self.days.index(self.resolve(d))
        return self.days[max(0, i - n + 1): i + 1]

    def prev(self, d: str, k: int = 1) -> Optional[str]:
        i = self.days.index(self.resolve(d))
        return self.days[i - k] if i - k >= 0 else None


def calendar_flags(d: str) -> Dict[str, Any]:
    day = date.fromisoformat(d)
    month_end = (date(day.year + day.month // 12, day.month % 12 + 1, 1) - timedelta(days=1))
    q_month = ((day.month - 1) // 3 + 1) * 3
    quarter_end = date(day.year + q_month // 12, q_month % 12 + 1, 1) - timedelta(days=1)
    tf = third_friday(day.year, day.month)
    quads = [third_friday(y, m) for y in (day.year - 1, day.year) for m in (3, 6, 9, 12)]
    last_quad = max(q for q in quads if q <= day)
    return {
        "date": d,
        "weekday": day.strftime("%a"),
        "weekdays_to_month_end": weekdays_after(day, month_end),
        "weekdays_to_quarter_end": weekdays_after(day, quarter_end),
        "month_end": month_end.isoformat(),
        "quarter_end": quarter_end.isoformat(),
        "monthly_opex": tf.isoformat(),
        "is_monthly_opex": day == tf,
        "last_quad_witching": last_quad.isoformat(),
        "days_since_quad_witching": (day - last_quad).days,
        "is_quad_witching": day == last_quad,
        "note": "weekday counts ignore exchange holidays",
    }


# --------------------------------------------------------------------------- results / context
@dataclass
class LayerResult:
    name: str = ""
    core: bool = False
    ok: bool = False
    as_of: Optional[str] = None
    rows: int = 0
    data: Any = None
    reason: Optional[str] = None
    notes: List[str] = field(default_factory=list)
    extra: str = ""

    def log_line(self) -> str:
        if self.ok:
            line = f"✅ RAN {self.name} as-of {self.as_of} rows={self.rows}"
            return line + (f" {self.extra}" if self.extra else "")
        return f"❌ FAIL {self.name} reason: {self.reason}"

    def to_json(self) -> Dict[str, Any]:
        return {"status": "RAN" if self.ok else "FAIL", "core": self.core, "as_of": self.as_of,
                "rows": self.rows, "extra": self.extra or None, "reason": self.reason,
                "notes": self.notes, "data": self.data}


def FAIL(reason: str, **kw: Any) -> LayerResult:
    return LayerResult(ok=False, reason=reason, **kw)


@dataclass
class Config:
    dp_days: int = 22            # 21-day window + the D-21 snapshot
    gex_days: int = 6
    flow_days: int = 5
    bars_4h_days: int = 10       # sessions of RTH 4H bars (09:30-13:30 / 13:30-16:00 ET) built from 5m bars
    block_shares: int = 10_000
    block_premium: float = 200_000
    flow_min_premium: float = 50_000
    multileg_min_size: int = 50
    max_pages: int = 20
    contract_history: int = 8
    unconfirmed_flows: int = 3    # largest direction-unconfirmed flows that get the companion / IV checks
    thin_strikes: int = 45       # SHORT_ENGINE §8.2: THIN chain = nstrk < 45
    use_cache: bool = True


class Ctx:
    """Per-ticker (or market-level) fetch context: raw envelopes + day cache.

    Point-in-time mode (cutoff set): timestamped rows after the cutoff are dropped,
    and end-of-day-only sources use K = the last completed session before D.
    """

    def __init__(self, client, ticker: str, D: str, cal: Calendar, cfg: Config,
                 out_dir: str, cache_dir: str, today_ny: str, cutoff: Optional[datetime] = None, web: Any = None,
                 store: Optional[str] = None):
        self.client, self.T, self.D, self.cal, self.cfg = client, ticker, D, cal, cfg
        self.web = web   # uwweb.UWWeb (the UW site through DICloak / Zoey's Chrome) or None: second source for the latest windows
        self.store = store   # sitestore root (saved site tables per session) or None: second source for earlier days
        self.raw_dir = os.path.join(out_dir, ticker, "raw")
        self.cache_dir = os.path.join(cache_dir, ticker)
        self.today_ny = today_ny
        self.cutoff = cutoff
        self.pit = cutoff is not None
        self.cutoff_iso = cutoff.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if cutoff else None
        self.K = (cal.prev(D) or D) if self.pit else D

    def known(self, ts: Any, lag_seconds: float = 0.0) -> bool:
        """True when a timestamped row (plus lag) is at or before the cutoff."""
        if not self.pit:
            return True
        dt = parse_ts(ts)
        return dt is not None and dt + timedelta(seconds=lag_seconds) <= self.cutoff

    def get(self, raw_name: str, path: str, params: Optional[Dict[str, Any]] = None,
            cache_date: Optional[str] = None) -> Any:
        name = _safe_name(raw_name)
        cache_file = None
        if self.cfg.use_cache and cache_date and cache_date < self.today_ny:
            # key on the exact request (path + params) so different dates / params never share a file
            cache_file = os.path.join(self.cache_dir, f"{name}__{request_key(path, params)}.json")
        resp = self.client.get(path, params, cache_file=cache_file)
        os.makedirs(self.raw_dir, exist_ok=True)
        with open(os.path.join(self.raw_dir, name + ".json"), "w") as fh:
            json.dump(resp.envelope(), fh)
        return resp.body


def run_layer(name: str, core: bool, fn: Callable[..., LayerResult], *args: Any) -> LayerResult:
    try:
        res = fn(*args)
    except UWError as e:
        res = FAIL(str(e))
    except Exception as e:  # parse bugs surface as FAIL, never silently
        res = FAIL(f"{type(e).__name__}: {e}")
    res.name, res.core = name, core
    return res


def paginate_day(ctx: Ctx, raw_prefix: str, path: str, params: Dict[str, Any],
                 key_fn: Callable[[Dict[str, Any]], Any], ts_key: str = "executed_at",
                 page_size: int = PAGE, start: Optional[str] = None) -> Tuple[List[Dict[str, Any]], int, bool]:
    """Walk an `older_than` cursor (starting at the cutoff in point-in-time mode, else at `start`),
    keeping only rows whose New York date is D and that are known at the cutoff."""
    seen: Dict[Any, Dict[str, Any]] = {}
    older, pages = ctx.cutoff_iso or start, 0
    for i in range(ctx.cfg.max_pages):
        p = dict(params, limit=page_size)
        if older:
            p["older_than"] = older
        rows = rows_of(ctx.get(f"{raw_prefix}_p{i + 1}", path, p))
        pages += 1
        new, crossed = 0, False
        for r in rows:
            d = ny_date(r.get(ts_key))
            if d is None or d > ctx.D or not ctx.known(r.get(ts_key)):
                continue
            if d < ctx.D:
                crossed = True
                continue
            k = key_fn(r)
            if k not in seen:
                seen[k] = r
                new += 1
        if len(rows) < page_size or crossed or new == 0:
            return list(seen.values()), pages, False
        older = rows[-1].get(ts_key)
        if not older:
            return list(seen.values()), pages, False
    return list(seen.values()), pages, True


def pit_note(ctx: Ctx, what: str) -> List[str]:
    return [f"point-in-time: {what}"] if ctx.pit else []


# --------------------------------------------------------------------------- L1 darkpool-levels
def _levels(rows: List[Dict[str, Any]]) -> Dict[float, List[float]]:
    out: Dict[float, List[float]] = {}
    for r in rows:
        p = num(r.get("price"))
        if p is None:
            continue
        a = out.setdefault(p, [0.0, 0.0])
        a[0] += num(r.get("dark_pool_volume")) or 0.0
        a[1] += num(r.get("regular_volume")) or 0.0
    return out


def level_stats(levels: Dict[float, List[float]], top_n: int = 8) -> Dict[str, Any]:
    dark = sum(v[0] for v in levels.values())
    reg = sum(v[1] for v in levels.values())
    table = [{"price": p, "dark": v[0], "regular": v[1],
              "dp_pct": (v[0] / (v[0] + v[1])) if (v[0] + v[1]) else None}
             for p, v in sorted(levels.items(), reverse=True)]
    top = sorted(table, key=lambda r: r["dark"], reverse=True)[:top_n]
    w = sum(r["dark"] for r in top)
    return {
        "poc": top[0]["price"] if top else None,
        "dark_total": dark,
        "regular_total": reg,
        "dp_pct": dark / (dark + reg) if (dark + reg) else None,
        "centroid_top8": (sum(r["price"] * r["dark"] for r in top) / w) if w else None,
        "dark_vwap_all": (sum(p * v[0] for p, v in levels.items()) / dark) if dark else None,
        "top8": sorted(top, key=lambda r: -r["price"]),
        "levels": table,
    }


WEB_TRIES = 3            # paired site + API fetches of a live day until they agree
WEB_RETRY_SLEEP = 2.0


def compare_levels(api: Dict[float, List[float]], web: Dict[float, List[float]]) -> Dict[str, Any]:
    """Bucket-by-bucket comparison of two price-level tables (all-zero buckets ignored)."""
    a = {p: v for p, v in api.items() if v[0] or v[1]}
    w = {p: v for p, v in web.items() if v[0] or v[1]}
    keys = sorted(set(a) | set(w))
    zero = [0.0, 0.0]
    diff = [p for p in keys if a.get(p, zero) != w.get(p, zero)]
    sa, sw = level_stats(a), level_stats(w)
    out: Dict[str, Any] = {"match": not diff, "buckets": len(keys), "buckets_differ": len(diff)}
    if diff:
        up = sum(1 for p in diff if all(x >= y for x, y in zip(w.get(p, zero), a.get(p, zero))))
        out.update({
            # every differing bucket larger on one side = the two fetches saw the tape at different moments
            "one_sided": up == len(diff) or up == 0,
            "only_api": [p for p in diff if p not in w], "only_dicloak": [p for p in diff if p not in a],
            "examples": [[p, a.get(p, zero)[0], w.get(p, zero)[0], a.get(p, zero)[1], w.get(p, zero)[1]] for p in diff[:6]],
            "examples_columns": ["price", "dark_api", "dark_dicloak", "regular_api", "regular_dicloak"],
            "dark_total": {"api": sa["dark_total"], "dicloak": sw["dark_total"]},
            "centroid_top8": {"api": sa["centroid_top8"], "dicloak": sw["centroid_top8"]},
            "poc": {"api": sa["poc"], "dicloak": sw["poc"]},
        })
    return out


WINDOWS = (("1D", 1), ("2D", 2), ("3D", 3), ("1W", 5), ("1M", 21))


def _site_name(via: Optional[str]) -> str:
    """Display name of the browser the UW site was read through ("dicloak" when not recorded: all before 2026-11-30)."""
    from .uwweb import NAMES
    return NAMES.get(via or "dicloak", via)


def _sum_tables(tables: List[Dict[float, List[float]]]) -> Dict[float, List[float]]:
    agg: Dict[float, List[float]] = {}
    for lv in tables:
        for p, v in lv.items():
            a = agg.setdefault(p, [0.0, 0.0])
            a[0] += v[0]
            a[1] += v[1]
    return agg


def _end_day_levels(ctx: Ctx, days: List[str], by_day: Dict[str, Dict[float, List[float]]]
                    ) -> Tuple[Any, Dict[float, List[float]], Dict[str, Any], Dict[str, Dict[float, List[float]]]]:
    """The last day's price levels from the UW API, and every window ending on it from the UW site through DICloak,
    or Zoey's Chrome when DICloak can't (ZZ 2026-11-22; 2D / 1W / 1M too, ZZ 2026-11-22 19:10; Zoey ZZ 2026-11-30;
    check["via"] says which browser): the site's requests (1D = large-trades Price Group,
    2D / 3D / 1W / 1M = the stock Dark Pool page's day_range = sessions - 1) are fired together, then the API's day,
    and each site table is compared bucket by bucket with the API's day or with the API's daily tables summed over the
    same sessions. Identical -> the site's table for that window; otherwise the API's. A live day is retried up to
    WEB_TRIES times, since prints keep landing between the requests. `by_day` holds the earlier days (API / cache).
    Returns (body, day levels, check, {window label: site table} for the windows that matched)."""
    from .uwweb import WebUnavailable, dark_levels_path, price_group_path
    d = days[-1]
    path, params = f"/api/darkpool/{ctx.T}/price-levels", {"date": d}
    paths = {lab: price_group_path(ctx.T) if n == 1 else dark_levels_path(ctx.T, n - 1) for lab, n in WINDOWS}
    check: Dict[str, Any] = {"date": d, "used": "api", "dicloak": None, "match": None, "attempts": 0, "windows": {}}
    tries = WEB_TRIES if d >= ctx.today_ny else 1   # a finished day doesn't change between tries
    past = [by_day.get(x, {}) for x in days[:-1]]
    body, api, site = None, {}, {}
    for i in range(tries):
        check["attempts"] = i + 1
        handle, got, err = None, None, None
        try:
            handle = ctx.web.start(paths)   # the site's requests are on the wire before the API's
        except WebUnavailable as e:
            err = str(e)
        body = ctx.get(f"darkpool_levels_{d}", path, params, cache_date=d)
        api = _levels(rows_of(body))
        if handle is not None:
            try:
                got = ctx.web.finish(handle)
            except WebUnavailable as e:
                err = str(e)
        if got is None:
            check.update({"dicloak": f"unavailable: {err}", "windows": {}})
            return body, api, check, {}
        via = next(iter(got.values())).get("via") or "dicloak"
        os.makedirs(ctx.raw_dir, exist_ok=True)
        with open(os.path.join(ctx.raw_dir, f"darkpool_levels_{via}_{d}.json"), "w") as fh:
            json.dump({"source": f"UW site via {_site_name(via)}", "windows": got}, fh)
        check["dicloak"], check["dicloak_fetched_at"] = "ok", next(iter(got.values()))["fetched_at"]
        check["via"] = via
        site, win = {}, {}
        for lab, n in WINDOWS:
            r = got.get(lab) or {"error": "no answer"}
            b = r.get("body") if isinstance(r.get("body"), dict) else None
            if r.get("error") or b is None:
                win[lab] = {"match": None, "dicloak": r.get("error") or "empty answer"}
                continue
            if b.get("date") != d:
                win[lab] = {"match": None, "dicloak": f"site's latest session is {b.get('date')}, not {d}"}
                continue
            site[lab] = _levels((b.get("stock_price_vol") if n == 1 else b.get("data")) or [])
            ref = api if n == 1 else _sum_tables(past[-(n - 1):] + [api])
            c = compare_levels(ref, site[lab])
            win[lab] = {"match": c["match"] and bool(site[lab]), "site_request": paths[lab], "compare": c}
        check["windows"] = win
        if all(w["match"] for w in win.values()) or any(w["match"] is None for w in win.values()):
            break   # all agree, or the site can't answer for this day: retrying won't change that
        if i + 1 < tries:
            time.sleep(WEB_RETRY_SLEEP)
    win = check["windows"]
    good = [lab for lab, _ in WINDOWS if (win.get(lab) or {}).get("match")]
    check["used"] = (check.get("via") or "dicloak") if len(good) == len(WINDOWS) else ("api" if not good else "mixed")
    check["match"] = True if len(good) == len(WINDOWS) else (
        False if any(w.get("match") is False for w in win.values()) else None)
    matched = {lab: site[lab] for lab in good}
    if "1D" in matched:
        d_body = got["1D"]["body"]
        return {"date": d, "data": d_body.get("stock_price_vol")}, matched["1D"], check, matched
    return body, api, check, matched


def _pct(c: Dict[str, Any]) -> str:
    dt = c.get("dark_total") or {}
    return f"{(dt['dicloak'] / dt['api'] - 1) * 100:+.3f}%" if dt.get("api") else "n/a"   # "dicloak" = the site side


def _check_extra(check: Optional[Dict[str, Any]]) -> Tuple[str, List[str]]:
    """run_log text for the site / API comparison (no spaces in the src= tag: daily_short/run.sh greps it)."""
    if not check:
        return "", []
    d, win = check["date"], check.get("windows") or {}
    if not win:
        if check.get("attempts", 0) == 0:   # no live site request was made (point-in-time / --no-dicloak)
            return "", []
        return f"src={d}:api", [f"{d} price levels from the API only: UW site {check['dicloak']}"]
    via = check.get("via") or "dicloak"
    name = _site_name(via)
    good = [lab for lab, _ in WINDOWS if (win.get(lab) or {}).get("match")]
    bad = [lab for lab, _ in WINDOWS if lab not in good]
    tries = f",try{check['attempts']}" if check["attempts"] > 1 else ""
    if not bad:
        return f"src={d}:{via}(=api:{'/'.join(good)}{tries})", []
    notes = []
    for lab in bad:
        x = win.get(lab) or {}
        if x.get("match") is None and "compare" not in x:
            notes.append(f"{d} {lab}: {name} {x.get('dicloak')}: used the API")
            continue
        c = x["compare"]
        dt = c.get("dark_total") or {}
        pct = (dt["dicloak"] / dt["api"] - 1) * 100 if dt.get("api") else float("nan")
        why = "one side newer" if c.get("one_sided") else "mixed"
        ct = c.get("centroid_top8") or {}
        notes.append(f"{d} {lab}: {name} != API after {check['attempts']} paired fetches ({c['buckets_differ']}/"
                     f"{c['buckets']} buckets differ, {why}; dark {name} vs API {pct:+.3f}%, centroid_top8 "
                     f"{ct.get('dicloak')} vs {ct.get('api')}): used the API")
    tag = f"src={d}:api" if not good else f"src={d}:{via}({'/'.join(good)})+api({'/'.join(bad)}{tries})"
    return tag, notes


def layer_darkpool_levels(ctx: Ctx) -> LayerResult:
    end = ctx.K  # price-levels is a full-day aggregate: in point-in-time mode stop at the last completed session
    days = ctx.cal.window(end, ctx.cfg.dp_days)
    by_day: Dict[str, Dict[float, List[float]]] = {}
    per_day: Dict[str, Any] = {}
    missing: List[str] = []
    check, site_windows = None, {}
    use_site = ctx.web is not None and not ctx.pit and days and days[-1] == end
    day_checks: Dict[str, Any] = {}   # earlier days: saved site table vs the API's (ZZ 2026-11-22 "保存在本地")
    src_of: Dict[str, str] = {}   # api, or the browser the site's table was read through (dicloak / zoey)
    saved_all: Dict[str, Any] = {}
    if ctx.store:
        from .sitestore import load as load_saved
        saved_all = load_saved(ctx.T, ctx.store)
    for d in days:
        if d == end and use_site:   # the last day comes with the site's windows, after every earlier day is in
            body, lv, check, site_windows = _end_day_levels(ctx, days, by_day)
            src_of[d] = (check.get("via") or "dicloak") if "1D" in site_windows else "api"
        else:
            body = ctx.get(f"darkpool_levels_{d}", f"/api/darkpool/{ctx.T}/price-levels", {"date": d}, cache_date=d)
            lv = _levels(rows_of(body))
            src_of[d] = "api"
            rec = saved_all.get(d)
            if rec:
                from .sitestore import levels_of
                saved = levels_of(rec)
                c = compare_levels(lv, saved)
                via = rec.get("via") or "dicloak"
                day_checks[d] = {"match": c["match"] and bool(saved), "compare": c, "via": via}
                if day_checks[d]["match"]:
                    lv, src_of[d] = saved, via
        if not lv:
            missing.append(d)
            continue
        by_day[d] = lv
        st = level_stats(lv)
        per_day[d] = {
            "as_of": body.get("date") if isinstance(body, dict) else None,
            "source": src_of[d],
            "n_levels": len(lv),
            "dark_total": st["dark_total"], "regular_total": st["regular_total"], "dp_pct": st["dp_pct"],
            "centroid_top8": st["centroid_top8"], "top8_prices": [r["price"] for r in st["top8"]],
            "levels": [[p, v[0], v[1]] for p, v in sorted(lv.items(), reverse=True)],
        }
    if end not in by_day:
        return FAIL(f"empty payload for {end}")
    windows = {}
    for label, n in WINDOWS:
        wd = days[-n:]
        # the site's own window table (equal to this sum), or every day in it from the site: the browser(s) it came
        # through (dicloak / zoey / dicloak+zoey); otherwise api
        agg = site_windows[label] if label in site_windows else _sum_tables([by_day.get(d, {}) for d in wd])
        if label in site_windows:
            src = check.get("via") or "dicloak"
        else:
            vias = {src_of.get(d, "api") for d in wd}
            src = "api" if "api" in vias else "+".join(sorted(vias))
        windows[label] = {"from": wd[0], "to": wd[-1], "days": len(wd),
                          "days_present": sum(1 for d in wd if d in by_day), "source": src, **level_stats(agg)}
    if day_checks:
        check = check or {"date": end, "used": "api", "dicloak": "not asked (point-in-time or --no-dicloak)",
                          "match": None, "attempts": 0, "windows": {}}
        check["days"] = day_checks
    snapshots = {}
    for label, k in (("end", 0), ("end-5", 5), ("end-21", 21)):
        if len(days) > k and days[-1 - k] in per_day:
            pd_ = per_day[days[-1 - k]]
            snapshots[label] = {"date": days[-1 - k], "dp_pct": pd_["dp_pct"], "dark_total": pd_["dark_total"],
                                "centroid_top8": pd_["centroid_top8"], "top8_prices": pd_["top8_prices"]}
    notes = pit_note(ctx, f"{ctx.D} is still in session at the cutoff; price-levels is a full-day aggregate, "
                          f"so windows end at the last completed session {end}")
    if missing:
        notes.append(f"missing days: {', '.join(missing)}")
    src_extra, src_notes = _check_extra(check)
    notes += src_notes
    past = [d for d in days if d != end]
    if ctx.store:
        src_extra += (" " if src_extra else "") + f"site_days={sum(1 for d in past if src_of.get(d, 'api') != 'api')}/{len(past)}"
        for d, x in sorted(day_checks.items()):
            if not x["match"]:
                c, name = x["compare"], _site_name(x.get("via"))
                notes.append(f"{d} single day: saved {name} table != API ({c['buckets_differ']}/{c['buckets']} buckets "
                             f"differ, dark {name} vs API {_pct(c)}): used the API")
    extra = f"days={len(by_day)}/{len(days)}" + (f" {src_extra}" if src_extra else "")
    return LayerResult(ok=True, as_of=per_day[end]["as_of"] or end, rows=per_day[end]["n_levels"],
                       extra=extra, notes=notes, data={
                           "window_end": end,
                           "source_check": check,
                           "definition": {
                               "dp_pct": "dark_pool_volume / (dark_pool_volume + regular_volume) per UW price bucket",
                               "top8": "8 buckets with the most dark_pool_volume in the window",
                               "centroid_top8": "sum(price * dark) / sum(dark) over top8",
                               "windows": "1D = window_end, 2D / 3D = last 2 / 3 sessions, 1W = last 5 sessions, 1M = last 21 sessions (bucket volumes summed)",
                               "poc": "bucket with the most dark_pool_volume in the window (dominant grey node)",
                               "snapshots": "single sessions: window_end, 5 and 21 sessions earlier",
                               "source": "windows[w].source / per_day[d].source: api, or the UW site's own table, named by the browser it was read through: dicloak = the logged-in DICloak tab, zoey = Zoey's Google Chrome when DICloak can't (ZZ 2026-11-30); dicloak+zoey = a window of saved days read through both. The site's tables (1D: large-trades Price Group; 2D / 3D / 1W / 1M: the stock Dark Pool page, day_range = sessions - 1) are used for windows ending on the site's latest session, and earlier single days come from the site's tables saved nightly (history/dp_levels_site), each only when it equals the API's bucket for bucket (ZZ 2026-11-22); source_check = the comparison (its dicloak field = the site's status whichever browser, via = which browser; compare keys named dicloak = the site side)",
                           },
                           "windows": windows, "snapshots": snapshots, "per_day": per_day})


# --------------------------------------------------------------------------- L2 darkpool (+ lit blocks)
def _stock_trade(r: Dict[str, Any], cfg: Config) -> Dict[str, Any]:
    size, prem = inum(r.get("size")) or 0, num(r.get("premium")) or 0.0
    b, a = num(r.get("nbbo_bid")), num(r.get("nbbo_ask"))
    rth = is_rth(r.get("executed_at"))
    return {
        "executed_at": r.get("executed_at"), "et": ny_clock(r.get("executed_at")),
        "price": num(r.get("price")), "size": size, "premium": prem,
        "nbbo_bid": b, "nbbo_ask": a, "nbbo_mid": round((a + b) / 2, 4) if (a and b) else None,
        "ext_hours": bool(r.get("ext_hour_sold_codes")) or (rth is False),
        "ext_hour_code": r.get("ext_hour_sold_codes"), "sale_cond": r.get("sale_cond_codes"),
        "trade_code": r.get("trade_code"), "settlement": r.get("trade_settlement"),
        "market_center": r.get("market_center"),
        "auction": (r.get("sale_cond_codes") in AUCTION_SALE_CONDS) or (r.get("trade_code") in AUCTION_TRADE_CODES),
        "by_size": size >= cfg.block_shares, "by_premium": prem >= cfg.block_premium,
    }


def _block_summary(trades: List[Dict[str, Any]], day_volume: Optional[int]) -> Dict[str, Any]:
    """Aggregates exclude auction prints (reported separately under `auction`)."""
    def agg(sel: List[Dict[str, Any]]) -> Dict[str, Any]:
        sh = sum(t["size"] for t in sel)
        return {"count": len(sel), "shares": sh, "premium": sum(t["premium"] for t in sel),
                "pct_of_day_volume": (sh / day_volume) if day_volume else None}
    blocks = [t for t in trades if not t["auction"]]
    cond: Dict[str, int] = defaultdict(int)
    for t in blocks:
        cond[t["sale_cond"] or t["trade_code"] or "regular"] += 1
    return {
        "either": agg(blocks),
        "by_size": agg([t for t in blocks if t["by_size"]]),
        "by_premium": agg([t for t in blocks if t["by_premium"]]),
        "after_hours": agg([t for t in blocks if t["ext_hours"]]),
        "auction": agg([t for t in trades if t["auction"]]),
        "by_condition": dict(cond),
        "largest": sorted(blocks, key=lambda t: -t["premium"])[:15],
    }


def _blocks(ctx: Ctx, prefix: str, path: str, extra: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], int, bool]:
    key = lambda r: r.get("tracking_id") or (r.get("executed_at"), r.get("price"), r.get("size"))
    a, p1, t1 = paginate_day(ctx, f"{prefix}_size", path, dict(extra, date=ctx.D, min_size=ctx.cfg.block_shares), key)
    b, p2, t2 = paginate_day(ctx, f"{prefix}_premium", path, dict(extra, date=ctx.D, min_premium=int(ctx.cfg.block_premium)), key)
    merged = {key(r): r for r in a + b if not r.get("canceled")}
    trades = sorted((_stock_trade(r, ctx.cfg) for r in merged.values()), key=lambda t: t["executed_at"] or "", reverse=True)
    return trades, p1 + p2, t1 or t2


def layer_darkpool(ctx: Ctx) -> LayerResult:
    path = f"/api/darkpool/{ctx.T}"
    params = {"date": ctx.D, "limit": 50, "cancellation_status": "hide_cancelled"}
    if ctx.pit:
        params["older_than"] = ctx.cutoff_iso
    latest = [r for r in rows_of(ctx.get("darkpool_latest", path, params))
              if ny_date(r.get("executed_at")) == ctx.D and ctx.known(r.get("executed_at"))]
    if not latest:
        return FAIL(f"empty payload: no dark pool prints on {ctx.D}" + (" before the cutoff" if ctx.pit else ""))
    spot = None
    for r in latest:
        b, a = num(r.get("nbbo_bid")), num(r.get("nbbo_ask"))
        if b and a and a >= b > 0:
            spot = {"mid": round((a + b) / 2, 4), "bid": b, "ask": a, "as_of": r.get("executed_at"),
                    "print_price": num(r.get("price")), "source": "darkpool NBBO midpoint"}
            break
    day_volume = max((inum(r.get("volume")) or 0) for r in latest) or None
    spot_close = None
    if not ctx.pit and spot and is_rth(spot["as_of"]) is False:  # latest print is extended hours: also record the last RTH midpoint
        close_utc = datetime.combine(date.fromisoformat(ctx.D), dtime(16, 0), NY).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for r in rows_of(ctx.get("darkpool_rth_close", path, {"date": ctx.D, "limit": 20, "older_than": close_utc,
                                                               "cancellation_status": "hide_cancelled"})):
            b, a = num(r.get("nbbo_bid")), num(r.get("nbbo_ask"))
            if ny_date(r.get("executed_at")) == ctx.D and is_rth(r.get("executed_at")) and b and a and a >= b > 0:
                spot_close = {"mid": round((a + b) / 2, 4), "bid": b, "ask": a, "as_of": r.get("executed_at")}
                break
    trades, pages, truncated = _blocks(ctx, "darkpool_blocks", path, {"cancellation_status": "hide_cancelled"})
    notes = pit_note(ctx, "prints and cumulative day volume up to the cutoff")
    notes.append("UW dark pool feed only carries prints with premium >= $100k")
    if truncated:
        notes.append(f"block pagination hit max_pages={ctx.cfg.max_pages}; totals are a lower bound")
    if not trades:
        notes.append("no block prints on D")
    extra = f"blocks={len(trades)}" + (f" spot={spot['mid']}" if spot else " spot=n/a")
    return LayerResult(ok=True, as_of=latest[0].get("executed_at"), rows=len(trades), extra=extra, notes=notes, data={
        "spot": spot, "spot_rth_close": spot_close, "day_volume": day_volume, "pages": pages, "truncated": truncated,
        "block_definition": {"min_shares": ctx.cfg.block_shares, "min_premium": ctx.cfg.block_premium, "rule": "size >= min_shares OR premium >= min_premium"},
        "blocks": _block_summary(trades, day_volume), "block_trades": trades,
    })


def layer_lit_blocks(ctx: Ctx) -> LayerResult:
    path = f"/api/lit-flow/{ctx.T}"
    trades, pages, truncated = _blocks(ctx, "lit_blocks", path, {})
    params = {"date": ctx.D, "limit": 20}
    if ctx.pit:
        params["older_than"] = ctx.cutoff_iso
    probe = [r for r in rows_of(ctx.get("lit_latest", path, params))
             if ny_date(r.get("executed_at")) == ctx.D and ctx.known(r.get("executed_at"))]
    if not probe and not trades:
        return FAIL(f"empty payload: no lit prints on {ctx.D}" + (" before the cutoff" if ctx.pit else ""))
    day_volume = max([inum(r.get("volume")) or 0 for r in probe] or [0]) or None
    notes = pit_note(ctx, "prints up to the cutoff") + ["UW lit feed only carries large prints (not the full lit tape)"]
    if truncated:
        notes.append(f"block pagination hit max_pages={ctx.cfg.max_pages}")
    return LayerResult(ok=True, as_of=(probe[0].get("executed_at") if probe else ctx.D), rows=len(trades),
                       extra=f"blocks={len(trades)}", notes=notes, data={
                           "day_volume": day_volume, "pages": pages, "truncated": truncated,
                           "blocks": _block_summary(trades, day_volume), "block_trades": trades})


# --------------------------------------------------------------------------- L3 option-trades
_SIDE_TAGS = {"ask_side": "ask", "bid_side": "bid", "mid_side": "mid", "no_side": "none"}


def trade_side(r: Dict[str, Any]) -> Tuple[str, str]:
    for t in r.get("tags") or []:
        if t in _SIDE_TAGS:
            return _SIDE_TAGS[t], "tag"
    px, b, a = num(r.get("price")), num(r.get("nbbo_bid")), num(r.get("nbbo_ask"))
    if px is not None and b is not None and a is not None and a >= b:
        mid = (a + b) / 2
        return ("ask" if px > mid else "bid" if px < mid else "mid"), "nbbo"
    return "none", "unknown"


def norm_option_trade(r: Dict[str, Any], D: str) -> Dict[str, Any]:
    occ = parse_occ(r.get("option_chain_id")) or {}
    strike_field = num(r.get("strike"))
    strike_occ = occ.get("strike")
    expiry = r.get("expiry") or occ.get("expiry")
    side, side_src = trade_side(r)
    flags = r.get("report_flags") or []
    code = r.get("upstream_condition_detail")
    vol, oi = inum(r.get("volume")), inum(r.get("open_interest"))
    return {
        "t": r.get("executed_at"), "sym": r.get("option_chain_id"),
        "type": (r.get("option_type") or occ.get("type") or "").lower(),
        "expiry": expiry, "dte": days_between(D, expiry) if expiry else None,
        "strike": strike_occ, "strike_field": strike_field,
        "strike_mismatch": (strike_field is not None and strike_occ is not None and abs(strike_field - strike_occ) > 1e-6),
        "side": side, "side_src": side_src,
        "sentiment": next((t for t in (r.get("tags") or []) if t in ("bullish", "bearish", "neutral")), None),
        "sweep": ("intermarket_sweep" in flags) or code == "isoi",
        "code": code, "report_flags": flags, "cond": cond_class(code, flags),
        "size": inum(r.get("size")) or 0, "price": num(r.get("price")), "premium": num(r.get("premium")) or 0.0,
        "contract_volume": vol, "open_interest": oi,
        "vol_gt_oi": (vol is not None and oi is not None and vol > oi),
        "iv": num(r.get("implied_volatility")), "delta": num(r.get("delta")),
        "underlying_price_unreliable": num(r.get("underlying_price")),
    }


FLOW_IV_EXCLUDED_FLAGS = {"cross_trade", "futures_floor"}  # negotiated / floor prints: side and IV are not a lifted-at-ask read


def flow_iv(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Premium-weighted IV of the day's prints, per option type (SHORT_ENGINE §5.1 flow-IV).
    `ask` = ask-side (lifted) prints only, the leg the rulebook reads first; `all` = every side.
    Day-over-day comparison needs earlier days, which the pipeline keeps in history/flow_iv/<T>.json."""
    out: Dict[str, Any] = {}
    for typ in ("call", "put"):
        for label, keep in (("ask", lambda t: t["side"] == "ask"), ("all", lambda t: True)):
            sel = [t for t in trades if t["type"] == typ and t["iv"] is not None and t["premium"] and (t.get("dte") or 0) >= 1
                   and keep(t) and not (set(t["report_flags"]) & FLOW_IV_EXCLUDED_FLAGS)]
            w = sum(t["premium"] for t in sel)
            out[f"{typ}_{label}"] = {"iv": (sum(t["iv"] * t["premium"] for t in sel) / w) if w else None,
                                     "premium": w, "prints": len(sel)}
    return out


def _flow_sums(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    prem: Dict[str, float] = defaultdict(float)
    cnt: Dict[str, int] = defaultdict(int)
    for t in trades:
        k = f"{t['type']}_{t['side']}"
        prem[k] += t["premium"]
        cnt[k] += t["size"]
        if t["sweep"]:
            prem[k + "_sweep"] += t["premium"]
            cnt[k + "_sweep"] += t["size"]
    g = lambda k: prem.get(k, 0.0)
    return {
        "premium_by_type_side": dict(prem), "contracts_by_type_side": dict(cnt),
        "net_call_premium": g("call_ask") - g("call_bid"),
        "net_put_premium": g("put_ask") - g("put_bid"),
        "bullish_premium": g("call_ask") + g("put_bid"),
        "bearish_premium": g("call_bid") + g("put_ask"),
        "prints": len(trades),
    }


def _trade_cond(t: Dict[str, Any]) -> str:
    return t.get("cond") or cond_class(t.get("code"), t.get("report_flags"))


def flow_aggregates(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Side totals of the tape. Olivia 2026-12-02: a cross / stock-tied / floor / late print does not show who
    initiated ("方向未确认的资金流") and a multi-leg print needs the whole strategy, so the top-level side totals
    count only the prints whose condition can be read from ask / bid (uwsf/conditions.py). Every print is still in
    `all_prints`; the ones left out are in `not_directional`."""
    directional = [t for t in trades if is_directional(_trade_cond(t))]
    rest = [t for t in trades if not is_directional(_trade_cond(t))]
    by_contract: Dict[str, Dict[str, Any]] = {}
    for t in trades:
        c = by_contract.setdefault(t["sym"], {"sym": t["sym"], "type": t["type"], "strike": t["strike"], "expiry": t["expiry"],
                                               "ask_premium": 0.0, "bid_premium": 0.0, "ask_contracts": 0, "bid_contracts": 0,
                                               "other_premium": 0.0, "other_contracts": 0, "other_conds": [],
                                               "sweeps": 0, "trades": 0, "open_interest": t["open_interest"]})
        c["trades"] += 1
        c["sweeps"] += int(t["sweep"])
        cond = _trade_cond(t)
        if not is_directional(cond):
            c["other_premium"] += t["premium"]
            c["other_contracts"] += t["size"]
            if cond not in c["other_conds"]:
                c["other_conds"].append(cond)
        elif t["side"] in ("ask", "bid"):
            c[f"{t['side']}_premium"] += t["premium"]
            c[f"{t['side']}_contracts"] += t["size"]
    by_cond: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for t in rest:
        b = by_cond[_trade_cond(t)]
        b["premium"] += t["premium"]
        b["prints"] += 1
        b[f"{t['type']}_{t['side']}"] += t["premium"]
    top_rest = [{k: t.get(k) for k in ("t", "sym", "type", "expiry", "strike", "side", "code", "size", "price", "premium",
                                       "open_interest")} | {"cond": _trade_cond(t)}
                for t in sorted(rest, key=lambda t: -t["premium"])[:10]]
    mism = [t for t in trades if t["strike_mismatch"]]
    d = _flow_sums(directional)
    return {
        "basis": "premium_by_type_side, contracts_by_type_side, net_*_premium, bullish / bearish_premium and the ask / bid "
                 "columns of top_contracts count only prints whose condition shows a side (cond regular / sweep / "
                 "sl_auction). Cross, stock-tied, floor, late and multi-leg prints are direction-unconfirmed: they are in "
                 "not_directional and in top_contracts.other_premium, never in a side total (Olivia 2026-12-02)",
        "premium_by_type_side": d["premium_by_type_side"], "contracts_by_type_side": d["contracts_by_type_side"],
        "net_call_premium": d["net_call_premium"],
        "net_put_premium": d["net_put_premium"],
        "bullish_premium": d["bullish_premium"],
        "bearish_premium": d["bearish_premium"],
        "directional_prints": d["prints"],
        "all_prints": _flow_sums(trades),
        "not_directional": {**_flow_sums(rest),
                            "by_cond": {k: dict(v) for k, v in sorted(by_cond.items(), key=lambda kv: -kv[1]["premium"])},
                            "top_prints": top_rest},
        "sweep_count": sum(1 for t in trades if t["sweep"]),
        "vol_gt_oi_count": sum(1 for t in trades if t["vol_gt_oi"]),
        "strike_mismatch_count": len(mism),
        "strike_mismatch_examples": [{"sym": t["sym"], "strike_field": t["strike_field"], "strike_occ": t["strike"]} for t in mism[:5]],
        "top_contracts": sorted(by_contract.values(),
                                key=lambda c: -(c["ask_premium"] + c["bid_premium"] + c["other_premium"]))[:40],
        "flow_iv": flow_iv(trades),
        "flow_iv_definition": "premium-weighted print IV per type; ask = ask-side prints; prints in this tape only "
                              "(premium >= min_premium); 0DTE, cross_trade and futures_floor prints excluded",
    }


def layer_option_trades(ctx: Ctx) -> LayerResult:
    latest = ctx.cal.latest()
    if ctx.D != latest:
        return FAIL(f"option-trades only serves the latest trading day ({latest}); "
                    f"see flow-alerts / flow-per-strike / net-prem-ticks for {ctx.D}")
    key = lambda r: r.get("id") or (r.get("executed_at"), r.get("option_chain_id"), r.get("size"), r.get("price"))
    rows, pages, truncated = paginate_day(ctx, "option_trades", "/api/option-trades",
                                          {"ticker_symbol": ctx.T, "min_premium": int(ctx.cfg.flow_min_premium)}, key)
    notes = pit_note(ctx, "trades up to the cutoff")
    if not rows:
        probe = rows_of(ctx.get("option_trades_probe", "/api/option-trades", {"ticker_symbol": ctx.T, "limit": 1}))
        if not probe:
            return FAIL("empty payload: no option trades for the ticker on the latest day")
        notes.append(f"no trades with premium >= {ctx.cfg.flow_min_premium:,.0f}")
    if truncated:
        notes.append(f"pagination hit max_pages={ctx.cfg.max_pages}; aggregates are a lower bound")
    trades = sorted((norm_option_trade(r, ctx.D) for r in rows), key=lambda t: t["t"] or "", reverse=True)
    agg = flow_aggregates(trades)
    if agg["strike_mismatch_count"]:
        notes.append(f"strike field disagrees with OCC symbol on {agg['strike_mismatch_count']} trades (SHORT_ENGINE §7.1)")
    return LayerResult(ok=True, as_of=(trades[0]["t"] if trades else ctx.D), rows=len(trades),
                       extra=f"premium>={ctx.cfg.flow_min_premium:,.0f} pages={pages}", notes=notes, data={
                           "min_premium": ctx.cfg.flow_min_premium, "truncated": truncated,
                           "aggregates": agg, "trades": trades,
                           "note": "strike = parsed from OCC symbol; walls come from gex-levels only"})


# --------------------------------------------------------------------------- unconfirmed prints (phase B)
# Olivia 2026-12-02, how to read a print whose direction is unconfirmed (her table):
#   OI Change -> Opening / Closing                         (next morning: premarket confirm)
#   Bid-Ask + Trade Conditions -> Aggressor Direction       (uwsf/conditions.py)
#   IV Change + Skew Change -> Volatility Demand / Supply   (iv / iv_other_strikes below)
#   Strike, Expiry, Size, Timestamp -> Spread / Roll / Standalone   (structure / companions below)
# and her sentence the same day: "不单单看次日OI,还需要看IV,和call skew，以及后续订单是不是acend buy。" (skew / follow_on below)
# The numbers below are ours, she gave none.
UNCONF_IV_WINDOW_MIN = 60       # IV in the hour before the flow's first print against the hour after its last print
UNCONF_COMPANION_SECONDS = 1.0  # a companion leg printed within one second of the largest print ...
UNCONF_COMPANION_SHARE = 0.5    # ... in another contract, for at least half its size
UNCONF_IV_PAGES = 6
UNCONF_FOLLOW_STRIKE_BAND = 0.10  # follow-on orders in the same expiry count when the strike is within 10% of the flow's


def _median(xs: List[float]) -> Optional[float]:
    xs = sorted(xs)
    n = len(xs)
    return None if not n else (xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2)


def _iso_us(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def unconfirmed_targets(trades: List[Dict[str, Any]], top: int = 3) -> List[Dict[str, Any]]:
    """The largest direction-unconfirmed flows of the tape: prints grouped by contract and report bucket
    (cross / stock / floor / late / other), ranked by premium. `largest` = the biggest single print of the group."""
    groups: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for t in trades:
        cond = _trade_cond(t)
        if flow_group(cond) != "unconf" or not t.get("t") or not t.get("sym"):
            continue
        bucket = REPORT_BUCKET.get(cond, "other")
        g = groups.setdefault((t["sym"], bucket), {
            "sym": t["sym"], "bucket": bucket, "type": t["type"], "expiry": t["expiry"], "strike": t["strike"],
            "premium": 0.0, "contracts": 0, "prints": 0, "ask_premium": 0.0, "bid_premium": 0.0,
            "first_t": t["t"], "last_t": t["t"], "open_interest": t.get("open_interest"), "largest": t})
        g["premium"] += t["premium"]
        g["contracts"] += t["size"]
        g["prints"] += 1
        if t["side"] in ("ask", "bid"):
            g[f"{t['side']}_premium"] += t["premium"]
        g["first_t"], g["last_t"] = min(g["first_t"], t["t"]), max(g["last_t"], t["t"])
        if t["size"] > g["largest"]["size"]:
            g["largest"] = t
    return sorted(groups.values(), key=lambda g: -g["premium"])[:top]


def flow_structure(target: Dict[str, Any], near_rows: List[Dict[str, Any]], known: Callable[[Any], bool] = lambda ts: True
                   ) -> Tuple[str, List[Dict[str, Any]]]:
    """Spread / Roll / Standalone from the prints around the target's largest print: a companion is another contract
    that printed within UNCONF_COMPANION_SECONDS of it for at least UNCONF_COMPANION_SHARE of its size.
    No companion -> standalone; a companion in another expiry -> roll; otherwise -> spread."""
    big = target["largest"]
    ts = parse_ts(big["t"])
    comp: Dict[str, Dict[str, Any]] = {}
    for r in near_rows:
        sym, dt_ = r.get("option_chain_id"), parse_ts(r.get("executed_at"))
        if (not sym or sym == target["sym"] or dt_ is None or ts is None or not known(r.get("executed_at"))
                or abs((dt_ - ts).total_seconds()) > UNCONF_COMPANION_SECONDS):
            continue
        occ = parse_occ(sym) or {}
        c = comp.setdefault(sym, {"sym": sym, "type": occ.get("type"), "expiry": occ.get("expiry"), "strike": occ.get("strike"),
                                  "contracts": 0, "premium": 0.0, "codes": []})
        c["contracts"] += inum(r.get("size")) or 0
        c["premium"] += num(r.get("premium")) or 0.0
        code = r.get("upstream_condition_detail")
        if code and code not in c["codes"]:
            c["codes"].append(code)
    keep = sorted((c for c in comp.values() if c["contracts"] >= UNCONF_COMPANION_SHARE * big["size"]),
                  key=lambda c: -c["contracts"])[:4]
    if not keep:
        return "standalone", []
    return ("roll" if any(c["expiry"] and c["expiry"] != target["expiry"] for c in keep) else "spread"), keep


def flow_iv_change(target: Dict[str, Any], rows: List[Dict[str, Any]], known: Callable[[Any], bool] = lambda ts: True,
                   spot: Optional[float] = None) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """IV before / after the flow from the prints of the same expiry and option type: `before` = the window ending
    one minute before the flow's first print, `after` = the window starting one minute after its last print. Returns
    (this strike, the other strikes, skew): per strike the median print IV on each side; other strikes = median of the
    per-strike changes over the strikes that printed on both sides; skew (call skew for a call, put skew for a put) =
    median IV of the out-of-the-money strikes minus the IV of the strike nearest `spot`, before and after."""
    t0, t1 = parse_ts(target["first_t"]), parse_ts(target["last_t"])
    w, gap = timedelta(minutes=UNCONF_IV_WINDOW_MIN), timedelta(minutes=1)
    before: Dict[float, List[float]] = defaultdict(list)
    after: Dict[float, List[float]] = defaultdict(list)
    for r in rows:
        dt_, iv = parse_ts(r.get("executed_at")), num(r.get("implied_volatility"))
        k = (parse_occ(r.get("option_chain_id")) or {}).get("strike")
        if dt_ is None or t0 is None or t1 is None or iv is None or k is None or not known(r.get("executed_at")):
            continue
        if t0 - w <= dt_ < t0 - gap:
            before[k].append(iv)
        elif t1 + gap < dt_ <= t1 + w:
            after[k].append(iv)
    k0 = target["strike"]
    b, a = _median(before.get(k0, [])), _median(after.get(k0, []))
    own = {"before": b, "after": a, "change": (a - b) if (a is not None and b is not None) else None,
           "n_before": len(before.get(k0, [])), "n_after": len(after.get(k0, []))}
    both = [k for k in before if k != k0 and k in after]
    diffs = [_median(after[k]) - _median(before[k]) for k in both]
    other = {"strikes": len(both), "change": _median(diffs),
             "before": _median([_median(before[k]) for k in both]), "after": _median([_median(after[k]) for k in both])}
    skew: Dict[str, Any] = {"atm_strike": None, "wing_strikes": 0, "before": None, "after": None, "change": None}
    both_all = [k for k in before if k in after]
    if spot and both_all:
        atm = min(both_all, key=lambda k: abs(k - spot))
        wing = [k for k in both_all if (k > atm if target["type"] == "call" else k < atm)]
        if wing:
            sb = _median([_median(before[k]) for k in wing]) - _median(before[atm])
            sa = _median([_median(after[k]) for k in wing]) - _median(after[atm])
            skew = {"atm_strike": atm, "wing_strikes": len(wing), "before": sb, "after": sa, "change": sa - sb}
    return own, other, skew


def follow_on_orders(target: Dict[str, Any], alerts: Optional[List[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    """Olivia: "后续订单是不是acend buy". UW flow alerts created after the flow's last print on the same option type
    and either the same strike (any expiry) or the same expiry with a strike within UNCONF_FOLLOW_STRIKE_BAND.
    ascending_buy = RepeatedHitsAscendingFill alerts with more ask-side than bid-side
    premium; descending_sell = RepeatedHitsDescendingFill alerts with more bid-side premium. None = no alert data."""
    if alerts is None:
        return None
    t1 = parse_ts(target["last_t"])
    sel = []
    for a in alerts:
        at = parse_ts(a.get("t"))
        if (at is None or t1 is None or at <= t1 or a.get("type") != target["type"]
                or a.get("strike") is None or not target.get("strike")):
            continue
        near = abs(a["strike"] - target["strike"]) <= UNCONF_FOLLOW_STRIKE_BAND * target["strike"]
        if not (a["strike"] == target["strike"] or (a.get("expiry") == target["expiry"] and near)):
            continue
        sel.append(a)

    def pack(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        return {"alerts": len(rows), "premium": sum(a.get("total_premium") or 0.0 for a in rows),
                "contracts": sum(a.get("size") or 0 for a in rows)}
    asc = [a for a in sel if "Ascending" in (a.get("rule") or "") and (a.get("ask_premium") or 0) > (a.get("bid_premium") or 0)]
    desc = [a for a in sel if "Descending" in (a.get("rule") or "") and (a.get("bid_premium") or 0) > (a.get("ask_premium") or 0)]
    pa, pd = pack(asc), pack(desc)
    read = "ascending_buy" if (asc and pa["premium"] > pd["premium"]) else "descending_sell" if (desc and pd["premium"] > pa["premium"]) else "none"
    return {"alerts": len(sel), "ascending_buy": pa, "descending_sell": pd, "read": read,
            "ask_premium": sum(a.get("ask_premium") or 0.0 for a in sel), "bid_premium": sum(a.get("bid_premium") or 0.0 for a in sel)}


def layer_unconfirmed_prints(ctx: Ctx, ot: Optional[LayerResult], fa: Optional[LayerResult] = None) -> LayerResult:
    """Companion legs, price location, IV and skew change and follow-on orders for the largest direction-unconfirmed
    flows of the tape (Olivia 2026-12-02)."""
    if not (ot and ot.ok):
        return FAIL("needs option-trades")
    alerts = (fa.data or {}).get("alerts") if (fa and fa.ok) else None
    targets = unconfirmed_targets((ot.data or {}).get("trades") or [], ctx.cfg.unconfirmed_flows)
    flows: List[Dict[str, Any]] = []
    notes: List[str] = []
    w = timedelta(minutes=UNCONF_IV_WINDOW_MIN)
    for i, g in enumerate(targets):
        big_ts = parse_ts(g["largest"]["t"])
        near = rows_of(ctx.get(f"unconf_{i + 1}_near", "/api/option-trades", {
            "ticker_symbol": ctx.T, "min_premium": 0, "limit": PAGE,
            "newer_than": _iso_us(big_ts - timedelta(seconds=2)), "older_than": _iso_us(big_ts + timedelta(seconds=2))}))
        structure, companions = flow_structure(g, near, ctx.known)
        big0 = g["largest"]
        me = next((r for r in near if r.get("option_chain_id") == g["sym"] and inum(r.get("size")) == big0["size"]
                   and parse_ts(r.get("executed_at")) == big_ts), None) or {}
        bid, ask, px = num(me.get("nbbo_bid")), num(me.get("nbbo_ask")), big0.get("price")
        price_pos = ((px - bid) / (ask - bid)) if (px is not None and bid is not None and ask is not None and ask > bid) else None
        spot = num(me.get("underlying_price")) or big0.get("underlying_price_unreliable")
        lo, older = _iso_us(parse_ts(g["first_t"]) - w), _iso_us(parse_ts(g["last_t"]) + w)
        seen: Dict[Any, Dict[str, Any]] = {}
        truncated = True
        for page in range(UNCONF_IV_PAGES):
            rows = rows_of(ctx.get(f"unconf_{i + 1}_iv_p{page + 1}", "/api/option-trades", {
                "ticker_symbol": ctx.T, "expiry_dates[]": g["expiry"], "type": g["type"], "min_premium": 0, "limit": PAGE,
                "newer_than": lo, "older_than": older}))
            new = 0
            for r in rows:
                k = r.get("id") or (r.get("executed_at"), r.get("option_chain_id"), r.get("size"), r.get("price"))
                if k not in seen:
                    seen[k] = r
                    new += 1
            stamps = [r.get("executed_at") for r in rows if r.get("executed_at")]
            if len(rows) < PAGE or not new or not stamps:
                truncated = False
                break
            older = min(stamps)
        own, other, skew = flow_iv_change(g, list(seen.values()), ctx.known, spot)
        if truncated or len(near) >= PAGE:
            notes.append(f"{g['sym']}: window not fully read (page limit)")
        big = g["largest"]
        flows.append({**{k: v for k, v in g.items() if k != "largest"},
                      "largest_print": {**{k: big.get(k) for k in ("t", "size", "price", "premium", "side", "code", "iv")},
                                        "nbbo_bid": bid, "nbbo_ask": ask, "price_pos": price_pos, "underlying_price": spot},
                      "structure": structure, "companions": companions,
                      "iv": own, "iv_other_strikes": other, "skew": skew, "follow_on": follow_on_orders(g, alerts),
                      "truncated": truncated or len(near) >= PAGE})
    return LayerResult(ok=True, as_of=(flows[0]["last_t"] if flows else ctx.D), rows=len(flows),
                       extra="none" if not flows else " ".join(f"{f['bucket']}:{f['structure']}" for f in flows),
                       notes=notes, data={
                           "flows": flows, "iv_window_minutes": UNCONF_IV_WINDOW_MIN,
                           "definition": "largest direction-unconfirmed flows of the option-trades tape (premium >= "
                                         "min_premium), by contract and bucket. structure: companion = another contract "
                                         f"printing within {UNCONF_COMPANION_SECONDS:g}s of the largest print for >= "
                                         f"{UNCONF_COMPANION_SHARE:.0%} of its size (none -> standalone, other expiry -> "
                                         "roll, else spread). iv = median print IV of this strike in the "
                                         f"{UNCONF_IV_WINDOW_MIN} minutes before the first print / after the last print; "
                                         "iv_other_strikes = median change over the other strikes of the same expiry and "
                                         "type that printed on both sides; skew = median IV of the out-of-the-money "
                                         "strikes minus the IV of the strike nearest spot (call skew for a call). "
                                         "largest_print.price_pos = (price - bid) / (ask - bid), 1 = at the ask. "
                                         "follow_on = UW flow alerts after the last print, same type and same strike, or "
                                         "same expiry with a strike within 10%; ascending_buy = RepeatedHitsAscendingFill with more ask-side "
                                         "premium. Windows and thresholds are ours"})


# --------------------------------------------------------------------------- L4 gex-levels
def layer_gex_levels(ctx: Ctx) -> LayerResult:
    end = ctx.K  # levels for D are recomputed through the session: point-in-time uses the prior session's levels
    days = ctx.cal.window(end, ctx.cfg.gex_days)
    series: Dict[str, List[Dict[str, Any]]] = {"vol": [], "oi": []}
    notes = pit_note(ctx, f"{ctx.D} levels are rebuilt through the session (look-ahead); using {end} levels; "
                          "see spot-gex for exposure at the cutoff")
    missing: List[str] = []
    for src in ("vol", "oi"):
        for d in days:
            body = ctx.get(f"gex_levels_{src}_{d}", f"/api/stock/{ctx.T}/gex-levels", {"date": d, "source": src}, cache_date=d)
            data = body.get("data") if isinstance(body, dict) else None
            if not isinstance(data, dict) or all(data.get(k) is None for k in ("call_wall", "put_wall", "gamma_flip", "gamma_magnet")):
                missing.append(f"{src}:{d}")
                continue
            if data.get("date") and data["date"] != d:
                notes.append(f"{src}:{d} answered with date {data['date']}")
            series[src].append({
                "requested": d, "date": data.get("date"), "time": data.get("time"), "source": data.get("source") or src,
                "call_wall": num(data.get("call_wall")), "put_wall": num(data.get("put_wall")),
                "gamma_flip": num(data.get("gamma_flip")), "gamma_magnet": num(data.get("gamma_magnet")),
                "nearby_flips": [num(x) for x in (data.get("nearby_flips") or [])],
            })
    latest = next((x for x in series["vol"] if x["requested"] == end), None)
    if latest is None:
        return FAIL(f"empty payload for {end} (source=vol)")
    changes = {}
    for src, rows in series.items():
        if len(rows) >= 2 and rows[-1]["requested"] == end:
            a, b = rows[-2], rows[-1]
            changes[src] = {"from": a["requested"], "to": b["requested"], **{
                k: (b[k] - a[k]) if (a[k] is not None and b[k] is not None) else None
                for k in ("call_wall", "put_wall", "gamma_flip", "gamma_magnet")}}
    if missing:
        notes.append(f"missing: {', '.join(missing)}")
    return LayerResult(ok=True, as_of=f"{latest['date']} {latest['time']}", rows=len(series["vol"]) + len(series["oi"]),
                       extra=f"days={len(days)} sources=vol,oi", notes=notes,
                       data={"levels_date": end, "latest": latest,
                             "latest_oi": next((x for x in series["oi"] if x["requested"] == end), None),
                             "series": series, "day_over_day_change": changes})


# --------------------------------------------------------------------------- L5 greek-exposure
def _net(r: Dict[str, Any], g: str) -> Optional[float]:
    c, p = num(r.get(f"call_{g}")), num(r.get(f"put_{g}"))
    return None if c is None and p is None else (c or 0.0) + (p or 0.0)


def layer_greek_exposure(ctx: Ctx) -> LayerResult:
    rows = rows_of(ctx.get("greek_exposure", f"/api/stock/{ctx.T}/greek-exposure", {"date": ctx.D}))
    if not rows:
        return FAIL("empty payload")
    by_date = {r["date"]: r for r in rows if r.get("date")}
    row = by_date.get(ctx.D)
    if row is None:
        return FAIL(f"no row for {ctx.D} (series max date {max(by_date) if by_date else 'n/a'})")
    today = {"date": ctx.D, **{k: num(row.get(k)) for k in (
        "call_gamma", "put_gamma", "call_delta", "put_delta", "call_vanna", "put_vanna", "call_charm", "put_charm")},
        "net_gamma": _net(row, "gamma"), "net_delta": _net(row, "delta"),
        "net_vanna": _net(row, "vanna"), "net_charm": _net(row, "charm")}
    series = [{"date": d, "net_gamma": _net(r, "gamma"), "net_delta": _net(r, "delta")}
              for d, r in sorted(by_date.items()) if d <= ctx.D][-21:]
    order = "ascending" if rows[0].get("date", "") <= rows[-1].get("date", "") else "descending"
    ng = today["net_gamma"]
    return LayerResult(ok=True, as_of=ctx.D, rows=len(rows), extra=(f"net_gamma={ng:.4f}" if ng is not None else ""),
                       notes=pit_note(ctx, "UW computes daily greek exposure from open interest at the open, so the D row is known at the cutoff"),
                       data={"today": today, "series_21d": series, "payload_order": order,
                             "note": "row picked by date == D (max date), never by position"})


# --------------------------------------------------------------------------- L6-8 shorts
def _latest_on_or_before(rows: List[Dict[str, Any]], key: str, D: str) -> Optional[Dict[str, Any]]:
    cand = [r for r in rows if r.get(key) and (ny_date(r[key]) or "") <= D]
    return max(cand, key=lambda r: str(r[key])) if cand else None


FINRA_PUBLISH_LAG_BDAYS = 7   # a settlement is disseminated about 7 business days after the settlement date


def published_by(settlement: str, d: str) -> bool:
    """Whether a FINRA settlement date had been published by day d (weekdays only; holidays ignored)."""
    day, n = date.fromisoformat(settlement), 0
    while n < FINRA_PUBLISH_LAG_BDAYS:
        day += timedelta(days=1)
        n += day.weekday() < 5
    return day.isoformat() <= d


def layer_short_interest(ctx: Ctx) -> LayerResult:
    rows = rows_of(ctx.get("short_interest_v2", f"/api/shorts/{ctx.T}/interest-float/v2"))
    if ctx.D < ctx.today_ny:   # past date: drop settlements that were not public yet on D (no look-ahead)
        rows = [r for r in rows if r.get("market_date") and published_by(r["market_date"], ctx.D)]
    latest = _latest_on_or_before(rows, "market_date", ctx.D)
    if not latest:
        return FAIL("empty payload" if not rows else f"no row on or before {ctx.D}")
    fields = ("market_date", "si_float", "si_float_with_synth_long_pct_of_total_shares", "days_to_cover",
              "short_interest", "total_float", "fee_rate", "rebate_rate", "short_shares_available")
    pick = lambda r: {k: (r.get(k) if k == "market_date" else num(r.get(k))) for k in fields}
    lag = days_between(latest["market_date"], ctx.D)
    series = [pick(r) for r in sorted((r for r in rows if r.get("market_date") and r["market_date"] <= ctx.D),
                                      key=lambda r: r["market_date"], reverse=True)[:6]]
    return LayerResult(ok=True, as_of=latest["market_date"], rows=len(rows), extra=f"lag={lag}d",
                       notes=[f"FINRA short interest lags; {lag} calendar days behind {ctx.D}"]
                       + pit_note(ctx, "latest settlement date on or before D (publication lag not modeled)"),
                       data={"latest": pick(latest), "lag_days": lag, "series": series})


def layer_short_volume(ctx: Ctx) -> LayerResult:
    body = ctx.get("short_volume", f"/api/shorts/{ctx.T}/volume-and-ratio")
    rows = rows_of(body, "si")  # rows live under `si`, not `data`
    bound = ctx.K  # T+1 data: D's file is published after the close, so point-in-time stops at K
    latest = _latest_on_or_before(rows, "market_date", bound)
    if not latest:
        return FAIL("empty payload (`si`)" if not rows else f"no row on or before {bound}")
    pick = lambda r: {"market_date": r.get("market_date"), "short_volume": num(r.get("short_volume")),
                      "total_volume": num(r.get("total_volume")), "short_volume_ratio": num(r.get("short_volume_ratio"))}
    series = [pick(r) for r in sorted((r for r in rows if r.get("market_date") and r["market_date"] <= bound),
                                      key=lambda r: r["market_date"], reverse=True)[:20]]
    return LayerResult(ok=True, as_of=latest["market_date"], rows=len(rows),
                       extra=f"ratio={num(latest.get('short_volume_ratio')):.3f}" if num(latest.get("short_volume_ratio")) is not None else "",
                       notes=pit_note(ctx, f"{ctx.D} short volume is published after the close; latest known session {bound}"),
                       data={"latest": pick(latest), "series_20d": series})


def layer_short_data(ctx: Ctx) -> LayerResult:
    rows = [r for r in rows_of(ctx.get("short_data", f"/api/shorts/{ctx.T}/data")) if ctx.known(r.get("timestamp"))]
    latest = _latest_on_or_before(rows, "timestamp", ctx.D)
    if not latest:
        return FAIL("empty payload" if not rows else f"no row on or before {ctx.D}")
    pick = lambda r: {"timestamp": r.get("timestamp"), "fee_rate": num(r.get("fee_rate")),
                      "rebate_rate": num(r.get("rebate_rate")), "short_shares_available": inum(r.get("short_shares_available"))}
    per_day: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        d = ny_date(r.get("timestamp"))
        if d and d <= ctx.D and (d not in per_day or str(r["timestamp"]) > str(per_day[d]["timestamp"])):
            per_day[d] = r
    series = [dict(pick(per_day[d]), date=d) for d in sorted(per_day, reverse=True)[:20]]
    return LayerResult(ok=True, as_of=latest["timestamp"], rows=len(rows),
                       notes=pit_note(ctx, "latest borrow update at or before the cutoff"),
                       data={"latest": pick(latest), "daily_last_20d": series})


# --------------------------------------------------------------------------- supplemental: price
def hv_series(bars: List[List[Any]], n: int = 20) -> List[List[Any]]:
    """[date, HV_n] for every bar with n prior daily log returns (SHORT_ENGINE §5.3: IV30 vs HV20)."""
    closes = [(b[0], b[4]) for b in bars if b[4]]
    rets = [(d1, math.log(c1 / c0)) for (_, c0), (d1, c1) in zip(closes[:-1], closes[1:]) if c0 and c1]
    out = []
    for i in range(n - 1, len(rets)):
        win = [r for _, r in rets[i - n + 1:i + 1]]
        m = sum(win) / n
        out.append([rets[i][0], math.sqrt(sum((r - m) ** 2 for r in win) / (n - 1)) * math.sqrt(252)])
    return out


def layer_ohlc_daily(ctx: Ctx) -> LayerResult:
    end = ctx.K  # D's daily candle is not final at a point-in-time cutoff (see derived.session_so_far)
    rows = [r for r in rows_of(ctx.get("ohlc_1d", f"/api/stock/{ctx.T}/ohlc/1d", {"timeframe": "1Y"}))
            if r.get("market_time") == "r" and r.get("date") and r["date"] <= end]
    rows.sort(key=lambda r: r["date"])  # payload is newest-first, 3 rows/day
    if not rows or rows[-1]["date"] != end:
        return FAIL(f"no regular-session daily candle for {end}")
    bars = [[r["date"], num(r.get("open")), num(r.get("high")), num(r.get("low")), num(r.get("close")), inum(r.get("volume"))] for r in rows]
    closes = [b[4] for b in bars]
    trs = [max(h - l, abs(h - pc), abs(l - pc)) for (_, _, h, l, _, _), pc in zip(bars[1:], closes[:-1])
           if None not in (h, l, pc)]
    ret = lambda k: (closes[-1] / closes[-1 - k] - 1) if len(closes) > k and closes[-1 - k] else None
    hv = hv_series(bars, 20)
    derived = {"close": closes[-1], "ret_1d": ret(1), "ret_5d": ret(5), "ret_21d": ret(21),
               "atr14_simple": (sum(trs[-14:]) / 14) if len(trs) >= 14 else None,
               "high_20d": max(b[2] for b in bars[-20:]), "low_20d": min(b[3] for b in bars[-20:]),
               "hv20": hv[-1][1] if hv else None,
               "hv20_series_60": hv[-60:],
               "hv20_definition": "annualized stdev of the last 20 daily log returns (close to close) x sqrt(252)"}
    return LayerResult(ok=True, as_of=end, rows=len(bars), notes=pit_note(ctx, f"daily bars through {end}"),
                       data={"bars": bars, "derived": derived, "columns": ["date", "open", "high", "low", "close", "volume"]})


def bars_4h(days: Dict[str, List[List[Any]]]) -> List[List[Any]]:
    """RTH 4H bars from 5m rows ([start_time, o, h, l, c, v, market_time]): per session AM = 09:30-13:30 ET and
    PM = 13:30-16:00 ET (the usual 4H split of a US session). n5m = 5m bars in it (48 AM / 30 PM when complete)."""
    out = []
    for d in sorted(days):
        seg: Dict[str, List[List[Any]]] = {"AM": [], "PM": []}
        for r in days[d]:
            t = parse_ts(r[0])
            if r[6] != "r" or t is None or None in r[1:5]:
                continue
            t = t.astimezone(NY)
            seg["AM" if t.hour * 60 + t.minute < 13 * 60 + 30 else "PM"].append(r)
        for name in ("AM", "PM"):
            b = seg[name]
            if b:
                out.append([d, name, b[0][1], max(x[2] for x in b), min(x[3] for x in b), b[-1][4],
                            sum(x[5] or 0 for x in b), len(b)])
    return out


def layer_ohlc_5m(ctx: Ctx) -> LayerResult:
    days = ctx.cal.window(ctx.D, max(ctx.cfg.flow_days, ctx.cfg.bars_4h_days))
    keep = set(days[-ctx.cfg.flow_days:])   # raw 5m rows only for the flow window; older days feed the 4H bars
    out: Dict[str, List[List[Any]]] = {}
    for d in days:
        rows = [r for r in rows_of(ctx.get(f"ohlc_5m_{d}", f"/api/stock/{ctx.T}/ohlc/5m", {"date": d}, cache_date=d))
                if ny_date(r.get("start_time")) == d]
        if d == ctx.D:  # keep bars that had closed by the cutoff
            rows = [r for r in rows if ctx.known(r.get("end_time")) if r.get("end_time")] if ctx.pit else rows
        rows.sort(key=lambda r: r["start_time"])
        if rows:
            out[d] = [[r["start_time"], num(r.get("open")), num(r.get("high")), num(r.get("low")),
                       num(r.get("close")), inum(r.get("volume")), r.get("market_time")] for r in rows]
    if ctx.D not in out:
        return FAIL(f"empty payload for {ctx.D}" + (" before the cutoff" if ctx.pit else ""))
    last = out[ctx.D][-1][0]
    raw = {d: v for d, v in out.items() if d in keep}
    return LayerResult(ok=True, as_of=last, rows=sum(len(v) for v in raw.values()), extra=f"days={len(raw)}/{len(keep)}",
                       notes=pit_note(ctx, f"{ctx.D} bars closed by the cutoff (last bar starts {last})"),
                       data={"columns": ["start_time", "open", "high", "low", "close", "volume", "market_time"], "days": raw,
                             "bars_4h": {"columns": ["date", "bar", "open", "high", "low", "close", "volume", "n5m"],
                                         "rows": bars_4h(out),
                                         "definition": "RTH only; AM = 09:30-13:30 ET, PM = 13:30-16:00 ET; "
                                                       "n5m = 5m bars (48 / 30 when complete)"}})


# --------------------------------------------------------------------------- supplemental: OI
def layer_oi_change(ctx: Ctx) -> LayerResult:
    seen: Dict[str, Dict[str, Any]] = {}
    pages = 0
    for page in range(ctx.cfg.max_pages):
        rows = rows_of(ctx.get(f"oi_change_p{page}", f"/api/stock/{ctx.T}/oi-change", {"date": ctx.D, "limit": PAGE, "page": page}))
        pages += 1
        new = 0
        for r in rows:
            s = r.get("option_symbol")
            if s and s not in seen:
                seen[s] = r
                new += 1
        if len(rows) < PAGE or new == 0:
            break
    if not seen:
        return FAIL("empty payload")
    contracts = []
    for r in seen.values():
        occ = parse_occ(r.get("option_symbol")) or {}
        contracts.append({
            "sym": r.get("option_symbol"), "type": occ.get("type"), "strike": occ.get("strike"), "expiry": occ.get("expiry"),
            "dte": days_between(ctx.D, occ["expiry"]) if occ.get("expiry") else None,
            "curr_date": r.get("curr_date"), "last_date": r.get("last_date"),
            "curr_oi": inum(r.get("curr_oi")), "last_oi": inum(r.get("last_oi")),
            "oi_diff": inum(r.get("oi_diff_plain")), "oi_change_pct": num(r.get("oi_change")),
            "prev_ask_volume": inum(r.get("prev_ask_volume")), "prev_bid_volume": inum(r.get("prev_bid_volume")),
            "prev_mid_volume": inum(r.get("prev_mid_volume")), "prev_multi_leg_volume": inum(r.get("prev_multi_leg_volume")),
            "prev_stock_multi_leg_volume": inum(r.get("prev_stock_multi_leg_volume")),
            "prev_total_premium": num(r.get("prev_total_premium")), "volume": inum(r.get("volume")),
            "trades": inum(r.get("trades")), "days_of_oi_increases": inum(r.get("days_of_oi_increases")),
            "days_of_vol_greater_than_oi": inum(r.get("days_of_vol_greater_than_oi")),
        })
    curr_dates = sorted({c["curr_date"] for c in contracts if c["curr_date"]})
    notes = [] if curr_dates == [ctx.D] else [f"curr_date values {curr_dates} (expected {ctx.D})"]
    notes += pit_note(ctx, "OI is published before the open and volumes are from the prior session, so the D table is known at the cutoff")
    tot: Dict[str, int] = defaultdict(int)
    for c in contracts:
        if c["type"] and c["oi_diff"] is not None:
            tot[f"{c['type']}_oi_diff"] += c["oi_diff"]
    ranked = sorted((c for c in contracts if c["oi_diff"] is not None), key=lambda c: c["oi_diff"])
    return LayerResult(ok=True, as_of=(curr_dates[-1] if curr_dates else ctx.D), rows=len(contracts), extra=f"pages={pages}",
                       notes=notes, data={
                           "note": "curr_oi vs last_oi, with the prior session's ask/bid volume on the same row (SHORT_ENGINE §6.2)",
                           "totals": dict(tot), "top_increase": ranked[::-1][:20], "top_decrease": ranked[:20],
                           "contracts": contracts})


def _norm_contract(r: Dict[str, Any], D: str) -> Dict[str, Any]:
    occ = parse_occ(r.get("option_symbol")) or {}
    vol, oi, poi = inum(r.get("volume")), inum(r.get("open_interest")), inum(r.get("prev_oi"))
    return {
        "sym": r.get("option_symbol"), "type": occ.get("type"), "strike": occ.get("strike"), "expiry": occ.get("expiry"),
        "dte": days_between(D, occ["expiry"]) if occ.get("expiry") else None,
        "volume": vol, "open_interest": oi, "prev_oi": poi,
        "oi_diff": (oi - poi) if (oi is not None and poi is not None) else None,
        "vol_gt_oi": (vol is not None and oi is not None and vol > oi),
        **{k: inum(r.get(k)) for k in ("ask_volume", "bid_volume", "mid_volume", "no_side_volume", "sweep_volume",
                                       "multi_leg_volume", "stock_multi_leg_volume", "floor_volume")},
        "total_premium": num(r.get("total_premium")), "iv": num(r.get("implied_volatility")),
        "delta": num(r.get("delta")), "gamma": num(r.get("gamma")),
        "nbbo_bid": num(r.get("nbbo_bid")), "nbbo_ask": num(r.get("nbbo_ask")), "last_tape_time": r.get("last_tape_time"),
    }


def chain_depth(contracts: List[Dict[str, Any]], D: str, thin_below: int) -> Dict[str, Any]:
    """nstrk for the THIN rule (SHORT_ENGINE §8.2): distinct strikes with a valid contract, i.e. traded today
    (volume > 0, last tape on D, New York time) with a two-sided NBBO, across all expiries (the THIN flag);
    per-expiry and nearest-monthly counts are kept for reference."""
    per: Dict[str, set] = defaultdict(set)
    for c in contracts:
        if (c["volume"] or 0) > 0 and (c["nbbo_bid"] or 0) > 0 and (c["nbbo_ask"] or 0) > 0 \
                and ny_date(c["last_tape_time"]) == D and c["expiry"] and c["strike"] is not None:
            per[c["expiry"]].add(c["strike"])
    monthly = sorted(e for e in per if e >= D and date.fromisoformat(e) == third_friday(int(e[:4]), int(e[5:7])))
    front = monthly[0] if monthly else None
    n_front = len(per[front]) if front else None
    n_all = len({k for v in per.values() for k in v})
    return {"nstrk": n_all, "thin": n_all < thin_below, "thin_below": thin_below,
            "nstrk_front_monthly": n_front, "front_monthly_expiry": front,
            "nstrk_by_expiry": {e: len(v) for e, v in sorted(per.items())},
            "definition": "valid contract = volume > 0, last tape on D (NY), nbbo_bid > 0 and nbbo_ask > 0; "
                          "nstrk = distinct strikes with a valid call or put, all expiries (THIN = nstrk < thin_below)"}


def layer_option_contracts(ctx: Ctx) -> LayerResult:
    latest = ctx.cal.latest()
    if ctx.pit:
        return FAIL("live snapshot with no time filter; not point-in-time (OI side is in oi-change)")
    if ctx.D != latest:
        return FAIL(f"live snapshot only (latest trading day {latest})")
    path = f"/api/stock/{ctx.T}/option-contracts"
    base = {"exclude_zero_vol_chains": "true", "limit": PAGE}
    rows = rows_of(ctx.get("option_contracts", path, base))
    split = False
    if len(rows) >= PAGE:  # endpoint caps at 500 rows: split by expiry
        exps = [r.get("expires") for r in rows_of(ctx.get("expiry_breakdown", f"/api/stock/{ctx.T}/expiry-breakdown", {"date": ctx.D}))
                if r.get("expires") and (inum(r.get("volume")) or 0) > 0]
        by_sym: Dict[str, Dict[str, Any]] = {}
        for e in exps:
            for r in rows_of(ctx.get(f"option_contracts_{e}", path, dict(base, expiry=e))):
                by_sym[r.get("option_symbol")] = r
        rows, split = list(by_sym.values()), True
    if not rows:
        return FAIL("empty payload")
    contracts = sorted((_norm_contract(r, ctx.D) for r in rows), key=lambda c: -(c["volume"] or 0))
    depth = chain_depth(contracts, ctx.D, ctx.cfg.thin_strikes)
    return LayerResult(ok=True, as_of=max((c["last_tape_time"] or "") for c in contracts) or ctx.D, rows=len(contracts),
                       extra=("split_by_expiry " if split else "") + f"nstrk={depth['nstrk']}",
                       data={"contracts": contracts, "filter": "contracts with volume today", "chain_depth": depth})


def layer_oi_per_strike(ctx: Ctx) -> LayerResult:
    days = ctx.cal.window(ctx.D, 2)
    tables = {}
    for d in days:
        rows = rows_of(ctx.get(f"oi_per_strike_{d}", f"/api/stock/{ctx.T}/oi-per-strike", {"date": d}, cache_date=d))
        tables[d] = {num(r.get("strike")): (inum(r.get("call_oi")) or 0, inum(r.get("put_oi")) or 0) for r in rows if num(r.get("strike")) is not None}
    if not tables.get(ctx.D):
        return FAIL(f"empty payload for {ctx.D}")
    prev = days[0] if len(days) == 2 else None
    pt = tables.get(prev, {}) if prev else {}
    strikes = [[k, c, p, (c - pt[k][0]) if k in pt else None, (p - pt[k][1]) if k in pt else None]
               for k, (c, p) in sorted(tables[ctx.D].items())]
    return LayerResult(ok=True, as_of=ctx.D, rows=len(strikes), extra=f"prev={prev}",
                       data={"columns": ["strike", "call_oi", "put_oi", "call_oi_change", "put_oi_change"],
                             "prev_date": prev, "strikes": strikes})


def layer_options_volume(ctx: Ctx) -> LayerResult:
    end = ctx.K  # daily totals: D's row is end-of-day
    # the endpoint ignores `date` and returns the latest `limit` sessions, so a past D needs a longer window
    limit = min(500, max(30, sum(1 for d in ctx.cal.days if d > end) + 10))
    rows = sorted((r for r in rows_of(ctx.get("options_volume", f"/api/stock/{ctx.T}/options-volume", {"limit": limit}))
                   if r.get("date") and r["date"] <= end), key=lambda r: r["date"])
    if not rows or rows[-1]["date"] != end:
        return FAIL(f"no row for {end}")
    keep = lambda r: {k: (v if k == "date" else num(v)) for k, v in r.items()}
    return LayerResult(ok=True, as_of=end, rows=len(rows), notes=pit_note(ctx, f"daily rows through {end}"),
                       data={"series": [keep(r) for r in rows]})


# --------------------------------------------------------------------------- supplemental: IV / tails / activity
def layer_interpolated_iv(ctx: Ctx) -> LayerResult:
    end = ctx.K  # end-of-day values
    rows = rows_of(ctx.get(f"interpolated_iv_{end}", f"/api/stock/{ctx.T}/interpolated-iv", {"date": end}, cache_date=end if ctx.pit else None))
    if not rows:
        return FAIL("empty payload")
    term = [{"days": inum(r.get("days")), "volatility": num(r.get("volatility")),
             "implied_move_perc": num(r.get("implied_move_perc")), "percentile": num(r.get("percentile"))} for r in rows]
    return LayerResult(ok=True, as_of=rows[0].get("date") or end, rows=len(term), notes=pit_note(ctx, f"prior close {end}"),
                       data={"term": term})


def layer_iv_rv(ctx: Ctx) -> LayerResult:
    """IV30 by date plus UW's 21-day realized vol (SHORT_ENGINE §5.3). UW pairs IV on `date` with the RV of the
    21 sessions that follow it (window end = `unshifted_rv_date`), so RV is re-keyed to its window end to get a
    trailing series; recent rows have no RV yet. HV20 from daily closes is in ohlc-daily."""
    end = ctx.K  # end-of-day values
    rows = rows_of(ctx.get(f"volatility_realized_{end}", f"/api/stock/{ctx.T}/volatility/realized",
                           {"date": end, "timeframe": "3M", "days": 21}, cache_date=end))
    rows = sorted((r for r in rows if r.get("date") and r["date"] <= end), key=lambda r: r["date"])
    if not rows:
        return FAIL("empty payload")
    iv30 = [[r["date"], num(r.get("implied_volatility")), num(r.get("price"))] for r in rows]
    rv21 = sorted([[r["unshifted_rv_date"], num(r.get("realized_volatility"))] for r in rows
                   if r.get("unshifted_rv_date") and r["unshifted_rv_date"] <= end and num(r.get("realized_volatility")) is not None])
    if iv30[-1][0] != end:
        return FAIL(f"no IV row for {end} (last {iv30[-1][0]})")
    return LayerResult(ok=True, as_of=end, rows=len(rows), extra=f"iv30={iv30[-1][1]} rv21_last={rv21[-1] if rv21 else None}",
                       notes=pit_note(ctx, f"end-of-day values through {end}"),
                       data={"iv30": iv30, "iv30_columns": ["date", "iv30", "close"],
                             "rv21_trailing": rv21, "rv21_columns": ["window_end", "rv21"],
                             "definition": "iv30 = UW implied_volatility (30 calendar days) on date; rv21_trailing = UW "
                                           "realized_volatility (21 sessions) keyed to the window's last day"})


def layer_option_sentiment(ctx: Ctx) -> LayerResult:
    end = ctx.K
    body = ctx.get(f"option_sentiment_{end}", f"/api/stock/{ctx.T}/volatility/option-sentiment", {"date": end},
                   cache_date=end if ctx.pit else None)
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict) or not data.get("latest"):
        return FAIL("empty payload")
    hist = [h for h in (data.get("history") or []) if h.get("date") and h["date"] <= end][-30:]
    latest = data["latest"]
    notes = ([] if latest.get("date") == end else [f"latest.date={latest.get('date')}"]) + pit_note(ctx, f"prior close {end}")
    return LayerResult(ok=True, as_of=latest.get("date"), rows=len(hist), notes=notes,
                       data={"latest": latest, "history_30": hist,
                             "note": "AVAR = call vs put IV asymmetry (upside-tail proxy); VWKS = volume-weighted strike vs spot"})


def layer_unusualness(ctx: Ctx) -> LayerResult:
    latest = ctx.cal.latest()
    if ctx.pit:
        return FAIL("endpoint has no date or time parameter; not point-in-time")
    if ctx.D != latest:
        return FAIL(f"endpoint has no date parameter; only the latest day ({latest})")
    body = ctx.get("unusualness", f"/api/stock/{ctx.T}/unusualness")
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict) or not data:
        return FAIL("empty payload")
    notes = [] if data.get("date") == ctx.D else [f"answered for {data.get('date')}"]
    return LayerResult(ok=True, as_of=data.get("date"), rows=1, notes=notes, data=data)


def _bucket_end(D: str, hr_min: Any) -> Optional[datetime]:
    s = str(hr_min or "")
    if not re.match(r"^\d{3,4}$", s):
        return None
    s = s.zfill(4)
    return datetime.combine(date.fromisoformat(D), dtime(int(s[:2]), int(s[2:])), NY)


def layer_options_pulse(ctx: Ctx) -> LayerResult:
    body = ctx.get("options_pulse", f"/api/stock/{ctx.T}/options-pulse", {"date": ctx.D}, cache_date=ctx.D)
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict) or not data.get("latest"):
        return FAIL("empty payload")
    if data["latest"].get("trd_dt") and data["latest"]["trd_dt"] != ctx.D:
        return FAIL(f"payload is for {data['latest']['trd_dt']}, not {ctx.D}")
    intraday = data.get("intraday") or []
    latest = data["latest"]
    if ctx.pit:  # hr_min labels the end of each 10-minute bucket (first bucket 0940)
        intraday = [b for b in intraday if (_bucket_end(ctx.D, b.get("hr_min")) or ctx.cutoff + timedelta(days=1)) <= ctx.cutoff]
        if not intraday:
            return FAIL("no 10-minute bucket had closed by the cutoff (first bucket ends 09:40 ET)")
        latest = intraday[-1]
    return LayerResult(ok=True, as_of=f"{latest.get('trd_dt') or ctx.D} {latest.get('hr_min')}", rows=len(intraday),
                       notes=pit_note(ctx, "buckets closed by the cutoff"),
                       data={"latest": latest, "intraday": intraday,
                             "note": "call_txn / put_txn = opening-buy transaction counts (Nasdaq Options Pulse)"})


def pick_rr_expiry(expiries: List[str], D: str, target: int = 30, lo: int = 14, hi: int = 60) -> Optional[str]:
    """Monthly (third Friday) expiry closest to `target` DTE within [lo, hi]; any expiry if no monthly fits."""
    d0 = date.fromisoformat(D)
    dte = lambda e: (date.fromisoformat(e) - d0).days
    ok = sorted(e for e in set(expiries) if lo <= dte(e) <= hi)
    monthly = [e for e in ok if date.fromisoformat(e) == third_friday(int(e[:4]), int(e[5:7]))]
    pool = monthly or ok
    return min(pool, key=lambda e: (abs(dte(e) - target), e)) if pool else None


def layer_rr_skew(ctx: Ctx, oi_change: Optional[LayerResult]) -> LayerResult:
    exps = [c["expiry"] for c in ((oi_change.data or {}).get("contracts") or []) if c.get("expiry")] if (oi_change and oi_change.ok) else []
    if not exps:  # fall back to the next three monthly expiries
        d0 = date.fromisoformat(ctx.D)
        exps = []
        for i in range(3):
            m = d0.month - 1 + i
            exps.append(third_friday(d0.year + m // 12, m % 12 + 1).isoformat())
    expiry = pick_rr_expiry(exps, ctx.D)
    if not expiry:
        return FAIL("no expiry 14-60 DTE available")
    end = ctx.K  # end-of-day skew
    rows = rows_of(ctx.get("rr_skew", f"/api/stock/{ctx.T}/historical-risk-reversal-skew",
                           {"expiry": expiry, "delta": 25, "date": end}))
    rows = sorted((r for r in rows if r.get("date") and r["date"] <= end), key=lambda r: r["date"])
    if not rows:
        return FAIL(f"empty payload (expiry {expiry})")
    series = [{"date": r["date"], "risk_reversal": num(r.get("risk_reversal"))} for r in rows][-60:]
    return LayerResult(ok=True, as_of=rows[-1]["date"], rows=len(rows), extra=f"expiry={expiry} delta=25",
                       notes=pit_note(ctx, f"series through {end}"),
                       data={"expiry": expiry, "delta": 25, "series": series,
                             "note": "risk_reversal = put IV - call IV at matching |delta|"})


# --------------------------------------------------------------------------- supplemental: flow history / structures
def layer_multi_leg(ctx: Ctx) -> LayerResult:
    days = ctx.cal.window(ctx.D, ctx.cfg.flow_days)
    per_day: Dict[str, Any] = {}
    for d in days:
        start, end = ny_day_bounds_utc(d)
        rows: Dict[str, Dict[str, Any]] = {}
        # `offset` is a page index here (0, 1, 2 ...), not a row offset; UW caps the target at 5,000 rows
        for page in range(5000 // PAGE):
            batch = rows_of(ctx.get(f"multi_leg_{d}_o{page}", "/api/option-trades/multi-leg", {
                "ticker_symbol": ctx.T, "newer_than": start, "older_than": end, "limit": PAGE, "offset": page,
                "min_size": ctx.cfg.multileg_min_size}, cache_date=d))
            for r in batch:
                rows[r.get("id") or json.dumps(r, sort_keys=True)] = r
            if len(batch) < PAGE:
                break
        strategies = []
        for r in rows.values():
            if d == ctx.D and not ctx.known(r.get("executed_at")):
                continue
            strategies.append({
                "id": r.get("id"), "t": r.get("executed_at"), "strategy": r.get("strategy"), "direction": r.get("direction"),
                "net_side": r.get("net_side"), "all_opening_legs": r.get("all_opening_legs"),
                "strikes": [num(x) for x in (r.get("strikes") or [])], "ratios": r.get("ratios"),
                "size": inum(r.get("size")), "net_premium": num(r.get("net_premium")), "total_premium": num(r.get("total_premium")),
                "min_dte": inum(r.get("min_dte")), "max_dte": inum(r.get("max_dte")),
                "diff_types": r.get("diff_types"), "diff_expirations": r.get("diff_expirations"),
                "net_delta": num(r.get("net_delta")), "net_gamma": num(r.get("net_gamma")),
                "underlying_price": num(r.get("underlying_price")),
            })
        summary: Dict[str, Dict[str, float]] = {}
        for s in strategies:
            k = f"{s['strategy']}|{s['net_side']}"
            a = summary.setdefault(k, {"count": 0, "contracts": 0, "total_premium": 0.0})
            a["count"] += 1
            a["contracts"] += s["size"] or 0
            a["total_premium"] += s["total_premium"] or 0.0
        per_day[d] = {"count": len(strategies), "by_strategy_side": summary,
                      "risk_reversals": [s for s in strategies if s["strategy"] == "risk_reversal"],
                      "roll_shapes": [s for s in strategies if s["strategy"] in ROLL_SHAPES],
                      "strategies": strategies}
    return LayerResult(ok=True, as_of=(ctx.cutoff_iso if ctx.pit else ctx.D), rows=sum(v["count"] for v in per_day.values()),
                       extra=f"days={len(days)} min_size={ctx.cfg.multileg_min_size}",
                       notes=pit_note(ctx, f"{ctx.D} strategies executed by the cutoff"),
                       data={"note": "risk_reversal = collar shape; vertical / diagonal / calendar = roll shapes",
                             "per_day": per_day})


FLOW_STRIKE_COLS = ["strike", "call_volume_ask_side", "call_volume_bid_side", "call_premium_ask_side", "call_premium_bid_side",
                    "put_volume_ask_side", "put_volume_bid_side", "put_premium_ask_side", "put_premium_bid_side",
                    "call_volume", "put_volume", "call_premium", "put_premium"]


def layer_flow_per_strike(ctx: Ctx) -> LayerResult:
    days = ctx.cal.window(ctx.D, ctx.cfg.flow_days)
    cols = FLOW_STRIKE_COLS
    out: Dict[str, List[List[Any]]] = {}
    partial = None
    for d in days:
        if ctx.pit and d == ctx.D:
            # flow-per-strike-intraday only carries the day's top strikes (~8), so D up to the cutoff is kept apart
            rows = [r for r in rows_of(ctx.get(f"flow_per_strike_intraday_{d}", f"/api/stock/{ctx.T}/flow-per-strike-intraday",
                                               {"date": d}, cache_date=d)) if ctx.known(r.get("timestamp"))]
            agg: Dict[float, List[float]] = {}
            for r in rows:
                k = num(r.get("strike"))
                if k is None:
                    continue
                a = agg.setdefault(k, [0.0] * (len(cols) - 1))
                for i, c in enumerate(cols[1:]):
                    a[i] += num(r.get(c)) or 0.0
            partial = {"date": d, "until": ctx.cutoff_iso, "strikes": [[k] + v for k, v in sorted(agg.items())],
                       "coverage": "subset: UW's intraday per-strike feed only covers the day's top strikes; "
                                   "complete per-minute totals are in net-prem-ticks"}
            continue
        body = ctx.get(f"flow_per_strike_{d}", f"/api/stock/{ctx.T}/flow-per-strike", {"date": d}, cache_date=d)
        rows = rows_of(body)  # bare list
        rows = [r for r in rows if (r.get("date") or d) == d]
        if rows:
            out[d] = sorted(([num(r.get(c)) for c in cols] for r in rows), key=lambda x: x[0] or 0)
    last = ctx.K
    if last not in out:
        return FAIL(f"empty payload for {last}")
    extra = f"days={len(out)}/{len(days) - (1 if ctx.pit else 0)}"
    if partial is not None:
        extra += f" D-partial strikes={len(partial['strikes'])}"
    notes = pit_note(ctx, f"complete days through {last}; {ctx.D} up to the cutoff is a top-strikes subset in d_partial") if ctx.pit else []
    return LayerResult(ok=True, as_of=last, rows=len(out[last]), extra=extra, notes=notes,
                       data={"columns": cols, "days": out, "d_partial": partial})


def layer_net_prem_ticks(ctx: Ctx) -> LayerResult:
    raw = rows_of(ctx.get("net_prem_ticks", f"/api/stock/{ctx.T}/net-prem-ticks", {"date": ctx.D}, cache_date=ctx.D))
    rows = [r for r in raw if (r.get("date") or ny_date(r.get("tape_time"))) == ctx.D
            and ctx.known(r.get("tape_time"), lag_seconds=60)]  # tape_time = minute start
    if not rows:
        if raw and not any((r.get("date") or ny_date(r.get("tape_time"))) == ctx.D for r in raw):
            return FAIL(f"payload is not for {ctx.D}")
        return FAIL("empty payload" + (" before the cutoff" if ctx.pit else ""))
    cols = ["tape_time", "net_call_premium", "net_put_premium", "net_call_volume", "net_put_volume", "net_delta",
            "call_volume", "put_volume"]
    ticks = [[r.get("tape_time")] + [num(r.get(c)) for c in cols[1:]] for r in rows]
    ticks.sort(key=lambda x: x[0] or "")
    totals = {c: sum((t[i] or 0.0) for t in ticks) for i, c in enumerate(cols) if i > 0}
    return LayerResult(ok=True, as_of=ticks[-1][0] if ctx.pit else (rows[0].get("date") or ctx.D), rows=len(ticks),
                       notes=pit_note(ctx, "minutes completed by the cutoff"),
                       data={"columns": cols, "ticks": ticks, "day_totals": totals})


def layer_flow_alerts(ctx: Ctx) -> LayerResult:
    """UW rule-based flow alerts (repeated hits, floor, sweeps) on D, up to the cutoff in point-in-time mode."""
    key = lambda r: r.get("id") or (r.get("created_at"), r.get("option_chain"), r.get("total_size"))
    rows, pages, truncated = paginate_day(ctx, "flow_alerts", "/api/option-trades/flow-alerts",
                                          {"ticker_symbol": ctx.T}, key, ts_key="created_at", page_size=200,
                                          start=ny_day_bounds_utc(ctx.D)[1])  # no date param: start at the end of D
    alerts = []
    for r in rows:
        occ = parse_occ(r.get("option_chain")) or {}
        alerts.append({
            "t": r.get("created_at"), "sym": r.get("option_chain"), "type": (r.get("type") or occ.get("type") or "").lower(),
            "strike": occ.get("strike"), "expiry": r.get("expiry") or occ.get("expiry"), "rule": r.get("alert_rule"),
            "total_premium": num(r.get("total_premium")), "ask_premium": num(r.get("total_ask_side_prem")),
            "bid_premium": num(r.get("total_bid_side_prem")), "size": inum(r.get("total_size")),
            "trades": inum(r.get("trade_count")), "volume": inum(r.get("volume")), "open_interest": inum(r.get("open_interest")),
            "volume_oi_ratio": num(r.get("volume_oi_ratio")), "sweep": r.get("has_sweep"), "floor": r.get("has_floor"),
            "multileg": r.get("has_multileg"), "all_opening": r.get("all_opening_trades"), "iv": num(r.get("iv")),
            "underlying_price_unreliable": num(r.get("underlying_price")),
        })
    alerts.sort(key=lambda a: a["t"] or "", reverse=True)
    tot: Dict[str, float] = defaultdict(float)
    for a in alerts:
        tot[f"{a['type']}_ask_premium"] += a["ask_premium"] or 0.0
        tot[f"{a['type']}_bid_premium"] += a["bid_premium"] or 0.0
    return LayerResult(ok=True, as_of=(alerts[0]["t"] if alerts else (ctx.cutoff_iso or ctx.D)), rows=len(alerts),
                       extra=f"pages={pages}", notes=pit_note(ctx, "alerts created by the cutoff") +
                       ([f"pagination hit max_pages={ctx.cfg.max_pages}"] if truncated else []) +
                       ([] if alerts else ["no flow alerts on D" + (" before the cutoff" if ctx.pit else "")]),
                       data={"totals": dict(tot), "sweeps": sum(1 for a in alerts if a["sweep"]),
                             "all_opening": sum(1 for a in alerts if a["all_opening"]), "alerts": alerts,
                             "note": "strike parsed from the OCC symbol"})


def layer_spot_gex(ctx: Ctx) -> LayerResult:
    """Per-minute spot gamma/charm/vanna exposure on D (the intraday counterpart of greek-exposure)."""
    rows = [r for r in rows_of(ctx.get("spot_exposures", f"/api/stock/{ctx.T}/spot-exposures", {"date": ctx.D}, cache_date=ctx.D))
            if ny_date(r.get("time")) == ctx.D and ctx.known(r.get("time"))]
    if not rows:
        return FAIL("empty payload" + (" before the cutoff" if ctx.pit else ""))
    rows.sort(key=lambda r: r.get("time") or "")
    cols = ["time", "price", "gamma_per_one_percent_move_oi", "gamma_per_one_percent_move_vol", "gamma_per_one_percent_move_dir",
            "charm_per_one_percent_move_oi", "vanna_per_one_percent_move_oi"]
    series = [[r.get("time")] + [num(r.get(c)) for c in cols[1:]] for r in rows]
    last = dict(zip(cols, series[-1]))
    return LayerResult(ok=True, as_of=last["time"], rows=len(series),
                       extra=f"gamma_oi={last['gamma_per_one_percent_move_oi']}",
                       notes=pit_note(ctx, "latest exposure snapshot at or before the cutoff"),
                       data={"latest": last, "columns": cols, "series": series})


# --------------------------------------------------------------------------- supplemental: cross-checks
def layer_greek_exposure_strike(ctx: Ctx) -> LayerResult:
    rows = rows_of(ctx.get("greek_exposure_strike", f"/api/stock/{ctx.T}/greek-exposure/strike", {"date": ctx.D}))
    if not rows:
        return FAIL("empty payload")
    strikes = []
    for r in rows:
        k, c, p = num(r.get("strike")), num(r.get("call_gex")), num(r.get("put_gex"))
        cd, pd = num(r.get("call_delta")), num(r.get("put_delta"))
        if k is not None:
            strikes.append([k, c, p, (c or 0.0) + (p or 0.0), cd, pd, (cd or 0.0) + (pd or 0.0)])
    strikes.sort(key=lambda x: x[0])
    return LayerResult(ok=True, as_of=rows[0].get("date") or ctx.D, rows=len(strikes),
                       data={"columns": ["strike", "call_gex", "put_gex", "net_gex", "call_dex", "put_dex", "net_dex"],
                             "strikes": strikes,
                             "note": "open-interest basis; cross-check for gex-levels (vol basis by default); "
                                     "dex = UW call_delta / put_delta per strike"})


def oi_basis_walls(strikes: List[List[float]], spot: Optional[float],
                   gex_oi: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """UW's wall definition applied to greek-exposure/strike (open-of-day OI greeks) as a cross-check.
    Divergence from gex-levels?source=oi is recorded, not resolved: gex-levels stays the source of walls."""
    if spot is None or not strikes:
        return None
    above = [s for s in strikes if s[0] > spot and s[3] > 0]
    below = [s for s in strikes if s[0] < spot and s[3] > 0]
    out: Dict[str, Any] = {
        "spot": spot,
        "call_wall": max(above, key=lambda s: s[3])[0] if above else None,
        "put_wall": max(below, key=lambda s: s[3])[0] if below else None,
        "gamma_magnet": max(strikes, key=lambda s: abs(s[3]))[0],
        "source": "greek-exposure/strike (OI basis, greeks as of the open)",
    }
    if gex_oi:
        out["vs_gex_levels_oi"] = {k: {"gex_levels": gex_oi.get(k), "strike_table": out[k], "agree": gex_oi.get(k) == out[k]}
                                   for k in ("call_wall", "put_wall", "gamma_magnet")}
    return out


def layer_offlit_levels(ctx: Ctx, bin_size: float = 0.25) -> LayerResult:
    end = ctx.K  # full-day aggregate, like darkpool-levels
    rows = rows_of(ctx.get(f"offlit_price_levels_{end}", f"/api/stock/{ctx.T}/stock-volume-price-levels", {"date": end},
                           cache_date=end if ctx.pit else None))
    if not rows:
        return FAIL("empty payload")
    bins: Dict[float, List[float]] = {}
    for r in rows:
        p = num(r.get("price"))
        if p is None:
            continue
        b = round((p // bin_size) * bin_size, 4)
        a = bins.setdefault(b, [0.0, 0.0])
        a[0] += num(r.get("off_vol")) or 0.0
        a[1] += num(r.get("lit_vol")) or 0.0
    off, lit = sum(v[0] for v in bins.values()), sum(v[1] for v in bins.values())
    table = [[k, v[0], v[1], (v[0] / (v[0] + v[1])) if (v[0] + v[1]) else None] for k, v in sorted(bins.items(), reverse=True)]
    return LayerResult(ok=True, as_of=end, rows=len(rows), extra=f"bins={len(table)}",
                       notes=pit_note(ctx, f"full-day aggregate: last completed session {end}"), data={
        "columns": ["price_bin", "off_vol", "lit_vol", "off_pct"], "bin_size": bin_size, "bins": table,
        "off_total": off, "lit_total": lit, "off_pct": off / (off + lit) if (off + lit) else None,
        "note": "FINRA off-exchange vs Nasdaq lit only (UW); second view on darkpool-levels"})


def layer_contract_history(ctx: Ctx, oi_change: Optional[LayerResult], mq: Optional[LayerResult]) -> LayerResult:
    if not (oi_change and oi_change.ok):
        return FAIL("needs oi-change")
    data = oi_change.data or {}
    live = [c for c in data.get("contracts") or [] if c.get("expiry") and c["expiry"] > ctx.D]  # skip contracts expiring on/before D
    ranked = sorted((c for c in live if c["oi_diff"] is not None), key=lambda c: c["oi_diff"])
    picks: List[str] = []

    def add(sym: Optional[str]) -> None:
        if sym and sym not in picks and len(picks) < ctx.cfg.contract_history:
            picks.append(sym)

    for c in ranked[::-1][:3]:
        add(c["sym"])
    for c in ranked[:2]:
        add(c["sym"])
    lv = (mq.data or {}).get("levels") if (mq and mq.ok) else None   # MenthorQ's walls (ZZ 2026-12-03), not UW's
    walls = {"call_wall": lv.get("call_resistance"), "put_wall": lv.get("put_support")} if lv else None
    if walls:
        for kind, typ in (("call_wall", "call"), ("put_wall", "put")):
            k = walls.get(kind)
            cands = [c for c in live if c["type"] == typ and k is not None and c["strike"] == k]
            if cands:
                add(max(cands, key=lambda c: c["curr_oi"] or 0)["sym"])
    if not picks:
        return FAIL("no contracts selected")
    out: Dict[str, Any] = {}
    end = ctx.K  # D's daily row carries end-of-day volume
    for sym in picks:
        rows = rows_of(ctx.get(f"contract_history_{sym}", f"/api/option-contract/{sym}/historic", {"limit": 30}), "chains")
        rows = sorted((r for r in rows if r.get("date") and r["date"] <= end), key=lambda r: r["date"])
        out[sym] = [{"date": r["date"], **{k: num(r.get(k)) for k in (
            "open_interest", "volume", "ask_volume", "bid_volume", "mid_volume", "sweep_volume", "multi_leg_volume",
            "stock_multi_leg_volume", "implied_volatility", "total_premium", "last_price")}} for r in rows]
    got = sum(1 for v in out.values() if v)
    if not got:
        return FAIL("empty payloads (`chains`)")
    return LayerResult(ok=True, as_of=end, rows=sum(len(v) for v in out.values()), extra=f"contracts={got}/{len(picks)}",
                       notes=pit_note(ctx, f"daily rows through {end}; D's opening OI is in oi-change"),
                       data={"selection": "unexpired only: top 3 OI increases, top 2 decreases, largest-OI contract at MenthorQ's "
                                          "Call Resistance / Put Support",
                             "contracts": out})


# --------------------------------------------------------------------------- market level
def screener_subset(row: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for k in SCREENER_FIELDS:
        if k in row:
            v = row[k]
            out[k] = v if k in ("ticker", "date", "sector", "industry_type", "next_earnings_date", "er_time") else num(v)
    return out


# --------------------------------------------------------------------------- MenthorQ (not UW)
def layer_menthorq(ctx: Ctx) -> LayerResult:
    """MenthorQ's GEX / DEX of D through the MenthorQ tab in DICloak (uwsf/menthorq.py). ZZ 2026-12-03: "以后gex dex
    vex用menthorq取的，不要用uw api的": every dealer number in the brief comes from here; UW's gex layers are not read."""
    from . import menthorq as MQ
    if ctx.pit:
        return FAIL("point-in-time mode: MenthorQ keeps only its newest snapshot")
    try:
        snap, raw = MQ.snapshot(ctx.T, ctx.D, ctx.today_ny)
    except MQ.MQUnavailable as e:
        return FAIL(f"MenthorQ: {e}")
    os.makedirs(ctx.raw_dir, exist_ok=True)
    with open(os.path.join(ctx.raw_dir, f"menthorq_{snap['frequency']}.json"), "w") as fh:
        json.dump({"fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "body": raw}, fh)
    lv = snap["levels"]
    return LayerResult(ok=True, as_of=snap["snapshot_et"] + " ET", rows=len(snap["strikes"]["rows"]), data=snap,
                       extra=f"{snap['frequency']} net_gex={snap['totals']['net_gex']:,.0f} hvl={lv.get('hvl')}")
