// TEST-341. Local development-only clips. Timings are checked in memory.
// No screenshots, per-clip details, names or notes are exported.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path'),fs=require('node:fs')
const {pathToFileURL}=require('node:url')
const {spawnSync}=require('node:child_process')
const {chromium}=require('playwright')
const {inputs}=require('../../experiments/exp028/profile.cjs')
const root=path.resolve(__dirname,'../..')
function reference(file) {
  const env={...process.env}
  delete env.FFREPORT
  const p=spawnSync(path.join(root,'out/app/ddadca0cf491/core/media/ffprobe.exe'),
    ['-v','error','-select_streams','v:0','-show_packets','-show_entries','packet=pts_time','-of','json',file],
    {env,encoding:'utf8',windowsHide:true,maxBuffer:4*1024*1024,timeout:30000})
  assert.equal(p.status,0)
  return JSON.parse(p.stdout).packets.map(r=>Math.round(Number(r.pts_time)*1e6)).sort((a,b)=>a-b)
}
function observe() {
  window.Worker=class extends Worker {
    constructor(...args) {
      super(...args)
      this.addEventListener('message',({data})=>{
        if(data instanceof Float64Array) window.table=data
        if(!data.poses || data.refine) return
        const v=document.getElementById('video')
        window.players=RallyFocus.describe(data.poses,v.videoWidth/v.videoHeight)
      })
    }
  }
}
async function exercise(pts) {
  const $=id=>document.getElementById(id),v=$('video'),c=$('overlay'),s=$('frameStatus')
  const counts={times:pts.length,steps:0,marks:0,attempted:0,selected:0,measured:0,pairs:0,notes:0,restored:0}
  function check(ok,tag){if(!ok)throw Error(tag)}
  async function wait(test,tag) {
    const start=performance.now()
    while(!test()) {
      check(performance.now()-start<9000,tag)
      await new Promise(requestAnimationFrame)
    }
  }
  const ready=()=>s.dataset.state==='ready' && !v.seeking && v.paused
  const current=()=>{
    const frame=new VideoFrame(v)
    try{return frame.timestamp}finally{frame.close()}
  }
  const at=i=>ready() && s.dataset.index===String(i)
  check(window.table?.length===pts.length && window.table.every((t,i)=>Math.abs(t-pts[i])<=1),'table')
  async function go(i) {
    v.currentTime=(pts[i]+100)/1e6
    await wait(()=>at(i),'jump')
    check(Math.abs(current()-pts[i])<=2,'seek')
  }
  async function step(i,direction) {
    const before=Number(c.dataset.poseFrames)
    const button=$(direction===1?'frameNext':'framePrev')
    check(!button.disabled,'disabled')
    button.click()
    check($('badge').hidden && $('hud').hidden && $('speedValue').textContent==='—','stale')
    await wait(()=>at(i),'advance')
    check(Math.abs(current()-pts[i])<=2,'pts')
    check($('framePrev').disabled===(i===0) && $('frameNext').disabled===(i===pts.length-1),'boundary')
    counts.steps++
    return before
  }
  await go(0)
  await step(1,1)
  await step(0,-1)
  const marked=[]
  for(const i of [90,270,1890,2070]) {
    await go(i-1)
    const before=await step(i,1)
    await wait(()=>Number(c.dataset.poseFrames)>before &&
      Math.abs(Number(c.dataset.poseMs)-pts[i]/1000)<2,'pose')
    const person=window.players?.slice().sort((a,b)=>b.size-a.size)[0]
    if(person) {
      const r=c.getBoundingClientRect(),k=Math.min(r.width/v.videoWidth,r.height/v.videoHeight)
      c.dispatchEvent(new MouseEvent('click',{bubbles:true,
        clientX:r.left+r.width/2+(person.x-.5)*v.videoWidth*k,
        clientY:r.top+r.height/2+(person.y-.5)*v.videoHeight*k}))
      counts.attempted++
      await wait(()=>!c.hasAttribute('aria-busy') && !$('metrics').hasAttribute('aria-busy'),'selection')
      if(!$('badge').hidden) counts.selected++
    }
    const stamp=current()
    $('markFrame').click()
    const row=$('events').firstElementChild
    check(row?.current.manual && row.current.samples[0].pts===stamp,'mark')
    if(row.current.samples[0].pose) {
      check(!$('badge').hidden && row.current.samples[0].metrics.length>0 &&
        row.current.samples[0].metrics.every(m=>$('metrics').textContent.includes(m.value)),'readings')
      counts.measured++
    }
    counts.marks++
    marked.push({row,stamp})
    $('addNote').click()
    const ms=Math.round(stamp/1000)
    const time='00:'+String(Math.floor(ms/1000)).padStart(2,'0')+'.'+String(ms%1000).padStart(3,'0')
    check($('noteAt').textContent.includes(time),'note')
    $('cancelNote').click()
    counts.notes++
    await step(i+1,1)
    await step(i,-1)
    check(current()===stamp,'return')
  }
  await go(pts.length-2)
  await step(pts.length-1,1)
  await step(pts.length-2,-1)
  for(const i of [0,2]) {
    const a=marked[i],b=marked[i+1]
    a.row.children[0].click()
    await wait(()=>!$('pairOpen').hidden && !v.seeking,'review')
    check(current()===a.stamp && $('frameTools').hidden,'source')
    $('pairOpen').click()
    const n=[...$('events').children].indexOf(b.row)+1
    $('pairChoices').querySelector('[data-row="'+n+'"]').click()
    await wait(()=>!$('pairView').hidden,'compare')
    check(Number($('pairA').dataset.pts)===a.stamp && Number($('pairB').dataset.pts)===b.stamp,'pair')
    counts.pairs++
    $('pairClose').click()
    check(v.paused && current()===a.stamp,'close')
    counts.restored++
  }
  for(const item of marked) item.row.children[1].click()
  check(!$('events').childElementCount && !$('noteList').childElementCount,'end')
  return counts
}
async function run() {
  assert.equal(process.argv.length,4)
  const lab=path.join(root,'.local')
  assert.equal(fs.realpathSync.native(lab),lab)
  const clips=inputs(lab,process.argv[3])
  const url=pathToFileURL(path.resolve(process.argv[2])).href
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page=await browser.newPage({serviceWorkers:'block',offline:true,acceptDownloads:false,
      viewport:{width:1440,height:900}})
    const totals={external:0,errors:0}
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
    for(const clip of clips) {
      const times=reference(clip.file)
      await page.evaluate(()=>{window.table=null})
      await page.locator('#file').setInputFiles(clip.file)
      await page.waitForFunction(()=>!!window.table && document.getElementById('frameStatus').dataset.state==='ready')
      const stats=await page.evaluate(exercise,times)
      for(const [k,v] of Object.entries(stats)) totals[k]=(totals[k]||0)+v
    }
    console.log('steps',JSON.stringify(totals))
    assert.equal(totals.external+totals.errors,0)
    assert(totals.steps===96 && totals.marks===24 && totals.notes===24 &&
      totals.pairs===12 && totals.restored===12 && totals.measured>0)
  } finally {await browser.close()}
}
run().catch(e=>{
  console.error('step test failed',e.name,e.message?.match(/^page\.evaluate: Error: ([a-z]+)$/)?.[1],
    e.stack?.match(/step-real\.cjs:(\d+)/)?.[1])
  process.exitCode=1
})
