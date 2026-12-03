"""Trade-condition classes for option prints.

Olivia 2026-12-02 (#multigex-dealer-combine-read): "你读option flow的时候，有区分conditions吗"; "OI Confirmation ≠
Direction Confirmation"; "尤其是 Cross 大单，在计算 GEX、VEX 和潜在 Dealer Hedging 时，应该先归入方向未确认的资金流，
而不是直接算作看多资金". ZZ 2026-12-02: "应该按照olivia的意思改".

UW's `upstream_condition_detail` is the OPRA trade code of the print. Her table, and the group each class falls in:

    class        codes                               her reading          group
    regular      auto                                结合 Bid/Ask          single  (direction read from ask / bid)
    sweep        isoi                                主动性通常较强         single
    sl_auction   slan slai                           观察成交位置           single
    sl_cross     slcn slci                           需要进一步确认         unconf  (direction unconfirmed)
    ml_cross     mlct                                需要还原完整策略       unconf
    stock        tlet tlat tlct tlft tesl tasl tfsl  可能是对冲             unconf
    floor        slft mlft mfsl cbmo                 需结合其他数据         unconf
    late         late oseq open opnl                 实时参考价值较低       unconf
    multi        mlet mlat mesl masl                 (not in her table)    multi   (needs the whole strategy)
    other        anything else / no code                                   unconf

`multi` is our own extension of her multi-leg-cross line: an electronic or auction multi-leg print is one leg of a
strategy, so its side is not a direction either. No dependencies: layers.py and brief.py both import this file.
"""

COND_CLASS = {
    "auto": "regular",
    "isoi": "sweep",
    "slan": "sl_auction", "slai": "sl_auction",
    "slcn": "sl_cross", "slci": "sl_cross",
    "mlct": "ml_cross",
    "tlet": "stock", "tlat": "stock", "tlct": "stock", "tlft": "stock", "tesl": "stock", "tasl": "stock", "tfsl": "stock",
    "slft": "floor", "mlft": "floor", "mfsl": "floor", "cbmo": "floor",
    "late": "late", "oseq": "late", "open": "late", "opnl": "late",
    "mlet": "multi", "mlat": "multi", "mesl": "multi", "masl": "multi",
}
DIRECTIONAL = ("regular", "sweep", "sl_auction")
UNCONFIRMED = ("sl_cross", "ml_cross", "stock", "floor", "late", "other")
# the four names the report line uses for the unconfirmed classes
REPORT_BUCKET = {"sl_cross": "cross", "ml_cross": "cross", "stock": "stock", "floor": "floor", "late": "late", "other": "other"}


def cond_class(code, flags=()):
    """Class of one print. A print without a known code falls back on UW's report flags, else "other"."""
    c = COND_CLASS.get(str(code or "").lower())
    if c:
        return c
    flags = set(flags or ())
    if "cross_trade" in flags:
        return "sl_cross"
    if "futures_floor" in flags:
        return "floor"
    if "intermarket_sweep" in flags:
        return "sweep"
    return "other"


def flow_group(cond):
    """single = direction can be read from ask / bid; multi = one leg of a strategy; unconf = direction unconfirmed."""
    return "single" if cond in DIRECTIONAL else "multi" if cond == "multi" else "unconf"


def is_directional(cond):
    return cond in DIRECTIONAL
