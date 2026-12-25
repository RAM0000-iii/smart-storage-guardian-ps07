const $=s=>document.querySelector(s)
const DISCLAIMER_EN='Environmental spoilage-risk early warning only — does not directly detect mycotoxins or replace lab testing.'
const DISCLAIMER_TE='పర్యావరణ చెడిపోయే ప్రమాద ముందస్తు హెచ్చరిక మాత్రమే — ఇది మైకోటాక్సిన్లను నేరుగా గుర్తించదు మరియు ల్యాబ్ పరీక్షకు ప్రత్యామ్నాయం కాదు.'
const disclaimer=($('footer')&&$('footer').textContent)||DISCLAIMER_EN
const keys=['live','race','alerts','telangana']
const reduced=matchMedia('(prefers-reduced-motion: reduce)').matches

// Smart single-origin & dev-server auto-detection (FastAPI :8000, Vite/static :5173, LAN IP, Cloudflare Tunnel, Render)
function resolveEndpoints(loc){
 const l=loc||(typeof window!=='undefined'&&window.location?window.location:(typeof location!=='undefined'?location:null))
 const isHttps=Boolean(l&&l.protocol==='https:')
 const httpProto=isHttps?'https:':'http:'
 const wsProto=isHttps?'wss:':'ws:'
 const host=l?(l.host||(l.hostname?(l.hostname+(l.port?':'+l.port:'')):'')):''
 const port=l?(l.port||(host.includes(':')?host.split(':').pop():'')):''
 if(l&&l.hostname&&port==='5173'){
  const devBase=httpProto+'//'+l.hostname+':8000'
  return {apiBase:devBase,wsUrl:wsProto+'//'+l.hostname+':8000/ws/live',displayOrigin:devBase}
 }
 const originLabel=(l&&(l.origin||(host?httpProto+'//'+host:'')))||'same-origin'
 return {apiBase:'',wsUrl:(host?wsProto+'//'+host:'')+'/ws/live',displayOrigin:originLabel}
}
const ENDPOINTS=resolveEndpoints()
const API_BASE=ENDPOINTS.apiBase
const WS_URL=ENDPOINTS.wsUrl
const API_LABEL=ENDPOINTS.displayOrigin

const ZONES=['ZONE-UPPER','ZONE-MID','ZONE-LOWER']
const ZONE_NAMES=[['Bay A · Upper','బే A · పై భాగం'],['Bay B · Mid','బే B · మధ్య భాగం'],['Bay C · Lower','బే C · కింది భాగం']]
const SCENARIO_LIST=[
 {id:'normal',label:'Normal',te:'సాధారణం'},
 {id:'humidity_creep',label:'Monsoon humidity',te:'వర్షాకాల తేమ'},
 {id:'hotspot_mid',label:'Hot spot',te:'హాట్ స్పాట్'},
 {id:'transient_spikes',label:'Door gusts',te:'గాలి మార్పులు'},
 {id:'sensor_disconnect',label:'Disconnect fault',te:'సెన్సార్ డిస్‌కనెక్ట్'},
 {id:'wifi_outage_sync',label:'Wi-Fi outage',te:'Wi-Fi అంతరాయం'},
 {id:'sensor_stuck',label:'Stuck fault',te:'నిలిచిన సెన్సార్'},
 {id:'sensor_implausible',label:'Implausible fault',te:'అసంభవ రీడింగ్'}
]
const FALLBACK_REGIONS=[
 {warehouse_id:'TS-REG-HYD-01',name:'TGSWC Sanathnagar Buffer Complex (Demo)',region_office:'Hyderabad',is_simulated:true,demo_badge:'SIMULATED DEMO DATA',grain_type:'paddy',storage_days:38,qty_mt:620,simulated_temp_c:27.6,simulated_humidity_pct:61.5,simulated_emc_proxy_pct:12.1,simulated_risk_level:'LOW',simulated_red_count:0,simulated_orange_count:1,simulated_fault_count:0,status_note:'Simulated baseline storage profile — dry ambient ventilation stable.'},
 {warehouse_id:'TS-REG-NLG-01',name:'TGSWC Miryalaguda Paddy Hub (Demo)',region_office:'Nalgonda',is_simulated:true,demo_badge:'SIMULATED DEMO DATA',grain_type:'paddy',storage_days:64,qty_mt:840,simulated_temp_c:30.8,simulated_humidity_pct:74.6,simulated_emc_proxy_pct:13.8,simulated_risk_level:'MODERATE',simulated_red_count:0,simulated_orange_count:2,simulated_fault_count:1,status_note:'Simulated canal-belt humidity rise — preventive aeration recommended.'},
 {warehouse_id:'TS-REG-KRM-01',name:'TGSWC Jammikunta Procurement Godown (Demo)',region_office:'Karimnagar',is_simulated:true,demo_badge:'SIMULATED DEMO DATA',grain_type:'paddy',storage_days:45,qty_mt:540,simulated_temp_c:28.4,simulated_humidity_pct:63.8,simulated_emc_proxy_pct:12.4,simulated_risk_level:'LOW',simulated_red_count:0,simulated_orange_count:0,simulated_fault_count:0,status_note:'Simulated Kharif paddy stack — safe dew-point margin (>8°C).'},
 {warehouse_id:'TS-REG-NZB-01',name:'TGSWC Bodhan Agri Storage Unit (Demo)',region_office:'Nizamabad',is_simulated:true,demo_badge:'SIMULATED DEMO DATA',grain_type:'wheat',storage_days:71,qty_mt:410,simulated_temp_c:33.9,simulated_humidity_pct:79.2,simulated_emc_proxy_pct:15.6,simulated_risk_level:'HIGH',simulated_red_count:2,simulated_orange_count:1,simulated_fault_count:1,status_note:'Simulated elevated moisture & warm core — priority stack inspection demo.'},
 {warehouse_id:'TS-REG-WRG-01',name:'TGSWC Enumamula Market Yard Silo (Demo)',region_office:'Warangal',is_simulated:true,demo_badge:'SIMULATED DEMO DATA',grain_type:'paddy',storage_days:29,qty_mt:710,simulated_temp_c:28.9,simulated_humidity_pct:65.2,simulated_emc_proxy_pct:12.6,simulated_risk_level:'LOW',simulated_red_count:0,simulated_orange_count:1,simulated_fault_count:0,status_note:'Simulated fresh intake lot — environmental moisture proxy within target.'}
]

let page=keys.includes(location.hash.slice(1))?location.hash.slice(1):'live'
let flat=false,ready=false,pos=0,exploring=false,manual=false,xray=false,filter=-1
let langIndex=Number(localStorage.guardianLang||0),selected=1,hours=6,scenario=0
let alertStatusFilter='ALL',selectedAlertId=''

// Live backend state
let liveMode='connecting' // 'live' | 'reconnecting' | 'mock'
let healthInfo=null
let overviewData=null
let alertsData=[]
let inspectionsData=[]
let benchmarksData=null
let batchDetailData=null
let hardwareTwin=null
let activeScenario={running:false,scenario:null,steps_completed:0,total_steps:0,offline_queue_depth:0,lease_overridden:false,suppressed_by_hardware_lease:false,message:''}
let raceState={scenario:null,stepCount:0,zoneSteps:{},fixedFirstStep:null,guardianFirstStep:null,faultGuardedCount:0,offlineQueueDepth:0}
let suppressedScenarioIdx=null
let demoLeaseOverride=false
let quickDemoPreset=''
let quickDemoTimer=null
let quickDemoBusy=false
let quickDemoTick=0
let quickDemoLastSec=0
let quickDemoSeq=Math.max(1000,Math.floor(Date.now()/100)%90000000)
let quickDemoNotice=''
const isStandalonePreview=()=>(typeof window!=='undefined'&&Boolean(window.GUARDIAN_STANDALONE_PREVIEW))||(typeof location!=='undefined'&&location.protocol==='file:')
let ws=null,wsReconnectTimer=null,wsPingTimer=null,wsBackoffMs=2000,wsNeedsRehydrate=false,inspectedZoneIndex=null,inspectedTitle=null,inspectedSensorId=null
function readLocalLogs(){
 try{
  const parsed=JSON.parse((typeof localStorage!=='undefined'&&localStorage.guardianLogs)||'[]')
  return Array.isArray(parsed)?parsed:[]
 }catch{return []}
}
let saveFeedback=''
const MIN_AIR_TEMP=-10,MAX_AIR_TEMP=60,MIN_PROBE_TEMP=-10,MAX_PROBE_TEMP=70,HARDWARE_LEASE_MS=120000,WOKWI_PAUSE_MS=18000
let hardwareLeaseUntilMs=0
let wokwiFrameCount=0
let wokwiLastAtMs=0
let wokwiLastStamp=''
let wokwiFrameZones={}
let wokwiPausedState=false
let wokwiWatchTimer=null
let zoneIngestVer=[0,0,0]
const isHardwareSource=src=>src==='esp32_hardware'||src==='wokwi_esp32'
const isHardwareLeaseActive=()=>Date.now()<hardwareLeaseUntilMs

const L=(en,te)=>langIndex===0?en:langIndex===1?te:en+' · '+te
const getDisclaimer=()=>langIndex===0?DISCLAIMER_EN:langIndex===1?DISCLAIMER_TE:DISCLAIMER_EN+' · '+DISCLAIMER_TE
$('#lang').selectedIndex=langIndex
$('#lang').onchange=e=>{
 localStorage.guardianLang=langIndex=e.target.selectedIndex
 if(typeof document!=='undefined'&&document.documentElement)document.documentElement.lang=langIndex===1?'te':'en'
 renderUI()
 if(typeof window!=='undefined'&&typeof window.syncOpsLanguage==='function')window.syncOpsLanguage()
}

const SENSORS=[
 ['Upper Air Temp/RH','Elevated SHT31 ambient sensor in Bay A (ZONE-UPPER). Tracks aisle air temperature, relative humidity, and estimated grain EMC.',0,'SHT31','air','పై బే గాలి ఉష్ణోగ్రత/తేమ','బే A (ZONE-UPPER) పై భాగంలో ఉండే SHT31 సెన్సార్ గాలి ఉష్ణోగ్రత, తేమ మరియు అంచనా EMC ను కొలుస్తుంది.','పై గాలి','Upper Air'],
 ['Mid Air Temp/RH','Elevated SHT31 ambient sensor in Bay B (ZONE-MID). Tracks mid-aisle air temperature, relative humidity, and estimated grain EMC.',1,'SHT31','air','మధ్య బే గాలి ఉష్ణోగ్రత/తేమ','బే B (ZONE-MID) మధ్య భాగంలో ఉండే SHT31 సెన్సార్ గాలి ఉష్ణోగ్రత, తేమ మరియు అంచనా EMC ను కొలుస్తుంది.','మధ్య గాలి','Mid Air'],
 ['Lower Air Temp/RH','Elevated SHT31 ambient sensor in Bay C (ZONE-LOWER). Tracks rear-aisle air temperature, relative humidity, and estimated grain EMC.',2,'SHT31','air','కింది బే గాలి ఉష్ణోగ్రత/తేమ','బే C (ZONE-LOWER) కింది భాగంలో ఉండే SHT31 సెన్సార్ గాలి ఉష్ణోగ్రత, తేమ మరియు అంచనా EMC ను కొలుస్తుంది.','కింది గాలి','Lower Air'],
 ['Upper Core Probe','Deep-stack DS18B20 stainless core probe in Bay A (ZONE-UPPER). Measures internal grain temperature and core-vs-ambient thermal delta.',0,'DS18B20','core','పై బే ధాన్యం కోర్ ప్రోబ్','బే A (ZONE-UPPER) ధాన్యం లోపల అమర్చిన DS18B20 కోర్ ప్రోబ్ ధాన్యం లోపలి వేడి మరియు గాలితో ఉష్ణోగ్రత తేడాను కొలుస్తుంది.','పై కోర్','Upper Core'],
 ['Mid Core Probe','Deep-stack DS18B20 stainless core probe in Bay B (ZONE-MID). Detects internal grain self-heating and core-vs-ambient thermal delta early.',1,'DS18B20','core','మధ్య బే ధాన్యం కోర్ ప్రోబ్','బే B (ZONE-MID) ధాన్యం లోపల అమర్చిన DS18B20 కోర్ ప్రోబ్ అంతర్గత వేడిని మరియు గాలితో ఉష్ణోగ్రత తేడాను ముందుగానే గుర్తిస్తుంది.','మధ్య కోర్','Mid Core'],
 ['Lower Core Probe','Deep-stack DS18B20 stainless core probe in Bay C (ZONE-LOWER). Tracks deep-stack grain core temperature and core-vs-ambient delta.',2,'DS18B20','core','కింది బే ధాన్యం కోర్ ప్రోబ్','బే C (ZONE-LOWER) ధాన్యం లోపల అమర్చిన DS18B20 కోర్ ప్రోబ్ ధాన్యం లోపలి వేడి మరియు గాలితో ఉష్ణోగ్రత తేడాను పర్యవేక్షిస్తుంది.','కింది కోర్','Lower Core'],
 ['Mid Bay CO₂ Sensor','Low-mounted CO₂ gas proxy sensor in Bay B (ZONE-MID). Monitors stagnant mid-bay respiration CO₂ proxy (ppm) for spoilage gases.',1,'CO₂ Gas Proxy (ADC)','co2','మధ్య బే CO₂ సెన్సార్','బే B (ZONE-MID) లో కింద అమర్చిన CO₂ గ్యాస్ ప్రాక్సీ సెన్సార్ నిల్వ గాలిలో CO₂ (ppm) స్థాయిని కొలుస్తుంది.','మధ్య CO₂','Mid CO₂'],
 ['Lower Bay CO₂ Sensor','Low-mounted CO₂ gas proxy sensor in Bay C (ZONE-LOWER). Monitors stagnant lower-bay respiration CO₂ proxy (ppm) near rear stacks.',2,'CO₂ Gas Proxy (ADC)','co2','కింది బే CO₂ సెన్సార్','బే C (ZONE-LOWER) లో కింద అమర్చిన CO₂ గ్యాస్ ప్రాక్సీ సెన్సార్ వెనుక ధాన్యం దగ్గర CO₂ (ppm) స్థాయిని కొలుస్తుంది.','కింది CO₂','Lower CO₂']
]
const names=SENSORS.map(s=>s[0])
const titles=['Exterior','Entrance','Upper Air','Mid Air','Core Probes','Lower Bay','Bay CO₂','All 8 Sensors']
const teTitles=['బయట','ప్రవేశం','పై గాలి','మధ్య గాలి','కోర్ ప్రోబ్‌లు','కింది బే','బే CO₂','అన్ని 8 సెన్సార్లు']

// Strict safety formatter: null/NaN/out-of-range ALWAYS renders '—' (never 0°C or fake values)
function fmt(v,unit='',maxVal=100,minVal=-10){
 if(v===null||v===undefined||typeof v==='boolean'||v==='')return '—'
 const n=Number(v)
 if(!Number.isFinite(n)||n>maxVal||n<minVal)return '—'
 const rounded=Math.abs(n-Math.round(n))<0.05?Math.round(n):Number(n.toFixed(1))
 return rounded+unit
}
const fmtPpm=v=>fmt(v,' ppm',10000,0)
const zoneHasPhysicalCo2=idx=>idx===1||idx===2
function fmtZoneCo2(r){
 if(!r)return '—'
 if(!zoneHasPhysicalCo2(r.i))return L('N/A (Mid/Lower bays)','వర్తించదు (మధ్య/కింది బేలు)')
 return fmtPpm(sensorIsFaulted(r,'co2')?null:r.gas)
}
function sensorPinStatusColor(id){
 const s=SENSORS[id]
 if(!s)return '#f59e0b'
 const r=rows[s[2]]
 if(!r||sensorIsFaulted(r,s[4]))return '#f59e0b'
 if(s[4]==='air'){
  const t=Number(r.temp),h=Number(r.rh)
  if(t>=38||h>=80||(t>=33.5&&h>=72))return '#ef4444'
  if(t>=34||h>=68)return '#f59e0b'
  return '#22c55e'
 }
 if(s[4]==='core'){
  const c=Number(r.core),dt=coreDeltaVal(r)
  if(c>=40||(dt!==null&&dt>=4.0))return '#ef4444'
  if(c>=35||(dt!==null&&dt>=2.0))return '#f59e0b'
  return '#22c55e'
 }
 const g=Number(r.gas)
 if(Number.isFinite(g)&&g>=1300)return '#ef4444'
 if(Number.isFinite(g)&&g>=900)return '#f59e0b'
 return '#22c55e'
}
function sensorIsFaulted(r,kind){
 if(!r)return true
 if(kind==='air')return Boolean(r.airFault||(r.fault&&!r.subSensorOnlyFault))
 if(kind==='core')return Boolean(r.coreFault||r.airFault||(r.fault&&!r.subSensorOnlyFault))
 if(kind==='co2')return Boolean(r.gasFault||r.airFault||(r.fault&&!r.subSensorOnlyFault))
 return Boolean(r.fault)
}
function coreDeltaVal(r){
 if(!r||sensorIsFaulted(r,'core')||r.core===null||r.core===undefined||r.temp===null||r.temp===undefined)return null
 const d=Number(r.core)-Number(r.temp)
 if(!Number.isFinite(d)||Math.abs(d)>50)return null
 return Number(d.toFixed(1))
}
function fmtDelta(v){
 if(v===null||v===undefined||typeof v==='boolean'||v==='')return '—'
 const n=Number(v)
 if(!Number.isFinite(n)||Math.abs(n)>50)return '—'
 return (n>0?'+':'')+n.toFixed(1)+'°C'
}
function sensorReadingSummary(id){
 const s=SENSORS[id]
 if(!s)return '—'
 const r=rows[s[2]]
 if(!r||sensorIsFaulted(r,s[4]))return '—'
 if(s[4]==='air')return fmt(r.temp,'°C',MAX_AIR_TEMP,MIN_AIR_TEMP)+' · '+fmt(r.rh,'%',100,5)
 if(s[4]==='core')return fmt(r.core,'°C',MAX_PROBE_TEMP,MIN_PROBE_TEMP)+' ('+fmtDelta(coreDeltaVal(r))+')'
 return fmtPpm(r.gas)
}
const fmtPctProb=v=>v===null||v===undefined||!Number.isFinite(Number(v))?'—':(Number(v)*100).toFixed(1)+'%'
const safe=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;')
const SAFE_PHOTO_RE=/^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/=]+$/i
const safePhotoUrl=u=>{
 const s=String(u??'').trim()
 return SAFE_PHOTO_RE.test(s)?safe(s):null
}

function make(i,temp,rh,gas,core){
 const tOk=temp!==null&&temp!==undefined&&Number.isFinite(Number(temp))&&Number(temp)>=MIN_AIR_TEMP&&Number(temp)<=MAX_AIR_TEMP
 const hOk=rh!==null&&rh!==undefined&&Number.isFinite(Number(rh))&&Number(rh)>=5&&Number(rh)<=100
 const cOk=core===null||core===undefined||(Number.isFinite(Number(core))&&Number(core)>=MIN_PROBE_TEMP&&Number(core)<=MAX_PROBE_TEMP)
 const gOk=gas===null||gas===undefined||(Number.isFinite(Number(gas))&&Number(gas)>=0&&Number(gas)<=10000)
 const airFault=!(tOk&&hOk)
 const coreFault=Boolean(airFault||!cOk)
 const gasFault=Boolean(airFault||!gOk)
 const fault=Boolean(airFault||coreFault||gasFault)
 const subSensorOnlyFault=Boolean(!airFault&&fault)
 const cVal=coreFault?null:(core!=null?Number(core):Number(temp))
 const gVal=gasFault?null:(gas!=null?Number(gas):null)
 const tNum=airFault?null:Number(Number(temp).toFixed(1))
 const hNum=airFault?null:Number(Number(rh).toFixed(1))
 const gasNorm=gVal==null?0:gVal<=100?gVal:Math.min(100,Math.max(0,(gVal-400)/6))
 const values=fault?[0,0,0]:[Math.max(0,hNum-50)*1.6,Math.max(0,(cVal??tNum)-25)*2.4,gasNorm*.27]
 let rawScore=fault?null:Math.min(100,Math.round(values.reduce((a,b)=>a+b,0)))
 let riskLevel='DATA_UNAVAILABLE'
 if(!fault){
  if(tNum>=45||(cVal!=null&&cVal>=48)){
   riskLevel='CRITICAL'
   rawScore=Math.max(rawScore,Math.min(100,Math.round(88+Math.max(0,tNum-45)*.75)))
  }else if(tNum>=38||(tNum>=33.5&&hNum>=72)||(cVal!=null&&cVal>=40)||(gVal!=null&&gVal>=1300)||rawScore>=68){
   riskLevel='HIGH'
   rawScore=Math.max(rawScore,72)
  }else if(tNum>=34||hNum>=68||(gVal!=null&&gVal>=900)||(cVal!=null&&cVal>=35)||rawScore>=38){
   riskLevel='MODERATE'
   rawScore=Math.max(rawScore,45)
  }else{
   riskLevel='LOW'
  }
 }
 const score=rawScore
 const risk=fault?3:(riskLevel==='HIGH'||riskLevel==='CRITICAL')?2:riskLevel==='MODERATE'?1:0
 const total=values.reduce((a,b)=>a+b,0)||1
 const impact=values.map(v=>Math.round(v*100/total));impact[2]=Math.max(0,100-impact[0]-impact[1])
 const histPoints=fault?[]:Array.from({length:12},(_,idx)=>{
  const off=(idx-11)*0.15
  return {
   ts:'T-'+(11-idx)*5+'m',
   temp:Number((tNum+off*.6).toFixed(1)),
   rh:Number(Math.min(100,Math.max(5,hNum+off)).toFixed(1)),
   core:cVal!=null?Number((cVal+off*.5).toFixed(1)):tNum,
   gas:gVal!=null?Math.max(350,Math.round(gVal+off*18)):null
  }
 })
 return {
  i,zone_id:ZONES[i],sensor_id:'VSIM-ESP32-'+'UML'[i]+'1',seq_id:null,timestamp:null,source_mode:'virtual_silo',
  temp:tNum,
  rh:hNum,
  gas:gasFault?null:Math.round(gVal),
  core:coreFault?null:Number(Number(cVal).toFixed(1)),
  fault,airFault,coreFault,gasFault,subSensorOnlyFault,risk,riskLevel,score,impact,
  state:riskLevel==='CRITICAL'?'Critical':['Low','Moderate','High','Fault'][risk],
  color:riskLevel==='CRITICAL'?'#ef4444':['#53e5a6','#ffb443','#ff6964','#f59e0b'][risk],
  id:'PADDY-2026-01',grain_type:'paddy',days:52,mass:480,
  qr_code_payload:'SSG:TS-DEMO-01:PADDY-2026-01',
  mlProb:null,emc:null,margin:null,dew:null,deltaT:null,csi:null,
  forecastTemp6h:null,forecastRh6h:null,
  disagreementFlag:false,disagreementNote:null,faultReason:fault?'Sensor unavailable or out of bounds.':null,
  fixedTriggered:!fault&&(tNum>35||hNum>75),
  contributors:fault?[]:[
   {factor:'Relative Humidity / EMC Proxy',impact_pct:impact[0],value_summary:hNum+'% RH'},
   {factor:'Ambient & Core Thermal Delta',impact_pct:impact[1],value_summary:cVal+'°C'},
   {factor:'CO₂ Respiration Gas Proxy',impact_pct:impact[2],value_summary:zoneHasPhysicalCo2(i)?Math.round(gVal)+' ppm':'N/A'}
  ],
  alertEn:null,alertTe:null,
  series:[60,61,61,62,62,null,63,63,64,65,airFault?null:hNum-1,airFault?null:hNum],
  histPoints
 }
}

let rows=[make(0,28.4,61.5,435,28.8),make(1,29.1,64.0,455,29.5),make(2,27.8,65.2,470,28.2)]

function riskStringToIndex(level,fault){
 if(fault||level==='DATA_UNAVAILABLE')return 3
 if(level==='HIGH'||level==='CRITICAL')return 2
 if(level==='MODERATE')return 1
 return 0
}

function mapZoneCardToRow(card,idx,prevRow){
 const reading=card&&card.latest_reading?card.latest_reading:null
 const rk=card&&card.risk?card.risk:null
 const badStatus=!rk||rk.risk_level==='DATA_UNAVAILABLE'||rk.data_status!=='VALID'
 const statusNotOk=!reading||reading.sensor_status!=='ok'||Boolean(card.is_stale)
 const tOk=!statusNotOk&&reading.temperature_c!==null&&reading.temperature_c!==undefined&&Number.isFinite(Number(reading.temperature_c))&&Number(reading.temperature_c)>=MIN_AIR_TEMP&&Number(reading.temperature_c)<=MAX_AIR_TEMP
 const hOk=!statusNotOk&&reading.humidity_pct!==null&&reading.humidity_pct!==undefined&&Number.isFinite(Number(reading.humidity_pct))&&Number(reading.humidity_pct)>=5&&Number(reading.humidity_pct)<=100
 const probeProvided=Boolean(reading&&reading.grain_probe_temp_c!==null&&reading.grain_probe_temp_c!==undefined)
 const cOk=!statusNotOk&&(!probeProvided||(Number.isFinite(Number(reading.grain_probe_temp_c))&&Number(reading.grain_probe_temp_c)>=MIN_PROBE_TEMP&&Number(reading.grain_probe_temp_c)<=MAX_PROBE_TEMP))
 const gasProvided=Boolean(reading&&reading.gas_proxy_ppm!==null&&reading.gas_proxy_ppm!==undefined)
 const gOk=!statusNotOk&&(!gasProvided||(Number.isFinite(Number(reading.gas_proxy_ppm))&&Number(reading.gas_proxy_ppm)>=0&&Number(reading.gas_proxy_ppm)<=10000))
 const subSensorBad=Boolean(tOk&&hOk&&(!cOk||!gOk))
 const airFault=Boolean(!tOk||!hOk||(badStatus&&!subSensorBad)||(card.is_offline&&!subSensorBad))
 const coreFault=Boolean(airFault||!cOk)
 const gasFault=Boolean(airFault||!gOk)
 const fault=Boolean(airFault||coreFault||gasFault||badStatus||card.is_offline||card.is_stale)
 const subSensorOnlyFault=Boolean(!airFault&&fault)
 const riskLevel=fault?'DATA_UNAVAILABLE':(rk&&rk.risk_level?rk.risk_level:'LOW')
 const risk=riskStringToIndex(riskLevel,fault)
 const temp=airFault?null:Number(Number(reading.temperature_c).toFixed(1))
 const rh=airFault?null:Number(Number(reading.humidity_pct).toFixed(1))
 const core=coreFault?null:(probeProvided?Number(Number(reading.grain_probe_temp_c).toFixed(1)):null)
 const gas=gasFault?null:(gasProvided?Math.round(Number(reading.gas_proxy_ppm)):null)
 const rawSc=rk&&(rk.risk_score??rk.physics_score)
 const score=fault||rawSc==null?null:Math.round(Number(rawSc))
 const contribs=!fault&&Array.isArray(rk.top_contributors)?rk.top_contributors:[]
 const impact=contribs.length>=3?contribs.slice(0,3).map(c=>Math.round(Number(c.impact_pct)||0)):[40,35,25]
 const batchId=(overviewData&&overviewData.batch_id)||(reading&&reading.batch_id)||'PADDY-2026-01'
 const prevSeries=prevRow&&Array.isArray(prevRow.series)?prevRow.series:[]
 const prevHist=prevRow&&Array.isArray(prevRow.histPoints)?prevRow.histPoints:[]
 const nextPt=!fault&&temp!=null&&rh!=null?[{ts:(reading&&reading.timestamp)||'',temp,rh,core,gas}]:[]
 const mergedHist=prevHist.length?prevHist:nextPt
 return {
  i:idx,zone_id:card.zone_id||ZONES[idx],label:card.label||ZONE_NAMES[idx][0],
  sensor_id:reading?reading.sensor_id:'VSIM-ESP32-'+'UML'[idx]+'1',
  seq_id:reading?reading.seq_id:null,
  timestamp:reading?reading.timestamp:(rk?rk.timestamp:null),
  source_mode:reading&&reading.source_mode?reading.source_mode:'virtual_silo',
  temp,rh,gas,core,fault,airFault,coreFault,gasFault,subSensorOnlyFault,risk,riskLevel,score,impact,
  state:riskLevel==='CRITICAL'?'Critical':['Low','Moderate','High','Fault'][risk],
  color:riskLevel==='CRITICAL'?'#ef4444':['#53e5a6','#ffb443','#ff6964','#f59e0b'][risk],
  id:batchId,
  grain_type:(overviewData&&overviewData.grain_type)||'paddy',
  days:overviewData&&overviewData.storage_days!=null?overviewData.storage_days:52,
  mass:overviewData&&overviewData.qty_mt!=null?overviewData.qty_mt:480,
  qr_code_payload:(overviewData&&overviewData.qr_code_payload)||'SSG:TS-DEMO-01:'+batchId,
  mlProb:fault||rk.ml_risk_prob_12h==null?null:Number(rk.ml_risk_prob_12h),
  emc:fault||rk.estimated_emc_pct==null?null:Number(rk.estimated_emc_pct),
  margin:fault||rk.condensation_margin_c==null?null:Number(rk.condensation_margin_c),
  dew:fault||rk.dew_point_c==null?null:Number(rk.dew_point_c),
  deltaT:fault||rk.cross_zone_delta_t_c==null?null:Number(rk.cross_zone_delta_t_c),
  csi:fault||rk.cumulative_spoilage_index==null?null:Number(rk.cumulative_spoilage_index),
  forecastTemp6h:fault||rk.forecast_temp_6h==null?null:Number(rk.forecast_temp_6h),
  forecastRh6h:fault||rk.forecast_rh_6h==null?null:Number(rk.forecast_rh_6h),
  isQuarantined:Boolean(rk&&rk.is_quarantined),
  quarantineReason:rk?rk.quarantine_reason:null,
  reliabilityScore:rk&&rk.reliability_score!=null?Number(rk.reliability_score):(fault?65:100),
  rhTrendLabel:!fault&&rk?rk.rh_trend_label:'Stable',
  rhTrendLabelTe:!fault&&rk?rk.rh_trend_label_te:'స్థిరంగా ఉంది',
  rhSlope1h:!fault&&rk&&rk.rh_slope_1h_pct_per_hr!=null?Number(rk.rh_slope_1h_pct_per_hr):null,
  rhSlope6h:!fault&&rk&&rk.rh_slope_6h_pct_per_hr!=null?Number(rk.rh_slope_6h_pct_per_hr):null,
  moistureSanity:!fault&&rk?rk.moisture_emc_sanity:null,
  condensationTier:!fault&&rk?rk.condensation_risk_tier:null,
  condensationTierTe:!fault&&rk?rk.condensation_risk_tier_te:null,
  ewmaCusum:!fault&&rk?rk.ewma_cusum:null,
  spatialHotspot:!fault&&rk?rk.spatial_hotspot:null,
  hotspotConfirmed:Boolean(!fault&&rk&&rk.spatial_hotspot&&rk.spatial_hotspot.hotspot_confirmed),
  hotspotNodeId:!fault&&rk&&rk.spatial_hotspot&&rk.spatial_hotspot.hotspot_confirmed&&(!rk.spatial_hotspot.hotspot_zone_id||rk.spatial_hotspot.hotspot_zone_id===(card.zone_id||ZONES[idx]))&&rk.spatial_hotspot.hotspot_scene_node_id!=null?Number(rk.spatial_hotspot.hotspot_scene_node_id):null,
  pestRiskScore:!fault&&rk&&rk.pest_risk_score!=null?Number(rk.pest_risk_score):null,
  spoilageRiskScore:!fault&&rk&&rk.spoilage_risk_score!=null?Number(rk.spoilage_risk_score):null,
  safeStorageIndex:!fault&&rk&&rk.safe_storage_index!=null?Number(rk.safe_storage_index):null,
  indicatorFlags:!fault&&rk&&Array.isArray(rk.indicator_flags)?rk.indicator_flags:[],
  breachEtaHours:!fault&&rk&&rk.predicted_breach_eta_hours!=null?Number(rk.predicted_breach_eta_hours):null,
  reasonCode:rk?rk.reason_code:null,
  explanationObj:rk?rk.explanation:null,
  evidenceObj:rk?rk.evidence:null,
  recommendedActionObj:rk?rk.recommended_action:null,
  disagreementFlag:Boolean(!fault&&rk&&rk.disagreement_flag),
  disagreementNote:!fault&&rk?rk.disagreement_note:null,
  faultReason:fault?(rk&&rk.fault_reason?rk.fault_reason:(card.is_stale?'Telemetry stream stale — inspect sensor.':'Sensor offline or invalid reading.')):null,
  fixedTriggered:Boolean(rk&&rk.fixed_threshold_triggered),
  contributors:contribs,
  alertEn:rk?rk.alert_english:null,
  alertTe:rk?rk.alert_telugu:null,
  series:prevSeries,
  histPoints:mergedHist
 }
}

function updateStatusBadge(){
 const el=$('#status')
 if(!el)return
 el.classList.remove('live','reconnecting','mock')
 if(liveMode==='live'){
  const dbLabel=healthInfo&&healthInfo.db_mode==='supabase_postgres'?'Supabase':'SQLite'
  el.textContent=langIndex===0?'Live · '+dbLabel:langIndex===1?'లైవ్ · '+dbLabel:'Live · లైవ్ ('+dbLabel+')'
  el.classList.add('live')
  el.title='Connected to '+API_LABEL+' ('+(healthInfo&&healthInfo.db_mode||'live')+')'
 }else if(liveMode==='reconnecting'){
  el.textContent=langIndex===0?'Reconnecting…':langIndex===1?'మళ్ళీ కలుస్తోంది…':'Reconnecting · కలుస్తోంది…'
  el.classList.add('reconnecting')
  el.title='Attempting to reconnect to '+API_LABEL
 }else{
  el.textContent=langIndex===0?(ready?'Offline Mock':'Mock · 3D off'):langIndex===1?'ఆఫ్‌లైన్ డెమో':'Offline · ఆఫ్‌లైన్'
  el.classList.add('mock')
  el.title='Backend '+API_LABEL+' unreachable — showing local preview'
 }
}

function syncLocalizedChrome(){
 if(document.body&&document.body.dataset)document.body.dataset.lang=['en','te','both'][langIndex]||'en'
 updateStatusBadge()
 if($('#tour'))$('#tour').textContent=langIndex===0?'Tour':langIndex===1?'టూర్':'Tour · టూర్'
 if($('#explore'))$('#explore').textContent=langIndex===0?'Explore':langIndex===1?'అన్వేషణ':'Explore · అన్వేషణ'
 if($('#opsBtn'))$('#opsBtn').textContent=langIndex===0?'Insights':langIndex===1?'విశ్లేషణ':'Insights · విశ్లేషణ'
 if($('#heat'))$('#heat').textContent=langIndex===0?'Thermal X-Ray':langIndex===1?'థర్మల్ ఎక్స్-రే':'Thermal X-Ray · థర్మల్'
 if($('#mode'))$('#mode').textContent=flat?(langIndex===0?'3D':langIndex===1?'3D వీక్షణ':'3D'):(langIndex===0?'2D':langIndex===1?'2D వీక్షణ':'2D')
 if($('footer'))$('footer').textContent=getDisclaimer()
 renderQuickDemoBar()
 syncStandalonePreviewBanner()
}

function syncStandalonePreviewBanner(){
 const el=$('#previewNote')
 if(!el)return
 const show=isStandalonePreview()&&liveMode!=='live'
 el.hidden=!show
 if(show){
  el.textContent=L(
   'Standalone 3D Visual Preview (offline mock data — run present.py or start_demo.bat for the live risk engine)',
   'స్టాండ్అలోన్ 3D విజువల్ ప్రివ్యూ (ఆఫ్‌లైన్ నమూనా డేటా — లైవ్ రిస్క్ ఇంజిన్ కోసం present.py లేదా start_demo.bat నడపండి)'
  )
 }
}

function getWokwiSyncState(nowMs=Date.now()){
 if(!wokwiFrameCount||!wokwiLastAtMs)return {active:false,paused:false,frames:0,ageMs:null,text:''}
 const ageMs=Math.max(0,nowMs-wokwiLastAtMs)
 const paused=ageMs>WOKWI_PAUSE_MS
 const text=paused
  ?L('Wokwi paused (>18s)','వోక్వి విరామం (>18 సె.)')
  :L('Wokwi synced ('+wokwiFrameCount+' frames)','వోక్వి సింక్ అయింది ('+wokwiFrameCount+' ఫ్రేమ్‌లు)')
 return {active:true,paused,frames:wokwiFrameCount,ageMs,text}
}

function wokwiSyncPillHtml(nowMs=Date.now()){
 const st=getWokwiSyncState(nowMs)
 if(!st.active)return ''
 return '<span class="wokwi-pill '+(st.paused?'paused':'synced')+'" title="'+safe(st.text)+'">● '+safe(st.text)+'</span>'
}

function ensureWokwiWatchTimer(){
 if(wokwiWatchTimer||typeof setInterval!=='function')return
 wokwiWatchTimer=setInterval(()=>{
  if(!wokwiFrameCount||!wokwiLastAtMs)return
  const nowPaused=(Date.now()-wokwiLastAtMs)>WOKWI_PAUSE_MS
  if(nowPaused!==wokwiPausedState){
   wokwiPausedState=nowPaused
   renderQuickDemoBar()
   if(flat||page!=='live')renderUI()
  }
 },1000)
 if(wokwiWatchTimer&&typeof wokwiWatchTimer.unref==='function')wokwiWatchTimer.unref()
}

function recordWokwiReading(reading,arrivedAtMs=Date.now()){
 if(!reading||reading.source_mode!=='wokwi_esp32')return
 const zid=String(reading.zone_id||'')
 const stamp=String(reading.timestamp||'')
 const zoneCount=Object.keys(wokwiFrameZones).length
 const sameBurst=!wokwiFrameZones[zid]&&zoneCount>0&&zoneCount<3&&((stamp&&stamp===wokwiLastStamp)||Math.abs(arrivedAtMs-wokwiLastAtMs)<650)
 if(wokwiFrameCount===0||!sameBurst){
  wokwiFrameCount+=1
  wokwiFrameZones=zid?{[zid]:true}:{}
  wokwiLastStamp=stamp
 }else if(zid){
  wokwiFrameZones[zid]=true
 }
 wokwiLastAtMs=arrivedAtMs
 wokwiPausedState=false
 ensureWokwiWatchTimer()
}

function resetWokwiSyncState(){
 wokwiFrameCount=0
 wokwiLastAtMs=0
 wokwiLastStamp=''
 wokwiFrameZones={}
 wokwiPausedState=false
 renderQuickDemoBar()
}

function quickDemoButtonsHtml(inline=false){
 const lbl=inline?L('Quick 3-State Demo:','త్వరిత 3-స్థాయి డెమో:'):L('Demo:','డెమో:')
 const normTxt=inline?L('Normal (LOW)','సాధారణం (LOW)'):L('Normal','సాధారణం')
 const hotTxt=inline?L('Hotspot (HIGH)','హాట్‌స్పాట్ (HIGH)'):L('Hotspot','హాట్‌స్పాట్')
 const fltTxt=inline?L('Sensor Fault','సెన్సార్ లోపం'):L('Sensor Fault','సెన్సార్ లోపం')
 const stopTxt='■ '+L('Stop','ఆపు')
 const prefix=inline?'<small>'+safe(lbl)+'</small>':'<span class=qd-lbl>'+safe(lbl)+'</span>'
 const msgHtml=inline&&quickDemoNotice?'<small style="color:#ffd38a">'+safe(quickDemoNotice)+'</small>':''
 const wokwiHtml=wokwiSyncPillHtml()
 return wokwiHtml+prefix+
  '<button type=button class="'+(quickDemoPreset==='normal'?'on-low':'')+'" title="'+safe(L('All 3 zones safe (LOW)','3 జోన్లు సాధారణం (LOW)'))+'" onclick="triggerQuickDemo(\'normal\')">'+safe(normTxt)+'</button>'+
  '<button type=button class="'+(quickDemoPreset==='hotspot'?'on-high':'')+'" title="'+safe(L('Mid-zone 42°C core hotspot (HIGH + 3D halo)','మధ్య జోన్ 42°C కోర్ హాట్‌స్పాట్ (HIGH + 3D హేలో)'))+'" onclick="triggerQuickDemo(\'hotspot\')">'+safe(hotTxt)+'</button>'+
  '<button type=button class="'+(quickDemoPreset==='fault'?'on-fault':'')+'" title="'+safe(L('Mid-zone sensor offline (DATA UNAVAILABLE)','మధ్య జోన్ సెన్సార్ ఆఫ్‌లైన్ (డేటా లేదు)'))+'" onclick="triggerQuickDemo(\'fault\')">'+safe(fltTxt)+'</button>'+
  (quickDemoPreset?'<button type=button class=qd-stop onclick="stopQuickDemo()">'+safe(stopTxt)+'</button>':'')+
  msgHtml
}

function renderQuickDemoBar(){
 const bar=$('#quickDemo')
 if(bar)bar.innerHTML=quickDemoButtonsHtml(false)
 if(typeof window!=='undefined'&&typeof window.syncOpsQuickDemo==='function')window.syncOpsQuickDemo()
}

function stopQuickDemo(silent=false){
 if(quickDemoTimer){clearInterval(quickDemoTimer);quickDemoTimer=null}
 quickDemoPreset=''
 quickDemoBusy=false
 if(!silent)quickDemoNotice=''
 renderQuickDemoBar()
 if(!silent)renderUI()
}

function buildQuickDemoBatch(mode,offsetMs=0){
 const drift=[0,0.15,-0.1,0.2,-0.15][quickDemoTick%5]
 const gasJitter=quickDemoTick%5
 quickDemoTick+=1
 const candidateSec=Math.floor((Date.now()+offsetMs)/1000)
 quickDemoLastSec=Math.max(candidateSec,quickDemoLastSec+1)
 const ts=new Date(quickDemoLastSec*1000).toISOString().replace(/\.\d{3}Z$/,'Z')
 const tag=mode==='hotspot'?'HOT':mode==='fault'?'FLT':'NORM'
 const wh=(overviewData&&overviewData.warehouse_id)||'TS-DEMO-01'
 const batch=(overviewData&&overviewData.batch_id)||'PADDY-2026-01'
 return ZONES.map((zid,idx)=>{
  quickDemoSeq+=1
  const isMidHot=idx===1&&mode==='hotspot'
  const isMidFault=idx===1&&mode==='fault'
  const baseAir=[27.4,27.8,26.9][idx]
  const baseRh=[58.5,59.0,60.0][idx]
  const baseCore=[27.9,28.3,27.4][idx]
  const baseGas=[null,442,468][idx]
  return {
   seq_id:quickDemoSeq,
   warehouse_id:wh,
   zone_id:zid,
   batch_id:batch,
   sensor_id:'QDEMO-'+tag+'-'+'UML'[idx]+'1',
   timestamp:ts,
   temperature_c:isMidFault?null:Number(((isMidHot?34.8:baseAir)+drift).toFixed(2)),
   humidity_pct:isMidFault?null:Number(((isMidHot?76.5:baseRh)+drift).toFixed(2)),
   grain_probe_temp_c:isMidFault?null:Number(((isMidHot?42.0:baseCore)+drift).toFixed(2)),
   gas_proxy_ppm:isMidFault||idx===0?null:(isMidHot?1320+gasJitter:baseGas+gasJitter),
   grain_moisture_measured:null,
   source_mode:'virtual_silo',
   buffered_offline:false,
   sensor_status:isMidFault?'offline':'ok'
  }
 })
}

function applyMockQuickDemo(mode){
 rows[0]=make(0,28.4,61.5,null,29.0)
 rows[2]=make(2,27.8,63.0,493,28.5)
 if(mode==='hotspot'){
  rows[1]=make(1,34.8,76.5,1320,42.0)
  rows[1].hotspotConfirmed=true
  rows[1].hotspotNodeId=4
 }else if(mode==='fault'){
  rows[1]=make(1,null,null,null,null)
  rows[1].hotspotConfirmed=false
  rows[1].hotspotNodeId=null
 }else{
  rows[1]=make(1,29.0,62.0,462,29.5)
  rows[1].hotspotConfirmed=false
  rows[1].hotspotNodeId=null
 }
 rows[0].hotspotConfirmed=false;rows[0].hotspotNodeId=null
 rows[2].hotspotConfirmed=false;rows[2].hotspotNodeId=null
 hardwareTwin={
  led_u:'GREEN',
  led_m:mode==='hotspot'?'RED':mode==='fault'?'AMBER_FAULT':'GREEN',
  led_l:'GREEN',
  buzzer_active:mode!=='normal'
 }
 if(ready&&typeof refreshWorld==='function')refreshWorld()
 const activeEl=typeof document!=='undefined'?document.activeElement:null
 const editingForm=Boolean(page==='alerts'&&activeEl&&typeof activeEl.closest==='function'&&activeEl.closest('aside form, #qrInput'))
 if(!editingForm)renderUI()
}

async function pumpQuickDemoFrame(mode,offsetMs=0){
 if(quickDemoBusy||quickDemoPreset!==mode)return false
 quickDemoBusy=true
 try{
  const items=buildQuickDemoBatch(mode,offsetMs)
  const resp=await apiJson('/api/readings',{method:'POST',body:JSON.stringify(items)},8000)
  if(resp&&Number(resp.accepted)===0){
   if(resp.suppressed_by_hardware_lease){
    quickDemoNotice=L(
     'Live Wokwi/ESP32 priority lease active — stop Wokwi or wait 120s for lease expiry.',
     'లైవ్ Wokwi/ESP32 ప్రాధాన్యత అమలులో ఉంది — Wokwi ఆపి 120 సెకన్లు వేచి ఉండండి.'
    )
   }else if(resp.suppressed_by_demo_override){
    quickDemoNotice=L('Demo override currently active — try again after scenario finishes.','డెమో ఓవర్‌రైడ్ అమలులో ఉంది.')
   }else{
    quickDemoNotice=L('Frame skipped (duplicate sequence).','నకిలీ ఫ్రేమ్ దాటవేయబడింది.')
   }
   stopQuickDemo(true)
   renderUI()
   return false
  }
  quickDemoNotice=''
  if(resp&&Array.isArray(resp.results)){
   for(const item of resp.results){
    if(item&&item.reading&&item.risk){
     applyLiveReading({reading:item.reading,risk:item.risk,hardware_twin:item.risk.hardware_twin})
    }
   }
  }
  return true
 }catch(err){
  quickDemoNotice=String(err&&err.message?err.message:err).slice(0,120)
  stopQuickDemo(true)
  renderUI()
  return false
 }finally{
  quickDemoBusy=false
 }
}

async function triggerQuickDemo(mode){
 if(!['normal','hotspot','fault'].includes(mode))return
 if(quickDemoTimer){clearInterval(quickDemoTimer);quickDemoTimer=null}
 quickDemoBusy=false
 quickDemoPreset=mode
 quickDemoNotice=''
 filter=-1
 renderQuickDemoBar()
 if(liveMode!=='live'){
  applyMockQuickDemo(mode)
  return
 }
 if(activeScenario&&activeScenario.running){
  await apiJson('/api/simulate/scenario',{method:'POST',body:JSON.stringify({scenario:'stop'})}).catch(()=>{})
 }
 const ok1=await pumpQuickDemoFrame(mode,-2000)
 if(!ok1||quickDemoPreset!==mode)return
 const ok2=await pumpQuickDemoFrame(mode,0)
 if(!ok2||quickDemoPreset!==mode)return
 if(typeof window!=='undefined'&&typeof window.refreshOpsIfOpen==='function')window.refreshOpsIfOpen()
 if(typeof refreshAdditiveBackendPanels==='function')refreshAdditiveBackendPanels().catch(()=>{})
 quickDemoTimer=setInterval(()=>{
  if(quickDemoPreset!==mode){stopQuickDemo(true);return}
  pumpQuickDemoFrame(mode,0).then(ok=>{
   if(ok&&typeof window!=='undefined'&&typeof window.refreshOpsIfOpen==='function')window.refreshOpsIfOpen()
  })
 },4000)
}

async function apiJson(path,opts={},timeoutMs=12000){
 if(typeof fetch!=='function')throw new Error('fetch unavailable')
 const hasAbort=typeof AbortController==='function'
 const ctrl=hasAbort?new AbortController():null
 const timer=ctrl&&typeof setTimeout==='function'?setTimeout(()=>ctrl.abort(),timeoutMs):null
 try{
  const res=await fetch(API_BASE+path,{
   ...opts,
   headers:{'Content-Type':'application/json',...(opts.headers||{})},
   ...(ctrl?{signal:ctrl.signal}:{})
  })
  if(!res.ok){
   const txt=await res.text().catch(()=>'')
   throw new Error('HTTP '+res.status+': '+(txt||res.statusText))
  }
  return await res.json()
 }finally{
  if(timer&&typeof clearTimeout==='function')clearTimeout(timer)
 }
}

function applyOverview(ov,verSnapshot=null){
 if(!ov||!Array.isArray(ov.zones))return
 overviewData=ov
 const anyFreshHw=ov.zones.some(z=>z&&!z.is_stale&&z.latest_reading&&isHardwareSource(z.latest_reading.source_mode))
 if(anyFreshHw){
  const remMs=healthInfo&&healthInfo.edge_simulator&&healthInfo.edge_simulator.hardware_lease_remaining_sec?healthInfo.edge_simulator.hardware_lease_remaining_sec*1000:HARDWARE_LEASE_MS
  hardwareLeaseUntilMs=Math.max(hardwareLeaseUntilMs,Date.now()+Math.max(5000,remMs))
 }
 const wokwiCards=ov.zones.filter(z=>z&&!z.is_stale&&z.latest_reading&&z.latest_reading.source_mode==='wokwi_esp32')
 if(wokwiCards.length&&wokwiFrameCount===0){
  const freshSecs=wokwiCards.map(z=>Number(z.freshness_seconds)).filter(n=>Number.isFinite(n)&&n>=0)
  const minAgeMs=freshSecs.length?Math.round(Math.min(...freshSecs)*1000):0
  wokwiFrameCount=1
  wokwiLastAtMs=Date.now()-minAgeMs
  wokwiLastStamp=String(wokwiCards[0].latest_reading.timestamp||'')
  wokwiFrameZones=Object.fromEntries(wokwiCards.map(z=>[z.zone_id,true]))
  wokwiPausedState=minAgeMs>WOKWI_PAUSE_MS
  ensureWokwiWatchTimer()
 }
 const leaseOn=isHardwareLeaseActive()
 let skippedForLiveHw=false
 ZONES.forEach((zid,idx)=>{
  if(verSnapshot&&zoneIngestVer[idx]!==verSnapshot[idx]){skippedForLiveHw=true;return}
  const card=ov.zones.find(z=>z.zone_id===zid)
  if(!card)return
  const cardIsHw=Boolean(card.latest_reading&&isHardwareSource(card.latest_reading.source_mode))
  if(leaseOn&&!cardIsHw&&rows[idx]&&isHardwareSource(rows[idx].source_mode)){skippedForLiveHw=true;return}
  rows[idx]=mapZoneCardToRow(card,idx,rows[idx])
 })
 if(ov.hardware_twin&&!skippedForLiveHw)hardwareTwin=ov.hardware_twin
 if(ov.active_scenario){
  activeScenario=ov.active_scenario
  const idx=SCENARIO_LIST.findIndex(s=>s.id===ov.active_scenario.scenario)
  if(idx>=0&&ov.active_scenario.running)scenario=idx
 }
 if(ready&&typeof refreshWorld==='function')refreshWorld()
}

function applyHistory(hist,verSnap=null){
 if(!hist||!hist.by_zone)return
 ZONES.forEach((zid,idx)=>{
  if(verSnap&&zoneIngestVer[idx]!==verSnap[idx])return
  const pts=Array.isArray(hist.by_zone[zid])?hist.by_zone[zid].slice(-24):[]
  if(pts.length){
   rows[idx].series=pts.map(p=>{
    const bad=p.risk_level==='DATA_UNAVAILABLE'||p.data_status!=='VALID'||p.sensor_status!=='ok'||p.humidity_pct==null
    return bad?null:Number(Number(p.humidity_pct).toFixed(1))
   })
   rows[idx].histPoints=pts.map(p=>{
    const bad=p.risk_level==='DATA_UNAVAILABLE'||p.data_status!=='VALID'||p.sensor_status!=='ok'
    return {
     ts:p.timestamp||'',
     temp:bad||p.temperature_c==null?null:Number(Number(p.temperature_c).toFixed(1)),
     rh:bad||p.humidity_pct==null?null:Number(Number(p.humidity_pct).toFixed(1)),
     core:bad||p.grain_probe_temp_c==null?null:Number(Number(p.grain_probe_temp_c).toFixed(1)),
     gas:bad||p.gas_proxy_ppm==null?null:Math.round(Number(p.gas_proxy_ppm))
    }
   })
  }
 })
}

function applyLiveReading(data){
 if(!data||!data.reading||!data.risk)return
 const reading=data.reading,rk=data.risk
 const idx=ZONES.indexOf(reading.zone_id)
 if(idx<0)return
 const incomingIsHw=isHardwareSource(reading.source_mode)
 const demoRunning=Boolean(demoLeaseOverride||(activeScenario&&activeScenario.running&&activeScenario.lease_overridden))
 if(incomingIsHw){
  if(demoRunning)return
  if(quickDemoPreset)stopQuickDemo(true)
  hardwareLeaseUntilMs=Date.now()+HARDWARE_LEASE_MS
  if(reading.source_mode==='wokwi_esp32')recordWokwiReading(reading)
 }else if(isHardwareLeaseActive()&&!demoRunning){
  return
 }
 zoneIngestVer[idx]+=1
 if(data.hardware_twin)hardwareTwin=data.hardware_twin
 const card={
  zone_id:reading.zone_id,
  label:rows[idx]?rows[idx].label:ZONE_NAMES[idx][0],
  latest_reading:reading,
  risk:rk,
  is_offline:reading.sensor_status!=='ok'||rk.risk_level==='DATA_UNAVAILABLE',
  is_stale:false
 }
 const updated=mapZoneCardToRow(card,idx,rows[idx])
 const ptVal=updated.airFault?null:updated.rh
 updated.series=[...(rows[idx].series||[]),ptVal].slice(-24)
 updated.histPoints=[...(rows[idx].histPoints||[]),{
  ts:reading.timestamp||'',
  temp:updated.airFault?null:updated.temp,
  rh:updated.airFault?null:updated.rh,
  core:updated.coreFault?null:updated.core,
  gas:updated.gasFault?null:updated.gas
 }].slice(-24)
 rows[idx]=updated

 // Track live Fixed vs Guardian alarm race ONLY during active scenario runs
 if(activeScenario&&activeScenario.running){
  const zStep=(raceState.zoneSteps[reading.zone_id]||0)+1
  raceState.zoneSteps[reading.zone_id]=zStep
  raceState.stepCount+=1
  const isFault=updated.fault
  const guardianWarned=!isFault&&(rk.risk_level==='MODERATE'||rk.risk_level==='HIGH'||rk.risk_level==='CRITICAL')
  const fixedFired=Boolean(rk.fixed_threshold_triggered)
  if(isFault)raceState.faultGuardedCount+=1
  if(fixedFired&&raceState.fixedFirstStep===null)raceState.fixedFirstStep=zStep
  if(guardianWarned&&raceState.guardianFirstStep===null)raceState.guardianFirstStep=zStep
  if(reading.buffered_offline&&raceState.offlineQueueDepth>0)raceState.offlineQueueDepth-=1
 }

 if(ready&&typeof refreshWorld==='function')refreshWorld()
 const activeEl=typeof document!=='undefined'?document.activeElement:null
 const editingForm=Boolean(page==='alerts'&&activeEl&&typeof activeEl.closest==='function'&&activeEl.closest('aside form, #qrInput'))
 if(!editingForm)renderUI()
 if($('dialog')&&$('dialog').open&&inspectedZoneIndex===idx){
  if(inspectedSensorId!=null&&typeof detail==='function')detail(inspectedSensorId,idx,true)
  else inspect(idx,inspectedTitle||updated.label,true)
 }
}

async function hydrateFromBackend(){
 if(isStandalonePreview()||typeof fetch!=='function'){liveMode='mock';updateStatusBadge();return false}
 try{
  const verSnap=[...zoneIngestVer]
  const [ovRes,hRes]=await Promise.allSettled([
   apiJson('/api/dashboard/overview',{},12000),
   apiJson('/api/health',{},12000)
  ])
  if(ovRes.status!=='fulfilled'||!ovRes.value)throw new Error('overview unavailable')
  const ov=ovRes.value
  if(hRes.status==='fulfilled'&&hRes.value){
   healthInfo=hRes.value
   if(healthInfo.edge_simulator&&healthInfo.edge_simulator.hardware_lease_active){
    hardwareLeaseUntilMs=Math.max(hardwareLeaseUntilMs,Date.now()+(healthInfo.edge_simulator.hardware_lease_remaining_sec||120)*1000)
   }
  }
  liveMode='live'
  applyOverview(ov,verSnap)
  updateStatusBadge()
  renderUI()

  // Warm up fresh empty DB only when no hardware lease or active scenario is present
  if((ov.total_readings_ingested||0)===0&&!(ov.active_scenario&&ov.active_scenario.running)&&!isHardwareLeaseActive()){
   apiJson('/api/simulate/scenario',{method:'POST',body:JSON.stringify({scenario:'normal',speed_sec:0.08,steps:6})},8000).catch(()=>{})
  }

  const batchId=ov.batch_id||'PADDY-2026-01'
  const histVerSnap=[...zoneIngestVer]
  const [histRes,alRes,inspRes,benchRes]=await Promise.allSettled([
   apiJson('/api/batches/'+encodeURIComponent(batchId)+'/history?limit=120',{},20000),
   apiJson('/api/alerts?status=ALL&limit=50',{},20000),
   apiJson('/api/inspections?limit=50',{},20000),
   apiJson('/api/benchmarks',{},20000)
  ])
  if(histRes.status==='fulfilled')applyHistory(histRes.value,histVerSnap)
  if(alRes.status==='fulfilled'&&Array.isArray(alRes.value))alertsData=alRes.value
  if(inspRes.status==='fulfilled'&&Array.isArray(inspRes.value))inspectionsData=inspRes.value
  if(benchRes.status==='fulfilled'&&benchRes.value)benchmarksData=benchRes.value
  if(typeof refreshAdditiveBackendPanels==='function')refreshAdditiveBackendPanels().catch(()=>{})

  renderUI()
  return true
 }catch{
  liveMode='mock'
  updateStatusBadge()
  return false
 }
}

function connectWebSocket(){
 if(isStandalonePreview()||typeof WebSocket!=='function')return
 if(ws&&ws.readyState<=1)return
 try{
  ws=new WebSocket(WS_URL)
  ws.onopen=()=>{
   liveMode='live'
   wsBackoffMs=2000
   updateStatusBadge()
   if(wsPingTimer)clearInterval(wsPingTimer)
   wsPingTimer=setInterval(()=>{if(ws&&ws.readyState===1)ws.send('ping')},15000)
   if(wsNeedsRehydrate){
    wsNeedsRehydrate=false
    hydrateFromBackend().catch(()=>{})
   }
  }
  ws.onmessage=evt=>{
   try{
    const msg=JSON.parse(evt.data)
    const ev=msg.event,d=msg.data
    if(ev==='connected'&&d){
     if(d.hardware_twin&&!isHardwareLeaseActive())hardwareTwin=d.hardware_twin
     if(d.active_scenario)activeScenario=d.active_scenario
     renderUI()
    }else if(ev==='reading_ingested'&&d){
     applyLiveReading(d)
    }else if(ev==='alert_created'&&d){
     alertsData=[d,...alertsData.filter(a=>a.alert_id!==d.alert_id)].slice(0,60)
     if(typeof refreshAdditiveBackendPanels==='function')refreshAdditiveBackendPanels().catch(()=>{})
     if(page==='alerts')renderUI()
    }else if(ev==='wifi_outage_buffering'&&d){
     if(isHardwareLeaseActive())return
     scenario=5
     raceState.offlineQueueDepth=d.offline_queue_depth||0
     activeScenario={...activeScenario,running:true,scenario:d.scenario,steps_completed:d.step,total_steps:d.total_steps,offline_queue_depth:d.offline_queue_depth||0,message:'Wi-Fi outage active — buffered '+(d.offline_queue_depth||0)+' frames'}
     renderUI()
    }else if(ev==='scenario_status'&&d){
     activeScenario=d
     demoLeaseOverride=Boolean(d.running&&d.lease_overridden)
     if(d.running)suppressedScenarioIdx=null
     raceState.offlineQueueDepth=d.offline_queue_depth||0
     const idx=SCENARIO_LIST.findIndex(s=>s.id===d.scenario)
     if(idx>=0&&d.running)scenario=idx
     else if(!d.running){
      if(scenario===5)scenario=0
      if(!d.scenario)raceState={scenario:null,stepCount:0,zoneSteps:{},fixedFirstStep:null,guardianFirstStep:null,faultGuardedCount:0,offlineQueueDepth:0}
     }
     if(!d.running){
      const snap=[...zoneIngestVer]
      apiJson('/api/dashboard/overview').then(ov=>{applyOverview(ov,snap);renderUI()}).catch(()=>{})
      apiJson('/api/alerts?status=ALL&limit=50').then(al=>{if(Array.isArray(al)){alertsData=al;if(page==='alerts')renderUI()}}).catch(()=>{})
     }else renderUI()
    }else if(ev==='inspection_logged'&&d){
     inspectionsData=[d,...inspectionsData.filter(x=>x.inspection_id!==d.inspection_id)]
     if(d.alert_id&&d.linked_alert_status){
      alertsData=alertsData.map(a=>a.alert_id===d.alert_id?{...a,status:d.linked_alert_status}:a)
     }
     if(typeof refreshAdditiveBackendPanels==='function')refreshAdditiveBackendPanels().catch(()=>{})
     if(page==='alerts')renderUI()
    }
   }catch{}
  }
  ws.onerror=()=>{try{ws.close()}catch{}}
  ws.onclose=()=>{
   if(wsPingTimer){clearInterval(wsPingTimer);wsPingTimer=null}
   if(isStandalonePreview())return
   liveMode=overviewData?'reconnecting':'mock'
   wsNeedsRehydrate=true
   updateStatusBadge()
   if(wsReconnectTimer)clearTimeout(wsReconnectTimer)
   const delay=Math.min(30000,wsBackoffMs)+Math.floor(Math.random()*400)
   wsBackoffMs=Math.min(30000,Math.round(wsBackoffMs*1.6))
   wsReconnectTimer=setTimeout(()=>{
    connectWebSocket()
   },delay)
  }
 }catch{
  liveMode='mock'
  updateStatusBadge()
 }
}

function reason(r){
 if(r.alertEn||r.alertTe){
  const en=r.alertEn||'DATA UNAVAILABLE — INSPECT SENSOR'
  const te=r.alertTe||'డేటా లేదు. సెన్సార్‌ను తనిఖీ చేయండి.'
  return L(en,te)
 }
 return [
  L('Stable air and core readings. Continue routine checks.','గాలి, ధాన్యం ఉష్ణోగ్రత స్థిరంగా ఉన్నాయి. తనిఖీలు కొనసాగించండి.'),
  L('Humidity is rising. Check for leaks and measure grain moisture.','తేమ పెరుగుతోంది. లీకులు, ధాన్యంలో తేమ తనిఖీ చేయండి.'),
  L('Heat and humidity are elevated. Inspect this stack now and verify moisture.','వేడి, తేమ ఎక్కువగా ఉన్నాయి. వెంటనే ధాన్యాన్ని తనిఖీ చేయండి.'),
  L('DATA UNAVAILABLE — INSPECT SENSOR','డేటా లేదు. సెన్సార్‌ను తనిఖీ చేయండి.')
 ][r.risk]
}

const badge=r=>{
 const teState=r.fault?'డేటా లేదు':r.riskLevel==='CRITICAL'?'తీవ్ర ప్రమాదం':['తక్కువ','మధ్యస్థం','అధికం','డేటా లేదు'][r.risk]
 return '<b style="color:'+r.color+'">● '+L(ZONE_NAMES[r.i][0],ZONE_NAMES[r.i][1])+' · '+L(r.fault?'DATA UNAVAILABLE':r.state,teState)+'</b>'
}

function go(n){filter=-1;if(ready){refreshWorld();zoom=1;az=0}exploring=false;renderUI();if(typeof scrollTo==='function')scrollTo({top:n*innerHeight,behavior:reduced?'instant':'smooth'})}
function explore(){if(!ready)return;flat=false;page='live';location.hash='live';pos=7;exploring=true;az=0;zoom=1;renderUI()}
$('#tour').onclick=()=>go(0)
$('#explore').onclick=explore
$('#heat').onclick=()=>{manual=true;xray=!xray;chapter(Math.round(pos))}
$('#mode').onclick=()=>{if(!ready){location.reload();return}flat=!flat;exploring=false;location.hash='live';page='live';renderUI()}
onhashchange=()=>{page=keys.includes(location.hash.slice(1))?location.hash.slice(1):'live';renderUI()}

function eyebrowSensorTag(sp){
 if(!sp)return ''
 return sp[3]||''
}

function heroKpis(){
 const airRows=rows.filter(z=>z&&!sensorIsFaulted(z,'air'))
 const temps=airRows.map(z=>Number(z.temp)).filter(n=>Number.isFinite(n)&&n>=MIN_AIR_TEMP&&n<=MAX_AIR_TEMP)
 const rhs=airRows.map(z=>Number(z.rh)).filter(n=>Number.isFinite(n)&&n>=5&&n<=100)
 const co2Rows=[rows[1],rows[2]].filter(z=>z&&!sensorIsFaulted(z,'co2')&&z.gas!==null&&z.gas!==undefined)
 const co2s=co2Rows.map(z=>Number(z.gas)).filter(n=>Number.isFinite(n)&&n>=0&&n<=10000)
 const peakTemp=temps.length?Math.max(...temps):null
 const peakRh=rhs.length?Math.max(...rhs):null
 const peakCo2=co2s.length?Math.max(...co2s):null
 return [
  [fmt(peakTemp,'°C',MAX_AIR_TEMP,MIN_AIR_TEMP),L('Peak Temp','గరిష్ట ఉష్ణోగ్రత')],
  [fmt(peakRh,'%',100,5),L('Peak RH','గరిష్ట తేమ')],
  [fmtPpm(peakCo2),L('Peak CO₂','గరిష్ట CO₂')]
 ]
}

function chapter(i){
 syncLocalizedChrome()
 let keysByStop=[0,0,0,1,4,2,6,7],id=keysByStop[i]
 let te=['','స్క్రోల్ చేస్తే షట్టర్ తెరుచుకుంటుంది. గాలి సెన్సార్లు, కోర్ ప్రోబ్‌లు మరియు CO₂ సెన్సార్లను పరిశీలించండి.','బే A (ZONE-UPPER) పై భాగంలో SHT31 సెన్సార్ గాలి వేడి, తేమ మరియు అంచనా EMC కొలుస్తుంది.','బే B (ZONE-MID) మధ్య భాగంలో SHT31 సెన్సార్ గాలి వేడి, తేమ మరియు అంచనా EMC కొలుస్తుంది.','బేలు A, B, C లలో ధాన్యం బస్తాల లోపల అమర్చిన మూడు DS18B20 కోర్ ప్రోబ్‌లు అంతర్గత వేడిని మరియు గాలితో ఉష్ణోగ్రత తేడాను (ΔT) ముందుగానే గుర్తిస్తాయి.','బే C (ZONE-LOWER) లో కింది గాలి సెన్సార్ మరియు కోర్ ప్రోబ్ వెనుక ధాన్యాన్ని పర్యవేక్షిస్తాయి.','బే B (ZONE-MID) మరియు బే C (ZONE-LOWER) లలో కింద అమర్చిన రెండు CO₂ గ్యాస్ ప్రాక్సీ సెన్సార్లు నిల్వ గాలిలో శ్వాసక్రియ CO₂ (ppm) స్థాయిని పర్యవేక్షిస్తాయి.','అన్ని 8 సెన్సార్లు']
 $('main').className=i===7?'overview':i?'inside':'opening'
 $('#heat').hidden=i<2;$('#heat').className=xray?'on':'';$('#tour').className=exploring?'':'on';$('#explore').className=exploring?'on':''
 $('article').className=i&&i!==7?'box':'';$('article').hidden=i===7
 const whCode=(overviewData&&overviewData.warehouse_id)||'TS-DEMO-01'
 const whDist=(overviewData&&overviewData.district)||'Medchal, Telangana'
 const sp=typeof specs!=='undefined'?specs[id]:null
 const hwChip=i>1&&sp?'<span class=eyebrow-hw>'+safe(eyebrowSensorTag(sp))+'</span>':''
 const stopTitle=i===1
  ?L('Step inside',teTitles[1])
  :i===4
   ?L('Grain Core Probes · Bays A–C','ధాన్యం కోర్ ప్రోబ్‌లు · బేలు A–C')
   :i===6
    ?L('Bay CO₂ Sensors · Mid & Lower','బే CO₂ సెన్సార్లు · మధ్య & కింది బేలు')
    :L(sp?sp[0]:titles[i],sp?sp[5]:teTitles[i])
 const stopDesc=i===1
  ?L('Scroll along the centre aisle to inspect the bay air temp/RH nodes, deep-stack core probes, and CO₂ sensors.',te[1])
  :i===4
   ?L('Three deep-stack DS18B20 stainless core probes across Bays A, B, and C measure internal grain heat and core-vs-ambient thermal delta (ΔT) to catch self-heating early.',te[4])
   :i===6
    ?L('Two low-mounted CO₂ gas proxy sensors in Bay B (ZONE-MID) and Bay C (ZONE-LOWER) monitor stagnant floor-level respiration gases (ppm) for early biological spoilage.',te[6])
    :L(sp?sp[1]:'',sp?sp[6]:te[i])
 $('article').innerHTML=i&&i!==7
  ?'<em class=eyebrow><span>'+safe(whCode)+'</span><span>/</span><span>'+String(i+1).padStart(2,'0')+' / 08</span>'+hwChip+'</em><h1>'+stopTitle+'</h1><p>'+stopDesc+'</p><button class=primary onclick="'+(i===1?'go(2)':'detail('+id+')')+'">'+(i===1?L('View sensors','సెన్సార్లు చూడండి'):L('View live readings','లైవ్ రీడింగ్‌లు'))+'</button>'
  :'<em><i></i> '+safe(whCode)+' &nbsp; / &nbsp; '+safe(whDist)+'</em><h1>Smart <br>Storage<br><b>Guardian</b></h1><div class=metrics>'+heroKpis().map(([v,lbl])=>'<span>'+v+'<small>'+lbl+'</small></span>').join('')+'</div><button class=primary onclick="go(1.22)">'+L('Enter warehouse','లోపలికి వెళ్ళండి')+'</button><span class=cue><i class=mouse>•</i>'+L('Scroll to enter','స్క్రోల్ చేయండి')+'</span>'
 $('#steps').innerHTML=titles.map((v,j)=>{
  const inner=langIndex===2?'<span>'+safe(v)+'</span><small>'+safe(teTitles[j])+'</small>':safe(L(v,teTitles[j]))
  return '<button title="'+safe(v)+'" aria-label="'+safe(v)+'" class="'+(i===j?'on':'')+'" onclick="go('+j+')">'+inner+'</button>'
 }).join('')
 $('#pins').innerHTML=ready?stops[i].map(k=>{
  const s=specs[k],zr=rows[s[2]],sf=sensorIsFaulted(zr,s[4])
  const labelTxt=langIndex===1?s[5]:langIndex===2?((s[8]||s[0])+' · '+(s[7]||s[5])):anchors[k][4]
  const tip=L(s[0],s[5])+' ('+s[3]+') · '+ZONES[s[2]]
  const valTxt=sensorReadingSummary(k)
  const dotCol=sensorPinStatusColor(k)
  return '<button class="pin'+(sf?' pin-fault':'')+'" title="'+safe(tip)+'" onclick="detail('+k+')"><i class=pin-dot style="background:'+dotCol+'"></i><span>'+safe(labelTxt)+'</span><b class=pin-val>'+safe(valTxt)+'</b></button>'
 }).join(''):''
 if(ready&&typeof labelPositions==='function')labelPositions(i)
 $('#dock').hidden=i<2||i===7;$('#dock').innerHTML=dock();$('#steps').hidden=exploring
 $('#hint').hidden=i!==7||!exploring;$('#hint').innerHTML=exploring?L('Drag to rotate · Scroll to zoom · Select a sensor','తిప్పడానికి లాగండి · జూమ్ చేయండి · సెన్సార్‌ను ఎంచుకోండి'):'<button class=primary onclick="explore()">'+L('Explore all eight sensors','అన్ని 8 సెన్సార్లను చూడండి')+'</button>'
}

function twinLedColor(state){
 const st=String(state||'').toUpperCase()
 if(st==='RED'||st==='HIGH')return '#ff6964'
 if(st==='AMBER_FAULT'||st==='DATA_UNAVAILABLE'||st==='SENSOR_FAULT'||st==='FAULT'||st==='OFFLINE'||st==='STUCK')return '#f59e0b'
 if(st==='ORANGE'||st==='MODERATE')return '#ffb443'
 return '#53e5a6'
}
function resolveZoneLed(idx,rawState){
 const r=rows[idx]
 if(r&&(r.fault||r.risk===3))return 'AMBER_FAULT'
 const st=String(rawState||'').toUpperCase()
 if(st==='DATA_UNAVAILABLE'||st==='SENSOR_FAULT'||st==='FAULT'||st==='OFFLINE'||st==='STUCK'||st==='AMBER_FAULT')return 'AMBER_FAULT'
 if(st==='RED'||st==='ORANGE'||st==='GREEN')return st
 const fallback=['GREEN','ORANGE','RED','AMBER_FAULT']
 return fallback[r?r.risk:0]||'GREEN'
}
function twinStatusHtml(){
 const leds=[
  ['U',resolveZoneLed(0,hardwareTwin&&hardwareTwin.led_u),'ZONE-UPPER'],
  ['M',resolveZoneLed(1,hardwareTwin&&hardwareTwin.led_m),'ZONE-MID'],
  ['L',resolveZoneLed(2,hardwareTwin&&hardwareTwin.led_l),'ZONE-LOWER']
 ]
 const buzzerOn=Boolean(hardwareTwin&&hardwareTwin.buzzer_active)||leds.some(([,st])=>st==='RED'||st==='AMBER_FAULT')||rows.some(r=>r.risk===2||r.fault)
 const qDepth=Math.max(activeScenario.offline_queue_depth||0,raceState.offlineQueueDepth||0,liveMode==='mock'&&scenario===5?12:0)
 const ledDots=leds.map(([ch,st,z])=>'<span class=led-chip title="'+z+' LED: '+safe(st)+'"><i style="background:'+twinLedColor(st)+'"></i>'+ch+'</span>').join('')
 return '<small class=twin-bar>ESP32 '+ledDots+' · <b style="color:'+(buzzerOn?'#ff807c':'#53e5a6')+'">'+(buzzerOn?'Buzzer ON':'Quiet')+'</b> · Queue '+qDepth+'</small>'
}

function dockBadge(r){
 if(langIndex!==2)return badge(r)
 const shortBay=['Bay A · బే A','Bay B · బే B','Bay C · బే C'][r.i]
 const shortSt=r.fault?'FAULT · లోపం':r.riskLevel==='CRITICAL'?'Crit · తీవ్రం':['Low · తక్కువ','Mod · మధ్య','High · అధికం','FAULT'][r.risk]
 return '<b style="color:'+r.color+'">● '+shortBay+' · '+shortSt+'</b>'
}

function dock(){
 const backLbl=langIndex===0?'Back outside':langIndex===1?'బయటకు':'Back · బయటకు'
 const filtLbls=langIndex===1?['అన్నీ','అధికం','మధ్యస్థం','లోపాలు']:langIndex===2?['All · అన్నీ','Red · అధికం','Orange · మధ్య','Faults · లోపాలు']:['All','Red','Orange','Faults']
 return twinStatusHtml()+rows.map(r=>'<button onclick="inspect('+r.i+')">'+dockBadge(r)+'</button>').join('')+filtLbls.map((v,i)=>'<button class="'+(filter===[-1,2,1,3][i]?'on':'')+'" onclick="focusRisk('+[-1,2,1,3][i]+')">'+v+'</button>').join('')+'<button onclick="flat=false;go(0)">'+backLbl+'</button>'
}

function focusRisk(n){
 filter=n
 let r=rows.find(r=>r.risk===n)
 if(n>=0&&!r){filter=-1;modal('<h2>'+safe(L('No matching bays','సరిపోలే బేలు లేవు'))+'</h2>'+safe(L('Try triggering a sensor fault or hotspot scenario in Alarm Race & Proof.','అలారం పరీక్షలో సెన్సార్ లోపం లేదా హాట్‌స్పాట్ డెమోను ప్రయత్నించండి.')));return}
 if(!flat)explore()
 if(ready)refreshWorld()
 renderUI()
 if(r)inspect(r.i)
}

function modal(html,keepOpen=false){
 let d=$('dialog')
 d.innerHTML='<button aria-label="Close" onclick="this.parentNode.close()">✕</button>'+html
 if(!keepOpen&&!d.open)d.showModal()
 if(!keepOpen)d.scrollTop=0
}

function vent(r){
 if(r.fault||r.temp===null||r.rh===null)return L('DATA UNAVAILABLE','డేటా లేదు')
 let dew=(t,h)=>{let a=Math.log(Math.max(1,h)/100)+17.625*t/(243.04+t);return 243.04*a/(17.625-a)}
 let inside=r.dew!=null?r.dew:dew(r.temp,r.rh),outside=dew(30,72)
 return inside>outside?L('SAFE TO OPEN VENTS','వెంట్లు తెరవవచ్చు'):L('KEEP DOORS SHUT','తలుపులు మూసి ఉంచండి')
}

function speak(i,v=false){
 let r=rows[i],txt=v?vent(r):ZONE_NAMES[i][0]+'. '+reason(r)
 if(typeof window==='undefined'||!window.speechSynthesis)return alert('Speech unavailable on this device.')
 let voice=speechSynthesis.getVoices().find(a=>a.lang.startsWith('te'))
 if(langIndex&&!voice)return alert('Telugu voice not installed on this device. '+txt)
 speechSynthesis.cancel()
 let u=new SpeechSynthesisUtterance(txt)
 u.lang=langIndex?'te-IN':'en-IN'
 if(langIndex)u.voice=voice
 speechSynthesis.speak(u)
}

function why(r){
 const bars=r.fault?'<p class="fault-note"><b>'+safe(L('Fault Guard Active:','ఫాల్ట్ గార్డ్ అమలులో ఉంది:'))+'</b> '+safe(r.faultReason||L('Sensor missing, stuck, or implausible. Never scored as safe.','సెన్సార్ అందుబాటులో లేదు లేదా తప్పుగా ఉంది. సురక్షితమని చూపబడదు.'))+'</p>'
  :(Array.isArray(r.contributors)&&r.contributors.length
    ?r.contributors.slice(0,4).map(c=>safe(c.factor)+' · '+fmt(c.impact_pct,'%',100,0)+'<small>'+safe(c.value_summary||'')+'</small><progress value="'+(Number(c.impact_pct)||0)+'" max=100></progress>').join('')
    :r.impact.map((v,j)=>L(['Humidity','Core heat','Air proxy'][j],['తేమ','వేడి','గాలి'][j])+' · '+v+'%<progress value="'+v+'" max=100></progress>').join(''))
 const disagree=!r.fault&&r.disagreementFlag&&r.disagreementNote?'<div class="warn-box"><b>'+safe(L('Physics vs. ML Disagreement:','భౌతిక శాస్త్రం vs ML తేడా:'))+'</b> '+safe(r.disagreementNote)+'</div>':''
 return '<p>'+safe(reason(r))+'</p>'+disagree+bars+'<div class=line><button onclick="speak('+r.i+')">◖ '+L('Listen','వినండి')+'</button></div><small>'+safe(getDisclaimer())+'</small>'
}

function batchInfo(r){
 const crop=r.grain_type==='wheat'?L('Wheat','గోధుమ'):L('Paddy','వరి ధాన్యం')
 const rate=r.grain_type==='wheat'?28.5:40.4
 const massNum=Number(r.mass)||0
 return safe(r.id)+' ('+safe(crop)+') · '+safe(r.days)+' '+safe(L('days','రోజులు'))+' · '+safe(r.mass)+' MT<br><small>QR: '+safe(r.qr_code_payload||'SSG:TS-DEMO-01:'+r.id)+'</small>'+safe(L('Estimated stock value','అంచనా నిల్వ విలువ'))+' ₹'+Math.round(massNum*1000*rate).toLocaleString('en-IN')
}

function fmtTimeTick(ts,fallback){
 if(!ts)return fallback
 const s=String(ts)
 const m=s.match(/T(\d{2}:\d{2}(?::\d{2})?)/)
 return m?m[1]+' UTC':s
}

function buildSensorSparkline(r,spec){
 const kind=spec?spec[4]:'air'
 const bad=sensorIsFaulted(r,kind)
 const titleTxt=kind==='core'
  ?L('Core Probe Temp (°C)','ధాన్యం కోర్ ప్రోబ్ ఉష్ణోగ్రత (°C)')
  :kind==='co2'
   ?L('CO₂ Gas Proxy (ppm)','CO₂ గ్యాస్ ప్రాక్సీ (ppm)')
   :L('Air Temp (°C) & Relative Humidity (%)','గాలి ఉష్ణోగ్రత (°C) & సాపేక్ష తేమ (%)')
 if(kind==='co2'&&!zoneHasPhysicalCo2(r.i)){
  return '<div class=spark-card><div class=spark-head><b>'+safe(titleTxt)+'</b><small>'+safe(L('N/A on Bay A','బే A లో లేదు'))+'</small></div><small>'+safe(L('Physical CO₂ sensors are installed in Mid and Lower bays.','భౌతిక CO₂ సెన్సార్లు మధ్య మరియు కింది బేలలో అమర్చబడ్డాయి.'))+'</small></div>'
 }
 const rawPts=Array.isArray(r.histPoints)&&r.histPoints.length?r.histPoints.slice(-24):[]
 const field=kind==='core'?'core':kind==='co2'?'gas':'rh'
 const unit=kind==='core'?'°C':kind==='co2'?' ppm':'%'
 const strokeCol=kind==='core'?'#fb923c':kind==='co2'?'#68eeff':'#51efeb'
 let validPts=rawPts.filter(p=>p&&p[field]!==null&&p[field]!==undefined&&Number.isFinite(Number(p[field])))
 if(!validPts.length&&!bad){
  const curVal=kind==='core'?r.core:kind==='co2'?r.gas:r.rh
  if(curVal!==null&&curVal!==undefined&&Number.isFinite(Number(curVal))){
   validPts=[
    {ts:'prev',[field]:Number(curVal),temp:r.temp},
    {ts:r.timestamp||'now',[field]:Number(curVal),temp:r.temp}
   ]
  }
 }else if(validPts.length===1){
  validPts=[{...validPts[0],ts:'prev'},validPts[0]]
 }
 if(bad||!validPts.length){
  return '<div class=spark-card><div class=spark-head><b>'+safe(titleTxt)+'</b><small>—</small></div><small>'+safe(L('Sparkline paused — sensor telemetry unavailable during fault.','సెన్సార్ లోపం వల్ల గ్రాఫ్ తాత్కాలికంగా నిలిపివేయబడింది.'))+'</small></div>'
 }
 const vals=validPts.map(p=>Number(p[field]))
 const minV=Math.min(...vals),maxV=Math.max(...vals)
 const pad=Math.max(kind==='co2'?20:1.2,(maxV-minV)*0.22)
 const lo=minV-pad,hi=maxV+pad
 const W=330,H=76,padX=8,padY=10
 const toX=(idx,n)=>Number((padX+(n>1?idx*(W-2*padX)/(n-1):(W-2*padX)/2)).toFixed(1))
 const toY=v=>Number((H-padY-((v-lo)/Math.max(1e-6,hi-lo))*(H-2*padY)).toFixed(1))
 const polyPts=vals.map((v,idx)=>toX(idx,vals.length)+','+toY(v)).join(' ')
 const lastX=toX(vals.length-1,vals.length),lastY=toY(vals[vals.length-1])
 let airOverlay=''
 let legendSummary=L('Min ','కనిష్టం ')+minV.toFixed(kind==='co2'?0:1)+unit+' · '+L('Max ','గరిష్టం ')+maxV.toFixed(kind==='co2'?0:1)+unit
 if(kind==='air'){
  const tEntries=validPts.map((p,idx)=>({idx,v:p.temp})).filter(e=>e.v!==null&&e.v!==undefined&&Number.isFinite(Number(e.v))).map(e=>({idx:e.idx,v:Number(e.v)}))
  if(tEntries.length>=2){
   const tVals=tEntries.map(e=>e.v)
   const tMin=Math.min(...tVals),tMax=Math.max(...tVals),tPad=Math.max(1.0,(tMax-tMin)*0.25)
   const tLo=tMin-tPad,tHi=tMax+tPad
   const toTY=v=>Number((H-padY-((v-tLo)/Math.max(1e-6,tHi-tLo))*(H-2*padY)).toFixed(1))
   const tPoly=tEntries.map(e=>toX(e.idx,validPts.length)+','+toTY(e.v)).join(' ')
   airOverlay='<polyline fill="none" stroke="#fbbf24" stroke-width="2" stroke-dasharray="5 3" points="'+tPoly+'"/>'
   legendSummary='RH '+minV.toFixed(1)+'–'+maxV.toFixed(1)+'% · Temp '+tMin.toFixed(1)+'–'+tMax.toFixed(1)+'°C'
  }
 }
 const tStart=fmtTimeTick(validPts[0].ts,L('-'+(validPts.length*5)+'m','గతం'))
 const tEnd=fmtTimeTick(validPts[validPts.length-1].ts,L('Latest','ప్రస్తుతం'))
 return '<div class=spark-card>'+
  '<div class=spark-head><b>'+safe(titleTxt)+'</b><small style="margin:0;color:#9fd6ee">'+safe(legendSummary)+'</small></div>'+
  '<svg viewBox="0 0 '+W+' '+H+'" width="100%" height="76" role="img" aria-label="'+safe(titleTxt)+'">'+
  '<line x1="'+padX+'" y1="'+padY+'" x2="'+(W-padX)+'" y2="'+padY+'" stroke="#ffffff18" stroke-width="1"/>'+
  '<line x1="'+padX+'" y1="'+(H/2)+'" x2="'+(W-padX)+'" y2="'+(H/2)+'" stroke="#ffffff14" stroke-width="1"/>'+
  '<line x1="'+padX+'" y1="'+(H-padY)+'" x2="'+(W-padX)+'" y2="'+(H-padY)+'" stroke="#ffffff18" stroke-width="1"/>'+
  airOverlay+
  '<polyline fill="none" stroke="'+strokeCol+'" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" points="'+polyPts+'"/>'+
  '<circle cx="'+lastX+'" cy="'+lastY+'" r="3.8" fill="'+strokeCol+'" stroke="#081a28" stroke-width="1.5"/>'+
  '</svg>'+
  '<div class=spark-foot><span>'+safe(tStart)+'</span><span>'+safe(validPts.length+' samples · '+tEnd)+'</span></div>'+
  '</div>'
}

function inspect(i,title='Zone readings',keepOpen=false,sensorId=null){
 inspectedZoneIndex=i;inspectedTitle=title;inspectedSensorId=sensorId
 let r=rows[i]
 const spec=(sensorId!=null&&SENSORS[sensorId])?SENSORS[sensorId]:null
 const modeTag=liveMode==='live'?'Live · '+safe((overviewData&&overviewData.warehouse_id)||'TS-DEMO-01'):'Offline Mock · TS-DEMO-01'
 const heading=spec?L(spec[0],spec[5]):title
 const hwTag=spec?' · '+safe(spec[3]):''
 const descHtml=spec?'<p>'+safe(L(spec[1],spec[6]))+'</p>':''
 const cDelta=coreDeltaVal(r)
 const airBad=sensorIsFaulted(r,'air'),coreBad=sensorIsFaulted(r,'core')
 const specBad=spec?sensorIsFaulted(r,spec[4]):r.fault
 const co2ValStr=fmtZoneCo2(r)
 const sensorStrip=spec?'<div class="sensor-focus'+(specBad?' fault':'')+'">'+
  '<small>'+L('Primary Sensor Telemetry','ప్రధాన సెన్సార్ రీడింగ్‌లు')+' · '+safe(spec[3])+' · '+safe(r.zone_id)+'</small><div class=line>'+
  (spec[4]==='air'?[
   [L('Air Temp','గాలి ఉష్ణోగ్రత'),fmt(airBad?null:r.temp,'°C',MAX_AIR_TEMP,MIN_AIR_TEMP)],
   [L('Relative Humidity','సాపేక్ష తేమ'),fmt(airBad?null:r.rh,'%',100,5)],
   [L('Est. EMC (Proxy)','అంచనా EMC'),fmt(r.fault?null:r.emc,'%',35,0)]
  ]:spec[4]==='core'?[
   [L('Grain Core Temp','ధాన్యం కోర్ ఉష్ణోగ్రత'),fmt(coreBad?null:r.core,'°C',MAX_PROBE_TEMP,MIN_PROBE_TEMP)],
   [L('Core vs Ambient ΔT','కోర్ − గాలి తేడా'),fmtDelta(cDelta)],
   [L('Air Temp','గాలి ఉష్ణోగ్రత'),fmt(airBad?null:r.temp,'°C',MAX_AIR_TEMP,MIN_AIR_TEMP)]
  ]:[
   [L('CO₂ Gas Proxy','CO₂ గ్యాస్ ప్రాక్సీ'),co2ValStr],
   [L('Relative Humidity','సాపేక్ష తేమ'),fmt(airBad?null:r.rh,'%',100,5)],
   [L('Dew-Point Margin','డ్యూ మార్జిన్'),fmt(r.fault?null:r.margin,'°C',50,-10)]
  ]).map(([k,val])=>'<div class=box style="padding:11px"><small>'+safe(k)+'</small><b>'+safe(val)+'</b></div>').join('')+'</div></div>':''
 const complementaryCards=spec
  ?(spec[4]==='air'?[
    [L('Grain Core Temp','ధాన్యం కోర్ ఉష్ణోగ్రత'),fmt(coreBad?null:r.core,'°C',MAX_PROBE_TEMP,MIN_PROBE_TEMP)],
    [L('Core vs Ambient ΔT','కోర్ − గాలి తేడా'),fmtDelta(cDelta)],
    [L('CO₂ Gas Proxy','CO₂ గ్యాస్ ప్రాక్సీ'),co2ValStr],
    [L('Dew-Point Margin','డ్యూ మార్జిన్'),fmt(r.fault?null:r.margin,'°C',50,-10)]
   ]:spec[4]==='core'?[
    [L('Relative Humidity','సాపేక్ష తేమ'),fmt(airBad?null:r.rh,'%',100,5)],
    [L('Est. EMC (Proxy)','అంచనా EMC'),fmt(r.fault?null:r.emc,'%',35,0)],
    [L('CO₂ Gas Proxy','CO₂ గ్యాస్ ప్రాక్సీ'),co2ValStr],
    [L('Dew-Point Margin','డ్యూ మార్జిన్'),fmt(r.fault?null:r.margin,'°C',50,-10)]
   ]:[
    [L('Air Temp','గాలి ఉష్ణోగ్రత'),fmt(airBad?null:r.temp,'°C',MAX_AIR_TEMP,MIN_AIR_TEMP)],
    [L('Grain Core Temp','ధాన్యం కోర్ ఉష్ణోగ్రత'),fmt(coreBad?null:r.core,'°C',MAX_PROBE_TEMP,MIN_PROBE_TEMP)],
    [L('Core vs Ambient ΔT','కోర్ − గాలి తేడా'),fmtDelta(cDelta)],
    [L('Est. EMC (Proxy)','అంచనా EMC'),fmt(r.fault?null:r.emc,'%',35,0)]
   ])
  :[
   [L('Air Temp','గాలి ఉష్ణోగ్రత'),fmt(airBad?null:r.temp,'°C',MAX_AIR_TEMP,MIN_AIR_TEMP)],
   [L('Relative Humidity','సాపేక్ష తేమ'),fmt(airBad?null:r.rh,'%',100,5)],
   [L('Grain Core Temp','ధాన్యం కోర్ ఉష్ణోగ్రత'),fmt(coreBad?null:r.core,'°C',MAX_PROBE_TEMP,MIN_PROBE_TEMP)],
   [L('Core vs Ambient ΔT','కోర్ − గాలి తేడా'),fmtDelta(cDelta)],
   [L('CO₂ Gas Proxy','CO₂ గ్యాస్ ప్రాక్సీ'),co2ValStr],
   [L('Est. EMC (Proxy)','అంచనా EMC'),fmt(r.fault?null:r.emc,'%',35,0)],
   [L('Dew-Point Margin','డ్యూ మార్జిన్'),fmt(r.fault?null:r.margin,'°C',50,-10)]
  ]
 const physicsStrip='<div class="line '+(r.fault?'fault':'')+'">'+complementaryCards.map(([k,val])=>'<div class=box style="padding:11px"><small>'+safe(k)+'</small>'+safe(val)+'</div>').join('')+'</div>'
 const mlLabel=r.fault?L('— (Withheld)','— (నిలిపివేయబడింది)'):fmtPctProb(r.mlProb)
 const phase1Badges=typeof renderPhase1DrawerBadges==='function'?renderPhase1DrawerBadges(r):''
 modal(
  '<em>'+modeTag+' · '+safe(r.zone_id)+hwTag+'</em><h2>'+safe(heading)+'</h2>'+descHtml+badge(r)+phase1Badges+sensorStrip+physicsStrip+
  '<h3>'+L('Risk Score','ప్రమాద స్కోరు')+' · '+fmt(r.fault?null:r.score,' / 100',100,0)+' &nbsp;·&nbsp; 12h ML · '+safe(mlLabel)+'</h3>'+
  buildSensorSparkline(r,spec)+
  why(r)+'<hr><h3>'+L('Forecast','అంచనా')+' · '+(liveMode==='live'?L('6h Linear + 12h RF + ARIMA','6 గం. లీనియర్ + 12 గం. RF + ARIMA'):L('simulated','సిమ్యులేటెడ్'))+'</h3>'+
  '<div class=line>'+[6,12,24].map(n=>'<button class="'+(hours===n?'on':'')+'" onclick="forecast('+i+','+n+')">'+n+' '+L('h','గం.')+'</button>').join('')+'</div>'+
  '<p id=outlook></p>'+
  (typeof renderPhase3ArimaPanel==='function'?renderPhase3ArimaPanel(r):'')+
  '<details><summary>'+safe(L('How this alert was made','ఈ హెచ్చరిక ఎలా తయారైంది'))+'</summary>'+safe(L('Fault Guard → Magnus-Tetens & ASABE EMC Physics → 6h Linear Forecast → Random Forest 12h Classifier → Bilingual Explanation.','ఫాల్ట్ గార్డ్ → మాగ్నస్-టెటెన్స్ & ASABE EMC భౌతిక శాస్త్రం → 6 గం. అంచనా → Random Forest 12 గం. మోడల్ → ద్విభాషా వివరణ.'))+'<p>'+safe(L('Faulty, null, stuck, or implausible probes are isolated as DATA UNAVAILABLE before scoring.','తప్పు, నిలిచిన లేదా లేని సెన్సార్లు స్కోర్ చేయకముందే డేటా లేదు గా వేరుచేయబడతాయి.'))+'</p></details>'+
  '<hr><h3>'+L('Ventilation advisor','వెంటిలేషన్ సలహా')+'</h3><b>'+vent(r)+'</b>'+
  '<small>'+safe(L('Indoor dew point:','లోపలి డ్యూ పాయింట్:'))+' '+fmt(r.fault?null:r.dew,'°C',60,-20)+' '+safe(L('vs. Outdoor baseline (30°C / 72% RH).','vs బయటి ఆధారం (30°C / 72% RH).'))+'</small>'+
  '<div class=line><button onclick="speak('+i+',true)">'+L('Listen','వినండి')+'</button></div>'+
  '<hr><h3>'+safe(L('Inspection priority','తనిఖీ ప్రాధాన్యత'))+' · '+(r.fault?safe(L('Inspect sensor now','సెన్సార్‌ను వెంటనే తనిఖీ చేయండి')):ordered().indexOf(r)+1)+'</h3>'+batchInfo(r)+
  '<div class=line><button class=primary onclick="selected='+i+';document.querySelector(\'dialog\').close();location.hash=\'alerts\';renderUI()">'+safe(L('Log inspection','తనిఖీ నమోదు చేయి'))+'</button></div>',
  keepOpen
 )
 forecast(i,hours)
 if(!keepOpen&&typeof fetchZoneArimaForecast==='function')fetchZoneArimaForecast(r.zone_id,i)
}

function forecast(i,h){
 hours=h
 let r=rows[i]
 const el=$('#outlook')
 if(!el)return
 if(r.fault){el.textContent=L('DATA UNAVAILABLE — Forecast suppressed during sensor fault.','డేటా లేదు — సెన్సార్ లోపం వల్ల అంచనా నిలిపివేయబడింది.');return}
 if(r.forecastTemp6h!=null&&r.forecastRh6h!=null){
  const scale=h/6
  const projT=Number(Math.min(MAX_AIR_TEMP,Math.max(MIN_AIR_TEMP,r.temp+(r.forecastTemp6h-r.temp)*scale)).toFixed(1))
  const projRh=Number(Math.min(100,Math.max(5,r.rh+(r.forecastRh6h-r.rh)*scale)).toFixed(1))
  const mlTxt=r.mlProb!=null?' · '+L('12h RF risk prob','12 గం. RF ప్రమాద సంభావ్యత')+' '+fmtPctProb(r.mlProb):''
  el.textContent=h+' '+L('h outlook:','గం. అంచనా:')+' '+projT+'°C · '+projRh+'% RH'+mlTxt+' · '+L('Current:','ప్రస్తుతం:')+' '+r.state
  return
 }
 let k=h/6*(i===0?0:1),next=make(i,r.temp+.5*k,Math.min(100,r.rh+2*k),r.gas,r.core+k)
 el.textContent=h+' '+L('h','గం.')+' · '+next.temp+'°C · '+next.rh+'% RH · '+fmt(next.score,'/100')+' '+L('risk. Current','ప్రమాదం. ప్రస్తుతం')+' '+r.state+' / '+L('Outlook','అంచనా')+' '+next.state
}

function ordered(){return [...rows].sort((a,b)=>b.risk-a.risk)}

function sensorCards2D(){
 return SENSORS.map((s,id)=>{
  const r=rows[s[2]]
  if(filter>=0&&r.risk!==filter)return ''
  const sf=sensorIsFaulted(r,s[4])
  const cDelta=coreDeltaVal(r)
  const metricLine=sf
   ?'DATA UNAVAILABLE · —'
   :s[4]==='air'
    ?'Temp '+fmt(r.temp,'°C',MAX_AIR_TEMP,MIN_AIR_TEMP)+' · RH '+fmt(r.rh,'%',100,5)+' · Est. EMC '+fmt(r.emc,'%',35,0)
    :s[4]==='core'
     ?'Core '+fmt(r.core,'°C',MAX_PROBE_TEMP,MIN_PROBE_TEMP)+' · ΔT '+fmtDelta(cDelta)+' · Air '+fmt(r.temp,'°C',MAX_AIR_TEMP,MIN_AIR_TEMP)
     :'CO₂ / Gas Proxy '+fmtPpm(r.gas)+' · '+fmt(r.rh,'%',100,5)
  const cardColor=sensorPinStatusColor(id)
  const cardState=sf?L('DATA UNAVAILABLE','డేటా లేదు'):L(r.subSensorOnlyFault?'Live':r.state,r.subSensorOnlyFault?'లైవ్':r.riskLevel==='CRITICAL'?'తీవ్ర ప్రమాదం':['తక్కువ','మధ్యస్థం','అధికం','డేటా లేదు'][r.risk])
  return '<section class="box sensor-card '+(sf?'fault':'')+'">'+
   '<div class=line style="margin:0 0 6px;justify-content:space-between"><span class=pill>'+safe(s[3])+'</span><b style="color:'+cardColor+'">● '+safe(r.zone_id)+' · '+cardState+'</b></div>'+
   '<h3>'+safe(L(s[0],s[5]))+'</h3>'+
   '<p style="font-size:15px;font-weight:650;color:#7df4ff;margin:6px 0 8px">'+safe(metricLine)+'</p>'+
   '<small>'+safe(L(s[1],s[6]))+'</small>'+
   '<div class=line style="margin:10px 0 0"><button onclick="inspect('+s[2]+',\''+safe(s[0])+'\',false,'+id+')">'+L('View readings','రీడింగ్‌లు చూడండి')+'</button></div>'+
   '</section>'
 }).join('')
}

function renderUI(){
 syncLocalizedChrome()
 $('#hint').hidden=!exploring||page!=='live'||flat
 const navEn=['Live Silo View','Alarm Race & Proof','Alerts & Log','Telangana Demo']
 const navTe=['లైవ్ గిడ్డంగి','అలారం పరీక్ష','హెచ్చరికలు','తెలంగాణ డెమో']
 $('nav').innerHTML=keys.map((k,i)=>{
  if(langIndex===2){
   return '<a class="nav-bi '+(page===k?'on':'')+'" href="#'+k+'"><span>'+navEn[i]+'</span><small>'+navTe[i]+'</small></a>'
  }
  return '<a class="'+(page===k?'on':'')+'" href="#'+k+'">'+(langIndex===1?navTe[i]:navEn[i])+'</a>'
 }).join('')
 let still=flat||page!=='live'
 document.body.classList.toggle('static',still||exploring)
 $('main').hidden=still
 $('aside').hidden=!still
 if($('#mode'))$('#mode').textContent=flat?(langIndex===0?'3D':langIndex===1?'3D వీక్షణ':'3D'):(langIndex===0?'2D':langIndex===1?'2D వీక్షణ':'2D')
 if(still){
  const scrollPos=$('aside').scrollTop
  const opsBar='<div class=line style="margin:0 0 12px;justify-content:space-between"><button class=primary type=button onclick="openOps()">'+safe(L('Warehouse Insights & Planner','గిడ్డంగి విశ్లేషణ & ప్రణాళిక'))+'</button><div class=qd-inline>'+quickDemoButtonsHtml(true)+'</div></div>'
  $('aside').innerHTML=opsBar+(page==='race'?race():page==='alerts'?logs():page==='telangana'?region():
   '<em>'+safe((overviewData&&overviewData.warehouse_id)||'TS-DEMO-01')+' · '+(liveMode==='live'?L('Live','లైవ్'):L('Offline Mock','ఆఫ్‌లైన్ డెమో'))+'</em><h1>'+L('8 Physical Sensors · 2D View','8 భౌతిక సెన్సార్లు · 2D వీక్షణ')+'</h1><div class=line>'+dock()+'</div><div class="grid sensor-grid">'+sensorCards2D()+'</div><h2>'+L('Zone Risk Summary','జోన్ ప్రమాద సారాంశం')+'</h2><div class=grid>'+ordered().filter(r=>filter<0||r.risk===filter).map(r=>'<section class="box '+(r.fault?'fault':'')+'">'+badge(r)+'<h2>'+fmt(r.fault?null:r.score,' / 100',100,0)+'</h2><small>Temp '+fmt(sensorIsFaulted(r,'air')?null:r.temp,'°C',MAX_AIR_TEMP,MIN_AIR_TEMP)+' · RH '+fmt(sensorIsFaulted(r,'air')?null:r.rh,'%',100,5)+' · Core '+fmt(sensorIsFaulted(r,'core')?null:r.core,'°C',MAX_PROBE_TEMP,MIN_PROBE_TEMP)+' ('+fmtDelta(coreDeltaVal(r))+') · CO₂ '+safe(fmtZoneCo2(r))+'</small>'+why(r)+'<button onclick="inspect('+r.i+')">'+L('Zone details','జోన్ వివరాలు')+'</button></section>').join('')+'</div>')
  if(page!=='live')$('aside').scrollTop=scrollPos
  return
 }
 chapter(Math.round(pos))
}

function renderBenchmarkCard(){
 if(!benchmarksData||!benchmarksData.available||!benchmarksData.metrics){
  return '<div class=box><h3>'+safe(L('Quantitative Benchmark Scorecard','పరిమాణాత్మక బెంచ్‌మార్క్ స్కోర్‌కార్డ్'))+'</h3><small>'+safe(L('Connect to the FastAPI backend to load verified benchmark metrics.','ధృవీకరించిన బెంచ్‌మార్క్ గణాంకాలను లోడ్ చేయడానికి FastAPI బ్యాకెండ్‌కు కనెక్ట్ అవ్వండి.'))+'</small></div>'
 }
 const suite=benchmarksData.metrics.heldout_scenario_suite||{}
 const fx=suite.fixed_threshold_baseline||{},gd=suite.smart_storage_guardian||{}
 const creep=suite.detection_lead_time&&suite.detection_lead_time.humidity_creep||{}
 const hs=suite.detection_lead_time&&suite.detection_lead_time.hotspot_mid||{}
 const fpr=suite.false_alarm_rate_normal_plus_gusts||{}
 const fs=suite.sensor_fault_safety_rate||{}
 return '<div class=box><em>'+safe(L('Verified Report','ధృవీకరించిన నివేదిక'))+' · '+safe(benchmarksData.source_file||'backend/reports/benchmark_metrics.json')+'</em><h3>'+safe(L('Fixed-Threshold Baseline vs. Smart Storage Guardian','స్థిర పరిమితి అలారం vs స్మార్ట్ స్టోరేజ్ గార్డియన్'))+'</h3>'+
  '<table class=bench><thead><tr><th>'+safe(L('Validation Metric','పరీక్షా ప్రమాణం'))+'</th><th>'+safe(L('Fixed (35°C / 75% RH)','స్థిర అలారం (35°C / 75% RH)'))+'</th><th>'+safe(L('Smart Guardian (Physics + RF)','స్మార్ట్ గార్డియన్ (భౌతిక శాస్త్రం + RF)'))+'</th></tr></thead><tbody>'+
  '<tr><td>'+safe(L('Humidity Creep Early Lead','తేమ పెరుగుదల ముందస్తు హెచ్చరిక'))+'</td><td>0.00 hrs</td><td><b>+'+fmt(creep.lead_time_hours,' hrs',200,0)+'</b> ('+safe(creep.lead_time_steps??'—')+' '+safe(L('steps','దశలు'))+')</td></tr>'+
  '<tr><td>'+safe(L('Mid-Zone Hot Spot Lead','మధ్య జోన్ హాట్‌స్పాట్ ముందస్తు గుర్తింపు'))+'</td><td>0.00 hrs</td><td><b>+'+fmt(hs.lead_time_hours,' hrs',200,0)+'</b> ('+safe(hs.lead_time_steps??'—')+' '+safe(L('steps','దశలు'))+')</td></tr>'+
  '<tr><td>'+safe(L('False-Alarm Rate (Normal + Gusts)','తప్పుడు అలారం రేటు (సాధారణం + గాలి)'))+'</td><td>'+fmtPctProb(fpr.fixed_threshold_fpr)+' ('+safe(L('Gusts','గాలి'))+' '+fmtPctProb(fpr.fixed_threshold_gust_false_alarm_rate)+')</td><td><b>'+fmtPctProb(fpr.guardian_fpr)+'</b> ('+safe(L('Gusts','గాలి'))+' <b>'+fmtPctProb(fpr.guardian_gust_false_alarm_rate)+'</b>)</td></tr>'+
  '<tr><td>'+safe(L('Precision / Recall / F1','ఖచ్చితత్వం / రీకాల్ / F1'))+'</td><td>'+fmtPctProb(fx.precision)+' / '+fmtPctProb(fx.recall)+' / '+fmtPctProb(fx.f1_score)+'</td><td><b>'+fmtPctProb(gd.precision)+'</b> / <b>'+fmtPctProb(gd.recall)+'</b> / <b>'+fmtPctProb(gd.f1_score)+'</b></td></tr>'+
  '<tr><td>'+safe(L('Sensor Fault Safety Rate','సెన్సార్ లోప భద్రతా రేటు'))+'</td><td>'+fmt(fs.fixed_threshold_safe_handling_pct,'%',100,0)+'</td><td><b>'+fmt(fs.guardian_safe_handling_pct,'%',100,0)+'</b> ('+safe(fs.fault_intervals_evaluated??'—')+' '+safe(L('faults guarded','లోపాలు నిరోధించబడ్డాయి'))+')</td></tr>'+
  '</tbody></table><small>'+safe(getDisclaimer())+'</small></div>'
}

function race(){
 const isSuppressed=Boolean(liveMode==='live'&&activeScenario&&activeScenario.suppressed_by_hardware_lease)
 const isRunning=Boolean(activeScenario&&activeScenario.running)
 const buttons=SCENARIO_LIST.map((s,i)=>{
  const isOn=liveMode==='live'
   ?(!isSuppressed&&suppressedScenarioIdx===null&&((isRunning&&activeScenario.scenario===s.id)||(!isRunning&&activeScenario.scenario===s.id&&scenario===i)))
   :scenario===i
  return '<button class="'+(isOn?'on':'')+'" onclick="simulate('+i+',false)">'+safe(L(s.label,s.te||s.label))+'</button>'
 }).join('')
  +(isRunning?'<button onclick="stopScenario()">■ '+safe(L('Stop','ఆపు'))+' ('+safe(Number(activeScenario.steps_completed)||0)+'/'+safe(Number(activeScenario.total_steps)||16)+')</button>':'')
  +(liveMode==='live'&&(demoLeaseOverride||activeScenario.lease_overridden)?'<button class=primary onclick="resumeLiveHardware()">'+safe(L('Resume Live ESP32','ESP32 లైవ్ కొనసాగించు'))+'</button>':'')
 if(liveMode==='live'){
  const focus=rows.find(r=>r.fault)||rows.find(r=>r.riskLevel==='CRITICAL')||rows.find(r=>r.risk>=2)||rows.find(r=>r.risk===1)||rows[1]
  const guardianActive=!focus.fault&&(focus.risk===1||focus.risk===2||focus.riskLevel==='MODERATE'||focus.riskLevel==='HIGH'||focus.riskLevel==='CRITICAL')
  const fixedTxt=isRunning&&raceState.fixedFirstStep!=null
   ?L('Cycle #'+raceState.fixedFirstStep,'దశ #'+raceState.fixedFirstStep)
   :(focus.fixedTriggered?L('Triggered','ట్రిగ్గర్ అయింది'):L('Silent','నిశ్శబ్దం'))
  const guardTxt=isRunning&&raceState.guardianFirstStep!=null
   ?L('Cycle #'+raceState.guardianFirstStep,'దశ #'+raceState.guardianFirstStep)
   :focus.fault
    ?L('Fault Guarded','లోపం వేరుచేయబడింది')
    :guardianActive
     ?(focus.fixedTriggered?L('Triggered','ట్రిగ్గర్ అయింది'):L('Early Warning Triggered','ముందస్తు హెచ్చరిక'))
     :L('Monitoring','పర్యవేక్షణలో')
  const leaseBanner=isSuppressed
   ?'<div class=lease-banner><span>'+safe(activeScenario.message||L('Simulation suppressed — live ESP32 hardware priority lease active.','సిమ్యులేషన్ నిలిపివేయబడింది — లైవ్ ESP32 హార్డ్‌వేర్ ప్రాధాన్యత అమలులో ఉంది.'))+'</span><button class=primary onclick="simulate('+(suppressedScenarioIdx!==null?suppressedScenarioIdx:2)+',true)">'+L('Pause ESP32 & Run Scenario','ESP32 ఆపి డెమో నడపండి')+'</button></div>'
   :(demoLeaseOverride||activeScenario.lease_overridden)
    ?'<div class=lease-banner><span>'+safe(L('Demo Scenario Active · Live ESP32 priority lease paused for scenario run.','డెమో నడుస్తోంది · ESP32 లైవ్ తాత్కాలికంగా ఆపబడింది.'))+'</span><button onclick="resumeLiveHardware()">'+L('Resume Live ESP32','ESP32 లైవ్ కొనసాగించు')+'</button></div>'
    :''
  const leadHeadline=isRunning&&raceState.offlineQueueDepth>0
   ?L('Wi-Fi outage active — '+raceState.offlineQueueDepth+' readings buffered locally','Wi-Fi అంతరాయం — '+raceState.offlineQueueDepth+' రీడింగ్‌లు స్థానికంగా నిల్వ చేయబడ్డాయి')
   :isRunning&&raceState.faultGuardedCount>0
   ?L('Fault Guard isolated '+raceState.faultGuardedCount+' sensor fault frames as DATA UNAVAILABLE','ఫాల్ట్ గార్డ్ '+raceState.faultGuardedCount+' లోప ఫ్రేమ్‌లను డేటా లేదు గా వేరుచేసింది')
   :isRunning&&raceState.guardianFirstStep!=null&&raceState.fixedFirstStep!=null&&raceState.fixedFirstStep>=raceState.guardianFirstStep
   ?L('Guardian warned '+(raceState.fixedFirstStep-raceState.guardianFirstStep)+' cycles ahead of static alarm','స్థిర అలారం కంటే '+(raceState.fixedFirstStep-raceState.guardianFirstStep)+' దశలు ముందుగానే గార్డియన్ హెచ్చరించింది')
   :isRunning&&raceState.guardianFirstStep!=null
   ?L('Guardian warned at Cycle #'+raceState.guardianFirstStep+' while Fixed Alarm remained silent','స్థిర అలారం నిశ్శబ్దంగా ఉన్నప్పుడే గార్డియన్ దశ #'+raceState.guardianFirstStep+' వద్ద హెచ్చరించింది')
   :guardianActive
   ?(focus.fixedTriggered?L('Live hazard active on '+focus.zone_id+' ('+focus.state+' · '+fmt(focus.score,'/100',100,0)+') — immediate ventilation/inspection required',focus.zone_id+' లో ప్రత్యక్ష ప్రమాదం ('+fmt(focus.score,'/100',100,0)+') — తక్షణ తనిఖీ అవసరం'):L('Guardian Early Warning active on '+focus.zone_id+' ('+focus.state+') ahead of static 35°C / 75% RH alarm','స్థిర 35°C / 75% RH అలారం కంటే ముందే '+focus.zone_id+' లో గార్డియన్ ముందస్తు హెచ్చరిక అమలులో ఉంది'))
   :(activeScenario.message||L('Select any scenario above to stream real telemetry through FastAPI + Risk Engine + WebSocket.','FastAPI + రిస్క్ ఇంజిన్ + WebSocket ద్వారా లైవ్ డేటా పరీక్షించడానికి పై డెమోను ఎంచుకోండి.'))
  return '<em>'+safe(L('Live Stream','లైవ్ స్ట్రీమ్'))+' · '+safe(API_LABEL)+'</em><h1>'+L('Alarm race & proof','అలారం పరీక్ష')+'</h1><div class=line>'+buttons+'</div>'+leaseBanner+
   '<div class=grid>'+
   '<div class=box>'+safe(L('Fixed-Threshold Static Alarm','స్థిర-పరిమితి సాధారణ అలారం'))+'<h2>'+safe(fixedTxt)+'</h2><small>'+safe(L('Triggers only when T > 35.0°C or RH > 75.0% · Focus:','T > 35.0°C లేదా RH > 75.0% అయినప్పుడే ట్రిగ్గర్ అవుతుంది · జోన్:'))+' '+safe(focus.zone_id)+'</small></div>'+
   '<div class="box '+(focus.fault?'fault':'')+'">'+safe(L('Smart Storage Guardian (Physics + RF)','స్మార్ట్ స్టోరేజ్ గార్డియన్ (భౌతిక శాస్త్రం + RF)'))+'<h2>'+safe(guardTxt)+'</h2><small>'+badge(focus)+' · '+safe(L('Risk','ప్రమాదం'))+' '+fmt(focus.fault?null:focus.score,'/100',100,0)+' · 12h ML '+fmtPctProb(focus.mlProb)+'</small></div>'+
   '</div><h3>'+safe(leadHeadline)+'</h3>'+renderBenchmarkCard()
 }
 let stream=Array.from({length:121},(_,j)=>[scenario===2?28+j*.09:28,scenario===1?60+j*.16:scenario===3&&j%6===1?82:60,scenario===4&&j>=30])
 let fixed=stream.findIndex(([t,h,f])=>!f&&(t>35||h>75))
 let smart=stream.findIndex(([t,h,f],j)=>f||j>0&&(t>32&&stream[j-1][0]>32||h>68&&stream[j-1][1]>68))
 let time=j=>j<0?L('No alarm','అలారం లేదు'):j+' '+L('min','నిమి.')
 return '<em>'+safe(L('Offline Preview · 120 minutes','ఆఫ్‌లైన్ ప్రివ్యూ · 120 నిమిషాలు'))+'</em><h1>'+L('Alarm race','అలారం పరీక్ష')+'</h1><div class=line>'+buttons+'</div><div class=grid>'+
  [[L('Fixed alarm','స్థిర అలారం'),L('Above 35°C or 75% RH','35°C లేదా 75% RH పైన')],[L('Guardian rules','గార్డియన్ నియమాలు'),L('Two consecutive samples above 32°C or 68% RH, or a sensor fault','వరుసగా రెండు రీడింగ్‌లు 32°C లేదా 68% RH పైన, లేదా సెన్సార్ లోపం')]].map(([v,desc],i)=>'<div class=box>'+safe(v)+'<h2>'+safe(time(i?smart:fixed))+'</h2><small>'+safe(desc)+'</small></div>').join('')+
  '</div><h3>'+(scenario===5?safe(L('12 readings queued locally · simulated outage','12 రీడింగ్‌లు స్థానికంగా నిల్వ చేయబడ్డాయి · ఆఫ్‌లైన్ డెమో'))+' <button onclick="simulate(0)">'+safe(L('Restore connection','కనెక్షన్ పునరుద్ధరించు'))+'</button>':safe(smart>=0&&fixed>=0?L('Guardian leads by '+(fixed-smart)+' simulated minutes','గార్డియన్ '+(fixed-smart)+' నిమిషాలు ముందుగా హెచ్చరించింది'):smart>=0?L('Fault identified by Guardian only','లోపాన్ని గార్డియన్ మాత్రమే గుర్తించింది'):fixed>=0?L('Only the fixed alarm triggered','స్థిర అలారం మాత్రమే ట్రిగ్గర్ అయింది'):L('Neither alarm triggered','ఏ అలారం ట్రిగ్గర్ కాలేదు')))+'</h3>'+
  renderBenchmarkCard()
}

function stopScenario(){
 demoLeaseOverride=false
 suppressedScenarioIdx=null
 raceState={scenario:null,stepCount:0,zoneSteps:{},fixedFirstStep:null,guardianFirstStep:null,faultGuardedCount:0,offlineQueueDepth:0}
 if(liveMode==='live'){
  apiJson('/api/simulate/scenario',{method:'POST',body:JSON.stringify({scenario:'stop'})}).then(st=>{activeScenario=st;renderUI()}).catch(()=>{})
 }
}

function resumeLiveHardware(){
 demoLeaseOverride=false
 suppressedScenarioIdx=null
 scenario=-1
 raceState={scenario:null,stepCount:0,zoneSteps:{},fixedFirstStep:null,guardianFirstStep:null,faultGuardedCount:0,offlineQueueDepth:0}
 if(liveMode==='live'){
  hardwareLeaseUntilMs=Date.now()+HARDWARE_LEASE_MS
  apiJson('/api/simulate/scenario',{method:'POST',body:JSON.stringify({scenario:'resume_hardware'})}).then(st=>{
   activeScenario=st
   const snap=[...zoneIngestVer]
   return apiJson('/api/dashboard/overview').then(ov=>{applyOverview(ov,snap);renderUI()})
  }).catch(()=>renderUI())
 }else renderUI()
}

function simulate(n,forceOverride=false){
 if(quickDemoPreset)stopQuickDemo(true)
 filter=-1
 raceState={scenario:SCENARIO_LIST[n]?SCENARIO_LIST[n].id:'normal',stepCount:0,zoneSteps:{},fixedFirstStep:null,guardianFirstStep:null,faultGuardedCount:0,offlineQueueDepth:0}
 if(liveMode==='live'&&SCENARIO_LIST[n]){
  const useOverride=Boolean(forceOverride)
  if(useOverride)demoLeaseOverride=true
  apiJson('/api/simulate/scenario',{
   method:'POST',
   body:JSON.stringify({scenario:SCENARIO_LIST[n].id,speed_sec:0.4,steps:16,override_hardware_lease:useOverride})
  }).then(st=>{
   activeScenario=st
   if(st&&st.suppressed_by_hardware_lease){
    demoLeaseOverride=false
    suppressedScenarioIdx=n
    scenario=-1
   }else{
    suppressedScenarioIdx=null
    scenario=n
    demoLeaseOverride=Boolean(st&&st.running&&st.lease_overridden)
   }
   renderUI()
  }).catch(()=>{demoLeaseOverride=false;renderUI()})
  renderUI()
  return
 }
 suppressedScenarioIdx=null
 scenario=n
 const mockFrames=[[28,60,440,28],[33,78,690,37],[39,62,740,43],[28,60,440,28],[null,null,null,null],[28,60,440,28],[28,61,435,28],[145,99,500,145]]
 rows[1]=make(1,...(mockFrames[n]||mockFrames[0]))
 if(n===6){rows[1]=make(1,null,null,null,null);rows[1].faultReason='Stuck sensor detected (0 variance).'}
 if(ready)refreshWorld()
 renderUI()
}

function pickAlertForInspection(alertId,zoneId){
 selectedAlertId=alertId?String(alertId):''
 const zIdx=ZONES.indexOf(zoneId)
 if(zIdx>=0)selected=zIdx
 renderUI()
}

function logs(){
 let r=rows[selected]||rows[0]
 const filteredAlerts=alertsData.filter(a=>alertStatusFilter==='ALL'||a.status===alertStatusFilter)
 const statusLabel=st=>({ALL:L('ALL','అన్నీ'),OPEN:L('OPEN','తెరిచి ఉన్నవి'),ACKNOWLEDGED:L('ACKNOWLEDGED','ధృవీకరించినవి'),RESOLVED:L('RESOLVED','పరిష్కరించినవి')}[st]||st)
 const alertCards=liveMode==='live'
  ?(filteredAlerts.length
    ?filteredAlerts.slice(0,25).map(a=>{
     const isF=a.risk_level==='DATA_UNAVAILABLE'||a.data_status!=='VALID'
     const color=isF?'#f59e0b':a.risk_level==='CRITICAL'?'#ef4444':a.risk_level==='HIGH'?'#ff6964':a.risk_level==='MODERATE'?'#ffb443':'#53e5a6'
     const msg=L(a.alert_english||'Inspection required.',a.alert_telugu||'తనిఖీ అవసరం.')
     const scVal=a.risk_score??a.physics_score
     const safeAlertId=Number.isFinite(Number(a.alert_id))?Number(a.alert_id):0
     return '<div class="box '+(isF?'fault':'')+'">'+
      '<div class=line style="margin:0 0 8px"><b style="color:'+color+'">● #'+safe(a.alert_id)+' · '+safe(a.zone_id)+' · '+(isF?safe(L('DATA UNAVAILABLE','డేటా లేదు')):safe(a.risk_level))+'</b><span class="pill '+safe(a.status).toLowerCase()+'">'+safe(statusLabel(a.status))+'</span></div>'+
      '<small>'+safe(L('Risk','ప్రమాదం'))+' '+fmt(isF?null:scVal,'/100',100,0)+' · 12h ML '+fmtPctProb(isF?null:a.ml_risk_prob_12h)+' · '+safe(L('Est. EMC','అంచనా EMC'))+' '+fmt(isF?null:a.estimated_emc_pct,'%',35,0)+'</small>'+
      (typeof renderExplainableAlertBlock==='function'?renderExplainableAlertBlock(a):'<p>'+safe(msg)+'</p>')+
      (a.status!=='RESOLVED'?'<button onclick="pickAlertForInspection('+safeAlertId+',\''+safe(a.zone_id)+'\')">'+safe(L('Link to inspection','తనిఖీకి జతచేయి'))+'</button>':'')+
      '</div>'
    }).join('')
    :'<div class=box><p>'+safe(L('No '+alertStatusFilter.toLowerCase()+' alerts recorded yet.','ఇంకా హెచ్చరికలు నమోదు కాలేదు.'))+'</p></div>')
  :ordered().filter(x=>x.risk>0).map(x=>'<div class="box '+(x.fault?'fault':'')+'">'+badge(x)+why(x)+'<button onclick="selected='+x.i+';renderUI()">'+safe(L('Select zone','జోన్ ఎంచుకోండి'))+'</button></div>').join('')

 const records=liveMode==='live'
  ?inspectionsData
  :readLocalLogs().filter(x=>x.id===r.id)
 const openAlerts=alertsData.filter(a=>a.status!=='RESOLVED').slice(0,20)
 const filterBar=liveMode==='live'?'<div class=line>'+['ALL','OPEN','ACKNOWLEDGED','RESOLVED'].map(st=>'<button class="'+(alertStatusFilter===st?'on':'')+'" onclick="alertStatusFilter=\''+st+'\';renderUI()">'+safe(statusLabel(st))+'</button>').join('')+'</div>':''

 return '<em>'+(liveMode==='live'?safe(L('Live Audit Log','లైవ్ ఆడిట్ చిట్టా'))+' · '+safe((overviewData&&overviewData.warehouse_id)||'TS-DEMO-01'):safe(L('Offline Mock · TS-DEMO-01','ఆఫ్‌లైన్ డెమో · TS-DEMO-01')))+'</em><h1>'+L('Alerts & inspection log','హెచ్చరికలు & తనిఖీలు')+'</h1>'+
  (typeof renderInspectionPriorityQueueCard==='function'?renderInspectionPriorityQueueCard():'')+
  filterBar+
  '<div class=grid><div>'+alertCards+'</div>'+
  '<div class=box><h2>'+safe(L('Batch & QR lookup','బ్యాచ్ & QR శోధన'))+'</h2>'+
  '<select aria-label="Zone" onchange="selected=this.selectedIndex;renderUI()">'+rows.map((x,idx)=>'<option '+(idx===selected?'selected':'')+'>'+safe(x.zone_id)+' — '+safe(x.id)+'</option>').join('')+'</select>'+
  '<p>'+batchInfo(r)+'</p>'+
  '<div class=line><input id=qrInput placeholder="'+safe(L('Batch ID or QR (SSG:TS-DEMO-01:PADDY-2026-01)','బ్యాచ్ ID లేదా QR (SSG:TS-DEMO-01:PADDY-2026-01)'))+'" value="'+safe(r.qr_code_payload||r.id)+'"><button type=button onclick="lookupBatch()">'+safe(L('Lookup','శోధించు'))+'</button></div>'+
  '<label>'+safe(L('Scan QR from photo','ఫోటో నుండి QR స్కాన్ చేయండి'))+'<input style="width:100%" type=file accept="image/*" onchange="scanQr(this)"></label>'+
  '<small>'+safe(L('Use Lookup or the list if your browser lacks BarcodeDetector QR support.','మీ బ్రౌజర్‌లో QR స్కానర్ లేకపోతే శోధించు లేదా జాబితాను ఉపయోగించండి.'))+'</small><hr>'+
  '<form onsubmit="saveLog(event)">'+
  '<input name=inspector_name required placeholder="'+safe(L('Inspector name (e.g. R. Srinivas)','తనిఖీదారు పేరు (ఉదా: ఆర్. శ్రీనివాస్)'))+'" maxlength=120 value="'+safe(localStorage.guardianInspector||'')+'">'+
  (liveMode==='live'?'<select name=alert_id aria-label="Linked alert"><option value="">'+safe(L('— Routine check (no linked alert) —','— సాధారణ తనిఖీ (హెచ్చరిక జత చేయలేదు) —'))+'</option>'+openAlerts.map(a=>'<option value="'+safe(a.alert_id)+'" '+(String(a.alert_id)===selectedAlertId?'selected':'')+'>#'+safe(a.alert_id)+' · '+safe(a.zone_id)+' · '+safe(a.risk_level)+'</option>').join('')+'</select>':'')+
  '<select name=finding><option value="Dry grain — no caking">'+safe(L('Dry grain — no caking','పొడి ధాన్యం — గడ్డకట్టడం లేదు'))+'</option><option value="Moisture / damp sacks found">'+safe(L('Moisture / damp sacks found','తడి / తేమ బస్తాలు కనిపించాయి'))+'</option><option value="Warm core / hot spot">'+safe(L('Warm core / hot spot','వేడి ధాన్యం కోర్ / హాట్‌స్పాట్'))+'</option><option value="Sensor wiring / hardware issue">'+safe(L('Sensor wiring / hardware issue','సెన్సార్ వైరింగ్ / హార్డ్‌వేర్ సమస్య'))+'</option></select>'+
  '<textarea name=action_taken required placeholder="'+safe(L('Action taken / notes (e.g. Opened vents, re-seated probe)','తీసుకున్న చర్య / గమనికలు (ఉదా: వెంట్లు తెరిచాము)'))+'" maxlength=1800></textarea>'+
  '<input type=file name=photo accept="image/*" capture=environment>'+
  '<select name=alert_status><option value="RESOLVED">'+safe(L('Resolved','పరిష్కరించబడింది'))+'</option><option value="ACKNOWLEDGED">'+safe(L('Acknowledged','ధృవీకరించబడింది'))+'</option></select>'+
  '<button class=primary>'+(liveMode==='live'?safe(L('Save Inspection to Backend','తనిఖీని బ్యాకెండ్‌లో సేవ్ చేయి')):safe(L('Save on this device','ఈ పరికరంలో సేవ్ చేయి')))+'</button>'+
  (saveFeedback?'<small style="color:#53e5a6;margin-top:6px">'+safe(saveFeedback)+'</small>':'')+
  '</form><hr><h3>'+safe(L('Inspection history','తనిఖీ చరిత్ర'))+'</h3>'+
  records.map(x=>{
   const photoSrc=safePhotoUrl(x.photo_data_url||x.photo)
   return '<p><b>'+safe(x.inspector_name||'Supervisor')+'</b> · '+safe(x.zone_id||'')+' · '+safe(x.created_at||x.date||'')+(x.alert_id?' · '+safe(L('Alert','హెచ్చరిక'))+' #'+safe(x.alert_id)+' → '+safe(x.linked_alert_status||''):'')+'<br>'+safe(x.finding||'')+' — '+safe(x.action_taken||x.note||'')+'</p>'+(photoSrc?'<img alt="Inspection" src="'+photoSrc+'">':'')
  }).join('')+
  (records.length?'':safe(L('No inspections saved yet.','ఇంకా తనిఖీలు సేవ్ కాలేదు.')))+
  '</div></div>'+
  (typeof renderTraceabilityPanel==='function'?renderTraceabilityPanel():'')
}

async function lookupBatch(codeStr){
 const raw=(codeStr||($('#qrInput')&&$('#qrInput').value)||'').trim()
 if(!raw)return
 if(liveMode==='live'){
  try{
   const b=await apiJson('/api/batches/'+encodeURIComponent(raw))
   batchDetailData=b
   const zIdx=ZONES.indexOf(b.zone_id)
   if(zIdx>=0)selected=zIdx
   saveFeedback='Verified QR batch '+b.batch_id+' ('+b.grain_type+', '+b.qty_mt+' MT, '+b.open_alert_count+' open alerts).'
   renderUI()
   return
  }catch{
   alert('Batch/QR not found on backend: '+raw)
   return
  }
 }
 const i=rows.findIndex(r=>r.id===raw||r.qr_code_payload===raw)
 if(i>=0){selected=i;renderUI()}else alert('Unknown batch: '+raw)
}

async function scanQr(input){
 try{
  let [code]=await new BarcodeDetector({formats:['qr_code']}).detect(await createImageBitmap(input.files[0]))
  await lookupBatch(code.rawValue)
 }catch{
  alert('QR unavailable or unknown batch. Use Lookup or select from the list.')
 }
}

async function compressPhoto(file){
 if(!file||!file.size)return null
 let img=await createImageBitmap(file),c=document.createElement('canvas')
 c.width=Math.min(720,img.width);c.height=Math.round(c.width*img.height/img.width)
 c.getContext('2d').drawImage(img,0,0,c.width,c.height)
 const dataUrl=c.toDataURL('image/jpeg',0.7)
 if(dataUrl.length>1900000)throw new Error('Compressed photo exceeds 2 MB limit.')
 return dataUrl
}

async function saveLog(e){
 e.preventDefault()
 saveFeedback=''
 const fd=new FormData(e.target)
 const inspectorName=String(fd.get('inspector_name')||'Supervisor').trim()
 if(inspectorName)localStorage.guardianInspector=inspectorName
 const finding=String(fd.get('finding')||'').trim()
 const actionTaken=String(fd.get('action_taken')||fd.get('note')||'Routine inspection logged.').trim()
 const alertStatus=String(fd.get('alert_status')||fd.get('state')||'RESOLVED').toUpperCase()==='ACKNOWLEDGED'?'ACKNOWLEDGED':'RESOLVED'
 const alertIdRaw=String(fd.get('alert_id')||'').trim()
 const alertId=alertIdRaw?Number(alertIdRaw):null
 const zoneId=(rows[selected]&&rows[selected].zone_id)||'ZONE-MID'
 const batchId=(overviewData&&overviewData.batch_id)||'PADDY-2026-01'

 try{
  const photoDataUrl=await compressPhoto(fd.get('photo'))
  if(liveMode==='live'){
   const created=await apiJson('/api/inspections',{
    method:'POST',
    body:JSON.stringify({
     alert_id:alertId,batch_id:batchId,zone_id:zoneId,
     inspector_name:inspectorName,finding,action_taken:actionTaken,
     photo_data_url:photoDataUrl,alert_status:alertStatus
    })
   })
   inspectionsData=[created,...inspectionsData.filter(x=>x.inspection_id!==created.inspection_id)]
   if(created.alert_id&&created.linked_alert_status){
    alertsData=alertsData.map(a=>a.alert_id===created.alert_id?{...a,status:created.linked_alert_status}:a)
   }
   selectedAlertId=''
   saveFeedback='Inspection #'+created.inspection_id+' saved to backend.'
   renderUI()
   return
  }
  const localItem={id:batchId,zone_id:zoneId,inspector_name:inspectorName,finding,action_taken:actionTaken,note:actionTaken,photo:photoDataUrl||'',state:alertStatus,date:new Date().toLocaleString()}
  localStorage.guardianLogs=JSON.stringify([localItem,...readLocalLogs()])
  saveFeedback='Saved locally (offline preview).'
  renderUI()
 }catch(err){
  alert('Could not save inspection: '+(err&&err.message?err.message:err))
 }
}

function region(){
 const list=(overviewData&&Array.isArray(overviewData.simulated_telangana_regions)&&overviewData.simulated_telangana_regions.length
  ?overviewData.simulated_telangana_regions
  :FALLBACK_REGIONS).filter(r=>r.is_simulated===true)
 const riskColor={LOW:'#53e5a6',MODERATE:'#ffc372',HIGH:'#ff807c'}
 return '<div class=banner>'+safe(L("SIMULATED DEMO DATA — Modeled on TGSWC's 5 Regional Offices (Not Connected to Live Government Facilities)","సిమ్యులేటెడ్ డెమో డేటా — TGSWC యొక్క 5 ప్రాంతీయ కార్యాలయాల నమూనా (ప్రత్యక్ష ప్రభుత్వ గిడ్డంగులకు కనెక్ట్ కాలేదు)"))+'</div>'+
  '<h1>'+L('Telangana network','తెలంగాణ గిడ్డంగులు')+'</h1>'+
  '<div class=grid>'+list.map(r=>
   '<div class=box>'+
   '<span class="sim-chip">'+safe(r.demo_badge||L('SIMULATED DEMO DATA','సిమ్యులేటెడ్ డెమో డేటా'))+'</span>'+
   '<h3>'+safe(r.region_office)+' · <small style="display:inline;color:'+(riskColor[r.simulated_risk_level]||'#53e5a6')+'">'+safe(r.simulated_risk_level)+' ('+safe(L('simulated','సిమ్యులేటెడ్'))+')</small></h3>'+
   '<small>'+safe(r.name)+'</small>'+
   '<p style="margin:10px 0 6px"><span style="color:#ff807c">'+(r.simulated_red_count??0)+' '+safe(L('High','అధికం'))+'</span> · <span style="color:#ffc372">'+(r.simulated_orange_count??0)+' '+safe(L('Moderate','మధ్యస్థం'))+'</span> · '+(r.simulated_fault_count??0)+' '+safe(L('Faults','లోపాలు'))+'</p>'+
   '<small>'+safe(L('Temp','ఉష్ణోగ్రత'))+' '+fmt(r.simulated_temp_c,'°C',MAX_AIR_TEMP,MIN_AIR_TEMP)+' · RH '+fmt(r.simulated_humidity_pct,'%',100,5)+' · '+safe(L('Est. EMC','అంచనా EMC'))+' '+fmt(r.simulated_emc_proxy_pct,'%',35,0)+' ('+safe(L('Environmental Proxy','పర్యావరణ ప్రాక్సీ'))+') · '+r.qty_mt+' MT</small>'+
   '<p style="font-size:13px;margin-top:8px">'+safe(r.status_note||'')+'</p>'+
   '</div>'
  ).join('')+'</div>'+
  '<div class=box><em>'+safe(L('Design estimate','డిజైన్ అంచనా'))+'</em><h2>'+safe(L('About 70% lower hardware and labour cost','సుమారు 70% తక్కువ హార్డ్‌వేర్ & కూలీ ఖర్చు'))+'</h2><p>'+safe(L('Eight physical sensors (3 bay air Temp/RH nodes, 3 deep-stack DS18B20 core probes, and 2 low-mounted CO₂ gas proxy sensors) cover all three bays without wiring every individual sack.','ఎనిమిది భౌతిక సెన్సార్లు (3 గాలి ఉష్ణోగ్రత/తేమ సెన్సార్లు, 3 లోతైన DS18B20 కోర్ ప్రోబ్‌లు, 2 CO₂ గ్యాస్ ప్రాక్సీ సెన్సార్లు) ప్రతి బస్తాకు వైరింగ్ లేకుండానే మూడు బేలను పర్యవేక్షిస్తాయి.'))+'</p><details><summary>'+safe(L('How the estimate works','ఈ అంచనా ఎలా లెక్కించబడింది'))+'</summary>'+safe(L('For every ₹100 in a fully instrumented design, the proposed shared layout assumes ₹30. Actual installed costs need field quotes.','పూర్తి స్థాయి సెన్సార్ ఏర్పాటులో ప్రతి ₹100 ఖర్చుకు, ఈ భాగస్వామ్య డిజైన్ ₹30గా అంచనా వేస్తుంది. వాస్తవ ఖర్చుకు క్షేత్ర స్థాయి కోట్‌లు అవసరం.'))+'</details><br><button class=primary onclick="explore()">'+L('Explore all 8 sensors','అన్ని 8 సెన్సార్లను చూడండి')+'</button></div>'
}

history.scrollRestoration='manual'
addEventListener('load',()=>{
 if(!ready){flat=true;liveMode='mock';updateStatusBadge();renderUI()}
 else if(!flat&&page==='live'){pos=Math.max(0,Math.min(7,+new URLSearchParams(location.search).get('shot')||0));scrollTo(0,pos*innerHeight);chapter(Math.round(pos))}
 hydrateFromBackend().then(ok=>{if(ok)connectWebSocket()})
})
