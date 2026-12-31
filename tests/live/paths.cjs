// TEST-329. Replay each exact bitmap, source timestamp and player mask in
// the previous release's shuttle worker. Never export frames or coordinates.
'use strict'
const assert=require('node:assert/strict')
const {createHash}=require('node:crypto')
const fs=require('node:fs')
const path=require('node:path')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const {inputs}=require('../../experiments/exp028/profile.cjs')

function observe(source) {
  const Native=Worker
  const reference=new Native(URL.createObjectURL(new Blob([source],{type:'text/javascript'})))
  const pending=new Map(), issued=[]
  let failures=0
  const counts=()=>({readings:0,runs:0,onlyTwo:0,onlyThree:0,longer:0,longest:0,ms:0})
  const before=counts(),after=counts(),paired={frames:0,both:0,removed:0,added:0,changed:0,shortened:0}
  function pathStats(total) {
    let prior, length=0, start
    function end() {
      if(length) {
        total.runs++
        total[length===2?'onlyTwo':length===3?'onlyThree':'longer']++
        total.longest=Math.max(total.longest,length)
        total.ms+=prior.t-start
      }
      prior=null
      length=0
    }
    function push(row,cut) {
      if(cut) end()
      const {point,trail,speed}=row
      if(!point) {
        if(trail.length || speed!==null) failures++
        return end()
      }
      if(trail.length<2 || point.t!==trail.at(-1).t || !Number.isFinite(speed)) failures++
      const p=trail.at(-2)
      if(!prior || prior.t!==p.t || prior.x!==p.x || prior.y!==p.y) {
        end()
        start=p.t
        length=1
      }
      total.readings++
      length++
      prior=point
    }
    return {push,end}
  }
  const old=pathStats(before),current=pathStats(after)
  let lastEpoch,lastTime
  function receive(side,{data:d}) {
    if(d.ready) return
    const row=pending.get(d.seq)
    if(!row || !d.ball || row[side] || row.ms!==d.ms || row.epoch!==d.epoch) {
      failures++
      return
    }
    row[side]=d.ball
    while(issued[0]?.a && issued[0]?.b) {
      const {a,b,seq,epoch,ms}=issued.shift()
      pending.delete(seq)
      const cut=epoch!==lastEpoch || ms<=lastTime
      old.push(a,cut)
      current.push(b,cut)
      lastEpoch=epoch
      lastTime=ms
      paired.frames++
      if(a.point && b.point) {
        paired.both++
        if(a.speed!==b.speed || a.point.x!==b.point.x || a.point.y!==b.point.y) paired.changed++
        if(b.trail.length<a.trail.length) paired.shortened++
      } else if(a.point) paired.removed++
      else if(b.point) paired.added++
    }
  }
  reference.onerror=()=>failures++
  reference.onmessage=e=>receive('a',e)
  window.Worker=class extends Native {
    postMessage(d,transfer) {
      if(d.kind==='shuttle') {
        this.compare=true
        this.addEventListener('message',e=>receive('b',e))
      }
      if(this.compare) {
        if(d.frame) {
          const {seq,ms,epoch}=d
          const row={seq,ms,epoch}
          issued.push(row)
          pending.set(seq,row)
        }
        // Copy first, then transfer the original to the normal application.
        reference.postMessage(d)
      }
      return super.postMessage(d,transfer)
    }
  }
  window.pathsPending=()=>issued.length
  window.pathResults=()=>{
    old.end()
    current.end()
    return {before,after,paired,failures}
  }
}

async function run() {
  assert.equal(process.argv.length,4)
  const root=path.resolve(__dirname,'../..'), lab=path.join(root,'.local')
  assert.equal(fs.realpathSync.native(lab),lab)
  const clips=inputs(lab,process.argv[3])
  const base='3045e543203408f332aaf54acff86372054256391ed0b9bd5f8061c68702124e'
  const raw=fs.readFileSync(path.join(root,'out/live',base.slice(0,12),'RallyLens.html'))
  assert.equal(createHash('sha256').update(raw).digest('hex'),base)
  const payload=JSON.parse(raw.toString().split('const offline=')[1].split(';')[0])
  const source=[payload.shuttle,payload.worker].map(v=>Buffer.from(v,'base64').toString()).join('\n;')
  const url=pathToFileURL(path.resolve(process.argv[2])).href
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page=await browser.newPage({offline:true,serviceWorkers:'block',acceptDownloads:false})
    let errors=0,seconds=0
    page.on('pageerror',()=>errors++)
    page.on('websocket',()=>errors++)
    await page.route('**/*',route=>{
      const u=route.request().url()
      if(u===url || /^(data|blob):/.test(u)) return route.continue()
      errors++
      return route.abort()
    })
    await page.addInitScript(observe,source)
    await page.goto(url)
    await page.waitForFunction(()=>document.querySelector('#poseState').dataset.state==='ready')
    for(const clip of clips) {
      await page.locator('#file').setInputFiles(clip.file)
      await page.waitForFunction(()=>document.querySelector('video').readyState>=2 &&
        Number(document.querySelector('#overlay').dataset.ballFrames)>0)
      for(const start of [0,30]) {
        const elapsed=await page.locator('#video').evaluate(async(v,start)=>{
          if(start) await new Promise(resolve=>{
            v.addEventListener('seeked',resolve,{once:true})
            v.currentTime=start
          })
          await v.play()
          const t=performance.now()
          while(v.currentTime<start+4 && performance.now()-t<10000) await new Promise(requestAnimationFrame)
          v.pause()
          return v.currentTime-start
        },start)
        assert(elapsed>=4 && elapsed<5)
        seconds+=elapsed
      }
    }
    await page.waitForFunction(()=>window.pathsPending()===0)
    const {before,after,paired,failures}=await page.evaluate(()=>window.pathResults())
    console.log('paired workers',JSON.stringify({before,after,paired,failures,errors,seconds}))
    assert.equal(failures+errors,0)
    assert(paired.frames>500 && before.readings>0 && after.readings>0)
    assert.equal(paired.both+paired.removed,before.readings)
    assert.equal(paired.both+paired.added,after.readings)
  } finally { await browser.close() }
}
run().catch(e=>{
  console.error('paths failed',e.name,e.code??'',e.stack?.match(/paths\.cjs:(\d+)/)?.[1])
  process.exitCode=1
})
