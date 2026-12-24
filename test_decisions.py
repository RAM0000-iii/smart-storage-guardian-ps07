from trend_watch import watch
from field_check import check
from datetime import datetime,timedelta,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from present import app,here,history
from fastapi.testclient import TestClient
import json,time
def trial():
    now=datetime.now(timezone.utc)
    data=[dict(timestamp=(now-timedelta(minutes=5*(17-i))).isoformat(),temperature_c=28+i*.14,humidity_pct=62,sensor_status='ok') for i in range(18)]
    assert watch(data)=='CHECK_TREND'
    assert watch(data[:-1])=='INSUFFICIENT_HISTORY'
    assert watch([dict(r,temperature_c=28) for r in data])=='NO_TREND_TRIGGER'
    assert watch([data[0]]*18)=='INSUFFICIENT_HISTORY'
    with TemporaryDirectory() as tmp:
        p=Path(tmp)/'example.csv'
        p.write_text((here/'field-template.csv').read_text())
        try:check(p)
        except ValueError:pass
        else:raise AssertionError('Empty sample accepted')
        row='SIM,MID,2026-01-01T00:00:00Z,30,60,13,TEST'
        p.write_text(p.read_text().strip()+chr(10)+row)
        assert check(p)['total']['n']==1
        p.write_text(p.read_text()+chr(10)+row)
        try:check(p)
        except ValueError:pass
        else:raise AssertionError('Duplicate accepted')
    with TestClient(app) as c:
        rows=json.loads((here/'serial-demo/evidence/captured-frame.json').read_text())
        def send():
            res=c.post('/presentation/frame',headers={'X-Guardian-Demo':'local'},json=rows)
            assert res.status_code==200,res.text
            return res.json()
        def projection():
            r=c.post('/presentation/twin',json={})
            assert r.status_code==200,r.text
            return r.json()
        send()
        for h in history:
            template=h[-1]
            h.clear()
            h.extend(dict(template,**r) for r in data)
        assert all(q['watch'] for q in projection()['quality'])
        for h in history:h.clear()
        for i in range(4):
            # Keep healthy probes changing so this test isolates a hotspot from frozen sensors.
            for j in (0,2):rows[j]["temperature_c"]+=0.1
            rows[1].update(temperature_c=42+i*.1,humidity_pct=90,grain_probe_temp_c=43,gas_proxy_ppm=1300)
            time.sleep(.06)
            snap=send()
        assert snap['rows'][1]['level'] in ('HIGH','CRITICAL'),snap
        q=projection()
        assert q['status']=='SIMULATED' and q['baseline']['exposure'][0]>0,(q.get('message'),q.get('missing'),q.get('status'),snap['rows'][1])
        print('Offline hot spot',q['baseline']['scores'][0],q['baseline']['exposure'][0])
        rows[1]['sensor_status']='offline'
        time.sleep(.06)
        send()
        assert projection()['status']=='DATA_UNAVAILABLE'
    print('PASS')
if __name__=='__main__':trial()

