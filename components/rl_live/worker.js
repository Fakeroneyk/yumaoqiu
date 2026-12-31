// This code runs in two separate workers. Ball motion need not wait for pose inference.
;(() => {
  'use strict'
  let pose, shuttle, mode, previous, generation
  const surface=new OffscreenCanvas(1,1)
  const ctx=surface.getContext('2d',{willReadFrequently:true,alpha:false})

  async function start({kind,wasm,model,device}) {
    if (kind==='shuttle') {
      shuttle=RallyShuttle.create()
      return 'pixel'
    }
    self.Module={wasmBinary:new Uint8Array(wasm)}
    const canvas=new OffscreenCanvas(1,1)
    // Independent images are also valid after an arbitrary seek or a file change.
    pose=await self.exports.PoseLandmarker.createFromOptions({
      wasmLoaderPath:'',wasmBinaryPath:'offline.wasm'
    },{
      baseOptions:{modelAssetBuffer:new Uint8Array(model),delegate:device},
      canvas,runningMode:'IMAGE',numPoses:4,
      minPoseDetectionConfidence:.36,minPosePresenceConfidence:.45,
      outputSegmentationMasks:false
    })
    return device
  }

  self.onmessage=async ({data:d})=>{
    const {frame,ms,epoch,seq}=d
    try {
      if (d.kind) {
        mode=await start(d)
        postMessage({ready:true,mode})
        return
      }
      if (d.reset) shuttle?.reset()
      if (!frame) return
      const w=frame.width, h=frame.height
      const box=(!shuttle && d.crop) || {x:0,y:0,w:1,h:1}
      const scale=Math.min(1,(shuttle?960:1024)/Math.max(w*box.w,h*box.h))
      const tw=Math.max(1,Math.round(w*box.w*scale)),th=Math.max(1,Math.round(h*box.h*scale))
      if (tw!==surface.width || th!==surface.height) {
        surface.width=tw
        surface.height=th
      }
      ctx.drawImage(frame,box.x*w,box.y*h,box.w*w,box.h*h,0,0,tw,th)
      if (shuttle) {
        if (epoch!==generation || ms<=previous) shuttle.reset()
        previous=ms
        generation=epoch
        const ball=shuttle.push(ctx.getImageData(0,0,tw,th),ms,d.poses)
        const path=ball.trail
        if (path.length>=2) {
          const a=path.at(-2), b=path.at(-1)
          ball.speed=1000*Math.hypot((b.x-a.x)*w,(b.y-a.y)*h)/(b.t-a.t)
        }
        postMessage({ball,ms,epoch,seq})
      } else {
        const {landmarks}=pose.detect(surface)
        const poses=landmarks.map(person=>person.map(p=>({
          x:p.x*box.w+box.x,y:p.y*box.h+box.y,visibility:p.visibility,presence:p.presence
        })))
        postMessage({poses,ms,epoch,seq,local:Boolean(d.crop)})
      }
    } catch (error) {
      postMessage({failed:true,detail:String(error.message||error).slice(0,160),ms,epoch,seq})
    } finally {frame?.close()}
  }
})()
