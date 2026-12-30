// Local visual change suggestions only. Never infer a score or a rally boundary.
;(() => {
  'use strict'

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

  function change(a, b) {
    // Discount changes in overall brightness and contrast, without amplifying noise.
    const scale = Math.max(8, a.contrast, b.contrast)
    let hits = 0
    for (let i = 0; i < a.light.length; i++) {
      const x = (a.light[i] - a.mean) * b.contrast
      const y = (b.light[i] - b.mean) * a.contrast
      if (Math.abs(x - y) > 18 * scale ||
          (Math.min(a.contrast, b.contrast) < 8 &&
           Math.abs(a.light[i] - a.mean - b.light[i] + b.mean) > 24)) hits++
    }
    return hits / a.light.length
  }

  function segments(samples, startMs, limit, all) {
    const spans = []
    let run = null, floor = startMs
    function finish(ceiling) {
      // A lone difference can be a cut between two still scenes.
      if (run && run.hits >= 2) {
        spans.push({start:Math.max(floor, run.first - 400),
          end:Math.min(ceiling, run.last + 600), peak:run.peak})
      }
      run = null
    }
    for (const {time, previous, amount} of samples) {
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
      if (!run) run = {first:previous, peak:0, hits:0}
      run.last = time
      run.peak = Math.max(run.peak, amount)
      run.hits++
    }
    finish(limit)
    const ordered = all ? spans : spans.sort((a,b) => b.peak - a.peak)
      .slice(0,12).sort((a,b) => a.start - b.start)
    return ordered.map(({start,end}) => ({start,end}))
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

  async function scanWindow(url, {signal, onProgress = () => {}, startMs = 0, endMs, previousWindow, area = null} = {}, all = false) {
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
      const count = Math.min(240, Math.ceil(duration / 500))
      const samples = []
      // The reference frame must be inside the same window as the samples.
      if (startMs) await wait('seeked', () => { video.currentTime = startMs / 1000 })
      function read(time) {
        if (area && (area.url !== url || video.videoWidth !== area.width ||
            video.videoHeight !== area.height || !sameView(area.reference,frame(ctx,video)))) {
          const error = new Error('场地画面变化较大')
          error.name = 'CourtChanged'
          error.time = time
          throw error
        }
        return frame(ctx, video, area)
      }
      const first = read(startMs)
      let prior = first, previous = startMs
      for (let i = 1; i < count; i++) {
        if (performance.now() >= deadline) throw new Error('查找超时，可继续手动标记。')
        const time = startMs + sampleTime(i, count, duration)
        await wait('seeked', () => { video.currentTime = time / 1000 })
        const next = read(time)
        const amount = change(prior, next)
        const link = (i <= 3 || i >= count - 3) && canLink(prior, next, amount)
        samples.push({time, previous, amount, link})
        prior = next
        previous = time
        onProgress(i / count)
      }
      onProgress(1)
      if (signal?.aborted) throw new DOMException('已停止查找', 'AbortError')
      const rows = segments(samples, startMs, limit, all)
      const last = rows.at(-1)
      // Keep only the unjoined local candidate and a single edge feature. No
      // reference to older windows, the player, the source file, or its canvas.
      const tail = last && last.end >= limit - 1500 ? {
        url, limit, row:last, frame:prior, area,
        moving:last.end === limit && last.start > startMs && active(samples.slice(-3))
      } : null
      const edge = previousWindow?.url === url && previousWindow.limit === startMs && previousWindow.area === area
        ? previousWindow : null
      const joined = !!(edge?.moving && rows[0]?.start === startMs &&
        active(samples.slice(0,3)) && canLink(edge.frame, first))
      return {rows, tail, preceding:edge?.row, joined, limit}
    } finally {
      video.removeAttribute('src')
      video.load()
    }
  }

  async function scan(url, options) {
    return (await scanWindow(url, options)).rows
  }

  async function scanAll(url, {endMs, signal, onProgress = () => {}, area = null} = {}) {
    if (!Number.isSafeInteger(endMs) || endMs < 1 || endMs >= 360000000) {
      throw new Error('录像时长无效。')
    }
    const found = []
    let previousWindow = null
    // Use every detected interval, including lower peaks omitted by quick search.
    for (let startMs = 0; startMs < endMs; startMs += 120000) {
      const stop = Math.min(startMs + 120000, endMs)
      const page = await scanWindow(url, {
        signal, startMs, endMs:stop, previousWindow, area,
        onProgress:fraction => onProgress((startMs + fraction * (stop - startMs)) / endMs)
      }, true)
      if (page.limit !== stop) throw new Error('录像未读到指定终点。')
      if (page.joined) {
        const left = found.pop()
        found.push({start:left.start, end:page.rows[0].end})
      }
      found.push(...page.rows.slice(page.joined ? 1 : 0))
      previousWindow = page.tail
    }
    if (signal?.aborted) throw new DOMException('已停止查找', 'AbortError')
    return found
  }

  // Both lists are time ordered. A partial overlap invalidates the entire
  // suggestion, including any portion continued from the previous window.
  function reviewQueue(found, rows) {
    const queue = rows.filter(r => r.choice === 'pending')
    let i = 0
    for (const part of found) {
      while (i < rows.length && rows[i].end <= part.start) i++
      if (i === rows.length || rows[i].start >= part.end) queue.push(part)
    }
    return queue.sort((a,b) => a.start - b.start)
  }

  globalThis.RallyMotion = Object.freeze({scan, scanWindow, scanAll, reviewQueue, court})
})()
