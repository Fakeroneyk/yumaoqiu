// TEST-325. Only the six previously approved EXP-028 development excerpts.
// Observe real poses for pointing. Never inject a pose or retain a frame,
// a person identifier, coordinates or per-clip results.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const {inputs}=require('../../experiments/exp028/profile.cjs')

function observe() {
  window.Worker=class extends Worker {
    constructor(...args) {
      super(...args)
      this.addEventListener('message',({data})=>{
        if(!data.poses) return
        const video=document.getElementById('video'),aspect=video.videoWidth/video.videoHeight
        const candidates=RallyFocus.merge(RallyFocus.describe(data.poses,aspect),
          RallyFocus.describe(data.zoom||[],aspect),aspect)
        window.observation={ms:data.ms,candidates}
      })
    }
  }
}

async function check(offset) {
  const $=id=>document.getElementById(id)
  const v=$('video'),canvas=$('overlay'),hud=$('lossHud'),option=$('pauseOnLoss')
  const ok=value=>{if(!value) throw Error('player invariant')}
  const tick=()=>new Promise(requestAnimationFrame)
  async function until(condition) {
    const start=performance.now()
    while(!condition()) {
      if(performance.now()-start>10000) throw Error('timeout')
      await tick()
    }
  }
  const stats={selected:0,stops:0,near:0,crossing:0,cut:0,timeout:0,
    steps:0,atStop:0,afterStep:0,reselected:0,readings:0,resumed:0}
  // The largest unambiguous candidate is just a test target. It need not
  // correspond to the original player, especially after an overlap.
  function pick() {
    const seen=window.observation
    if(!seen || seen.ms!==Number(canvas.dataset.poseMs) || canvas.hasAttribute('aria-busy')) return
    const w=v.videoWidth,h=v.videoHeight
    const list=seen.candidates.filter(p=>RallyFocus.pick(seen.candidates,{x:p.x,y:p.y},w/h).player===p)
    const p=list.sort((a,b)=>b.size-a.size)[0]
    if(!p) return
    const rect=canvas.getBoundingClientRect(),scale=Math.min(rect.width/w,rect.height/h)
    canvas.dispatchEvent(new MouseEvent('click',{bubbles:true,
      clientX:rect.left+rect.width/2+(p.x-.5)*scale*w,clientY:rect.top+rect.height/2+(p.y-.5)*scale*h}))
  }
  if(!option.checked) option.click()
  ok(option.checked && hud.hidden && $('badge').hidden && v.paused)
  if(offset) {
    v.currentTime=offset
    await until(()=>!v.seeking && Math.abs(Number(canvas.dataset.poseMs)-offset*1000)<70)
  }
  let pauses=0
  const paused=()=>{pauses++}
  v.addEventListener('pause',paused)
  try {
    $('play').click()
    await until(()=>!v.paused)
    let attempted=-1
    await until(()=>{
      if(v.paused || v.currentTime>=offset+6) return true
      if(!$('badge').hidden) stats.selected=1
      if(!stats.selected && v.currentTime-attempted>.25) {
        attempted=v.currentTime
        pick()
        if(!$('badge').hidden) stats.selected=1
      }
      return false
    })
    if(!v.paused) {
      ok(hud.hidden && pauses===0)
      return stats
    }
    await until(()=>pauses>0)
    const t=v.currentTime,rate=v.playbackRate
    ok(stats.selected && pauses===1 && !hud.hidden && $('badge').hidden && $('release').disabled)
    ok(!/\d/.test($('metrics').textContent) && !v.seeking && rate===1)
    stats.stops=1
    const message=hud.textContent
    if(message.includes('靠得太近')) stats.near++
    else if(message.includes('交叉')) stats.crossing++
    else if(message.includes('镜头')) stats.cut++
    else stats.timeout++
    await new Promise(r=>setTimeout(r,180))
    ok(v.paused && Math.abs(v.currentTime-t)<.01 && !hud.hidden && pauses===1)
    for(let i=0;i<=4;i++) {
      if(i) {
        const before=Number(canvas.dataset.poseFrames)
        $('forward').click()
        await until(()=>!v.seeking && Number(canvas.dataset.poseFrames)>before &&
          Math.abs(Number(canvas.dataset.poseMs)/1000-v.currentTime)<.06)
        ok(hud.hidden)
        stats.steps++
      }
      pick()
      await until(()=>!canvas.hasAttribute('aria-busy'))
      if(!$('badge').hidden) {
        ok(hud.hidden && v.paused && v.playbackRate===rate)
        stats.reselected=1
        if(i) stats.afterStep++
        else stats.atStop++
        stats.readings=Number(/\d/.test($('metrics').textContent))
        break
      }
    }
    // Limit to one interruption per excerpt, then verify ordinary playback.
    option.click()
    ok(!option.checked && v.paused)
    const from=v.currentTime
    $('play').click()
    await until(()=>v.currentTime>from+.6)
    ok(!v.paused && hud.hidden && pauses===1 && v.playbackRate===rate)
    stats.resumed++
    return stats
  } finally {
    v.removeEventListener('pause',paused)
    v.pause()
  }
}

async function run() {
  const url=pathToFileURL(path.resolve(process.argv[2])).href
  assert(process.argv[3] && (process.argv.length===4 ||
    (process.argv.length===5 && process.argv[4]==='--middle')))
  const offset=process.argv[4]?30:0
  const lab=path.resolve(__dirname,'../../.local')
  assert.equal(require('node:fs').realpathSync.native(lab),lab)
  const clips=inputs(lab,process.argv[3])
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page=await browser.newPage({offline:true,serviceWorkers:'block',acceptDownloads:false,
      viewport:{width:1440,height:900}})
    let errors=0,external=0
    page.on('pageerror',()=>errors++)
    page.on('websocket',()=>external++)
    await page.route('**/*',route=>{
      const u=route.request().url()
      if(u===url || /^(data|blob):/.test(u)) return route.continue()
      external++
      return route.abort()
    })
    await page.addInitScript(observe)
    await page.goto(url)
    await page.waitForFunction(()=>document.querySelector('#poseState').dataset.state==='ready')
    assert.equal(await page.locator('#pauseOnLoss').isChecked(),false)
    const total={}
    for(const clip of clips) {
      await page.locator('#file').setInputFiles(clip.file)
      await page.waitForFunction(()=>document.querySelector('#video').readyState>=2 &&
        Number(document.querySelector('#overlay').dataset.poseFrames)>0)
      const counts=await page.evaluate(check,offset)
      for(const [k,v] of Object.entries(counts)) total[k]=(total[k]||0)+v
    }
    console.log('reselect',JSON.stringify(total),'errors',errors,'external',external)
    assert.equal(errors+external,0)
    assert(total.stops>0 && total.reselected>0)
    assert.equal(total.stops,total.resumed)
  } finally {await browser.close()}
}
run().catch(e=>{console.error('reselect failed',e.name,e.code??'',
  e.stack?.match(/reselect\.cjs:(\d+)/)?.[1],e.stack?.match(/at check .*:(\d+):\d+\)/)?.[1]??'')
  process.exitCode=1})
