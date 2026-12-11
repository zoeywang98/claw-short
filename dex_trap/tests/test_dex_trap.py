"""dex_trap_monitor.py (copied from claw-general key_k/tests 2026-12-03): regular-session daily bars (2026-12-02 bug), the ⛔ wording (ZZ 2026-12-02)
and the daily morning post (ZZ 2026-12-10「trap以后盘前也说」)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import dex_trap_monitor as M  # noqa: E402

# UW ohlc/1d for TSM 2026-11-27 as returned on 2026-12-02 (three rows a day, pre-market / regular / after-hours)
TSM_1127 = [
    {'date': '2026-11-27', 'market_time': 'pr', 'open': '355.01', 'high': '357.9', 'low': '349.99', 'close': '353.98',
     'total_volume': 855890, 'volume': 855890},
    {'date': '2026-11-27', 'market_time': 'r', 'open': '352.64', 'high': '354.36', 'low': '344.5953', 'close': '353.34',
     'total_volume': 8613619, 'volume': 9487376},
    {'date': '2026-11-27', 'market_time': 'po', 'open': '353.66', 'high': '353.89', 'low': '351.5', 'close': '352.8262',
     'total_volume': 9486845, 'volume': 873226},
]


class DailyBars(unittest.TestCase):
    def test_keeps_the_regular_session_row(self):
        self.assertEqual(M.daily_bars(TSM_1127), {'2026-11-27': [352.64, 354.36, 344.5953, 353.34, 8613619.0]})

    def test_row_order_does_not_matter(self):
        self.assertEqual(M.daily_bars(TSM_1127[::-1]), M.daily_bars(TSM_1127))

    def test_rows_without_a_session_tag_are_kept(self):
        rows = [{'date': '2026-11-27', 'open': '1', 'high': '2', 'low': '0.5', 'close': '1.5', 'volume': 10}]
        self.assertEqual(M.daily_bars(rows), {'2026-11-27': [1.0, 2.0, 0.5, 1.5, 10.0]})

    def test_empty(self):
        self.assertEqual(M.daily_bars(None), {})


class VetoWording(unittest.TestCase):
    def test_option_dominated_veto_keeps_watching_and_takes_profit(self):
        s = M.veto_line(dict(t='TSM', conf_d='2026-11-25', mode='zz', ratio=0.039), True, 73983499.0)
        self.assertIn('⛔', s)
        self.assertIn('继续观察', s)
        self.assertIn('赚了就走', s)
        self.assertNotIn('不建议做', s)

    def test_other_veto_stays_not_recommended(self):
        s = M.veto_line(dict(t='APH', conf_d='2026-11-24', mode='tpsl', ratio=0.0055), True, 2.5e6)
        self.assertIn('⛔', s)
        self.assertIn('不建议做', s)

    def test_no_veto(self):
        self.assertIn('开盘照空', M.veto_line(dict(t='X', conf_d='2026-11-24', mode='zz'), False, 1e5))

    def test_signal_hint(self):
        self.assertIn('赚了就走', M.veto_hint(0.05))
        self.assertIn('有就否决', M.veto_hint(0.01))
        self.assertIn('有就否决', M.veto_hint(None))


# ---------------------------------------------------------------- morning post (ZZ 2026-12-10「trap以后盘前也说」)
import contextlib
import datetime as _dt
import io
import json
import shutil
import tempfile
import types
from unittest import mock


def _days(n, start='2026-11-02'):
    d, out = _dt.date.fromisoformat(start), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += _dt.timedelta(days=1)
    return out


def _cache(t, closes, opens=None, dp_price=100.0):
    """synthetic cache: one dark-pool print a day at dp_price, so the 21-session centroid is dp_price"""
    ds = _days(len(closes)); opens = opens or closes
    px = {d: [o, max(o, c) + 0.5, min(o, c) - 0.5, c, 1e6] for d, o, c in zip(ds, opens, closes)}
    return ds, dict(t=t, px=px, dp={d: [[dp_price, 1000.0, 0.0]] for d in ds}, gd={}, ov={}, er=[])


def _after(ds, i):
    """D = the session after ds[i] (the morning we post for)"""
    return ds[i + 1] if i + 1 < len(ds) else (_dt.date.fromisoformat(ds[i]) + _dt.timedelta(days=1)).isoformat()


class HeldLine(unittest.TestCase):
    def setUp(self):
        # 30 sessions; signal confirmed on ds[20] (close 98), short at ds[21]'s open 97.5
        closes = [99.0] * 20 + [98.0, 97.8, 97.9, 98.2, 98.4, 98.6, 98.8, 99.0, 99.1, 99.2]
        opens = closes[:21] + [97.5] + closes[22:]
        self.ds, self.c = _cache('X', closes, opens)
        self.p = dict(t='X', conf_d=self.ds[20], core_lo=99.5, mode='tpsl', tp=99.0, veto=False)

    def test_no_take_profit_level_means_take_the_first_profit(self):
        s = M.held_line(self.p, self.c, _after(self.ds, 22), pm=97.0)       # today = day 3
        self.assertIn('空单第 3 天', s)
        self.assertIn('开 97.50 空', s)
        self.assertIn('今天收盘低于 97.50 就平（没有止盈价', s)
        self.assertIn('21 天暗池重心', s)
        self.assertIn('最多 10 天', s)
        self.assertIn('盘前 97.00', s)
        self.assertIn('浮亏', s)

    def test_close_above_the_21_session_centroid_means_out_at_the_open(self):
        c = json.loads(json.dumps(self.c)); c['px'][self.ds[22]][3] = 100.5     # above the centroid (100)
        s = M.held_line(self.p, c, _after(self.ds, 22))
        self.assertIn('今天开盘平（止损）', s)
        self.assertNotIn('就平（没有止盈价', s)

    def test_take_profit_level_below_the_entry(self):
        s = M.held_line(dict(self.p, tp=95.0), self.c, _after(self.ds, 22))
        self.assertIn('止盈 95.00 挂单', s)
        self.assertNotIn('赚了就走', s)

    def test_take_first_profit_only_in_the_first_five_sessions(self):
        s = M.held_line(self.p, self.c, _after(self.ds, 26))                 # today = day 7
        self.assertIn('空单第 7 天', s)
        self.assertNotIn('赚了就走', s)

    def test_tenth_session(self):
        s = M.held_line(self.p, self.c, _after(self.ds, 29))                 # today = day 10
        self.assertIn('今天第 10 天，收盘平', s)

    def test_option_dominated(self):
        p = dict(self.p, mode='zz', veto=True)
        s = M.held_line(p, self.c, _after(self.ds, 21))                      # today = day 2
        self.assertTrue(s.startswith('- ⛔X 空单第 2 天'))
        self.assertIn('今天收盘低于 97.50 就平（赚了就走）', s)
        self.assertNotIn('暗池重心', s)
        self.assertIn('今天第 5 天，收盘平', M.held_line(p, self.c, _after(self.ds, 24)))


class WatchAndNewLines(unittest.TestCase):
    def setUp(self):
        self.ds, self.c = _cache('Y', [50.0] * 20 + [52.0, 51.5, 51.2, 50.4])
        self.e = dict(t='Y', d=self.ds[20], core_lo=51.0)

    def test_warning_waiting(self):
        self.assertIn('3 天里的第 1 天', M.watch_line(self.e, self.c, _after(self.ds, 20)))
        s = M.watch_line(self.e, self.c, _after(self.ds, 22), pm=51.3)
        self.assertIn('今天收盘跌破 51.00 就确认', s)
        self.assertIn('3 天里的第 3 天', s)
        self.assertIn('盘前 51.30', s)

    def test_warning_confirmed_or_expired(self):
        self.assertIsNone(M.watch_line(self.e, self.c, _after(self.ds, 23)))   # 50.4 < 51.0: confirmed
        self.assertIsNone(M.watch_line(dict(self.e, core_lo=40.0), self.c, _after(self.ds, 23)))   # 3 sessions gone
        self.assertIsNone(M.watch_line(self.e, self.c, self.ds[20]))           # event not before D

    def test_new_short(self):
        p = dict(t='Y', conf_d=self.ds[23], core_lo=51.0, mode='tpsl', ratio=0.01)
        s = M.new_line(p, self.c, False, 2e5, pm=51.4)
        self.assertIn('开盘照空', s)
        self.assertIn('收 50.40', s)
        self.assertIn('盘前 51.40（在暗池 core 51.00 上方）', s)
        self.assertIn('⏳', M.new_line(p, self.c, None, None))


class MorningPost(unittest.TestCase):
    """morning_api(): once per trading morning from 06:45, always says something, waits for the OI of a fresh 🔻 until 09:10"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.tmp, 'cache')); os.makedirs(os.path.join(self.tmp, 'state'))
        closes = [99.0] * 20 + [98.0, 97.8, 97.9]
        self.ds, c = _cache('X', closes, closes[:21] + [97.5] + closes[22:])
        with open(os.path.join(self.tmp, 'cache', 'X.json'), 'w') as fh:
            json.dump(c, fh)
        self.D = _after(self.ds, 22)
        self.S = dict(done=self.ds[-5:], watch=[], closed=[],
                      open=[dict(t='X', d=self.ds[19], conf_d=self.ds[20], core_lo=99.5, stop=99.5, ratio=0.01, tp=99.0,
                                 mode='tpsl', veto=False, veto_checked=self.ds[21], entry=97.5, entry_d=self.ds[21])])
        self.pre = True
        self.patches = [mock.patch.object(M, 'CACHE', os.path.join(self.tmp, 'cache')),
                        mock.patch.object(M, 'STATE', os.path.join(self.tmp, 'state')),
                        mock.patch.object(M, 'get', self.fake_get)]
        for p in self.patches: p.start()
        self.save()

    def tearDown(self):
        for p in self.patches: p.stop()
        shutil.rmtree(self.tmp)

    def save(self):
        with open(os.path.join(self.tmp, 'state', 'state.json'), 'w') as fh:
            json.dump(self.S, fh)

    def state(self):
        with open(os.path.join(self.tmp, 'state', 'state.json')) as fh:
            return json.load(fh)

    def fake_get(self, path):
        if '/ohlc/5m' in path:
            return {'data': [{'start_time': f'{self.D}T11:40:00Z', 'market_time': 'pr', 'close': '97.2'}] if self.pre else []}
        if path.startswith('/api/stock/SPY/ohlc/1d'):
            return {'data': [{'date': d, 'market_time': 'r', 'open': 1, 'high': 1, 'low': 1, 'close': 1, 'volume': 1} for d in self.ds]}
        return None

    def run_at(self, hhmm):
        h, m = map(int, hhmm.split(':'))
        fixed = _dt.datetime.fromisoformat(f'{self.D}T{h:02d}:{m:02d}:00').replace(tzinfo=M.NY)
        fake_dt = types.SimpleNamespace(date=_dt.date, timedelta=_dt.timedelta,
                                        datetime=types.SimpleNamespace(now=lambda tz=None: fixed))
        out = io.StringIO()
        with mock.patch.object(M, 'dt', fake_dt), mock.patch.object(M, 'today_et', lambda: _dt.date.fromisoformat(self.D)), \
                mock.patch.dict(os.environ, {}, clear=False), contextlib.redirect_stdout(out):
            os.environ.pop('DEX_TRAP_DATE', None)
            M.morning_api()
        return out.getvalue().strip()

    def test_posts_once_from_0645_even_with_nothing_to_check(self):
        self.assertEqual(self.run_at('06:30'), 'NO_REPLY')
        s = self.run_at('06:45')
        self.assertTrue(s.startswith('☀️ **trap 开盘前**'))
        self.assertIn('X 空单第 3 天', s)
        self.assertIn('盘前 97.20', s)
        self.assertEqual(self.state()['morning_posted'], self.D)
        self.assertEqual(self.run_at('07:00'), 'NO_REPLY')

    def test_nothing_on_is_one_line(self):
        self.S['open'] = []; self.save()
        s = self.run_at('06:45')
        self.assertIn('没有要开的空单、没平的空单，也没有在等确认的预警', s)
        self.assertEqual(len(s.splitlines()), 1)

    def test_market_holiday_says_nothing(self):
        self.pre = False
        self.assertEqual(self.run_at('06:45'), 'NO_REPLY')
        self.assertEqual(self.run_at('09:15'), 'NO_REPLY')
        self.assertNotIn('morning_posted', self.state())

    def test_waits_for_the_oi_of_a_fresh_signal_until_0910(self):
        self.S['open'][0].update(conf_d=self.ds[22], veto=None, veto_checked=None)
        for k in ('entry', 'entry_d'): self.S['open'][0].pop(k)
        self.save()
        with mock.patch.object(M, 'call_follow', lambda t, d: (None, None)):
            self.assertEqual(self.run_at('06:45'), 'NO_REPLY')
            s = self.run_at('09:15')
        self.assertIn('⏳', s)
        self.assertIsNone(self.state()['open'][0]['veto'])        # still to be checked next morning
        self.S = self.state(); self.S.pop('morning_posted'); self.save()
        with mock.patch.object(M, 'call_follow', lambda t, d: (True, 5e6)):
            s = self.run_at('06:45')
        self.assertIn('⛔', s)
        self.assertIn('盘前 97.20（在暗池 core 99.50 下方）', s)
        self.assertTrue(self.state()['open'][0]['veto'])


if __name__ == '__main__':
    unittest.main()
