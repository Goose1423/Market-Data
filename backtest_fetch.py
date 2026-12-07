"""One-off data pull for the regime-detection backtest (Stage 1, 7 Dec 2026).

Writes backtest/ with:
  yahoo_daily.csv       daily closes 2004 -> today for the market signals (Yahoo Finance)
  fred_daily.csv        FRED market series (yield curve, credit spread, breakevens) as published
  fred_monthly.csv      FRED monthly series, latest vintage (long history, for the 1970s check)
  alfred_first.csv      FIRST RELEASES of the economic series (ALFRED output_type=4), with the date each
                        figure was first published, so the backtest only uses what was known at the time
  eurostat.csv          euro-area sentiment (ESI) and core inflation (HICP ex energy & food); latest vintage
  manifest.json         what was fetched, row counts, errors
Market data and public economic data only. Nothing client-related. Needs the FRED_KEY secret.
"""
import csv, json, os, sys, time, datetime as dt, urllib.parse, subprocess

OUT = 'backtest'
YAHOO = ['^GSPC', 'RSP', 'SPY', 'XLY', 'XLP', 'XLI', 'XLU', 'HYG', 'IEF', 'TIP', 'LQD', '^TNX', '^IRX', '^VIX',
         'HG=F', 'GC=F', 'GSG', 'EURUSD=X', 'URTH', 'EZU']
FRED_DAILY = ['T10Y3M', 'T10Y2Y', 'BAA10Y', 'AAA10Y', 'T5YIE', 'T10YIE', 'DGS10', 'DTB3']
FRED_MONTHLY = ['UNRATE', 'CPIAUCSL', 'CPILFESL', 'PAYEMS', 'INDPRO', 'CFNAI', 'FEDFUNDS', 'GS10', 'TB3MS',
                'BAA', 'AAA', 'USREC', 'PCEPILFE', 'UMCSENT', 'PERMIT', 'ICSA']
ALFRED_FIRST = ['UNRATE', 'CPIAUCSL', 'CPILFESL', 'PAYEMS', 'INDPRO', 'CFNAI', 'ICSA', 'PCEPILFE']
KEY = os.environ.get('FRED_KEY', '')
ERR = []


def curl(url, tries=4, wait=60):
    r = None
    for i in range(tries):
        r = subprocess.run(['curl', '-sSL', '--http1.1', '-A', 'Mozilla/5.0', '--max-time', str(wait), url],
                           capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip() and not r.stdout.lstrip().startswith('<'):
            return r.stdout
        time.sleep(4 + 6 * i)
    raise RuntimeError(f'{url.split("api_key")[0][:100]}: {(r.stderr or r.stdout)[:150]}')


def yahoo(sym):
    p1 = int(dt.datetime(1970, 1, 2).timestamp()) if sym == '^GSPC' else int(dt.datetime(2004, 1, 1).timestamp())
    p2 = int(time.time())
    u = ('https://query1.finance.yahoo.com/v8/finance/chart/' + urllib.parse.quote(sym) +
         f'?period1={p1}&period2={p2}&interval=1d&events=div%2Csplit')
    d = json.loads(curl(u))['chart']['result'][0]
    q = d['indicators']
    adj = (q.get('adjclose') or [{}])[0].get('adjclose')
    close = q['quote'][0]['close']
    out = []
    for i, t in enumerate(d['timestamp']):
        c = close[i]
        a = adj[i] if adj else None
        if c is None:
            continue
        day = dt.datetime.fromtimestamp(t + d['meta'].get('gmtoffset', 0), dt.timezone.utc).strftime('%Y-%m-%d')
        out.append((day, c, a if a is not None else c))
    if len(out) < 500:
        raise RuntimeError(f'{sym}: only {len(out)} days')
    return out


def fred_obs(sid, extra=''):
    u = (f'https://api.stlouisfed.org/fred/series/observations?series_id={sid}&api_key={KEY}&file_type=json'
         f'&observation_start=1960-01-01{extra}')
    return json.loads(curl(u))['observations']


def eurostat(dataset, **flt):
    q = '&'.join(f'{k}={v}' for k, v in flt.items())
    d = json.loads(curl(f'https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/{dataset}?format=JSON&lang=EN&{q}'))
    t = d['dimension']['time']['category']['index']
    vals = d['value']
    return sorted((p, float(vals[str(i)])) for p, i in t.items() if str(i) in vals)


def main():
    os.makedirs(OUT, exist_ok=True)
    man = {'generated': dt.datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC'), 'rows': {}}

    with open(f'{OUT}/yahoo_daily.csv', 'w', newline='') as fh:
        w = csv.writer(fh); w.writerow(['symbol', 'date', 'close', 'adjclose'])
        for s in YAHOO:
            try:
                rows = yahoo(s)
                for r in rows:
                    w.writerow([s, r[0], round(r[1], 6), round(r[2], 6)])
                man['rows'][s] = len(rows)
            except Exception as e:
                ERR.append(f'yahoo {s}: {e}')
            time.sleep(1.5)

    if not KEY:
        ERR.append('FRED_KEY missing: FRED and ALFRED skipped')
    else:
        with open(f'{OUT}/fred_daily.csv', 'w', newline='') as fh:
            w = csv.writer(fh); w.writerow(['series', 'date', 'value'])
            for s in FRED_DAILY:
                try:
                    obs = [o for o in fred_obs(s) if o['value'] not in ('.', '')]
                    for o in obs:
                        w.writerow([s, o['date'], o['value']])
                    man['rows'][s] = len(obs)
                except Exception as e:
                    ERR.append(f'fred {s}: {e}')
        with open(f'{OUT}/fred_monthly.csv', 'w', newline='') as fh:
            w = csv.writer(fh); w.writerow(['series', 'date', 'value'])
            for s in FRED_MONTHLY:
                try:
                    obs = [o for o in fred_obs(s) if o['value'] not in ('.', '')]
                    for o in obs:
                        w.writerow([s, o['date'], o['value']])
                    man['rows'][s + ' (latest)'] = len(obs)
                except Exception as e:
                    ERR.append(f'fred {s}: {e}')
        # first releases: output_type=4 = "initial release only"; realtime_start = the day it was first published
        with open(f'{OUT}/alfred_first.csv', 'w', newline='') as fh:
            w = csv.writer(fh); w.writerow(['series', 'date', 'value', 'published'])
            for s in ALFRED_FIRST:
                try:
                    obs = fred_obs(s, '&realtime_start=1776-07-04&realtime_end=9999-12-31&output_type=4')
                    obs = [o for o in obs if o['value'] not in ('.', '')]
                    for o in obs:
                        w.writerow([s, o['date'], o['value'], o['realtime_start']])
                    man['rows'][s + ' (first release)'] = len(obs)
                except Exception as e:
                    ERR.append(f'alfred {s}: {e}')

    with open(f'{OUT}/eurostat.csv', 'w', newline='') as fh:
        w = csv.writer(fh); w.writerow(['series', 'period', 'value'])
        for name, ds, flt in [('ESI_EA', 'ei_bssi_m_r2', dict(geo='EA20', indic='BS-ESI-I', s_adj='SA')),
                              ('HICP_CORE_EA', 'prc_hicp_manr', dict(geo='EA', coicop='TOT_X_NRG_FOOD')),
                              ('UNEMP_EA', 'une_rt_m', dict(geo='EA20', s_adj='SA', age='TOTAL', sex='T', unit='PC_ACT'))]:
            try:
                rows = eurostat(ds, **flt)
                for p, v in rows:
                    w.writerow([name, p, v])
                man['rows'][name] = len(rows)
            except Exception as e:
                ERR.append(f'eurostat {name}: {e}')

    man['errors'] = ERR
    json.dump(man, open(f'{OUT}/manifest.json', 'w'), indent=1)
    print(json.dumps(man, indent=1))
    if not man['rows']:
        sys.exit(1)


if __name__ == '__main__':
    main()
