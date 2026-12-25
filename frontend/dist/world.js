const T=THREE,scene=new T.Scene(),camera=new T.PerspectiveCamera(46,1,.06,500),renderer=new T.WebGLRenderer({antialias:true,alpha:true,powerPreference:'high-performance'}),V=T.Vector3
document.body.prepend(renderer.domElement)
const shell=[],outside=[],upper=[];let seed=17
function rand(){seed=seed*16807%2147483647;return seed/2147483647}
function texture(w,h,paint){
 const c=document.createElement('canvas');c.width=w;c.height=h;paint(c.getContext('2d'),w,h)
 const t=new T.CanvasTexture(c);t.anisotropy=4;return t
}
function mesh(g,m,x,y,z){
 const o=new T.Mesh(g,m.isMaterial?m:new T.MeshLambertMaterial({color:m}));o.castShadow=o.receiveShadow=true;scene.add(o);o.position.set(x,y,z);return o
}
const cube=new T.BoxGeometry(),basic=color=>new T.MeshBasicMaterial({color}),mapped=map=>new T.MeshBasicMaterial({map,transparent:true})
function box(x,y,z,w,h,d,m){const o=mesh(cube,m,x,y,z);o.scale.set(w,h,d);return o}
function cyl(x,y,z,r,h,m,top=r){return mesh(new T.CylinderGeometry(top,r,h,48),m,x,y,z)}
function plane(x,y,z,w,h,m){return mesh(new T.PlaneGeometry(w,h),m,x,y,z)}
function label(x,y,z,w,h,s,col='#fff2d8'){
 return plane(x,y,z,w,h,mapped(texture(1024,256,c=>{c.fillStyle=col;c.font='bold 215px Arial';c.textAlign='center';c.textBaseline='middle';c.fillText(s,512,136,1000)})))
}
function surface(color,rib=0){
 return new T.MeshLambertMaterial({map:texture(512,512,(c,w,h)=>{c.fillStyle=color;c.fillRect(0,0,w,h)
 if(rib)for(let i=0;i<w;i+=rib){c.fillStyle='#0009';c.fillRect(i,0,3,h);c.fillStyle='#fff4';c.fillRect(i+3,0,2,h)}
 for(let i=0;i<43000;i++){c.fillStyle=rand()<.5?'#0002':'#fff1';c.fillRect(rand()*w,rand()*h,rand()*3,rand()*4)}})})
}
const steel=0x74818a,edge=0x44515b,pearl=0xe6e8e9,white=basic(0xfffae7),blue=basic(0x009ee5),iron=0x273643
const sack=new T.SphereGeometry(1,14,10),shadeMat=new T.MeshBasicMaterial({color:0x373330,opacity:.22,transparent:true,depthWrite:false})
renderer.shadowMap.enabled=true;renderer.shadowMap.type=T.PCFSoftShadowMap
scene.add(new T.HemisphereLight(0xfffdfa,0xc7d1de,.81))
const sun=new T.DirectionalLight(0xfff1da,.61);scene.add(sun);sun.position.set(21,34,18);sun.castShadow=true
Object.assign(sun.shadow.camera,{left:-29,right:29,bottom:-27,top:27,near:1,far:88})
sun.shadow.mapSize.set(2048,2048);sun.shadow.bias=-.00036;sun.shadow.normalBias=.022
const fill=new T.DirectionalLight(0xe6efff,.2);fill.position.set(-5,4,-6);scene.add(fill)
const panels=[],struct=[],hiddenSide=[],stacks=[],pick=[],nodes=[],probes=[],pulse=[],rings=[],devices=[],cores=[]
const portal=new T.Group,roof=new T.Group,wall=new T.Group;scene.add(portal,roof,wall)
const matMap=new Map()
function beam(x,y,z,w,h,d,m,rz=0){
 if(!matMap.has(m))matMap.set(m,[])
 matMap.get(m).push([x,y,z,w,h,d,rz])
}
function batch(){for(let [m,arr] of matMap){let inst=new T.InstancedMesh(cube,m.isMaterial?m:new T.MeshLambertMaterial({color:m}),arr.length)
 arr.forEach(([x,y,z,w,h,d,rz],i)=>{const o=new T.Object3D();o.position.set(x,y,z);o.scale.set(w,h,d);o.rotation.z=rz;o.updateMatrix();inst.setMatrixAt(i,o.matrix)})
 inst.castShadow=inst.receiveShadow=true;scene.add(inst)}}
const floorMat=surface('#b4b3ac')
floorMat.map.wrapS=floorMat.map.wrapT=T.RepeatWrapping;floorMat.map.repeat.set(8,13)
box(0,-.23,0,24.56,.44,40.5,0x87939b);box(0,-.04,0,24.5,.08,40.45,floorMat)
const ao=texture(512,512,(c,w,h)=>{let g=c.createRadialGradient(256,256,3,256,256,254);g.addColorStop(0,'#101d2cce');g.addColorStop(.63,'#1f334b77');g.addColorStop(1,'#2c486000');c.fillStyle=g;c.fillRect(0,0,w,h)})
function shade(x,y,z,w,d,opacity){let o=plane(x,y,z,w,d,new T.MeshBasicMaterial({map:ao,transparent:true,opacity,depthWrite:false}));o.rotation.x=-Math.PI/2;o.castShadow=false;return o}
shade(-1,-.51,0,48,73,.68);shade(-1,-.49,0,43,57,.65)
for(let x=-10;x<=10;x+=4)beam(x,.006,0,.017,.01,40,0x989791)
for(let z=-20;z<=20;z+=4)beam(0,.006,z,24,.01,.02,0x989791)
for(let s of [-1,1]){
 beam(2.2*s,.016,0,.098,.018,39.8,0xf5bb30)
 for(let z=-19;z<20;z+=1.1)beam(2.39*s,.016,z,.046,.018,.67,0xfff5d5)
}
const rib=surface('#c0c6c9',18),tin=surface('#a6b5c1',14)
for(let m of [rib,tin]){m.map.wrapS=T.RepeatWrapping;m.map.repeat.x=5}
box(-12,4,0,40,.01,.01,pearl).visible=false
const sideL=box(-12,4,0,40,8,.17,rib);sideL.rotation.y=Math.PI/2
const sideR=box(12,4,0,40,8,.17,rib);sideR.rotation.y=-Math.PI/2;wall.add(sideR)
box(0,4,-20,24,8,.19,rib)
for(let s of [-1,1]){
 let tri=new T.BufferGeometry();tri.setAttribute('position',new T.Float32BufferAttribute([-12,8,0,12,8,0,0,11,0],3));tri.setAttribute('uv',new T.Float32BufferAttribute([0,0,1,0,.5,1],2));tri.computeVertexNormals()
 let end=mesh(tri,rib,0,0,20*s);rib.side=T.DoubleSide;if(s===1)portal.add(end)
 let panel=box(s*6,9.58,0,12.85,.18,40.8,tin);panel.rotation.z=-s*Math.atan(.25)
 if(s===1)roof.add(panel)
 for(let z of [-11,9]){
 const sky=box(s*6,9.69,z,2.85,.055,4.7,0x8dabb8);sky.rotation.z=panel.rotation.z
 if(s===1)roof.add(sky)
 }
 const face=box(s*8,4,20,8,8,.21,rib);portal.add(face)
 portal.add(box(s*8,.52,20.13,8,1.04,.12,0xabb0b2))
 portal.add(box(s*6,9.5,20.43,12.78,.28,.18,edge).rotateZ(panel.rotation.z))
 for(let k=0;k<3;k++)portal.add(box(s*(4.12+k*3.89),4,20.22,.21,8,.3,steel))
 for(let y of [5.25,6.17])portal.add(box(s*8,y,20.16,6,.76,.1,0x6d8897))
 for(let dx=-3;dx<=3;dx++)portal.add(box(s*8+dx,5.71,20.23,.075,1.84,.1,pearl))
 for(let j=0;j<2;j++){let x=s*(4.47+j*.98);portal.add(cyl(x,.52,20.65,.094,1.04,0xf7b52e));for(let h of [.5,.8])portal.add(cyl(x,h,20.65,.098,.12,iron))}
}
portal.add(box(0,7,20,8,2,.22,rib),box(0,6.05,20.41,8.6,.42,.68,edge),box(0,7.35,20.23,7.8,1.11,.13,iron),label(0,7.35,20.326,7.1,.66,'G R A I N   /   0 7','#ffffff'))
const door=new T.Group;portal.add(door)
for(let i=0;i<40;i++)door.add(box(0,.075+i*.15,20.03,7.98,.145,.113,i%2?0x647888:0x728593))
door.add(box(0,.075,20.06,8,.15,.2,edge))
for(let z=-20;z<=20;z+=8){
 for(let s of [-1,1]){
 let x=11.74*s
 if(s<0||z===-20)beam(x,4,z,.34,8,.29,steel)
 beam(s*6,9.29,z,12.37,.25,.2,edge,-s*Math.atan(.25))
 beam(s*6,7.67,z,12,.19,.2,steel)
 for(let k=0;k<6;k++){
 let h=2.88-.5*k
 beam(s*(2*k+1),7.68+h/2,z,Math.hypot(2,h),.11,.12,steel,-s*Math.atan(h/2))
 beam(s*2*k,7.68+h/2,z,.1,h,.12,steel)
 }
 if(z<20){
 let pz=z+4
 beam(-11.84,5.68,pz,.15,1.86,5.7,edge)
 beam(-11.73,5.68,pz,.11,1.61,5.51,white)
 for(let k=-2;k<=2;k++)beam(-11.65,5.68,pz+k*.93,.08,1.66,.066,steel)
 if(s===1){wall.add(box(11.92,5.68,pz,.35,1.81,5.7,edge),box(12.11,5.68,pz,.05,1.54,5.4,0x76909f))}
 }
 }
 if(z<20)for(let x of [-10,-6,-2,2,6,10]){let o=box(x,10.78-Math.abs(x)*.25,z+4,.08,.17,8,steel);if(x>0)roof.add(o)}
}
for(let x of [-8,-2,5,10]){
 beam(x,5.55,-19.8,3.68,1.85,.23,edge)
 beam(x,5.55,-19.64,3.5,1.66,.11,white)
 for(let dx of [-1,0,1])beam(x+dx,5.55,-19.55,.07,1.66,.08,steel)
}
for(let x of [-7,5]){beam(x,2.18,-19.79,5.2,4.36,.34,edge);for(let j=0;j<25;j++)beam(x,j*.17+.1,-19.55,4.86,.155,.1,0x98a3a8)}
for(let s of [-1,1]){beam(s*6.37,7.52,0,.22,.26,40,steel)}
for(let z of [-16,-8,0,8,16]){
 beam(-11.73,4,z,.31,8,.31,steel)
 for(let s of [-1,1]){
 let x=s*6.37
 beam(x,3.84,z,.29,7.68,.36,0x969fa3)
 for(let r of [-1,1])beam(x+r*.16,3.84,z,.058,7.68,.51,edge)
 beam(x,.25,z,.54,.48,.62,steel);beam(x,7.48,z,.59,.33,.59,edge)
 shade(x,.032,z,1.9,1.8,.48)
 }
}
for(let x of [-6.37,6.37])for(let z of [-12,-4,4,12]){beam(x,7.04,z,.56,.11,2.85,edge);beam(x,6.96,z,.49,.06,2.76,white)}

