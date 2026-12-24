// Local coordinates for vehicles, crew and ceiling assemblies
const motion=[],coal=0x14212b,amber=0xf89625,skin=0x9c5536
function group(parent,x,y,z){let g=new T.Group;parent.add(g);g.position.set(x,y,z);return g}
function part(g,o){g.add(o);return o}
function block(g,...args){return part(g,box(...args))}
function rod(g,...args){return part(g,cyl(...args))}
function oval(g,x,y,z,w,h,d,m){let o=part(g,mesh(sack,m,x,y,z));o.scale.set(w,h,d);return o}
function link(g,a,b,r,m){let u=new V(...a),v=new V(...b),o=rod(g,...u.clone().lerp(v,.5).toArray(),r,u.distanceTo(v),m);o.quaternion.setFromUnitVectors(new V(0,1,0),v.sub(u).normalize());return o}
function contact(g,w,d){let o=oval(g,0,.035,0,w,.012,d,shadeMat);return o}
function worker(x,z,angle,job){
 const g=group(scene,x,0,z);g.rotation.y=angle;g.scale.setScalar(1.02);contact(g,.34,.27)
 const body=group(g,0,.92,0),vest=job==='supervisor'?0x168882:amber
 rod(body,0,.29,0,.213,.59,vest,.25)
 for(let y of [.12,.24])rod(body,0,y,0,.22+y*.067,.044,0xf2efbc)
 const head=group(body,0,.64,0)
 oval(head,0,.143,0,.164,.208,.168,skin)
 oval(head,0,.18,-.055,.17,.19,.142,coal)
 oval(head,0,.292,0,.194,.135,.2,0xffb625)
 rod(head,0,.29,.035,.228,.032,0xffb625)
 for(let s of [-1,1]){
 oval(head,s*.064,.164,.151,.017,.016,.014,coal)
 oval(head,s*.16,.132,0,.029,.046,.031,skin)
 block(body,s*.116,.427,.188,.049,.315,.051,0xffedb9)
 const leg=group(g,s*.122,.92,0)
 rod(leg,0,-.4,0,.09,.8,coal,.113);block(leg,0,-.81,.053,.202,.148,.325,0x1a1717)
 const arm=group(body,s*.244,.517,0)
 link(arm,[0,0,0],[s*.055,-.315,.052],.085,0x264450)
 link(arm,[s*.055,-.315,.052],[s*.009,-.36,.37],.069,skin)
 oval(arm,s*.009,-.36,.37,.078,.068,.092,skin)
 motion.push(t=>{arm.rotation.x=job==='carry'?.12:job==='supervisor'?-.35+.07*Math.sin(t*6+s):.45+.42*Math.sin(t*1.8+s*.4);leg.rotation.x=job==='carry'?s*.29*Math.sin(t*3):s*.095})
 }
 if(job==='supervisor'){
 block(body,0,.27,.44,.48,.34,.06,0x223747).rotation.x=-.36
 block(body,0,.28,.475,.4,.245,.01,0x46cdf9).rotation.x=-.36
 link(body,[.24,.32,.39],[.35,.78,1.6],.024,0x53616b)
 link(body,[.24,.32,.39],[.26,.42,.65],.055,coal)
 }
 if(job==='carry')oval(body,0,.324,.448,.396,.178,.229,0xc19a67)
 motion.push(t=>{
 head.rotation.y=Math.sin(t*1.4)*.27;body.rotation.x=.09+.038*Math.sin(t*1.8)
 if(job==='carry'){const p=t*.38;g.position.z=z+2.2*Math.sin(p);g.position.x=x+.37*Math.cos(p);g.rotation.y=angle+Math.atan2(-.37*Math.sin(p),2.2*Math.cos(p));body.position.y=.92+.018*Math.sin(t*6)}
 })
 return g
}
