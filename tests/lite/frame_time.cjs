// TEST-299. Deterministic presentation lag. Real seeking is covered by score_break.cjs.
'use strict'
const assert=require('node:assert/strict')
const test=require('node:test')
require('../../components/rl_lite/motion.js')
const {atFrame}=RallyMotion

async function scenario(pairs,run) {
  const old=globalThis.VideoFrame
  const closed=[]
  let made=0
  globalThis.VideoFrame=class {
    constructor(video) {
      assert.equal(video,'local')
      const [timestamp,duration]=pairs[Math.min(made,pairs.length-1)]
      this.timestamp=timestamp
      this.duration=duration
      this.id=made++
    }
    close() {closed.push(this.id)}
  }
  try {await run()} finally {
    if (old) globalThis.VideoFrame=old
    else delete globalThis.VideoFrame
    assert.deepEqual(closed,Array.from({length:made},(_,i)=>i))
  }
  return made
}

test('hold the selected frame across both crops and close stale images',async()=>{
  const seen=[]
  assert.equal(await scenario([[7000000,41667],[7458333,41667],[7500000,41667]],async()=>{
    await atFrame('local',7500,null,image=>seen.push(image.timestamp))
  }),3)
  assert.deepEqual(seen,[7500000])
  assert.equal(await scenario([[1000000,1000000]],async()=>{
    assert.equal(await atFrame('local',1999,null,f=>f.timestamp),1000000)
  }),1)
  assert.equal(await scenario([[1000001,33333]],async()=>{
    assert.equal(await atFrame('local',1000,null,f=>f.timestamp),1000001)
  }),1)
})

test('stop on stale images, forward jumps, cancellation and read errors',async()=>{
  for (const ts of [7000000,7500002]) {
    const count=await scenario([[ts,41667]],()=>assert.rejects(
      atFrame('local',7500,null,()=>assert.fail('wrong time')),/时间与定位不符/))
    assert.equal(count,8)
  }
  const ac=new AbortController()
  assert.equal(await scenario([[0,500000]],async()=>{
    const pending=atFrame('local',500,ac.signal,()=>assert.fail('cancelled'))
    ac.abort()
    await assert.rejects(pending,{name:'AbortError'})
  }),1)
  assert.equal(await scenario([[0,500000]],()=>assert.rejects(atFrame('local',0,ac.signal,()=>{}),{name:'AbortError'})),0)
  assert.equal(await scenario([[0,500000]],()=>assert.rejects(
    atFrame('local',0,null,()=>{throw Error('decode failed')}),/decode failed/)),1)
})

test('when duration is missing, yield and reacquire before reading',async()=>{
  assert.equal(await scenario([[0,null],[500000,null]],async()=>{
    assert.equal(await atFrame('local',500,null,f=>f.timestamp),500000)
  }),2)
})
