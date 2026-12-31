// Only the six pre-existing, independently hash-checked development samples.
// Use aggregate observations, never persist images, coordinates or identities.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const {inputs}=require('../../experiments/exp028/profile.cjs')

// Compare both ends of an actual bookmark with the decoded frame on screen.
// Only counts are reported. No source coordinates or frame data leave the page.
async function endpoints(page) {
  for(const which of ['End','Start','End']) {
    if(which==='Start' || await page.locator('#compareStart').getAttribute('aria-pressed')==='true')
      await page.locator('#compare'+which).click()
    await page.waitForFunction(which=>{
      const $=id=>document.getElementById(id)
      return !$('video').seeking && $('video').paused &&
        ($('compare'+which).getAttribute('aria-pressed')==='true' || $('compareStatus').textContent.includes('无法核对'))
    },which,{timeout:6000})
    const result=await page.evaluate(which=>{
      const $=id=>document.getElementById(id),e=$('events').firstElementChild.current
      const sample=which==='Start'?e.samples[0]:e.samples.at(-1)
      const frame=new VideoFrame($('video'))
      let aligned
      try {aligned=frame.timestamp===sample.pts && Math.round(frame.timestamp/1000)===sample.t}
      finally {frame.close()}
      const fields=['Elbow','Knee','Spread'],hand=e.side==='left'?'左':'右'
      const values=s=>[hand+'肘投影角',hand+'膝投影角','双踝横距'].map(name=>
        s.metrics.find(m=>m.label===name)?.value??'—')
      const numbers=values(sample)
      const c=$('overlay'),rgba=c.getContext('2d').getImageData(0,0,c.width,c.height).data
      let gold=0
      for(let i=0;i<rgba.length;i+=4)
        if(rgba[i]>240 && rgba[i+1]>210 && rgba[i+1]<240 && rgba[i+2]<150 && rgba[i+3]>200) gold++
      return {aligned,painted:gold>8,selected:!$('compare').hidden &&
          $('compare'+which).getAttribute('aria-pressed')==='true' &&
          $('compare'+(which==='Start'?'End':'Start')).getAttribute('aria-pressed')==='false',
        readings:[...$('metrics').querySelectorAll('b')].every((n,i)=>n.textContent===numbers[i]),
        both:fields.every((id,i)=>$('start'+id).textContent===values(e.samples[0])[i] &&
          $('end'+id).textContent===values(e.samples.at(-1))[i])}
    },which)
    for(const [test,ok] of Object.entries(result)) assert(ok,'replay endpoint '+test)
  }
}

// No synthetic landmarks. Inspect the first real bookmark's controls, decoded
// source times and overlay, returning counts only, never images or positions.
async function replay(page) {
  const row=page.locator('#events>div').first()
  await row.locator('button').first().click()
  await page.waitForFunction(()=>document.querySelector('#phase').textContent.startsWith('回看'))
  await endpoints(page)
  const explained=await page.locator('#events>div').count()>1 ? await paired(page) : 0
  const ready=await page.evaluate(()=>{
    const $=id=>document.getElementById(id), v=$('video'), hud=$('replayHud')
    const duration=Number(hud.textContent.match(/(\d+) 毫秒/)?.[1])
    if(!duration || !v.paused || !$('badge').hidden || hud.hidden) return false
    const p=window.replayProbe={t:v.currentTime,duration,metrics:$('metrics').textContent,
      count:$('events').childElementCount,first:Infinity,last:0,seen:0,wrong:0,done:false}
    function frame(_,meta) {
      if(p.done) return
      if(!v.paused && !v.seeking && hud.textContent.startsWith('慢放')) {
        p.first=Math.min(p.first,meta.mediaTime)
        p.last=Math.max(p.last,meta.mediaTime)
        if(/\d/.test($('metrics').textContent)) p.seen++
        if(v.playbackRate!==.5 || !$('badge').hidden) p.wrong++
      }
      v.requestVideoFrameCallback(frame)
    }
    v.requestVideoFrameCallback(frame)
    return /\d/.test(p.metrics)
  })
  assert(ready,'expected a paused analysis with the recorded reading')
  await row.locator('button').nth(1).click()
  await page.waitForFunction(()=>document.querySelector('#phase').textContent.startsWith('慢放'),null,{timeout:6000})
  await page.waitForFunction(()=>document.querySelector('#phase').textContent.startsWith('回看'),null,{timeout:7000})
  const check=await page.evaluate(()=>{
    const $=id=>document.getElementById(id), v=$('video'), p=window.replayProbe
    p.done=true
    const canvas=$('overlay')
    const rgba=canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data
    let gold=0
    for(let i=0;i<rgba.length;i+=4) {
      if(rgba[i]>240 && rgba[i+1]>210 && rgba[i+1]<240 && rgba[i+2]<150 && rgba[i+3]>200) gold++
    }
    return {position:v.paused && Math.abs(v.currentTime-p.t)<.003,
      interval:Math.abs(p.first-Math.max(0,p.t-p.duration/1000-.35))<.12 &&
        Math.abs(p.last-Math.min(v.duration,p.t+.45))<.12,
      rate:v.playbackRate===1 && p.wrong===0, history:p.count===$('events').childElementCount,
      reading:p.metrics===$('metrics').textContent && p.seen>0,
      painted:gold>8, released:$('badge').hidden && $('release').disabled}
  })
  for(const [name,ok] of Object.entries(check)) assert(ok,'replay '+name)
  // Only this isolated page's new in-memory note. Never save real observations.
  await page.locator('#addNote').click()
  await page.locator('#noteText').fill('检查定位')
  await page.locator('#saveNote').click()
  const entry=page.locator('#noteList > div')
  assert.equal(await entry.count(),1)
  assert(await entry.evaluate(row=>{
    const hud=document.getElementById('replayHud').textContent
    return row.textContent.includes(hud.split(' · ')[2]) && row.textContent.includes('检查定位')
  }),'replay note')
  await page.locator('#forward').click()
  await page.waitForFunction(()=>!document.querySelector('video').seeking)
  await entry.locator('button.locateNote').click()
  await page.waitForFunction(()=>{
    const v=document.getElementById('video')
    return !v.seeking && v.paused && Math.abs(v.currentTime-window.replayProbe.t)<.003
  })
  await entry.locator('button.editNote').click()
  page.once('dialog',dialog=>dialog.type()==='confirm'?dialog.accept():dialog.dismiss())
  await page.locator('#deleteNote').click()
  assert.equal(await entry.count(),0)
  return explained
}

async function paired(page) {
  const $=id=>page.locator('#'+id)
  const before=await $('video').evaluate(v=>v.currentTime)
  await $('pairOpen').click()
  await page.locator('#pairChoices button').first().click()
  await page.waitForFunction(()=>!document.getElementById('pairView').hidden ||
    !document.getElementById('pairRetry').hidden,null,{timeout:8000})
  assert(await $('pairView').isVisible(),'replay pair unavailable')
  let explained=0
  for(const target of ['end','start']) {
    if(target==='start') {
      await $('pairAnchorA').selectOption('0')
      await $('pairAnchorB').selectOption('0')
      await page.waitForFunction(()=>!document.getElementById('pairView').hasAttribute('aria-busy'))
    }
    const matched=await page.evaluate(target=>{
      const $=id=>document.getElementById(id)
      return ['A','B'].every((k,i)=>{
        const row=$('events').children[i].current
        const sample=target==='end'?row.samples.at(-1):row.samples[0]
        const c=$('pair'+k)
        const readings=[...$('pair'+k+'Info').querySelectorAll('dd')].map(v=>v.textContent)
        const gold=c.getContext('2d').getImageData(0,0,c.width,c.height).data
        let count=0
        for(let j=0;j<gold.length;j+=4)
          if(gold[j]===255 && gold[j+1]===225 && gold[j+2]===124) count++
        return count>0 && window.pairedFrame(c)===sample.pts &&
          Number(c.dataset.pts)===sample.pts && Math.round(sample.pts/1000)===sample.t &&
          $('pair'+k+'Title').textContent.includes(row.title) &&
          readings.length===3 && ['肘投影角','膝投影角','双踝横距'].every((name,index)=>
            readings[index]===(sample.metrics.find(m=>m.label.endsWith(name))?.value??'—'))
      })
    },target)
    assert(matched,'replay pair '+target)
    // Check the words against the visible numeric columns. Only an
    // aggregate count leaves the page. Keep uncomparable cases in the total.
    const result=await page.evaluate(()=>{
      const $=id=>document.getElementById(id)
      const [a,b]=Array.from($('events').children).slice(0,2).map(r=>r.current)
      const text=$('pairDifference').textContent,guide=$('pairGuide').textContent
      if(!text || !guide || !$('pairLimit').textContent.includes('机位')) return -1
      if(a.title!==b.title || a.side!==b.side) {
        if(text.includes('°') || (a.title!==b.title && !text.includes('动作类型不同')) ||
          (a.side!==b.side && !text.includes('持拍手不同'))) return -1
        return 0
      }
      const step=a.title==='跨步线索',hand=a.side==='left'?'左':'右'
      const reading=k=>$('pair'+k+'Info').querySelectorAll('dd')[step?1:0].textContent
      const x=reading('A'),y=reading('B')
      if(x==='—' || y==='—') return !text.includes('°') && text.includes('不足')?0:-1
      const d=parseInt(y,10)-parseInt(x,10)
      if(!text.includes(hand+(step?'膝':'肘')+'投影角') || !text.includes(x) || !text.includes(y)) return -1
      if(step?!guide.includes('双踝'):!guide.includes(hand+'腕')) return -1
      if(!d) return text.includes('都显示为')?1:-1
      return text.includes('B 比 A '+(d>0?'大':'小')+' '+Math.abs(d)+'°')?1:-1
    })
    assert(result>=0,'replay pair explanation')
    explained+=result
  }
  await $('pairClose').click()
  assert(await $('video').evaluate((v,t)=>v.paused && v.currentTime===t,before),'replay pair restore')
  return explained
}

async function run() {
  const file=path.resolve(process.argv[2])
  const lab=path.resolve(__dirname,'../../.local')
  assert.equal(require('node:fs').realpathSync.native(lab),lab)
  assert(process.argv[3] && (process.argv.length===4 ||
    (process.argv.length===5 && process.argv[4]==='--middle')))
  const offset=process.argv[4]==='--middle'?30:0
  const clips=inputs(lab,process.argv[3])
  const url=pathToFileURL(file).href
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page=await browser.newPage({offline:true,serviceWorkers:'block',acceptDownloads:false,
      viewport:{width:1440,height:900}})
    let external=0,errors=0,replayed=0,pairs=0,explained=0
    await page.route('**/*',route=>{
      const u=route.request().url()
      if(u===url || /^(data|blob):/.test(u)) return route.continue()
      external++
      return route.abort()
    })
    page.on('pageerror',()=>errors++)
    page.on('websocket',()=>external++)
    // Observe model results, without injecting detections or changing application state.
    await page.addInitScript(()=>{
      window.Worker=class extends Worker {
        constructor(...args) {
          super(...args)
          this.addEventListener('message',({data})=>{
            if(!data.poses || !window.RallyFocus) return
            const {videoWidth:w,videoHeight:h}=document.getElementById('video')
            const wide=RallyFocus.describe(data.poses,w/h)
            window.points=data.zoom ? RallyFocus.merge(wide,RallyFocus.describe(data.zoom,w/h),w/h) : wide
          })
        }
      }
    })
    // Record what was actually sent to drawImage, without retaining the
    // frame, its pixels or any tracked positions.
    await page.addInitScript(()=>{
      const sources=new WeakMap()
      const draw=CanvasRenderingContext2D.prototype.drawImage
      CanvasRenderingContext2D.prototype.drawImage=function(input,...args) {
        const pts=input instanceof VideoFrame?input.timestamp:sources.get(input)
        const result=draw.call(this,input,...args)
        if(pts!==undefined) sources.set(this.canvas,pts)
        else sources.delete(this.canvas)
        return result
      }
      window.pairedFrame=canvas=>sources.get(canvas)
    })
    await page.goto(url)
    await page.waitForFunction(()=>document.querySelector('#poseState').dataset.state==='ready')
    const totals={seconds:0,presented:0,poses:0,balls:0,visible:0,multi:0,speeds:0,metrics:0,
      locks:0,samples:0,events:0,losses:0,firstMs:0,firstClips:0,heldMs:0,
      small:0,large:0,smallMissing:0,largeMissing:0,local:0,localMulti:0,crowded:0,crossing:0,cuts:0}
    const lag=[]
    for(const clip of clips) {
      await page.locator('#file').setInputFiles(clip.file)
      await page.waitForFunction(()=>document.querySelector('video').readyState>=2 &&
        Number(document.querySelector('#overlay').dataset.poseFrames)>0)
      if(offset) {
        await page.locator('#video').evaluate((v,s)=>{v.currentTime=s},offset)
        await page.waitForFunction(s=>!document.querySelector('video').seeking &&
          Math.abs(Number(document.querySelector('#overlay').dataset.poseMs)-1000*s)<100,offset)
      }
      const counts=await page.locator('#overlay').evaluate(c=>[+c.dataset.poseFrames,+c.dataset.ballFrames])
      await page.locator('#play').click()
      const data=await page.evaluate(async({offset,counts})=>{
        const $=id=>document.getElementById(id)
        const v=$('video'), canvas=$('overlay')
        let presented=0,visible=0,multi=0,speeds=0,metrics=0,samples=0,locks=0,losses=0
        let last=-1,locked=false,attempt=-1,first=-1,end=-1,heldMs=0,finished=false
        const visits={small:0,large:0,smallMissing:0,largeMissing:0,local:0,localMulti:0,crowded:0,crossing:0,cuts:0}
        const lag=[]
        function count(){if(!finished){++presented;v.requestVideoFrameCallback(count)}}
        v.requestVideoFrameCallback(count)
        const start=performance.now()
        while(v.currentTime<offset+6 && performance.now()-start<13000) {
          await new Promise(requestAnimationFrame)
          const t=v.currentTime, n=Number($('playerCount').textContent)
          if(t-last<.05) continue
          if(last>=0 && locked && !$('badge').hidden) heldMs+=Math.round(1000*(t-last))
          last=t
          samples++
          if(n) visible++
          if(n>1) multi++
          if(!$('hud').hidden) speeds++
          if(!$('badge').hidden && /[0-9]/.test($('metrics').textContent)) metrics++
          if(canvas.dataset.lag && n) lag.push(Number(canvas.dataset.lag))
          if(locked && $('release').disabled) {
            losses++
            if($('lock').textContent.includes('靠得太近')) visits.crowded++
            if($('lock').textContent.includes('交叉')) visits.crossing++
            if($('lock').textContent.includes('镜头')) visits.cuts++
            if(end<0) end=t
            locked=false
          }
          const local=canvas.dataset.selectedView===undefined?
            $('lock').textContent.includes('局部'):canvas.dataset.selectedView==='zoom'
          if(!$('badge').hidden && local) {
            visits.local++
            if(n>1) visits.localMulti++
          }
          if(n && window.points?.length===n) for(const p of window.points) {
            const size=p.size<.085?'small':'large'
            visits[size]++
            for(const i of [13,14,15,16,25,26,27,28]) {
              if(!RallyFocus.visible(p.pose[i])) visits[size+'Missing']++
            }
          }
          if(!locked && n && t-attempt>.55 && window.points?.length) {
            const p=window.points.reduce((a,b)=>a.size>b.size?a:b)
            const r=canvas.getBoundingClientRect(),s=Math.min(r.width/v.videoWidth,r.height/v.videoHeight)
            const x=r.left+r.width/2+(p.x-.5)*s*v.videoWidth
            const y=r.top+r.height/2+(p.y-.5)*s*v.videoHeight
            canvas.dispatchEvent(new MouseEvent('click',{bubbles:true,clientX:x,clientY:y}))
            attempt=t
            locked=!$('badge').hidden
            if(locked) {
              if(first<0) first=t
              locks++
            }
          }
        }
        finished=true
        v.pause()
        const firstMs=first<0 ? 0 : Math.round(((end<0?v.currentTime:end)-first)*1000)
        return {seconds:v.currentTime-offset,presented,visible,multi,speeds,metrics,locks,losses,
          ...visits,firstMs,firstClips:Number(first>=0),heldMs,
          samples,events:$('events').childElementCount,lag,
          poses:Number(canvas.dataset.poseFrames)-counts[0],balls:Number(canvas.dataset.ballFrames)-counts[1]}
      },{offset,counts})
      assert(data.seconds>=6)
      lag.push(...data.lag)
      for(const k of Object.keys(totals)) totals[k]+=data[k]
      if(data.events) {
        explained+=await replay(page)
        replayed++
        if(data.events>1) pairs++
      }
      await page.locator('#video').evaluate(v=>{v.currentTime=20})
      await page.waitForFunction(()=>!document.querySelector('video').seeking)
      assert(await page.locator('#badge').isHidden())
      assert(await page.locator('#replayHud').isHidden())
    }
    lag.sort((a,b)=>a-b)
    console.log('aggregate',JSON.stringify(totals),'visible lag p50/p95 ms',lag[Math.floor(lag.length*.5)],
      lag[Math.floor(lag.length*.95)],'errors',errors,'external',external)
    console.log('verified angle summaries',explained,'without a difference',pairs*2-explained)
    console.log('verified paired views',pairs*2,'decoded frames drawn',pairs*4)
    console.log('verified decoded endpoint visits',replayed*3)
    console.log('verified slow replays',replayed)
    console.log('verified in-memory note round trips',replayed)
    assert(replayed>0)
    assert.equal(errors+external,0)
    assert(totals.visible && totals.poses && totals.balls && totals.metrics)
  } finally {await browser.close()}
}
run().catch(e=>{console.error('development check failed',e.name,e.code??'',
  e.stack?.match(/development\.cjs:(\d+)/)?.[1],e.message?.match(/^replay [a-z]+/)?.[0]??'');process.exitCode=1})
