// The two worker lanes each hold at most one frame. An old response cannot
// overwrite the current playback after a seek, selection change or replacement.
;(() => {
  const el=id=>document.getElementById(id)
  const video=el('video'), overlay=el('overlay'), ctx=overlay.getContext('2d')
  const bones=el('bones'), speed=el('speed'), trail=el('trail'), analysis=el('analysis')
  const poseState=el('poseState'), side=el('side'), form=RallyForm.create()
  const selectionBox=el('selectionBox')
  let gesture=null,ignoreClick=false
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
  let media='',epoch=0,seq=0,frameTime=0,poseTime=-1,ballTime=-1,ball=null
  let people=[],focus=null,probe=null,crop=null,lastEvent=null,frameRequest=null
  let missing=null,review=null,others=[]
  let started=0,frames=0,ballFrames=0,poseFrames=0
  const pose={kind:'pose',revision:0}, shuttle={kind:'shuttle',revision:0}
  const enabled=lane=>lane===pose ? active() : trail.checked||speed.checked
  const fresh=t=>t>=0 && frameTime-t>=-2 && frameTime-t<=220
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
    lane.last=-1
    const worker=lane.worker=new Worker(urls[lane.kind])
    function failed(reason) {
      if(lane.worker!==worker) return
      worker.terminate()
      lane.ready=false
      lane.worker=null
      console.warn(lane.kind,String(reason).slice(0,180))
      if(lane===pose && device==='GPU') return init(lane,'CPU')
      if(lane===pose) {
        poseState.dataset.state='failed'
        poseState.textContent='姿态不可用，请用新版 Edge 打开并启用图形加速'
        people=[]
        clearLock('模型不可用，无法分析动作。')
      } else {
        el('ballState').textContent='球迹分析不可用，请用新版 Edge 重新打开。'
        ball=null
      }
      draw()
    }
    worker.onerror=e=>failed(e.message || 'worker failed')
    worker.onmessage=({data:d})=>{
      if(lane.worker!==worker) return
      lane.busy=false
      // A change of selection invalidates the local observation, not the cut
      // that separates the old frame from the next one in this same video.
      if(lane===pose && d.cut && d.epoch===epoch && !video.seeking) {
        cancelDrag()
        people=[]
        poseTime=-1
        if(probe || focus || missing) clearLock('镜头已变化，请重新点选球员。')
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
          overlay.dataset.poseFrames=String(++poseFrames)
          overlay.dataset.poseMs=d.ms
          overlay.dataset.lag=frameTime-d.ms
          if(fresh(d.ms)) accept(d)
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
    if(!media || !lane.ready || lane.busy || !enabled(lane) || video.readyState<2 ||
        video.seeking || frameTime===lane.last) return
    lane.busy=true
    const ms=frameTime, gen=epoch,revision=lane.revision
    lane.requested=ms
    lane.requestRevision=revision
    lane.requestEpoch=gen
    lane.last=ms
    const poses=lane===shuttle && fresh(poseTime) ? people.map(p=>p.pose) : []
    try {
      const frame=await createImageBitmap(video)
      if(gen!==epoch || revision!==lane.revision || video.seeking || !enabled(lane)) {
        frame.close()
        lane.busy=false
        send(lane)
        return
      }
      lane.sent=revision
      const anchor=lane===pose && (focus||missing?.player)
      const target=anchor?{x:anchor.x,y:anchor.y,size:anchor.size}:null
      const search=lane===pose && probe?.paused ? probe : null
      lane.worker.postMessage({frame,ms,epoch:gen,seq:++seq,poses,crop:lane===pose?crop:null,target,search},[frame])
    } catch {
      lane.busy=false
      if(gen!==epoch || revision!==lane.revision) send(lane)
      else if(lane===pose && probe) clearLock('无法读取画面，请重新点选。')
    }
  }
  function resetFrames() {
    cancelDrag()
    ++epoch
    pose.last=shuttle.last=poseTime=ballTime=-1
    ball=null
    people=[]
    form.reset()
    draw()
  }
  function showFrame(ms) {
    if(video.seeking || !media || video.readyState<2) return
    frameTime=ms
    if(gesture && gesture.ms!==ms) cancelDrag()
    if(probe?.paused && (!video.paused || probe.ms!==ms)) cancelSearch()
    if(RallyFocus.expired(probe,ms)) clearLock('画面已变化，请暂停后重新点选。')
    const anchor=missing?.ms??poseTime
    if((focus || missing) && ms-anchor>220) {
      // The newest image may still be running. Blank the readings now but
      // let a timely, unambiguous reply bridge the gap by source timestamp.
      if(pose.busy && pose.requestEpoch===epoch && pose.requestRevision===pose.revision &&
          pose.requested>anchor && pose.requested-anchor<=220 && fresh(pose.requested)) {
        if(focus) suspend(anchor)
      } else clearLock('已失去目标，请重新点选。')
    }
    send(shuttle)
    send(pose)
    draw()
  }
  function watch() {
    frameRequest=video.requestVideoFrameCallback((_,meta)=>{
      watch()
      if(video.seeking || Math.abs(meta.mediaTime-video.currentTime)>.25) return
      showFrame(Math.round(meta.mediaTime*1000))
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
  function draw() {
    overlay.dataset.drag=video.paused && analysis.checked?'on':'off'
    const {x,y,w,h}=bounds()
    const X=p=>x+w*p.x, Y=p=>y+h*p.y
    const unit=Math.max(1,devicePixelRatio*.85,w/1250)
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
    ctx.clearRect(0,0,overlay.width,overlay.height)
    ctx.lineCap='round'
    ctx.save()
    ctx.beginPath()
    ctx.rect(x,y,w,h)
    ctx.clip()
    const shown=active() && fresh(poseTime) ? people : []
    el('playerCount').textContent=shown.length
    el('badge').hidden=!focus || !analysis.checked || !shown.includes(focus)
    overlay.dataset.selectedView=el('badge').hidden?'':focus.local?'zoom':'wide'
    if(!el('badge').hidden) el('badge').textContent='已选球员 · '+(side.value==='left'?'左手':'右手')
    if(bones.checked) for(const p of shown) {
      const color=p===focus?'#ffe17c':'#41ffd9'
      const joints=p.pose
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
  function showMetrics(metrics=[]) {
    el('metrics').replaceChildren(...['肘投影角','膝投影角','双踝横距'].map(name=>{
      const m=metrics.find(m=>m.label.endsWith(name))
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
    if(crop) pose.last=-1
    probe=focus=crop=lastEvent=missing=null
    others=[]
    overlay.removeAttribute('aria-busy')
    form.reset()
    el('release').disabled=true
    el('lock').textContent=message
    showMetrics()
    el('phase').textContent='等待选择'
    el('note').textContent='选中后可看肘膝角度和双脚间距。建议用 0.5× 慢放观察快速动作。'
  }
  function jump(t,event=null) {
    if(!media || video.readyState<1) return
    review=event
    video.pause()
    video.currentTime=Math.min(video.duration,Math.max(0,t))
  }
  function bookmark(event) {
    const list=el('events')
    const button=document.createElement('button')
    const time=document.createElement('b')
    time.textContent=stamp(event.t/1000)
    button.append(time,event.title+' · '+(side.value==='left'?'左':'右')+'手')
    button.title=event.note
    button.onclick=()=>{
      jump(event.t/1000,event)
    }
    list.prepend(button)
    while(list.childElementCount>12) list.lastChild.remove()
  }
  function inspect(ms) {
    if(!focus || !analysis.checked) return
    others=people.filter(p=>p!==focus).map(({x,y,size})=>({x,y,size}))
    el('lock').textContent='已选中球员，点击其他球员可切换。'
    el('release').disabled=false
    const a=form.push(focus.pose,ms,video.videoWidth,video.videoHeight,side.value)
    showMetrics(a.metrics)
    if(a.event) {
      lastEvent=a.event
      bookmark(a.event)
    }
    const latest=a.metrics.length && lastEvent && ms-lastEvent.t<1300
    el('phase').textContent=latest?lastEvent.title:a.phase
    el('note').textContent=latest?lastEvent.note:a.note
  }
  function around({x,y,size}) {
    const h=size?Math.max(.32,Math.min(1,5.5*size)):Math.min(.66,aspect())
    const w=Math.min(1,h/aspect())
    return {x:Math.max(0,Math.min(1-w,x-w/2)),y:Math.max(0,Math.min(1-h,y-h/2)),w,h}
  }
  function suspend(ms) {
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
    poseTime=d.ms
    const wide=RallyFocus.describe(d.poses,aspect())
    const zoom=RallyFocus.describe(d.zoom||[],aspect())
    for(const p of zoom) p.local=true
    people=RallyFocus.merge(wide,zoom,aspect())
    if(!analysis.checked || (!focus && !probe && !missing)) return
    const close=probe ? [] : RallyFocus.nearby(people,focus||missing.player,aspect())
    if(focus && close.length>1)
      return clearLock('球员靠得太近，请分开后重新点选。')
    const manual=probe && RallyFocus.pick(people,probe,aspect())
    if(manual?.ambiguous) return clearLock('球员重叠，请等分开后重新选择。')
    const next=probe ? manual.player : missing ? RallyFocus.recover(people,missing.player,aspect(),d.ms-missing.ms)
      : RallyFocus.match(people,focus,aspect())
    if(!probe && (close.some(o=>o.player.conflict) || (next && RallyFocus.contested(next,others,aspect(),focus,people))))
      return clearLock('球员可能交叉，已停止分析。请分开后重新点选。')
    if(!next && !probe && !close.length && d.ms-(missing?.ms??last)<=220) {
      if(!missing) suspend(last)
      // Neighbours can enter during the same 220 ms recovery window.
      for(const {x,y,size} of people) others.push({x,y,size})
      return
    }
    if(!next) return clearLock(probe?'没有找到清晰的球员，请暂停后只框一人的全身。':'已失去目标，请重新点选。')
    probe=missing=null
    overlay.removeAttribute('aria-busy')
    focus=next
    if(crop) crop=around(next)
    inspect(d.ms)
  }
  function choose(point) {
    review=null
    ++pose.revision
    clearLock()
    const current=video.paused ? poseTime===frameTime : fresh(poseTime)
    const decision=current && RallyFocus.pick(people,point,aspect())
    if(decision.player) {
      focus=decision.player
      crop=around(focus)
      inspect(poseTime)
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
  const canPick=()=>media && analysis.checked && !video.seeking && video.readyState>=2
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
      review=null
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
    review=null
    const local=crop
    clearLock()
    if(local) {
      ++pose.revision
      send(pose)
    }
    draw()
  }
  el('release').onclick=release
  side.onchange=()=>{
    form.reset()
    lastEvent=null
    inspect(poseTime)
    draw()
  }
  analysis.onchange=()=>{
    el('detail').hidden=!analysis.checked
    document.querySelector('.moments').hidden=!analysis.checked
    release()
    if(!active()) { ++pose.revision; people=[];pose.last=poseTime=-1 }
    send(pose)
    draw()
  }
  bones.onchange=()=>{
    if(!active()) { ++pose.revision; people=[];pose.last=poseTime=-1 }
    send(pose)
    draw()
  }
  speed.onchange=trail.onchange=()=>{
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
  function openFile(file) {
    if(!file) return
    review=null
    video.pause()
    if(media) URL.revokeObjectURL(media)
    if(frameRequest!==null) video.cancelVideoFrameCallback(frameRequest)
    media=URL.createObjectURL(file)
    frameTime=poseFrames=ballFrames=0
    overlay.dataset.poseFrames=overlay.dataset.ballFrames='0'
    clearLock()
    resetFrames()
    allow(false)
    el('events').replaceChildren()
    el('empty').hidden=false
    el('welcome').textContent='读取视频中…'
    el('hint').textContent='视频仅在本机打开'
    el('name').textContent=file.name
    el('format').textContent=el('fps').textContent=''
    el('now').textContent='00:00.0'
    el('total').textContent='/ 00:00.0'
    el('seek').value=0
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
    allow(false)
    clearLock()
    resetFrames()
    el('empty').hidden=false
    el('welcome').textContent='无法播放这段视频'
    el('hint').textContent='请改选本机 Edge 支持的视频，如 H.264 编码的 MP4'
  }
  video.onloadeddata=()=>{
    if(!video.videoWidth || !Number.isFinite(video.duration)) return video.onerror()
    el('format').textContent=video.videoWidth+' × '+video.videoHeight
    el('empty').hidden=true
    el('seek').max=video.duration
    el('total').textContent='/ '+stamp(video.duration)
    allow(true)
    video.playbackRate=Number(el('rate').value)
    showFrame(Math.round(video.currentTime*1000))
  }
  video.onseeking=()=>{
    clearLock('跳转后请重新点选球员。')
    resetFrames()
  }
  video.onseeked=()=>{
    updateClock()
    if(review && Math.abs(video.currentTime-review.t/1000)<.05) {
      el('phase').textContent='回看 · '+review.title
      el('note').textContent=review.note
    }
    review=null
    showFrame(Math.round(video.currentTime*1000))
  }
  video.onplay=()=>{
    cancelDrag()
    overlay.dataset.drag='off'
    if(probe?.paused) cancelSearch()
    el('play').textContent='Ⅱ'
    el('play').ariaLabel='暂停'
    frames=0
    started=performance.now()
  }
  video.onpause=()=>{
    overlay.dataset.drag=analysis.checked?'on':'off'
    el('play').textContent='▶'
    el('play').ariaLabel='播放'
    el('fps').textContent='已暂停'
    updateClock()
    send(pose)
  }
  el('play').onclick=()=>{
    if(video.paused) video.play().catch(()=>{if(video.error)video.onerror()})
    else video.pause()
  }
  el('rate').onchange=e=>{video.playbackRate=Number(e.target.value)}
  el('back').onclick=()=>jump(video.currentTime-.1)
  el('forward').onclick=()=>jump(video.currentTime+.1)
  el('seek').oninput=e=>jump(Number(e.target.value))
  el('full').onclick=()=>document.fullscreenElement?document.exitFullscreen():el('deck').requestFullscreen()
  window.onkeydown=e=>{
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
