"""Evaluate independently collected readings paired to reference meter samples.
CSV columns must use wet basis. No imputation or retuning.
"""
import csv,sys,statistics,math,json
from pathlib import Path
from datetime import datetime
root=Path(__file__).resolve().parent
sys.path.insert(0,str(root/'win312'))
from backend.risk_engine import compute_asabe_emc_pct
def check(path):
    groups={}
    keys=set()
    with open(path,encoding='utf-8-sig',newline='') as f:
        for i,r in enumerate(csv.DictReader(f),2):
            k=(r['batch'].strip(),r['zone'].strip(),datetime.fromisoformat(r['time_utc']))
            if not k[0] or k[1] not in ('UPPER','MID','LOWER') or not k[2].tzinfo or k in keys or not r['reference_meter'].strip():raise ValueError(f'Check batch, zone, timezone, duplicate or meter on line {i}')
            keys.add(k)
            t,h,m=map(float,[r['air_c'],r['rh_pct'],r['reference_wet_pct']])
            if not (10<=t<=50 and 0<h<100 and 0<m<100):raise ValueError(f'Out of bounds on line {i}')
            groups.setdefault(k[0],[]).append(compute_asabe_emc_pct(t,h,'paddy')-m)
    if not keys:raise ValueError('Header only. No field results available.')
    def stats(xs):
        return dict(n=len(xs),mae_pp=round(statistics.mean(map(abs,xs)),3),bias_pp=round(statistics.mean(xs),3),rmse_pp=round(math.sqrt(statistics.mean(x*x for x in xs)),3))
    return dict(scope='Agreement between paddy equilibrium estimate and reference readings. Samples may not be at equilibrium. No toxin or spoilage labels.',total=stats(sum(groups.values(),[])),batches={k:stats(v) for k,v in groups.items()})
if __name__=='__main__':
    print(json.dumps(check(sys.argv[1]),indent=2))

