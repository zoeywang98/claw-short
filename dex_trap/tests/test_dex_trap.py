"""dex_trap_monitor.py (copied from claw-general key_k/tests 2026-12-03): regular-session daily bars (2026-12-02 bug) and the ⛔ wording (ZZ 2026-12-02)."""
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


if __name__ == '__main__':
    unittest.main()
