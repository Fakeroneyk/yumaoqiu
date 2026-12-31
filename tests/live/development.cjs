// Only the six pre-existing, independently hash-checked development samples.
// Use aggregate observations, never persist images, coordinates or identities.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const {inputs}=require('../../experiments/exp028/profile.cjs')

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
    let external=0,errors=0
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
        await page.locator('#events button').first().click()
        await page.waitForFunction(()=>document.querySelector('#phase').textContent.startsWith('回看'))
        assert(await page.locator('#video').evaluate(v=>v.paused))
        assert(await page.locator('#badge').isHidden())
      }
      await page.locator('#video').evaluate(v=>{v.currentTime=20})
      await page.waitForFunction(()=>!document.querySelector('video').seeking)
      assert(await page.locator('#badge').isHidden())
    }
    lag.sort((a,b)=>a-b)
    console.log('aggregate',JSON.stringify(totals),'visible lag p50/p95 ms',lag[Math.floor(lag.length*.5)],
      lag[Math.floor(lag.length*.95)],'errors',errors,'external',external)
    assert.equal(errors+external,0)
    assert(totals.visible && totals.poses && totals.balls && totals.metrics)
  } finally {await browser.close()}
}
run().catch(e=>{console.error('development check failed',e.name,e.code??'');process.exitCode=1})
