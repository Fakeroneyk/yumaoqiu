// High-contrast scoreboard crops and display-order readings. No team assignment.
;(() => {
  'use strict'

  function runs(length, occupied) {
    const parts = []
    for (let i = 0; i < length;) {
      if (!occupied(i)) { i++; continue }
      const start = i++
      while (i < length && occupied(i)) i++
      parts.push([start, i])
    }
    return parts
  }

  // The frame must have a plain margin. Use its corner to choose the polarity.
  function contrast({data, width, height}) {
    const light = new Uint8Array(width * height)
    let lo = 255, hi = 0
    for (let i = 0; i < light.length; i++) {
      const p = i * 4
      if (data[p + 3] !== 255) return null
      const level = (data[p] + 2 * data[p + 1] + data[p + 2]) >> 2
      light[i] = level
      lo = Math.min(lo,level)
      hi = Math.max(hi,level)
    }
    const range = hi - lo
    if (range < 90) return null
    const dark = light[0] > lo + range / 2
    for (let i = 0; i < light.length; i++) {
      light[i] = 255 * (dark ? hi - light[i] : light[i] - lo) / range
    }
    return {light,width,height}
  }

  function split({light,width,height},threshold) {
    const active = new Uint8Array(width)
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        if (light[y * width + x] < threshold) continue
        if (!x || !y || x === width - 1 || y === height - 1) return []
        active[x] = 1
      }
    }
    const columns = runs(width,x => active[x])
    if (columns.length > 5) return []
    return columns.map(([left,right]) => {
      const lines = runs(height,y => {
        for (let x = left; x < right; x++) if (light[y * width + x] >= threshold) return true
        return false
      })
      const top = lines[0][0], bottom = lines.at(-1)[1]
      return {left,top,right,bottom,w:right-left,h:bottom-top,lines}
    })
  }

  // Sample at cell centers, retaining edge intensity to soften raster rounding.
  function shape({light,width},{left,top,w,h}) {
    const cells = []
    for (let y = 0; y < 18; y++) {
      const row = (top + Math.floor((y + .5) * h / 18)) * width
      for (let x = 0; x < 12; x++) {
        cells.push(light[row + left + Math.floor((x + .5) * w / 12)] / 255)
      }
    }
    return {cells,ratio:w/h}
  }

  function alphabet() {
    const canvas = document.createElement('canvas')
    canvas.width = 80
    canvas.height = 80
    const ctx = canvas.getContext('2d',{willReadFrequently:true})
    // Confusable letters can veto a score, but can never supply its digits.
    const chars = '0123456789BSZO'
    const letters = Array.from(chars,() => [])
    for (const px of [18,24,36,60]) {
      ctx.font = 'bold ' + px + 'px "Segoe UI"'
      for (let digit = 0; digit < chars.length; digit++) {
        ctx.fillStyle = 'black'
        ctx.fillRect(0,0,80,80)
        ctx.fillStyle = 'white'
        ctx.fillText(chars[digit],8,64)
        const sample = contrast(ctx.getImageData(0,0,80,80))
        const boxes = split(sample,128)
        if (boxes.length === 1) letters[digit].push(shape(sample,boxes[0]))
      }
    }
    return letters
  }

  // A covered digit can still resemble its template on average. Reject broken
  // loops by counting enclosed background regions in the original raster.
  function holes({light,width},{left,top,w,h},threshold) {
    const stride = w + 2
    const ink = new Uint8Array(stride * (h+2))
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        ink[(y+1)*stride + x+1] = light[(top+y)*width + left+x] >= threshold
      }
    }
    let regions = 0
    const pending = []
    function visit(i) {
      if (ink[i] !== 0) return
      ink[i] = 1
      pending.push(i)
    }
    for (let i = 0; i < ink.length; i++) {
      if (ink[i]) continue
      regions++
      visit(i)
      while (pending.length) {
        const j = pending.pop()
        visit(j-stride)
        visit(j+stride)
        if (j % stride) visit(j-1)
        if ((j+1) % stride) visit(j+1)
      }
    }
    return regions - 1
  }

  let templates
  function digit(image,box,threshold) {
    const {cells,ratio} = shape(image,box)
    templates ??= alphabet()
    let best = Infinity, second = Infinity, value = null
    for (let i = 0; i < templates.length; i++) {
      let distance = Infinity
      for (const candidate of templates[i]) {
        let sum = 0
        for (let j = 0; j < cells.length; j++) sum += Math.abs(cells[j] - candidate.cells[j])
        distance = Math.min(distance,sum / cells.length + .45 * Math.abs(ratio - candidate.ratio))
      }
      if (distance < best) {
        second = best
        best = distance
        value = i
      } else second = Math.min(second,distance)
    }
    if (value >= 10 || best > .18 || second - best < .035) return null
    if ([0,6,8,9].includes(value) && holes(image,box,threshold) !== (value === 8 ? 2 : 1)) return null
    return value
  }

  function score(image,threshold) {
    const boxes = split(image,threshold)
    if (boxes.length < 3) return null
    const i = boxes.findIndex(b => b.lines.length === 2)
    if (i < 1 || i > 2 || boxes.length - i < 2 || boxes.length - i > 3) return null
    const colon = boxes[i]
    const [upper,lower] = colon.lines
    const h = Math.max(...boxes.map(b => b.h))
    if (h < 11 || colon.w > .38 * h || colon.h < .4 * h || colon.h > .96 * h ||
        lower[0] - upper[1] < .12 * h ||
        colon.lines.some(([a,b]) => b-a < .08 * h || b-a > .35 * h)) return null
    const sides = [0,0]
    for (let j = 0; j < boxes.length; j++) {
      if (j === i) continue
      const box = boxes[j]
      if (box.lines.length !== 1 || box.h < .83 * h || box.w > .95 * h ||
          Math.abs(box.bottom - boxes[0].bottom) > .15 * h ||
          colon.top < box.top - 1 || colon.bottom > box.bottom + 1) return null
      const n = digit(image,box,threshold)
      if (n === null) return null
      const side = j < i ? 0 : 1
      sides[side] = sides[side] * 10 + n
      if (sides[side] > 30) return null
    }
    return sides
  }

  function read(input) {
    if (!(input instanceof ImageData) || !(input.data instanceof Uint8ClampedArray) ||
        input.width > 960 || input.height > 360 || input.data.length !== input.width * input.height * 4) return null
    const image = contrast(input)
    if (!image) return null
    let found = null
    for (const threshold of [128,160,108]) {
      const result = score(image,threshold)
      if (!result) continue
      if (found && (result[0] !== found[0] || result[1] !== found[1])) return null
      found = result
    }
    return found
  }

  const valid=s=>Array.isArray(s) && s.length===2 &&
    s.every(n=>Number.isInteger(n) && n>=0 && n<=30)
  const same=(a,b)=>a[0]===b[0] && a[1]===b[1]
  const terminal=([a,b])=>Math.max(a,b)>=30 || (Math.max(a,b)>=21 && Math.abs(a-b)>=2)

  // Retain the seven original probes. Long rallies already have a separate
  // interior sweep for splits. Fill that gap here only for shorter rallies.
  function pointTimes(start,end,stop) {
    if (![start,end,stop].every(Number.isSafeInteger) || start<0 ||
        end-start<1200 || end-start>120000 || stop-end<1080) return []
    const tail=Math.min(end+1750,stop-80)
    const last=Math.min(end+2800,stop-80)
    const times=new Set([start+80,start+330,start+580,Math.floor((start+end)/2),
      tail-700,tail-350,tail,last-1000,last])
    if (end-start<6000) {
      for (let ms=start+930;ms<end;ms+=350) times.add(ms)
    }
    for (let ms=end;ms<last;ms+=350) times.add(ms)
    return [...times].sort((a,b)=>a-b)
  }

  function continuous(frame,prior) {
    const {ms,stamp,score}=frame
    return valid(score) && Number.isSafeInteger(ms) && Number.isSafeInteger(stamp) &&
      (!prior || (ms>=prior.ms && ms-prior.ms<=500 && stamp>=prior.stamp &&
        (ms!==prior.ms || stamp===prior.stamp)))
  }

  // Compare only the first stable score with the ledger, in team order.
  // Later samples can disprove that reading but cannot extend its hold.
  function scoreDifference(frames,expected,left,start,end) {
    if (!valid(expected) || terminal(expected) || typeof left!=='boolean' ||
        !Number.isSafeInteger(start) || !Number.isSafeInteger(end) ||
        start<0 || end<=start || frames[0]?.ms!==start+80) return null
    const first=frames[0]
    let prior=null, count=0, stable=false
    for (const frame of frames) {
      if (!continuous(frame,prior) || frame.stamp<start*1000-1 || frame.stamp>frame.ms*1000+1) return null
      const [a,b]=frame.score
      if (Math.max(a,b)>21 && Math.abs(a-b)>2) return null
      if (prior && !same(frame.score,prior.score)) {
        const [x,y]=prior.score
        if (!stable || frame.stamp===prior.stamp || terminal(prior.score) ||
            !((a===x+1 && b===y) || (a===x && b===y+1))) return null
      }
      if (!stable && frame.ms<end && frame.stamp!==prior?.stamp) {
        count++
        stable=count>=3 && frame.ms-first.ms>=1000 && frame.stamp-first.stamp>=1000000
      }
      prior=frame
    }
    if (!stable) return null
    const shown=left?first.score.slice():first.score.slice().reverse()
    if (same(shown,expected)) return null
    return {shown,delta:shown.map((n,i)=>n-expected[i])}
  }

  // A score may change before the midpoint or during the delayed probes.
  // A repeated video frame is only one observation, even across two decoders.
  function pointSide(frames,expected) {
    if (!valid(expected) || terminal(expected) || !frames.length) return -1
    let first=null, prior=null, changed=null, side=-1, count=0
    for (const frame of frames) {
      const {ms,stamp,score}=frame
      if (!continuous(frame,prior)) return -1
      if (!same(score,changed?.score ?? expected)) {
        if (changed || count<3 || prior.ms-first.ms<500 || stamp===prior.stamp) return -1
        const a=score[0]-expected[0], b=score[1]-expected[1]
        if (!((a===1 && b===0) || (a===0 && b===1))) return -1
        side=a===1?0:1
        changed=frame
        count=0
      }
      if (stamp!==prior?.stamp) count++
      first??=frame
      prior=frame
    }
    return changed && count>=3 && prior.ms-changed.ms>=1000 &&
      prior.stamp-changed.stamp>=1000000 ? side : -1
  }

  // Check the whole sampled sequence in display order. Each plateau needs
  // three independent readings. No team assignment or score is written here.
  function sequence(frames,expected) {
    if (!valid(expected) || !frames.length || frames.length>241) return null
    const runs=[]
    for (let i=0;i<frames.length;i++) {
      const {ms,score}=frames[i]
      if (!valid(score) || !Number.isSafeInteger(ms) || ms<0) return null
      const step=i && ms-frames[i-1].ms
      if (i && (step<425 || step>500)) return null
      if (!i) {
        if (score[0]!==expected[0] || score[1]!==expected[1]) return null
        runs.push(0)
        continue
      }
      const [a,b]=frames[i-1].score
      if (a===score[0] && b===score[1]) continue
      if (i-runs.at(-1)<3 || terminal(frames[i-1].score)) return null
      if (!((score[0]===a+1 && score[1]===b) || (score[0]===a && score[1]===b+1))) return null
      runs.push(i)
    }
    if (frames.length-runs.at(-1)<3) return null
    if (runs.length<3) return {runs}

    // Look just after the first change. Prefer a sustained lull between
    // the updates. If none stands out, show the update itself for review.
    const first=runs[1], second=runs[2]
    let index=first, lowest=Infinity
    const prior=frames.slice(Math.max(1,first-6),first).map(f=>f.motion).sort((a,b)=>a-b)
    const base=prior[Math.floor(prior.length/2)]
    for (let i=first+1;i<second-1 && frames[i].ms-frames[first].ms<=3500;i++) {
      const motion=Math.max(frames[i].motion,frames[i+1].motion)
      if (base>=6 && motion<=base*.5 && motion<lowest) {
        index=i
        lowest=motion
      }
    }
    return {runs,index}
  }

  globalThis.RallyDigits = Object.freeze({read,sequence,pointTimes,pointSide,scoreDifference})
})()
