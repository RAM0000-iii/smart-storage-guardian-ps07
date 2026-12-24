"""PS-07 presentation overlay. Uses a new SQLite file on each launch."""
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
os.environ['DATABASE_URL']='sqlite:///./show-'+uuid.uuid4().hex[:10]+'.db'
os.environ['GUARDIAN_HARDWARE_LEASE_SECONDS']='20'
import uvicorn
from fastapi import Request,HTTPException
from fastapi.responses import HTMLResponse,FileResponse
from backend.main import app
from backend.schemas import SensorReadingPayload
url='http://127.0.0.1:8765/'
project='https://wokwi.com/projects/484260741858934785'
state=dict(count=0,mode='Waiting',at=None,serial=None,seen=set(),rows=[],sourceTime=None)
lock=asyncio.Lock()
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
            if abs((now-datetime.fromisoformat(source.replace('Z','+00:00'))).total_seconds())>180:raise HTTPException(422,'Clock delay. Restart Wokwi.')
            for row in rows:row.timestamp=stamp
        response=await ingest(rows)
        result=json.loads(response.body)
        if result.get('accepted')!=3:raise HTTPException(409,'Check active source and refresh.')
        if mode=='serial':
            state['serial']=time.monotonic()
            state['seen'].add(key)
        state.update(count=state['count']+1,mode='Wokwi' if mode=='serial' else 'Local simulator',at=time.monotonic(),sourceTime=source,
            rows=[dict(zone=x.zone_id,temp=x.temperature_c,rh=x.humidity_pct,core=x.grain_probe_temp_c,gas=x.gas_proxy_ppm,level=y['risk']['risk_level'],seq=x.seq_id) for x,y in zip(rows,result['results'])])
        return status()
for path,fn,method in [('/',home,'GET'),('/present.js',script,'GET'),('/presentation/frame',frame,'POST'),('/presentation/status',status,'GET')]:
    app.add_api_route(path,fn,methods=[method])
    app.router.routes.insert(0,app.router.routes.pop())
class Server(uvicorn.Server):
    async def startup(self,sockets=None):
        await super().startup(sockets=sockets)
        if self.started and '--quiet' not in sys.argv:
            print('Ready. Leave this window open. Ctrl+C stops the server.',flush=True)
            webbrowser.open_new_tab(url)
            if '--offline' not in sys.argv:webbrowser.open_new_tab(project)
if __name__=='__main__':
    print('Guardian PS-07',url,flush=True)
    Server(uvicorn.Config(app,host='127.0.0.1',port=8765,log_level='warning')).run()
