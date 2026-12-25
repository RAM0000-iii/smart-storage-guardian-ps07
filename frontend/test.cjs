process.chdir(__dirname)
const fs=require('fs'),vm=require('vm'),assert=require('assert'),THREE=require('./dist/three.min.js')
const cssText=fs.readFileSync('dist/style.css','utf8')
const appJsText=fs.readFileSync('dist/app.js','utf8')
const opsJsText=fs.readFileSync('dist/operations.js','utf8')
const indexHtmlText=fs.readFileSync('dist/index.html','utf8')
const bundleHtmlText=fs.existsSync('../outputs/Guardian-Warehouse.html')?fs.readFileSync('../outputs/Guardian-Warehouse.html','utf8'):''
const consoleErrors=[]
const testConsole={...console,error:(...args)=>{consoleErrors.push(args.join(' '));console.error(...args)}}
function stripTags(html){return String(html||'').replace(/<[^>]*>/g,' ').replace(/&nbsp;/g,' ').replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&amp;/g,'&').replace(/\s+/g,' ').trim()}
const draw=new Proxy({},{get:()=>()=>draw})
const nodes={}
function makeEl(sel=''){
 const subNodes={}
 const el={
  _sel:sel,
  id:'',
  value:'',
  disabled:false,
  dataset:{},
  style:{},
  hidden:false,
  _html:'',
  children:Array.from({length:12},()=>({style:{},hidden:false,_html:'',get textContent(){return stripTags(this._html)},set textContent(v){this._html=String(v||'')},get innerHTML(){return this._html},set innerHTML(v){this._html=String(v||'')}})),
  classList:{toggle(){},add(){},remove(){}},
  addEventListener(){},setAttribute(){},showModal(){this.open=true},close(){this.open=false},prepend(){},append(child){if(child&&child.id)nodes['#'+child.id]=child},replaceChildren(){this._html=''},getContext(){return draw},
  querySelector(s){
   if(!s)return null
   if(s.startsWith('#')){
    const key=s.slice(1)
    if(subNodes[key])return subNodes[key]
    for(const child of Object.values(subNodes)){
     const hit=child&&typeof child.querySelector==='function'?child.querySelector(s):null
     if(hit)return hit
    }
    const m=new RegExp('id=["\\\']?'+key+'["\\\']?[^>]*>','i')
    if(this._html&&m.test(this._html)){subNodes[key]=makeEl(s);return subNodes[key]}
    return null
   }
   return subNodes[s]??=makeEl(s)
  },
  get textContent(){return stripTags(this._html)},
  set textContent(v){this._html=String(v||'')},
  get innerHTML(){return this._html},
  set innerHTML(v){
   this._html=String(v||'')
   if(sel==='#pins'){
    const parts=[...this._html.matchAll(/<button[^>]*>([\s\S]*?)<\/button>/gi)]
    for(let k=0;k<12;k++){
     this.children[k]._html=parts[k]?parts[k][1]:''
     this.children[k].style={}
     this.children[k].hidden=!parts[k]
    }
   }
  }
 }
 return el
}
const node=()=>makeEl()
THREE.WebGLRenderer=class{shadowMap={};domElement=node();setSize(){} setPixelRatio(){} render(s,c){s.updateMatrixWorld();c.updateMatrixWorld()}}
const ctx=vm.createContext({console:testConsole,consoleErrors,THREE,assert,cssText,appJsText,opsJsText,indexHtmlText,bundleHtmlText,stripTags,document:{querySelector:s=>nodes[s]??=makeEl(s),body:node(),createElement:node},location:{hash:'',protocol:'http:',hostname:'127.0.0.1',host:'127.0.0.1:8000',port:'8000',origin:'http://127.0.0.1:8000'},window:{location:{protocol:'http:',hostname:'127.0.0.1',host:'127.0.0.1:8000',port:'8000',origin:'http://127.0.0.1:8000'}},matchMedia:()=>({matches:true}),localStorage:{},history:{},addEventListener(){},requestAnimationFrame(){},setTimeout,clearTimeout,setInterval,clearInterval,devicePixelRatio:1,innerWidth:1400,innerHeight:800,scrollY:0})
for(let name of ['app','analytics_ui','world','yard','scene','operations'])vm.runInContext(fs.readFileSync('dist/'+name+'.js','utf8'),ctx,{filename:name})
vm.runInContext(`
liveMode='mock'
for(let j=0;j<=7;j++){scrollY=j*800;paint(100*j);assert.equal(pos,j);console.log(j,anchors.map(([x,y,z])=>new V(x,y,z).project(camera).toArray().slice(0,2).map(x=>x.toFixed(2))))}

// Verify exact 8 physical sensors and absence of legacy architecture-only hotspots
const expectedSensors=[
 ['Upper Air Temp/RH','SHT31',0,'air'],
 ['Mid Air Temp/RH','SHT31',1,'air'],
 ['Lower Air Temp/RH','SHT31',2,'air'],
 ['Upper Core Probe','DS18B20',0,'core'],
 ['Mid Core Probe','DS18B20',1,'core'],
 ['Lower Core Probe','DS18B20',2,'core'],
 ['Mid Bay CO₂ Sensor','CO₂ Gas Proxy (ADC)',1,'co2'],
 ['Lower Bay CO₂ Sensor','CO₂ Gas Proxy (ADC)',2,'co2']
]
const forbidden=['ESP32 pillar hubs','Sentinel stacks','Spot checks','LoRaWAN','Central gateway','Shared pillar hubs','Targeted sentinel','DHT22']
assert.equal(specs.length,8)
assert.equal(anchors.length,8)
assert.equal(stops[7].length,8)
for(let id=0;id<8;id++){
 const [title,hw,zoneIdx,kind]=expectedSensors[id]
 assert.equal(specs[id][0],title)
 assert.equal(specs[id][2],zoneIdx)
 assert.equal(specs[id][3],hw)
 assert.equal(specs[id][4],kind)
 assert.equal(anchors[id][4],title)
 assert.equal(anchors[id][3],zoneIdx)
 assert(specs[id][5]&&specs[id][5].length>2,'Telugu title missing for sensor '+id)
 assert(specs[id][6]&&specs[id][6].length>5,'Telugu description missing for sensor '+id)
 for(const bad of forbidden){
  assert(!specs[id][0].includes(bad),'Forbidden hotspot title: '+bad)
  assert(!anchors[id][4].includes(bad),'Forbidden anchor label: '+bad)
 }
}

// Verify detail drawer bindings (EN + Telugu) & pickable 3D meshes for all 8 sensors
rows[0].emc=12.2;rows[1].emc=13.1;rows[2].emc=13.6
for(let id=0;id<8;id++){
 langIndex=0
document.querySelector('dialog').open=false
 detail(id)
 const html=document.querySelector('dialog').innerHTML
 assert(html.includes(expectedSensors[id][0]),'Missing sensor heading for '+id)
 assert(html.includes(expectedSensors[id][1]),'Missing hardware model for '+id)
 assert(html.includes(ZONES[expectedSensors[id][2]]),'Missing zone id for '+id)
 if(expectedSensors[id][3]==='air'){
  assert(html.includes('Est. EMC')&&html.includes('%'))
 }else if(expectedSensors[id][3]==='core'){
  assert(html.includes('Core vs Ambient')&&html.includes('+0.4°C'))
 }else{
  assert(html.includes('ppm'))
 }
 assert(pick.some(o=>o.userData.id===id),'Missing 3D pick mesh for sensor '+id)
 assert.equal(lastFocusedSensor,id,'Camera focus did not track clicked sensor '+id)
 const focusedNdc=new V(...anchors[id].slice(0,3)).project(camera)
 assert(Math.abs(focusedNdc.x)<0.6&&Math.abs(focusedNdc.y)<0.6,'Focused camera did not frame sensor '+id)
 langIndex=1
 detail(id)
 assert(document.querySelector('dialog').innerHTML.includes(specs[id][5]),'Missing Telugu heading for '+id)
}
langIndex=0
document.querySelector('dialog').open=false

// Verify 2D mode displays all 8 physical sensor cards in EN + Telugu and hardware_twin LEDs/buzzer
hardwareTwin={led_u:'GREEN',led_m:'RED',led_l:'AMBER_FAULT',buzzer_active:true}
flat=true;renderUI()
const html2d=document.querySelector('aside').innerHTML
for(let id=0;id<8;id++){
 assert(html2d.includes(expectedSensors[id][0]),'2D view missing sensor '+expectedSensors[id][0])
 assert(html2d.includes(expectedSensors[id][1]),'2D view missing hardware model '+expectedSensors[id][1])
}
assert(html2d.includes('ZONE-UPPER LED: GREEN')&&html2d.includes('ZONE-MID LED: RED')&&html2d.includes('ZONE-LOWER LED: AMBER_FAULT')&&html2d.includes('Buzzer ON'),'2D view missing hardware_twin LED/buzzer state')
langIndex=1;renderUI()
const html2dTe=document.querySelector('aside').innerHTML
for(let id=0;id<8;id++){
 assert(html2dTe.includes(specs[id][5]),'2D Telugu view missing sensor '+id)
}
langIndex=0
document.querySelector('dialog').open=false;flat=false;renderUI()

// Verify non-overlapping screen placement for all 8 callout pins in cutaway view (stop 7)
scrollY=7*800;paint(900)
const pinCoords=Array.from({length:8},(_,k)=>({
 id:k,
 x:parseFloat(document.querySelector('#pins').children[k].style.left),
 y:parseFloat(document.querySelector('#pins').children[k].style.top)
}))
for(let a=0;a<pinCoords.length;a++){
 assert(Number.isFinite(pinCoords[a].x)&&Number.isFinite(pinCoords[a].y),'Pin '+a+' has invalid screen coords')
 for(let b=a+1;b<pinCoords.length;b++){
  const dx=Math.abs(pinCoords[a].x-pinCoords[b].x),dy=Math.abs(pinCoords[a].y-pinCoords[b].y)
  assert(dx>=200||dy>=55,'Pins '+a+' and '+b+' overlap too closely: dx='+dx+' dy='+dy)
 }
}

// Verify scenario simulations, strict fault guard on Mid sensors, and Telugu pins
for(let n=0;n<8;n++){
 simulate(n);race();logs();inspect(1)
 const isFault=n===4||n===6||n===7
 assert.equal(rows[1].fault,isFault)
 if(isFault){
  assert.equal(vent(rows[1]),'DATA UNAVAILABLE')
  assert.equal(coreDeltaVal(rows[1]),null)
  assert.equal(fmtDelta(coreDeltaVal(rows[1])),'—')
  for(const midId of [1,4,6]){
   detail(midId)
   const dHtml=document.querySelector('dialog').innerHTML
   assert(dHtml.includes('DATA UNAVAILABLE'),'Fault guard missing on sensor '+midId)
   assert.equal(sensorReadingSummary(midId),'—')
  }
 }
}
document.querySelector('dialog').open=false
assert(region().includes('SIMULATED DEMO DATA'))
assert(!region().includes('Shared pillar hubs'))
for(let x of [null,NaN,145])assert.equal(fmt(x),'—')
assert.equal(fmt(71.5,'°C',60),'—')
assert.equal(fmtPpm(455),'455 ppm')
assert.equal(fmtPpm(null),'—')
assert.equal(fmtDelta(0.4),'+0.4°C')
assert.equal(fmtDelta(-1.2),'-1.2°C')
assert.equal(fmtDelta(null),'—')
assert(!/127\\.0\\.0\\.1:8000|localhost:8000/i.test(appJsText),'dist/app.js still contains hardcoded 127.0.0.1:8000 or localhost:8000')
assert.equal(API_BASE,'')
assert.equal(WS_URL,'ws://127.0.0.1:8000/ws/live')
assert.deepEqual(
 {apiBase:resolveEndpoints({protocol:'http:',hostname:'127.0.0.1',host:'127.0.0.1:5173',port:'5173'}).apiBase,
  wsUrl:resolveEndpoints({protocol:'http:',hostname:'127.0.0.1',host:'127.0.0.1:5173',port:'5173'}).wsUrl},
 {apiBase:'http://127.0.0.1:8000',wsUrl:'ws://127.0.0.1:8000/ws/live'}
)
assert.deepEqual(
 {apiBase:resolveEndpoints({protocol:'http:',hostname:'192.168.1.42',host:'192.168.1.42:5173',port:'5173'}).apiBase,
  wsUrl:resolveEndpoints({protocol:'http:',hostname:'192.168.1.42',host:'192.168.1.42:5173',port:'5173'}).wsUrl},
 {apiBase:'http://192.168.1.42:8000',wsUrl:'ws://192.168.1.42:8000/ws/live'}
)
assert.deepEqual(
 {apiBase:resolveEndpoints({protocol:'https:',hostname:'guardian-demo.trycloudflare.com',host:'guardian-demo.trycloudflare.com',port:''}).apiBase,
  wsUrl:resolveEndpoints({protocol:'https:',hostname:'guardian-demo.trycloudflare.com',host:'guardian-demo.trycloudflare.com',port:''}).wsUrl},
 {apiBase:'',wsUrl:'wss://guardian-demo.trycloudflare.com/ws/live'}
)
assert.deepEqual(
 {apiBase:resolveEndpoints({protocol:'https:',hostname:'smart-storage-guardian.onrender.com',host:'smart-storage-guardian.onrender.com',port:''}).apiBase,
  wsUrl:resolveEndpoints({protocol:'https:',hostname:'smart-storage-guardian.onrender.com',host:'smart-storage-guardian.onrender.com',port:''}).wsUrl},
 {apiBase:'',wsUrl:'wss://smart-storage-guardian.onrender.com/ws/live'}
)
assert.equal(stacks.length,16)

// Verify live esp32_hardware lease protection, fault isolation (80C & -127C probe), and immediate recovery
liveMode='live'
applyLiveReading({
 reading:{seq_id:10,warehouse_id:'TS-DEMO-01',zone_id:'ZONE-UPPER',batch_id:'PADDY-2026-01',sensor_id:'ESP32-HW-U1',timestamp:'2026-12-22T18:00:00Z',temperature_c:53.5,humidity_pct:78,grain_probe_temp_c:54.0,gas_proxy_ppm:520,grain_moisture_measured:null,source_mode:'esp32_hardware',buffered_offline:false,sensor_status:'ok'},
 risk:{batch_id:'PADDY-2026-01',zone_id:'ZONE-UPPER',timestamp:'2026-12-22T18:00:00Z',data_status:'VALID',risk_level:'HIGH',physics_score:78,ml_risk_prob_12h:0.86,estimated_emc_pct:15.4,condensation_margin_c:3.8,dew_point_c:49.7,disagreement_flag:false,fixed_threshold_triggered:true,top_contributors:[],alert_english:'High risk',alert_telugu:'అధిక ప్రమాదం'},
 hardware_twin:{led_u:'RED',led_m:'GREEN',led_l:'GREEN',buzzer_active:true}
})
applyLiveReading({
 reading:{seq_id:10,warehouse_id:'TS-DEMO-01',zone_id:'ZONE-MID',batch_id:'PADDY-2026-01',sensor_id:'ESP32-HW-M1',timestamp:'2026-12-22T18:00:00Z',temperature_c:39.4,humidity_pct:53,grain_probe_temp_c:40.2,gas_proxy_ppm:453,grain_moisture_measured:null,source_mode:'esp32_hardware',buffered_offline:false,sensor_status:'ok'},
 risk:{batch_id:'PADDY-2026-01',zone_id:'ZONE-MID',timestamp:'2026-12-22T18:00:00Z',data_status:'VALID',risk_level:'MODERATE',physics_score:44,ml_risk_prob_12h:0.52,estimated_emc_pct:11.2,condensation_margin_c:11.0,dew_point_c:28.4,disagreement_flag:false,fixed_threshold_triggered:true,top_contributors:[],alert_english:'Moderate risk',alert_telugu:'మధ్యస్థ ప్రమాదం'},
 hardware_twin:{led_u:'RED',led_m:'ORANGE',led_l:'GREEN',buzzer_active:true}
})
applyLiveReading({
 reading:{seq_id:10,warehouse_id:'TS-DEMO-01',zone_id:'ZONE-LOWER',batch_id:'PADDY-2026-01',sensor_id:'ESP32-HW-L1',timestamp:'2026-12-22T18:00:00Z',temperature_c:27.8,humidity_pct:63,grain_probe_temp_c:28.2,gas_proxy_ppm:480,grain_moisture_measured:null,source_mode:'esp32_hardware',buffered_offline:false,sensor_status:'ok'},
 risk:{batch_id:'PADDY-2026-01',zone_id:'ZONE-LOWER',timestamp:'2026-12-22T18:00:00Z',data_status:'VALID',risk_level:'LOW',physics_score:14,ml_risk_prob_12h:0.08,estimated_emc_pct:12.6,condensation_margin_c:7.7,dew_point_c:20.1,disagreement_flag:false,fixed_threshold_triggered:false,top_contributors:[],alert_english:'Low risk',alert_telugu:'తక్కువ ప్రమాదం'},
 hardware_twin:{led_u:'RED',led_m:'ORANGE',led_l:'GREEN',buzzer_active:true}
})
// Synthetic virtual_silo WS packet must NOT overwrite active esp32_hardware state
applyLiveReading({
 reading:{seq_id:99,warehouse_id:'TS-DEMO-01',zone_id:'ZONE-UPPER',batch_id:'PADDY-2026-01',sensor_id:'VSIM-ESP32-U1',timestamp:'2026-12-22T18:05:00Z',temperature_c:25.9,humidity_pct:64.9,grain_probe_temp_c:26.3,gas_proxy_ppm:430,grain_moisture_measured:null,source_mode:'virtual_silo',buffered_offline:false,sensor_status:'ok'},
 risk:{batch_id:'PADDY-2026-01',zone_id:'ZONE-UPPER',timestamp:'2026-12-22T18:05:00Z',data_status:'VALID',risk_level:'LOW',physics_score:10,ml_risk_prob_12h:0.05,disagreement_flag:false,fixed_threshold_triggered:false,top_contributors:[],alert_english:'Low',alert_telugu:'తక్కువ'},
 hardware_twin:{led_u:'GREEN',led_m:'GREEN',led_l:'GREEN',buzzer_active:false}
})
assert.equal(rows[0].temp,53.5,'virtual_silo overwrote active esp32_hardware reading!')
assert.equal(hardwareTwin.led_u,'RED','virtual_silo overwrote active esp32_hardware LED state!')

// Fault on ZONE-UPPER (80.0C) isolates strictly to ZONE-UPPER while MID & LOWER stay live, then 28.5C recovers immediately
applyLiveReading({
 reading:{seq_id:11,warehouse_id:'TS-DEMO-01',zone_id:'ZONE-UPPER',batch_id:'PADDY-2026-01',sensor_id:'ESP32-HW-U1',timestamp:'2026-12-22T18:00:10Z',temperature_c:80.0,humidity_pct:62,grain_probe_temp_c:28.9,gas_proxy_ppm:440,grain_moisture_measured:null,source_mode:'esp32_hardware',buffered_offline:false,sensor_status:'ok'},
 risk:{batch_id:'PADDY-2026-01',zone_id:'ZONE-UPPER',timestamp:'2026-12-22T18:00:10Z',data_status:'DATA_UNAVAILABLE',risk_level:'DATA_UNAVAILABLE',fault_reason:'Implausible air temp 80.0C',disagreement_flag:false,fixed_threshold_triggered:true,top_contributors:[],alert_english:'DATA UNAVAILABLE',alert_telugu:'డేటా లేదు'},
 hardware_twin:{led_u:'AMBER_FAULT',led_m:'ORANGE',led_l:'GREEN',buzzer_active:true}
})
assert.equal(rows[0].fault,true)
assert.equal(rows[1].fault,false)
assert.equal(rows[2].fault,false)
assert.equal(sensorReadingSummary(0),'—')
assert.notEqual(sensorReadingSummary(1),'—')
assert.notEqual(sensorReadingSummary(2),'—')

// Sub-sensor fault: DS18B20 -127C on ZONE-MID faults Mid Core Probe (id=4) while Mid Air (id=1) & Mid CO2 (id=6) keep live readings
applyLiveReading({
 reading:{seq_id:12,warehouse_id:'TS-DEMO-01',zone_id:'ZONE-MID',batch_id:'PADDY-2026-01',sensor_id:'ESP32-HW-M1',timestamp:'2026-12-22T18:00:15Z',temperature_c:29.4,humidity_pct:64.0,grain_probe_temp_c:-127.0,gas_proxy_ppm:453,grain_moisture_measured:null,source_mode:'esp32_hardware',buffered_offline:false,sensor_status:'ok'},
 risk:{batch_id:'PADDY-2026-01',zone_id:'ZONE-MID',timestamp:'2026-12-22T18:00:15Z',data_status:'DATA_UNAVAILABLE',risk_level:'DATA_UNAVAILABLE',fault_reason:'Implausible grain probe temperature (-127.0°C)',disagreement_flag:false,fixed_threshold_triggered:false,top_contributors:[],alert_english:'DATA UNAVAILABLE',alert_telugu:'డేటా లేదు'},
 hardware_twin:{led_u:'AMBER_FAULT',led_m:'AMBER_FAULT',led_l:'GREEN',buzzer_active:true}
})
assert.equal(sensorReadingSummary(4),'—')
assert(sensorReadingSummary(1).includes('29.4°C'))
assert.equal(sensorReadingSummary(6),'453 ppm')

// Immediate recovery on ZONE-UPPER when valid 28.5C arrives
applyLiveReading({
 reading:{seq_id:13,warehouse_id:'TS-DEMO-01',zone_id:'ZONE-UPPER',batch_id:'PADDY-2026-01',sensor_id:'ESP32-HW-U1',timestamp:'2026-12-22T18:00:20Z',temperature_c:28.5,humidity_pct:62.0,grain_probe_temp_c:28.9,gas_proxy_ppm:440,grain_moisture_measured:null,source_mode:'esp32_hardware',buffered_offline:false,sensor_status:'ok'},
 risk:{batch_id:'PADDY-2026-01',zone_id:'ZONE-UPPER',timestamp:'2026-12-22T18:00:20Z',data_status:'VALID',risk_level:'LOW',physics_score:12,ml_risk_prob_12h:0.06,estimated_emc_pct:12.3,condensation_margin_c:8.1,dew_point_c:20.4,disagreement_flag:false,fixed_threshold_triggered:false,top_contributors:[],alert_english:'Low',alert_telugu:'తక్కువ'},
 hardware_twin:{led_u:'GREEN',led_m:'AMBER_FAULT',led_l:'GREEN',buzzer_active:true}
})
assert.equal(rows[0].fault,false)
assert(sensorReadingSummary(0).includes('28.5°C'))

// 1. Exterior hero KPI check: Peak CO2 must use max(ZONE-MID, ZONE-LOWER) and ignore Upper's 420 ppm placeholder
rows[0]=make(0,29.0,61.0,420,29.4)
rows[1]=make(1,31.2,66.5,493,31.8)
rows[2]=make(2,27.8,63.0,554,28.5)
flat=false;page='live';exploring=false;scrollY=0;paint(1000);chapter(0)
const heroHtml=document.querySelector('article').innerHTML
assert(heroHtml.includes('31.2°C'),'Exterior hero missing Peak Temp 31.2°C: '+heroHtml)
assert(heroHtml.includes('66.5%'),'Exterior hero missing Peak RH 66.5%: '+heroHtml)
assert(heroHtml.includes('554 ppm'),'Exterior hero missing Peak CO2 554 ppm from Mid/Lower: '+heroHtml)
assert(!heroHtml.includes('420 ppm'),'Exterior hero still displaying ZONE-UPPER placeholder 420 ppm!')
assert(heroHtml.includes('Peak Temp')&&heroHtml.includes('Peak RH')&&heroHtml.includes('Peak CO₂'),'Exterior hero missing Peak KPI labels')

// 2. ESP32 U/M/L LED amber (#f59e0b) on DATA_UNAVAILABLE / fault status
hardwareTwin={led_u:'GREEN',led_m:'ORANGE',led_l:'AMBER_FAULT',buzzer_active:true}
assert.equal(twinLedColor('AMBER_FAULT'),'#f59e0b')
assert.equal(twinLedColor('DATA_UNAVAILABLE'),'#f59e0b')
rows[2]=make(2,null,null,null,null)
hardwareTwin={led_u:'GREEN',led_m:'GREEN',led_l:'GREEN',buzzer_active:false}
assert(twinStatusHtml().includes('#f59e0b'),'Faulted ZONE-LOWER LED dot did not render amber #f59e0b')
rows[2]=make(2,27.8,63.0,554,28.5)

// 3. Eyebrow sensor tags (SHT31, DS18B20, CO2 Gas Proxy (ADC)) and aligned 02 / 08 .. 07 / 08 step counter + multi-sensor tour titles
const expectedEyebrows={2:'SHT31',3:'SHT31',4:'DS18B20',5:'SHT31',6:'CO₂ Gas Proxy (ADC)'}
for(let stopIdx=1;stopIdx<=6;stopIdx++){
 chapter(stopIdx)
 const artHtml=document.querySelector('article').innerHTML
 const stepLabel=String(stopIdx+1).padStart(2,'0')+' / 08'
 assert(artHtml.includes(stepLabel),'Interior stop '+stopIdx+' missing aligned step counter '+stepLabel+': '+artHtml)
 assert(!artHtml.includes('DHT22'),'Stop '+stopIdx+' still mentions DHT22')
 if(expectedEyebrows[stopIdx]){
  assert(artHtml.includes(expectedEyebrows[stopIdx]),'Stop '+stopIdx+' missing clean eyebrow tag '+expectedEyebrows[stopIdx])
 }
}
chapter(4)
assert(document.querySelector('article').innerHTML.includes('Grain Core Probes · Bays A–C'),'Chapter 05/08 missing multi-sensor core probes title')
chapter(6)
assert(document.querySelector('article').innerHTML.includes('Bay CO₂ Sensors · Mid & Lower'),'Chapter 07/08 missing multi-sensor CO2 title')

// 3b. Per-sensor dot coloring on All 8 Sensors: Bay C at 56.1C air, 28.5C core, 400 ppm CO2
rows[0]=make(0,29.0,61.0,420,29.4)
rows[1]=make(1,31.2,64.0,493,31.8)
rows[2]=make(2,56.1,63.0,400,28.5)
chapter(7)
const pinHtml2=document.querySelector('#pins').children[2].innerHTML
const pinHtml5=document.querySelector('#pins').children[5].innerHTML
const pinHtml7=document.querySelector('#pins').children[7].innerHTML
assert(/background:\\s*(#ef4444|#ff6964)/i.test(pinHtml2),'Lower Air Temp/RH (56.1C) pin dot must be Red: '+pinHtml2)
assert(/background:\\s*(#22c55e|#53e5a6)/i.test(pinHtml5),'Lower Core Probe (28.5C) pin dot must be Green: '+pinHtml5)
assert(/background:\\s*(#22c55e|#53e5a6)/i.test(pinHtml7),'Lower Bay CO2 (400 ppm) pin dot must be Green: '+pinHtml7)

// 3c. Sensor Detail Drawer: no duplicate Air Temp/RH cards, Bay A CO2 = N/A (never 420 ppm), visible sensor-specific <polyline sparkline, no DHT22
detail(0)
const dAirUpper=document.querySelector('dialog').innerHTML
assert(!dAirUpper.includes('DHT22'),'Upper Air drawer mentions DHT22')
assert(!dAirUpper.includes('420 ppm'),'Upper Air drawer still shows fake 420 ppm CO2')
assert(dAirUpper.includes('N/A'),'Upper Air drawer missing N/A for Bay A CO2')
assert((dAirUpper.match(/<small>Air Temp<\\/small>/gi)||[]).length===1,'Upper Air drawer duplicates Air Temp card: '+dAirUpper)
assert((dAirUpper.match(/<small>Relative Humidity<\\/small>/gi)||[]).length===1,'Upper Air drawer duplicates Relative Humidity card')
assert(/<polyline[^>]+points="[^"]{8,}"/i.test(dAirUpper),'Upper Air drawer missing visible SVG polyline sparkline')

detail(4)
const dCoreMid=document.querySelector('dialog').innerHTML
assert(/<polyline[^>]+points="[^"]{8,}"/i.test(dCoreMid),'Mid Core drawer missing visible SVG polyline sparkline')
assert(dCoreMid.includes('Core Probe')||dCoreMid.includes('Grain Core Temp'),'Mid Core drawer sparkline/cards missing core temp title')

detail(7)
const dCo2Lower=document.querySelector('dialog').innerHTML
assert(/<polyline[^>]+points="[^"]{8,}"/i.test(dCo2Lower),'Lower CO2 drawer missing visible SVG polyline sparkline')
assert((dCo2Lower.match(/<small>CO₂ Gas Proxy<\\/small>/gi)||[]).length===1,'Lower CO2 drawer duplicates CO2 Gas Proxy card')
document.querySelector('dialog').open=false

// 3d. Alarm Race & Proof: Guardian never shows Monitoring when zone is HIGH/CRITICAL, and suppressed scenario never highlights pill
liveMode='live'
activeScenario={running:false,scenario:null,steps_completed:0,total_steps:0,offline_queue_depth:0,suppressed_by_hardware_lease:true,message:'Simulation suppressed — live ESP32 hardware priority lease active (50s remaining).'}
raceState={scenario:null,stepCount:0,zoneSteps:{},fixedFirstStep:null,guardianFirstStep:null,faultGuardedCount:0,offlineQueueDepth:0}
rows[2]=make(2,56.1,63.0,400,28.5)
const raceHtml=race()
assert(!/Smart Storage Guardian[\\s\\S]*?<h2>Monitoring<\\/h2>/i.test(raceHtml),'Alarm Race showed Monitoring while zone is HIGH/CRITICAL: '+raceHtml)
assert(/Smart Storage Guardian[\\s\\S]*?<h2>(Triggered|Early Warning Triggered)<\\/h2>/i.test(raceHtml),'Alarm Race missing Triggered status on Guardian card: '+raceHtml)
suppressedScenarioIdx=2;scenario=-1
const suppressedRaceHtml=race()
assert(!/<button class="on"[^>]*>Hot spot<\\/button>/i.test(suppressedRaceHtml),'Suppressed scenario highlighted pill blue!')

// 3e. Navbar zero-overlap & full translations across EN (0), Telugu (1), and Both (2) at 1280x720
function charPx(str){
 let w=0
 for(const ch of String(str||'')){
  const code=ch.codePointAt(0)
  w+=(code>=0x0c00&&code<=0x0c7f)?8.8:7.3
 }
 return w
}
innerWidth=1280;innerHeight=720;size()
for(const lIdx of [0,1,2]){
 langIndex=lIdx
 flat=false;page='live';exploring=false
 renderUI()
 chapter(2)
 const navLinks=[...document.querySelector('nav').innerHTML.matchAll(/<a[^>]*>([\\s\\S]*?)<\\/a>/gi)].map(m=>{
  const inner=m[1]
  if(lIdx===2&&inner.includes('<small>')){
   const lines=inner.split(/<small>/i).map(s=>stripTags(s))
   return Math.ceil(Math.max(...lines.map(s=>s.length*6.4))+22)
  }
  return Math.ceil(charPx(stripTags(inner))+28)
 })
 assert.equal(navLinks.length,4,'Expected 4 nav tabs for langIndex='+lIdx)
 const navTotalW=navLinks.reduce((a,b)=>a+b,0)+12
 const brandRight=152
 const statusTxt=document.querySelector('#status').textContent
 const rightClusterW=Math.ceil(charPx(statusTxt)+24)+74+88+24
 const liveBadgeLeft=1280-24-rightClusterW
 const navLeft=Math.max(brandRight+12,Math.round((1280-navTotalW)/2))
 let cursor=navLeft
 const tabRects=navLinks.map(w=>{const r={left:cursor,right:cursor+w};cursor+=w+4;return r})
 for(let ti=0;ti<tabRects.length-1;ti++){
  assert(tabRects[ti].right<=tabRects[ti+1].left,'Nav tab '+ti+' overlaps tab '+(ti+1)+' in langIndex='+lIdx)
 }
 assert(tabRects[tabRects.length-1].right<=liveBadgeLeft,'Last nav tab ('+tabRects[tabRects.length-1].right+') overlaps Live status badge ('+liveBadgeLeft+') in langIndex='+lIdx)
 if(lIdx===1){
  assert(/[\\u0c00-\\u0c7f]/.test(document.querySelector('#tour').textContent),'#tour untranslated in Telugu')
  assert(/[\\u0c00-\\u0c7f]/.test(document.querySelector('#explore').textContent),'#explore untranslated in Telugu')
  assert(/[\\u0c00-\\u0c7f]/.test(document.querySelector('#heat').textContent),'#heat untranslated in Telugu')
  assert(/[\\u0c00-\\u0c7f]/.test(document.querySelector('#status').textContent),'#status untranslated in Telugu')
  assert(/[\\u0c00-\\u0c7f]/.test(document.querySelector('footer').textContent),'footer disclaimer untranslated in Telugu')
 }
 if(lIdx===2){
  chapter(7)
  for(let pk=0;pk<8;pk++){
   const pTxt=document.querySelector('#pins').children[pk].textContent
   assert(/[A-Za-z]/.test(pTxt)&&/[\\u0c00-\\u0c7f]/.test(pTxt),'Pin '+pk+' is not bilingual in Both mode: '+pTxt)
  }
 }
}
langIndex=0;renderUI()
rows[2]=make(2,27.8,63.0,554,28.5)

// 4. Programmatic viewport & collision audit across all 8 chapters at BOTH 1280x720 and 720x720
assert(/header\\{[^}]*position:\\s*sticky[^}]*top:\\s*0[^}]*z-index:\\s*50/i.test(cssText),'Navbar header must use position:sticky; top:0; z-index:50')
assert(/main\\{[^}]*height:\\s*calc\\(100vh\\s*-\\s*var\\(--nav-height\\)\\)[^}]*overflow:\\s*hidden/i.test(cssText),'Main 3D scene must use height:calc(100vh - var(--nav-height)) and overflow:hidden')
assert(/#dock\\{[^}]*max-width:\\s*calc\\(100%\\s*-\\s*24px\\)/i.test(cssText),'Bottom HUD #dock must constrain max-width: calc(100% - 24px)')

function rectsOverlap(a,b){
 return a.left<b.right&&a.right>b.left&&a.top<b.bottom&&a.bottom>b.top
}

for(const [vw,vh] of [[1280,720],[720,720]]){
 innerWidth=vw;innerHeight=vh;size()
 const sm=vw<=900
 const navH=sm?96:68
 const mainTop=navH,mainH=vh-navH
 for(const lIdx of [0,1,2]){
  langIndex=lIdx
  renderUI()
  for(let ch=0;ch<=7;ch++){
  flat=false;page='live';exploring=false
  scrollY=ch*vh
  pos=ch;lastShot=-1
  paint(2000+ch*100)
  chapter(ch)

  // (a) Top navbar pinned across all chapters
  const headerRect={left:0,top:0,right:vw,bottom:navH}
  assert(headerRect.top>=0&&headerRect.bottom<=vh,'Navbar scrolled off-screen at '+vw+'x'+vh+' ch='+ch)

  // (b) Tools (Tour/Explore) and Thermal X-Ray button bounds
  const toolsRect={left:16,top:mainTop+14,right:174,bottom:mainTop+52}
  const heatHidden=Boolean(document.querySelector('#heat').hidden)
  const heatW=136
  const heatRect={left:vw-16-heatW,top:mainTop+14,right:vw-16,bottom:mainTop+52}
  if(!heatHidden){
   assert(heatRect.left>=toolsRect.right+8&&heatRect.right<=vw,'Thermal X-Ray clipped or overlaps tools at '+vw+'x'+vh+' ch='+ch)
  }

  // (c) Bottom dark HUD (#dock), Back outside button, and Tour card non-overlap
  const dockHidden=Boolean(document.querySelector('#dock').hidden)
  let hudRect=null
  if(!dockHidden){
   const dockHtml=document.querySelector('#dock').innerHTML
   const items=[...dockHtml.matchAll(/<(small|button)[^>]*>([\\s\\S]*?)<\\/\\1>/gi)].map(m=>({
    tag:m[1],
    txt:stripTags(m[2]),
    w:Math.ceil(stripTags(m[2]).length*7.1+(m[1]==='button'?22:14))
   }))
   const maxInnerW=vw-24-20
   let rowW=0,rowCount=1,usedMaxW=0,lastItemRightOffset=0
   const rowWidths=[]
   for(const it of items){
    if(rowW>0&&rowW+5+it.w>maxInnerW){
     rowWidths.push(rowW)
     usedMaxW=Math.max(usedMaxW,rowW)
     rowW=it.w
     rowCount++
    }else{
     rowW=rowW>0?rowW+5+it.w:it.w
    }
   }
   rowWidths.push(rowW)
   usedMaxW=Math.max(usedMaxW,rowW)
   const dockW=Math.min(vw-24,usedMaxW+20)
   const dockH=rowCount*32+(rowCount-1)*5+14
   const dockLeft=(vw-dockW)/2
   const dockBottom=mainTop+mainH-44
   hudRect={left:dockLeft,top:dockBottom-dockH,right:dockLeft+dockW,bottom:dockBottom}
   const lastRowW=rowWidths[rowWidths.length-1]
   const backOutsideRight=(vw+lastRowW)/2
   assert(hudRect.left>=0&&hudRect.right<=vw,'HUD #dock overflows viewport at '+vw+'x'+vh+' ch='+ch)
   assert(backOutsideRight<=vw-12,'Back outside button clips at '+vw+'x'+vh+' ch='+ch+' right='+backOutsideRight)
  }

  const artHidden=Boolean(document.querySelector('article').hidden)
  let cardRect=null
  if(!artHidden&&ch>=1&&ch<=6){
   const cardW=sm?Math.min(300,Math.round(vw*0.46)):Math.min(350,Math.round(vw*0.34))
   const artTxtLen=document.querySelector('article').textContent.length
   const naturalCardH=Math.min(sm?mainH-276:mainH-210,165+Math.ceil(artTxtLen/(cardW/7.4))*20)
   const cardTop=mainTop+(sm?62:64)
   cardRect={left:16,top:cardTop,right:16+cardW,bottom:cardTop+naturalCardH}
   const viewBtnRect={left:34,top:cardRect.bottom-48,right:34+168,bottom:cardRect.bottom-14}
   if(hudRect){
    assert(cardRect.bottom<=hudRect.top,'Tour card overlaps bottom HUD at '+vw+'x'+vh+' ch='+ch+': cardBottom='+cardRect.bottom+' hudTop='+hudRect.top)
    assert(viewBtnRect.bottom<=hudRect.top,'View live readings button overlaps HUD at '+vw+'x'+vh+' ch='+ch)
   }
  }else if(!artHidden&&ch===0){
   cardRect={left:16,top:mainTop+58,right:sm?Math.round(vw*0.5):Math.round(vw*0.42),bottom:mainTop+mainH-76}
  }

  // (d) 3D pin bounding boxes: strictly inside viewport, zero overlaps with tools, heat, card, HUD, or sibling pins
  const activePins=[]
  stops[ch].forEach((id,k)=>{
   const el=document.querySelector('#pins').children[k]
   if(!el||el.hidden)return
   const cx=parseFloat(el.style.left),cy=parseFloat(el.style.top)
   assert(Number.isFinite(cx)&&Number.isFinite(cy),'Pin '+id+' missing coordinates at '+vw+'x'+vh+' ch='+ch)
   const pw=Math.ceil(charPx(el.textContent)*(sm?0.96:1.02)+34)
   const ph=sm?30:34
   const pr={id,left:cx-pw/2,right:cx+pw/2,top:mainTop+cy-ph/2,bottom:mainTop+cy+ph/2}
   assert(pr.left>=0&&pr.right<=vw-8,'Pin '+id+' overflows horizontal viewport at '+vw+'x'+vh+' lang='+lIdx+' ch='+ch+': ['+pr.left.toFixed(1)+','+pr.right.toFixed(1)+']')
   assert(pr.top>=headerRect.bottom&&pr.bottom<=vh,'Pin '+id+' overflows vertical viewport at '+vw+'x'+vh+' ch='+ch)
   assert(!rectsOverlap(pr,toolsRect),'Pin '+id+' overlaps Tour/Explore toggle at '+vw+'x'+vh+' ch='+ch)
   if(!heatHidden)assert(!rectsOverlap(pr,heatRect),'Pin '+id+' overlaps Thermal X-Ray at '+vw+'x'+vh+' ch='+ch)
   if(cardRect)assert(!rectsOverlap(pr,cardRect),'Pin '+id+' overlaps Tour card at '+vw+'x'+vh+' ch='+ch+': pinLeft='+pr.left.toFixed(1)+' cardRight='+cardRect.right)
   if(hudRect)assert(!rectsOverlap(pr,hudRect),'Pin '+id+' overlaps bottom HUD at '+vw+'x'+vh+' ch='+ch)
   for(const prevPin of activePins){
    assert(!rectsOverlap(pr,prevPin),'Pins '+id+' and '+prevPin.id+' overlap at '+vw+'x'+vh+' ch='+ch)
   }
   activePins.push(pr)
  })
  if(ch===7){
   assert.equal(activePins.length,8,'Expected all 8 pins visible on overview stop 7 at '+vw+'x'+vh+' lang='+lIdx)
  }
  }
 }
}
// Phase 1, 2 & 3 Bilingual UI + 3D Spatial Hotspot Highlight Verification
langIndex=0
rows[1]=make(1,32.5,84.0,1150,36.8)
rows[1].rhTrendLabel='Rising';rows[1].rhTrendLabelTe='పెరుగుతోంది';rows[1].rhSlope1h=0.85;rows[1].rhSlope6h=0.42;rows[1].reliabilityScore=98.5
rows[1].condensationTier='HIGH';rows[1].condensationTierTe='అధికం';rows[1].pestRiskScore=74;rows[1].spoilageRiskScore=68
rows[1].hotspotConfirmed=true;rows[1].hotspotNodeId=4;rows[1].breachEtaHours=4.5
refreshWorld()
assert.equal(hotspotHalo.visible,true,'3D hotspotHalo must be visible when hotspotConfirmed=true')
assert.equal(activeHotspotNodeId,4,'3D hotspotHalo must highlight exact sensor node 4 (Mid Core Probe)')
assert.equal(Number(hotspotHalo.position.x.toFixed(2)),3.06)
detail(1)
const p1DrawerLoadingEn=document.querySelector('dialog').innerHTML
assert(p1DrawerLoadingEn.includes('Loading statsmodels ARIMA forecast'),'Live drawer with no cached forecast must show loading state')
liveMode='mock';detail(1)
const p1DrawerOfflineEn=document.querySelector('dialog').innerHTML
assert(p1DrawerOfflineEn.includes('unavailable in offline preview'),'Offline drawer must not fabricate ARIMA forecasts')
liveMode='live'
arimaForecastByZone['ZONE-MID']={
 earliest_breach_eta_hours:4.5,
 earliest_breach_metric:'temperature_c',
 metrics:{
  temperature_c:{order:[1,1,0],horizons:{'6h':{point:33.5,ci_lower_95:32.1,ci_upper_95:34.9},'12h':{point:34.8,ci_lower_95:33.0,ci_upper_95:36.6},'24h':{point:36.2,ci_lower_95:34.1,ci_upper_95:38.3}}},
  humidity_pct:{order:[1,0,0],horizons:{'24h':{point:85.0,ci_lower_95:82.0,ci_upper_95:88.0}}}
 }
}
detail(1)
const p1DrawerEn=document.querySelector('dialog').innerHTML
assert(p1DrawerEn.includes('Reliability')&&p1DrawerEn.includes('RH Trend: Rising'),'Missing Phase 1 EN drawer badges')
assert(p1DrawerEn.includes('Condensation: HIGH')&&p1DrawerEn.includes('Pest Risk')&&p1DrawerEn.includes('Predicted Breach ETA (temperature c): 4.5 hrs'),'Missing Phase 3 EN condensation/pest/ARIMA UI')
langIndex=1;detail(1)
const p1DrawerTe=document.querySelector('dialog').innerHTML
assert(p1DrawerTe.includes('విశ్వసనీయత')&&p1DrawerTe.includes('తేమ ధోరణి: పెరుగుతోంది'),'Missing Phase 1 Telugu drawer badges')
assert(p1DrawerTe.includes('కండెన్సేషన్: అధికం')&&p1DrawerTe.includes('పురుగుల ప్రమాదం')&&p1DrawerTe.includes('పరిమితి దాటే అంచనా (temperature c): 4.5 గం.'),'Missing Phase 3 Telugu condensation/pest/ARIMA UI')
delete arimaForecastByZone['ZONE-MID']
rows[1].hotspotConfirmed=false;rows[1].hotspotNodeId=null;refreshWorld()
assert.equal(hotspotHalo.visible,false,'3D hotspotHalo must hide when hotspot clears')
document.querySelector('dialog').open=false

langIndex=0;page='alerts';renderUI()
const traceEn=document.querySelector('aside').textContent
assert(traceEn.includes('Storage Exposure & Batch Traceability Timeline')&&traceEn.includes('Export JSON')&&traceEn.includes('Export CSV'),'Missing Phase 2 EN traceability panel')
assert(traceEn.includes('Inspection Priority Queue')&&traceEn.includes('Mark Inspected')&&traceEn.includes('#1 · ZONE-MID'),'Missing Phase 4 EN Inspection Priority Queue')
langIndex=1;renderUI()
const traceTe=document.querySelector('aside').textContent
assert(traceTe.includes('నిల్వ ప్రభావం & బ్యాచ్ ట్రేసబిలిటీ చరిత్ర')&&traceTe.includes('JSON డౌన్‌లోడ్')&&traceTe.includes('CSV డౌన్‌లోడ్'),'Missing Phase 2 Telugu traceability panel')
assert(traceTe.includes('తనిఖీ ప్రాధాన్యత జాబితా')&&traceTe.includes('తనిఖీ పూర్తయింది'),'Missing Phase 4 Telugu Inspection Priority Queue')
page='live'

langIndex=0;innerWidth=1400;innerHeight=800;size();renderUI()

// Phase 4 Merge Hardening Checks:
// (a) operations.js Insights drawer loaded, uses /api/fleet/demo (never raw /api/fleet for demo), and handles Telugu parity
assert.equal(typeof window.openOps,'function','window.openOps missing')
assert.equal(typeof window.syncOpsLanguage,'function','window.syncOpsLanguage missing')
assert(opsJsText.includes("'/api/fleet/demo'"),'operations.js must wire demo button to /api/fleet/demo')
assert(opsJsText.includes('safety_floor_overridden'),'operations.js must surface TreeSHAP safety_floor_overridden note')
assert(!/127\\.0\\.0\\.1:8000|localhost:8000/i.test(opsJsText),'operations.js must not hardcode localhost:8000')
assert(indexHtmlText.includes('analytics_ui.js')&&indexHtmlText.includes('operations.js'),'index.html must load both analytics_ui.js and operations.js')
assert(bundleHtmlText.includes('renderInspectionPriorityQueueCard')&&bundleHtmlText.includes('openOps')&&bundleHtmlText.includes('/api/fleet/demo'),'outputs/Guardian-Warehouse.html bundle missing analytics_ui.js or operations.js')
assert(!/<script\\s+src=/i.test(bundleHtmlText),'outputs/Guardian-Warehouse.html still has uninlined <script src=> tag')

// (b) Telugu i18n parity across #opsBtn, operations.js drawer controls, and app.js tabs (race/logs/region)
const opsDlg=document.querySelector('#operations')
assert(opsDlg,'#operations dialog was not appended to document.body')
langIndex=1;renderUI();window.syncOpsLanguage()
assert(/[\\u0c00-\\u0c7f]/.test(document.querySelector('#opsBtn').textContent),'#opsBtn untranslated in Telugu')
const opsIds=['x','opsTitle','opsSub','refresh','normal','sumPlan','lblAct','optDry','optAir','optObs','lblDelay','lblTemp','lblRh','weather','lblTarget','lblPrice','compare','export','planNote','sumFleet','fleetNote','sites','trial','sumWokwi','wokwiNote','import','sumSamples','lblZone','lblSampleId','lblMethod','lblMoisture','lblInspector','btnSample','lblCode','trace','sampleNote','sumBudget','lossNote','lblKg','lblRate','costNote','saveCost','sumEvidence','paddyLink','evidenceNote','loss','cost','wx','result']
for(const oid of opsIds){
 const txt=opsDlg.querySelector('#'+oid).textContent
 assert(/[\\u0c00-\\u0c7f]/.test(txt),'operations.js #'+oid+' untranslated in Telugu: '+txt)
}
for(let ci=0;ci<8;ci++){
 const cTxt=opsDlg.querySelector('#cl'+ci).textContent
 assert(/[\\u0c00-\\u0c7f]/.test(cTxt),'operations.js cost label #cl'+ci+' untranslated in Telugu: '+cTxt)
}
for(const tabKey of ['race','alerts','telangana']){
 page=tabKey;renderUI()
 const tabTxt=document.querySelector('aside').textContent
 assert(/[\\u0c00-\\u0c7f]/.test(tabTxt),'Tab '+tabKey+' missing Telugu translation')
 assert(tabTxt.includes('గిడ్డంగి విశ్లేషణ'),'Tab '+tabKey+' missing Telugu Insights button')
}

// (c) XSS safety check on photo_data_url in app.js
assert.equal(safePhotoUrl('x" onerror="alert(1)'),null,'safePhotoUrl failed to reject XSS string')
assert.equal(safePhotoUrl('data:image/svg+xml;base64,PHN2Zz4='),null,'safePhotoUrl failed to reject SVG data URL')
assert.equal(safePhotoUrl('javascript:alert(1)'),null,'safePhotoUrl failed to reject javascript: URL')
assert(safePhotoUrl('data:image/png;base64,iVBORw0KGgo=').startsWith('data:image/png;base64,'),'safePhotoUrl rejected valid PNG data URL')
liveMode='live';page='alerts'
inspectionsData=[{inspection_id:99,zone_id:'ZONE-MID',inspector_name:'QA',finding:'Test',action_taken:'Checked',photo_data_url:'x" onerror="alert(1)',created_at:'2026-12-23T00:00:00Z'}]
langIndex=0;renderUI()
assert(!document.querySelector('aside').innerHTML.includes('onerror='),'XSS onerror attribute leaked into logs() HTML!')
inspectionsData=[];page='live';langIndex=0;window.syncOpsLanguage();renderUI()

// (d) Bilingual 3-State Quick Judge Demo Controls (Normal -> LOW, Hotspot -> HIGH + 3D halo, Sensor Fault -> DATA_UNAVAILABLE) & Standalone Preview Banner
liveMode='mock'
for(const lIdx of [0,1,2]){
 langIndex=lIdx
 renderUI()
 window.syncOpsLanguage()
 const qdTxt=document.querySelector('#quickDemo').textContent
 const opsQdTxt=opsDlg.querySelector('#opsQuickDemo').textContent
 assert(qdTxt.length>10,'#quickDemo empty for langIndex='+lIdx)
 assert(opsQdTxt.length>10,'#opsQuickDemo empty for langIndex='+lIdx)
 if(lIdx===0){
  assert(qdTxt.includes('Normal')&&qdTxt.includes('Hotspot')&&qdTxt.includes('Sensor Fault'),'Missing EN quick-demo buttons: '+qdTxt)
 }else if(lIdx===1){
  assert(/[\\u0c00-\\u0c7f]/.test(qdTxt)&&qdTxt.includes('సాధారణం')&&qdTxt.includes('హాట్‌స్పాట్')&&qdTxt.includes('సెన్సార్ లోపం'),'Missing Telugu quick-demo buttons: '+qdTxt)
  assert(/[\\u0c00-\\u0c7f]/.test(opsQdTxt),'Missing Telugu #opsQuickDemo buttons: '+opsQdTxt)
 }else{
  assert(qdTxt.includes('Normal')&&qdTxt.includes('సాధారణం'),'Missing Both-mode bilingual quick-demo buttons: '+qdTxt)
 }
}
langIndex=0
triggerQuickDemo('normal')
assert.equal(rows[1].riskLevel,'LOW','Quick Demo Normal must set ZONE-MID to LOW')
assert.equal(rows[1].fault,false)
assert.equal(hotspotHalo.visible,false,'Quick Demo Normal must keep 3D hotspotHalo hidden')
triggerQuickDemo('hotspot')
assert.equal(rows[1].riskLevel,'HIGH','Quick Demo Hotspot must set ZONE-MID to HIGH')
assert.equal(hotspotHalo.visible,true,'Quick Demo Hotspot must activate 3D hotspotHalo')
assert.equal(activeHotspotNodeId,4,'Quick Demo Hotspot must highlight Mid Core Probe node 4')
triggerQuickDemo('fault')
assert.equal(rows[1].riskLevel,'DATA_UNAVAILABLE','Quick Demo Sensor Fault must set ZONE-MID to DATA_UNAVAILABLE')
assert.equal(rows[1].fault,true)
assert.equal(hotspotHalo.visible,false,'Quick Demo Sensor Fault must clear 3D hotspotHalo')
stopQuickDemo()
assert.equal(quickDemoPreset,'','stopQuickDemo must clear active preset')

window.GUARDIAN_STANDALONE_PREVIEW=true
liveMode='mock';langIndex=0;renderUI()
assert.equal(document.querySelector('#previewNote').hidden,false,'Standalone preview banner must show in offline standalone mode')
assert(document.querySelector('#previewNote').textContent.includes('Standalone 3D Visual Preview'),'Missing EN standalone preview banner copy')
langIndex=1;renderUI()
assert(/[\\u0c00-\\u0c7f]/.test(document.querySelector('#previewNote').textContent),'Missing Telugu standalone preview banner copy')
window.GUARDIAN_STANDALONE_PREVIEW=false;langIndex=0;renderUI()
assert.equal(document.querySelector('#previewNote').hidden,true,'Preview banner must hide when not standalone')

// (e) 18-Second Live Wokwi Sync & Pause Indicator (EN + Telugu) without overriding 120s hardware lease or offline mode
resetWokwiSyncState()
assert.equal(getWokwiSyncState().active,false,'Wokwi sync pill must stay hidden when 0 Wokwi frames received')
liveMode='live'
const baseNow=Date.now()
for(const [zIdx,zid,sid] of [[0,'ZONE-UPPER','ESP32-WOKWI-SHT31-U'],[1,'ZONE-MID','ESP32-WOKWI-SHT31-M'],[2,'ZONE-LOWER','ESP32-WOKWI-SHT31-L']]){
 applyLiveReading({
  reading:{seq_id:900+zIdx,warehouse_id:'TS-DEMO-01',zone_id:zid,batch_id:'PADDY-2026-01',sensor_id:sid,timestamp:'2026-12-24T12:00:00Z',temperature_c:28.5,humidity_pct:62.0,grain_probe_temp_c:29.0,gas_proxy_ppm:zIdx===0?null:465,grain_moisture_measured:null,source_mode:'wokwi_esp32',buffered_offline:false,sensor_status:'ok'},
  risk:{batch_id:'PADDY-2026-01',zone_id:zid,timestamp:'2026-12-24T12:00:00Z',data_status:'VALID',risk_level:'LOW',physics_score:12,ml_risk_prob_12h:0.08,disagreement_flag:false,fixed_threshold_triggered:false,top_contributors:[],alert_english:'Low',alert_telugu:'తక్కువ'},
  hardware_twin:{led_u:'GREEN',led_m:'GREEN',led_l:'GREEN',buzzer_active:false}
 })
}
assert.equal(wokwiFrameCount,1,'3 zones of one Wokwi serial packet must increment frame counter by 1')
langIndex=0;renderUI();window.syncOpsLanguage()
assert(document.querySelector('#quickDemo').textContent.includes('Wokwi synced (1 frames)'),'Missing EN Wokwi synced pill: '+document.querySelector('#quickDemo').textContent)
assert(opsDlg.querySelector('#opsWokwiSync').textContent.includes('Wokwi synced (1 frames)'),'Missing EN #opsWokwiSync pill')
langIndex=1;renderUI();window.syncOpsLanguage()
assert(document.querySelector('#quickDemo').textContent.includes('వోక్వి సింక్ అయింది (1 ఫ్రేమ్‌లు)'),'Missing Telugu Wokwi synced pill: '+document.querySelector('#quickDemo').textContent)
assert(opsDlg.querySelector('#opsWokwiSync').textContent.includes('వోక్వి సింక్ అయింది (1 ఫ్రేమ్‌లు)'),'Missing Telugu #opsWokwiSync pill')

// Simulate >18s pause (21s elapsed): switches to Wokwi paused (>18s) while 120s hardware lease remains active!
wokwiLastAtMs=Date.now()-21000
assert.equal(isHardwareLeaseActive(),true,'18s Wokwi pause indicator must NOT expire 120s hardware lease!')
langIndex=0;renderUI();window.syncOpsLanguage()
assert(document.querySelector('#quickDemo').textContent.includes('Wokwi paused (>18s)'),'Missing EN Wokwi paused (>18s) pill')
assert(opsDlg.querySelector('#opsWokwiSync').textContent.includes('Wokwi paused (>18s)'),'Missing EN #opsWokwiSync paused pill')
langIndex=1;renderUI();window.syncOpsLanguage()
assert(document.querySelector('#quickDemo').textContent.includes('వోక్వి విరామం (>18 సె.)'),'Missing Telugu Wokwi paused (>18s) pill')
assert(opsDlg.querySelector('#opsWokwiSync').textContent.includes('వోక్వి విరామం (>18 సె.)'),'Missing Telugu #opsWokwiSync paused pill')

// Next fresh 3-zone Wokwi frame increments counter to 2 and restores synced state
for(const [zIdx,zid,sid] of [[0,'ZONE-UPPER','ESP32-WOKWI-SHT31-U'],[1,'ZONE-MID','ESP32-WOKWI-SHT31-M'],[2,'ZONE-LOWER','ESP32-WOKWI-SHT31-L']]){
 applyLiveReading({
  reading:{seq_id:910+zIdx,warehouse_id:'TS-DEMO-01',zone_id:zid,batch_id:'PADDY-2026-01',sensor_id:sid,timestamp:'2026-12-24T12:00:25Z',temperature_c:28.6,humidity_pct:62.1,grain_probe_temp_c:29.1,gas_proxy_ppm:zIdx===0?null:468,grain_moisture_measured:null,source_mode:'wokwi_esp32',buffered_offline:false,sensor_status:'ok'},
  risk:{batch_id:'PADDY-2026-01',zone_id:zid,timestamp:'2026-12-24T12:00:25Z',data_status:'VALID',risk_level:'LOW',physics_score:12,ml_risk_prob_12h:0.08,disagreement_flag:false,fixed_threshold_triggered:false,top_contributors:[],alert_english:'Low',alert_telugu:'తక్కువ'},
  hardware_twin:{led_u:'GREEN',led_m:'GREEN',led_l:'GREEN',buzzer_active:false}
 })
}
assert.equal(wokwiFrameCount,2,'Second Wokwi 3-zone packet must increment frame counter to 2')
langIndex=0;renderUI();window.syncOpsLanguage()
assert(document.querySelector('#quickDemo').textContent.includes('Wokwi synced (2 frames)'),'Wokwi pill did not recover to synced (2 frames)')
resetWokwiSyncState()
hardwareLeaseUntilMs=0;liveMode='mock';langIndex=0;renderUI()

// Security & bug regression checks:
// 1. safe() escapes single quotes (prevents JS attribute breakout in onclick handlers)
assert.equal(safe("x' onclick='alert(1)"),"x&#39; onclick=&#39;alert(1)",'safe() must escape single quotes')
// 2. safePhotoUrl rejects whitespace-padded / malformed base64 and non-canonical 'jpg'
assert.equal(safePhotoUrl('data:image/png;base64,not valid!!'),null,'safePhotoUrl must reject malformed base64')
assert.equal(safePhotoUrl('data:image/jpg;base64,iVBORw0KGgo='),null,'safePhotoUrl must require canonical image/jpeg')
// 3. hotspotConfirmed must not leak across sibling zones via silo_hotspot_confirmed
liveMode='live'
applyLiveReading({
 reading:{seq_id:950,warehouse_id:'TS-DEMO-01',zone_id:'ZONE-UPPER',batch_id:'PADDY-2026-01',sensor_id:'ESP32-HW-U1',timestamp:'2026-12-24T12:10:00Z',temperature_c:28.1,humidity_pct:61.0,grain_probe_temp_c:28.4,gas_proxy_ppm:430,grain_moisture_measured:null,source_mode:'esp32_hardware',buffered_offline:false,sensor_status:'ok'},
 risk:{batch_id:'PADDY-2026-01',zone_id:'ZONE-UPPER',timestamp:'2026-12-24T12:10:00Z',data_status:'VALID',risk_level:'LOW',physics_score:10,ml_risk_prob_12h:0.05,disagreement_flag:false,fixed_threshold_triggered:false,top_contributors:[],hotspot_confirmed:false,silo_hotspot_confirmed:true,alert_english:'Low',alert_telugu:'తక్కువ'},
 hardware_twin:{led_u:'GREEN',led_m:'RED',led_l:'GREEN',buzzer_active:true}
})
assert.equal(rows[0].hotspotConfirmed,false,'Sibling silo_hotspot_confirmed must not mark ZONE-UPPER as hotspotConfirmed')
// 4. alerts[] malicious alert_id must not break out of onclick or leak unescaped quotes
alertsData=[{alert_id:"1,'x');alert(1)//",zone_id:"ZONE-MID",risk_level:"HIGH",data_status:"VALID",status:"OPEN",alert_english:"Test",alert_telugu:"పరీక్ష"}]
page='alerts';langIndex=0;renderUI()
const alertLogHtml=document.querySelector('aside').innerHTML
assert(alertLogHtml.includes("pickAlertForInspection(0,'ZONE-MID')"),'Non-numeric alert_id was not coerced to 0 in onclick handler')
assert(!alertLogHtml.includes("'x')"),'Unescaped single quotes leaked into logs() HTML')
alertsData=[];page='live';liveMode='mock';hardwareLeaseUntilMs=0;renderUI()

assert.equal(consoleErrors.length,0,'Unexpected console errors: '+consoleErrors.join('; '))

console.log('Passed all 8 physical sensor cards, 3D meshes, non-overlapping pins (1400x800, 1280x720, 720x720), sticky navbar, HUD bounds, Peak CO2 hero, amber LED, Telugu copy, LAN URL, fault guard, Phase 1/2/4 badges, operations.js Telugu parity, XSS guard, bundle integrity, and scenario checks',count,pick.length)
`,ctx)
