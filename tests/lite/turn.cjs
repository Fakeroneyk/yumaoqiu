// TEST-273. Deterministic motion samples for BUG-423. The H.264 path runs in walk.cjs.
'use strict'
const assert = require('node:assert/strict')
require('../../components/rl_lite/motion.js')

async function scan(offset, stride, steps, returning) {
  const width = 96, height = 54
  const duration = offset + 15
  class Source extends EventTarget {
    videoWidth = width
    duration = duration
    time = 0
    set src(url) { this.dispatchEvent(new Event('loadeddata')) }
    set currentTime(t) { this.time=t; this.dispatchEvent(new Event('seeked')) }
    removeAttribute() {}
    load() {}
  }
  const ctx = {
    drawImage(source) { this.time=source.time },
    getImageData() {
      const tick = Math.round(2 * (this.time - offset - 1))
      const position = returning ? steps - Math.abs(tick - steps) : Math.min(steps,tick)
      const left = 8 + Math.max(0,position) * stride
      const data = new Uint8ClampedArray(width*height*4).fill(60)
      for (let y=20; y<34; y++) {
        const start=(width*y+left)*4
        data.fill(230,start,start+8*4)
      }
      return {data}
    }
  }
  globalThis.document = {createElement:tag=>tag==='video' ? new Source() : {getContext:()=>ctx}}
  const rows = await RallyMotion.scanAll('blob:turn',{endMs:duration*1000})
  assert.equal(rows.length,1)
  const [row] = rows
  assert(row.start <= (offset+1)*1000)
  assert(row.end >= (offset+1)*1000 + steps*(returning ? 1000 : 500))
  return !!row.walk
}

async function run() {
  let turns=0, straight=0
  for (const offset of [0,115]) for (const speed of [2,3,4]) {
    for (let steps=6; steps<=10; steps++) {
      assert.equal(await scan(offset,speed,steps,true),false,[offset,speed,steps].join('/'))
      turns++
    }
    assert.equal(await scan(offset,speed,12,false),true)
    straight++
  }
  console.log('PASS single and multi-window returns',turns,'steady controls',straight)
}
run().catch(e=>{console.error(e);process.exitCode=1})
