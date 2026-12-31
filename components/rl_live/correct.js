// A draft belongs to one frozen event in the current file. Nothing in
// this module edits a note, a live reading or another event.
;(() => {
  'use strict'
  function clock(video) {
    const frame=new VideoFrame(video)
    try {return Math.round(frame.timestamp/1000)}
    finally {frame.close()}
  }
  class Uncertain extends Error {}
  function tracker({from,first,to,side,width,height,focus,selection,original=[focus]}) {
    const F=RallyFocus,ar=width/height,form=RallyForm.create()
    let previous=null,others=[],last=null,result=null
    function put({ms,poses,zoom=[],cut,failed},pts) {
      if(!Number.isSafeInteger(ms) || ms<from || ms>to ||
        (last===null ? ms!==first : ms<=last || ms-last>220))
        throw new Uncertain('画面时间不连续，请调整区间。')
      if(cut) throw new Uncertain('区间中有切镜，请缩短区间。')
      if(failed || !Array.isArray(poses) || !Array.isArray(zoom))
        throw new Uncertain('姿态分析失败，请重试。')
      const people=F.merge(F.describe(poses,ar),F.describe(zoom,ar),ar)
      const near=F.nearby(people,previous||focus,ar)
      if(!near.length) throw new Uncertain('中途跟丢球员，请换到看得清的区间。')
      const next=near[0].player
      // A deduplicated skeleton can hide a limb seen only by another
      // observation. Never compare or record an ambiguous representative.
      if(next.multiple || (!previous && focus.multiple))
        throw new Uncertain('检测到重复骨架，请换到球员清晰的区间。')
      // Both observations of the first image are evidence. Merging the
      // neighbours could hide a competing position at the next timestamp.
      const rival=last===first && F.contested(next,original.filter(p=>p!==focus),ar,focus,people)
      if(rival || near.length!==1 || next.conflict || (!previous && F.pick(people,selection,ar).player!==next) ||
          F.contested(next,others,ar,previous,people))
        throw new Uncertain('无法区分球员，请在两人分开时重选。')
      if(!previous) {
        // Travel between frames is not a valid tolerance on the same image.
        const pair=F.merge([focus],[next],ar)
        const shared=original.some(p=>p!==focus && F.merge([p],[next],ar).length===1)
        if(shared || pair.length!==1 || pair[0].conflict)
          throw new Uncertain('首帧与选中姿态不一致，请重新点选。')
      }
      const a=form.push(next.pose,ms,width,height,side,pts)
      if(!a.metrics.length) throw new Uncertain(a.note)
      if(a.event) {
        if(result) throw new Uncertain('有多个动作，请缩短区间后再试。')
        result=a.event
      }
      others=people.filter(p=>p!==next)
      previous=next
      last=ms
    }
    function finish() {
      if(last===null || to-last>220) throw new Uncertain('未能确认区间末尾画面，请调整结束时间。')
      if(!result) throw new Uncertain('没有找到连续的动作线索，请确认持拍手或调整时间。')
      return result
    }
    return {put,finish,current:()=>previous}
  }

  // One outstanding operation per private decoder / worker. Aborting an edit
  // must also unblock a seek or inference that never completes.
  function wait(signal,start) {
    return new Promise((resolve,reject)=>{
      signal.throwIfAborted()
      const fail=()=>done(null,new Uncertain('读取画面或姿态失败，请重试。'))
      const timer=setTimeout(fail,15000)
      let settled=false
      function done(value,error) {
        if(settled) return false
        settled=true
        clearTimeout(timer)
        signal.removeEventListener('abort',fail)
        if(error) reject(error)
        else resolve(value)
        return true
      }
      signal.addEventListener('abort',fail,{once:true})
      try {start(v=>done(v),fail)} catch {fail()}
    })
  }
  // In Edge, seeked can fire before the newly decoded image replaces the
  // poster frame. Wait briefly for the pixels, never relabel the old frame.
  async function decoded(video,pos,last,first,signal) {
    for(let attempt=0;;attempt++) {
      signal.throwIfAborted()
      const source=new VideoFrame(video)
      const ms=Math.round(source.timestamp/1000)
      if(Number.isSafeInteger(ms) && Math.abs(ms-pos)<=220 && (last===null ? ms===first : ms>=last))
        return {source,ms}
      source.close()
      if(attempt>=4) throw new Uncertain('无法核对画面时间，请调整起止时间。')
      await new Promise(resolve=>setTimeout(resolve,20))
    }
  }
  async function analyse(options) {
    const {video,media,signal,device,bytes,createWorker,around,selection,target,first,to,width,height,progress}=options
    const decoder=document.createElement('video'),track=tracker(options)
    const worker=createWorker()
    function read(event,start) {
      return wait(signal,(ok,fail)=>{
        decoder.onerror=fail
        decoder[event]=ok
        start()
      })
    }
    function ask(data,transfer) {
      return wait(signal,(ok,fail)=>{
        worker.onerror=worker.onmessageerror=fail
        worker.onmessage=e=>ok(e.data)
        worker.postMessage(data,transfer)
      })
    }
    try {
      decoder.muted=true
      decoder.preload='auto'
      await read('onloadeddata',()=>{decoder.src=media})
      const model=bytes('model').buffer,wasm=bytes('wasm').buffer
      const init=await ask({kind:'pose',model,wasm,device},[model,wasm])
      if(!init?.ready) throw new Uncertain('无法启动动作分析，请重试。')
      let last=null,seq=0
      // Seeking between frames often gives the same image. Trust the PTS of
      // the exact decoded frame we transfer, never the requested seek time.
      for(let pos=target;;pos=Math.min(to,pos+16)) {
        // Reuse the exact paused image the user selected for the first
        // observation. A second decoder can round a boundary seek differently.
        if(last!==null) await read('onseeked',()=>{decoder.currentTime=pos/1000})
        const {source,ms}=await decoded(last===null?video:decoder,pos,last,first,signal)
        const pts=source.timestamp
        let frame
        try {
          if(source.displayWidth!==width || source.displayHeight!==height)
            throw new Uncertain('无法核对画面时间或尺寸，请调整起止时间。')
          if(ms>to) break
          if(ms!==last) frame=await wait(signal,(ok,fail)=>{
            createImageBitmap(source).then(bitmap=>{
              if(!ok(bitmap)) bitmap.close()
            },fail)
          })
        } finally {source.close()}
        if(frame) {
          const p=track.current()
          const crop=p?around(p):RallyFocus.regions(selection,width/height)[0]
          const search=p?null:{...selection,ms,paused:true}
          const target=p?{x:p.x,y:p.y,size:p.size}:null
          let reply
          try {
            reply=await ask({frame,ms,epoch:1,seq:++seq,correct:true,crop,search,target},[frame])
          } finally {frame.close()}
          if(reply?.seq!==seq || reply.epoch!==1 || reply.ms!==ms)
            throw new Uncertain('动作分析时间不一致，请重试。')
          track.put(reply,pts)
          last=ms
          progress(ms)
        }
        if(pos===to) break
      }
      return track.finish()
    } finally {
      worker.terminate()
      decoder.onerror=decoder.onseeked=decoder.onloadeddata=null
      decoder.removeAttribute('src')
      decoder.load()
    }
  }
  function controls(el,{source,cue,locate,replay,selected,scan,clear}) {
    const video=el('video'),side=el('side'),bar=el('fixBar'),editor=el('fixEditor')
    const change=el('correct'),undo=el('fixUndo'),status=el('fixStatus')
    const start=el('fixStart'),end=el('fixEnd'),run=el('fixRun'),apply=el('fixApply')
    const preview=el('fixPreview')
    const seconds=ms=>(ms/1000).toFixed(3)
    let draft=null
    function show(r) {
      const active=r?.mode==='still' && !draft
      bar.hidden=!active && !draft
      change.hidden=!active || !!r.event.manual
      undo.hidden=!active || !!r.event.manual || !r.row.history.length
    }
    function valid(r) {
      return r && !r.event.manual && source()===r.media && r.row.parentNode===el('events') &&
        r.row.current===r.event && el('analysis').checked && video.paused && !video.error
    }
    function reset() {
      if(draft) {
        clearTimeout(draft.retry)
        draft.controller?.abort()
        draft.controller=draft.result=draft.anchor=null
      }
      preview.hidden=apply.hidden=apply.disabled=run.disabled=true
      run.hidden=false
      run.textContent='重新分析'
    }
    function exit() {
      if(!draft) return
      reset()
      side.value=draft.side
      draft=null
      editor.hidden=bar.hidden=true
      clear()
    }
    function cancel() {
      const r=draft?.origin
      exit()
      if(valid(r)) replay(r)
    }
    function interval() {
      if(!start.value || !end.value) return null
      const from=Math.round(1000*Number(start.value)),to=Math.round(1000*Number(end.value))
      if(!Number.isSafeInteger(from) || !Number.isSafeInteger(to) ||
          from<0 || to>Math.round(video.duration*1000) || to-from<100) return null
      return {from,to}
    }
    function edit(commit) {
      if(!draft) return
      reset()
      const range=interval()
      draft.mode='range'
      if(!range) {
        status.textContent='请在视频范围内填写起止秒数，区间至少 0.1 秒。'
        return
      }
      if(!commit) {
        status.textContent='确认起止时间后，在起点重新点选。'
        return
      }
      Object.assign(draft,range,{mode:'seek',target:range.from,retries:0})
      status.textContent='正在定位动作起点…'
      locate(draft.target)
    }
    function atStart() {
      return Math.abs(video.currentTime*1000-draft.target)<.6
    }
    function seeking() {
      if(draft && video.seeking && (draft.mode!=='seek' || !atStart())) exit()
    }
    function positioned() {
      const d=draft
      if(!d) return
      if(!atStart()) return exit()
      if(d.mode!=='seek') return
      let t
      try {t=clock(video)} catch {}
      clearTimeout(d.retry)
      if((!Number.isSafeInteger(t) || t>d.target+2 || t<d.target-220) && d.retries++<4) {
        d.retry=setTimeout(()=>{
          if(draft===d && d.mode==='seek' && !video.seeking && atStart()) locate(d.target)
        },20)
        return
      }
      // The first requested time may still display the preceding frame.
      if(Number.isSafeInteger(t) && t<d.from && d.target<Math.min(d.to,d.from+220)) {
        d.target=Math.min(d.to,d.from+220,d.target+8)
        locate(d.target)
        return
      }
      if(!Number.isSafeInteger(t) || t<d.from || t>d.to || t>d.target+2 || t<d.target-220) {
        d.mode='range'
        status.textContent='无法核对起点画面，请调整起止时间或取消。'
        return
      }
      d.first=t
      d.mode='pick'
      selectionChanged()
    }
    function selectionChanged() {
      if(draft?.mode!=='pick') return
      reset()
      const anchor=selected()
      run.disabled=!anchor
      status.textContent=anchor?'已选中球员。确认持拍手后，点「重新分析」。':
        '请在起点画面点选球员，或拖框圈住一人。'
    }
    function matches(d,controller) {
      if(!d || draft!==d || !controller || d.controller!==controller || controller.signal.aborted ||
          !valid(d.origin) || side.value!==d.hand || !atStart()) return false
      const pick=selected(),range=interval()
      if(!pick || d.anchor.focus!==pick.focus || d.anchor.original!==pick.original ||
          d.anchor.selection!==pick.selection ||
          range?.from!==d.from || range.to!==d.to) return false
      try {return clock(video)===d.first} catch {return false}
    }
    function describe(e) {
      return e.title+' · '+(e.side==='left'?'左':'右')+'手 · '+seconds(e.from)+'–'+seconds(e.t)+' 秒 · '+e.summary
    }
    run.onclick=async()=>{
      const d=draft
      if(d?.mode!=='pick' || d.controller || run.disabled) return
      d.anchor=selected()
      if(!d.anchor) return selectionChanged()
      d.hand=side.value
      const controller=d.controller=new AbortController()
      if(!matches(d,controller)) return edit(true)
      run.disabled=true
      status.textContent='正在重新分析…'
      try {
        const result=await scan({video,media:d.origin.media,from:d.from,to:d.to,target:d.target,first:d.first,
          ...d.anchor,side:d.hand,width:video.videoWidth,height:video.videoHeight,signal:controller.signal,
          progress:ms=>{
            if(draft===d && d.controller===controller) status.textContent='正在重新分析 '+seconds(ms)+' 秒…'
          }})
        if(!matches(d,controller)) return
        d.result=result
        el('fixBefore').textContent='原记录 · '+describe(d.origin.event)
        el('fixAfter').textContent='新结果 · '+describe(result)
        status.textContent='请核对新结果。已写的笔记会保留原内容。'
        run.hidden=true
        preview.hidden=apply.hidden=apply.disabled=false
      } catch(error) {
        if(!matches(d,controller)) return
        reset()
        status.textContent='已保留原记录。'+(error instanceof Uncertain?error.message:'无法完成重算，请重试。')
        run.disabled=false
      } finally {
        if(draft===d && d.controller===controller && !d.result) edit(true)
      }
    }
    apply.onclick=()=>{
      const d=draft
      if(!d?.result || !matches(d,d.controller)) return
      const {origin:r,result}=d
      r.row.history.push(r.event)
      r.row.update(result)
      exit()
      replay(r)
    }
    undo.onclick=()=>{
      const r=cue()
      if(draft || !valid(r) || video.seeking || r.mode!=='still' || !r.row.history.length) return
      r.row.update(r.row.history.pop())
      replay(r)
    }
    change.onclick=()=>{
      const r=cue()
      if(!valid(r) || video.seeking || r.mode!=='still' || draft) return
      draft={origin:r,side:side.value,mode:'range'}
      side.value=r.event.side
      show(null)
      editor.hidden=false
      start.max=end.max=seconds(Math.round(video.duration*1000))
      start.value=seconds(r.event.from)
      end.value=seconds(r.event.t)
      edit(true)
    }
    start.oninput=end.oninput=()=>edit(false)
    start.onchange=end.onchange=()=>edit(true)
    el('fixCancel').onclick=cancel
    show(null)
    return {show,exit,cancel,seeking,positioned,selectionChanged,
      active:()=>!!draft,canPick:()=>!draft || draft.mode==='pick'}
  }
  globalThis.RallyCorrect=Object.freeze({controls,tracker,analyse})
})()
