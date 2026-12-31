// Pause-only, same-source navigation. The worker provides display order.
// Only the decoder can confirm that a requested neighbour is on screen.
;(() => {
  'use strict'
  function find(times,pts,tolerance=2) {
    let lo=0,hi=times.length
    while(lo<hi) {
      const mid=(lo+hi)>>>1
      if(times[mid]<pts-tolerance) lo=mid+1
      else hi=mid
    }
    if(lo===times.length || times[lo]>pts+tolerance ||
        (lo+1<times.length && times[lo+1]<=pts+tolerance)) return -1
    return lo
  }
  function create(el,workerUrl,hooks) {
    const video=el('video'),bar=el('frameTools'),status=el('frameStatus')
    const prev=el('framePrev'),next=el('frameNext')
    let reader=null,times=null,job=null,verified=null,failed=false
    function stop() {
      if(!reader) return
      clearTimeout(reader.expiry)
      reader.worker.terminate()
      reader=null
    }
    function cancel() {
      if(job) {
        clearTimeout(job.retry)
        clearTimeout(job.expiry)
      }
      job=verified=null
      failed=false
    }
    function reset() {
      stop()
      cancel()
      times=null
      display('idle','')
      bar.hidden=true
    }
    function open(file) {
      reset()
      if(!file?.slice || !Number.isSafeInteger(file.size)) return
      try {
        const worker=new Worker(workerUrl())
        const current=reader={worker}
        const finish=data=>{
          if(reader!==current) return
          stop()
          if(data && ArrayBuffer.isView(data) && data.BYTES_PER_ELEMENT===8 && data.length)
            times=data
          update()
        }
        worker.onmessage=e=>finish(e.data)
        worker.onerror=()=>finish(null)
        current.expiry=setTimeout(()=>finish(null),15000)
        worker.postMessage({file})
      } catch {stop()}
    }
    function display(state,message,i=-1) {
      const index=i<0?'':String(i)
      if(status.dataset.state===state && status.dataset.index===index && status.textContent===message) return
      status.dataset.state=state
      status.dataset.index=index
      status.textContent=message
      prev.disabled=state!=='ready' || i===0
      next.disabled=state!=='ready' || i+1>=times.length
    }
    function allowed() {
      return video.paused && !video.error && video.readyState>=2 && hooks.allowed()
    }
    function image() {
      let frame
      try {
        frame=new VideoFrame(video)
        const width=video.videoWidth,height=video.videoHeight,pts=frame.timestamp
        if(!Number.isSafeInteger(pts) || pts<0 || width<=0 || height<=0 ||
            !RallyCompare.dimensions(video,frame,width,height)) return null
        const index=find(times,pts)
        return index<0?null:{pts,width,height,index}
      } catch {return null}
      finally {frame?.close()}
    }
    function same(a,b) {
      return !!a && a.index===b.index && a.width===b.width && a.height===b.height
    }
    function blocked() { return !!job || failed }
    function failure() {
      cancel()
      failed=true
      display('failed','未核对到目标帧，请拖动进度条重新定位。')
      hooks.clear()
    }
    function update() {
      bar.hidden=!allowed()
      if(job) return
      if(bar.hidden) return display('idle','')
      if(failed) return
      if(reader) return display('loading','正在读取帧时间…')
      if(!times) return display('unsupported','没有可用的帧时间表，可用 ±0.1 秒微调。')
      if(video.seeking) return display('pending','正在定位…')
      const current=image()
      if(verified && (!same(current,verified) || current.pts!==verified.pts)) return failure()
      if(!current) return display('idle','无法核对当前帧，请用 ±0.1 秒微调。')
      display('ready','第 '+(current.index+1)+' / '+times.length+' 帧',current.index)
    }
    function target(i) {
      // Move just inside the sample interval to avoid rounding to its predecessor.
      const us=times[i],end=times[i+1]??video.duration*1e6
      return (us+Math.min(100,Math.max(0,Math.floor((end-us)/4))))/1e6
    }
    function noteTarget(ms) {
      if(!times) return ms/1000
      const i=find(times,ms*1000,502)
      // The decoder and the table can differ by up to two microseconds
      // on opposite sides of the same millisecond rounding boundary.
      return i>=0 && times[i]<ms*1000+502?target(i):ms/1000
    }
    function confirmed(sample) {
      if(!verified) return !blocked()
      const now=sample||image()
      if(now && now.width===verified.width && now.height===verified.height &&
          now.pts===verified.pts && atTarget(verified)) return true
      failure()
      return false
    }
    function note() {
      if(!confirmed()) return false
      return verified?{manual:true,t:Math.round(verified.pts/1000)}:null
    }
    function advance(delta) {
      if(!allowed() || video.seeking || blocked() || !times || !confirmed()) return
      const from=image()
      if(!from || !confirmed(from) || String(from.index)!==status.dataset.index) return update()
      const index=from.index+delta
      if(index<0 || index>=times.length) return
      const time=target(index)
      if(!Number.isFinite(time) || time<0 || time>=video.duration) return failure()
      verified=null
      const ticket=job={index,time,width:from.width,height:from.height}
      display('pending','正在定位第 '+(index+1)+' 帧…')
      hooks.clear()
      ticket.expiry=setTimeout(()=>{if(job===ticket) failure()},5000)
      try {video.currentTime=time}
      catch {failure()}
    }
    function atTarget(p) {
      return video.paused && !video.error && Math.abs(video.currentTime-p.time)<.000003
    }
    function seeking() {
      // A queued notification carries no authority to release a verified
      // or failed step. Explicit navigation cancels the step at its source.
      if(!video.seeking || job) return
      if(!failed && (!verified || !atTarget(verified))) cancel()
    }
    function arrived() {
      const p=job
      if(!p) {update();return !!verified || failed}
      if(!atTarget(p)) {failure();return true}
      function verify() {
        if(job!==p || video.seeking || !atTarget(p)) return
        const shown=image()
        if(!same(shown,p)) {
          p.retry=setTimeout(verify,25)
          return
        }
        cancel()
        verified={...shown,time:p.time}
        update()
        if(!failed) hooks.landed(Math.round(shown.pts/1000))
      }
      clearTimeout(p.retry)
      verify()
      return true
    }
    prev.onclick=()=>advance(-1)
    next.onclick=()=>advance(1)
    reset()
    return {open,reset,cancel,update,seeking,arrived,blocked,confirmed,note,noteTarget,
      locked:()=>verified,reject:failure}
  }
  globalThis.RallyStep=Object.freeze({create,find})
})()
