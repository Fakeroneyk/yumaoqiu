// Local visual change suggestions only. Never infer a score or a rally boundary.
;(() => {
  'use strict'

  function frame(ctx, video) {
    ctx.drawImage(video, 0, 0, 96, 54)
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

  function segments(samples, startMs, limit) {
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
    return spans.sort((a,b) => b.peak - a.peak)
      .slice(0,12).sort((a,b) => a.start - b.start).map(({start,end}) => ({start,end}))
  }

  async function scan(url, {signal, onProgress = () => {}, startMs = 0, endMs} = {}) {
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
      let prior = frame(ctx, video), previous = startMs
      for (let i = 1; i < count; i++) {
        if (performance.now() >= deadline) throw new Error('查找超时，可继续手动标记。')
        const time = startMs + Math.floor(i * duration / count)
        await wait('seeked', () => { video.currentTime = time / 1000 })
        const next = frame(ctx, video)
        samples.push({time, previous, amount:change(prior, next)})
        prior = next
        previous = time
        onProgress(i / count)
      }
      onProgress(1)
      if (signal?.aborted) throw new DOMException('已停止查找', 'AbortError')
      return segments(samples, startMs, limit)
    } finally {
      video.removeAttribute('src')
      video.load()
    }
  }

  globalThis.RallyMotion = Object.freeze({scan})
})()
