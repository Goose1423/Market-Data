#!/usr/bin/env python3
"""Regime watch for ORBIS (adviser, 4 Dec 2026).

Every weekday: downloads market prices (Yahoo Finance) and US and euro-area economic data (FRED, Eurostat),
works out the early-warning signals for each change of phase in the economic cycle, and writes regime.json.
The phase we are in now is set by hand in regime-config.json. Markets move before the economy, so:

  watch  = about a third of the signals pointing to a new phase have fired
  first  = half or more have fired and held for 10 trading days  -> make the first half of the switch
  full   = two thirds or more for 20 trading days, or the economic data confirms -> complete the switch

Sharp one-week moves (shares, volatility, credit spreads, yields, oil) raise an alert straight away.
BlackRock's view is shown alongside as context; it is never counted in the signals.
Market and public economic data only: nothing client-related. Standard library and curl only.

    python3 regime_fetch.py [regime.json]
"""
import csv, io, json, os, subprocess, sys, time, urllib.parse, datetime as dt, statistics as st

STAGES = ['early', 'mid', 'late', 'slow', 'rec', 'stab']
NAME = {'early': 'Recovery', 'mid': 'Expansion', 'late': 'Late expansion', 'slow': 'Slowdown',
        'rec': 'Contraction', 'stab': 'Stabilisation'}
HIST = 'regime-history.json'

def curl(url, tries=3, wait=60):
    for i in range(tries):
        r = subprocess.run(['curl', '-sSL', '--http1.1', '-A', 'Mozilla/5.0', '--max-time', str(wait), url], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout
        time.sleep(3 + 4 * i)
    raise RuntimeError(f'{url[:90]}: {r.stderr[:150]}')

def yahoo(sym, rng='5y'):
    u = 'https://query1.finance.yahoo.com/v8/finance/chart/' + urllib.parse.quote(sym) + f'?range={rng}&interval=1d'
    d = json.loads(curl(u))['chart']['result'][0]
    out = {}
    for t, c in zip(d['timestamp'], d['indicators']['quote'][0]['close']):
        if c is not None:
            out[dt.datetime.fromtimestamp(t + d['meta'].get('gmtoffset', 0), dt.timezone.utc).strftime('%Y-%m-%d')] = float(c)
    if len(out) < 300:
        raise RuntimeError(f'{sym}: only {len(out)} days')
    return sorted(out.items())

def fred(sid):
    """FRED (St. Louis Fed). With the free API key in the FRED_KEY secret the official API is used;
    without it, one quick try of the public CSV (FRED often refuses those from GitHub's servers)."""
    key = os.environ.get('FRED_KEY')
    if key:
        d = json.loads(curl(f'https://api.stlouisfed.org/fred/series/observations?series_id={sid}&api_key={key}&file_type=json&observation_start=2018-01-01'))
        out = [(o['date'], float(o['value'])) for o in d['observations'] if o['value'] not in ('.', '')]
    else:
        txt = curl('https://fred.stlouisfed.org/graph/fredgraph.csv?id=' + sid, tries=1, wait=25)
        out = [(r[0], float(r[1])) for r in list(csv.reader(io.StringIO(txt)))[1:] if len(r) > 1 and r[1] not in ('.', '')]
    if len(out) < 12:
        raise RuntimeError(f'{sid}: only {len(out)} values')
    return out

def bls(sid):
    """US Bureau of Labor Statistics public API (no key): monthly series, last three years."""
    d = json.loads(curl('https://api.bls.gov/publicAPI/v1/timeseries/data/' + sid))
    rows = d['Results']['series'][0]['data']
    out = sorted((f"{r['year']}-{r['period'][1:]}-01", float(r['value'])) for r in rows if r['period'].startswith('M') and r['period'] != 'M13' and r['value'].replace('.', '', 1).isdigit())
    if len(out) < 12:
        raise RuntimeError(f'{sid}: only {len(out)} values')
    return out

def sahm_from(u):
    """Sahm rule from the unemployment rate: 3-month average minus the lowest 3-month average of the previous 12 months."""
    a = [(u[i][0], st.mean(v for _, v in u[i - 2:i + 1])) for i in range(2, len(u))]
    return [(a[i][0], a[i][1] - min(v for _, v in a[i - 12:i])) for i in range(12, len(a))]

def eurostat(dataset, **flt):
    q = '&'.join(f'{k}={v}' for k, v in flt.items())
    d = json.loads(curl(f'https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/{dataset}?format=JSON&lang=EN&{q}'))
    t = d['dimension']['time']['category']['index']           # period -> position
    vals = d['value']                                          # position (as text) -> value
    out = sorted((p, float(vals[str(i)])) for p, i in t.items() if str(i) in vals)
    if len(out) < 12:
        raise RuntimeError(f'{dataset}: only {len(out)} values')
    return out

# ---------- helpers on [(date, value)] series ----------
def last(s): return s[-1][1]
def ago(s, n): return s[-1 - n][1] if len(s) > n else s[0][1]
def ma(s, n): return st.mean(v for _, v in s[-n:])
def chg(s, n): return last(s) - ago(s, n)
def pct(s, n): return (last(s) / ago(s, n) - 1) * 100
def hi(s, n): return max(v for _, v in s[-n:])
def lo(s, n): return min(v for _, v in s[-n:])

def build():
    data, errors = {}, []
    def get(key, fn, *a, **k):
        try:
            data[key] = fn(*a, **k)
        except Exception as e:
            errors.append(f'{key}: {e}')
    for k, sym in [('spx', '^GSPC'), ('rsp', 'RSP'), ('vix', '^VIX'), ('xly', 'XLY'), ('xlp', 'XLP'), ('gsg', 'GSG'),
                   ('copper', 'HG=F'), ('gold', 'GC=F'), ('brent', 'BZ=F'), ('tnx', '^TNX'), ('irx', '^IRX'), ('eurusd', 'EURUSD=X'),
                   ('hyg', 'HYG'), ('ief', 'IEF'), ('tip', 'TIP')]:
        get(k, yahoo, sym)
    for k, sid in [('hy', 'BAMLH0A0HYM2'), ('curve', 'T10Y3M'), ('bei', 'T5YIE'), ('claims', 'ICSA'), ('sahm', 'SAHMREALTIME'),
                   ('unrate', 'UNRATE'), ('core', 'CPILFESL'), ('cfnai', 'CFNAI'), ('ff', 'DFF')]:
        if os.environ.get('FRED_KEY') or k in ('claims', 'cfnai'):
            get(k, fred, sid)
    # without FRED: the same measures from market prices and the BLS
    def ratio(a, b):
        m = dict(D2[b]); return [(d, v / m[d]) for d, v in D2[a] if d in m]
    D2 = data
    if 'curve' not in data and 'tnx' in data and 'irx' in data:
        m = dict(data['irx']); data['curve'] = [(d, v - m[d]) for d, v in data['tnx'] if d in m]
    if 'hy' not in data and 'hyg' in data and 'ief' in data:
        data['credit'] = ratio('hyg', 'ief')
    if 'bei' not in data and 'tip' in data and 'ief' in data:
        data['infl_mkt'] = ratio('tip', 'ief')
    if 'unrate' not in data: get('unrate', bls, 'LNS14000000')
    if 'core' not in data: get('core', bls, 'CUSR0000SA0L1E')
    if 'sahm' not in data and 'unrate' in data:
        try: data['sahm'] = sahm_from(data['unrate'])
        except Exception as e: errors.append(f'sahm: {e}')
    get('esi', eurostat, 'ei_bssi_m_r2', geo='EA20', indic='BS-ESI-I', s_adj='SA')
    get('hicp', eurostat, 'prc_hicp_manr', geo='EA', coicop='TOT_X_NRG_FOOD')
    return data, errors

def signals(D):
    """Each signal: key, label, group (market / economy), reading text, and the phases it points towards."""
    S = []
    def add(key, label, group, reading, towards, ok=True, value=None):
        S.append({'key': key, 'label': label, 'group': group, 'reading': reading, 'towards': sorted(towards) if ok else [], 'value': value})
    if 'spx' in D:
        s = D['spx']; p, m200 = last(s), ma(s, 200); slope = ma(s, 200) - st.mean(v for _, v in s[-220:-20])
        dd = (p / hi(s, 252) - 1) * 100; up_from_low = (p / lo(s, 126) - 1) * 100; deep = (lo(s, 126) / hi(s, 252) - 1) * 100
        t = set()
        if p < m200 and slope < 0: t |= {'slow', 'rec'}
        if p > m200 and slope > 0: t |= {'early', 'mid'}
        add('trend', 'S&P 500 against its 200-day average', 'market',
            f'{"above" if p > m200 else "below"} a {"rising" if slope > 0 else "falling"} average', t, value=round((p / m200 - 1) * 100, 2))
        add('drawdown', 'S&P 500 fall from its 12-month high', 'market', f'{dd:.1f}%', {'rec'} if dd <= -10 else set(), value=round(dd, 2))
        add('ret3m', 'S&P 500, last 3 months', 'market', f'{pct(s, 63):+.1f}%', set(), value=round(pct(s, 63), 2))
        add('higher_low', 'Rebound from the low after a fall', 'market', f'{up_from_low:.0f}% above the 6-month low (deepest fall {deep:.0f}%)',
            {'stab'} if deep <= -15 and up_from_low >= 15 else set())
    if 'spx' in D and 'rsp' in D:
        b = pct(D['rsp'], 63) - pct(D['spx'], 63)
        add('breadth', 'Average share vs big companies, 3 months', 'market', f'{b:+.1f} pts',
            {'early', 'stab'} if b >= 2 else {'late'} if b <= -2 else set(), value=round(b, 2))
    if 'xly' in D and 'xlp' in D:
        r = pct(D['xlp'], 63) - pct(D['xly'], 63)
        add('defensive', 'Defensive vs cyclical shares, 3 months', 'market', f'{r:+.1f} pts (staples minus discretionary)',
            {'slow', 'rec'} if r >= 3 else {'early', 'mid'} if r <= -3 else set())
    if 'gsg' in D and 'spx' in D:
        r = pct(D['gsg'], 63) - pct(D['spx'], 63)
        add('commod', 'Commodities vs shares, 3 months', 'market', f'{r:+.1f} pts', {'late'} if r >= 5 else set())
    if 'copper' in D and 'gold' in D:
        cg = [(d, v / g) for (d, v), (_, g) in zip(D['copper'][-80:], D['gold'][-80:])]
        r = (cg[-1][1] / cg[-64][1] - 1) * 100
        add('copper_gold', 'Copper vs gold, 3 months', 'market', f'{r:+.1f}%', {'slow'} if r <= -10 else {'early'} if r >= 10 else set())
    if 'vix' in D:
        v20 = ma(D['vix'], 20); peak = hi(D['vix'], 63)
        add('vix', 'Volatility (VIX), 20-day average', 'market', f'{v20:.1f}',
            {'rec'} if v20 >= 25 else {'stab'} if peak >= 28 and v20 < 20 else set(), value=round(v20, 2))
    if 'hy' in D:
        s = D['hy']; l3, h3, c3 = lo(s, 63), hi(s, 63), chg(s, 63)
        t = set()
        if c3 >= 1.0: t.add('rec')
        elif last(s) - lo(s, 126) >= 0.5: t.add('slow')
        if h3 - last(s) >= 0.75 and h3 >= 4.5: t.add('stab')
        add('hy', 'High-yield credit spread', 'market', f'{last(s):.2f}% ({c3:+.2f} over 3 months)', t)
    if 'hy' not in D and 'credit' in D:
        c3 = pct(D['credit'], 63); c1w = pct(D['credit'], 5); fall = (last(D['credit']) / hi(D['credit'], 126) - 1) * 100
        t = set()
        if c3 <= -4: t.add('rec')
        elif fall <= -2: t.add('slow')
        if (last(D['credit']) / lo(D['credit'], 63) - 1) * 100 >= 3 and lo(D['credit'], 63) / hi(D['credit'], 252) <= 0.95: t.add('stab')
        add('hy', 'High-yield bonds vs Treasuries (credit stress)', 'market', f'{c3:+.1f}% over 3 months ({fall:+.1f}% from the 6-month high)', t)
    if 'curve' in D:
        s = D['curve']; c = last(s); was_neg = lo(s, 252) < 0
        t = set()
        if c < 0: t.add('slow')
        if was_neg and chg(s, 63) >= 0.5: t |= {'stab', 'early'}
        add('curve', 'Yield curve (10-year minus 3-month)', 'market', f'{c:+.2f} pts', t)
    if 'bei' in D:
        c = chg(D['bei'], 63)
        add('bei', 'US inflation expectations (5-year), 3-month change', 'market', f'{last(D["bei"]):.2f}% ({c:+.2f})', {'late'} if c >= 0.3 else set())
    if 'bei' not in D and 'infl_mkt' in D:
        c = pct(D['infl_mkt'], 63)
        add('bei', 'Inflation-linked vs ordinary Treasuries, 3 months', 'market', f'{c:+.1f}%', {'late'} if c >= 1.5 else set())
    # economy (weekly / monthly)
    if 'claims' in D:
        s = D['claims'][-60:]; a4 = st.mean(v for _, v in s[-4:]); low = min(st.mean(v for _, v in s[i - 4:i]) for i in range(4, len(s) + 1))
        high = max(st.mean(v for _, v in s[i - 4:i]) for i in range(len(s) - 26, len(s) + 1))
        up = (a4 / low - 1) * 100
        t = {'rec'} if up >= 30 else {'slow'} if up >= 15 else set()
        if high / low > 1.2 and a4 <= high * 0.9: t.add('stab')
        add('claims', 'US jobless claims vs their 12-month low', 'economy', f'{up:+.0f}% (4-week average {a4/1000:.0f}k)', t)
    if 'sahm' in D:
        v = last(D['sahm'])
        add('sahm', 'Sahm rule (unemployment vs its low)', 'economy', f'{v:.2f} pts', {'rec'} if v >= 0.5 else {'slow'} if v >= 0.3 else set())
    if 'cfnai' in D:
        s = D['cfnai']; a3 = st.mean(v for _, v in s[-3:]); p3 = st.mean(v for _, v in s[-6:-3])
        t = set()
        if a3 <= -0.7: t.add('rec')
        elif a3 < 0 and a3 < p3: t.add('slow')
        if p3 <= -0.7 and a3 > p3 + 0.3: t.add('stab')
        if a3 > 0 and a3 > p3: t |= {'early', 'mid'}
        add('cfnai', 'US activity index (Chicago Fed), 3-month average', 'economy', f'{a3:+.2f} (before {p3:+.2f})', t)
    if 'core' in D:
        s = D['core']; six = ((last(s) / ago(s, 6)) ** 2 - 1) * 100; yoy = (last(s) / ago(s, 12) - 1) * 100
        add('core', 'US core inflation (6 months, a year)', 'economy', f'{six:.1f}% (12 months {yoy:.1f}%)',
            {'late'} if six >= 3 and six > yoy else {'slow'} if six < yoy - 0.3 else set())
    if 'ff' in D:
        c = chg(D['ff'], 63)
        add('policy', 'US policy rate, 3-month change', 'economy', f'{last(D["ff"]):.2f}% ({c:+.2f})',
            {'late'} if c >= 0.25 else {'slow', 'stab'} if c <= -0.25 else set())
    if 'unrate' in D:
        s = D['unrate']; d = st.mean(v for _, v in s[-3:]) - st.mean(v for _, v in s[-12:])
        add('unrate', 'US unemployment, 3-month vs 12-month average', 'economy', f'{last(s):.1f}% ({d:+.2f})', {'mid'} if d <= -0.2 else set())
    if 'esi' in D:
        c = chg(D['esi'], 3)
        add('esi', 'Euro-area economic sentiment, 3-month change', 'economy', f'{last(D["esi"]):.1f} ({c:+.1f})',
            {'slow'} if c <= -3 else {'early', 'stab'} if c >= 3 else set())
    if 'hicp' in D:
        s = D['hicp']; c = chg(s, 3)
        add('hicp', 'Euro-area core inflation, 3-month change', 'economy', f'{last(s):.1f}% ({c:+.1f})',
            {'late'} if c >= 0.3 else {'slow'} if c <= -0.3 else set())
    return S

def sharp(D):
    A = []
    def w(s): return s[-6][1] if len(s) > 6 else s[0][1]
    if 'spx' in D and (r := (last(D['spx']) / w(D['spx']) - 1) * 100) <= -5: A.append(f'S&P 500 down {r:.1f}% in a week')
    if 'vix' in D and (last(D['vix']) >= 30 or last(D['vix']) - w(D['vix']) >= 10): A.append(f'VIX at {last(D["vix"]):.1f} (a week ago {w(D["vix"]):.1f})')
    if 'credit' in D and (r := (last(D['credit']) / w(D['credit']) - 1) * 100) <= -2: A.append(f'High-yield bonds {r:.1f}% against Treasuries in a week')
    if 'hy' in D and (c := last(D['hy']) - w(D['hy'])) >= 0.5: A.append(f'High-yield spreads up {c:.2f} pts in a week, to {last(D["hy"]):.2f}%')
    if 'tnx' in D and abs(c := last(D['tnx']) - w(D['tnx'])) >= 0.4: A.append(f'US 10-year yield {c:+.2f} pts in a week, to {last(D["tnx"]):.2f}%')
    if 'brent' in D and abs(r := (last(D['brent']) / w(D['brent']) - 1) * 100) >= 15: A.append(f'Brent oil {r:+.0f}% in a week')
    if 'eurusd' in D and abs(r := (last(D['eurusd']) / w(D['eurusd']) - 1) * 100) >= 3: A.append(f'Euro {r:+.1f}% against the dollar in a week')
    return A

def main(out_path):
    cfg = json.load(open('regime-config.json'))
    hist = json.load(open(HIST)) if os.path.exists(HIST) else {'days': [], 'sent': []}
    D, errors = build()
    if 'spx' not in D:
        raise SystemExit('No share prices: ' + '; '.join(errors))
    S = signals(D)
    today = D['spx'][-1][0]
    cur = cfg['stage']; nxt = STAGES[(STAGES.index(cur) + 1) % 6]
    trans = {}
    for k in STAGES:
        mine = [s for s in S if k in s['towards']]
        n = len([s for s in S if k in SIGNAL_SET.get(s['key'], ())]) or 1
        share = len(mine) / n
        trans[k] = {'name': NAME[k], 'fired': [s['key'] for s in mine], 'of': n, 'share': round(share, 2),
                    'economy': sum(1 for s in mine if s['group'] == 'economy'),
                    'economyOf': len([s for s in S if s['group'] == 'economy' and k in SIGNAL_SET.get(s['key'], ())]),
                    'next': k == nxt}
    # persistence from the history of trading days
    prev_day = hist['days'][-1]['date'] if hist['days'] else None
    monthly = bool(prev_day) and prev_day[:7] != today[:7]          # first trading day of a new month
    days = [d for d in hist['days'] if d['date'] != today][-260:]
    days.append({'date': today, 'share': {k: v['share'] for k, v in trans.items()}})
    for k, v in trans.items():
        run = 0
        for d in reversed(days):
            if d['share'].get(k, 0) >= 0.5: run += 1
            else: break
        run2 = 0
        for d in reversed(days):
            if d['share'].get(k, 0) >= 2 / 3: run2 += 1
            else: break
        econ_ok = v['economyOf'] and v['economy'] / v['economyOf'] >= 0.5
        v['daysHeld'] = run
        v['status'] = ('full' if (run2 >= 20 or (v['share'] >= 0.5 and econ_ok and run >= 10)) else
                       'first' if run >= 10 else 'watch' if v['share'] >= 1 / 3 else 'none')
    alerts = []
    for k, v in trans.items():
        if k != cur and v['status'] != 'none' and v['of'] >= 4:   # too few signals available today to judge
            label = {'watch': 'Watch', 'first': 'First switch', 'full': 'Full switch'}[v['status']]
            alerts.append({'key': f'{k}:{v["status"]}', 'level': v['status'], 'text':
                           f'{label}: {NAME[cur]} → {NAME[k]} — {len(v["fired"])} of {v["of"]} signals ({", ".join(v["fired"])})'})
    for a in sharp(D):
        alerts.append({'key': 'sharp:' + today + ':' + a.split()[0], 'level': 'sharp', 'text': a})
    new = [a for a in alerts if a['key'] not in hist['sent']]
    hist['sent'] = (hist['sent'] + [a['key'] for a in new])[-500:]
    # a status that fades can alert again later
    live = {a['key'] for a in alerts}
    hist['sent'] = [k for k in hist['sent'] if k in live or k.startswith('sharp:')]
    hist['days'] = days
    out = {'type': 'regime', 'version': 1, 'asOf': today,
           'generated': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M UTC'),
           'stage': cur, 'stageName': NAME[cur], 'overlay': cfg.get('overlay'), 'prev': cfg.get('prev'), 'stageSet': cfg.get('set'),
           'nextInCycle': nxt, 'signals': S, 'transitions': trans, 'alerts': alerts, 'newAlerts': new,
           'blackrock': cfg.get('blackrock'), 'errors': errors, 'monthly': monthly,
           'note': 'Signals from market and public economic data. BlackRock is context only and is not counted.'}
    json.dump(out, open(out_path, 'w'), indent=1, ensure_ascii=False)
    json.dump(hist, open(HIST, 'w'), indent=1)
    print(today, NAME[cur], {k: (v['share'], v['status']) for k, v in trans.items()}, 'errors:', errors)
    with open(os.environ.get('GITHUB_OUTPUT', os.devnull), 'a') as f:
        f.write(f'new={len(new)}\nmonthly={"yes" if monthly else "no"}\n')
    write_issue(out, new, monthly)

def write_issue(r, new, monthly):
    """Text for the alert e-mail (a GitHub issue in this repository; GitHub e-mails the owner)."""
    L = []
    if new:
        L.append('## New alerts\n')
        L += [f'- {a["text"]}' for a in new]
        L.append('')
    if monthly:
        econ = [s for s in r['signals'] if s['group'] == 'economy']
        conf = [s for s in econ if r['stage'] in s['towards']]
        L.append(f'## Monthly check: does the economic data confirm {r["stageName"]}?\n')
        L.append(f'{len(conf)} of {len(econ)} economic signals point to {r["stageName"]}.\n')
    L.append(f'## Where we are: {r["stageName"]}' + (f' + {r["overlay"]}' if r.get('overlay') else '') + f' (set {r["stageSet"]})\n')
    L.append('| Possible next phase | Signals fired | Status | Days held |\n|---|---|---|---|')
    for k, v in sorted(r['transitions'].items(), key=lambda kv: -kv[1]['share']):
        L.append(f'| {v["name"]}{" (next in the cycle)" if v["next"] else ""} | {len(v["fired"])} of {v["of"]} | {v["status"]} | {v["daysHeld"]} |')
    L.append('\n## Signals\n\n| Signal | Reading | Points to |\n|---|---|---|')
    for s in r['signals']:
        L.append(f'| {s["label"]} | {s["reading"]} | {", ".join(NAME[k] for k in s["towards"]) or "–"} |')
    if r.get('blackrock'):
        b = r['blackrock']; L.append(f'\n**BlackRock ({b.get("edition")}), for context only, not counted:** {b.get("summary")}')
    if r['errors']:
        L.append('\nNot available today: ' + '; '.join(r['errors']))
    L.append('\nMarket and public economic data only. Not advice; the switch decision is the adviser\'s.')
    open('regime-issue.md', 'w').write('\n'.join(L))
    title = ('ORBIS regime alert: ' + new[0]['text'][:90]) if new else f'ORBIS monthly regime check ({r["asOf"][:7]})'
    open('regime-issue-title.txt', 'w').write(title)

# which signals can point to each phase (the denominator for "how many have fired")
SIGNAL_SET = {
    'trend': ('slow', 'rec', 'early', 'mid'), 'drawdown': ('rec',), 'higher_low': ('stab',), 'breadth': ('early', 'stab', 'late'),
    'defensive': ('slow', 'rec', 'early', 'mid'), 'commod': ('late',), 'copper_gold': ('slow', 'early'), 'vix': ('rec', 'stab'),
    'hy': ('rec', 'slow', 'stab'), 'curve': ('slow', 'stab', 'early'), 'bei': ('late',), 'claims': ('rec', 'slow', 'stab'),
    'sahm': ('rec', 'slow'), 'cfnai': ('rec', 'slow', 'stab', 'early', 'mid'), 'core': ('late', 'slow'), 'policy': ('late', 'slow', 'stab'),
    'unrate': ('mid',), 'esi': ('slow', 'early', 'stab'), 'hicp': ('late', 'slow'),
}

if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'regime.json')
