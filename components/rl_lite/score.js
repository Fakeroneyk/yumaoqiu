'use strict'
// One transient still surface for the two mutually exclusive selection modes.
;(() => {
  const surface=document.getElementById('boardCanvas')
  let selection=null
  function open(v,label,valid,enable,initial=null) {
    v.pause()
    const still=document.createElement('canvas')
    still.width=v.videoWidth
    still.height=v.videoHeight
    still.getContext('2d').drawImage(v,0,0)
    selection={still,valid,enable,box:initial}
    surface.width=still.width
    surface.height=still.height
    surface.setAttribute('aria-label',label)
    draw()
    surface.hidden=false
    surface.scrollIntoView({block:'nearest'})
  }
  function close() {
    selection=null
    surface.hidden=true
    surface.width=surface.height=1
  }
  function box() {
    if (!selection?.box || selection.from || !selection.valid(selection.box)) return null
    const {x,y,w,h}=selection.box
    return {x,y,w,h,width:surface.width,height:surface.height}
  }
  // The canvas uses object-fit:contain, just like the player. Ignore letterboxing.
  function point(event) {
    const r=surface.getBoundingClientRect()
    const scale=Math.min(r.width/surface.width,r.height/surface.height)
    const x=(event.clientX-r.left-r.width/2)/scale+surface.width/2
    const y=(event.clientY-r.top-r.height/2)/scale+surface.height/2
    return [Math.round(Math.max(0,Math.min(surface.width,x))),Math.round(Math.max(0,Math.min(surface.height,y)))]
  }
  function draw() {
    const {still,box} = selection
    const ctx=surface.getContext('2d')
    ctx.drawImage(still,0,0)
    ctx.fillStyle='rgba(4,23,20,.45)'
    ctx.fillRect(0,0,surface.width,surface.height)
    const valid=box && selection.valid(box)
    selection.enable(!!valid)
    if (box && box.w && box.h) {
      const {x,y,w,h}=box
      ctx.drawImage(still,x,y,w,h,x,y,w,h)
      ctx.strokeStyle=valid?'#c7f888':'#ff9e66'
      ctx.lineWidth=Math.max(2,surface.width/360)
      ctx.strokeRect(x,y,w,h)
    }
  }
  surface.onpointerdown = e => {
    if (!selection || !e.isPrimary || e.button!==0) return
    surface.setPointerCapture(e.pointerId)
    selection.from=point(e)
    selection.box=null
    draw()
  }
  surface.onpointermove = e => {
    if (!selection?.from || !surface.hasPointerCapture(e.pointerId)) return
    const [a,b]=selection.from, [c,d]=point(e)
    selection.box={x:Math.min(a,c),y:Math.min(b,d),w:Math.abs(c-a),h:Math.abs(d-b)}
    draw()
  }
  surface.onpointerup = e => {
    if (!selection?.from || !surface.hasPointerCapture(e.pointerId)) return
    surface.onpointermove(e)
    selection.from=null
  }
  surface.onpointercancel = () => {
    if (selection) { selection.from=selection.box=null; draw() }
  }
  globalThis.RallyFrame=Object.freeze({open,close,box,active:()=>!!selection})
})()

// A visual hint for one pending rally. This module cannot write the ledger.
;(() => {
  const $ = id => document.getElementById(id)
  const hint = $('boardHint')
  let current = null, region = null, job = null

  function cancel() {
    job?.abort()
    job = null
    const wasSelecting = RallyFrame.active()
    RallyFrame.close()
    $('boardSetup').hidden = true
    hint.textContent = ''
    hint.dataset.state = ''
    $('selectBoard').textContent = region ? (region.left ? '我方在左' : '我方在右') + ' · 重选' : '框选记分牌'
    $('clearBoard').hidden = !region
    if (wasSelecting) current?.update()
  }
  function pause() {
    current = null
    cancel()
  }
  function reset() {
    region = null
    pause()
  }

  function message(text) {
    hint.textContent = text + '，请手动核对。'
    hint.dataset.state = 'ready'
  }

  // Separate decoder so reading the scoreboard never seeks the user's player.
  function wait(video, event, signal, trigger) {
    return new Promise((resolve, reject) => {
      const timer = setTimeout(fail, 7000)
      function finish(ok) {
        clearTimeout(timer)
        video.removeEventListener(event, ready)
        video.removeEventListener('error', fail)
        signal.removeEventListener('abort', fail)
        if (ok) resolve()
        else reject(new Error('无法读取画面'))
      }
      function ready() { finish(true) }
      function fail() { finish(false) }
      if (signal.aborted) return fail()
      video.addEventListener(event, ready)
      video.addEventListener('error', fail)
      signal.addEventListener('abort', fail)
      try { trigger() } catch { fail() }
    })
  }

  function canvas(w,h) {
    const el = document.createElement('canvas')
    el.width = w
    el.height = h
    return el
  }

  function difference(a,b) {
    let major = 0
    for (let i=0; i<a.length; i+=4) {
      const d = Math.abs(a[i]-b[i])+Math.abs(a[i+1]-b[i+1])+Math.abs(a[i+2]-b[i+2])
      if (d > 135) major++
    }
    return major
  }

  async function sample(item, box, times, signal, sweep=false) {
    const v = document.createElement('video')
    v.muted = true
    v.preload = 'auto'
    const scene = canvas(48,27).getContext('2d',{willReadFrequently:true})
    const frames = []
    let first=null, prior=null, proofs=0
    try {
      await wait(v,'loadeddata',signal,()=>{v.src=item.url})
      if (v.videoWidth !== box.width || v.videoHeight !== box.height) return null
      const {x,y,w,h} = box
      const scale = Math.min(1,960/w,360/h)
      const scratch=canvas(Math.round(w*scale),Math.round(h*scale))
      const ctx=scratch.getContext('2d',{willReadFrequently:true})
      for (const ms of times) {
        if (ms >= item.end || ms >= v.duration*1000) return null
        await wait(v,'seeked',signal,()=>{v.currentTime=ms/1000})
        if (signal.aborted || v.readyState < 2 || v.seeking || Math.abs(v.currentTime*1000-ms)>2 ||
            v.videoWidth !== box.width || v.videoHeight !== box.height) return null
        let stamp
        await RallyMotion.atFrame(v,ms,signal,image=>{
          stamp=image.timestamp
          scene.drawImage(image,0,0,48,27)
          ctx.drawImage(image,x,y,w,h,0,0,scratch.width,scratch.height)
        })
        const pixels = scene.getImageData(0,0,48,27).data
        if (first && difference(first,pixels)>pixels.length/4*.32) return null
        first ??= pixels
        const motion=prior?difference(prior,pixels):0
        prior=pixels
        const score=RallyDigits.read(ctx.getImageData(0,0,scratch.width,scratch.height))
        if (!score) return null
        // Keep only the evidence shown to the user.
        let crop
        if (sweep ? proofs<3 && (!frames.length || pair(frames.at(-1).score)!==pair(score))
                  : !frames.length || ms===times.at(-1)) {
          crop=canvas(scratch.width,scratch.height)
          crop.getContext('2d').drawImage(scratch,0,0)
          proofs++
        }
        frames.push({ms,stamp,crop,score,motion})
      }
      return frames
    } finally {
      v.removeAttribute('src')
      v.load()
    }
  }

  function evidence(frame, name, context, request) {
    const el = document.createElement('button')
    el.id = 'board' + name
    const when = RallyBook.clock(frame.ms).replace(/^0:/,'')
    el.title = '查看 ' + when + ' 的画面'
    el.append(frame.crop,when)
    el.onclick = () => {
      if (context !== current || request !== job || !hint.contains(el)) return
      context.seek(frame.ms)
    }
    return el
  }

  const pair = ([a,b]) => a + '∶' + b
  function showDifference(frames,expected,context,request) {
    const {start,end}=context.rows[context.index]
    const difference=RallyDigits.scoreDifference(frames,expected,region.left,start,end)
    if (!difference) return message('开头牌面不够稳定')
    const {shown,delta}=difference
    const amount=n=>(n>0?'多 ':'少 ')+Math.abs(n)+' 分'
    const summary=delta[0]===delta[1] ? '双方各'+amount(delta[0])+'，合计'+amount(delta[0]*2)
      : delta.map((n,i)=>n?(i?'对方':'我方')+amount(n):'').filter(Boolean).join('，')
    const swapped=shown[0]===expected[1] && shown[1]===expected[0]
    const strip=document.createElement('div')
    strip.className='boardProof'
    strip.append(evidence(frames[0],'Before',context,request))
    hint.textContent='本球开头（我方在前）牌面 '+pair(shown)+'，已记比分 '+pair(expected)+
      '。与已记相比，'+summary+'。'+(swapped?'请先核对左右位置或是否换边。':'')+'退出核分可修正前面的记录。'
    hint.append(strip)
    hint.dataset.state='ready'
  }

  function showBreak(frames,result,context,request) {
    const [start,first,second]=result.runs.map(i=>frames[i])
    const at=frames[result.index].ms
    const strip=document.createElement('div')
    strip.className='boardProof'
    strip.append(evidence(start,'Before',context,request),evidence(first,'Middle',context,request),
      evidence(second,'After',context,request))
    const button=document.createElement('button')
    button.id='boardBreak'
    button.textContent=(result.index===result.runs[1]?'看首次加分 ':'看附近停顿 ')+RallyBook.clock(at).replace(/^0:/,'')
    button.title='只暂停画面，可微调后再拆球'
    button.onclick=()=>{
      if (current!==context || request!==job || !hint.contains(button) || button.disabled) return
      context.seek(at,true)
    }
    hint.textContent='牌面 '+[start,first,second].map(f=>pair(f.score)).join(' → ')+
      (result.runs.length>3?' …':'')+'，可能有多球。'
    hint.append(strip,button)
    hint.dataset.state='ready'
    context.update()
  }

  async function compare() {
    cancel()
    if (!current || !region) return
    const context = current
    const {item,index,rows} = context
    const {start,end} = rows[index]
    if (context.repeat || rows[index].walk) return message('请先核对是否为比赛回合')
    const previous = rows.slice(0,index)
    if (previous.some(r=>r.choice==='pending')) return message('还有上一球待确认')
    const expected = previous.at(-1)?.score ?? [0,0]
    const [a,b] = expected
    if (previous.some(({score:[x,y]})=>Math.max(x,y)>=30 ||
        (Math.max(x,y)>=21 && Math.abs(x-y)>=2))) return message('已到局末')
    // Stay inside this record for the opening samples. Allow for a delayed
    // overlay update but never sample at or beyond the next recorded rally.
    const stop = Math.min(context.limit,item.end,rows[index+1]?.start ?? item.end)
    const order=region.left?[a,b]:[b,a]
    const times=RallyDigits.pointTimes(start,end,stop)
    const request = new AbortController()
    job = request
    hint.textContent = '正在核对前后画面…'
    try {
      // A split must be supported entirely inside the candidate. Only a
      // single change can be corroborated by the later readings.
      let inside=[]
      if (end-start>=6000 && end-start<=120000 && end<=stop) {
        const span=end-start-160, steps=Math.ceil(span/500)
        const sweep=Array.from({length:steps+1},(_,i)=>start+80+Math.floor(i*span/steps))
        inside=await sample(item,region,sweep,request.signal,true)
        if (job!==request) return
        if (!inside) return message('牌面不清或画面变化较大')
        if (!times.length && pair(inside[0].score)!==pair(order))
          return showDifference(inside,expected,context,request)
        const result=RallyDigits.sequence(inside,order)
        if (result?.runs.length>=3) return showBreak(inside,result,context,request)
        if (!result && !times.length) return message('牌面读数不稳定')
      }
      if (!times.length) return message('前后画面不足')
      const frames = await sample(item,region,times,request.signal)
      if (job !== request) return
      if (!frames) return message('牌面不清或画面变化较大')
      const before = frames[0], after = frames.at(-1)
      const readings=inside.concat(frames).sort((x,y)=>x.ms-y.ms)
      if (pair(before.score)!==pair(order)) return showDifference(readings,expected,context,request)
      const change=RallyDigits.pointSide(readings,order)
      if (change<0) return message('牌面读数不稳定或未见明确的单方加一分')
      const side = change===(region.left?0:1) ? '我方' : '对方'
      const strip = document.createElement('div')
      strip.className = 'boardProof'
      strip.append(evidence(before,'Before',context,request),evidence(after,'After',context,request))
      hint.textContent = '牌面 ' + pair(before.score) + ' → ' + pair(after.score) + '，建议' + side + '得分'
      hint.append(strip)
      hint.dataset.state = 'ready'
    } catch {
      if (job===request) message('读取中断')
    }
  }

  function show(item,id,rows,update,seek,limit,repeat) {
    const index = rows.findIndex(r=>r.id===id && r.choice==='pending')
    if (index<0) return reset()
    current = {item,index,rows,update,seek,limit,repeat}
    compare()
  }

  $('selectBoard').onclick = () => {
    if (!current) return
    if (RallyFrame.active()) return compare()
    const v=current.item.player
    if (v.seeking || v.error || v.readyState<2) return message('请等画面定位完成')
    cancel()
    RallyFrame.open(v,'拖动框选固定的横排比分',
      box=>box.w>=24 && box.h>=12,
      valid=>{ $('boardLeft').disabled = $('boardRight').disabled = !valid })
    $('boardSetup').hidden = false
    current.update()
    $('selectBoard').textContent='取消框选'
  }
  for (const side of ['Left','Right']) $('board'+side).onclick = () => {
    const box=RallyFrame.box()
    if (!current || !box) return
    region={...box,left:side==='Left'}
    compare()
  }
  $('clearBoard').onclick = () => {region=null;cancel()}
  globalThis.RallyScore=Object.freeze({show,reset,pause})
})()
