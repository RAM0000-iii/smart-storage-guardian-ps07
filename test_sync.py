import datetime as d,json,time
from present import app,here
from fastapi.testclient import TestClient
rows=json.loads((here/'serial-demo/evidence/captured-frame.json').read_text())
with TestClient(app) as c,c.websocket_connect('/ws/live') as ws:
    assert ws.receive_json()['event']=='connected'
    assert '/present.js' in c.get('/').text
    for url in ['/present.js','/scene.js','/operations.js','/api/health','/api/station']:
        assert c.get(url).status_code==200,url
    def send(kind):
        return c.post('/presentation/frame',headers={'X-Guardian-Demo':kind},json=rows)
    assert send('serial').status_code==422
    def project(**params):
        response=c.post('/presentation/twin',json=params)
        assert response.status_code==200,response.text
        return response.json()
    assert project()['status']=='PAUSED'
    assert c.post('/presentation/twin',json={'loss_pct':101}).status_code==422
    for i in range(4):
        mode='local' if i==0 else 'serial'
        for row in rows:
            row['seq_id']+=3
            row['timestamp']=d.datetime.now(d.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        if i==2:rows[1].update(temperature_c=42,humidity_pct=90,grain_probe_temp_c=43)
        if i==3:rows[1].update(sensor_status='offline')
        r=send(mode)
        assert r.status_code==200 and r.json()['count']==i+1,r.text
        received=[]
        while len(received)<3:
            event=ws.receive_json()
            if event['event']=='reading_ingested':received.append(event['data']['reading'])
        assert received[1]['temperature_c']==r.json()['rows'][1]['temp']
        ov=c.get('/api/dashboard/overview').json()
        mid=next(z for z in ov['zones'] if z['zone_id']=='ZONE-MID')
        print(mode,mid['risk']['risk_level'])
        assert mid['latest_reading']['seq_id']==received[1]['seq_id']
        assert mid['risk']['risk_level'] in [('LOW',),('LOW',),('HIGH','CRITICAL'),('DATA_UNAVAILABLE',)][i]
        out=project()
        print('twin',out['status'],out.get('missing'))
        assert out['status']==('SIMULATED' if i<3 else 'DATA_UNAVAILABLE'),out
        assert all(x['watch'] is None for x in out['quality'])
        if i<3:
            assert len(out['selected']['scores'])==25
            assert out['selected']['scores'][0]==out['baseline']['scores'][0]
            assert project(treatment='observe')['selected']==out['baseline']
            wet=project(treatment='air',outdoor_c=42,outdoor_rh=99)
            assert wet['status']=='AIR_BLOCKED' and wet['selected']==wet['baseline']
            assert out['selected']['inventory_inr']==out['selected']['exposure'][-1]
            if i==2:
                assert out['baseline']['exposure'][0]>0
                print(out['baseline']['scores'][0],out['selected']['scores'][12])
        else:assert 'selected' not in out and 'ZONE-MID' in out['missing']
        time.sleep(.25)
    assert send('serial').json()['count']==4
    assert send('local').status_code==409
    import present
    present.state['at']-=20
    assert project()['status']=='PAUSED'
    print('PASS')

