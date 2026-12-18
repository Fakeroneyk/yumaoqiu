'use strict'
// Normalized original-picture coordinates. The four model inputs have one scale per axis.
const W=320,H=192, planeBytes=2*W*2*H*4
const tiles=[
  {view:'F',x:0,y:0,s:1},
  {view:'C',x:.25,y:.25,s:.5},
  {view:'L',x:0,y:.25,s:.5},
  {view:'R',x:.5,y:.25,s:.5}
]
function pixels(rgba,tile){
  if(rgba.length!==planeBytes)throw Error('frame size')
  const out=new Uint8Array(W*H*4)
  const stride=W*2*4
  if(tile.view==='F'){
    // Two by two area average for full-frame input. Crops take the corresponding pixels exactly.
    for(let y=0;y<H;y++){
      for(let x=0;x<W;x++){
        const i=2*y*stride+8*x,j=(y*W+x)*4
        for(let k=0;k<4;k++){
          out[j+k]=(rgba[i+k]+rgba[i+4+k]+rgba[i+stride+k]+rgba[i+stride+4+k]+2)>>2
        }
      }
    }
  }else{
    for(let y=0;y<H;y++){
      const start=(2*H*tile.y+y)*stride+2*W*tile.x*4
      out.set(rgba.subarray(start,start+W*4),y*W*4)
    }
  }
  return out
}
function globalPose(p,{view,s,x,y}){
  const X=u=>x+s*u,Y=v=>y+s*v
  const [x1,y1,x2,y2]=p.box
  const edge=view!=='F'&&((x>0&&x1<.025)||(x+s<1&&x2>.975)||y1<.025||y2>.975)
  return {...p,view,edge,x:X(p.x),y:Y(p.y),foot:Y(p.foot),h:p.h*s,
    box:[X(x1),Y(y1),X(x2),Y(y2)],k:p.k.map(([u,v,q])=>[X(u),Y(v),q])}
}
function iou(a,b){
  const [x,y,r,t]=a.box,[u,v,w,z]=b.box
  const overlap=Math.max(0,Math.min(r,w)-Math.max(x,u))*Math.max(0,Math.min(t,z)-Math.max(y,v))
  const union=(r-x)*(t-y)+(w-u)*(z-v)-overlap
  return union>0?overlap/union:0
}
function duplicate(a,b){
  if(a.view===b.view||iou(a,b)<.3)return false
  const h=Math.min(a.h,b.h)
  if(!(h>0)||Math.hypot(a.x-b.x,a.y-b.y)>.18*h)return false
  const deltas=[]
  for(let j=5;j<17;j++){
    const [x,y,p]=a.k[j],[u,v,q]=b.k[j]
    if(Math.min(p,q)>=.25)deltas.push(Math.hypot(x-u,y-v))
  }
  if(deltas.length<4)return false
  deltas.sort((x,y)=>x-y)
  return deltas[Math.floor(deltas.length/2)]<=.20*h
}
function fuse(raw){
  const priority=p=>p.score-(p.edge?.2:0)
  const ranked=raw.slice().sort((a,b)=>priority(b)-priority(a)||a.view.localeCompare(b.view,'en'))
  const kept=[]
  let ambiguous=0
  for(const p of ranked){
    if(kept.some(a=>duplicate(a,p)))continue
    // High overlap without sufficient matching evidence remains ambiguous.
    if(kept.some(a=>a.view!==p.view&&iou(a,p)>=.3))ambiguous++
    kept.push(p)
  }
  return {kept,ambiguous,removed:raw.length-kept.length}
}
module.exports={W,H,planeBytes,tiles,pixels,globalPose,iou,duplicate,fuse}
