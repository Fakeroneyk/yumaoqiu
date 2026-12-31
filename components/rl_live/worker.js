// This code runs in two separate workers. Ball motion need not wait for pose inference.
;(() => {
  'use strict'
  let pose, shuttle, mode, previous, generation, lastClock
  const surface=new OffscreenCanvas(1,1)
  const ctx=surface.getContext('2d',{willReadFrequently:true,alpha:false})
  const zoomSurface=new OffscreenCanvas(1,1)
  const zoomCtx=zoomSurface.getContext('2d',{alpha:false})
  let scaled,accelerated
  const width=frame=>frame.displayWidth??frame.width
  const height=frame=>frame.displayHeight??frame.height
  const thumbnail=new OffscreenCanvas(24,16)
  const preview=thumbnail.getContext('2d',{willReadFrequently:true,alpha:false})
  let prior

  // Compare the whole view, never the moving crop. This only guards obvious
  // transitions. It does not attempt to identify a person on another shot.
  function changed(frame,epoch) {
    preview.drawImage(frame,0,0,24,16)
    const rgb=preview.getImageData(0,0,24,16).data
    const old=prior
    prior=rgb
    if(generation!==epoch || !old) {
      generation=epoch
      return false
    }
    let changes=0
    for(let i=0;i<rgb.length;i+=4) {
      const amount=Math.abs(rgb[i]-old[i])+Math.abs(rgb[i+1]-old[i+1])+Math.abs(rgb[i+2]-old[i+2])
      if(amount>96) changes++
    }
    return changes>24*16*.55
  }
  function landmarks(canvas,{x,y,w,h}) {
    return pose.detect(canvas).landmarks.map(person=>person.map(p=>{
      // Coordinates extrapolated outside this detector's input are not measurements.
      if(!(p.x>=0 && p.x<=1 && p.y>=0 && p.y<=1)) return null
      return {x:p.x*w+x,y:p.y*h+y,visibility:p.visibility,presence:p.presence}
    }))
  }
  function localPose(frame,box) {
    const x=Math.max(0,Math.round(box.x*width(frame)))
    const y=Math.max(0,Math.round(box.y*height(frame)))
    const w=Math.min(width(frame)-x,Math.round(box.w*width(frame)))
    const h=Math.min(height(frame)-y,Math.round(box.h*height(frame)))
    if(w<1 || h<1) return []
    const scale=384/Math.max(w,h)
    const tw=Math.max(1,Math.round(w*scale)),th=Math.max(1,Math.round(h*scale))
    if(zoomSurface.width!==tw || zoomSurface.height!==th) {
      zoomSurface.width=tw
      zoomSurface.height=th
    }
    zoomCtx.drawImage(frame,x,y,w,h,0,0,tw,th)
    return landmarks(zoomSurface,{x:x/width(frame),y:y/height(frame),w:w/width(frame),h:h/height(frame)})
  }

  // All extra passes use the same paused image. Stop at the first defensible
  // answer, including an ambiguity. Never pool several crops as extra people.
  function searchFrame(frame,poses,request) {
    const aspect=width(frame)/height(frame)
    const wide=RallyFocus.describe(poses,aspect)
    const existing=RallyFocus.pick(wide,request,aspect)
    if(existing.player || existing.ambiguous) return []
    for(const box of RallyFocus.regions(request,aspect)) {
      const zoom=localPose(frame,box)
      const people=RallyFocus.merge(wide,RallyFocus.describe(zoom,aspect),aspect)
      const decision=RallyFocus.pick(people,request,aspect)
      if(decision.player || decision.ambiguous) return zoom
    }
    return []
  }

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
      minPoseDetectionConfidence:.5,minPosePresenceConfidence:.5,
      outputSegmentationMasks:false
    })
    return device
  }

  self.onmessage=async ({data:d})=>{
    const {frame,ms,epoch,seq}=d
    const before=prior,oldGeneration=generation
    try {
      if (d.kind) {
        mode=await start(d)
        postMessage({ready:true,mode})
        return
      }
      if (d.reset) shuttle?.reset()
      if (!frame) return
      if (d.refine) {
        // This still frame has already passed scene and selection checks.
        // Neither advance the cut detector nor replace other players.
        postMessage({refine:true,zoom:localPose(frame,d.crop),ms,epoch,seq})
        return
      }
      const w=width(frame), h=height(frame)
      const scale=Math.min(1,(shuttle?960:1024)/Math.max(w,h))
      const tw=Math.max(1,Math.round(w*scale)),th=Math.max(1,Math.round(h*scale))
      // Resize before CPU access. Never request a 4K pixel buffer for
      // the small scene thumbnail or the shuttle's reduced search area.
      if(d.direct && !scaled) {
        scaled=new OffscreenCanvas(tw,th)
        accelerated=scaled.getContext('2d',{alpha:false})
      }
      const view=d.direct?scaled:surface,context=d.direct?accelerated:ctx
      if (tw!==view.width || th!==view.height) {
        view.width=tw
        view.height=th
      }
      context.drawImage(frame,0,0,tw,th)
      if (shuttle) {
        // A different clock or resolution cannot extend the old track.
        const us=d.direct?frame.timestamp:d.sourceUs
        const decoded=Number.isSafeInteger(us) && us>=0
        const sample=decoded?us/1000:ms,clock=[w,h,decoded].join('/')
        if (epoch!==generation || sample<=previous || clock!==lastClock) shuttle.reset()
        lastClock=clock
        previous=sample
        generation=epoch
        const ball=shuttle.push(context.getImageData(0,0,tw,th),sample,d.poses)
        const path=ball.trail
        if (path.length>=2) {
          const a=path.at(-2), b=path.at(-1)
          ball.speed=1000*Math.hypot((b.x-a.x)*w,(b.y-a.y)*h)/(b.t-a.t)
        }
        postMessage({ball,ms,epoch,seq})
      } else {
        const cut=changed(d.direct?view:frame,epoch)
        const poses=landmarks(view,{x:0,y:0,w:1,h:1})
        // A clear full-frame observation is already in source coordinates.
        // A redundant crop can return a slightly different duplicate pose.
        const observed=d.target && RallyFocus.nearby(RallyFocus.describe(poses,w/h),d.target,w/h).length>0
        let zoom=[]
        if(d.crop && !cut && !observed) {
          zoom=d.search && d.search.ms===ms ? searchFrame(frame,poses,d.search) : localPose(frame,d.crop)
        }
        postMessage({poses,zoom,cut,ms,epoch,seq,local:Boolean(d.crop)})
      }
    } catch (error) {
      if(d.direct) {
        // An unsuccessful inference is not an observation. Replay the
        // scene transition against the last successfully processed image.
        prior=before
        generation=oldGeneration
        if(shuttle) shuttle.reset()
        postMessage({retryBitmap:true,ms,epoch,seq})
        return
      }
      postMessage({failed:true,refine:!!d.refine,detail:String(error.message||error).slice(0,160),ms,epoch,seq})
    } finally {frame?.close()}
  }
})()
