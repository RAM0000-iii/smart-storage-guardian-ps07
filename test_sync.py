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
        time.sleep(.25)
    assert send('serial').json()['count']==4
    assert send('local').status_code==409
    print('PASS')

