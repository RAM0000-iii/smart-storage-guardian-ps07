// Smart Storage Guardian (PS-07) — Additive Bilingual Analytics, Priority Queue & Traceability UI Module
// Preserves 100% of existing 3D/2D scene, pins, tabs, and themes.

let traceabilityData=null
let reliabilityData=null
let priorityQueueData=null
let arimaForecastByZone={}
let quickInspectFeedback=''

const RH_TREND_TE_MAP={
 'Rising Rapidly':'వేగంగా పెరుగుతోంది',
 'Rising':'పెరుగుతోంది',
 'Stable':'స్థిరంగా ఉంది',
 'Falling':'తగ్గుతోంది'
}

const COND_TIER_TE_MAP={
 NONE:'ఏమీ లేదు',
 LOW:'తక్కువ',
 MODERATE:'మధ్యస్థం',
 HIGH:'అధికం',
 CRITICAL:'అత్యంత తీవ్రం'
}

const EVENT_TYPE_LABELS={
 BATCH_INTAKE:['Batch Intake','బ్యాచ్ చేరిక'],
 CALIBRATION:['Sensor Calibration','సెన్సార్ కాలిబ్రేషన్'],
 ALERT_RAISED:['Risk Alert Raised','ప్రమాద హెచ్చరిక'],
 ALERT_ACK:['Alert Acknowledged','హెచ్చరిక ధృవీకరణ'],
 INSPECTION:['Physical Inspection','భౌతిక తనిఖీ'],
 CORRECTIVE_ACTION:['Corrective Action','నివారణ చర్య'],
 SENSOR_QUARANTINE:['Sensor Fault Quarantined','సెన్సార్ లోపం వేరుచేయబడింది']
}

async function refreshAdditiveBackendPanels(){
 if(typeof liveMode==='undefined'||liveMode!=='live'||typeof apiJson!=='function')return
 const batchId=(overviewData&&overviewData.batch_id)||'PADDY-2026-01'
 const [trRes,relRes,pqRes]=await Promise.allSettled([
  apiJson('/api/batches/'+encodeURIComponent(batchId)+'/traceability?format=json&limit=80',{},12000),
  apiJson('/api/sensors/reliability',{},12000),
  apiJson('/api/inspections/priority-queue?batch_id='+encodeURIComponent(batchId),{},12000)
 ])
 if(trRes.status==='fulfilled'&&trRes.value)traceabilityData=trRes.value
 if(relRes.status==='fulfilled'&&relRes.value)reliabilityData=relRes.value
 if(pqRes.status==='fulfilled'&&pqRes.value)priorityQueueData=pqRes.value
 if(typeof page!=='undefined'&&page==='alerts'&&typeof renderUI==='function'){
  const active=typeof document!=='undefined'?document.activeElement:null
  const editingForm=Boolean(active&&typeof active.closest==='function'&&active.closest('aside form, #qrInput'))
  if(!editingForm)renderUI()
 }
}

async function fetchZoneArimaForecast(zoneId,zoneIdx){
 if(typeof liveMode==='undefined'||liveMode!=='live'||typeof apiJson!=='function')return
 const batchId=(overviewData&&overviewData.batch_id)||'PADDY-2026-01'
 try{
  const fc=await apiJson('/api/analytics/forecasts?batch_id='+encodeURIComponent(batchId)+'&zone_id='+encodeURIComponent(zoneId),{},12000)
  if(fc&&fc.metrics){
   arimaForecastByZone[zoneId]=fc
   if($('dialog')&&$('dialog').open&&inspectedZoneIndex===zoneIdx){
    if(inspectedSensorId!=null&&typeof detail==='function')detail(inspectedSensorId,zoneIdx,true)
    else if(typeof inspect==='function')inspect(zoneIdx,inspectedTitle||rows[zoneIdx].label,true)
   }
  }
 }catch{}
}

function computeLocalCondTier(r){
 if(r.condensationTier)return r.condensationTier
 if(r.fault||r.temp==null||r.rh==null)return null
 const rh=Math.max(1,Math.min(100,Number(r.rh))),t=Number(r.temp)
 const g=Math.log(rh/100)+(17.625*t)/(243.04+t)
 const td=(243.04*g)/(17.625-g),sp=Math.max(0,t-td)
 return sp<1?'CRITICAL':sp<2?'HIGH':sp<5?'MODERATE':sp<8?'LOW':'NONE'
}

function renderPhase1DrawerBadges(r){
 if(!r)return ''
 const relScore=r.reliabilityScore!=null?Number(r.reliabilityScore):(r.fault?62.0:100.0)
 const relCol=relScore>=90?'#53e5a6':relScore>=70?'#ffb443':'#ff807c'
 const trendEn=r.rhTrendLabel||(r.fault?null:'Stable')
 const trendTe=r.rhTrendLabelTe||(trendEn?RH_TREND_TE_MAP[trendEn]||'స్థిరంగా ఉంది':'')
 const trendCol=trendEn==='Rising Rapidly'?'#ff6964':trendEn==='Rising'?'#ffb443':trendEn==='Falling'?'#68eeff':'#53e5a6'
 const s1=r.rhSlope1h!=null?(r.rhSlope1h>0?'+':'')+Number(r.rhSlope1h).toFixed(2)+'%/h':'0.00%/h'
 const s6=r.rhSlope6h!=null?(r.rhSlope6h>0?'+':'')+Number(r.rhSlope6h).toFixed(2)+'%/h':'0.00%/h'
 const qBadge=r.isQuarantined
  ?'<span class="pill open">'+safe(L('Quarantined: '+(r.quarantineReason||'SENSOR_FAULT'),'వేరుచేయబడింది: '+(r.quarantineReason||'లోపం')))+'</span>'
  :'<span class="pill resolved">'+safe(L('Validated Telemetry','ధృవీకరించిన డేటా'))+'</span>'
 const rhBadge=!r.fault&&trendEn
  ?'<span class=pill style="color:'+trendCol+';border-color:'+trendCol+'66">'+safe(L('RH Trend: '+trendEn,'తేమ ధోరణి: '+trendTe))+' ('+safe(s1)+' · 6h '+safe(s6)+')</span>'
  :''
 const rcBadge=r.reasonCode
  ?'<span class=pill style="color:#ffd580;border-color:#ffd58055">'+safe(r.reasonCode)+'</span>'
  :''

 let phase3Html=''
 if(!r.fault){
  const cTier=computeLocalCondTier(r)||'LOW'
  const cTierTe=r.condensationTierTe||COND_TIER_TE_MAP[cTier]||cTier
  const cCol=cTier==='CRITICAL'||cTier==='HIGH'?'#ff6964':cTier==='MODERATE'?'#ffb443':'#53e5a6'
  const pestSc=r.pestRiskScore!=null?r.pestRiskScore:Math.min(100,Math.max(4,Math.round(((r.gas??450)-430)*0.08+Math.max(0,(r.core??r.temp??28)-29)*5)))
  const spoilSc=r.spoilageRiskScore!=null?r.spoilageRiskScore:Math.min(100,Math.max(6,Math.round(Math.max(0,(r.rh??62)-60)*2.2)))
  const spcDrifts=r.ewmaCusum&&Array.isArray(r.ewmaCusum.active_drift_flags)&&r.ewmaCusum.active_drift_flags.length
   ?r.ewmaCusum.active_drift_flags.join(', ')
   :null
  const hsBadge=r.hotspotConfirmed
   ?'<span class="pill open">'+safe(L('3D Spatial Hotspot Confirmed','3D హాట్‌స్పాట్ నిర్ధారించబడింది'))+'</span>'
   :''
  const spcBadge=spcDrifts
   ?'<span class=pill style="color:#ffb443;border-color:#ffb44366">'+safe(L('EWMA/CUSUM Drift: '+spcDrifts,'EWMA/CUSUM మార్పు: '+spcDrifts))+'</span>'
   :'<span class=pill style="color:#9fd6ee;border-color:#68eeff44">'+safe(L('EWMA/CUSUM: In-Control','EWMA/CUSUM: నియంత్రణలో'))+'</span>'
  phase3Html='<div class=line style="margin:6px 0 2px;gap:6px">'+
   '<span class=pill style="color:'+cCol+';border-color:'+cCol+'66">'+safe(L('Condensation: '+cTier,'కండెన్సేషన్: '+cTierTe))+'</span>'+
   '<span class=pill>'+safe(L('Pest Risk','పురుగుల ప్రమాదం'))+': '+Number(pestSc).toFixed(0)+'/100</span>'+
   '<span class=pill>'+safe(L('Spoilage Risk','చెడిపోయే ప్రమాదం'))+': '+Number(spoilSc).toFixed(0)+'/100</span>'+
   spcBadge+hsBadge+
   '</div>'
 }

 const mc=r.moistureSanity
 const mcNote=mc&&!r.fault
  ?'<small style="margin-top:6px;color:#b8dff2">'+safe(L(mc.note_en||'',mc.note_te||mc.note_en||''))+'</small>'
  :''
 return '<div class=additive-strip>'+
  '<div class=line style="margin:4px 0;gap:6px">'+
  '<span class=pill style="color:'+relCol+';border-color:'+relCol+'66">'+safe(L('Reliability','విశ్వసనీయత'))+': '+relScore.toFixed(0)+'/100</span>'+
  qBadge+rcBadge+rhBadge+
  '</div>'+phase3Html+mcNote+'</div>'
}

function renderPhase3ArimaPanel(r){
 if(!r||r.fault)return ''
 const cached=arimaForecastByZone[r.zone_id]
 const tMetric=cached&&cached.metrics&&cached.metrics.temperature_c?cached.metrics.temperature_c:null
 const rhMetric=cached&&cached.metrics&&cached.metrics.humidity_pct?cached.metrics.humidity_pct:null
 if(!tMetric||!tMetric.horizons||!tMetric.horizons['6h']||!tMetric.horizons['12h']||!tMetric.horizons['24h']){
  const msg=typeof liveMode!=='undefined'&&liveMode==='live'
   ?L('Loading statsmodels ARIMA forecast & 95% CI from backend…','బ్యాకెండ్ నుండి ARIMA అంచనా & 95% CI లోడ్ అవుతోంది…')
   :L('ARIMA forecast & 95% CI unavailable in offline preview. Connect to FastAPI backend for live forecasting.','ఆఫ్‌లైన్ ప్రివ్యూలో ARIMA అంచనా అందుబాటులో లేదు. లైవ్ అంచనా కోసం బ్యాకెండ్‌కు కనెక్ట్ చేయండి.')
  return '<div class=spark-card style="margin-top:8px"><div class=spark-head><b>'+safe(L('ARIMA (6h/12h/24h) Temp Forecast & 95% CI','ARIMA (6/12/24 గం.) ఉష్ణోగ్రత అంచనా & 95% CI'))+'</b></div><small style="margin:0;color:#9fd6ee">'+safe(msg)+'</small></div>'
 }
 const curT=r.temp!=null&&Number.isFinite(Number(r.temp))?Number(r.temp):0
 const h6=tMetric.horizons['6h']
 const h12=tMetric.horizons['12h']
 const h24=tMetric.horizons['24h']
 const etaVal=cached&&cached.earliest_breach_eta_hours!=null?cached.earliest_breach_eta_hours:r.breachEtaHours
 const etaMetric=cached&&cached.earliest_breach_metric?String(cached.earliest_breach_metric).replaceAll('_',' '):'threshold'
 const etaTxt=etaVal!=null
  ?L('Predicted Breach ETA ('+etaMetric+'): '+Number(etaVal).toFixed(1)+' hrs','పరిమితి దాటే అంచనా ('+etaMetric+'): '+Number(etaVal).toFixed(1)+' గం.')
  :L('No threshold breach predicted within 24h','24 గంటల్లో పరిమితి దాటే ప్రమాదం లేదు')
 const orderTxt=Array.isArray(tMetric.order)?'ARIMA('+tMetric.order.join(',')+')':'ARIMA (6h/12h/24h)'

 const pts=[
  {x:16,pt:curT,lo:curT,hi:curT,lbl:'0h'},
  {x:102,pt:Number(h6.point),lo:Number(h6.ci_lower_95),hi:Number(h6.ci_upper_95),lbl:'+6h'},
  {x:196,pt:Number(h12.point),lo:Number(h12.ci_lower_95),hi:Number(h12.ci_upper_95),lbl:'+12h'},
  {x:312,pt:Number(h24.point),lo:Number(h24.ci_lower_95),hi:Number(h24.ci_upper_95),lbl:'+24h'}
 ]
 const allVals=pts.flatMap(p=>[p.lo,p.hi,35.0])
 const loY=Math.min(...allVals)-1.0,hiY=Math.max(...allVals)+1.0
 const H=74,toY=v=>Number((H-12-((v-loY)/Math.max(1e-5,hiY-loY))*(H-24)).toFixed(1))
 const bandPoly=[...pts.map(p=>p.x+','+toY(p.hi)),...pts.slice().reverse().map(p=>p.x+','+toY(p.lo))].join(' ')
 const linePoly=pts.map(p=>p.x+','+toY(p.pt)).join(' ')
 const threshY=toY(35.0)
 const rh24Txt=rhMetric&&rhMetric.horizons&&rhMetric.horizons['24h']?' · 24h RH '+safe(rhMetric.horizons['24h'].point)+'%':''

 return '<div class=spark-card style="margin-top:8px">'+
  '<div class=spark-head><b>'+safe(L(orderTxt+' Temp Forecast & 95% CI',orderTxt+' ఉష్ణోగ్రత అంచనా & 95% CI'))+'</b>'+
  '<small style="margin:0;color:'+(etaVal!=null?'#ff807c':'#53e5a6')+'">'+safe(etaTxt)+'</small></div>'+
  '<svg viewBox="0 0 330 '+H+'" width="100%" height="'+H+'" role="img" aria-label="ARIMA Forecast">'+
  '<line x1="12" y1="'+threshY+'" x2="318" y2="'+threshY+'" stroke="#ff696488" stroke-width="1" stroke-dasharray="4 3"/>'+
  '<polygon points="'+bandPoly+'" fill="#68eeff22"/>'+
  '<polyline fill="none" stroke="#68eeff" stroke-width="2.4" points="'+linePoly+'"/>'+
  pts.map(p=>'<circle cx="'+p.x+'" cy="'+toY(p.pt)+'" r="3.2" fill="#68eeff"/>').join('')+
  '</svg>'+
  '<div class=spark-foot><span>+6h: '+safe(h6.point)+'°C · +12h: '+safe(h12.point)+'°C</span><span>+24h: '+safe(h24.point)+'°C ['+safe(h24.ci_lower_95)+'..'+safe(h24.ci_upper_95)+']'+rh24Txt+'</span></div>'+
  '</div>'
}

function renderExplainableAlertBlock(a){
 const rc=a.reason_code||(a.risk_level==='DATA_UNAVAILABLE'?'SENSOR_FAULT_DROPOUT_OFFLINE':'ELEVATED_MICROCLIMATE_STRESS')
 const expEn=(a.explanation&&a.explanation.en)||a.alert_english||'Inspection required.'
 const expTe=(a.explanation&&a.explanation.te)||a.alert_telugu||'తనిఖీ అవసరం.'
 const actEn=(a.recommended_action&&a.recommended_action.en)||'Inspect zone and verify stack condition.'
 const actTe=(a.recommended_action&&a.recommended_action.te)||'జోన్‌ను తనిఖీ చేసి బస్తాల స్థితిని నిర్ధారించండి.'
 const evJson=a.evidence?JSON.stringify(a.evidence,null,2):'{}'
 return '<div style="margin:6px 0 10px">'+
  '<span class=pill style="color:#ffd580;border-color:#ffd58055;margin-bottom:6px;display:inline-block">'+safe(rc)+'</span>'+
  '<p style="margin:4px 0 6px">'+safe(L(expEn,expTe))+'</p>'+
  '<small style="color:#9ef2c8"><b>'+safe(L('Recommended Action','సూచించిన చర్య'))+':</b> '+safe(L(actEn,actTe))+'</small>'+
  '<details style="margin-top:6px"><summary style="font-size:12px">'+safe(L('Structured Evidence JSON','సాక్ష్య డేటా (JSON)'))+'</summary>'+
  '<pre style="font-size:11px;background:#071521;padding:8px;border-radius:8px;overflow-x:auto;margin:6px 0 0;color:#b8dff2">'+safe(evJson)+'</pre></details>'+
  '</div>'
}

function buildFallbackPriorityQueue(){
 const items=rows.map(r=>{
  const isQ=Boolean(r.fault||r.isQuarantined)
  const base=isQ?52:Number(r.score??10)
  const hs=r.hotspotConfirmed?14:0
  const etaB=r.breachEtaHours!=null&&r.breachEtaHours<=8?8:0
  const pScore=Math.min(100,Number((base*0.72+hs+etaB).toFixed(1)))
  const urgEn=isQ?'Sensor Maintenance Required':pScore>=75?'Immediate Inspection (<1 hr)':pScore>=50?'High Priority (Within 4 hrs)':pScore>=28?'Scheduled Check (Today)':'Routine Patrol'
  const urgTe=isQ?'సెన్సార్ మరమ్మతు అవసరం':pScore>=75?'తక్షణ తనిఖీ (<1 గం.)':pScore>=50?'అధిక ప్రాధాన్యత (4 గం. లోపు)':pScore>=28?'ఈరోజు పరిశీలించండి':'సాధారణ పర్యవేక్షణ'
  return {
   batch_id:r.id||'PADDY-2026-01',
   zone_id:r.zone_id,
   priority_score:pScore,
   is_quarantined:isQ,
   reason_code:r.reasonCode||(isQ?'SENSOR_FAULT_DROPOUT_OFFLINE':pScore>=50?'ELEVATED_MICROCLIMATE_STRESS':'NORMAL_SAFE_BASELINE'),
   urgency_label_en:urgEn,
   urgency_label_te:urgTe,
   recommended_action_en:isQ?'Inspect ESP32 wiring and verify stack manually.':'Inspect bay stacks and verify dry-hour ventilation.',
   recommended_action_te:isQ?'ESP32 వైరింగ్ తనిఖీ చేసి బస్తాలను పరిశీలించండి.':'బస్తాలను తనిఖీ చేసి వెంటిలేషన్ సరిచూడండి.'
  }
 }).sort((a,b)=>b.priority_score-a.priority_score)
 items.forEach((it,idx)=>{it.rank=idx+1})
 return items
}

async function markZoneInspectedQuick(zoneId){
 const batchId=(overviewData&&overviewData.batch_id)||'PADDY-2026-01'
 const inspector=(typeof localStorage!=='undefined'&&localStorage.guardianInspector)||'Duty Supervisor'
 if(liveMode==='live'){
  try{
   const created=await apiJson('/api/inspections/mark-inspected',{
    method:'POST',
    body:JSON.stringify({
     batch_id:batchId,
     zone_id:zoneId,
     inspector_name:inspector,
     notes:'Marked inspected from Priority Queue — verified stack & sensor status.'
    })
   })
   inspectionsData=[created,...inspectionsData.filter(x=>x.inspection_id!==created.inspection_id)]
   if(created.alert_id){
    alertsData=alertsData.map(a=>a.alert_id===created.alert_id?{...a,status:'RESOLVED'}:a)
   }
   quickInspectFeedback=L('Marked '+zoneId+' inspected (Log #'+created.inspection_id+').',zoneId+' తనిఖీ నమోదు చేయబడింది (#'+created.inspection_id+').')
   await refreshAdditiveBackendPanels()
   renderUI()
   return
  }catch(err){
   alert('Could not mark inspected: '+(err&&err.message?err.message:err))
   return
  }
 }
 const localItem={id:batchId,zone_id:zoneId,inspector_name:inspector,finding:'Priority Queue Check',action_taken:'Marked inspected from Priority Queue.',note:'Marked inspected.',photo:'',state:'RESOLVED',date:new Date().toLocaleString()}
 const prevLocal=typeof readLocalLogs==='function'?readLocalLogs():[]
 localStorage.guardianLogs=JSON.stringify([localItem,...prevLocal])
 quickInspectFeedback=L('Marked '+zoneId+' inspected locally.',zoneId+' తనిఖీ స్థానికంగా నమోదు చేయబడింది.')
 renderUI()
}

function renderInspectionPriorityQueueCard(){
 const queue=(liveMode==='live'&&priorityQueueData&&Array.isArray(priorityQueueData.queue)&&priorityQueueData.queue.length)
  ?priorityQueueData.queue
  :buildFallbackPriorityQueue()
 const cardsHtml=queue.map(item=>{
  const sc=Number(item.priority_score||0)
  const col=item.is_quarantined?'#f59e0b':sc>=75?'#ef4444':sc>=50?'#ff807c':sc>=28?'#ffb443':'#53e5a6'
  return '<div class=box style="padding:14px;background:#0a1e2e;border-color:'+col+'55">'+
   '<div class=line style="margin:0 0 6px;justify-content:space-between">'+
   '<b style="color:'+col+'">#'+safe(item.rank)+' · '+safe(item.zone_id)+'</b>'+
   '<span class=pill style="color:'+col+';border-color:'+col+'66">'+safe(L('Priority','ప్రాధాన్యత'))+' '+sc.toFixed(1)+'/100</span>'+
   '</div>'+
   '<small style="color:#ffd580;font-weight:600">'+safe(item.reason_code||'')+' · '+safe(L(item.urgency_label_en||'',item.urgency_label_te||''))+'</small>'+
   '<small style="margin:6px 0 10px;color:#cde4f2">'+safe(L(item.recommended_action_en||'',item.recommended_action_te||''))+'</small>'+
   '<button type=button class=primary style="padding:7px 14px;font-size:13px" onclick="markZoneInspectedQuick(\''+safe(item.zone_id)+'\')">✓ '+safe(L('Mark Inspected','తనిఖీ పూర్తయింది'))+'</button>'+
   '</div>'
 }).join('')

 return '<div class=box style="margin:12px 0 18px">'+
  '<div class=line style="margin:0 0 6px;justify-content:space-between">'+
  '<div><em>'+safe(L('Weighted Triage Engine (0–100)','ప్రాధాన్యత విశ్లేషణ (0–100)'))+'</em>'+
  '<h2 style="margin:4px 0 0">'+safe(L('Inspection Priority Queue','తనిఖీ ప్రాధాన్యత జాబితా'))+'</h2></div>'+
  (quickInspectFeedback?'<small style="color:#53e5a6;margin:0">'+safe(quickInspectFeedback)+'</small>':'')+
  '</div>'+
  '<div class=grid style="margin:10px 0 0">'+cardsHtml+'</div>'+
  '</div>'
}

function downloadTraceabilityExport(fmtExt){
 const batchId=(overviewData&&overviewData.batch_id)||'PADDY-2026-01'
 if(liveMode==='live'){
  const url=API_BASE+'/api/batches/'+encodeURIComponent(batchId)+'/traceability?format='+encodeURIComponent(fmtExt)
  if(typeof window!=='undefined'&&typeof window.open==='function')window.open(url,'_blank','noopener,noreferrer')
  return
 }
 if(typeof Blob!=='function'||typeof URL==='undefined')return
 const mockEvents=[{
  event_id:1,created_at:'2026-11-01T00:00:00Z',batch_id:batchId,warehouse_id:'TS-DEMO-01',
  zone_id:'ZONE-MID',event_type:'BATCH_INTAKE',actor:'TGSWC Gate',
  summary_en:'Batch '+batchId+' registered (480 MT, initial moisture 12.8%).',
  summary_te:'బ్యాచ్ '+batchId+' నమోదు చేయబడింది (480 MT, ప్రారంభ తేమ 12.8%).'
 }]
 const csvEsc=v=>'"'+String(v??'').replaceAll('"','""')+'"'
 const body=fmtExt==='csv'
  ?'event_id,created_at,batch_id,event_type,actor,summary_en,summary_te\n1,2026-11-01T00:00:00Z,'+csvEsc(batchId)+',BATCH_INTAKE,TGSWC Gate,'+csvEsc(mockEvents[0].summary_en)+','+csvEsc(mockEvents[0].summary_te)+'\n'
  :JSON.stringify({batch_id:batchId,events:mockEvents},null,2)
 const objUrl=URL.createObjectURL(new Blob([body],{type:fmtExt==='csv'?'text/csv':'application/json'}))
 const a=document.createElement('a')
 a.href=objUrl
 a.download=batchId+'_traceability.'+fmtExt
 a.click()
 if(typeof setTimeout==='function')setTimeout(()=>{if(typeof URL.revokeObjectURL==='function')URL.revokeObjectURL(objUrl)},1000)
}

function renderTraceabilityPanel(){
 const ov=overviewData||{}
 const tr=traceabilityData||{}
 const batchId=tr.batch_id||ov.batch_id||'PADDY-2026-01'
 const durDays=tr.storage_duration_days??ov.storage_duration_days??ov.storage_days??52
 const durHours=tr.storage_duration_hours??ov.storage_duration_hours??Number((durDays*24).toFixed(1))
 const initMc=tr.initial_moisture??ov.initial_moisture??12.8
 const statusStr=tr.status||ov.batch_status||'ACTIVE'
 const exp=tr.exposure_metrics||ov.exposure_metrics||{
  degree_hours_above_safe_temp:0,hours_above_safe_moisture:0,hours_above_safe_rh:0,
  hours_in_condensation_risk:0,hours_in_gas_risk:0
 }
 const events=Array.isArray(tr.events)&&tr.events.length?tr.events:[{
  event_id:1,created_at:tr.batch_start_date||ov.batch_start_date||'2026-11-01T00:00:00Z',
  event_type:'BATCH_INTAKE',zone_id:'ZONE-MID',actor:'TGSWC Intake Gate',
  summary_en:'Batch '+batchId+' (paddy, 480 MT, initial moisture '+initMc+'%) registered into TS-DEMO-01.',
  summary_te:'బ్యాచ్ '+batchId+' (వరి ధాన్యం, 480 MT, ప్రారంభ తేమ '+initMc+'%) TS-DEMO-01 గిడ్డంగిలో నమోదు చేయబడింది.'
 }]

 const kpiItems=[
  [L('Storage Duration','నిల్వ వ్యవధి'),Number(durDays).toFixed(1)+' '+L('days','రోజులు')+' ('+Math.round(Number(durHours))+' h)'],
  [L('Initial Moisture & Status','ప్రారంభ తేమ & స్థితి'),initMc+'% · '+statusStr],
  [L('Thermal Degree-Hours (>30°C)','అధిక ఉష్ణోగ్రత డిగ్రీ-గంటలు'),Number(exp.degree_hours_above_safe_temp||0).toFixed(2)+' °C·h'],
  [L('High RH / Moisture Hours','అధిక తేమ గంటలు'),Number(exp.hours_above_safe_rh||0).toFixed(2)+' h / '+Number(exp.hours_above_safe_moisture||0).toFixed(2)+' h'],
  [L('Condensation / Gas Risk Hours','కండెన్సేషన్ / గ్యాస్ ప్రమాద గంటలు'),Number(exp.hours_in_condensation_risk||0).toFixed(2)+' h / '+Number(exp.hours_in_gas_risk||0).toFixed(2)+' h']
 ]

 const timelineHtml=events.slice(0,25).map(ev=>{
  const pair=EVENT_TYPE_LABELS[ev.event_type]||[ev.event_type,ev.event_type]
  const badgeCol=ev.event_type==='SENSOR_QUARANTINE'?'#f59e0b':ev.event_type==='ALERT_RAISED'?'#ff807c':ev.event_type==='CORRECTIVE_ACTION'||ev.event_type==='INSPECTION'?'#53e5a6':'#68eeff'
  return '<div class=trace-item>'+
   '<div class=line style="margin:0 0 4px;justify-content:space-between">'+
   '<b style="color:'+badgeCol+'">● '+safe(L(pair[0],pair[1]))+(ev.zone_id?' · '+safe(ev.zone_id):'')+'</b>'+
   '<small style="margin:0">'+safe(ev.created_at||'')+' · '+safe(ev.actor||'SYSTEM')+'</small>'+
   '</div>'+
   '<small style="color:#d6ebf7">'+safe(L(ev.summary_en||'',ev.summary_te||ev.summary_en||''))+'</small>'+
   '</div>'
 }).join('')

 return '<div class=box style="margin-top:18px">'+
  '<div class=line style="margin:0 0 10px;justify-content:space-between">'+
  '<div><em>'+safe(L('Immutable Audit Ledger','మార్చలేని ఆడిట్ చిట్టా'))+' · '+safe(batchId)+'</em>'+
  '<h2 style="margin:4px 0 0">'+safe(L('Storage Exposure & Batch Traceability Timeline','నిల్వ ప్రభావం & బ్యాచ్ ట్రేసబిలిటీ చరిత్ర'))+'</h2></div>'+
  '<div class=line style="margin:0">'+
  '<button type=button onclick="downloadTraceabilityExport(\'json\')">⬇ '+safe(L('Export JSON','JSON డౌన్‌లోడ్'))+'</button>'+
  '<button type=button onclick="downloadTraceabilityExport(\'csv\')">⬇ '+safe(L('Export CSV','CSV డౌన్‌లోడ్'))+'</button>'+
  '</div></div>'+
  '<div class=grid style="margin:10px 0 14px">'+
  kpiItems.map(([lbl,val])=>'<div class=box style="padding:12px;background:#0a1e2e"><small>'+safe(lbl)+'</small><b style="font-size:16px">'+safe(val)+'</b></div>').join('')+
  '</div>'+
  '<div class=trace-list>'+timelineHtml+'</div>'+
  '</div>'
}
