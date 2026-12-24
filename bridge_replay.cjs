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
;(async()=>{
 for(let i=0;i<3;i++){
  for(const row of rows){row.seq_id+=3;row.timestamp=new Date().toISOString().slice(0,19)+'Z'}
  if(i===1)Object.assign(rows[1],{temperature_c:42,humidity_pct:90,grain_probe_temp_c:43})
  if(i===2)rows[1].sensor_status='offline'
  terminal.textContent=JSON.stringify(rows)
  pending=null;scan();assert.ok(pending);const r=await pending;await new Promise(resolve=>setTimeout(resolve,950));assert.ok(r.ok,JSON.stringify(r))
  assert.equal(packet.count,i+1);assert.equal(packet.mode,'Wokwi')
  console.log(packet.rows[1].level)
  assert.match(packet.rows[1].level,[/^LOW$/, /^(HIGH|CRITICAL)$/, /^DATA_UNAVAILABLE$/][i])
 }
 console.log('Bridge replay passed')
})().catch(e=>{console.error(e);process.exitCode=1})

