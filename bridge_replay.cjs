const fs=require('fs'),vm=require('vm'),assert=require('assert/strict')
process.chdir(__dirname)
const url='https://wokwi.com/projects/484260741858934785'
const rows=JSON.parse(fs.readFileSync('serial-demo/evidence/captured-frame.json'))
let scan,listener,pending,packet,tag={style:{}},terminal={textContent:''}
const runtime={id:'fixture',onMessage:{addListener(fn){listener=fn}},sendMessage(data){
 return pending=new Promise(resolve=>listener(data,{id:'fixture',url},resolve))
}}
const context={chrome:{runtime},location:new URL(url),document:{body:{append(){}},createElement:()=>tag,querySelector:()=>terminal},setInterval:fn=>scan=fn,AbortSignal,fetch:async (u,opt)=>{
 assert.equal(u,'http://127.0.0.1:8765/presentation/frame')
 let r=await fetch(u.replace(':8765/',':'+process.argv[2]+'/'),opt)
 packet=await r.clone().json()
 return r
}}
for(const n of ['send','serial'])vm.runInNewContext(fs.readFileSync('Bridge/'+n+'.js','utf8'),context)
const display=fs.readFileSync('present.js','utf8')
const {ctx,makeEl}=require('./frontend/test.cjs')
const base='http://127.0.0.1:'+process.argv[2]
const run=src=>vm.runInContext(src,ctx)
let wsCount=0
const controls={}
Object.assign(ctx,{AbortSignal,fetch:(url,opt)=>fetch(base+new URL(url,base).pathname,opt),WebSocket:class extends WebSocket{
 constructor(){super(base.replace('http:','ws:')+'/ws/live');this.addEventListener('message',e=>{if(JSON.parse(e.data).event==='reading_ingested')wsCount++})}
},find:k=>controls[k]??=makeEl(),btn:makeEl(),shell:{hidden:true},preset:null,last:-1})
run('(()=>{const shell={hidden:true};'+display.slice(display.indexOf('let confirmedFrame'),display.indexOf('const shell=' )).replace('setTimeout(poll,1200)','').replace('catch{btn.textContent','catch(err){throw err;btn.textContent')+';globalThis.poll=poll;globalThis.confirmed=()=>confirmedFrame})()')
;(async()=>{
 run('connectWebSocket()')
 for(let j=0;j<60&&run('ws?.readyState')!==1;j++)await new Promise(r=>setTimeout(r,100))
 assert.equal(run('ws.readyState'),1)

 for(let i=0;i<3;i++){
  for(const row of rows){row.seq_id+=3;row.timestamp=new Date().toISOString().slice(0,19)+'Z'}
  if(i===1)Object.assign(rows[1],{temperature_c:42,humidity_pct:90,grain_probe_temp_c:43})
  if(i===2)rows[1].sensor_status='offline'
  terminal.textContent=JSON.stringify(rows)
  pending=null;scan();assert.ok(pending);const r=await pending;await new Promise(resolve=>setTimeout(resolve,950));assert.ok(r.ok,JSON.stringify(r))
  assert.equal(packet.count,i+1);assert.equal(packet.mode,'Wokwi')
  for(let j=0;j<50&&wsCount<3*(i+1);j++)await new Promise(r=>setTimeout(r,100))
  assert.equal(wsCount,3*(i+1))
  if(i===1)run('rows[1].seq_id=null') // simulate a missed middle-zone update with socket still open
  await run('poll()')
  console.log(packet.rows[1].level,ctx.btn.textContent,wsCount)
  assert.equal(run('confirmed()'),i+1)
  assert.match(ctx.btn.textContent,/Wokwi synced/)
  assert.equal(run('rows[1].seq_id'),rows[1].seq_id)
  assert.match(packet.rows[1].level,[/^LOW$/, /^(HIGH|CRITICAL)$/, /^DATA_UNAVAILABLE$/][i])
 }
 const oldSocket=run('ws')
 oldSocket.close()
 console.log('Waiting for paused status and socket reconnect')
 await new Promise(r=>setTimeout(r,18500))
 await run('poll()')
 assert.match(ctx.btn.textContent,/Paused/)
 assert.notEqual(run('ws'),oldSocket)
 assert.equal(run('ws.readyState'),1)
 console.log('New socket connected')
 for(const row of rows){row.seq_id+=3;row.timestamp=new Date().toISOString().slice(0,19)+'Z'}
 rows[1].sensor_status='ok'
 terminal.textContent=JSON.stringify(rows)
 scan();assert.ok((await pending).ok)
 await run('poll()')
 assert.equal(run('confirmed()'),4)
 assert.equal(wsCount,12)
 console.log('Bridge replay passed, paused and resumed',ctx.btn.textContent)
 process.exit(0)
})().catch(e=>{console.error(e);process.exit(1)})

