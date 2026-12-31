// TEST-343. Only the six hash-checked local development excerpts. No model
// substitution, screenshots, notes, persistent storage or per-video output.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path'),fs=require('node:fs')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const {inputs}=require('../../experiments/exp028/profile.cjs')

function observe() {
  const state=window.fullProbe={table:null,latest:null}
  window.Worker=class extends Worker {
    constructor(...args) {
      super(...args)
      this.addEventListener('message',({data:d})=>{
        if(d instanceof Float64Array) state.table=d
        if(!d?.poses || d.refine) return
        const v=document.getElementById('video'),ar=v.videoWidth/v.videoHeight
        if(!Number.isFinite(ar) || !ar) return
        const people=RallyFocus.merge(RallyFocus.describe(d.poses,ar),RallyFocus.describe(d.zoom||[],ar),ar)
        const p=people.filter(q=>RallyFocus.pick(people,q,ar).player===q).sort((a,b)=>b.size-a.size)[0]
        // Keep only the latest click target in the page, never export it.
        state.latest=p?{ms:d.ms,x:p.x,y:p.y,count:people.length}:null
      })
    }
  }
}

async function exercise() {
  const $=id=>document.getElementById(id),v=$('video'),c=$('overlay'),s=$('frameStatus')
  const probe=window.fullProbe,counts={clips:1,liveClicks:0,liveSamples:0,liveMeasured:0,
    hiddenClears:0,lossCleared:0,steps:0,stillClicks:0,selected:0,measured:0,refined:0,fields:0,
    collapses:0,toggles:0}
  const check=(ok,tag)=>{if(!ok)throw Error(tag)}
  const tick=()=>new Promise(requestAnimationFrame)
  const started=performance.now()
  async function wait(test,tag) {
    const until=Math.min(started+22000,performance.now()+7000)
    while(!test()) {check(performance.now()<until,tag);await tick()}
  }
  const stamp=()=>{
    const frame=new VideoFrame(v)
    try{return frame.timestamp}finally{frame.close()}
  }
  const ready=()=>!v.seeking && v.paused && s.dataset.state==='ready'
  const at=i=>ready() && +s.dataset.index===i
  const values=()=>['fullElbow','fullKnee','fullSpread'].map(id=>$(id).textContent)
  const clear=()=>$('badge').hidden && values().every(x=>x==='—')
  function compare(paused) {
    const full=values(),source=$('fullSource').textContent
    const measured=full.some(x=>x!=='—')
    if($('badge').hidden) check(!measured,'residue')
    if(measured || (paused && !$('badge').hidden)) {
      const original=[...$('metrics').querySelectorAll('b')].map(n=>n.textContent)
      check(original.length===3 && full.every((x,i)=>x===original[i]),'readings')
      check($('fullSide').value===$('side').value,'hand')
      check(paused?/暂停|局部复查/.test(source):source.includes('实时'),'source')
      counts.fields+=3
      if(paused && source.includes('局部复查')) counts.refined++
    }
    return measured
  }
  function pick() {
    const p=probe.latest
    if(!p || p.ms!==+c.dataset.poseMs || p.count!==+$('playerCount').textContent ||
      c.hasAttribute('aria-busy')) return false
    const r=c.getBoundingClientRect(),k=Math.min(r.width/v.videoWidth,r.height/v.videoHeight)
    c.dispatchEvent(new MouseEvent('click',{bubbles:true,
      clientX:r.left+r.width/2+(p.x-.5)*k*v.videoWidth,
      clientY:r.top+r.height/2+(p.y-.5)*k*v.videoHeight}))
    return true
  }
  async function step(delta,select) {
    const i=+s.dataset.index+delta,before=+c.dataset.poseFrames
    const button=$(delta===1?'frameNext':'framePrev')
    check(ready() && !button.disabled,'disabled')
    button.click()
    check(clear() && $('hud').hidden,'stale')
    await wait(()=>at(i),'step')
    const pts=stamp()
    check(Math.abs(pts-probe.table[i])<=2 && clear(),'frame')
    counts.steps++
    if(!select) return
    await wait(()=>+c.dataset.poseFrames>before && Math.abs(+c.dataset.poseMs-pts/1000)<2,'pose')
    if(!pick()) return
    counts.stillClicks++
    await wait(()=>!c.hasAttribute('aria-busy') && !$('metrics').hasAttribute('aria-busy'),'busy')
    check(at(i) && stamp()===pts,'position')
    if(!$('badge').hidden) counts.selected++
    if(compare(true)) counts.measured++
  }
  check(at(0) && clear() && document.fullscreenElement===$('deck') && !$('fullBar').hidden &&
    !$('fullReadings').hidden && !$('events').childElementCount,'initial')
  $('play').click()
  await wait(()=>!v.paused,'play')
  let last=-1,attempt=-1,visible=false,locked=false,collapsed=false
  while(v.currentTime<3) {
    await tick()
    check(!v.paused && performance.now()-started<10000,'playback')
    const t=v.currentTime
    if(t-last<.05) continue
    last=t
    if(!collapsed && t>=1) {
      $('fullToggle').click()
      check($('fullReadings').hidden && $('fullToggle').getAttribute('aria-expanded')==='false','collapse')
      collapsed=true
    }
    if(collapsed && !counts.collapses && t>=1.5) {
      $('fullToggle').click()
      check(!$('fullReadings').hidden && $('fullToggle').getAttribute('aria-expanded')==='true','expand')
      counts.collapses++
    }
    if(visible && $('badge').hidden) {
      check(clear(),'hidden')
      counts.hiddenClears++
    }
    if(locked && $('release').disabled) {
      check(clear(),'loss')
      counts.lossCleared++
    }
    if($('release').disabled && t-attempt>.45 && pick()) {
      counts.liveClicks++
      attempt=t
    }
    visible=!$('badge').hidden
    locked=!$('release').disabled
    if(!$('fullReadings').hidden) {
      counts.liveSamples++
      if(compare(false)) counts.liveMeasured++
    }
  }
  $('play').click()
  await wait(ready,'pause')
  await step(1,true)
  await step(-1,false)
  for(const key of ['Bones','Trail','Speed','Analysis']) {
    const original=$(key.toLowerCase()),button=$('full'+key)
    for(const on of [false,true]) {
      button.click()
      check(original.checked===on && button.getAttribute('aria-pressed')===String(on),'layer')
      counts.toggles++
    }
  }
  v.currentTime=(probe.table[1889]+100)/1e6
  await wait(()=>at(1889),'jump')
  await step(1,true)
  check(document.fullscreenElement===$('deck') && v.paused,'fullscreen')
  return counts
}

async function run() {
  assert.equal(process.argv.length,4)
  assert.equal(process.argv[3],'run-g20awm0j')
  const lab=path.resolve(__dirname,'../../.local')
  assert.equal(fs.realpathSync.native(lab),lab)
  const clips=inputs(lab,process.argv[3])
  const url=pathToFileURL(path.resolve(process.argv[2])).href
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page=await browser.newPage({serviceWorkers:'block',offline:true,acceptDownloads:false,
      viewport:{width:1440,height:900}})
    const totals={external:0,errors:0,switches:0,switchesWithSelection:0,exits:0}
    await page.route('**/*',route=>{
      const u=route.request().url()
      if(u===url || /^(blob|data):/.test(u)) return route.continue()
      totals.external++
      return route.abort()
    })
    page.on('websocket',()=>totals.external++)
    page.on('pageerror',()=>totals.errors++)
    await page.addInitScript(observe)
    await page.goto(url)
    await page.waitForFunction(()=>document.getElementById('poseState').dataset.state==='ready')
    for(const [i,clip] of clips.entries()) {
      if(i && await page.locator('#badge').isVisible()) totals.switchesWithSelection++
      await page.evaluate(()=>{window.fullProbe.table=window.fullProbe.latest=null})
      await page.locator('#file').setInputFiles(clip.file)
      await page.waitForFunction(()=>!!window.fullProbe.table &&
        document.getElementById('frameStatus').dataset.state==='ready')
      if(i) totals.switches++
      if(i%3===0) await page.locator('#full').click()
      await page.waitForFunction(()=>document.fullscreenElement===document.getElementById('deck') &&
        !document.getElementById('fullBar').hidden)
      const stats=await page.evaluate(exercise)
      for(const [k,v] of Object.entries(stats)) totals[k]=(totals[k]||0)+v
      if(i%3===2) {
        await page.locator('#full').click()
        await page.waitForFunction(()=>!document.fullscreenElement && document.getElementById('fullBar').hidden)
        totals.exits++
      }
    }
    console.log('fullscreen aggregate',JSON.stringify(totals))
    assert.equal(totals.external+totals.errors,0)
    assert(totals.clips===6 && totals.switches===5 && totals.exits===2 && totals.steps===18 &&
      totals.collapses===6 && totals.toggles===48 && totals.measured>0 && totals.liveMeasured>0)
  } finally {await browser.close()}
}
run().catch(e=>{
  console.error('fullscreen check failed',e.name,e.message?.match(/^page\.evaluate: Error: ([a-z]+)$/)?.[1],
    e.stack?.match(/fullscreen-real\.cjs:(\d+)/)?.[1])
  process.exitCode=1
})
