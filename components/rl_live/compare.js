// The comparison belongs to the frozen row, independent of live selection.
;(() => {
  'use strict'
  // Capture the timestamp and the bitmap from one immutable decoded image.
  // Keep live measurement available on players without VideoFrame support.
  function dimensions(video,frame,width,height) {
    return width===video.videoWidth && height===video.videoHeight &&
      width===frame.displayWidth && height===frame.displayHeight
  }
  // For high-resolution playback, transfer an independent decoder
  // reference to each worker. Stills retain the bitmap verification path.
  function playback(video,lane,ms) {
    if(video.paused || Math.max(video.videoWidth,video.videoHeight)<2560 || lane.useBitmap)
      return null
    let frame
    try {
      frame=new VideoFrame(video)
      const pts=frame.timestamp,width=video.videoWidth,height=video.videoHeight
      if(!frame.rotation && !frame.flip && dimensions(video,frame,width,height) &&
          Number.isSafeInteger(pts) && pts>=0 && Math.abs(pts-ms*1000)<=50000) {
        lane.pts=pts
        lane.frameWidth=width
        lane.frameHeight=height
        return frame
      }
    } catch {}
    frame?.close()
    return null
  }
  function bitmap(video,lane) {
    let frame
    try {frame=new VideoFrame(video)} catch {}
    try {
      const pts=frame?.timestamp
      // Preserve the geometry of this particular request. A local pass
      // may use a different resolution even if the size later reverts.
      lane.frameWidth=video.videoWidth
      lane.frameHeight=video.videoHeight
      lane.pts=Number.isSafeInteger(pts) && pts>=0 &&
        dimensions(video,frame,lane.frameWidth,lane.frameHeight)?pts:null
      return createImageBitmap(frame||video)
    } finally {frame?.close()}
  }
  // A manual mark refers to the decoded image, not to the seek slider.
  function still(video,recovery=null) {
    let frame
    try {
      frame=new VideoFrame(video)
      const pts=frame.timestamp,clock=video.currentTime*1e6
      const width=video.videoWidth,height=video.videoHeight
      const timed=Number.isSafeInteger(pts) && pts>=0
      if(!Number.isFinite(clock) || (timed && (!(pts<video.duration*1e6) ||
          pts>clock+2000 || pts<clock-220000)) ||
          !Number.isSafeInteger(width) || !Number.isSafeInteger(height) || width<1 || height<1)
        return null
      if(!timed || !dimensions(video,frame,width,height)) {
        // A usable but stale timestamp must still veto playback recovery.
        if(recovery && (!timed || Math.abs(pts-recovery.ms*1000)<=50000)) recovery.bitmap=true
        return null
      }
      return {pts,t:Math.round(pts/1000),width,height,metrics:[],pose:null}
    } catch {
      if(recovery && !frame) recovery.bitmap=true
      return null
    } finally {frame?.close()}
  }
  function time(sample) {
    if(!Number.isSafeInteger(sample?.pts) || sample.pts<0 ||
        Math.round(sample.pts/1000)!==sample.t) return null
    return sample.pts
  }
  // Integer milliseconds can round to just before the requested frame.
  function target(sample) {
    const pts=time(sample)
    return pts===null || pts%1000===0 ? sample.t/1000 : (pts+100)/1e6
  }
  function matches(video,sample) {
    const pts=time(sample)
    if(pts===null) return false
    let frame
    try {
      frame=new VideoFrame(video)
      return frame.timestamp===pts && dimensions(video,frame,sample.width,sample.height)
    } catch {return false}
    finally {frame?.close()}
  }
  function create(el) {
    const panel=el('compare'),start=el('compareStart'),end=el('compareEnd')
    const status=el('compareStatus')
    function highlight(key,message='') {
      panel.dataset.current=key
      start.setAttribute('aria-pressed',String(key==='start'))
      end.setAttribute('aria-pressed',String(key==='end'))
      status.textContent=message
    }
    function hide() {
      panel.hidden=true
      highlight('')
    }
    function column(button,key,title,sample,side) {
      const t=sample.t
      const pad=n=>String(n).padStart(2,'0')
      const time=document.createElement('span')
      time.textContent=pad(Math.floor(t/60000))+':'+pad(Math.floor(t/1000)%60)+'.'+String(t%1000).padStart(3,'0')
      button.replaceChildren(title,time)
      button.setAttribute('aria-label','定位动作'+title+' '+time.textContent)
      for(const [id,label] of [['Elbow',side+'肘投影角'],['Knee',side+'膝投影角'],['Spread','双踝横距']]) {
        const metric=sample.metrics.find(item=>item.label===label)
        el(key+id).textContent=metric?.value??'—'
      }
    }
    function show(event) {
      const side=event.side==='left'?'左':'右'
      el('compareSide').textContent=side+'手'
      column(start,'start','起点',event.samples[0],side)
      column(end,'end','提示时刻',event.samples.at(-1),side)
      panel.hidden=false
    }
    hide()
    return {show,hide,highlight}
  }
  globalThis.RallyCompare=Object.freeze({create,bitmap,playback,target,matches,time,still,dimensions})
})()
