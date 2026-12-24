"""Frozen model challenge. No model fitting. Synthetic sensitivity analysis only."""
import sys,json,math,random,datetime as dt,hashlib
from pathlib import Path
root=Path(__file__).resolve().parent
sys.path.insert(0,str(root/'win312'))
from backend.risk_engine import compute_feature_vector,load_rf_model
from trend_watch import watch
from backend.check_paddy import report
def event(row):
    return row['temperature_c']>35 or row['humidity_pct']>75
def metrics(records,idx):
    tp,fp,tn,fn=(sum(r[0]==a and (r[idx]>=.5)==b for r in records) for a,b in [(1,1),(0,1),(0,0),(1,0)])
    def ratio(n,d):return round(n/d,4) if d else None
    return dict(tp=tp,fp=fp,tn=tn,fn=fn,recall=ratio(tp,tp+fn),precision=ratio(tp,tp+fp),fpr=ratio(fp,fp+tn),f1=ratio(2*tp,2*tp+fp+fn),brier=round(sum((r[0]-r[idx])**2 for r in records)/len(records),4))
def run():
    model=load_rf_model(force_reload=True)['model']
    data=[]
    for seed in range(24):
        rng=random.Random(14500+seed)
        histories=[[],[],[]]
        start=rng.randint(190,260)
        for i in range(432):
            daily=math.sin(math.pi*i/144)
            for k,z in enumerate(['ZONE-UPPER','ZONE-MID','ZONE-LOWER']):
                f=max(0,min(1,(i-start)/[84,1,36,96][seed%4]))
                if seed%4==2 and i>start+45:f=0
                if k!=seed%3:f=0
                t=28+k*.4+daily+rng.gauss(0,.23)+f*(11 if seed%2 else 2)
                h=61-3*daily+rng.gauss(0,1.1)+f*(24 if not seed%2 else 3)
                histories[k].append(dict(timestamp=(dt.datetime(2026,1,1,tzinfo=dt.timezone.utc)+dt.timedelta(minutes=5*i)).isoformat().replace('+00:00','Z'),zone_id=z,temperature_c=t,humidity_pct=h,grain_probe_temp_c=t+.45,gas_proxy_ppm=475+rng.gauss(0,6),sensor_status='ok',grain_moisture_measured=None,source_mode='virtual_silo'))
        for k,series in enumerate(histories):
            for i in range(36,len(series)-144,3):
                row=series[i]
                future=series[i+1:i+145]
                assert len(future)==144
                # Three consecutive future threshold breaches, computed only from raw air data.
                y=int(any(all(map(event,future[j:j+3])) for j in range(142)))
                feats=compute_feature_vector(current=row,valid_hist=series[i-36:i],peer_readings=[s[i] for s in histories if s is not series],grain_type='paddy',storage_days=52)
                prob=float(model.predict_proba([feats['feature_array']])[0][1])
                fixed=int(event(row))
                trend=watch(series[:i+1])=='CHECK_TREND'
                data.append((y,prob,fixed,seed,int(fixed or prob>=.5 or trend),int(fixed or prob>=.5)))
    def score(rows):return dict(n=len(rows),forest=metrics(rows,1),fixed=metrics(rows,2),combined=metrics(rows,4),without_trend=metrics(rows,5))
    return dict(scope='Synthetic challenge. Raw future air threshold events, not spoilage. Overlapping windows are correlated. Frozen forest trained for a different stress proxy.',model_sha256=hashlib.sha256((root/'backend/artifacts/forest.json').read_bytes()).hexdigest(),all_windows=score(data),before_threshold=score([r for r in data if not r[2]]),by_profile={p:score([r for r in data if r[3]%4==i]) for i,p in enumerate(['humidity_ramp','abrupt_heat','humidity_pulse','heat_ramp'])},moisture=report())
if __name__=='__main__':
    r=run()
    print(r['all_windows'],r['before_threshold'])
    (root/'backend/reports/future_audit.json').write_text(json.dumps(r,indent=2))

