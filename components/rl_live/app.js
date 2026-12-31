// The two worker lanes each hold at most one frame. An old response cannot
// overwrite the current playback after a seek, selection change or replacement.
;(() => {
  const el=id=>document.getElementById(id)
  const video=el('video'), overlay=el('overlay'), ctx=overlay.getContext('2d')
  const bones=el('bones'), speed=el('speed'), trail=el('trail'), analysis=el('analysis')
  const poseState=el('poseState'), side=el('side'), form=RallyForm.create()
  const selectionBox=el('selectionBox')
  const pauseOnLoss=el('pauseOnLoss'), lossHud=el('lossHud')
  const hint=el('measurementHint')
  let gesture=null,ignoreClick=false,correction=null
  const active=()=>bones.checked || analysis.checked
  const aspect=()=>video.videoWidth/video.videoHeight || 1
  const stamp=t=>{
    const tenths=Math.floor(t*10+.0001)
    return String(Math.floor(tenths/600)).padStart(2,'0')+':'+
      String(Math.floor(tenths/10)%60).padStart(2,'0')+'.'+tenths%10
  }
  function bytes(key) {
    const raw=atob(offline[key]), out=new Uint8Array(raw.length)
    for(let i=0;i<raw.length;i++) out[i]=raw.charCodeAt(i)
    return out
  }
  // A file: page and its workers may have distinct opaque origins. Bundle the
  // scripts into the workers directly so no cross-origin imports are needed.
  const workerURL=parts=>URL.createObjectURL(new Blob([...parts,'\n;',bytes('worker')],{type:'text/javascript'}))
  const urls={
    pose:workerURL(['self.exports={};(function(exports){\n',bytes('vision'),'\n})(self.exports);\n',bytes('loader')]),
    shuttle:workerURL([bytes('shuttle')])
  }
  let indexUrl
  const steps=RallyStep.create(el,()=>indexUrl??=URL.createObjectURL(
    new Blob([bytes('timeline')],{type:'text/javascript'})),{
    allowed:()=>media && el('empty').hidden && !review && !correction?.active(),
    clear:()=>{
      clearLock('逐帧定位后请重新点选球员。')
      resetFrames()
      watch()
    },
    landed:ms=>{
      updateClock()
      showFrame(ms)
    }
  })
  let media='',epoch=0,seq=0,frameTime=0,poseTime=-1,ballTime=-1,ball=null
  let people=[],focus=null,probe=null,crop=null,lastEvent=null,frameRequest=null,frameVersion=0
  let missing=null,review=null,others=[],reading=null,selection=null,poseClock=-1,posePts=null
  let started=0,frames=0,ballFrames=0,poseFrames=0
  const pose={kind:'pose',revision:0}, shuttle={kind:'shuttle',revision:0}
  const enabled=lane=>lane===pose ? active() : trail.checked||speed.checked
  const fresh=t=>t>=0 && frameTime-t>=-2 && frameTime-t<=220
  // Frame callbacks and worker replies can both stop before the media clock.
  // Check the actual image age even when the latest callback itself is recent.
  function expiredPose(ms,pts) {
    if(video.paused || review || ms<0) return false
    const age=video.currentTime*1000-(Number.isSafeInteger(pts)?pts/1000:ms)
    return age>220 || age < -50
  }
  function hardware() {
    const gl=document.createElement('canvas').getContext('webgl2')
    const ext=gl?.getExtension('WEBGL_debug_renderer_info')
    const name=ext && gl.getParameter(ext.UNMASKED_RENDERER_WEBGL)
    gl?.getExtension('WEBGL_lose_context')?.loseContext()
    return name && !/swiftshader|software|llvmpipe|microsoft basic/i.test(name) ? 'GPU' : 'CPU'
  }
  function init(lane,device) {
    lane.worker?.terminate()
    lane.ready=false
    lane.busy=false
    lane.extra=null
    lane.last=-1
    const worker=lane.worker=new Worker(urls[lane.kind])
    function failed(reason) {
      if(lane.worker!==worker) return
      worker.terminate()
      lane.ready=false
      lane.worker=null
      console.warn(lane.kind,String(reason).slice(0,180))
      if(lane===pose) {
        const fallback=device==='GPU'
        poseState.dataset.state=fallback?'loading':'failed'
        poseState.textContent=fallback?'正在切换到 CPU 姿态分析…':'姿态不可用，请用新版 Edge 打开并启用图形加速'
        poseTime=-1
        people=[]
        if(!review) clearLock(fallback?'模型切换中，就绪后请重新点选。':'模型不可用，无法分析动作。')
        if(fallback) init(lane,'CPU')
      } else {
        el('ballState').textContent='球迹分析不可用，请用新版 Edge 重新打开。'
        ball=null
      }
      draw()
    }
    worker.onerror=e=>failed(e.message || 'worker failed')
    worker.onmessage=({data:d})=>{
      if(lane.worker!==worker) return
      if(lane===pose && d.refine) {
        if(!lane.extra || lane.extra.seq!==d.seq) return
        const r=lane.extra
        lane.extra=null
        lane.busy=false
        finishDetail(r,d)
        send(lane)
        return
      }
      lane.busy=false
      if(d.retryBitmap) {
        if(d.epoch===epoch && lane.sent===lane.revision) {
          lane.useBitmap=true
          lane.last=-1
        }
        send(lane)
        return
      }
      // A change of selection invalidates the local observation, not the cut
      // that separates the old frame from the next one in this same video.
      if(lane===pose && d.cut && d.epoch===epoch && !video.seeking) {
        // A new click or drag on the still frame belongs to that image.
        // Discard the old observations, not the user's fresh selection.
        const still=video.paused && d.ms<=frameTime
        if(!still || gesture?.ms!==frameTime) cancelDrag()
        people=[]
        poseTime=-1
        const newSearch=still && probe?.paused && probe.ms===frameTime
        if(!newSearch && (probe || focus || missing)) {
          // An old cut can invalidate the selection, but must not interrupt
          // playback on behalf of a selection that has already changed.
          loseFocus('镜头已变化，请重新点选球员。','镜头变化',
            lane.sent===lane.revision && !d.failed && fresh(d.ms))
        }
        draw()
      }
      if(d.epoch!==undefined && (d.epoch!==epoch || lane.sent!==lane.revision)) {
        send(lane)
        return
      }
      if(d.failed) return failed(d.detail)
      if(d.ready) {
        lane.ready=true
        if(lane===pose) {
          poseState.dataset.state='ready'
          poseState.textContent=d.mode+' 姿态模型已就绪'
        }
      } else if(d.epoch===epoch && enabled(lane) && !video.seeking) {
        if(lane===pose) {
          if(video.paused && lane.pts!==null && reconcileImage(true)) return
          overlay.dataset.poseFrames=String(++poseFrames)
          overlay.dataset.poseMs=d.ms
          overlay.dataset.lag=frameTime-d.ms
          if(fresh(d.ms) && !expiredPose(d.ms,pose.pts)) accept(d)
        } else {
          overlay.dataset.ballFrames=String(++ballFrames)
          ballTime=d.ms
          ball=d.ball
        }
        draw()
      }
      if(d.ready || d.epoch!==epoch || video.paused) send(lane)
    }
    const model=lane===pose ? bytes('model').buffer : null
    const wasm=lane===pose ? bytes('wasm').buffer : null
    worker.postMessage({kind:lane.kind,model,wasm,device},model?[model,wasm]:[])
  }
  async function send(lane) {
    const extra=lane===pose && reading?.queued && currentStill(reading)?reading:null
    if(!media || frameTime<0 || steps.blocked() || !lane.ready || lane.busy || !enabled(lane) || video.readyState<2 ||
        video.seeking || (!extra && frameTime===lane.last)) return
    if(extra) {
      extra.queued=false
      lane.extra=extra
    } else if(lane===pose) lane.captured=video.currentTime
    lane.busy=true
    const ms=frameTime, gen=epoch,revision=lane.revision,worker=lane.worker
    lane.requested=ms
    lane.requestRevision=revision
    lane.requestEpoch=gen
    lane.last=ms
    const poses=lane===shuttle && fresh(poseTime) ? people.map(p=>p.pose) : []
    let direct=null
    try {
      const lock=steps.locked(),capture=extra||lane
      if(!review && !lock && !extra && !correction?.active())
        direct=RallyCompare.playback(video,lane,ms)
      const large=Math.max(video.videoWidth,video.videoHeight)>=2560
      const frame=direct || await (lane===pose || lock || large ?
        RallyCompare.bitmap(video,capture) : createImageBitmap(video))
      if(worker!==lane.worker) { frame.close();return }
      if(gen!==epoch || revision!==lane.revision || video.seeking || !enabled(lane) ||
          (extra && !currentStill(extra))) {
        frame.close()
        lane.busy=false
        if(extra) {
          lane.extra=null
          finishDetail(extra)
        }
        send(lane)
        return
      }
      // A verified step cannot use the playback tolerance, even for the
      // shuttle worker. Check the exact source of each actual bitmap.
      if(lock && (capture.pts!==lock.pts || capture.frameWidth!==lock.width ||
          capture.frameHeight!==lock.height || ms!==Math.round(lock.pts/1000))) {
        frame.close()
        lane.busy=false
        if(extra) lane.extra=null
        if(steps.locked()===lock) steps.reject()
        else send(lane)
        return
      }
      if(lane===pose && !extra) {
        const landing=lane.landing===ms
        lane.landing=null
        const offClock=lane.pts!==null && Math.abs(lane.pts-ms*1000)>50000
        const wrongEndpoint=frozen() && (lane.pts===null || lane.pts!==review.observation.pts)
        if(offClock || wrongEndpoint) {
          // Do not label a stale image with the requested time or let it
          // influence the scene detector, another selection or a bookmark.
          frame.close()
          lane.busy=false
          people=[]
          poseTime=-1
          posePts=null
          if(!review) clearLock('画面时间未对齐，请重新点选球员。')
          draw()
          if(frameTime!==ms) send(lane)
          else if(landing && offClock && !review && video.paused) {
            // A normal seeked event may precede the first new decoded
            // image. Let the next frame callback or one timer retry it.
            lane.last=-1
            setTimeout(()=>{
              if(gen===epoch && worker===lane.worker && revision===lane.revision &&
                  lane.last===-1 && frameTime===ms && video.paused && !review &&
                  Math.round(video.currentTime*1000)===ms) send(lane)
            },50)
          }
          return
        }
      }
      lane.sent=revision
      if(extra) {
        extra.seq=++seq
        worker.postMessage({frame,ms,epoch:gen,seq,refine:true,
          crop:RallyFocus.detailRegion(extra.person,aspect())},[frame])
        return
      }
      const anchor=lane===pose && (focus||missing?.player)
      const target=anchor?{x:anchor.x,y:anchor.y,size:anchor.size}:null
      const search=lane===pose && probe?.paused ? probe : null
      lane.worker.postMessage({frame,ms,epoch:gen,seq:++seq,poses,crop:lane===pose?crop:null,target,search,
        direct:!!direct,sourceUs:large?capture.pts:null},[frame])
    } catch {
      direct?.close()
      if(worker!==lane.worker) return
      lane.busy=false
      if(direct) {
        lane.useBitmap=true
        lane.last=-1
        send(lane)
        return
      }
      if(extra) {
        lane.extra=null
        finishDetail(extra)
        send(lane)
        return
      }
      if(gen!==epoch || revision!==lane.revision) send(lane)
      else if(lane===pose && probe) clearLock('无法读取画面，请重新点选。')
    }
  }
  function resetFrames() {
    cancelDrag()
    ++epoch
    if(frameTime<0) frameTime=0
    pose.landing=null
    pose.last=shuttle.last=poseTime=ballTime=-1
    ball=null
    people=[]
    form.reset()
    draw()
  }
  function showFrame(ms,fromCallback=false) {
    if(video.seeking || !media || steps.blocked() || video.readyState<2) return
    if(frameTime<0) {
      const fallback=fromCallback && !video.paused && !review && !correction.active() &&
        Number.isFinite(ms) && ms>=0 && Math.abs(video.currentTime*1000-ms)<=50 ? {ms} : null
      const image=RallyCompare.still(video,fallback)
      if(image) {
        if(Math.abs(image.t-ms)>50) return
        ms=image.t
      } else if(!fallback?.bitmap) return
    }
    frameTime=ms
    if(reading && reading.ms!==ms) forgetDetail()
    if(gesture && gesture.ms!==ms) cancelDrag()
    if(probe?.paused && (!video.paused || probe.ms!==ms)) cancelSearch()
    if(RallyFocus.expired(probe,ms)) clearLock('画面已变化，请暂停后重新点选。')
    // A still-only job can occupy the lane after resuming. Expire the
    // selection normally, but that delay alone is no evidence of player loss.
    if(focus && pose.extra && ms>poseTime) pose.blockedByDetail=true
    const anchor=missing?.ms??poseTime
    if((focus || missing) && ms-anchor>220) {
      // The newest image may still be running. Blank the readings now but
      // let a timely, unambiguous reply bridge the gap by source timestamp.
      if(pose.busy && pose.requestEpoch===epoch && pose.requestRevision===pose.revision &&
          pose.requested>anchor && pose.requested-anchor<=220 && fresh(pose.requested)) {
        if(focus) suspend(anchor)
      } else if(pose.blockedByDetail) clearLock('实时分析未跟上，请重新点选。')
      else loseFocus()
    }
    send(shuttle)
    send(pose)
    draw()
  }
  function watch() {
    if(frameRequest!==null) video.cancelVideoFrameCallback(frameRequest)
    const version=++frameVersion
    frameRequest=video.requestVideoFrameCallback((_,meta)=>{
      // An already dispatched callback may outlive cancellation. It must not
      // move the playhead's measurements or create a second callback chain.
      if(version!==frameVersion) return
      frameRequest=null
      watch()
      if(video.seeking || steps.blocked() || finishReview()) return
      if(video.paused && steps.locked()) return steps.update()
      recheckStill()
      const ms=Math.round(meta.mediaTime*1000)
      if(Math.abs(meta.mediaTime-video.currentTime)>(review ? .05 : .25)) return
      if(review?.mode==='slow' && ms<frameTime) return
      showFrame(ms,true)
      updateClock()
      if(video.paused) return
      const now=performance.now()
      ++frames
      if(now-started>=1000) {
        el('fps').textContent=Math.round(frames*1000/(now-started))+' 帧/秒 · 视频'
        started=now
        frames=0
      }
    })
  }
  function bounds() {
    const w=video.videoWidth||16,h=video.videoHeight||9
    const ratio=Math.min(overlay.width/w,overlay.height/h)
    return {x:(overlay.width-w*ratio)/2,y:(overlay.height-h*ratio)/2,w:w*ratio,h:h*ratio}
  }
  const edges=[[11,12],[11,13],[13,15],[12,14],[14,16],[11,23],[12,24],[23,24],
    [23,25],[25,27],[24,26],[26,28],[27,29],[29,31],[27,31],[28,30],[30,32],[28,32]]
  function painter(ctx,{x,y,w,h},unit) {
    const X=p=>x+w*p.x, Y=p=>y+h*p.y
    const line=(a,b,color,width)=>{
      ctx.strokeStyle=color
      ctx.lineWidth=unit*width
      ctx.beginPath()
      ctx.moveTo(X(a),Y(a))
      ctx.lineTo(X(b),Y(b))
      ctx.stroke()
    }
    const dot=(p,color,r)=>{
      ctx.fillStyle=color
      ctx.beginPath()
      ctx.arc(X(p),Y(p),unit*r,0,2*Math.PI)
      ctx.fill()
    }
    function skeleton(joints,color) {
      for(const [a,b] of edges) {
        if(!RallyFocus.visible(joints[a]) || !RallyFocus.visible(joints[b])) continue
        line(joints[a],joints[b],'#061920a8',4.3)
        line(joints[a],joints[b],color,2)
      }
      for(const i of [0,11,12,13,14,15,16,23,24,25,26,27,28,31,32]) {
        if(!RallyFocus.visible(joints[i])) continue
        dot(joints[i],'#0b252a',3.7)
        dot(joints[i],color,2.6)
      }
    }
    return {line,dot,skeleton}
  }
  function draw() {
    if(people.length && expiredPose(poseTime,posePts)) {
      people=[]
      if(focus) suspend(poseTime)
    }
    steps.update()
    updateMark()
    overlay.dataset.drag=video.paused && analysis.checked?'on':'off'
    hint.hidden=!video.paused || !focus || !hint.textContent
    const {x,y,w,h}=bounds()
    const {line,dot,skeleton}=painter(ctx,{x,y,w,h},Math.max(1,devicePixelRatio*.85,w/1250))
    ctx.clearRect(0,0,overlay.width,overlay.height)
    ctx.lineCap='round'
    ctx.save()
    ctx.beginPath()
    ctx.rect(x,y,w,h)
    ctx.clip()
    const shown=active() && fresh(poseTime) && liveAligned() ? people : []
    const detail=reading?.replacement
    overlay.dataset.refined=String(!!detail)
    el('playerCount').textContent=shown.length
    el('badge').hidden=!focus || !analysis.checked || !shown.includes(focus)
    overlay.dataset.selectedView=el('badge').hidden?'':focus.local?'zoom':'wide'
    if(!el('badge').hidden) el('badge').textContent='已选球员 · '+(side.value==='left'?'左手':'右手')+
      (detail?' · 局部复查':'')
    const sample=recordedSample()
    if(review && review.sample!==sample) {
      review.sample=sample
      showMetrics(sample?.metrics)
    }
    syncFull()
    if(bones.checked) {
      for(const p of shown) skeleton(p===focus && detail?detail.pose:p.pose,p===focus?'#ffe17c':'#41ffd9')
      if(sample?.pose) skeleton(sample.pose,'#ffe17c')
    }
    const current=fresh(ballTime) && ball?.point
    if(trail.checked && current) {
      const path=ball.trail
      for(let i=1;i<path.length;i++) {
        ctx.globalAlpha=.28+.72*i/(path.length-1)
        line(path[i-1],path[i],'#142528ad',5)
        line(path[i-1],path[i],'#d5ff54',2.7)
      }
      ctx.globalAlpha=1
      dot(current,'#183324',5.8)
      dot(current,'#dbff61',4.2)
    }
    ctx.restore()
    const valid=current && speed.checked && Number.isFinite(ball.speed)
    el('hud').hidden=!valid
    el('speedValue').textContent=el('velocity').textContent=valid?Math.round(ball.speed):'—'
  }
  new ResizeObserver(()=>{
    cancelDrag()
    overlay.width=Math.round(overlay.clientWidth*devicePixelRatio)
    overlay.height=Math.round(overlay.clientHeight*devicePixelRatio)
    draw()
  }).observe(el('stage'))
  const fullBar=el('fullBar'),fullSide=el('fullSide'),fullRelease=el('fullRelease')
  const fullReadings=el('fullReadings'),fullToggle=el('fullToggle'),fullSource=el('fullSource')
  const fields=['肘投影角','膝投影角','双踝横距']
  const values=['fullElbow','fullKnee','fullSpread'].map(el)
  const layers=[[el('fullBones'),bones],[el('fullTrail'),trail],
    [el('fullSpeed'),speed],[el('fullAnalysis'),analysis]]
  let measurement=null
  const inFull=()=>document.fullscreenElement===el('deck')
  const text=(node,value)=>{if(node.textContent!==value) node.textContent=value}
  function syncLayers() {
    for(const [button,source] of layers) {
      button.setAttribute('aria-pressed',String(source.checked))
      button.disabled=source.disabled || (source===analysis && !!correction?.active())
    }
  }
  for(const [button,source] of layers) button.onclick=()=>{
    if(!inFull() || button.disabled || source.disabled || (source===analysis && correction.active())) return
    source.checked=!source.checked
    source.onchange()
  }
  fullToggle.onclick=()=>{
    fullReadings.hidden=!fullReadings.hidden
    fullToggle.setAttribute('aria-expanded',String(!fullReadings.hidden))
    text(fullToggle,fullReadings.hidden?'展开读数':'收起读数')
    syncFull()
  }
  fullSide.onchange=()=>{
    if(inFull() && !review && !fullSide.disabled && ['left','right'].includes(fullSide.value)) {
      side.value=fullSide.value
      side.onchange()
    } else syncFull()
  }
  fullRelease.onclick=()=>{
    if(!inFull() || fullRelease.disabled) return
    if(review) leaveReview(true)
    else release()
  }
  document.onfullscreenchange=()=>{
    fullBar.hidden=!inFull()
    if(!fullBar.hidden) {
      syncLayers()
      recheckStill()
      syncFull()
    }
  }
  function syncFull() {
    if(fullBar.hidden || !inFull()) return
    const ready=analysis.checked && media && !video.error && !video.seeking &&
      !steps.blocked() && video.readyState>=2 && el('empty').hidden
    const live=ready && !review && focus && !probe && !missing && people.includes(focus) &&
      measurement?.player===focus && measurement.side===side.value && measurement.epoch===epoch &&
      measurement.ms===poseTime && fresh(poseTime) && pose.width===video.videoWidth &&
      pose.height===video.videoHeight && Number.isSafeInteger(posePts)
    let metrics=null,label=analysis.checked?'点选球员':'分析已关'
    if(review) {
      label=review.mode==='slow'?'慢放回看':'回看'
      const sample=ready && review.media===media && review.row.current===review.event &&
        review.row.version===review.version && recordedSample()
      if(sample && sample.width===video.videoWidth && sample.height===video.videoHeight &&
          RallyCompare.time(sample)!==null && (review.mode==='still'?
            RallyCompare.matches(video,sample):Math.abs(video.currentTime*1000-sample.t)<=50))
        metrics=sample.metrics
    } else if(live) {
      // A paused image must match exactly, including local rechecks.
      // During playback retain the existing 220 ms maximum observation age.
      const still=video.paused && RallyCompare.still(video)
      const lag=video.currentTime*1000-posePts/1000
      const valid=video.paused?still?.pts===posePts:lag>=-50 && lag<=220
      const detail=reading?.replacement
      if(valid && (!detail || (currentStill(reading) && reading.pts===posePts))) {
        metrics=measurement.metrics
        label=detail?'局部复查':video.paused?'暂停':'实时'
      } else label='等候画面'
    } else if(analysis.checked) {
      if(!ready) label='等待画面'
      else if(probe) label='正在选人'
      else if(missing || focus) label='暂无读数'
    }
    text(fullSource,label)
    if(fullSource.dataset.review!==String(!!review)) fullSource.dataset.review=String(!!review)
    fullSide.disabled=!!review || !analysis.checked || !!correction?.active()
    const hand=review?review.event.side||'':side.value
    if(fullSide.value!==hand) fullSide.value=hand
    fullRelease.disabled=(!review && !focus && !probe && !missing) || !!correction?.active()
    text(fullRelease,review?'退出回看':'取消选择')
    fields.forEach((name,i)=>text(values[i],metricFor(metrics,name)?.value || '—'))
  }
  function metricFor(metrics,name) {
    return metrics?.find(m=>m.label.endsWith(name))
  }
  function showMetrics(metrics=[],reason='') {
    measurement=focus && !review?{metrics,player:focus,side:side.value,epoch,ms:poseTime}:null
    hint.textContent=reason
    hint.hidden=!video.paused || !focus || !reason
    el('metrics').replaceChildren(...fields.map(name=>{
      const m=metricFor(metrics,name)
      const div=document.createElement('div'), b=document.createElement('b')
      div.textContent=m?.label || name
      b.textContent=m?.value || '—'
      div.append(b)
      return div
    }))
  }
  function cancelSearch() {
    ++pose.revision
    clearLock('画面已变化，请重新点选。')
  }
  function clearLock(message='点球员胸腹位置，或暂停后拖框圈住全身。') {
    forgetDetail()
    lossHud.hidden=true
    if(crop) pose.last=-1
    pose.blockedByDetail=false
    selection=probe=focus=crop=lastEvent=missing=null
    others=[]
    overlay.removeAttribute('aria-busy')
    form.reset()
    correction?.selectionChanged()
    el('release').disabled=true
    el('lock').textContent=message
    showMetrics()
    el('phase').textContent='等待选择'
    el('note').textContent='选中后可看肘膝角度和双脚间距。建议用 0.5× 慢放观察快速动作。'
    syncFull()
  }
  // Only a confirmed tracking loss can interrupt playback. Manual release,
  // initial searches, review and ordinary player resets use clearLock alone.
  function loseFocus(message='已失去目标，请重新点选。',reason='未找到球员',current=true) {
    const stop=current && pauseOnLoss.checked && analysis.checked && (focus || missing) &&
      !probe && !review && !video.paused && !video.seeking && !video.ended && !video.error
    clearLock(message)
    if(!stop) return
    video.pause()
    lossHud.textContent=reason+'，已暂停。点选或拖框重选，也可直接播放。'
    lossHud.hidden=false
  }
  const rate=el('rate'), replayHud=el('replayHud'), compare=RallyCompare.create(el)
  const pair=RallyPair.create(el,()=>review,()=>media,painter)
  function setRate(value) {
    rate.value=String(value)
    video.playbackRate=Number(value)
  }
  function leaveReview(pause=false) {
    const r=review
    if(!r) return
    clearLanding(r)
    if(!liveAligned()) {
      ++pose.revision
      poseTime=pose.last=-1
      people=[]
    }
    review=null
    compare.hide()
    pair.hide()
    correction.show(null)
    if(pause) video.pause()
    if(r.previous) setRate(r.previous)
    r.row.removeAttribute('aria-current')
    replayHud.hidden=true
    el('sideLabel').textContent='持拍手'
    clearLock(poseState.dataset.state==='failed'?'模型不可用，无法分析动作。':undefined)
    draw()
  }
  function jump(t) {
    steps.cancel()
    correction.exit()
    if(!media || video.readyState<1) return
    leaveReview()
    video.pause()
    video.currentTime=Math.min(video.duration,Math.max(0,t))
    syncFull()
    watch()
  }
  function frozen() {
    return review?.mode==='locate' || review?.mode==='still'
  }
  function liveAligned() {
    return !frozen() || (review.confirmed && posePts!==null && posePts===review.observation.pts)
  }
  function clearLanding(r) {
    clearTimeout(r.retry)
    clearTimeout(r.deadline)
  }
  function seekReview(r,slow,point='end') {
    steps.cancel()
    clearLanding(r)
    pair.hide()
    r.mode=slow?'cue':'locate'
    r.point=point
    r.observation=point==='start'?r.event.samples[0]:r.event.samples.at(-1)
    r.confirmed=false
    r.attempts=0
    r.target=slow?Math.max(0,(r.event.from-350)/1000):Math.min(video.duration,RallyCompare.target(r.observation))
    video.pause()
    if(!slow && r.previous) {
      setRate(r.previous)
      r.previous=null
    }
    correction.show(null)
    if(r.event.manual) {
      compare.hide()
      r.deadline=setTimeout(()=>{
        if(review===r && r.mode==='locate') replayHud.textContent='无法核对手动定格，点时间重试。'
      },5000)
    } else if(slow) compare.hide()
    else {
      compare.show(r.event)
      compare.highlight('','正在定位'+(point==='start'?'起点':'提示时刻')+'…')
      r.deadline=setTimeout(()=>{
        if(review===r && r.mode==='locate') {
          clearLanding(r)
          compare.highlight('','仍在等画面，可重新点选时刻。')
        }
      },5000)
    }
    clearLock()
    resetFrames()
    replayHud.hidden=!r.event.manual
    if(r.event.manual) replayHud.textContent='正在定位手动定格…'
    video.currentTime=r.target
    watch()
  }
  function chooseEndpoint(point) {
    const r=review
    if(!r || r.event.manual || (r.mode!=='still' && r.mode!=='locate') || r.media!==media ||
        r.event!==r.row.current || !analysis.checked || !video.paused || video.error) return
    seekReview(r,false,point)
    el('deck').scrollIntoView?.({block:'nearest'})
  }
  el('compareStart').onclick=()=>chooseEndpoint('start')
  el('compareEnd').onclick=()=>chooseEndpoint('end')
  function startReview(event,row,slow) {
    correction.exit()
    if(!media || !analysis.checked || video.error || video.readyState<1) return
    leaveReview()
    review={event,row,version:row.version,media,previous:slow?rate.value:null,
      end:Math.min(video.duration,(event.t+450)/1000)}
    row.setAttribute('aria-current','true')
    seekReview(review,slow)
    el('deck').scrollIntoView?.({block:'nearest'})
  }
  function finishReview() {
    const r=review
    if(r?.mode==='slow' && !video.seeking && (video.ended || video.currentTime>=r.end)) {
      seekReview(r,false)
      return true
    }
    return false
  }
  function showReview(r) {
    correction.show(r)
    pair.offer()
    const {event}=r
    if(event.manual) {
      const hand=event.side==='left'?'左手':'右手'
      const label=event.side?hand:'仅画面'
      replayHud.textContent='手动定格 · '+(r.confirmed?label:'画面未核对，点时间重试')
      replayHud.hidden=false
      el('sideLabel').textContent='下次持拍手'
      el('lock').textContent=event.side?'定格记录 · '+hand+'。点球员可重新分析。':'此定格只保留画面位置。'
      el('phase').textContent='手动定格'
      el('note').textContent=r.confirmed?'单帧只供观察。点选球员可重新查看读数。':'没有核对到原画面，请点时间重试。'
      return
    }
    const slow=r.mode==='slow'
    const title=(slow?'慢放':'回看')+' · '+event.title
    replayHud.textContent=title+' · '+event.summary+' · '+(event.t-event.from)+' 毫秒'
    if(!slow) replayHud.textContent+=' · '+(!r.confirmed?'画面未核对':r.point==='start'?'起点':'提示时刻')
    replayHud.hidden=false
    el('sideLabel').textContent='下次持拍手'
    el('lock').textContent='原动作记录 · '+(event.side==='left'?'左':'右')+'手。点球员可重新分析。'
    el('phase').textContent=title
    el('note').textContent=event.note
  }
  function markEndpoint(r) {
    if(r.event.manual) return
    compare.highlight(r.confirmed?r.point:'',r.confirmed?'':'无法核对画面。仅显示原记录，点时刻可重试。')
  }
  function recheckStill() {
    const r=review
    if(r?.mode!=='still' || video.seeking) return
    if(!video.paused || video.error || Math.abs(video.currentTime-r.target)>.002) return leaveReview()
    const confirmed=RallyCompare.matches(video,r.observation)
    if(r.confirmed===confirmed) return
    // Two images can arrive at the same player time. Keep the recorded
    // columns but only paint a skeleton on the matching source image.
    r.confirmed=confirmed
    markEndpoint(r)
    showReview(r)
    draw()
  }
  function reviewReady() {
    const r=review
    if(!r || r.media!==media || (r.mode!=='cue' && r.mode!=='locate')) return
    const slow=r.mode==='cue'
    if(Math.abs(video.currentTime-r.target)>(slow ? .05 : .002)) return leaveReview()
    if(!slow) {
      if(video.seeking) return
      if(!video.paused || video.error || !analysis.checked || r.row.current!==r.event) return leaveReview()
      // seeked can be ahead of the decoder. Do not use the last live pose
      // or highlight a time until the decoded timestamp matches this sample.
      clearTimeout(r.retry)
      r.confirmed=RallyCompare.matches(video,r.observation)
      if(!r.confirmed && r.attempts++<5) {
        r.retry=setTimeout(()=>{
          if(review===r && r.mode==='locate') reviewReady()
        },24)
        return
      }
      clearLanding(r)
      markEndpoint(r)
    }
    r.mode=slow?'slow':'still'
    showReview(r)
    if(!slow) draw()
    if(slow) {
      setRate(.5)
      const fail=()=>{
        if(review!==r || r.mode!=='slow') return
        leaveReview(true)
        el('lock').textContent='慢放未能开始，请重新点选动作。'
      }
      try { video.play().catch(fail) } catch { fail() }
    }
  }
  function recordedSample() {
    if(!review || !analysis.checked || video.seeking) return null
    const {event,mode}=review
    if(mode==='still') return review.confirmed && video.paused &&
      Math.abs(video.currentTime-review.target)<=.002 ? review.observation : null
    if(mode!=='slow' || frameTime<event.from || frameTime>event.t) return null
    // Hold a real observation for at most 40 ms, never bridge a long gap.
    const sample=event.samples.findLast(s=>s.t<=frameTime)
    return sample && frameTime-sample.t<=40 ? sample : null
  }
  function bookmark(event) {
    const list=el('events'), source=media
    const row=document.createElement('div'), time=document.createElement('button')
    const play=document.createElement('button'), hint=document.createElement('b')
    time.title='定位到动作提示时刻'
    hint.textContent='▶ 0.5×'
    row.history=[]
    row.version=0
    row.update=current=>{
      ++row.version
      row.current=current
      const label=current.title+' · '+(current.side==='left'?'左':'右')+'手'
      time.textContent=stamp(current.t/1000)
      time.setAttribute('aria-label','定位 '+time.textContent+' '+label)
      play.replaceChildren(label,hint)
      play.setAttribute('aria-label','慢放 '+time.textContent+' '+label)
      play.title='半速回看 · '+current.summary
    }
    time.onclick=()=>{if(source===media) startReview(row.current,row,false)}
    play.onclick=()=>{if(source===media) startReview(row.current,row,true)}
    row.update(event)
    row.append(time,play)
    list.prepend(row)
    const automatic=Array.from(list.children).filter(item=>!item.current.manual)
    if(automatic.length>12) automatic.at(-1).remove()
  }
  const marks=()=>Array.from(el('events').children).filter(row=>row.current.manual)
  function canMark() {
    return media && !steps.blocked() && analysis.checked && !review && !correction?.active() && !gesture &&
      !video.error && !video.seeking && video.paused && video.readyState>=2 &&
      el('empty').hidden
  }
  function updateMark() {
    const button=el('markFrame')
    button.disabled=!canMark()
    const status=el('markStatus')
    if(video.error && marks().length) status.textContent='视频中断，已保留手动定格时刻，暂时无法回看。'
    else if(steps.blocked()) status.textContent='请先核对目标帧。'
    else if(button.disabled) status.textContent=review?'退出回看后可标记画面。':
      correction?.active()?'请先结束改选。':'暂停后可以手动标记画面。'
    else if(!status.available) status.textContent='可先点选球员，再标记这一帧。手动定格仅保留在本次视频中。'
    status.available=!button.disabled
  }
  function markFrame() {
    if(!canMark() || !steps.confirmed()) return
    const status=el('markStatus'),source=media
    const image=RallyCompare.still(video)
    if(image && !steps.confirmed(image)) return
    if(!image) {
      status.textContent='无法核对画面时间，请稍后再试。'
      return
    }
    // Accept a still-only refinement only for the exact original image.
    // A new form keeps the tracking history and event cooldown untouched.
    const {pts,t,width,height}=image
    let sample=image
    if(focus && !focus.duplicate && !focus.conflict && !probe && poseTime>=0 &&
        posePts===pts && pose.width===width && pose.height===height) {
      const detail=reading?.replacement && reading.pts===pts && currentStill(reading)
      const player=detail?reading.replacement:focus
      sample=RallyForm.create().push(player.pose,t,width,height,side.value,pts).record||image
    }
    const hand=sample.pose?side.value:null
    const existing=marks().find(({current:e})=>{
      const saved=e.samples[0]
      return saved.pts===pts && e.side===hand && JSON.stringify(saved.pose)===JSON.stringify(sample.pose)
    })
    if(existing) {
      status.textContent='这一帧已标记。可以选择另一名球员或换个时刻。'
      return
    }
    const label=hand?(hand==='left'?'左手':'右手'):'仅画面'
    const event={manual:true,title:'手动定格',t,side:hand,samples:[sample]}
    const list=el('events'),row=document.createElement('div')
    const time=document.createElement('button'),remove=document.createElement('button')
    const at=stamp(t/1000).split('.')[0]+'.'+String(t%1000).padStart(3,'0')
    row.setAttribute('data-manual','')
    row.current=event
    row.version=0
    time.textContent=at+' · 定格 · '+label
    time.setAttribute('aria-label','查看手动定格 '+at+' '+label)
    remove.textContent='移除'
    remove.setAttribute('aria-label','移除手动定格 '+at+' '+label)
    const attached=()=>source===media && Array.from(list.children).includes(row)
    time.onclick=()=>{if(attached()) startReview(event,row,false)}
    remove.onclick=()=>{
      if(!attached()) return
      pair.hide()
      if(review?.row===row) leaveReview()
      row.remove()
      pair.offer()
      status.textContent='已移除 '+at+' 的定格。原笔记保留。'
    }
    row.append(time,remove)
    list.prepend(row)
    status.textContent='已标记 '+at+(hand?'，已保留选中球员的骨架和读数。':'，未核对到同帧球员读数，仅保留画面位置。')
  }
  el('markFrame').onclick=markFrame
  // Keep this still-only view out of the tracker, live action history,
  // shuttle mask and recorded moments. A new observation replaces the ticket.
  function currentStill(r) {
    return r===reading && r.person===focus && r.side===side.value && r.epoch===epoch &&
      !review && analysis.checked && video.paused && !video.seeking && !video.error &&
      pose.width===video.videoWidth && pose.height===video.videoHeight &&
      (r.frameWidth===undefined || (r.frameWidth===pose.width && r.frameHeight===pose.height)) &&
      r.ms===frameTime && r.ms===poseTime && r.time===video.currentTime &&
      poseClock===r.time && Math.abs(poseClock*1000-r.ms)<=50
  }
  function forgetDetail() {
    if(reading?.replacement) {
      showMetrics()
      el('phase').textContent=reading.base.phase
      el('note').textContent=reading.base.note
    }
    reading=null
    el('metrics').removeAttribute('aria-busy')
  }
  function checkStill() {
    const r=reading
    if(!r || r.started || !video.paused) return
    r.time=video.currentTime
    if(!currentStill(r)) return
    r.started=true
    el('metrics').setAttribute('aria-busy','true')
    requestAnimationFrame(()=>{
      if(!currentStill(r)) return finishDetail(r)
      r.queued=true
      send(pose)
    })
  }
  function finishDetail(r,d) {
    if(r!==reading) return
    el('metrics').removeAttribute('aria-busy')
    if(!d || d.failed || d.cut || d.ms!==r.ms || d.epoch!==r.epoch ||
        !currentStill(r) || r.pts!==posePts || !Array.isArray(d.zoom)) return
    const players=RallyFocus.describe(d.zoom,aspect())
    const best=RallyFocus.refinement(people,focus,players,aspect(),r.request)
    if(!best) return
    const a=RallyForm.create().push(best.pose,r.ms,video.videoWidth,video.videoHeight,r.side)
    if(!a.metrics.length) return
    r.replacement=best
    showMetrics(a.metrics,a.hint)
    el('phase').textContent='局部复查 · '+a.phase
    el('note').textContent=a.note
    draw()
  }
  function inspect(ms,request) {
    forgetDetail()
    if(!focus || !analysis.checked) return
    selection=request
    others=people.filter(p=>p!==focus).map(({x,y,size})=>({x,y,size}))
    el('lock').textContent='已选中球员，点击其他球员可切换。'
    el('release').disabled=false
    const observed=posePts!==null?Math.round(posePts/1000):ms
    const a=form.push(focus.pose,observed,video.videoWidth,video.videoHeight,side.value,posePts)
    showMetrics(a.metrics,a.hint)
    correction.selectionChanged()
    if(a.event && !correction.active()) {
      lastEvent=a.event
      bookmark(a.event)
    }
    const latest=a.metrics.length && lastEvent && ms-lastEvent.t<1300
    el('phase').textContent=latest?lastEvent.title:a.phase
    el('note').textContent=latest?lastEvent.note:a.note
    if(!a.metrics.length) {
      reading={person:focus,ms,request,base:a,side:side.value,epoch}
      checkStill()
    }
  }
  function around({x,y,size}) {
    const h=size?Math.max(.32,Math.min(1,5.5*size)):Math.min(.66,aspect())
    const w=Math.min(1,h/aspect())
    return {x:Math.max(0,Math.min(1-w,x-w/2)),y:Math.max(0,Math.min(1-h,y-h/2)),w,h}
  }
  function suspend(ms) {
    forgetDetail()
    selection=null
    missing={player:focus,ms}
    crop=around(focus)
    focus=lastEvent=null
    form.reset()
    showMetrics()
    el('lock').textContent='暂时看不清，已暂停分析。'
    el('phase').textContent='等待清晰画面'
    el('note').textContent='遮挡期间不计算动作。'
  }
  function accept(d) {
    if(!d.cut && Boolean(d.local)!==Boolean(crop)) return
    if(probe?.paused && (!video.paused || probe.ms!==d.ms || probe.ms!==frameTime)) return cancelSearch()
    if(RallyFocus.expired(probe,d.ms)) return clearLock('画面已变化，请暂停后重新点选。')
    const last=poseTime
    pose.blockedByDetail=false
    poseClock=pose.captured
    posePts=pose.pts
    pose.width=pose.frameWidth
    pose.height=pose.frameHeight
    poseTime=d.ms
    const wide=RallyFocus.describe(d.poses,aspect())
    const zoom=RallyFocus.describe(d.zoom||[],aspect())
    for(const p of zoom) p.local=true
    people=RallyFocus.merge(wide,zoom,aspect())
    if(!analysis.checked || (!focus && !probe && !missing)) return
    const close=probe ? [] : RallyFocus.nearby(people,focus||missing.player,aspect())
    if(focus && close.length>1)
      return loseFocus('球员靠得太近，请分开后重新点选。','球员靠得太近')
    const manual=probe && RallyFocus.pick(people,probe,aspect())
    if(manual?.ambiguous) return clearLock('球员重叠，请等分开后重新选择。')
    const next=probe ? manual.player : missing ? RallyFocus.recover(people,missing.player,aspect(),d.ms-missing.ms)
      : RallyFocus.match(people,focus,aspect())
    if(!probe && (close.some(o=>o.player.conflict) || (next && RallyFocus.contested(next,others,aspect(),focus,people))))
      return loseFocus('球员可能交叉，已停止分析。请分开后重新点选。','球员可能交叉')
    if(!next && !probe && !close.length && d.ms-(missing?.ms??last)<=220) {
      if(!missing) suspend(last)
      // Neighbours can enter during the same 220 ms recovery window.
      for(const {x,y,size} of people) others.push({x,y,size})
      return
    }
    if(!next && probe) {
      // The worker skips all crops on a cut. One more pass on this same
      // paused image can now use the user's region without crossing shots.
      if(d.cut && probe.paused && !probe.retriedCut) {
        probe.retriedCut=true
        pose.last=-1
        return
      }
      return clearLock('没有找到清晰的球员，请暂停后只框一人的全身。')
    }
    if(!next) return loseFocus()
    const request=probe
    probe=missing=null
    overlay.removeAttribute('aria-busy')
    focus=next
    if(crop) crop=around(next)
    inspect(d.ms,request)
  }
  function choose(point) {
    leaveReview()
    ++pose.revision
    clearLock()
    const current=video.paused ? poseTime===frameTime : fresh(poseTime)
    const decision=current && RallyFocus.pick(people,point,aspect())
    if(decision.player) {
      focus=decision.player
      crop=around(focus)
      inspect(poseTime,point)
    } else if(decision.ambiguous) {
      clearLock('球员重叠，请等分开后重新选择。')
    } else if(pose.ready) {
      probe={...point,ms:frameTime,paused:video.paused}
      crop=probe.paused ? RallyFocus.regions(probe,aspect())[0] : around(probe)
      overlay.setAttribute('aria-busy','true')
      el('lock').textContent='正在检查选中区域…'
      pose.last=-1
      send(pose)
    } else {
      el('lock').textContent='姿态模型尚未就绪。'
    }
    draw()
  }
  const canPick=()=>media && frameTime>=0 && !steps.blocked() && correction.canPick() && analysis.checked && !video.seeking && video.readyState>=2
  function videoPoint(e,clamp=false) {
    const box=bounds()
    if(!box.w || !box.h || !overlay.clientWidth || !overlay.clientHeight) return null
    const x=(e.offsetX*overlay.width/overlay.clientWidth-box.x)/box.w
    const y=(e.offsetY*overlay.height/overlay.clientHeight-box.y)/box.h
    if(clamp) return {x:Math.max(0,Math.min(1,x)),y:Math.max(0,Math.min(1,y))}
    return x>=0 && x<=1 && y>=0 && y<=1 ? {x,y} : null
  }
  function cancelDrag() {
    if(!gesture) return
    const id=gesture.id
    gesture=null
    ignoreClick=true
    selectionBox.hidden=true
    if(overlay.hasPointerCapture(id)) overlay.releasePointerCapture(id)
  }
  function dragBox(e) {
    const end=videoPoint(e,true)
    if(!end) return null
    const {x,y}=gesture.start
    return {x:Math.min(x,end.x),y:Math.min(y,end.y),w:Math.abs(end.x-x),h:Math.abs(end.y-y)}
  }
  overlay.onpointerdown=e=>{
    if(gesture) { cancelDrag(); return }
    ignoreClick=false
    if(!canPick() || !video.paused || e.button!==0 || !e.isPrimary) return
    const start=videoPoint(e)
    if(!start) { ignoreClick=true;return }
    gesture={id:e.pointerId,start,x:e.offsetX,y:e.offsetY,ms:frameTime,dragging:false}
    // Synthetic events have no capture. Native capture keeps the release
    // paired with this video even when the pointer leaves its display area.
    try { overlay.setPointerCapture(e.pointerId) } catch {}
  }
  overlay.onpointermove=e=>{
    if(!gesture || e.pointerId!==gesture.id) return
    if(!canPick() || !video.paused) return cancelDrag()
    if(!gesture.dragging && Math.hypot(e.offsetX-gesture.x,e.offsetY-gesture.y)<6) return
    const box=dragBox(e)
    if(!box) return cancelDrag()
    gesture.dragging=true
    const frame=bounds()
    Object.assign(selectionBox.style,{
      left:100*(frame.x+box.x*frame.w)/overlay.width+'%',
      top:100*(frame.y+box.y*frame.h)/overlay.height+'%',
      width:100*box.w*frame.w/overlay.width+'%',
      height:100*box.h*frame.h/overlay.height+'%'
    })
    selectionBox.hidden=false
  }
  overlay.onpointerup=e=>{
    if(!gesture || e.pointerId!==gesture.id) return
    overlay.onpointermove(e)
    if(!gesture) return
    const dragging=gesture.dragging,box=dragBox(e)
    cancelDrag()
    if(!dragging) {ignoreClick=false;return}
    if(!box || box.h*video.videoHeight<24 || box.w*video.videoWidth<10) {
      ++pose.revision
      leaveReview()
      clearLock('选框太小，请拖框圈住一人的全身。')
      draw()
      return
    }
    choose({x:box.x+box.w/2,y:box.y+box.h*.39,box})
  }
  overlay.onlostpointercapture=overlay.onpointercancel=e=>{
    if(gesture?.id===e.pointerId) cancelDrag()
  }
  window.onblur=cancelDrag
  overlay.onclick=e=>{
    if(ignoreClick) {ignoreClick=false;return}
    const point=canPick() && videoPoint(e)
    if(point) choose(point)
  }
  function release() {
    cancelDrag()
    leaveReview()
    const local=crop
    clearLock()
    if(local) {
      ++pose.revision
      send(pose)
    }
    draw()
  }
  el('release').onclick=release
  pauseOnLoss.onchange=()=>{
    if(!pauseOnLoss.checked) lossHud.hidden=true
  }
  side.onchange=()=>{
    leaveReview()
    form.reset()
    lastEvent=null
    inspect(poseTime,selection)
    draw()
  }
  analysis.onchange=()=>{
    syncLayers()
    correction.exit()
    el('detail').hidden=!analysis.checked
    document.querySelector('.moments').hidden=!analysis.checked
    release()
    if(!active()) { ++pose.revision; people=[];pose.last=poseTime=-1 }
    send(pose)
    draw()
  }
  bones.onchange=()=>{
    syncLayers()
    if(!active()) { ++pose.revision; people=[];pose.last=poseTime=-1 }
    send(pose)
    draw()
  }
  speed.onchange=trail.onchange=()=>{
    syncLayers()
    if(!enabled(shuttle)) {
      ++shuttle.revision
      ball=null
      shuttle.last=ballTime=-1
      shuttle.worker?.postMessage({reset:true})
    }
    send(shuttle)
    draw()
  }
  function updateClock() {
    el('now').textContent=stamp(video.currentTime)
    el('seek').value=video.currentTime
  }
  function allow(yes) {
    for(const id of ['seek','back','forward','play']) el(id).disabled=!yes
  }
  correction=RallyCorrect.controls(el,{
    source:()=>media,cue:()=>review,
    clear:()=>{
      syncLayers()
      cancelDrag()
      ++pose.revision
      clearLock()
      draw()
    },
    scan:options=>RallyCorrect.analyse({...options,createWorker:()=>new Worker(urls.pose),bytes,around,
      device:poseState.textContent.startsWith('GPU')?'GPU':'CPU'}),
    locate:ms=>{
      syncLayers()
      steps.cancel()
      leaveReview()
      clearLock()
      cancelDrag()
      video.currentTime=ms/1000
      watch()
    },
    replay:r=>startReview(r.row.current,r.row,false),
    selected:()=>focus && selection && poseTime===frameTime && poseClock===video.currentTime &&
      !probe && !video.seeking && video.paused ? {focus,selection,original:people} : null
  })
  const notes=RallyNotes.create(el,()=>bytes('digest'),()=>{
    if(review) {
      const {event,row}=review
      if(event.manual) {
        recheckStill()
        return review?.mode==='still' && review.confirmed?event:false
      }
      if(review.mode!=='still') startReview(event,row,false)
      return event
    }
    const paused=video.paused
    video.pause()
    return paused?steps.note():null
  },t=>{
    jump(steps.noteTarget(t))
    el('deck').scrollIntoView?.({block:'nearest'})
  },()=>marks().length>0)
  function openFile(file) {
    if(!file || !notes.replace(file)) return
    correction.exit()
    leaveReview()
    video.pause()
    if(media) URL.revokeObjectURL(media)
    media=URL.createObjectURL(file)
    pose.useBitmap=shuttle.useBitmap=false
    frameTime=poseFrames=ballFrames=0
    overlay.dataset.poseFrames=overlay.dataset.ballFrames='0'
    clearLock()
    resetFrames()
    allow(false)
    el('events').replaceChildren()
    el('empty').hidden=false
    updateMark()
    el('welcome').textContent='读取视频中…'
    el('hint').textContent='视频仅在本机打开'
    el('name').textContent=file.name
    el('format').textContent=el('fps').textContent=''
    el('now').textContent='00:00.0'
    el('total').textContent='/ 00:00.0'
    el('seek').value=0
    steps.open(file)
    video.src=media
    video.load()
    watch()
  }
  el('choose').onclick=el('open').onclick=()=>el('file').click()
  el('file').onchange=e=>{
    openFile(e.target.files[0])
    e.target.value=''
  }
  window.ondragover=e=>e.preventDefault()
  window.ondrop=e=>{e.preventDefault();openFile(e.dataTransfer.files[0])}
  video.onerror=()=>{
    steps.reset()
    correction.exit()
    notes.fail()
    leaveReview()
    for(const row of Array.from(el('events').children)) {
      if(row.current.manual) row.children[0].disabled=true
      else row.remove()
    }
    allow(false)
    clearLock()
    resetFrames()
    el('empty').hidden=false
    el('welcome').textContent='无法播放这段视频'
    el('hint').textContent='请改选本机 Edge 支持的视频，如 H.264 编码的 MP4'
  }
  video.onloadeddata=()=>{
    if(!video.videoWidth || !Number.isFinite(video.duration)) return video.onerror()
    notes.ready(video.duration)
    el('format').textContent=video.videoWidth+' × '+video.videoHeight
    el('empty').hidden=true
    el('seek').max=video.duration
    el('total').textContent='/ '+stamp(video.duration)
    allow(true)
    video.playbackRate=Number(el('rate').value)
    showFrame(Math.round(video.currentTime*1000))
  }
  video.onseeking=()=>{
    if(!video.seeking && (steps.locked() || steps.blocked())) return
    steps.seeking()
    correction.seeking()
    // A queued notification can arrive after a newer seek has settled.
    // Ordinary seeks must still invalidate previously tracked players.
    if(!video.seeking && (review?.mode==='slow' || review?.mode==='still')) return
    if(review && (review.mode==='slow' || review.mode==='still' ||
        Math.abs(video.currentTime-review.target)>.05)) leaveReview()
    clearLock('跳转后请重新点选球员。')
    resetFrames()
  }
  video.onseeked=()=>{
    if(video.seeking || !media || video.error) return
    watch()
    if((review?.mode==='still' && Math.abs(video.currentTime-review.target)>.002) ||
        (review?.mode==='slow' && (video.currentTime<review.target-.002 || video.currentTime>review.end))) {
      leaveReview()
      resetFrames()
    }
    if(steps.arrived()) return
    updateClock()
    recheckStill()
    reviewReady()
    correction.positioned()
    const ms=Math.round(video.currentTime*1000)
    pose.landing=video.paused && !review && !correction.active()?ms:null
    showFrame(ms)
  }
  // The media clock can advance before a queued video frame callback.
  // Never attach the previous pose to a newly paused image. Without
  // VideoFrame support only a new presentation callback can restart playback.
  function reconcileImage(received=false) {
    if(!media || video.error || video.seeking || video.readyState<2 || review ||
        correction.active() || steps.blocked() || steps.locked() || !el('empty').hidden) return
    const gap=video.currentTime*1000-frameTime
    const stalled=frameTime<0 || gap>220 || gap < -50
    if(!received && !stalled && (!video.paused || posePts===null || !people.length)) return
    if(!received && !stalled && !focus && pose.busy && pose.requested===frameTime) return
    const reviewingDetail=!!reading
    const image=RallyCompare.still(video)
    if(!stalled && image && image.pts===(received?pose.pts:posePts) &&
        image.width===(received?pose.frameWidth:pose.width) &&
        image.height===(received?pose.frameHeight:pose.height)) return
    if(!stalled && !image && typeof VideoFrame==='undefined') return
    if(!reviewingDetail && !stalled && image && focus && image.t>=poseTime && image.t-poseTime<=220)
      suspend(poseTime)
    else clearLock('画面已变化，请重新点选。')
    posePts=null
    if(!image && frameTime>=0) watch() // retire already queued notifications
    resetFrames()
    if(image && !reviewingDetail) showFrame(image.t)
    else frameTime=image?image.t:-1
    return received || reviewingDetail
  }
  video.ontimeupdate=video.onended=()=>{
    reconcileImage()
    if(people.length && expiredPose(poseTime,posePts)) draw()
    if(video.paused) steps.update()
    recheckStill()
    syncFull()
    finishReview()
  }
  video.onplay=()=>{
    if(video.paused) return
    steps.cancel()
    pose.landing=null
    correction.exit()
    if(reading) { forgetDetail();draw() }
    hint.hidden=true
    lossHud.hidden=true
    if(review && review.mode!=='slow') leaveReview()
    cancelDrag()
    overlay.dataset.drag='off'
    if(probe?.paused) cancelSearch()
    steps.update()
    updateMark()
    syncFull()
    el('play').textContent='Ⅱ'
    el('play').ariaLabel='暂停'
    frames=0
    started=performance.now()
  }
  video.onpause=()=>{
    if(!video.paused) return
    if(review?.mode==='slow' && !finishReview()) leaveReview()
    const expiredDetail=reconcileImage()
    overlay.dataset.drag=analysis.checked?'on':'off'
    hint.hidden=!focus || !hint.textContent
    el('play').textContent='▶'
    el('play').ariaLabel='播放'
    steps.update()
    updateMark()
    syncFull()
    el('fps').textContent='已暂停'
    updateClock()
    checkStill()
    if(!expiredDetail) send(pose)
  }
  el('play').onclick=()=>{
    correction.exit()
    if(review && review.mode!=='still') return leaveReview(true)
    leaveReview()
    if(video.paused) {
      // The play event is queued after the element leaves its paused state.
      lossHud.hidden=true
      if(reading) { forgetDetail();draw() }
      video.play().catch(()=>{if(video.error)video.onerror()})
    } else video.pause()
  }
  el('rate').onchange=e=>{
    const requested=e.target.value
    leaveReview()
    setRate(requested)
  }
  el('back').onclick=()=>jump(video.currentTime-.1)
  el('forward').onclick=()=>jump(video.currentTime+.1)
  el('seek').oninput=e=>jump(Number(e.target.value))
  el('full').onclick=()=>document.fullscreenElement?document.exitFullscreen():el('deck').requestFullscreen()
  window.onkeydown=e=>{
    if(el('pair').open) return
    if(e.target===el('noteText') || e.isComposing) return
    if(e.key==='Escape' && !lossHud.hidden) lossHud.hidden=true
    if(e.key==='Escape' && correction.active() && !gesture) return correction.cancel()
    if(e.key==='Escape' && reading && !gesture) { forgetDetail();draw();return }
    if(e.key==='Escape' && review && !gesture) {
      leaveReview(true)
      return
    }
    if(e.key==='Escape' && (gesture || probe)) {
      if(gesture) cancelDrag()
      else {cancelSearch();draw()}
      return
    }
    if(e.code==='Space' && !e.repeat && !e.target.matches('input,select,button')) {
      e.preventDefault()
      el('play').click()
    }
  }
  clearLock()
  init(shuttle)
  init(pose,hardware())
})()
