import socket,subprocess,sys,time,urllib.request as u,os
from pathlib import Path
os.chdir(Path(__file__).resolve().parent)
with socket.socket() as s:
 s.bind(('127.0.0.1',0))
 port=s.getsockname()[1]
p=subprocess.Popen([sys.executable,'-B','-c',f'import present,uvicorn;present.port={port};uvicorn.run(present.app,host="127.0.0.1",port={port},log_level="error")'])
try:
 for _ in range(100):
  if p.poll()!=None:raise RuntimeError('startup failed')
  try:
   if u.urlopen(f'http://127.0.0.1:{port}/api/health',timeout=4).status==200:break
  except OSError:time.sleep(.25)
 else:raise TimeoutError()
 subprocess.run(['node','bridge_replay.cjs',str(port)],check=True,timeout=90)
finally:
 p.terminate();p.wait()
