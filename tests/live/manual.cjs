'use strict'
// TEST-339. Existing approved offline development excerpts only. Selection
// follows the actual detector. Only aggregate counters leave the page.
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const {inputs}=require('../../experiments/exp028/profile.cjs')

function observe() {
  window.Worker=class extends Worker {
    constructor(...args) {
      super(...args)
      this.addEventListener('message',({data})=>{
        if(!data.poses || data.refine) return
        const v=document.getElementById('video')
        window.latest=RallyFocus.describe(data.poses,v.videoWidth/v.videoHeight)
      })
    }
  }
  const sources=new WeakMap(),draw=CanvasRenderingContext2D.prototype.drawImage
  CanvasRenderingContext2D.prototype.drawImage=function(input,...args) {
    const pts=input instanceof VideoFrame?input.timestamp:sources.get(input)
    const result=draw.call(this,input,...args)
    if(pts!==undefined) sources.set(this.canvas,pts)
    else sources.delete(this.canvas)
    return result
  }
  window.drawn=c=>sources.get(c)
}

async function exercise() {
  const $=id=>document.getElementById(id),v=$('video'),c=$('overlay'),list=$('events')
  const stats={marked:0,attempted:0,selected:0,readable:0,plain:0,interior:0,
    views:0,paired:0,poses:0,notes:0,duplicates:0}
  function check(condition,name) {
    if(!condition) throw Error(name)
  }
  async function wait(predicate,name) {
    const start=performance.now()
    while(!predicate()) {
      check(performance.now()-start<10000,name)
      await new Promise(requestAnimationFrame)
    }
  }
  function pts() {
    const frame=new VideoFrame(v)
    try{return frame.timestamp}finally{frame.close()}
  }
  const readings=() => [...$('metrics').querySelectorAll('b')].map(n=>n.textContent)
  const label=t=>'00:'+String(Math.floor(t/1000)).padStart(2,'0')+'.'+String(t%1000).padStart(3,'0')
  const records=[]
  for(const t of [1.517,4.517,31.517,34.517]) {
    const before=Number(c.dataset.poseFrames)
    v.currentTime=t
    await wait(()=>v.paused && !v.seeking && Number(c.dataset.poseFrames)>before &&
      Math.abs(Number(c.dataset.poseMs)-1000*t)<50 && $('badge').hidden && !$('markFrame').disabled,'seek')
    let duplicate=false
    if(records.length && window.latest?.length) {
      const p=[...window.latest].sort((a,b)=>b.size-a.size)[0]
      duplicate=!!p.duplicate
      const r=c.getBoundingClientRect(),s=Math.min(r.width/v.videoWidth,r.height/v.videoHeight)
      c.dispatchEvent(new MouseEvent('click',{bubbles:true,
        clientX:r.left+r.width/2+(p.x-.5)*v.videoWidth*s,
        clientY:r.top+r.height/2+(p.y-.5)*v.videoHeight*s}))
      stats.attempted++
      await wait(()=>!c.hasAttribute('aria-busy') && !$('metrics').hasAttribute('aria-busy'),'pick')
    }
    const selected=!$('badge').hidden,values=duplicate?['—','—','—']:readings()
    const visible=selected && values.some(x=>x!=='—')
    if(selected) stats.selected++
    if(duplicate) stats.duplicates++
    const time=pts()
    $('markFrame').click()
    const row=list.firstElementChild
    check(list.childElementCount===records.length+1 && row.current.manual,'record')
    const e=row.current,image=e.samples[0]
    check(e.samples.length===1 && image.pts===time && e.t===Math.round(time/1000),'clock')
    check(image.width===v.videoWidth && image.height===v.videoHeight,'size')
    if(Math.abs(e.t-t*1000)>2) stats.interior++
    if(visible) {
      check(image.pose && e.side===$('side').value && image.pose.slice(0,11).every(q=>!q),'pose')
      check(image.metrics.length===values.filter(x=>x!=='—').length &&
        image.metrics.every(m=>values.includes(m.value)),'metrics')
      stats.readable++
    } else {
      check(!e.side && !image.pose && !image.metrics.length,'plain')
      stats.plain++
    }
    $('markFrame').click()
    check(list.childElementCount===records.length+1,'duplicate')
    records.push({row,time,values,visible})
    stats.marked++
  }
  for(const [i,r] of records.entries()) {
    r.row.children[0].click()
    await wait(()=>!v.seeking && !$('pairOpen').hidden,'review')
    check(pts()===r.time && $('compare').hidden && $('correct').hidden && $('fixUndo').hidden,'position')
    check(readings().every((value,index)=>value===r.values[index]),'values')
    stats.views++
    if(i%2) continue
    $('addNote').click()
    check($('noteAt').textContent.includes(label(Math.round(r.time/1000))),'note')
    $('cancelNote').click()
    stats.notes++
    const other=records[i+1],n=[...list.children].indexOf(other.row)+1
    $('pairOpen').click()
    $('pairChoices').querySelector('[data-row="'+n+'"]').click()
    await wait(()=>!$('pairView').hidden,'pair')
    check($('pairPrev').disabled && $('pairNext').disabled,'single')
    for(const [key,record] of [['A',r],['B',other]]) {
      const canvas=$('pair'+key),info=$('pair'+key+'Info')
      check(window.drawn(canvas)===record.time && Number(canvas.dataset.pts)===record.time,'draw')
      check([...info.querySelectorAll('dd')].every((x,k)=>x.textContent===record.values[k]),'columns')
      const gold=canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data
      let found=false
      for(let j=0;j<gold.length;j+=4) {
        if(gold[j]===255 && gold[j+1]===225 && gold[j+2]===124) {found=true;break}
      }
      if(record.visible) {check(found,'gold');stats.poses++}
    }
    stats.paired++
    $('pairClose').click()
    check(v.paused && pts()===r.time,'restore')
  }
  for(const r of records) r.row.children[1].click()
  check(!list.childElementCount && $('replayHud').hidden && !$('noteList').childElementCount,'clean')
  return stats
}

async function run() {
  assert.equal(process.argv.length,4)
  const lab=path.resolve(__dirname,'../../.local')
  assert.equal(fs.realpathSync.native(lab),lab)
  const clips=inputs(lab,process.argv[3])
  const url=pathToFileURL(path.resolve(process.argv[2])).href
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page=await browser.newPage({offline:true,serviceWorkers:'block',acceptDownloads:false,
      viewport:{width:1440,height:900}})
    const totals={external:0,errors:0}
    await page.route('**/*',route=>{
      const u=route.request().url()
      if(u===url || /^(data|blob):/.test(u)) return route.continue()
      totals.external++
      return route.abort()
    })
    page.on('pageerror',()=>totals.errors++)
    page.on('websocket',()=>totals.external++)
    await page.addInitScript(observe)
    await page.goto(url)
    await page.waitForFunction(()=>document.querySelector('#poseState').dataset.state==='ready')
    for(const clip of clips) {
      await page.locator('#file').setInputFiles(clip.file)
      await page.waitForFunction(()=>document.querySelector('#video').readyState>=2 &&
        Number(document.querySelector('#overlay').dataset.poseFrames)>0)
      const stats=await page.evaluate(exercise)
      for(const [key,value] of Object.entries(stats)) totals[key]=(totals[key]||0)+value
    }
    console.log('manual',JSON.stringify(totals))
    assert.equal(totals.errors+totals.external,0)
    assert(totals.marked===24 && totals.plain>=6 && totals.readable>0 && totals.interior>0)
    assert(totals.views===24 && totals.paired===12 && totals.notes===12 && totals.poses===totals.readable)
  } finally {await browser.close()}
}
run().catch(e=>{
  console.error('manual test failed',e.name,e.message?.match(/^page\.evaluate: Error: ([a-z]+)$/)?.[1],
    e.stack?.match(/manual\.cjs:(\d+)/)?.[1])
  process.exitCode=1
})
