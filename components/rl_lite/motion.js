// Local visual change suggestions only. Never infer a score or a rally boundary.
;(() => {
  'use strict'

  // The decoder can still expose the previous image at 'seeked'. Read
  // from one pinned frame for both the scene and crop, then release it.
  async function atFrame(video,ms,signal,read) {
    const target=ms*1000
    for (let attempt=0;attempt<8;attempt++) {
      if (attempt) await new Promise(resolve=>setTimeout(resolve,attempt===1?0:4))
      if (signal?.aborted) throw new DOMException('已停止查找','AbortError')
      if (typeof VideoFrame!=='function') {
        // Older engines have no frame metadata. Give presentation a turn.
        if (attempt) return read(video)
        continue
      }
      const image=new VideoFrame(video)
      try {
        const {timestamp,duration}=image
        // A long-duration image can legitimately cover multiple probes.
        // Microsecond rounding can shift either end of a frame by one.
        if (timestamp<=target+1 && (duration>0 ? target<timestamp+duration-1 : attempt>0)) {
          return read(image)
        }
      } finally {image.close()}
    }
    throw new Error('画面时间与定位不符，可继续手动核对。')
  }

  function frame(ctx, video, box) {
    if (box) ctx.drawImage(video, box.x, box.y, box.w, box.h, 0, 0, 96, 54)
    else ctx.drawImage(video, 0, 0, 96, 54)
    const rgba = ctx.getImageData(0, 0, 96, 54).data
    const light = new Float32Array(96 * 54)
    let sum = 0, squares = 0
    for (let i = 0; i < light.length; i++) {
      const p = i * 4
      const y = (rgba[p] + 2 * rgba[p + 1] + rgba[p + 2]) / 4
      light[i] = y
      sum += y
      squares += y * y
    }
    const mean = sum / light.length
    return {light, mean, contrast:Math.sqrt(Math.max(0, squares / light.length - mean * mean))}
  }

  // Keep a low-resolution reference only for the current open clip. Movement
  // scoring and its brightness normalization use only pixels inside the box.
  function court(video, box) {
    const {videoWidth:width, videoHeight:height} = video
    const {x,y,w,h} = box
    if (![x,y,w,h].every(Number.isSafeInteger) || x < 0 || y < 0 ||
        w < width / 8 || h < height / 8 || x + w > width || y + h > height ||
        !width || !height || video.seeking || video.readyState < 2 || video.error) {
      throw new Error('请在画面中圈住完整场地。')
    }
    const canvas = document.createElement('canvas')
    canvas.width = 96
    canvas.height = 54
    return {x,y,w,h,width,height,url:video.currentSrc,reference:frame(canvas.getContext('2d'),video)}
  }

  function sameView(a,b) {
    // A local distraction can skew the mean. Use the median brightness
    // shift so a single bright strip and uniform exposure steps are harmless.
    const counts = new Uint16Array(511)
    for (let i=0; i<a.light.length; i++) counts[255 + Math.round(b.light[i]-a.light[i])]++
    const n = a.light.length
    let middle = 0, total = 0
    while ((total += counts[middle]) < n/2) middle++
    let stable = 0
    for (let i=Math.max(0,middle-32); i<=Math.min(510,middle+32); i++) stable += counts[i]
    return stable >= n * .68
  }

  function change(a, b, position) {
    // Discount changes in overall brightness and contrast, without amplifying noise.
    const scale = Math.max(8, a.contrast, b.contrast)
    const cols = position && new Uint16Array(96)
    const rows = position && new Uint16Array(54)
    const pixels = position && new Uint16Array(Math.ceil(a.light.length*.12))
    const grid = position && new Uint16Array(16*9*2)
    let hits = 0, background = 0
    for (let i = 0; i < a.light.length; i++) {
      if (position && Math.abs(a.light[i]-b.light[i]) >= 6) background++
      const x = (a.light[i] - a.mean) * b.contrast
      const y = (b.light[i] - b.mean) * a.contrast
      if (Math.abs(x - y) > 18 * scale ||
          (Math.min(a.contrast, b.contrast) < 8 &&
           Math.abs(a.light[i] - a.mean - b.light[i] + b.mean) > 24)) {
        hits++
        // Preserve both signs of motion. A reverse playback visits the same
        // places, but the pixels appearing and disappearing are exchanged.
        if (position) {
          const cell = Math.floor(i/576)*16 + Math.floor(i%96/6)
          grid[2*cell + (x<y ? 1 : 0)]++
        }
        if (position && hits<=pixels.length) {
          pixels[hits-1]=i
          cols[i%96]++
          rows[Math.floor(i/96)]++
        }
      }
    }
    const amount = hits / a.light.length
    if (position && amount>=.006 && amount<.25) position.grid=grid
    if (position) position.stable = background < a.light.length / 2
    if (position && amount >= .002 && amount < .12) {
      // The central part of the changed pixels tolerates a moving arm, but
      // scattered changes across the court are poor evidence of a single path.
      const median = bins => {
        let total=0
        for (let i=0; i<bins.length; i++) if ((total+=bins[i])>=hits/2) return i
      }
      const cx=median(cols), cy=median(rows)
      let n=0, left=0, top=0
      for (let j=0; j<hits; j++) {
        const x=pixels[j]%96, y=Math.floor(pixels[j]/96)
        if (Math.abs(x-cx)>10 || Math.abs(y-cy)>11) continue
        left+=x
        top+=y
        n++
      }
      if (n>=.62*hits) {
        position.x=left/n
        position.y=top/n
      }
    }
    return amount
  }

  function similarity(a,b) {
    let aa=0, bb=0, ab=0
    for (let i=0; i<a.length; i++) {
      aa+=a[i]*a[i]
      bb+=b[i]*b[i]
      ab+=a[i]*b[i]
    }
    return ab / Math.sqrt(aa*bb)
  }

  // Compare movement only, never the stationary court. Keep the timing of
  // pauses and reject small samples and repeating changes in one place.
  function sequence(row,trace) {
    if (row.walk || row.end-row.start>25000) return null
    const steps=[], distinct=[], coverage=new Uint32Array(16*9)
    let first, hits=0
    for (const s of trace) {
      if (s.previous<row.start || s.time>row.end || !s.grid) continue
      // A partial first interval still locates the rally, but its movement
      // cannot be compared with a full half-second of the replay.
      if (s.time-s.previous!==500) continue
      first ??= s.previous
      const grid=s.grid
      steps[(s.previous-first)/500]=grid
      hits++
      if (distinct.length<4 && distinct.every(other=>similarity(grid,other)<.85)) distinct.push(grid)
      for (let i=0; i<coverage.length; i++) coverage[i]+=grid[2*i]+grid[2*i+1]
    }
    if (hits<6 || distinct.length<4 || coverage.filter(n=>n>=8).length<6) return null
    // The quarter-second probe may see the players between two positions.
    // Use broad areas to request that probe, never to establish a match.
    const zones=new Uint32Array(4*3)
    for (let i=0; i<coverage.length; i++) {
      zones[4*Math.floor(i/48)+Math.floor(i%16/4)]+=coverage[i]
    }
    return {first,steps,hits,zones}
  }

  function sameAction(a,b) {
    if (Math.abs(a.steps.length-b.steps.length)>1 || Math.abs(a.hits-b.hits)>1) return false
    for (let shift=-1; shift<=1; shift++) {
      let count=0, total=0, weakest=1
      for (let i=0; i<a.steps.length; i++) {
        const left=a.steps[i], right=b.steps[i+shift]
        if (!left || !right) continue
        const score=similarity(left,right)
        weakest=Math.min(weakest,score)
        total+=score
        count++
      }
      if (count>=Math.max(6,a.hits-1,b.hits-1) && weakest>=.75 && total>=count*.94) return true
    }
    return false
  }

  // At the full scan's half-second cadence, require four seconds of compact,
  // steady translation. A brief burst, a reversal or a stop remains unclassified.
  function steady(trace, i) {
    const first=trace[i], last=trace[i+7]
    if (first.x == null || last.x == null) return false
    const dx=(last.x-first.x)/7, dy=(last.y-first.y)/7
    const speed=Math.hypot(dx,dy)
    if (speed<1.4 || speed>7) return false
    for (let k=0; k<8; k++) {
      const p=trace[i+k]
      if (p.x == null || p.time-p.previous>510 || p.time-p.previous<425 ||
          Math.hypot(p.x-first.x-k*dx,p.y-first.y-k*dy)>2.5) return false
      if (k) {
        const prior=trace[i+k-1]
        const advance=((p.x-prior.x)*dx+(p.y-prior.y)*dy)/speed
        if (p.previous!==prior.time || advance<-.5 || advance>2*speed+1) return false
      }
    }
    return {dx,dy}
  }

  function splitWalks(row,trace) {
    const ranges=[]
    for (let i=0; i+7<trace.length; i++) {
      const direction=steady(trace,i)
      if (!direction) continue
      const last=ranges.at(-1)
      // On a long return run each leg can look steady on its own. Opposing
      // windows around a pivot make the whole candidate uncertain.
      if (last && i<=last.end+1 && last.dx*direction.dx+last.dy*direction.dy<=0) return [row]
      if (last && i<=last.end) last.end=i+8
      else ranges.push({start:i,end:i+8,...direction})
    }
    if (!ranges.length) return [row]
    const parts=[]
    let start=row.start, cursor=0
    for (const range of ranges) {
      // Only separate a rally with at least two independent changes. Keep
      // playback margins on the rally side, never overlap saved intervals.
      if (range.start-cursor>=2) {
        const end=trace[range.start].previous+400
        parts.push({start,end})
        start=end
      }
      const end=trace.length-range.end>=2 ? trace[range.end-1].time-400 : row.end
      parts.push({start,end,walk:true})
      start=end
      cursor=range.end
    }
    if (start<row.end) parts.push({start,end:row.end})
    return parts
  }

  // Find one place worth inspecting inside a long uninterrupted suggestion.
  // A quiet centre can be masked by motion along the sidelines. Require a
  // sustained drop both centrally and overall, with active play on both sides.
  function quietPoint(row,trace) {
    if (row.walk || row.repeatOf || row.end-row.start<=30000) return
    const recent=[]
    let best=0, time
    const median=a=>a.sort((x,y)=>x-y)[Math.floor(a.length/2)]
    for (const s of trace) {
      if (s.previous<row.start) continue
      if (s.time>row.end) break
      // The trace omits small differences. Never span a missing comparison.
      if (recent.length && recent.at(-1).end!==s.previous) recent.length=0
      if (!s.grid || !s.stable || s.time-s.previous!==500) {
        recent.length=0
        continue
      }
      let centre=0
      for (let y=1;y<8;y++) for (let x=3;x<13;x++) {
        const k=2*(16*y+x)
        centre+=s.grid[k]+s.grid[k+1]
      }
      const compact=s.x>=18 && s.x<78 && s.y>=6 && s.y<48
      recent.push({end:s.time,centre,amount:s.amount,compact})
      if (recent.length>20) recent.shift()
      if (recent.length<14) continue
      // Five reference steps either side of a two to five second lull.
      const right=recent.slice(-5)
      const after=median(right.map(p=>p.centre))
      if (after<64) continue
      for (let n=4;n<=recent.length-10;n++) {
        const left=recent.slice(-10-n,-5-n)
        const base=Math.min(after,median(left.map(p=>p.centre)))
        if (base<64) continue
        const middle=recent.slice(-5-n,-5)
        if (middle.some(p=>p.centre>base*.8)) continue
        if (middle.filter(p=>p.compact).length>=n-1) continue
        const ratio=median(middle.map(p=>p.centre))/base
        if (ratio>.5 || median(middle.map(p=>p.amount))>
            .75*Math.min(median(left.map(p=>p.amount)),median(right.map(p=>p.amount)))) continue
        const score=(1-ratio)*Math.sqrt(n)
        if (score>best) {
          best=score
          time=left.at(-1).end+n*250
        }
      }
    }
    return time
  }

  // A moving neighbour can fill every gap in the whole-frame signal.
  // Only divide long suggestions when two central regions both go quiet
  // between sustained bursts, while the same sideline stays active.
  function splitSideline(row,trace) {
    if (row.walk || row.end-row.start<=30000) return [row]
    const parts=[], recent=[]
    const median=a=>a.sort((x,y)=>x-y)[Math.floor(a.length/2)]
    const level=(group,key)=>median(group.map(p=>p[key]))
    const activeSide=p=>p.upper>=12 && p.lower>=12 && p.centre>=80
    let start=row.start
    for (const s of trace) {
      if (s.previous<row.start) continue
      if (s.time>row.end) break
      if (recent.length && recent.at(-1).end!==s.previous) recent.length=0
      if (!s.stable || !s.grid || s.time-s.previous!==500) {
        recent.length=0
        continue
      }
      const p={end:s.time,left:0,right:0,upper:0,lower:0,centre:0}
      for (let y=0;y<9;y++) for (let x=0;x<16;x++) {
        const i=2*(y*16+x), count=s.grid[i]+s.grid[i+1]
        if (x<3) p.left+=count
        else if (x>=13) p.right+=count
        else if (y>0 && y<8) {
          p.centre+=count
          if (y<4) p.upper+=count
          if (y>4) p.lower+=count
        }
      }
      recent.push(p)
      if (recent.length>24) recent.shift()
      // Three seconds of context on each side, 2.5–6 seconds in between.
      if (recent.length<17 || !activeSide(recent.at(-6))) continue
      const after=recent.slice(-6)
      if (after.filter(activeSide).length<4) continue
      for (let n=recent.length-12;n>=5;n--) {
        const before=recent.slice(-12-n,-6-n)
        if (before.filter(activeSide).length<4 || !activeSide(before.at(-1))) continue
        const middle=recent.slice(-6-n,-6)
        const base=key=>Math.min(level(before,key),level(after,key))
        const centre=base('centre')
        if (middle.some(q=>q.centre>centre*.5) || level(middle,'centre')>centre*.3 ||
            level(middle,'upper')>base('upper')*.4 || level(middle,'lower')>base('lower')*.4) continue
        const masked=side=>middle.filter(q=>q[side]>=64 && q[side]>q.centre).length*2>=n
        if (!masked('left') && !masked('right')) continue
        const end=before.at(-1).end+n*250
        parts.push({start,end})
        start=end
        recent.splice(0,recent.length-6)
        break
      }
    }
    if (!parts.length) return [row]
    parts.push({start,end:row.end})
    for (let i=1;i<parts.length;i++) gaps.set(parts[i-1],{next:parts[i],continuous:false})
    return parts
  }

  // Pair only adjacent spans observed together. Classification
  // replaces walks and replays, so those spans lose the link automatically.
  const gaps = new WeakMap()

  function continuing(samples, left, right) {
    // Two strong changes either side of 1.5–2 seconds of weaker motion.
    // A stationary frame, a different moving object or a reversal is ambiguous.
    if (right-left>5 || left<1 || right+1>=samples.length) return false
    const path=samples.slice(left-1,right+2)
    if (path.some(s=>s.x==null || !s.stable || s.time-s.previous!==500)) return false
    if (path[0].amount<.006 || path.at(-1).amount<.006) return false
    const a=samples[left+1], b=samples[right-1]
    const dx=b.x-a.x, dy=b.y-a.y, length=Math.hypot(dx,dy)
    if (length < 1.5 || length > 6) return false
    for (let i=1; i<path.length; i++) {
      const x=path[i].x-path[i-1].x, y=path[i].y-path[i-1].y
      const advance=(x*dx+y*dy)/length
      if (advance<.35 || advance>7 || Math.abs(x*dy-y*dx)>1.75*length) return false
    }
    return true
  }

  function segments(samples, startMs, limit, all) {
    const spans = []
    let run = null, floor = startMs
    function finish(ceiling) {
      // A lone difference can be a cut between two still scenes.
      if (run && run.hits >= 2) {
        spans.push({start:Math.max(floor, run.first - 400),
          end:Math.min(ceiling, run.last + 600), peak:run.peak,
          from:run.from, to:run.to})
      }
      run = null
    }
    for (const [i,{time, previous, amount}] of samples.entries()) {
      if (amount >= 0.45) {
        // Do not bridge a large scene change with either playback margin.
        finish(previous)
        floor = time
        continue
      }
      if (amount < 0.006) continue
      // Keep continuous activity together. Apply replay margins only after
      // measuring the quiet interval between successive changes.
      if (run && previous - run.last > 1000) finish(previous)
      if (!run) run = {first:previous, peak:0, hits:0, from:i}
      run.to = i
      run.last = time
      run.peak = Math.max(run.peak, amount)
      run.hits++
    }
    finish(limit)
    const ordered = all ? spans : spans.sort((a,b) => b.peak - a.peak)
      .slice(0,12).sort((a,b) => a.start - b.start)
    const rows=ordered.map(({start,end}) => ({start,end}))
    if (all) {
      for (let i=1; i<rows.length; i++) {
        const left=ordered[i-1].to, right=ordered[i].from
        // Never bridge a discarded one-hit event, a cut or a large lighting
        // change. Test the underlying samples, before the playback margins.
        if (right-left<4 || right-left>7 || !samples[left].stable || !samples[right].stable ||
            samples.slice(left+1,right).some(s=>!s.stable || s.amount>=.006)) continue
        gaps.set(rows[i-1],{next:rows[i],continuous:continuing(samples,left,right)})
      }
    }
    return rows
  }

  // Reserve the first and last three seconds within the same 240-frame budget.
  function sampleTime(i, count, duration) {
    if (duration <= 120000) return Math.floor(i * duration / count)
    if (i < 6) return i * 500
    if (i >= count - 6) return duration - (count - i) * 500
    return 3000 + Math.floor((i - 6) * (duration - 6000) / (count - 12))
  }

  // A bright moving subject can mask a cut between two very dark backgrounds
  // in the contrast-normalized score. Only link if the background is stable.
  function canLink(a, b, amount = change(a, b)) {
    if (amount < 0.006 || amount >= 0.45) return false
    let changed = 0
    for (let i = 0; i < a.light.length; i++) {
      if (Math.abs(a.light[i] - b.light[i]) >= 6) changed++
    }
    return changed < a.light.length / 2
  }

  function active(changes) {
    return changes.length === 3 && changes.every(s => s.link)
  }

  async function scanWindow(url, {signal, onProgress = () => {}, startMs = 0, endMs, previousWindow,
      area = null, fixedGrid = false, croppedOpening = false} = {}, all = false) {
    if (typeof url !== 'string' || !url.startsWith('blob:')) throw new Error('请先选择本地录像。')
    if (!Number.isSafeInteger(startMs) || startMs < 0 ||
        (endMs !== undefined && (!Number.isSafeInteger(endMs) || endMs <= startMs))) {
      throw new Error('请检查查找范围。')
    }
    const video = document.createElement('video')
    video.muted = true
    video.preload = 'auto'
    const canvas = document.createElement('canvas')
    canvas.width = 96
    canvas.height = 54
    const ctx = canvas.getContext('2d', {willReadFrequently:true})
    if (!ctx) throw new Error('浏览器无法读取画面。')
    const deadline = performance.now() + 90000
    function wait(event, start) {
      return new Promise((resolve, reject) => {
        const stop = error => {
          clearTimeout(timer)
          video.removeEventListener(event, ready)
          video.removeEventListener('error', fail)
          signal?.removeEventListener('abort', abort)
          if (error) reject(error)
          else resolve()
        }
        const ready = () => stop()
        const fail = () => stop(new Error('无法读取画面，可继续手动标记。'))
        const abort = () => stop(new DOMException('已停止查找', 'AbortError'))
        const timer = setTimeout(fail, Math.min(8000, deadline - performance.now()))
        if (signal?.aborted) return abort()
        video.addEventListener(event, ready)
        video.addEventListener('error', fail)
        signal?.addEventListener('abort', abort)
        try { start() } catch { fail() }
      })
    }

    try {
      onProgress(0)
      await wait('loadeddata', () => { video.src = url })
      const limit = Math.min(Math.floor(video.duration * 1000), endMs ?? Infinity, startMs + 600000)
      if (!Number.isFinite(video.duration) || limit < 1 || !video.videoWidth) {
        throw new Error('无法读取视频时长或画面。')
      }
      if (startMs >= limit) throw new Error('已到片尾，请向前拖动后再查找。')
      const duration = limit - startMs
      // Start exactly at the chosen frame. For the main pass only, all
      // subsequent seeks use the source timeline. Never seek back to base.
      // The replay comparison intentionally samples off that grid.
      const base = all && fixedGrid ? startMs - startMs % 500 : startMs
      const count = Math.min(240, Math.ceil((limit - base) / 500))
      const samples = []
      // The reference frame must be inside the same window as the samples.
      if (startMs) await wait('seeked', () => { video.currentTime = startMs / 1000 })
      function read(time,image) {
        if (area && (area.url !== url || video.videoWidth !== area.width ||
            video.videoHeight !== area.height || !sameView(area.reference,frame(ctx,image)))) {
          const error = new Error('场地画面变化较大')
          error.name = 'CourtChanged'
          error.time = time
          throw error
        }
        return frame(ctx, image, area)
      }
      const first = await atFrame(video,startMs,signal,image=>read(startMs,image))
      let prior = first, previous = startMs
      for (let i = 1; i < count; i++) {
        if (performance.now() >= deadline) throw new Error('查找超时，可继续手动标记。')
        // Keep an exact cadence even when the final window is fractional.
        const time = base + (all ? i*500 : sampleTime(i, count, duration))
        await wait('seeked', () => { video.currentTime = time / 1000 })
        const next = await atFrame(video,time,signal,image=>read(time,image))
        const sample = {time,previous}
        const amount = change(prior, next, all ? sample : null)
        const link = (i <= 3 || i >= count - 3) && canLink(prior, next, amount)
        sample.amount = amount
        sample.link = link
        samples.push(sample)
        prior = next
        previous = time
        onProgress(i / count)
      }
      onProgress(1)
      if (signal?.aborted) throw new DOMException('已停止查找', 'AbortError')
      const edge = previousWindow?.url === url && previousWindow.limit === startMs && previousWindow.area === area
        ? previousWindow : null
      // An opening just before a seam may not contain even three changes.
      // Classify its samples together with the next window, including the
      // transition at the seam, without decoding any pre-game frames.
      if (all && croppedOpening && samples.length < 3) {
        const opening = {startMs,previous,samples}
        return {rows:[], tail:{url,limit,frame:prior,area,opening}, limit, trace:[]}
      }
      let from = startMs, before = []
      if (all && edge?.opening) {
        const seam = {time:startMs,previous:edge.opening.previous}
        seam.amount = change(edge.frame,first,seam)
        // A bright moving player can hide a background cut in the
        // normalized motion score. Check both sides, as for a full window.
        const opening = edge.opening
        if (seam.stable && opening.samples.every(s=>s.stable) && samples.slice(0,3).every(s=>s.stable)) {
          from = opening.startMs
          samples.unshift(...opening.samples,seam)
        } else {
          before = segments(opening.samples,opening.startMs,startMs,true)
        }
      }
      const rows = before.concat(segments(samples, from, limit, all))
      if (before.length) samples.unshift(...edge.opening.samples)
      const last = rows.at(-1)
      // Keep only the unjoined local candidate and a single edge feature. No
      // reference to older windows, the player, the source file, or its canvas.
      const tail = last && last.end >= limit - 1500 ? {
        url, limit, row:last, frame:prior, area,
        moving:last.end === limit && (last.start > startMs || croppedOpening) && active(samples.slice(-3))
      } : null
      const joined = !!(edge?.moving && rows[0]?.start === startMs &&
        active(samples.slice(0,3)) && canLink(edge.frame, first))
      if (all && joined) {
        const seam = {time:startMs,previous:startMs-500}
        seam.amount = change(edge.frame,first,seam)
        samples.unshift(seam)
      }
      return {rows, tail, preceding:edge?.row, joined, limit, trace:all ? samples : undefined}
    } finally {
      video.removeAttribute('src')
      video.load()
    }
  }

  async function scan(url, options) {
    return (await scanWindow(url, options)).rows
  }

  async function scanAll(url, {startMs:begin = 0, endMs, signal, onProgress = () => {}, area = null} = {}) {
    if (!Number.isSafeInteger(endMs) || endMs < 1 || endMs >= 360000000) {
      throw new Error('录像时长无效。')
    }
    if (!Number.isSafeInteger(begin) || begin < 0 || begin >= endMs) {
      throw new Error('请检查本局起点。')
    }
    const found = []
    let previousWindow = null
    let pending = null, trace = []
    const recent=[]
    let extra=0
    async function inspect(row) {
      const current=sequence(row,trace)
      if (!current) return row
      while (recent.length && row.start-recent[0].start>300000) recent.shift()
      const possible=recent.filter(r=>Math.abs(r.motion.steps.length-current.steps.length)<=2 &&
        similarity(r.motion.zones,current.zones)>=.55)
      let prior=possible.find(r=>sameAction(r.motion,current))
      // An edit can put a copy between the original sample instants. Only
      // re-read a plausible match, at most 120 extra samples per main window.
      const from=current.first-250
      const to=Math.min(endMs,current.first+current.steps.length*500+251)
      const cost=Math.ceil((to-from)/500)
      if (!prior && possible.length && from>=begin && cost<=extra) {
        extra-=cost
        const shifted=await scanWindow(url,{signal,area,startMs:from,endMs:to},true)
        const alternate=sequence(row,shifted.trace)
        if (alternate) prior=possible.find(r=>sameAction(r.motion,alternate))
      }
      if (prior) return {...row,repeatOf:{start:prior.start,end:prior.end}}
      recent.push({...row,motion:current})
      if (recent.length>48) recent.shift()
      return row
    }
    async function finish() {
      if (pending) {
        const parts=splitWalks(pending,trace).flatMap(r=>splitSideline(r,trace))
        for (const part of parts) {
          const checked=await inspect(part)
          const splitAt=quietPoint(checked,trace)
          if (splitAt!==undefined) checked.splitAt=splitAt
          found.push(checked)
        }
      }
      pending = null
      trace = []
    }
    // Use every detected interval, including lower peaks omitted by quick search.
    for (let startMs = begin; startMs < endMs;) {
      // Align window ends as well as sample instants to the source. Starting
      // another game must not move a seam onto a later rally's replay margin.
      const stop = Math.min(startMs - startMs % 120000 + 120000, endMs)
      extra=120
      const page = await scanWindow(url, {
        signal, startMs, endMs:stop, previousWindow, area, fixedGrid:true,
        croppedOpening:startMs === begin && startMs % 120000 !== 0 && stop < endMs,
        onProgress:fraction => onProgress((startMs - begin + fraction * .9 * (stop - startMs)) / (endMs - begin))
      }, true)
      if (page.limit !== stop) throw new Error('录像未读到指定终点。')
      // Join confirmed window boundaries before classifying the motion.
      // Retain just the last open interval and its small numeric descriptors.
      for (const row of page.rows) {
        if (page.joined && row===page.rows[0]) pending.end=row.end
        else { await finish(); pending=row }
        for (const s of page.trace) {
          if (s.previous>=pending.start && s.time<=row.end &&
              s.amount>=.006 && s.amount<.45) trace.push(s)
        }
      }
      if (!page.tail?.moving || stop===endMs) await finish()
      previousWindow = page.tail
      onProgress((stop-begin)/(endMs-begin))
      startMs = stop
    }
    if (signal?.aborted) throw new DOMException('已停止查找', 'AbortError')
    return found
  }

  // Both lists are time ordered. A partial overlap invalidates the entire
  // suggestion, including any portion continued from the previous window.
  function reviewQueue(found, rows) {
    const queue = rows.filter(r => r.choice === 'pending')
    let i = 0
    for (let j=0; j<found.length; j++) {
      const part=found[j], next=found[j+1]
      while (i < rows.length && rows[i].end <= part.start) i++
      if (i < rows.length && rows[i].start < part.end) continue
      // Exclude recorded intervals *before* combining, otherwise an earlier
      // mark would silently hide the unrecorded half on the next scan.
      const gap=gaps.get(part)
      if (!gap || gap.next!==next || (i<rows.length && rows[i].start<next.end)) {
        queue.push(part)
      } else if (gap.continuous) {
        queue.push({start:part.start,end:next.end})
        j++
      } else {
        queue.push({...part,joinEnd:next.end})
      }
    }
    return queue.sort((a,b) => a.start - b.start)
  }

  // The scoring queue discards a whole overlapping suggestion. The report
  // can still play the parts outside recorded intervals, without treating
  // them as new rallies. Both inputs are ordered, non-overlapping ranges.
  function reportGaps(found,rows,begin,end,selectedEnd=false) {
    const spans=[]
    function margin(start,end) {
      if (end<=start) return
      const last=spans.at(-1)
      if (last?.rest && last.end===start) last.end=end
      else spans.push({start,end,rest:true})
    }
    // Touching scan ranges can be two halves of the same long activity.
    // Reconstruct its length after reopening without storing new metadata.
    let i=0, last=-1, long=false
    for (let j=0;j<found.length;j++) {
      const part=found[j]
      if (j>last) {
        last=j
        while (last+1<found.length && found[last+1].start===found[last].end) last++
        long=found[last].end-part.start>30000
      }
      const start=Math.max(begin,part.start)
      const stop=Math.min(end??Infinity,part.end)
      if (stop<=start) continue
      while (i<rows.length && rows[i].end<=start) i++
      if (i===rows.length || rows[i].start>=stop) {
        // A winning point or last-recorded rally excludes a crossing
        // suggestion. A user-selected end can keep a partial clip.
        if (selectedEnd || part.end===stop) spans.push({start,end:stop})
        continue
      }
      if (!long) continue
      let cursor=start
      for (let k=i;k<rows.length && rows[k].start<stop;k++) {
        margin(cursor,rows[k].start)
        cursor=rows[k].end
      }
      margin(cursor,stop)
    }
    // Apply the quick-replay threshold to continuous uncovered time. Whole
    // candidates keep their own buttons even when a margin touches them.
    const gaps=[]
    for (let first=0;first<spans.length;) {
      let last=first
      while (last+1<spans.length && spans[last+1].start===spans[last].end) last++
      const showMargins=spans[last].end-spans[first].start>=8000
      for (let k=first;k<=last;k++) if (!spans[k].rest || showMargins) gaps.push(spans[k])
      first=last+1
    }
    return gaps
  }

  // Use one instant both for testing the interval and for the user's
  // proposed cut. A skipped rally is still activity. A walk or replay
  // alone is not a reason to start offering game boundaries.
  function breakBefore(row,skipped,rows,gaps,walks,skippedPlay=false) {
    const played = skippedPlay || (skipped && !skipped.repeatOf && !skipped.walk)
    if (row.id || (!played && !rows.some(r=>r.choice!=='replay'))) return null
    const end = Math.max(rows.at(-1)?.end ?? 0, skipped?.end ?? 0,
      gaps.findLast(g=>g.end<=row.start)?.end ?? 0,
      walks.findLast(g=>g.end<=row.start)?.end ?? 0)
    return end > 0 && row.start - end >= 60000 ? end : null
  }

  function canJoin(row,next) {
    return !!(row && next && !row.id && !next.id && !row.repeatOf && !next.repeatOf &&
      !row.walk && !next.walk && row.end<=next.start && row.joinEnd===next.end)
  }

  // Use raw scan results, before walks and replays are filtered out. Never
  // jump over an uncertain earlier activity to propose a more regular group.
  function openingAfter(found,end) {
    if (!Number.isSafeInteger(end) || end<=0) return null
    const first = found.findIndex(row=>row.end>end)
    if (first<0 || first+3>found.length || found[first].start-end<60000) return null
    for (let i=first;i<first+3;i++) {
      const row=found[i], duration=row.end-row.start
      if (row.id || row.walk || row.repeatOf || row.splitAt || row.joinEnd || gaps.has(row) ||
          duration<1000 || duration>30000) return null
      if (i>first) {
        const pause=row.start-found[i-1].end
        if (pause<1000 || pause>=60000) return null
      }
    }
    const {start,end:stop}=found[first]
    return {start,end:stop}
  }

  globalThis.RallyMotion = Object.freeze({scan, scanWindow, scanAll, reviewQueue, canJoin, court, reportGaps, breakBefore, openingAfter, atFrame})
})()
