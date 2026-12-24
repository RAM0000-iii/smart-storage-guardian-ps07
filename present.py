"""PS-07 presentation overlay. Keeps presentation history locally. Tests use temporary databases."""
import sys,os,asyncio,time,json,webbrowser,uuid
from datetime import datetime,timezone
from pathlib import Path
here=Path(__file__).resolve().parent
root=here if (here/'backend/main.py').exists() else Path.home()/'Desktop/Smart Storage (c)/Smart Storage'
if not (root/'frontend/dist/operations.js').exists():
    sys.exit('Extract the full presentation ZIP first. The original warehouse is missing.')
os.chdir(here)
sys.path.insert(0,str(root))
if (root/'win312').exists():
    sys.path.insert(1,str(root/'win312'))
else:sys.path.insert(1,str(root/'backend/local_lib'))
os.environ['DATABASE_URL']='sqlite:///./guardian-session.db' if __name__=='__main__' else 'sqlite:///./show-'+uuid.uuid4().hex[:10]+'.db'
os.environ['GUARDIAN_HARDWARE_LEASE_SECONDS']='20'
import uvicorn
from fastapi import Request,HTTPException
from fastapi.responses import HTMLResponse,FileResponse
from backend.main import app
from backend.schemas import SensorReadingPayload
port=8765
if '--offline' in sys.argv and __name__=='__main__':
    import socket
    with socket.socket() as check:
        try:check.bind(('127.0.0.1',8765))
        except OSError:
            check.bind(('127.0.0.1',0))
            port=check.getsockname()[1]
url=f'http://127.0.0.1:{port}/'
project='https://wokwi.com/projects/484260741858934785'
state=dict(count=0,mode='Waiting',at=None,serial=None,seen=set(),rows=[],sourceTime=None)
lock=asyncio.Lock()
from collections import deque
from trend_watch import watch
from backend.risk_engine import load_rf_model,compute_feature_vector
from backend.planning import Plan,evaluate
from fastapi import Depends
from pydantic import Field
history=[deque(maxlen=36) for _ in range(3)]
overview=next(r.endpoint for r in app.routes if getattr(r,'path',None)=='/api/dashboard/overview')
class Decision(Plan):
    loss_pct:float=Field(2,ge=0,le=100)

async def twin(p:Decision,info=Depends(overview)):
    async with lock:
        st=status()
        if not st['count'] or st['age']>=18:return dict(status='PAUSED',message='Start Normal or Wokwi. Waiting for a fresh three-zone frame.')
        zones=sorted(info.zones,key=lambda z:['ZONE-UPPER','ZONE-MID','ZONE-LOWER'].index(z.zone_id))
        if len(zones)!=3 or any(not z.latest_reading or z.latest_reading.seq_id!=row['seq'] or z.latest_reading.source_mode!=hist[-1]['source_mode'] for z,row,hist in zip(zones,st['rows'],history)):
            return dict(status='PAUSED',message='Source changed. Waiting for a matching three-zone frame.')
        quality=[]
        for z,h in zip(zones,history):
            unavailable=z.is_offline or z.is_stale or z.risk.risk_score is None or z.risk.risk_level=='DATA_UNAVAILABLE'
            trend=watch(list(h))
            enough=trend!='INSUFFICIENT_HISTORY'
            r=z.latest_reading
            forest=load_rf_model() if enough and not unavailable and all(v['valid'] for v in h) and all(t[-1]['valid'] for t in history) else None
            if forest:
                features=compute_feature_vector(current=h[-1],valid_hist=list(h)[:-1],peer_readings=[t[-1] for t in history if t is not h],grain_type='paddy',storage_days=info.storage_days)['feature_array']
            alert=None if not forest else bool(forest['model'].predict_proba([features])[0][1]>=.5 or r.temperature_c>35 or r.humidity_pct>75 or trend=='CHECK_TREND')
            quality.append(dict(zone=z.zone_id,valid=sum(x['valid'] for x in h),n=len(h),usable=not unavailable,trend=trend,watch=alert))
        q=evaluate(info,p)
        q.update(frame=st['count'],age=st['age'],source=st['mode'],quality=quality,tonnes=info.qty_mt,generated=info.generated_at)
        if q['status']=='DATA_UNAVAILABLE':return q
        for key in ['baseline','selected']:
            a=q[key]
            a['exposure']=[round(info.qty_mt*p.price_per_tonne*sum(v>=p.target for v in step)/3,2) for step in a['scores']]
            a['scenario_loss']=[round(v*p.loss_pct/100,2) for v in a['exposure']]
        return q
confirmed=deque(maxlen=12)
async def confirm(request:Request):
    if request.headers.get('X-Guardian-Demo')!='dashboard' or request.headers.get('origin',url[:-1])!=url[:-1]:
        raise HTTPException(403,'Local dashboard only')
    receipt=await request.json()
    if not isinstance(receipt,dict) or not state['count'] or state['mode']!='Wokwi' or status()['age']>=18 or receipt.get('frame')!=state['count'] or receipt.get('sequences')!=[x['seq'] for x in state['rows']]:
        raise HTTPException(409,'Frame changed')
    if not confirmed or confirmed[-1]!=state['count']:
        confirmed.append(state['count'])
        print('Warehouse confirmed Wokwi frame',state['count'],receipt['sequences'],flush=True)
        if __name__=='__main__':
            try:
                (here/'live-check.json').write_text(json.dumps(dict(utc=datetime.now(timezone.utc).isoformat(),confirmed=list(confirmed),zones=state['rows'])),encoding='utf8')
            except OSError:pass
    return dict(confirmed=state['count'])
def status():
    return {**{k:state[k] for k in ['count','mode','rows','sourceTime']},'age':round(time.monotonic()-state['at'],1) if state['at'] else None}
def home():
    html=(root/'frontend/dist/index.html').read_text(encoding='utf-8-sig')
    return HTMLResponse(html.replace('</html>','<script src="/present.js"></script></html>'),headers={'Cache-Control':'no-store'})
def script():return FileResponse(here/'present.js',media_type='text/javascript')
ingest=next(r.endpoint for r in app.routes if getattr(r,'path',None)=='/api/readings')
async def frame(request:Request):
    mode=request.headers.get('X-Guardian-Demo')
    origin=request.headers.get('origin','')
    if mode not in ('serial','local') or (origin and not (origin==url[:-1] or origin.startswith('chrome-extension://'))):raise HTTPException(403,'Use the local presentation tab')
    if len(await request.body())>6000:raise HTTPException(413,'Frame too large')
    try:
        items=await request.json()
        if not isinstance(items,list) or len(items)!=3:raise ValueError()
        now=datetime.now(timezone.utc)
        stamp=now.strftime('%Y-%m-%dT%H:%M:%SZ')
        rows=[]
        for r,z in zip(items,('UPPER','MID','LOWER')):
            if r['zone_id']!='ZONE-'+z or r['batch_id']!='PADDY-2026-01' or r['warehouse_id']!='TS-DEMO-01':raise ValueError()
            if mode=='serial':
                if r['source_mode']!='wokwi_esp32' or r['sensor_id']!='ESP32-WOKWI-SHT31-'+z[0]:raise ValueError()
                if r['timestamp']!=items[0]['timestamp'] or r['timestamp']=='UNSYNCED':raise ValueError()
            else:r.update(source_mode='virtual_silo',sensor_id='LOCAL-'+z,seq_id=int(now.timestamp()*1000),timestamp=stamp)
            if r.get('sensor_status')=='offline':
                for k in ['temperature_c','humidity_pct','gas_proxy_ppm','grain_probe_temp_c']:r[k]=None
            rows.append(SensorReadingPayload(**r))
    except (ValueError,KeyError,TypeError):raise HTTPException(422,'Invalid packet or Wokwi clock. Restart simulation.')
    async with lock:
        if mode=='local' and state['serial'] and time.monotonic()-state['serial']<21:raise HTTPException(409,'Stop Wokwi and wait 21 seconds.')
        source=rows[0].timestamp
        if mode=='serial':
            key=tuple(r.seq_id for r in rows)
            if key in state['seen']:return status()
            if state['mode']=='Wokwi' and state['serial'] and time.monotonic()-state['serial']<18 and source<state['sourceTime']:
                raise HTTPException(409,'Older serial packet ignored')
            if abs((now-datetime.fromisoformat(source.replace('Z','+00:00'))).total_seconds())>180:raise HTTPException(422,'Clock delay. Restart Wokwi.')
            for row in rows:row.timestamp=stamp
        response=await ingest(rows)
        result=json.loads(response.body)
        if result.get('accepted')!=3:raise HTTPException(409,'Check active source and refresh.')
        if mode=='serial':
            if not state['serial'] or time.monotonic()-state['serial']>=18:confirmed.clear()
            state['serial']=time.monotonic()
            state['seen'].add(key)
        for h,row,rec in zip(history,rows,result['results']):
            if h and h[-1]['source_mode']!=row.source_mode:h.clear()
            h.append(dict(**row.model_dump(),valid=rec['risk']['risk_level']!='DATA_UNAVAILABLE'))
        state.update(count=state['count']+1,mode='Wokwi' if mode=='serial' else 'Local simulator',at=time.monotonic(),sourceTime=source,
            rows=[dict(zone=x.zone_id,temp=x.temperature_c,rh=x.humidity_pct,core=x.grain_probe_temp_c,gas=x.gas_proxy_ppm,level=y['risk']['risk_level'],seq=x.seq_id) for x,y in zip(rows,result['results'])])
        return status()
for path,fn,method in [('/presentation/confirm',confirm,'POST'),('/presentation/twin',twin,'POST'),('/',home,'GET'),('/present.js',script,'GET'),('/presentation/frame',frame,'POST'),('/presentation/status',status,'GET')]:
    app.add_api_route(path,fn,methods=[method])
    app.router.routes.insert(0,app.router.routes.pop())
class Server(uvicorn.Server):
    async def startup(self,sockets=None):
        await super().startup(sockets=sockets)
        if self.started and '--quiet' not in sys.argv:
            print('Ready. Leave this window open. Ctrl+C stops the server.',flush=True)
            if '--offline' not in sys.argv:
                import subprocess
                chrome=next((Path(os.environ[x])/'Google/Chrome/Application/chrome.exe' for x in ['PROGRAMFILES','PROGRAMFILES(X86)','LOCALAPPDATA'] if x in os.environ and (Path(os.environ[x])/'Google/Chrome/Application/chrome.exe').is_file()),None)
                print('In Chrome start Wokwi and keep the Serial Monitor visible. Wait for three confirmed frames.',flush=True)
                if chrome:
                    subprocess.Popen([str(chrome),'--new-window',url])
                    subprocess.Popen([str(chrome),'--new-window',project])
                    return
            webbrowser.open_new_tab(url)
            if '--offline' not in sys.argv:webbrowser.open_new_tab(project)
if __name__=='__main__':
    print('Guardian PS-07',url,flush=True)
    Server(uvicorn.Config(app,host='127.0.0.1',port=port,log_level='warning')).run()

