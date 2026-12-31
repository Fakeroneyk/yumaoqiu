// A and B are records from one open file. Never move the main playhead
// or re-run tracking to inspect either side.
;(() => {
  'use strict'
  const names=['A','B']
  const hand=e=>e.side==='left'?'左手':e.side==='right'?'右手':'仅画面'
  function stamp(t) {
    const pad=n=>String(n).padStart(2,'0')
    return pad(Math.floor(t/60000))+':'+pad(Math.floor(t/1000)%60)+'.'+String(t%1000).padStart(3,'0')
  }
  function label({number,event}) {
    return '#'+number+'　'+event.title+' · '+hand(event)+'　'+stamp(event.t)
  }

  // Keep only two decoded stills. The timestamp and pixels must come from
  // the same immutable image, even when seeked beats the decoder.
  function capture(decoder,sample,signal) {
    return new Promise((resolve,reject)=>{
      let sought=false,timer
      const until=performance.now()+5000
      function finish(image) {
        clearTimeout(timer)
        signal.removeEventListener('abort',abort)
        if(image) resolve(image)
        else reject(new Error('decode'))
      }
      const abort=()=>finish()
      signal.addEventListener('abort',abort,{once:true})
      function read() {
        if(signal.aborted || decoder.error || performance.now()>=until) return finish()
        let frame
        try {
          if(!sought && decoder.readyState>=1) {
            decoder.currentTime=(sample.pts+100)/1e6
            sought=true
          }
          if(sought && !decoder.seeking && decoder.readyState>=2) {
            try {frame=new VideoFrame(decoder)} catch {}
            if(frame && frame.timestamp===sample.pts) {
              const {width,height}=sample
              if(!RallyCompare.dimensions(decoder,frame,width,height)) return finish()
              const canvas=document.createElement('canvas')
              const scale=Math.min(1,1600/Math.max(width,height))
              canvas.width=Math.round(width*scale)
              canvas.height=Math.round(height*scale)
              canvas.getContext('2d').drawImage(frame,0,0,canvas.width,canvas.height)
              canvas.dataset.pts=String(frame.timestamp)
              return finish(canvas)
            }
          }
        } catch {return finish()}
        finally {frame?.close()}
        timer=setTimeout(read,20)
      }
      read()
    })
  }

  function ordered(samples) {
    if(!Array.isArray(samples) || !samples.length) return false
    let last=-1
    for(const sample of samples) {
      const pts=RallyCompare.time(sample)
      if(pts===null || pts<=last) return false
      last=pts
    }
    return true
  }
  function signed(us) {
    return (us>0?'+':'')+us/1000
  }
  // Inclusive limits on actual observations. A last sample carries no
  // evidence about the duration of a subsequent unobserved source frame.
  function match(a,b,i,j,index) {
    if(!ordered(a) || !ordered(b) || ![i,j,index].every(Number.isInteger) ||
        !a[i] || !b[j] || !a[index]) return null
    const left=a.map(s=>s.pts-a[i].pts),right=b.map(s=>s.pts-b[j].pts)
    const low=Math.max(left[0],right[0]),high=Math.min(left.at(-1),right.at(-1))
    const relative=left[index]
    if(relative<low || relative>high) return null
    let nearest=-1,skew=Infinity
    for(const [k,t] of right.entries()) {
      if(t<low || t>high || Math.abs(t-relative)>=Math.abs(skew)) continue
      nearest=k
      skew=t-relative
    }
    if(nearest<0) return null
    if(Math.abs(skew)>20000) return {error:true,skew}
    return {samples:[a[index],b[nearest]],anchors:[i,j],index,relative,skew,
      first:left.findIndex(t=>t>=low),last:left.findLastIndex(t=>t<=high)}
  }

  function create(el,cue,source,painter) {
    const panel=el('pair'),open=el('pairOpen'),pick=el('pairPick'),list=el('events')
    const view=el('pairView'),status=el('pairStatus'),choices=el('pairChoices')
    const change=el('pairChange'),bones=el('pairBones'),retry=el('pairRetry')
    const prev=el('pairPrev'),next=el('pairNext'),zero=el('pairZero')
    const selects=names.map(k=>el('pairAnchor'+k))
    const video=el('video')
    let session=null
    const rows=()=>Array.from(list.children)
    function live(r) {
      return r && r===cue() && r.mode==='still' && (!r.event.manual || r.confirmed) && r.media===source() && el('analysis').checked &&
        video.paused && !video.seeking && !video.error && Math.abs(video.currentTime-r.target)<=.002 &&
        r.row.current===r.event && r.row.version===r.version && rows().includes(r.row)
    }
    function offer() {
      const r=cue()
      open.hidden=!(live(r) && list.childElementCount>1)
      if(r?.event.manual) el('fixBar').hidden=open.hidden
      open.textContent=r?.event.manual?'对照另一画面':'对照另一动作'
    }
    function current(s) {
      if(!s || s!==session || !panel.open) return false
      if(live(s.origin) && s.records.every(({row,version,event,number})=>
        list.children[number-1]===row && row.current===event && row.version===version)) return true
      hide()
      return false
    }
    function releaseDecoders(s) {
      for(const decoder of s.decoders||[]) {
        decoder.removeAttribute('src')
        decoder.load()
      }
      s.decoders=null
    }
    function discard() {
      session?.job?.abort()
      if(session) releaseDecoders(session)
      session=null
      view.hidden=change.hidden=retry.hidden=true
      view.removeAttribute('aria-busy')
      for(const k of names) {
        el('pair'+k).width=0
        el('pair'+k+'Title').textContent=el('pair'+k+'Info').textContent=''
        el('pairAnchor'+k).replaceChildren()
      }
      status.textContent=el('pairSource').textContent=el('pairOffset').textContent=''
      el('pairDifference').textContent=el('pairGuide').textContent=''
      choices.replaceChildren()
    }
    function close() {
      discard()
      if(panel.open) panel.close()
    }
    function hide() {
      open.hidden=true
      if(session) close()
    }
    function choose() {
      const origin=cue()
      if(!live(origin) || list.childElementCount<2) return hide()
      discard()
      const records=rows().map((row,i)=>({row,event:row.current,version:row.version,number:i+1}))
      const a=records.find(r=>r.row===origin.row)
      const s=session={origin,records,a}
      const manual=records.some(r=>r.event.manual)
      el('pairHeading').textContent=manual?'画面对照':'动作对照'
      el('pairPickTitle').textContent=manual?'选择画面 B':'选择动作 B'
      el('pairClose').textContent=a.event.manual?'返回原定格':'返回原动作'
      change.textContent=manual?'换一项':'换一个动作'
      pick.hidden=false
      el('pairSource').textContent='A　'+label(a)
      const buttons=records.filter(r=>r!==a).map(b=>{
        const button=document.createElement('button')
        button.dataset.row=String(b.number)
        button.textContent=label(b)
        button.onclick=()=>{
          if(!current(s) || s.b) return
          s.b=b
          pick.hidden=true
          change.hidden=false
          change.focus()
          begin(s)
        }
        return button
      })
      choices.replaceChildren(...buttons)
      if(!panel.open) panel.showModal()
      buttons[0].focus()
    }
    open.onclick=()=>{
      if(!session && !open.hidden) {
        bones.checked=el('bones').checked
        choose()
      }
    }
    change.onclick=()=>{if(current(session)) choose()}
    panel.oncancel=e=>{e.preventDefault();close()}
    panel.onclose=()=>{if(!panel.open && session) discard()}
    el('pairClose').onclick=close
    hide()
    function begin(s) {
      const records=[s.a,s.b]
      s.sides=records.map(r=>r.event.samples)
      s.manual=records.some(r=>r.event.manual)
      el('pairLimit').textContent=s.manual?'单帧只表示所选时刻。机位和身体朝向会影响投影。':
        '差值按显示读数计算，机位和身体朝向会影响投影。提示时刻不一定是击球瞬间。'
      if(!s.sides.every(ordered)) {
        status.textContent='有观察缺少连续的原画面时间，请换一个动作。'
        return
      }
      for(const [index,samples] of s.sides.entries()) {
        const k=names[index]
        el('pair'+k+'Title').textContent=k+'　#'+records[index].number+' · '+records[index].event.title
        selects[index].disabled=!!records[index].event.manual
        selects[index].replaceChildren(...samples.map((sample,i)=>{
          const title=records[index].event.manual?'定格':i===0?'起点':i===samples.length-1?'提示':'观察 '+(i+1)
          return new Option(title+' · '+stamp(sample.t),String(i))
        }))
      }
      request(s,s.sides.map(samples=>samples.length-1))
    }
    function paint(image,sample,draw,k) {
      const canvas=document.createElement('canvas')
      const {width:w,height:h}=image
      canvas.width=w
      canvas.height=h
      canvas.id='pair'+k
      canvas.dataset.pts=image.dataset.pts
      canvas.setAttribute('aria-labelledby',canvas.id+'Title')
      const ctx=canvas.getContext('2d')
      ctx.drawImage(image,0,0)
      if(draw && sample.pose) {
        ctx.lineCap='round'
        const pen=painter(ctx,{x:0,y:0,w,h},Math.max(1,w/960))
        pen.skeleton(sample.pose,'#ffe17c')
      }
      return canvas
    }
    function readings(sample,record) {
      const time=document.createElement('time'),list=document.createElement('dl')
      time.textContent=stamp(sample.t)+' · '+hand(record.event)
      for(const label of ['肘投影角','膝投影角','双踝横距']) {
        const group=document.createElement('div'),name=document.createElement('dt'),value=document.createElement('dd')
        const metric=sample.metrics.find(m=>m.label.endsWith(label))
        name.textContent=label
        value.textContent=metric?.value??'—'
        group.append(name,value)
        list.append(group)
      }
      return [time,list]
    }
    function present(s,p) {
      // Only describe the exact two images about to be shown. A pending
      // selection or failed seek still belongs to the previous pair.
      const note=s.manual?{
        difference:'手动定格只记录一个时刻，不判定动作类型。',
        guide:p.samples.some(o=>!o.pose)?'仅画面的一侧没有骨架或读数。':'可分别查看两侧关节位置和读数。'
      }:RallyForm.contrast(s.a.event,s.b.event,...p.samples)
      const display=p.images.map((image,i)=>({
        canvas:paint(image,p.samples[i],bones.checked,names[i]),
        info:readings(p.samples[i],i?s.b:s.a)
      }))
      for(const [i,k] of names.entries()) {
        el('pair'+k).replaceWith(display[i].canvas)
        el('pair'+k+'Info').replaceChildren(...display[i].info)
        selects[i].value=String(p.anchors[i])
      }
      el('pairDifference').textContent=note.difference
      el('pairGuide').textContent=note.guide
      prev.disabled=p.index===p.first
      next.disabled=p.index===p.last
      zero.disabled=p.index===p.anchors[0]
      p.caption=s.manual?(s.a.event.manual && s.b.event.manual?'两张定格画面。':'可切换动作一侧的对齐基准。'):'距基准 '+signed(p.relative)+' 毫秒　·　B − A '+signed(p.skew)+' 毫秒'
      el('pairOffset').textContent=p.caption
      s.shown=p
      s.pending=null
      view.hidden=false
    }
    function failed(s,text) {
      if(s.shown) {
        selects.forEach((sel,i)=>{sel.value=String(s.shown.anchors[i])})
        el('pairOffset').textContent=s.shown.caption
      }
      status.textContent=text+(s.shown?' 仍显示上次核对的画面。':'')
    }
    async function request(s,anchors,index=anchors[0]) {
      if(!current(s)) return
      s.job?.abort()
      s.job=null
      retry.hidden=true
      view.removeAttribute('aria-busy')
      s.pending=null
      const p=match(...s.sides,...anchors,index)
      if(!p) return failed(s,'没有共同观察，请调整基准。')
      if(p.error) return failed(s,'B − A '+signed(p.skew)+' 毫秒，偏差超过 20 毫秒，请调整基准。')
      s.pending={anchors,index}
      const job=s.job=new AbortController()
      if(s.shown) {
        el('pairOffset').textContent='正在对齐，仍显示上次核对的画面。'
        selects.forEach((sel,i)=>{sel.value=String(anchors[i])})
      }
      status.textContent=s.shown?'':'正在核对两侧画面…'
      view.setAttribute('aria-busy','true')
      try {
        if(!s.decoders) {
          s.decoders=[]
          while(s.decoders.length<2) {
            const v=document.createElement('video')
            s.decoders.push(v)
            v.muted=true
            v.preload='auto'
            v.src=s.origin.media
          }
        }
        p.images=await Promise.all(p.samples.map((sample,i)=>capture(s.decoders[i],sample,job.signal)))
        if(!current(s) || s.job!==job) return
        present(s,p)
        status.textContent=!s.manual && p.first===p.last?'只有这一组共同观察，可调整两侧基准。':''
      } catch {
        if(!current(s) || s.job!==job) return
        job.abort()
        // MediaError can be terminal for the element. Retry from fresh
        // decoder state without losing the last verified stills.
        releaseDecoders(s)
        failed(s,'无法核对两侧画面，请重试或更换动作。')
        retry.hidden=false
      } finally {
        if(s===session && s.job===job) {
          view.removeAttribute('aria-busy')
          s.job=null
        }
      }
    }
    retry.onclick=()=>{
      const s=session
      if(s?.pending) request(s,s.pending.anchors,s.pending.index)
    }
    for(const sel of selects) sel.onchange=()=>{
      const s=session
      if(s?.shown) request(s,selects.map(item=>Number(item.value)))
    }
    bones.onchange=()=>{
      const s=session
      if(!current(s) || !s.shown) return
      const p=s.shown
      try {
        const canvases=p.images.map((image,i)=>paint(image,p.samples[i],bones.checked,names[i]))
        canvases.forEach(c=>el(c.id).replaceWith(c))
      } catch {
        bones.checked=!bones.checked
        status.textContent='骨架切换失败，请重试。'
      }
    }
    function move(step) {
      const s=session
      if(!s?.shown || s.job) return
      const p=s.shown
      request(s,p.anchors,step?p.index+step:p.anchors[0])
    }
    prev.onclick=()=>move(-1)
    next.onclick=()=>move(1)
    zero.onclick=()=>move(0)
    return {offer,hide}
  }
  globalThis.RallyPair=Object.freeze({create,ordered,match})
})()
