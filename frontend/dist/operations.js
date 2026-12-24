// Independent Warehouse Insights & Planning Drawer (Bilingual EN / Telugu).
// Preserves 100% of the Three.js scene, camera, navigation, and analytics_ui.js intact.
;(()=>{
const _L=(en,te)=>(typeof L==='function'?L(en,te):en)
const _safe=v=>(typeof safe==='function'?safe(v):String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'))

const CODE_LABELS={
 HUMIDITY_RISE:['Humidity Rise','తేమ పెరుగుదల'],
 TEMPERATURE_RISE:['Temperature Rise','ఉష్ణోగ్రత పెరుగుదల'],
 GAS_RISE:['CO₂ Gas Rise','CO₂ గ్యాస్ పెరుగుదల'],
 UNUSUAL_COMBINATION:['Unusual Reading Combination','అసాధారణ రీడింగ్ కలయిక'],
 HOTSPOT:['Localized Hotspot','స్థానిక హాట్‌స్పాట్'],
 LOW_DEW_MARGIN:['Low Dew-Point Margin','తక్కువ డ్యూ-పాయింట్ మార్జిన్'],
 CHECK_SENSOR:['Check Sensor','సెన్సార్‌ను తనిఖీ చేయండి'],
 SAFETY_FLOOR_OVERRIDDEN:['Safety Rule Override','భద్రతా నియమం అమలు']
}
const RISK_LABELS={
 LOW:['LOW','తక్కువ'],
 MODERATE:['MODERATE','మధ్యస్థం'],
 HIGH:['HIGH','అధికం'],
 CRITICAL:['CRITICAL','తీవ్ర ప్రమాదం'],
 DATA_UNAVAILABLE:['DATA UNAVAILABLE','డేటా లేదు']
}
const COST_ITEMS=[
 ['ESP32','ESP32 కంట్రోలర్'],
 ['3 air sensors','3 గాలి సెన్సార్లు'],
 ['3 probe sensors','3 కోర్ ప్రోబ్ సెన్సార్లు'],
 ['Gas sensor','గ్యాస్ సెన్సార్'],
 ['Moisture meter','తేమ మీటర్'],
 ['Power & backup','పవర్ & బ్యాకప్'],
 ['Housing & wiring','హౌసింగ్ & వైరింగ్'],
 ['Setup & calibration','ఏర్పాటు & కాలిబ్రేషన్']
]

const d=document.createElement('dialog')
d.id='operations'
d.innerHTML=`<style>
#operations{width:min(560px,100%);font-size:14px;line-height:1.48}
#operations summary{font-weight:650;cursor:pointer;padding:12px 0;color:#98e7fb}
#operations details{border-top:1px solid #ffffff30;padding-bottom:8px}
#operations h2{margin:8px 0 12px}#operations p{margin:8px 0;color:#c4dae7}
#operations input,#operations select,#operations textarea{min-width:0;width:100%;color:white;background:#17384a;border:1px solid #456173;padding:9px;border-radius:8px}
#operations label{display:grid;gap:4px;margin:6px 0;font-size:13px}
#operations .pair{display:grid;grid-template-columns:1fr 1fr;gap:10px}
#operations .block{background:#173244;padding:12px;border-radius:10px;margin:8px 0;overflow-wrap:anywhere}
#operations a,#operations b{color:#9cf2d7}#operations button{margin:4px 4px 4px 0;color:white;background:#1c5163;padding:9px 12px;border-radius:9px}
#operations output{display:block;margin:8px 0;overflow-wrap:anywhere}
#operations .warn{color:#ffc481}#operations .override-note{background:#3a2710;border:1px solid #f59e0b88;color:#ffd89a;padding:8px 10px;border-radius:8px;margin:6px 0;font-size:12.5px}
#operations svg{display:block;width:100%}
@media(max-width:600px){#tools button{padding-inline:6px;font-size:11px}#heat{font-size:11px;padding-inline:6px}}
</style>
<button id="x" style="float:right" aria-label="Close insights"></button><h2 id="opsTitle"></h2>
<p id="opsSub"></p>
<div id="opsQuickDemo" class="qd-inline" style="margin:6px 0 8px"></div>
<button id="refresh"></button><button id="normal"></button>
<output id="notice"></output><div id="zones"></div>
<details open><summary id="sumPlan"></summary>
<div class="pair">
<label><span id="lblAct"></span><select id="act"><option value="dry" id="optDry"></option><option value="air" id="optAir"></option><option value="observe" id="optObs"></option></select></label>
<label><span id="lblDelay"></span><input id="delay" type="number" value="3" min="0" max="23"></label>
<label><span id="lblTemp"></span><input id="temp" type="number" min="-10" max="55" value="23"></label>
<label><span id="lblRh"></span><input id="rh" type="number" min="5" max="99" value="55"></label>
</div>
<button id="weather"></button> <a href="https://open-meteo.com/" target="_blank" rel="noopener">Open-Meteo</a>
<output id="wx"></output>
<div class="pair">
<label><span id="lblTarget"></span><input id="target" type="number" min="35" max="90" value="60"></label>
<label><span id="lblPrice"></span><input id="price" type="number" min="1" max="1000000" value="25000"></label>
</div>
<button id="compare"></button><button id="export" disabled></button>
<output id="result"></output><p id="planNote"></p></details>
<details><summary id="sumFleet"></summary><p id="fleetNote"></p><button id="sites"></button><button id="trial"></button><div id="fleet"></div></details>
<details><summary id="sumWokwi"></summary><div id="opsWokwiSync" style="margin:6px 0"></div><p id="wokwiNote"></p>
<textarea id="serial" rows="3" aria-label="Wokwi serial array"></textarea><button id="import"></button><output id="receipt"></output></details>
<details><summary id="sumSamples"></summary>
<form id="sample"><div class="pair">
<label><span id="lblZone"></span><select name="zone_id"><option>ZONE-UPPER</option><option>ZONE-MID</option><option>ZONE-LOWER</option></select></label>
<label><span id="lblSampleId"></span><input name="sample_id" required maxlength="64"></label>
<label><span id="lblMethod"></span><input name="method" value="Simulation" required></label>
<label><span id="lblMoisture"></span><input name="moisture_pct" type="number" min=".01" max="99.99" step=".01" required></label>
<label><span id="lblInspector"></span><input name="inspector" required></label>
</div><button id="btnSample"></button></form>
<output id="saved"></output><div id="samples"></div>
<label><span id="lblCode"></span><input id="code" value="PADDY-2026-01"></label><button id="trace"></button><output id="log"></output><p id="sampleNote"></p></details>
<details><summary id="sumBudget"></summary>
<p id="lossNote"></p><div class="pair"><label><span id="lblKg"></span><input id="kg" type="number" min="0"></label><label><span id="lblRate"></span><input id="rate" type="number" min="0"></label></div>
<output id="loss"></output><p id="costNote"></p><div class="pair" id="costs"></div><output id="cost"></output><button id="saveCost"></button></details>
<details><summary id="sumEvidence"></summary><output id="validation"></output><a id="paddyLink" href="https://www.scielo.br/j/eagri/a/RpbvQcfvNM48Fxq4p4RywdH/?lang=en" target="_blank" rel="noopener"></a><p id="evidenceNote"></p></details>`
if(document.body&&typeof document.body.append==='function')document.body.append(d)

const by=id=>d.querySelector('#'+id)
const put=(id,value)=>{const el=by(id);if(el)el.textContent=value}
const fmtNum=n=>Number.isFinite(Number(n))?Number(Number(n).toFixed(2)):'—'
const money=n=>'₹'+Number(n).toLocaleString('en-IN')
const post=(path,body)=>apiJson(path,{method:'POST',body:JSON.stringify(body)})
const save=(name,obj)=>{
 if(typeof Blob!=='function'||typeof URL==='undefined')return
 const a=document.createElement('a')
 a.href=URL.createObjectURL(new Blob([JSON.stringify(obj,null,2)],{type:'application/json'}))
 a.download=name+'.json'
 a.click()
 setTimeout(()=>URL.revokeObjectURL(a.href),5000)
}
const bind=(id,out,f)=>{
 const el=by(id)
 if(!el)return
 el.onclick=async()=>{
  el.disabled=true
  try{await f()}catch(e){put(out,String(e&&e.message?e.message:e).slice(0,250))}finally{el.disabled=false}
 }
}

let plan=null,stamp=0,revision=0,normalTimer=null
let lastStationInfo=null,lastPlanResp=null,lastFleetList=null,lastValidation=null,wxMode='example'

function cancelNormalTimer(){
 if(normalTimer){clearTimeout(normalTimer);normalTimer=null}
}

function labelCode(code){
 const pair=CODE_LABELS[code]
 return pair?_L(pair[0],pair[1]):code
}
function labelRisk(level){
 const pair=RISK_LABELS[level]
 return pair?_L(pair[0],pair[1]):level
}

function buildCostInputs(){
 const wrap=by('costs')
 if(!wrap)return
 if(!wrap.querySelector('#c0')){
  wrap.innerHTML=COST_ITEMS.map(([en,te],i)=>'<label><span id="cl'+i+'">'+_safe(_L(en,te))+'</span><input type="number" min="0" id="c'+i+'"></label>').join('')
  for(let i=0;i<COST_ITEMS.length;i++){
   const inp=by('c'+i)
   if(inp)inp.addEventListener('input',calculate)
  }
 }else{
  COST_ITEMS.forEach(([en,te],i)=>put('cl'+i,_L(en,te)))
 }
}

function renderWxStatus(){
 if(wxMode==='live'&&stamp){
  put('wx',_L('Medchal area · weather model · ','మేడ్చల్ ప్రాంతం · వాతావరణ మోడల్ · ')+new Date(stamp*1000).toLocaleString())
 }else if(wxMode==='manual'){
  put('wx',_L('Manual values','మాన్యువల్ విలువలు'))
 }else if(wxMode==='unavailable'){
  put('wx',_L('Weather unavailable. Inputs unchanged. Verify or enter manually.','వాతావరణం అందుబాటులో లేదు. ఇన్‌పుట్‌లు మారలేదు. మాన్యువల్‌గా నమోదు చేయండి.'))
 }else{
  put('wx',_L('Manual example values','మాన్యువల్ ఉదాహరణ విలువలు'))
 }
}

function renderValidationText(){
 if(!lastValidation){
  put('validation',_L('Loading paddy sorption validation…','వరి తేమ ధృవీకరణ లోడ్ అవుతోంది…'))
  return
 }
 if(lastValidation.error){
  put('validation',_L('Report unavailable','నివేదిక అందుబాటులో లేదు'))
  return
 }
 const both=lastValidation.metrics&&lastValidation.metrics.both
 if(both){
  put('validation',_L(
   both.n+' lab values · average absolute EMC error '+both.mae+' percentage points wet basis.',
   both.n+' ల్యాబ్ విలువలు · సగటు EMC తేడా '+both.mae+' శాతం పాయింట్లు (తడి ఆధారం).'
  ))
 }
}

function renderStationZones(info){
 if(!info||!Array.isArray(info.zones))return
 put('notice',info.batch+' · '+info.days+' '+_L('days','రోజులు')+' · '+_L('snapshot','నవీకరణ')+' '+new Date().toLocaleTimeString())
 const metricLabels={
  temperature:_L('Temperature','ఉష్ణోగ్రత'),
  humidity:_L('Humidity','తేమ'),
  gas:_L('Gas proxy','గ్యాస్ ప్రాక్సీ')
 }
 by('zones').innerHTML=info.zones.map((z,i)=>{
  const a=z.analysis||{},r=z.risk||{},s=a.shap
  const codesText=(a.codes||[]).map(labelCode).join(' · ')
  const trendLines=['temperature','humidity','gas'].filter(k=>a[k]).map(k=>
   _safe(metricLabels[k])+' · EWMA '+fmtNum(a[k].ewma)+' · CUSUM '+fmtNum(a[k].cusum)+' · '+_L('ARIMA next','ARIMA తదుపరి')+' '+fmtNum(a[k].next)
  ).join('<br>')
  let shapHtml=''
  if(s&&Array.isArray(s.effects)){
   const overrideBanner=s.safety_floor_overridden
    ?'<div class="override-note"><b>'+_safe(_L('Safety Rule Override Active','భద్రతా నియమం అమలులో ఉంది'))+':</b> '+
     _safe(_L(
      s.override_note_en||'Safety thermal/moisture floor elevated final risk above raw Random Forest probability.',
      s.override_note_te||'భద్రతా ఉష్ణోగ్రత/తేమ నియమం తుది ప్రమాద స్థాయిని ముడి మోడల్ అంచనా కంటే పెంచింది.'
     ))+' ('+_safe(_L('Raw RF','ముడి RF'))+' '+fmtNum((s.raw||0)*100)+'% → '+_safe(_L('Final','తుది'))+' '+fmtNum((s.final_ml_prob||0)*100)+'%)</div>'
    :''
   shapHtml=overrideBanner+'<p>'+_safe(_L(
    'TreeSHAP · raw forest contributions in percentage points before safety rules',
    'TreeSHAP · భద్రతా నియమాలకు ముందు ముడి మోడల్ ప్రభావం (శాతం పాయింట్లు)'
   ))+'</p>'+s.effects.slice(0,4).map(([k,v])=>_safe(k.replaceAll('_',' '))+' '+(v>0?'+':'')+fmtNum(v*100)).join('<br>')
  }
  return '<div class="block"><b>'+(i+1)+' · '+_safe(z.zone)+' · '+_safe(labelRisk(r.risk_level))+' '+fmtNum(r.risk_score)+'</b><br>'+
   _safe(z.source)+' · '+(a.valid??0)+'/'+(a.samples??0)+' '+_safe(_L('range & status checks passed','పరిధి & స్థితి తనిఖీలు పాసయ్యాయి'))+
   '<p>'+_safe(_L(r.alert_english||'',r.alert_telugu||r.alert_english||''))+'</p>'+
   (codesText?'<span class="warn">'+_safe(codesText)+'</span>':'')+
   '<details><summary>'+_safe(_L('Why this score?','ఈ స్కోరు ఎందుకు?'))+'</summary>'+
   _safe(_L('Estimated EMC','అంచనా EMC'))+' '+fmtNum(r.estimated_emc_pct)+'% · '+_safe(_L('Dew margin','డ్యూ మార్జిన్'))+' '+fmtNum(r.condensation_margin_c)+' °C<br>'+
   _safe(_L('Isolation score','అసాధారణత స్కోరు'))+' '+fmtNum(a.isolation)+'<br>'+
   trendLines+shapHtml+'</details></div>'
 }).join('')
 const samplesList=Array.isArray(info.samples)?info.samples:[]
 put('samples',samplesList.length
  ?samplesList.map(x=>[x.zone_id,x.sample_id,x.moisture_pct+'%',x.method].join(' · ')).join(' | ')
  :_L('No manual moisture samples recorded yet.','ఇంకా మాన్యువల్ తేమ నమూనాలు నమోదు కాలేదు.')
 )
}

function renderPlanResult(q){
 if(!q){
  put('result',_L('Select Compare to calculate from the latest readings.','తాజా రీడింగ్‌ల ఆధారంగా లెక్కించడానికి సరిపోల్చండి ఎంచుకోండి.'))
  return
 }
 if(q.status==='DATA_UNAVAILABLE'){
  put('result',_L('Check sensors or run a scenario · ','సెన్సార్లను తనిఖీ చేయండి లేదా డెమో నడపండి · ')+(q.missing||[]).join(', '))
  return
 }
 const line=(s,color)=>'<polyline fill="none" stroke="'+color+'" stroke-width="2.5" points="'+s.scores.map((r,i)=>[i*15,105-Math.max(...r)].join(',')).join(' ')+'"/>'
 const a=q.baseline,b=q.selected
 const title=q.status==='AIR_BLOCKED'
  ?_L('Aeration blocked · no change','వెంటిలేషన్ నిలిపివేయబడింది · మార్పు లేదు')
  :_L('Projected peak score · 24 h','అంచనా గరిష్ట స్కోరు · 24 గంటలు')
 const latestTxt=q.latest_start_h==null
  ?_L('None or not needed','ఏదీ లేదు లేదా అవసరం లేదు')
  :(q.latest_start_h+' '+_L('h','గం.'))
 by('result').innerHTML='<div class="block"><b>'+_safe(title)+'</b><svg viewBox="0 0 360 110">'+line(a,'#ffb468')+line(b,'#68eeff')+'</svg>'+
  '<span style="color:#ffb468">'+_safe(_L('No action','చర్య లేదు'))+' '+Math.max(...a.scores[24])+'</span> · '+
  '<span style="color:#68eeff">'+_safe(_L('Plan','ప్రణాళిక'))+' '+Math.max(...b.scores[24])+'</span>'+
  '<p>'+_safe(_L('Zone-hours above target','లక్ష్యం కంటే ఎక్కువ జోన్-గంటలు'))+' '+a.zone_hours+' → '+b.zone_hours+'<br>'+
  _safe(_L('Inventory exposed','ప్రమాదంలో ఉన్న నిల్వ విలువ'))+' '+money(a.inventory_inr)+' → '+money(b.inventory_inr)+'<br>'+
  _safe(_L('Inspect first','ముందుగా తనిఖీ చేయాల్సింది'))+' · '+_safe(q.inspect_first)+'<br>'+
  _safe(_L('Latest passing start','ఆలస్యం చేయదగిన గరిష్ట సమయం'))+' · '+_safe(latestTxt)+'<br>'+
  _safe(_L('Three final scores','మూడు తుది స్కోర్లు'))+' · '+(q.trial_peaks||[]).map(fmtNum).join(' / ')+'</p></div>'
}

function renderFleetList(list){
 if(!Array.isArray(list))return
 by('fleet').innerHTML=list.map(s=>'<div class="block"><b>'+_safe(s.warehouse)+' · '+_safe(s.batch)+'</b><br>'+
  (s.zones||[]).map(z=>_safe([
   z.zone,z.source,labelRisk(z.status),fmtNum(z.score),z.time||'',
   z.measured==null?'':(_L('Reported moisture','నమోదైన తేమ')+' '+z.measured+'%')
  ].filter(Boolean).join(' '))).join('<br>')+'</div>'
 ).join('')
}

function syncOpsLanguage(){
 put('x',_L('Close ×','మూసివేయి ×'))
 const closeBtn=by('x');if(closeBtn)closeBtn.setAttribute('aria-label',_L('Close insights','విశ్లేషణ మూసివేయి'))
 put('opsTitle',_L('Warehouse insights','గిడ్డంగి విశ్లేషణ'))
 put('opsSub',_L(
  'TS-DEMO-01 · Environmental indicators only. Inspection and testing are required for grain quality decisions.',
  'TS-DEMO-01 · పర్యావరణ సూచికలు మాత్రమే. ధాన్యం నాణ్యత నిర్ణయాలకు భౌతిక తనిఖీ మరియు ల్యాబ్ పరీక్ష అవసరం.'
 ))
 put('refresh',_L('Refresh readings','రీడింగ్‌లు రిఫ్రెష్ చేయి'))
 put('normal',_L('Run normal simulation','సాధారణ డెమో నడపండి'))
 put('sumPlan',_L('Compare actions · 24 hours','చర్యలను సరిపోల్చండి · 24 గంటలు'))
 put('lblAct',_L('Plan','ప్రణాళిక'))
 put('optDry',_L('Drying','ఆరబెట్టడం'))
 put('optAir',_L('Aeration','గాలి ప్రసరణ'))
 put('optObs',_L('No action','చర్య లేదు'))
 put('lblDelay',_L('Delay in hours','ఆలస్యం (గంటల్లో)'))
 put('lblTemp',_L('Outside °C','బయటి ఉష్ణోగ్రత °C'))
 put('lblRh',_L('Outside RH %','బయటి తేమ %'))
 put('weather',_L('Use Medchal weather','మేడ్చల్ వాతావరణం వాడు'))
 put('lblTarget',_L('Target score','లక్ష్య స్కోరు'))
 put('lblPrice',_L('₹ per tonne','టన్నుకు ₹ ధర'))
 put('compare',_L('Compare','సరిపోల్చండి'))
 put('export',_L('Save plan','ప్రణాళిక సేవ్ చేయి'))
 put('planNote',_L(
  'Illustrative drift and treatment assumptions. Exposure assumes equal tonnes per zone. The start window checks only the final hour under three assumptions. No equipment control or dispatch clearance.',
  'ఉదాహరణ మార్పు మరియు చికిత్స అంచనాలు మాత్రమే. ప్రతి జోన్‌కు సమాన టన్నులు ఉన్నాయని భావించబడింది. ఇది పరికరాల నియంత్రణ లేదా డిస్పాచ్ అనుమతి కాదు.'
 ))
 put('sumFleet',_L('Additional warehouses','అదనపు గిడ్డంగులు'))
 put('fleetNote',_L('Separate feeds for each batch. The Telangana map remains illustrative.','ప్రతి బ్యాచ్‌కు ప్రత్యేక ఫీడ్‌లు. తెలంగాణ మ్యాప్ ఉదాహరణ కోసం మాత్రమే.'))
 put('sites',_L('Check feeds','ఫీడ్‌లు చూడు'))
 put('trial',_L('Send two demo frames','రెండు డెమో ఫ్రేమ్‌లు పంపు'))
 put('sumWokwi',_L('Wokwi connection','Wokwi కనెక్షన్'))
 put('wokwiNote',_L(
  'Load tools/wokwi_bridge_extension in Chrome for live Serial sync, use Private Gateway / cloudflared, or paste one complete 3-zone Serial JSON array below. Imported packets take priority over virtual readings for two minutes.',
  'లైవ్ సీరియల్ సింక్ కోసం Chrome లో tools/wokwi_bridge_extension వాడండి, లేదా Private Gateway / cloudflared వాడండి, లేదా పూర్తి 3-జోన్ సీరియల్ JSON శ్రేణిని ఇక్కడ పేస్ట్ చేయండి. ఇంపోర్ట్ చేసిన ప్యాకెట్లు రెండు నిమిషాల పాటు ప్రాధాన్యత పొందుతాయి.'
 ))
 put('import',_L('Import three zones','మూడు జోన్లు ఇంపోర్ట్ చేయి'))
 put('sumSamples',_L('Moisture samples & batch history','తేమ నమూనాలు & బ్యాచ్ చరిత్ర'))
 put('lblZone',_L('Zone','జోన్'))
 put('lblSampleId',_L('Sample ID','నమూనా ID'))
 put('lblMethod',_L('Meter ID or method','మీటర్ ID లేదా పద్ధతి'))
 put('lblMoisture',_L('Wet basis %','తడి ఆధార తేమ %'))
 put('lblInspector',_L('Inspector','తనిఖీదారు'))
 put('btnSample',_L('Record sample','నమూనా నమోదు చేయి'))
 put('lblCode',_L('Batch ID or QR text','బ్యాచ్ ID లేదా QR కోడ్'))
 put('trace',_L('Export batch JSON','బ్యాచ్ JSON డౌన్‌లోడ్'))
 put('sampleNote',_L(
  'Manual entries remain separate from estimated moisture. Exports include inspector details.',
  'మాన్యువల్ నమోదులు అంచనా తేమ నుండి వేరుగా ఉంటాయి. డౌన్‌లోడ్‌లో తనిఖీదారు వివరాలు ఉంటాయి.'
 ))
 put('sumBudget',_L('Loss records & deployment budget','నష్టాల నమోదు & ఏర్పాటు బడ్జెట్'))
 put('lossNote',_L(
  'Enter measured discarded weight and documented prices. Blank values mean unknown. No automatic loss prediction.',
  'కొలిచిన చెడిపోయిన బరువు మరియు ధృవీకరించిన ధరలను నమోదు చేయండి. ఖాళీగా ఉంటే తెలియదు అని అర్థం.'
 ))
 put('lblKg',_L('Discarded kg','తొలగించిన కిలోలు'))
 put('lblRate',_L('Verified ₹ / kg','ధృవీకరించిన ₹ / కిలో'))
 put('costNote',_L(
  'Enter total quoted costs per site in rupees. Include taxes and delivery.',
  'ప్రతి గిడ్డంగికి మొత్తం ఖర్చులను రూపాయలలో నమోదు చేయండి. పన్నులు మరియు డెలివరీని చేర్చండి.'
 ))
 put('saveCost',_L('Export worksheet','వర్క్‌షీట్ డౌన్‌లోడ్'))
 put('sumEvidence',_L('Evidence & field checks','సాక్ష్యం & క్షేత్ర తనిఖీలు'))
 put('paddyLink',_L('Paddy sorption study · Table 5','వరి తేమ పరిశోధన · పట్టిక 5'))
 put('evidenceNote',_L(
  'Reference experiment only. The gas signal in simulation is a proxy. No direct toxin or pest detection.',
  'సూచన ప్రయోగం మాత్రమే. సిమ్యులేషన్‌లోని గ్యాస్ సిగ్నల్ ప్రాక్సీ మాత్రమే. ప్రత్యక్ష విషపదార్థం లేదా పురుగుల గుర్తింపు కాదు.'
 ))
 buildCostInputs()
 renderWxStatus()
 renderValidationText()
 calculate()
 if(lastStationInfo)renderStationZones(lastStationInfo)
 renderPlanResult(lastPlanResp)
 if(lastFleetList)renderFleetList(lastFleetList)
 syncOpsQuickDemo()
}

function syncOpsQuickDemo(){
 const box=by('opsQuickDemo')
 if(box&&typeof quickDemoButtonsHtml==='function')box.innerHTML=quickDemoButtonsHtml(true)
 const wBox=by('opsWokwiSync')
 if(wBox&&typeof wokwiSyncPillHtml==='function')wBox.innerHTML=wokwiSyncPillHtml()
}

function clearPlan(){
 revision++
 plan=null
 lastPlanResp=null
 if(by('export'))by('export').disabled=true
 renderPlanResult(null)
}

async function refresh(){
 cancelNormalTimer()
 clearPlan()
 put('notice',_L('Reading warehouse…','గిడ్డంగి డేటా లోడ్ అవుతోంది…'))
 by('zones').replaceChildren()
 const info=await apiJson('/api/station')
 lastStationInfo=info
 renderStationZones(info)
}

bind('refresh','notice',refresh)
bind('normal','notice',async()=>{
 cancelNormalTimer()
 const s=await post('/api/simulate/scenario',{scenario:'normal',steps:24,speed_sec:0.15})
 put('notice',s.message||_L('Normal simulation started.','సాధారణ డెమో ప్రారంభమైంది.'))
 normalTimer=setTimeout(()=>{
  normalTimer=null
  if(d.open)refresh().catch(e=>put('notice',String(e&&e.message?e.message:e)))
 },4500)
})

for(const id of ['temp','rh','act','delay','price','target']){
 const el=by(id)
 if(el)el.oninput=()=>{
  if(id==='temp'||id==='rh'){stamp=0;wxMode='manual';renderWxStatus()}
  clearPlan()
 }
}

bind('weather','wx',async()=>{
 clearPlan()
 put('wx',_L('Checking current conditions…','ప్రస్తుత వాతావరణం తనిఖీ చేస్తోంది…'))
 try{
  let data
  try{data=await apiJson('/api/weather/medchal',{},6500)}
  catch{
   const u='https://api.open-meteo.com/v1/forecast?latitude=17.63&longitude=78.48&current=temperature_2m,relative_humidity_2m&timeformat=unixtime'
   const r=await fetch(u,{signal:AbortSignal.timeout(7000),referrerPolicy:'no-referrer'})
   const c=(await r.json()).current
   data={temp:c.temperature_2m,rh:c.relative_humidity_2m,ts:c.time}
  }
  if(![data.temp,data.rh,data.ts].every(Number.isFinite)||data.temp<-10||data.temp>55||data.rh<5||data.rh>99||Math.abs(Date.now()/1000-data.ts)>5400)throw Error()
  stamp=data.ts
  by('temp').value=data.temp
  by('rh').value=data.rh
  wxMode='live'
  renderWxStatus()
  clearPlan()
 }catch{
  wxMode='unavailable'
  renderWxStatus()
 }
})

bind('compare','result',async()=>{
 clearPlan()
 const rev=revision
 if(stamp&&Date.now()/1000-stamp>5400)throw Error(_L('Refresh the weather first.','ముందుగా వాతావరణాన్ని రిఫ్రెష్ చేయండి.'))
 const n=id=>{
  if(!by(id).value)throw Error(_L('Fill all settings.','అన్ని విలువలను పూరించండి.'))
  return Number(by(id).value)
 }
 const q=await post('/api/plan',{treatment:by('act').value,delay:n('delay'),outdoor_c:n('temp'),outdoor_rh:n('rh'),target:n('target'),price_per_tonne:n('price')})
 if(rev!==revision)return
 lastPlanResp=q
 if(q.status!=='DATA_UNAVAILABLE'){
  plan={...q,weather_unix:stamp||null,export_snapshot:new Date().toISOString()}
  by('export').disabled=false
 }
 renderPlanResult(q)
})

if(by('export'))by('export').onclick=()=>{if(plan)save('Guardian-plan',plan)}

async function fleet(){
 const list=await apiJson('/api/fleet')
 lastFleetList=list
 renderFleetList(list)
}
bind('sites','fleet',fleet)
bind('trial','fleet',async()=>{
 await post('/api/fleet/demo',{})
 await fleet()
})

bind('import','receipt',async()=>{
 const rows=JSON.parse(by('serial').value)
 if(!Array.isArray(rows)||rows.length!==3||new Set(rows.map(r=>r.zone_id)).size!==3||rows.some(r=>r.source_mode!=='wokwi_esp32')){
  throw Error(_L('Expected one Wokwi JSON array with three distinct zones.','మూడు వేర్వేరు జోన్లతో కూడిన Wokwi JSON శ్రేణి అవసరం.'))
 }
 const r=await post('/api/readings',rows)
 put('receipt',r.accepted+' '+_L('accepted','ఆమోదించబడ్డాయి')+' · '+r.duplicates_skipped+' '+_L('duplicates','నకిలీలు'))
 await refresh()
})

if(by('sample'))by('sample').onsubmit=async e=>{
 e.preventDefault()
 try{
  const r=await post('/api/samples',{...Object.fromEntries(new FormData(e.target)),batch_id:'PADDY-2026-01'})
  put('saved',_L('Saved ','సేవ్ చేయబడింది ')+r.sample_id)
  e.target.reset()
  await refresh()
 }catch(err){
  put('saved',String(err&&err.message?err.message:err).slice(0,160))
 }
}

bind('trace','log',async()=>save('Guardian-history',await apiJson('/api/trace?code='+encodeURIComponent(by('code').value))))

function calculate(){
 const read=id=>{const el=by(id);return el&&el.value!==''&&Number(el.value)>=0?Number(el.value):null}
 const kg=read('kg'),rate=read('rate')
 const values=COST_ITEMS.map((_,i)=>read('c'+i))
 const loss=kg==null||rate==null?null:kg*rate
 const total=values.includes(null)?null:values.reduce((a,b)=>a+b,0)
 put('loss',loss==null?_L('Awaiting measured figures','కొలిచిన విలువల కోసం వేచి ఉంది'):_L('Gross discarded stock value · ','తొలగించిన నిల్వ మొత్తం విలువ · ')+money(loss))
 const missingCnt=values.filter(x=>x===null).length
 put('cost',total==null?_L('Missing '+missingCnt+' quotes',missingCnt+' ధర అంచనాలు ఇంకా నమోదు కాలేదు'):_L('Quoted cost per site · ','ఒక్కో గిడ్డంగికి ఖర్చు · ')+money(total))
 return {kg,rate,grossDiscardedINR:loss,itemsINR:Object.fromEntries(COST_ITEMS.map(([en],i)=>[en,values[i]])),totalINR:total}
}

if(by('saveCost'))by('saveCost').onclick=()=>save('Guardian-worksheet',calculate())
if(by('kg'))by('kg').addEventListener('input',calculate)
if(by('rate'))by('rate').addEventListener('input',calculate)
if(by('x'))by('x').onclick=()=>{cancelNormalTimer();d.close()}
d.addEventListener('close',cancelNormalTimer)

syncOpsLanguage()

window.syncOpsLanguage=syncOpsLanguage
window.syncOpsQuickDemo=syncOpsQuickDemo
window.refreshOpsIfOpen=()=>{
 if(d.open)refresh().catch(e=>put('notice',String(e&&e.message?e.message:e)))
}
window.openOps=()=>{
 syncOpsLanguage()
 if(!d.open)d.showModal()
 d.scrollTop=0
 refresh().catch(e=>{
  const isOfflinePreview=(typeof isStandalonePreview==='function'&&isStandalonePreview())||(typeof liveMode!=='undefined'&&liveMode!=='live')
  put('notice',isOfflinePreview
   ?_L(
     'Standalone 3D visual preview (no live risk engine). Run present.py --offline or start_demo.bat for live analytics, TreeSHAP, and 24h What-If planning.',
     'స్టాండ్అలోన్ 3D విజువల్ ప్రివ్యూ (లైవ్ రిస్క్ ఇంజిన్ లేదు). లైవ్ విశ్లేషణ, TreeSHAP మరియు 24 గం. ప్రణాళిక కోసం present.py --offline లేదా start_demo.bat నడపండి.'
    )
   :String(e&&e.message?e.message:e))
 })
 apiJson('/api/validation/paddy')
  .then(v=>{lastValidation=v;renderValidationText()})
  .catch(()=>{lastValidation={error:true};renderValidationText()})
}
})()
