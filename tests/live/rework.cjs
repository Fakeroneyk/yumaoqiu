// node tests/live/rework.cjs <single-page> <approved-batch> [--middle]
// Real model only. Keep detections, excerpts and individual observations in the page.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const {inputs}=require('../../experiments/exp028/profile.cjs')

function observe() {
  const $=id=>document.getElementById(id)
  const p=window.rework={people:[],ms:-1,frames:0,invalid:0}
  window.Worker=class extends Worker {
    constructor(...args) {
      super(...args)
      this.addEventListener('message',({data:d})=>{
        if(this.correction || !d.poses || !window.RallyFocus) return
        const ar=$('video').videoWidth/$('video').videoHeight
        p.ms=d.ms
        p.people=RallyFocus.merge(RallyFocus.describe(d.poses,ar),RallyFocus.describe(d.zoom||[],ar),ar)
      })
    }
    postMessage(d,...args) {
      if(d.correct && d.frame) {
        this.correction=true
        if(this.live || !Number.isSafeInteger(d.ms) || d.ms<Math.round(1000*$('fixStart').value) ||
          d.ms>Math.round(1000*$('fixEnd').value) || d.ms<=(this.last??-1)) p.invalid++
        this.last=d.ms
        p.frames++
      } else if(d.frame) this.live=true
      super.postMessage(d,...args)
    }
  }
  p.choose=(other=false)=>{
    const v=$('video'),c=$('overlay'),ar=v.videoWidth/v.videoHeight
    if(c.hasAttribute('aria-busy') || Number(c.dataset.poseMs)!==p.ms ||
      p.people.length!==Number($('playerCount').textContent)) return 'stale'
    const options=p.people.filter(q=>RallyFocus.pick(p.people,q,ar).player===q).sort((a,b)=>b.size-a.size)
    if(!options.length) return p.people.length?'ambiguous':'noDetection'
    // Distance is only a way to exercise a different click, never an identity claim.
    const old=p.saved?.row.current.samples[0].pose
    const origin=old && RallyFocus.describe([old],ar)[0]
    const apart=q=>origin && Math.hypot((origin.x-q.x)*ar,origin.y-q.y)>1.5*Math.max(origin.size,q.size)
    const q=(other && options.find(apart)) || options[0]
    const r=c.getBoundingClientRect(),s=Math.min(r.width/v.videoWidth,r.height/v.videoHeight)
    c.dispatchEvent(new MouseEvent('click',{bubbles:true,
      clientX:r.left+r.width/2+(q.x-.5)*s*v.videoWidth,
      clientY:r.top+r.height/2+(q.y-.5)*s*v.videoHeight}))
    return apart(q)?'separate':'picked'
  }
}

async function play(page,file,offset) {
  await page.locator('#file').setInputFiles(file)
  await page.waitForFunction(()=>document.querySelector('video').readyState>=2 &&
    +document.getElementById('overlay').dataset.poseFrames>0)
  if(offset) {
    await page.locator('#video').evaluate((v,s)=>{v.currentTime=s},offset)
    await page.waitForFunction(s=>!document.querySelector('video').seeking &&
      Math.abs(+document.getElementById('overlay').dataset.poseMs-1000*s)<100,offset)
  }
  await page.locator('#play').click()
  const completed=await page.evaluate(async end=>{
    const v=document.getElementById('video'),start=performance.now()
    let attempted=-1
    while(v.currentTime<end && performance.now()-start<16000) {
      await new Promise(requestAnimationFrame)
      if(document.getElementById('release').disabled && v.currentTime-attempted>.55 &&
        window.rework.people.length && window.rework.choose()==='picked') attempted=v.currentTime
    }
    v.pause()
    return v.currentTime>=end
  },offset+6)
  assert(completed)
  return page.locator('#events>div').evaluateAll(rows=>{
    const span=r=>r.current.t-r.current.from
    return {count:rows.length,index:rows.length?rows.indexOf(rows.reduce((a,b)=>span(a)>=span(b)?a:b)):-1}
  })
}

async function still(page) {
  await page.waitForFunction(()=>!document.querySelector('video').seeking && document.querySelector('video').paused &&
    document.querySelector('#phase').textContent.startsWith('回看') && !document.querySelector('#fixBar').hidden &&
    !document.querySelector('#correct').hidden)
}

async function check(page,stage) {
  assert(await page.evaluate(stage=>{
    const $=id=>document.getElementById(id),s=window.rework.saved,rows=[...$('events').children]
    const row=s.row,e=row.current,changed=stage==='applied'
    if(rows.length!==s.original.length || !rows.every((r,i)=>r===row && changed ||
      r.current===s.original[i] && r.history.length===0)) return false
    if(!changed && $('events').textContent!==s.text) return false
    if(stage==='draft') return true
    if(!rows.includes(row) || row.getAttribute('aria-current')!=='true' ||
      Math.abs($('video').currentTime*1000-e.t)>3 || $('replayHud').hidden ||
      !$('replayHud').textContent.includes(e.summary) || !$('fixEditor').hidden) return false
    return changed ? row.history.length===1 && row.history[0]===s.event && e!==s.event &&
      e.from>=s.from && e.t<=s.to && !$('fixUndo').hidden :
      row.current===s.event && $('fixUndo').hidden && $('metrics').textContent===s.metrics
  },stage),stage)
}

async function attempt(page,adjust) {
  const $=id=>page.locator('#'+id)
  const count=()=>$('overlay').evaluate(c=>Number(c.dataset.poseFrames))
  const position=before=>page.waitForFunction(before=>{
    const v=document.getElementById('video'),m=document.getElementById('fixStatus').textContent
    return v.paused && !v.seeking && (m.startsWith('无法核对') || (m.startsWith('请在起点画面点选') &&
      +document.getElementById('overlay').dataset.poseFrames>before &&
      Math.abs(+document.getElementById('overlay').dataset.poseMs-1000*v.currentTime)<90))
  },before)
  const initial=await count()
  await $('correct').click()
  await position(initial)
  if(adjust) {
    for(const [id,extra] of [['fixEnd',.1],['fixStart',-.1]]) {
      const was=Number(await $(id).inputValue()),next=Math.max(0,was+extra)
      if(was===next) continue
      const prior=await count()
      await $(id).fill(next.toFixed(3))
      await $(id).press('Tab')
      await position(prior)
    }
  }
  assert(await $('fixRun').isDisabled())
  const selected=await page.evaluate(adjust=>{
    const $=id=>document.getElementById(id),p=window.rework
    p.saved.from=Math.round(1000*$('fixStart').value)
    p.saved.to=Math.round(1000*$('fixEnd').value)
    if(!$('fixStatus').textContent.includes('点选')) return 'noStart'
    return p.choose(!adjust)
  },adjust)
  const picked=selected==='picked' || selected==='separate'
  let result=selected
  if(picked) {
    await page.waitForFunction(()=>!document.getElementById('overlay').hasAttribute('aria-busy'))
    result='notLocked'
    if(await $('fixRun').isEnabled()) {
      const before=await page.evaluate(()=>window.rework.frames)
      await $('fixRun').click()
      await page.waitForFunction(()=>!document.getElementById('fixPreview').hidden ||
        !document.getElementById('fixRun').disabled,null,{timeout:90000})
      result=await page.evaluate(()=>{
        const $=id=>document.getElementById(id)
        if(!$('fixPreview').hidden) return 'preview'
        const text=$('fixStatus').textContent
        if(!text.startsWith('已保留原记录。') || !$('fixApply').hidden) return 'unexpected'
        for(const [key,pattern] of Object.entries({lost:/跟丢/,crowded:/区分球员/,overlap:/重复骨架|姿态不一致/,cut:/切镜/,
          multiple:/多个动作/,noAction:/没有找到连续/,clock:/时间|末尾画面/,
          inference:/失败|无法启动|无法完成/,weak:/清|投影|关节|躯干|姿态|手腕|肩|髋/}))
          if(pattern.test(text)) return key
        return 'otherRefusal'
      })
      assert.notEqual(result,'unexpected')
      if(result==='preview') {
        assert(await page.evaluate(n=>window.rework.frames-n>=3 &&
          document.getElementById('fixBefore').textContent.includes(window.rework.saved.event.summary) &&
          document.getElementById('fixAfter').textContent.startsWith('新结果'),before))
      }
    }
  }
  await check(page,'draft')
  if(result==='preview') {
    await $('fixApply').click()
    await still(page)
    await check(page,'applied')
    await $('fixUndo').click()
  } else await $('fixCancel').click()
  await still(page)
  await check(page,'restored')
  return {result,separate:selected==='separate',ran:picked && result!=='notLocked'}
}

async function run() {
  const lab=path.resolve(__dirname,'../../.local')
  assert.equal(require('node:fs').realpathSync.native(lab),lab)
  assert(process.argv[3] && (process.argv.length===4 || (process.argv.length===5 && process.argv[4]==='--middle')))
  const clips=inputs(lab,process.argv[3]),url=pathToFileURL(path.resolve(process.argv[2])).href
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page=await browser.newPage({offline:true,serviceWorkers:'block',acceptDownloads:false,
      viewport:{width:1440,height:900}})
    const totals={clips:0,events:0,noEvent:0,adjusted:0,separateClicks:0,runs:0,appliedAndUndone:0,
      cancelled:0,restored:0,reasons:{},external:0,errors:0}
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
    await page.waitForFunction(()=>document.querySelector('#poseState').dataset.state==='ready',null,{timeout:60000})
    for(const clip of clips) {
      const {count,index}=await play(page,clip.file,process.argv[4]?30:0)
      totals.clips++
      totals.events+=count
      if(!count) {totals.noEvent++;continue}
      await page.locator('#events>div').nth(index).locator('button').first().click()
      await still(page)
      await page.evaluate(i=>{
        const $=id=>document.getElementById(id),rows=[...$('events').children],row=rows[i]
        window.rework.saved={row,event:row.current,original:rows.map(r=>r.current),
          text:$('events').textContent,metrics:$('metrics').textContent}
      },index)
      for(const adjust of [false,true]) {
        const {result,separate,ran}=await attempt(page,adjust)
        totals.restored++
        if(adjust) totals.adjusted++
        if(separate) totals.separateClicks++
        if(ran) totals.runs++
        if(result==='preview') {totals.appliedAndUndone++;break}
        totals.cancelled++
        totals.reasons[result]=(totals.reasons[result]||0)+1
      }
      await page.evaluate(()=>{window.rework.saved=null})
    }
    const {frames,invalid}=await page.evaluate(()=>({frames:window.rework.frames,invalid:window.rework.invalid}))
    console.log('aggregate',JSON.stringify({...totals,frames,invalid}))
    assert.equal(totals.clips,6)
    assert.equal(totals.external+totals.errors+invalid,0)
  } finally {await browser.close()}
}
run().catch(e=>{console.error('rework failed',e.name,e.stack?.match(/rework\.cjs:(\d+)/)?.[1]);process.exitCode=1})
