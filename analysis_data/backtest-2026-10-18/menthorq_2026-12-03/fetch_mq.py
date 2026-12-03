#!/usr/bin/env python3
"""MenthorQ history for the 23-name backtest universe (ZZ 2026-12-03 "你回测看看"): per ticker one request batch through the
MenthorQ tab in DICloak (workspace-claw-general/menthorq_gex/mq_api.py):
  /metrics/{T}/gex-dex/eod?limit=300      total net GEX / DEX per close (back to 2025-09)
  /gamma-levels/{T}/eod/history?days=30   HVL / Call Resistance / Put Support per close (MenthorQ allows at most 30 days)
Saved as mq_hist/<T>.json (responses as received)."""
import json, os, sys, time
sys.path.insert(0, '/Users/yuwang/.openclaw/workspace-claw-general/menthorq_gex')
import mq_api
HERE = os.path.dirname(os.path.abspath(__file__))
WL = json.load(open('/private/tmp/bt_all/features.json'))['rows'].keys()
mq = mq_api.MenthorQ(verbose=False)
for T in WL:
    out = os.path.join(HERE, 'mq_hist', f'{T}.json')
    if os.path.exists(out):
        continue
    t0 = time.time()
    try:
        r = mq.get_many({'metrics': f'/metrics/{T}/gex-dex/eod?limit=300',
                         'levels': f'/gamma-levels/{T}/eod/history?days=30'}, timeout=120)
    except Exception as e:
        print(T, 'ERR', str(e)[:200], flush=True); continue
    json.dump({'fetched_at': time.strftime('%Y-%m-%dT%H:%M:%S'), **r}, open(out, 'w'))
    m = r['metrics'].get('data') or []
    lv = r['levels'] if isinstance(r['levels'], list) else (r['levels'].get('data') or [])
    print(T, f'{time.time()-t0:.1f}s', 'net_gex days', len(m), (m[-1]['date'], m[0]['date']) if m else None, 'hvl days', len(lv), flush=True)
