const specs=SENSORS
function register(o,id,i=specs[id][2]){o.traverse(n=>{if(n.isMesh){n.userData={id,i};pick.push(n)}});return o}
function cable(pts,r,m,wave=false){
 let path=new T.CatmullRomCurve3(pts.map(p=>new V(...p)))
 let obj=mesh(new T.TubeGeometry(path,32,r,6),m,0,0,0)
 if(wave){obj.castShadow=false;pulse.push([path,mesh(new T.SphereGeometry(.112,10,6),basic(0x007af0),0,0,0),obj])}
 return obj
}
function scan(x,y,z,r,m=blue){let o=mesh(new T.TorusGeometry(r,.027,5,44),m,x,y,z);o.rotation.x=-Math.PI/2;o.castShadow=false;rings.push(o);return o}
const cropGeo=new T.SphereGeometry(1,14,9),verts=cropGeo.attributes.position
for(let i=0;i<verts.count;i++){
 const pow=(x,k)=>Math.sign(x)*Math.abs(x)**k
 let x=pow(verts.getX(i),.57),z=pow(verts.getZ(i),.56),y=pow(verts.getY(i),.68)
 verts.setXYZ(i,x,y*(1-.34*x*x)+.055*Math.sin(6*x+z),z*(1+.09*x*x))
}
cropGeo.computeVertexNormals()
let cloth=surface('#d6b279')
const bags=new T.InstancedMesh(cropGeo,cloth,3000),dummy=new T.Object3D(),zones=[],shades=[],signal=rows.map(r=>basic(r.color));let count=0
bags.receiveShadow=bags.castShadow=true;scene.add(bags)
for(let z of [15,8,1,-6,-13])for(let x of [-9,-4,4,9]){
 if(x===9&&(z===1||z===-6)||x===-4&&z===8||x===4&&z===-13)continue
 let zone=z>=12?0:z>=1?1:2
 let height=(x===9&&z===15?5:x<0?8:7)
 let targeted=(x===4&&z===15)||(x===4&&z===8)||(x===9&&z===-13)||(x===-4&&z===-6)
 let top=.27+height*.294
 stacks.push({x,z,zone,top,targeted})
 shade(x,.034,z,7.8,7.9,.9)
 for(let j=-1;j<=1;j++)beam(x+1.43*j,.137,z,.28,.24,3.94,0x835934)
 for(let j=0;j<9;j++)beam(x,.245,z-1.8+j*.45,3.67,.102,.395,0xb38651)
 for(let s of [-1,1]){
 beam(x+s*1.98,.025,z,.06,.022,4.3,0xf8c346);beam(x,.025,z+s*2.15,4,.022,.06,0xf8c346)
 }
 for(let i=0;i<height;i++)for(let j=0;j<3;j++)for(let k=0;k<5;k++){
 dummy.position.set(x+(j-1)*1.17+rand()*.054,.453+i*.294,z+(k-2)*.75+rand()*.048)
 dummy.rotation.set(.04*rand(),(rand()-.5)*.085,(rand()-.5)*.045)
 dummy.scale.set(.595,.184,.396);dummy.updateMatrix()
 bags.setMatrixAt(count,dummy.matrix);shades[count]=(.76+rand()*.2)*(i===height-1?1:.89);zones[count++]=zone
 }
 let core=mesh(new T.SphereGeometry(1,20,12),new T.ShaderMaterial({uniforms:{heat:{value:new T.Color(rows[zone].color)}},vertexShader:'varying vec3 n;void main(){n=normalMatrix*normal;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',fragmentShader:'uniform vec3 heat;varying vec3 n;void main(){float v=abs(normalize(n).z);gl_FragColor=vec4(mix(heat*.32,mix(heat,vec3(1.,.92,.58),pow(v,6.)),v),1.);}'}),x,top*.55,z)
 core.scale.set(1.23,.76,1.2);cores.push([core,zone]);register(core,3+zone,zone)
 if(targeted){
 let probeId=3+zone
 for(let d of [-1,1]){
 let g=group(scene,x-.94,top+.55,z+d*.81)
 rod(g,0,-.81,0,.052,2.1,edge)
 rod(g,0,.3,0,.114,.55,0x405368);rod(g,0,.616,0,.119,.097,signal[zone]);rod(g,0,-1.85,0,.105,.16,signal[zone])
 register(g,probeId,zone);probes.push([g,g.position.y])
 }
 let end=x<0?-6.37:6.37,ez=z===15?16:z===8?8:z===-13?-16:-8
 register(cable([[x-.94,top+.96,z+.81],[x-.94,top+.62,z],[x-.94,top+.96,z-.81],[end,top+.38,ez+.8],[end,2.24,ez+.28]],.033,iron),probeId,zone)
 scan(x,.18,z,2.28,signal[zone])
 }
}
bags.count=count
for(let [j,z] of [16,8,0,-8,-16].entries()){
 let i=j===0?0:j<3?1:2,x=6.37
 let h=group(scene,x,2.12,z)
 for(let s of [-1,1]){
 block(h,s*.3,0,0,.29,.92,.71,pearl)
 block(h,s*.462,0,0,.04,.8,.597,0xa1afb6)
 block(h,s*.493,0,0,.035,.75,.55,0xe6eced)
 block(h,s*.52,.17,0,.05,.21,.35,iron)
 for(let k=0;k<3;k++)block(h,s*.557,.17,.102*(k-1),.03,.085,.052,k===i?signal[i]:0x89959e)
 for(let k=0;k<4;k++)block(h,s*.532,-.09-.053*k,0,.03,.021,.25,edge)
 rod(h,s*.34,.74,.18,.032,.72,iron)
 }
 if(j===0||j===2||j===4){
 let x=-6.37,airId=j===0?0:j===2?1:2
 let g=group(scene,x+.56,5.95,z)
 block(g,-.26,.53,0,.66,.088,.11,edge);rod(g,0,.32,0,.033,.43,iron)
 rod(g,0,0,0,.169,.56,0xe1e7ed);rod(g,0,.08,0,.177,.23,iron);rod(g,0,.076,0,.18,.062,blue)
 for(let k=0;k<4;k++)rod(g,0,-.19-k*.057,0,.152,.024,edge)
 register(g,airId,i);scan(x+.56,5.46,z,.41);scan(x+.56,5.32,z,.66)
 }
 cable([[6.71,2.83,z],[7,4.5,z*.7],[9,4.25,z*.27],[11.34,3.78,2.6]],.033,basic(0x60c8ef),true)
}
for(let [coZ,coId,coZone] of [[0,6,1],[-16,7,2]]){
 const co=group(scene,6.94,.56,coZ)
 block(co,0,0,0,.42,.88,.62,pearl)
 for(let j=0;j<6;j++)block(co,.22,.12-.064*j,0,.025,.035,.39,edge)
 block(co,.224,.25,.02,.05,.078,.23,signal[coZone])
 register(co,coId,coZone);scan(6.94,.12,coZ,.58,signal[coZone])
}
const room=group(scene,10.55,0,-1.38)
block(room,0,1.62,0,2.85,3.24,8.94,0xdedfdc)
block(room,0,3.25,0,3.09,.14,9.26,0x8c989e)
block(room,1.45,.23,0,.08,.43,8.99,steel)
for(let dz of [-3.18,-1.86]){
 block(room,1.45,1.91,dz,.13,1.46,1.29,edge);block(room,1.53,1.91,dz,.05,1.31,1.15,0x91adba)
}
block(room,1.49,1.24,-.48,.15,2.48,1.16,edge)
block(room,1.58,1.18,-.48,.06,2.33,1,0x9fa9ad);block(room,1.62,1.6,-.48,.05,.83,.76,0x637e8c);block(room,1.62,1,-.12,.16,.08,.14,iron)
block(room,1.85,.114,-.48,.82,.22,1.37,steel)
block(room,1.55,1.95,1.62,.19,1.45,2.42,iron)
const panel=texture(768,432,()=>{})
part(room,plane(1.66,1.95,1.62,2.27,1.31,mapped(panel))).rotation.y=Math.PI/2
block(room,1.55,1.88,3.57,.29,1.02,.78,0xf0f3f4)
rod(room,1.64,2.93,3.6,.038,1.37,iron);block(room,1.72,1.82,3.55,.05,.11,.34,blue)
for(let j=0;j<3;j++){
 let o=mesh(new T.TorusGeometry(.49+j*.28,.055,6,32,Math.PI*.59),blue,12.18,3.54,2.22)
 o.rotation.set(0,1.04,.645);o.castShadow=false
}
function screens(rows){
 let a=panel.image.getContext('2d')
 a.fillStyle='#0b2133';a.fillRect(0,0,768,432)
 a.fillStyle='#b0def6';a.font='bold 37px Arial';a.fillText('GUARDIAN   /   WH 07',38,65)
 rows.forEach((r,i)=>{let y=158+105*i;a.fillStyle=r.color;a.font='bold 42px Arial';a.fillText('ABC'[i]+'    '+(r.fault?'—     FAULT':r.temp+'°C     '+r.rh+'%      '+r.state),40,y)})
 panel.needsUpdate=true
}
let supervisor=worker(11.38,5.84,-.87,'supervisor')
worker(-1.55,9,0,'carry');worker(-6.19,-3,-1.47,'check');worker(1.59,-6,.1,'carry')
worker(-7.5,5.51,2.6,'check')
batch()
const anchors=[
 [-5.81,5.95,16,0,'Upper Air Temp/RH',0],
 [-5.81,5.95,0,1,'Mid Air Temp/RH',1],
 [-5.81,5.95,-16,2,'Lower Air Temp/RH',2],
 [3.06,3.05,15.81,0,'Upper Core Probe',3],
 [3.06,3.05,8.81,1,'Mid Core Probe',4],
 [8.06,3.05,-12.19,2,'Lower Core Probe',5],
 [6.94,.56,0,1,'Mid Bay CO₂ Sensor',6],
 [6.94,.56,-16,2,'Lower Bay CO₂ Sensor',7]
]
const sensorViews=[
 [10,8.2,24],
 [12,8.0,10],
 [12,8.0,-5],
 [13,6.6,22],
 [13,6.6,15],
 [18,6.6,-5],
 [16,4.4,8],
 [17,4.4,-8]
]
let lastFocusedSensor=null
const hotspotHalo=mesh(new T.TorusGeometry(.78,.052,8,48),basic(0xff3b30),0,-50,0)
hotspotHalo.rotation.x=-Math.PI/2;hotspotHalo.castShadow=false;hotspotHalo.visible=false
let activeHotspotNodeId=null
function syncHotspotHighlight(){
 let targetId=null
 for(let z=0;z<rows.length;z++){
  const r=rows[z]
  if(r&&!r.fault&&r.hotspotConfirmed&&r.hotspotNodeId!=null&&anchors[r.hotspotNodeId]){
   targetId=Number(r.hotspotNodeId);break
  }
 }
 activeHotspotNodeId=targetId
 if(targetId!=null){
  const [hx,hy,hz]=anchors[targetId]
  hotspotHalo.position.set(hx,hy+.12,hz)
  hotspotHalo.visible=true
 }else{
  hotspotHalo.visible=false
 }
}
function focusSensor(id){
 if(!anchors[id])return
 lastFocusedSensor=id
 if(flat||page!=='live')return
 const [tx,ty,tz]=anchors[id]
 const inside=pos>.77&&pos<5.24
 const [cx,cy,cz]=inside?[Math.min(9.5,tx+5.5),Math.min(6.4,ty+1.2),tz+6.2]:sensorViews[id]
 const sm=innerWidth<900
 camera.position.set(cx,cy,cz)
 camera.lookAt(tx,ty,tz)
 camera.fov=inside?46:38
 camera.setViewOffset(innerWidth,innerHeight,sm?0:innerWidth*.14,0,innerWidth,innerHeight)
 camera.updateProjectionMatrix()
 renderer.render(scene,camera)
 labelPositions(Math.round(pos))
}
function detail(id,i=specs[id][2],keepOpen=false){
 if(!keepOpen)focusSensor(id)
 inspect(i,specs[id][0],keepOpen,id)
}
function refreshWorld(){
 screens(rows);signal.forEach((m,i)=>m.color.set(rows[i].color));cores.forEach(([o,i])=>{o.material.uniforms.heat.value.set(rows[i].color)})
 for(let k=0;k<count;k++){let r=rows[zones[k]];bags.setColorAt(k,new T.Color(r.fault?(k%2?0xffbc48:0x566985):0xffffff).multiplyScalar(filter>=0&&r.risk!==filter?.21:shades[k]))}
 bags.instanceColor.needsUpdate=true
 syncHotspotHighlight()
}
const scenes=[
 [[74,36,62],[0,3.5,0],21],
 [[0,2.6,25],[0,2.9,3],55],
 [[-.7,3.65,19.95],[-5.81,5.7,16],49],
 [[-.7,3.65,5.8],[-5.81,5.7,0],49],
 [[-.6,5.1,22.4],[3.6,2.5,3.0],52],
 [[.5,4.4,-1.5],[2.6,3.8,-14.5],54],
 [[1.2,3.1,6.2],[6.94,.9,-7.5],52],
 [[74,36,62],[0,3.55,0],21]]
let lastShot=-1,az=0,zoom=1,down,prev,frameTime=0
const stops=[[0,4,7],[],[0],[1],[3,4,5],[2,5],[6,7],[0,1,2,3,4,5,6,7]]
function size(){camera.aspect=innerWidth/innerHeight;renderer.setPixelRatio(Math.min(devicePixelRatio,1.55));renderer.setSize(innerWidth,innerHeight)}
size();addEventListener('resize',size)
renderer.domElement.addEventListener('webglcontextlost',e=>{e.preventDefault();flat=true;renderUI()})
const ray=new T.Raycaster()
renderer.domElement.onpointerdown=e=>{down=prev=e.clientX}
renderer.domElement.onpointermove=e=>{if(exploring&&down!=null){az=Math.max(-.66,Math.min(.74,az+(prev-e.clientX)*.005));prev=e.clientX}}
renderer.domElement.onpointerup=e=>{
 if(down==null)return
 let drag=Math.abs(down-e.clientX)>5;down=null;if(drag||pos>.4&&pos<1.45)return
 ray.setFromCamera({x:e.clientX/innerWidth*2-1,y:1-e.clientY/innerHeight*2},camera)
 let hit=ray.intersectObjects([...pick.filter(o=>o.visible),bags],false)[0]
 if(hit){if(hit.object===bags)inspect(zones[hit.instanceId],'Grain stack');else detail(hit.object.userData.id,hit.object.userData.i)}
}
renderer.domElement.addEventListener('wheel',e=>{if(exploring){e.preventDefault();zoom=T.MathUtils.clamp(zoom+e.deltaY*.00065,.55,1.35)}},{passive:false})
function pinTextWidthEst(str,sm){
 let px=0
 for(const ch of String(str||'')){
  const code=ch.codePointAt(0)
  px+=(code>=0x0c00&&code<=0x0c7f)?(sm?8.8:9.3):(sm?7.2:7.7)
 }
 return Math.ceil(px+38)
}
function labelPositions(idx){
 const W=innerWidth,H=innerHeight,sm=W<=900
 const headerEl=$('header')
 const navH=(headerEl&&headerEl.offsetHeight>0)?headerEl.offsetHeight:(sm?96:68)
 const mainH=Math.max(240,H-navH)
 const topSafe=60
 const dockEl=$('#dock')
 const dockVisible=idx>=2&&idx<=6&&!(dockEl&&dockEl.hidden)
 const dockH=dockVisible?((dockEl&&dockEl.offsetHeight>0)?dockEl.offsetHeight:(sm?132:92)):0
 const bottomSafe=dockVisible?Math.max(topSafe+110,mainH-44-dockH-8):Math.max(topSafe+120,mainH-84)
 const cardRight=idx>=1&&idx<=6
  ?16+(sm?Math.min(300,Math.round(W*.46)):Math.min(350,Math.round(W*.34)))+14
  :idx===0
   ?(sm?Math.round(W*.50):Math.round(W*.42))+14
   :0
 const spots=[[.17,.08],[.50,.04],[.82,.08],[.17,.72],[.42,.88],[.83,.38],[.65,.88],[.83,.64]]
 const opening={0:[.62,.16],4:[.74,.44],7:[.83,.72]}
 const smGrid=[[0,0],[0,1],[1,0],[0,2],[0,3],[1,1],[1,2],[1,3]]
 const placed=[]
 let lines=''
 stops[idx].forEach((id,k)=>{
  const [x,y,z]=anchors[id],el=$('#pins').children[k];if(!el)return
  const v=new V(x,y,z).project(camera)
  const X=(1+v.x)*W/2,Y=(1-v.y)*H/2-navH
  const estW=pinTextWidthEst(el.textContent||'',sm)
  const pinW=el.offsetWidth>0?Math.max(el.offsetWidth,estW):estW
  const pinH=el.offsetHeight>0?Math.max(el.offsetHeight,sm?30:34):(sm?30:34)
  const xMinGlobal=16+pinW/2,xMaxGlobal=Math.max(xMinGlobal,W-16-pinW/2)
  const yMin=topSafe+pinH/2,yMax=Math.max(yMin,bottomSafe-pinH/2)
  let hide=v.z>1||v.z<0||(sm&&idx===0)||(idx===7&&zoom<.8)
  el.hidden=hide
  if(hide)return
  let u,b
  if(idx===7){
   if(sm){
    const [col,row]=smGrid[id]
    u=col?W*.75:W*.25
    b=yMin+14+row*72
   }else{
    u=spots[id][0]*W
    b=yMin+spots[id][1]*(yMax-yMin)
   }
  }else if(idx===0){
   const op=opening[id]||[.72,.45]
   const xMinHero=Math.min(xMaxGlobal,Math.max(xMinGlobal,cardRight+pinW/2))
   u=Math.max(xMinHero,op[0]*W)
   b=yMin+op[1]*(yMax-yMin)
  }else{
   const xMinRight=Math.min(xMaxGlobal,Math.max(xMinGlobal,cardRight+pinW/2))
   const nPins=stops[idx].length
   u=Math.max(xMinRight,Math.min(xMaxGlobal,X+(k%2?84:56)))
   if(nPins>=3){
    const slotFrac=nPins>1?k/(nPins-1):0.5
    const blendedY=0.35*Math.max(yMin,Math.min(yMax,Y))+0.65*(yMin+20+slotFrac*Math.max(110,yMax-yMin-40))
    b=Math.max(yMin,Math.min(yMax,blendedY))
   }else{
    b=Math.max(yMin,Math.min(yMax,Y+(k%2?26:-48)))
   }
  }
  u=Math.max(xMinGlobal,Math.min(xMaxGlobal,u))
  b=Math.max(yMin,Math.min(yMax,b))
  placed.push({id,el,u,b,X,Y,w:pinW,h:pinH,yMin,yMax})
 })
 // Multi-pass vertical de-overlapping for any horizontally overlapping pins (including Telugu/Both long labels)
 for(let pass=0;pass<3;pass++){
  const byY=[...placed].sort((a,c)=>a.b-c.b)
  for(let i=0;i<byY.length;i++){
   for(let j=i+1;j<byY.length;j++){
    const A=byY[i],B=byY[j]
    if(Math.abs(A.u-B.u)<(A.w+B.w)/2+10){
     const minGap=Math.max(A.h,B.h)+16
     if(B.b-A.b<minGap){
      const mid=(A.b+B.b)/2
      A.b=Math.max(A.yMin,mid-minGap/2)
      B.b=Math.min(B.yMax,A.b+minGap)
      if(B.b-A.b<minGap)A.b=Math.max(A.yMin,B.b-minGap)
     }
    }
   }
  }
 }
 for(const p of placed){
  p.el.style.left=p.u+'px'
  p.el.style.top=p.b+'px'
  const lx=Math.max(6,Math.min(W-6,p.X))
  const ly=Math.max(6,Math.min(mainH-6,p.Y))
  const sx=lx<p.u-p.w*.35?p.u-p.w/2+4:lx>p.u+p.w*.35?p.u+p.w/2-4:p.u
  lines+='<path d="M'+sx+' '+p.b+' H'+(sx+(lx-sx)*.48)+' L'+lx+' '+ly+'" /><circle cx="'+lx+'" cy="'+ly+'" r="5"/>'
 }
 $('#leaders').innerHTML=lines
}
function paint(now){
 requestAnimationFrame(paint);if(flat||page!=='live'||$('dialog').open||document.hidden)return
 const dt=Math.min(70,now-frameTime);frameTime=now
 let wanted=exploring?7:Math.min(7,scrollY/innerHeight)
 pos+=(wanted-pos)*(reduced?1:1-Math.exp(-dt/105))
 if(Math.abs(pos-wanted)<.002)pos=wanted
 const idx=Math.round(pos),t=reduced?0:now*.001,sm=innerWidth<900
 if(idx!==lastShot){lastShot=idx;chapter(idx)}
 let a=Math.min(6,Math.floor(pos)),u=T.MathUtils.smoothstep(pos-a,0,1)
 let [p,q]=[0,1].map(k=>new V(...scenes[a][k]).lerp(new V(...scenes[a+1][k]),u))
 let f=T.MathUtils.lerp(scenes[a][2],scenes[a+1][2],u)
 if(a===0){
 let h=(1-u)**2,j=2*(1-u)*u
 p.set(74*h+1*j,36*h+6*j+2.6*u*u,62*h+42*j+25*u*u)
 q.set(0,3.5-u,Math.sin(u*Math.PI)*14+3*u)
 f=21+34*u
 }
 if(a===4){p.x-=2.54*Math.sin(Math.PI*u);p.y+=.65*Math.sin(Math.PI*u)}
 if(a===5){p.y+=3.8*Math.sin(Math.PI*u)}
 if(a===2){p.y+=1.3*Math.sin(Math.PI*u)}
 let overview=a===0?1-u:a===6?u:0
 if(exploring){p.sub(q).applyAxisAngle(new V(0,1,0),az).multiplyScalar(zoom).add(q)}
 if(!exploring&&a===0)p.sub(q).applyAxisAngle(new V(0,1,0),Math.sin(t*.28)*.043*(1-u)).add(q)
 const aspect=innerWidth/innerHeight
 let adj=sm?Math.max(1,1.47/aspect):Math.max(1,(a===0?2.04:1.85)/aspect)
 p.sub(q).multiplyScalar(1+(adj-1)*overview).add(q)
 camera.position.copy(p);camera.lookAt(q);camera.fov=f+(sm?10*(1-overview):0)
 let shift=sm?0:a===0?.171*(1-u)+.09*u:.118*(1-overview)
 camera.setViewOffset(innerWidth,innerHeight,-innerWidth*shift,sm&&a===0?-innerHeight*.087*(1-u):0,innerWidth,innerHeight)
 camera.updateProjectionMatrix()
 roof.visible=wall.visible=pos>.77&&pos<5.24
 portal.visible=pos<5.31
 door.position.y=6*T.MathUtils.smoothstep(pos,.57,1.1)
 door.children.forEach(o=>o.visible=o.position.y+door.position.y<6.01)
 const xr=xray||(!manual&&pos>3.88&&pos<4.17)
 $('#heat').className=xr?'on':''
 if(bags.material.transparent!==xr){bags.material.transparent=xr;bags.material.opacity=xr?.064:1;bags.material.depthWrite=!xr;bags.material.needsUpdate=true}
 cores.forEach(([o,i])=>o.visible=xr&&!rows[i].fault)
 rings.forEach((o,j)=>o.scale.setScalar(1+.05*Math.sin(3*t+j)))
 if(hotspotHalo.visible)hotspotHalo.scale.setScalar(1+.14*Math.sin(5*t))
 probes.forEach(([g,y])=>g.position.y=y+.58*Math.max(0,1-Math.abs(pos-3.65)*3))
 pulse.forEach(([path,o,line],j)=>{o.position.copy(path.getPoint((t*.25+j*.13)%1));o.visible=scenario!==5;line.material.color.set(scenario===5?0x8996a6:0x4dc9f5)})
 motion.forEach(f=>f(t))
 renderer.render(scene,camera);labelPositions(idx)
}
ready=true;refreshWorld();renderUI();requestAnimationFrame(paint)
