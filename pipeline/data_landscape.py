"""Medicare Advantage and Part D plan landscape by state from CMS landscape files (latest year vs prior year).
Writes data/ma_landscape.json. Usage: python pipeline/data_landscape.py [cur_zip prev_zip]"""
import csv, io, json, re, statistics, sys, urllib.request, zipfile
from collections import defaultdict
from datetime import date
from pathlib import Path

UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36', 'Accept': '*/*'}
PAGE = 'https://www.cms.gov/medicare/coverage/prescription-drug-coverage'
STATES = {'AL', 'AK', 'AZ', 'AR', 'CA', 'CO', 'CT', 'DE', 'DC', 'FL', 'GA', 'HI', 'ID', 'IL', 'IN', 'IA', 'KS', 'KY', 'LA', 'ME', 'MD', 'MA', 'MI', 'MN', 'MS', 'MO',
          'MT', 'NE', 'NV', 'NH', 'NJ', 'NM', 'NY', 'NC', 'ND', 'OH', 'OK', 'OR', 'PA', 'RI', 'SC', 'SD', 'TN', 'TX', 'UT', 'VT', 'VA', 'WA', 'WV', 'WI', 'WY'}


def get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=600).read()


def money(s):
    s = s.replace('$', '').replace(',', '').strip()
    try:
        return float(s)
    except ValueError:
        return None


def load(blob):
    z = zipfile.ZipFile(io.BytesIO(blob))
    name = [n for n in z.namelist() if n.lower().endswith('.csv')][0]
    year = int(re.search(r'CY(\d{4})', name).group(1))
    st = defaultdict(lambda: {'name': '', 'plans': {}, 'county': defaultdict(set), 'pdp': {}, 'stars': {}})
    for r in csv.DictReader(io.TextIOWrapper(z.open(name), encoding='utf-8-sig', errors='replace')):
        s = r['State Territory Abbreviation']
        if s not in STATES:
            continue
        d = st[s]
        d['name'] = r['State Territory Name']
        cat = r['Contract Category Type']
        if cat == 'MA-PD' and r['Sanctioned Plan'] != 'Yes':
            seg = r.get('Contract Plan Segment ID') or r.get('ContractPlanSegmentID') or f"{r['Contract ID']}_{r['Plan ID']}_{r['Segment ID']}"
            d['plans'][seg] = (money(r['Monthly Consolidated Premium (Part C + D)']), money(r['In-Network Maximum Out-of-Pocket (MOOP) Amount']))
            d['county'][r['County Name']].add(seg)
            try:
                d['stars'][r['Contract ID']] = float(r['Overall Star Rating'])
            except ValueError:
                pass
        elif cat == 'PDP':
            d['pdp'][r.get('Contract Plan ID') or r.get('ContractPlanID') or r['Contract ID'] + '_' + r['Plan ID']] = money(r['Part D Total Premium'])
    return year, st


if len(sys.argv) > 2:
    cur_blob, prev_blob = Path(sys.argv[1]).read_bytes(), Path(sys.argv[2]).read_bytes()
else:
    links = re.findall(r'/files/zip/cy(\d{4})-landscape-(\d{6})\.zip', get(PAGE).decode('utf-8', 'replace'))
    latest = {}
    for y, ym in links:
        latest[int(y)] = max(latest.get(int(y), '0'), ym)
    cy = max(latest)
    cur_blob = get(f'https://www.cms.gov/files/zip/cy{cy}-landscape-{latest[cy]}.zip')
    prev_blob = get(f'https://www.cms.gov/files/zip/cy{cy - 1}-landscape-{latest[cy - 1]}.zip')
Y, cur = load(cur_blob)
_, prev = load(prev_blob)
rows = []
for s, d in sorted(cur.items(), key=lambda kv: kv[1]['name']):
    plans = list(d['plans'].values())
    if not plans:
        continue
    prem = [p for p, _ in plans if p is not None]
    moop = [m for _, m in plans if m]
    pdp = [p for p in d['pdp'].values() if p is not None]
    n_prev = len(prev[s]['plans']) if s in prev else 0
    rows.append(dict(state=d['name'], n=len(plans), chg=(len(plans) - n_prev) / n_prev if n_prev else None,
                     county=statistics.median(len(v) for v in d['county'].values()), zero=sum(1 for p in prem if p == 0) / len(prem),
                     moop=statistics.median(moop) if moop else None, stars=statistics.mean(d['stars'].values()) if d['stars'] else None,
                     pdp=len(d['pdp']), pdp_low=min(pdp) if pdp else None))
allc = {seg: v for d in cur.values() for seg, v in d['plans'].items()}
allp = {seg: v for d in prev.values() for seg, v in d['plans'].items()}
pdp_c = {k for d in cur.values() for k in d['pdp']}
pdp_p = {k for d in prev.values() for k in d['pdp']}
pct = lambda x: f'{x * 100:.0f}%'
zero_c = sum(1 for p, _ in allc.values() if p == 0) / len(allc)
zero_p = sum(1 for p, _ in allp.values() if p == 0) / len(allp)
drop = sorted([r for r in rows if r['chg'] is not None], key=lambda r: r['chg'])
most = sorted(rows, key=lambda r: -r['county'])
findings = [
    f"Insurers are offering {len(allc):,} Medicare Advantage plans with drug coverage (MA-PD) for {Y}, {'down' if len(allc) < len(allp) else 'up'} "
    f"{abs(len(allc) - len(allp)) / len(allp) * 100:.0f}% from {len(allp):,} in {Y - 1} (special needs and employer plans excluded).",
    f"{pct(zero_c)} of {Y} MA-PD plans charge a $0 monthly premium, compared with {pct(zero_p)} in {Y - 1}.",
    f"The typical (median) in-network out-of-pocket maximum for {Y} MA-PD plans is ${statistics.median([m for _, m in allc.values() if m]):,.0f}.",
    'Biggest drops in plan count: ' + ', '.join(r['state'] + ' (' + f"{r['chg'] * 100:+.0f}%" + ')' for r in drop[:3]) + '.',
    f"Stand-alone Part D (PDP) plans: {len(pdp_c)} for {Y}, versus {len(pdp_p)} in {Y - 1}.",
]
out = {
    'title': f'{Y} Medicare Advantage and Part D Plans by State',
    'as_of': f'CMS {Y} and {Y - 1} landscape files, retrieved {date.today().isoformat()}',
    'source': 'Centers for Medicare & Medicaid Services (CMS) plan landscape files',
    'source_url': PAGE,
    'findings': findings,
    'bars': {'title': f'Typical number of MA-PD plans per county, {Y}', 'items': [{'label': r['state'], 'value': r['county'], 'display': f"{r['county']:.0f}"} for r in most[:12]]},
    'note': ('MA-PD = Medicare Advantage plans with Part D drug coverage open to anyone eligible in the area; special needs plans (SNPs), cost plans, employer plans and sanctioned plans are excluded. '
             'Plans are counted once per plan segment. Plans per county is the median across the state\'s counties. Star rating is the average CMS overall rating of contracts offering MA-PD plans in the state. '
             'Lowest PDP premium is the lowest total monthly Part D premium among stand-alone drug plans in the state. Alaska is not listed because no MA-PD plans are offered there.'),
    'search_placeholder': 'Search your state…',
    'columns': [{'key': 'state', 'label': 'State', 'primary': True}, {'key': 'n', 'label': f'MA-PD plans {Y}'}, {'key': 'chg', 'label': f'vs {Y - 1}'},
                {'key': 'county', 'label': 'Plans per county'}, {'key': 'zero', 'label': '$0 premium'}, {'key': 'moop', 'label': 'Median MOOP'},
                {'key': 'stars', 'label': 'Avg stars'}, {'key': 'pdp', 'label': 'Part D plans'}, {'key': 'pdp_low', 'label': 'Lowest PDP premium'}],
    'rows': [{'state': r['state'], 'n': r['n'], 'chg': f"{r['chg'] * 100:+.0f}%" if r['chg'] is not None else 'new', 'county': f"{r['county']:.0f}", 'zero': pct(r['zero']),
              'moop': f"${r['moop']:,.0f}" if r['moop'] else '', 'stars': f"{r['stars']:.1f}" if r['stars'] else '', 'pdp': r['pdp'],
              'pdp_low': f"${r['pdp_low']:.2f}" if r['pdp_low'] is not None else ''} for r in rows],
}
Path('data/ma_landscape.json').write_text(json.dumps(out, indent=1), encoding='utf-8')
print('\n'.join(findings)); print(len(rows), 'states')
