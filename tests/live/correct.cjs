// TEST-331. Real, local Edge playback and frame extraction. Only the input
// joints are controlled. Tracking, measurements, proposals and edits are real.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {execFileSync}=require('node:child_process')
const {pathToFileURL}=require('node:url')
const ffmpeg=path.resolve(__dirname,'../../out/app/ddadca0cf491/core/media/ffmpeg.exe')

function blank() {
  const buffer=execFileSync(ffmpeg,['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size','640x360','-framerate','30','-i','pipe:0','-an','-pix_fmt','yuv420p',
    '-c:v','libx264','-preset','ultrafast','-g','30','-bf','0',
    '-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:Buffer.alloc(640*360*180,32),maxBuffer:4*1024*1024,windowsHide:true,timeout:20000})
  return {name:'TEST-331-blank.mp4',mimeType:'video/mp4',buffer}
}

// At the same source timestamps A raises the right arm, B steps out earlier.
// Repeating the motion creates a second bookmark that must not be modified.
function people(ms) {
  const t=ms%2500
  function body(x,extra) {
    const p=Array(33).fill(null)
    for(const [i,dx,dy] of [[11,-20,-40],[12,20,-40],[23,-20,40],[24,20,40],...extra]) {
      p[i]={x:(x+dx)/640,y:(150+dy)/360,visibility:.99,presence:.99}
    }
    return p
  }
  const wrist=t<960?[60,0]:t<1360?[68,-24]:[44,-80]
  const foot=t<1060?20:t<1220?44:74
  return [body(185,[[14,60,-40],[16,...wrist]]),
          body(455,[[26,20,90],[27,-20,140],[28,foot,140]])]
}

function control({name,size},posesAt) {
  const create=URL.createObjectURL.bind(URL)
  let fixture,serial=0
  URL.createObjectURL=file=>{
    const src=create(file)
    if(file instanceof File && file.name===name && file.size===size && file.type==='video/mp4') fixture=src
    return src
  }
  const log=window.checkFrames={normal:[],sent:[],received:[],parallel:false,times:[],stale:0}
  const seen=new WeakSet()
  window.VideoFrame=class extends VideoFrame {
    get timestamp() {
      return this.stale?0:super.timestamp
    }
    constructor(video,...args) {
      super(video,...args)
      if(video instanceof HTMLVideoElement && video.currentSrc===fixture) {
        // BUG-493. A detached decoder can briefly return frame 0 after seeked.
        if(!video.id && !seen.has(video) && video.currentTime>.5) {
          seen.add(video)
          this.stale=true
          log.stale++
        }
        log.times.push([video.id||'detached',video.currentTime,this.timestamp])
      }
    }
  }
  window.Worker=class extends Worker {
    constructor(...args) {
      super(...args)
      this.id=++serial
      this.addEventListener('message',({data})=>{
        const v=document.getElementById('video')
        if(!data.poses || !fixture || v.currentSrc!==fixture ||
          v.videoWidth!==640 || v.videoHeight!==360) return
        if(this.pending) {
          log.received.push([this.id,data.ms])
          this.pending=false
        } else if(!log.normal.includes(this.id)) log.normal.push(this.id)
        data.poses=posesAt(data.ms)
        data.zoom=[]
      })
    }
    postMessage(d,...args) {
      if(d.frame && d.correct===true) {
        if(this.pending) log.parallel=true
        this.pending=true
        log.sent.push([this.id,d.ms])
      }
      super.postMessage(d,...args)
    }
  }
}

async function run() {
  assert.equal(process.argv.length,3,'node tests/live/correct.cjs <standalone.html>')
  const {chromium}=require('playwright')
  const url=pathToFileURL(path.resolve(process.argv[2])).href,clip=blank()
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const ctx=await browser.newContext({serviceWorkers:'block',offline:true,viewport:{width:1366,height:900}})
    const errors=[]
    await ctx.route('**/*',route=>{
      const src=route.request().url()
      if(src===url || /^(blob|data):/.test(src)) return route.continue()
      errors.push('unexpected request '+new URL(src).protocol)
      return route.abort()
    })
    const page=await ctx.newPage()
    page.setDefaultTimeout(30000)
    page.on('pageerror',e=>errors.push(e.message))
    page.on('websocket',()=>errors.push('unexpected websocket'))
    const spec=JSON.stringify({name:clip.name,size:clip.buffer.length})
    await page.addInitScript({content:'('+control+')('+spec+','+people+')'})
    await page.goto(url)
    const $=id=>page.locator('#'+id)
    const rows=page.locator('#events > div'), overlay=$('overlay')
    const earlier=rows.nth(1), locate=earlier.getByRole('button',{name:/^定位/})
    const notes=page.locator('#noteList > div')
    const clock=()=>$('video').evaluate(v=>v.currentTime)
    const log=()=>page.evaluate(()=>window.checkFrames)
    async function point(x,y) {
      await overlay.scrollIntoViewIfNeeded()
      const r=await overlay.boundingBox(), k=Math.min(r.width/640,r.height/360)
      return [r.x+r.width/2+(x-320)*k,r.y+r.height/2+(y-180)*k]
    }
    async function still(title) {
      await page.waitForFunction(title=>{
        const v=document.getElementById('video'), hud=document.getElementById('replayHud')
        return v.paused && !v.seeking && !hud.hidden && hud.textContent.startsWith('回看') &&
          hud.textContent.includes(title)
      },title)
      assert.ok(await $('badge').isHidden())
      assert.equal(await rows.count(),2)
      const expected=title==='举拍线索'?['68°','—','—']:['—','133°','94 像素']
      assert.deepEqual(await $('metrics').locator('b').allTextContents(),expected)
      return clock()
    }
    await $('file').setInputFiles(clip)
    await page.waitForFunction(()=>document.getElementById('playerCount').textContent==='2',
      null,{timeout:60000})
    await page.mouse.click(...await point(185,150))
    await $('badge').waitFor({state:'visible'})
    await $('rate').selectOption('0.75')
    await $('play').click()
    await page.waitForFunction(()=>document.getElementById('events').childElementCount===2)
    await $('play').click()
    await locate.click()
    const original=await still('举拍线索')
    const duration=Number((await $('replayHud').textContent()).match(/(\d+) 毫秒/)[1])
    const originalStart=original-duration/1000
    const labels=await rows.allTextContents()
    assert.ok(original>=1.36 && original<1.65 && labels.every(t=>t.includes('举拍线索')))
    await $('addNote').click()
    await $('noteText').fill('原观察留档')
    await $('saveNote').click()
    await notes.waitFor()
    const note=await notes.textContent()
    assert.match(note,/举拍线索/)
    assert.match(note,/原观察留档/)

    async function ready(start) {
      await page.waitForFunction(t=>{
        const v=document.getElementById('video')
        return v.paused && !v.seeking && Math.abs(v.currentTime-t)<.045 &&
          document.getElementById('fixStatus').textContent.includes('点选') &&
          document.getElementById('playerCount').textContent==='2'
      },start,{timeout:6000}).catch(async()=>{
        throw Error(JSON.stringify([start,await clock(),await $('fixStatus').textContent(),
          await $('playerCount').textContent(),(await log()).times.slice(-8)]))
      })
      assert.ok(await $('fixRun').isDisabled())
    }
    async function preview(adjust) {
      await $('correct').click()
      await ready(originalStart)
      assert.ok(Math.abs(Number(await $('fixStart').inputValue())-originalStart)<.002)
      assert.ok(Math.abs(Number(await $('fixEnd').inputValue())-original)<.002)
      assert.equal(await $('side').inputValue(),'right')
      assert.ok(await $('fixPreview').isHidden())
      const start=adjust ? .8 : originalStart, end=adjust ? 1.5 : original
      if(adjust) {
        for(const [id,t] of [['fixEnd',end],['fixStart',start]]) {
          await $(id).fill(String(t))
          await $(id).press('Tab')
          await ready(id==='fixEnd'?originalStart:start)
        }
        const a=await point(385,55),b=await point(540,317)
        await page.mouse.move(...a)
        await page.mouse.down()
        await page.mouse.move(...b,{steps:5})
        await page.mouse.up()
      } else await page.mouse.click(...await point(455,150))
      await page.waitForFunction(()=>!document.getElementById('fixRun').disabled)
      const prior=(await log()).sent.length
      await $('fixRun').click()
      await page.waitForFunction(()=>!document.getElementById('fixPreview').hidden ||
        !document.getElementById('fixRun').disabled,null,{timeout:30000})
      assert.ok(await $('fixPreview').isVisible(),JSON.stringify([await $('fixStatus').textContent(),
        (await log()).sent.slice(prior),(await log()).times.slice(-12)]))
      assert.match(await $('fixBefore').textContent(),/举拍线索/)
      assert.match(await $('fixAfter').textContent(),/跨步线索/)
      assert.ok(await $('fixApply').isEnabled())
      assert.deepEqual(await rows.allTextContents(),labels,'preview changed an existing action')
      assert.equal(await notes.textContent(),note)
      const {normal,sent,received,parallel}=await log()
      assert.ok(normal.length && !parallel)
      assert.deepEqual(received,sent)
      const frames=sent.slice(prior)
      assert.ok(frames.length>=3)
      let last=-1
      for(const [id,ms] of frames) {
        assert.ok(!normal.includes(id),'ordinary player worker reused for correction')
        assert.ok(Number.isInteger(ms) && ms>last && ms>=Math.round(start*1000) && ms<=Math.round(end*1000))
        assert.ok(Math.abs(ms-Math.round(ms*.03)*1000/30)<.51,'expected decoded 30 fps timestamp')
        last=ms
      }
      console.log('PASS isolated correction preview, source frames',frames.length)
    }
    async function inspectPair(title) {
      const stale=(await log()).stale
      await $('pairOpen').click()
      await page.locator('#pairChoices button').click()
      await $('pairView').waitFor()
      assert((await $('pairATitle').textContent()).includes(title))
      assert.match(await $('pairBTitle').textContent(),/举拍线索/)
      const description=await $('pairDifference').textContent()
      if(title==='举拍线索') {
        assert.match(description,/右肘投影角都显示为 68°/)
        assert.match(await $('pairGuide').textContent(),/右腕都在右肩上方/)
      } else {
        assert.match(description,/动作类型不同/)
        assert.doesNotMatch(description,/°|像素/)
      }
      const expected=title==='举拍线索'?['68°','—','—']:['—','133°','94 像素']
      assert.deepEqual(await $('pairAInfo').locator('dd').allTextContents(),expected)
      assert.deepEqual(await $('pairBInfo').locator('dd').allTextContents(),['68°','—','—'])
      assert(await page.evaluate(()=>['A','B'].every((key,i)=>
        Number(document.getElementById('pair'+key).dataset.pts)===
        document.getElementById('events').children[1-i].current.samples.at(-1).pts)))
      assert.equal((await log()).stale,stale+2)
      await $('pairClose').click()
      assert.equal(await notes.textContent(),note)
    }
    await preview(false)
    await $('fixCancel').click()
    await $('fixPreview').waitFor({state:'hidden'})
    assert.deepEqual(await rows.allTextContents(),labels)
    assert.equal(await notes.textContent(),note)
    assert.ok(Math.abs(await still('举拍线索')-original)<.002)
    await page.setViewportSize({width:390,height:844})
    await preview(true)
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
    await $('fixApply').click()
    const corrected=await still('跨步线索')
    assert.equal((await log()).stale,2)
    await inspectPair('跨步线索')
    assert.equal(await $('compareEnd').getAttribute('aria-pressed'),'true')
    assert.equal(await $('startSpread').textContent(),'40 像素')
    assert.equal(await $('endSpread').textContent(),'94 像素')
    await $('compareStart').click()
    await page.waitForFunction(()=>document.getElementById('compareStart').getAttribute('aria-pressed')==='true')
    assert.deepEqual(await $('metrics').locator('b').allTextContents(),['—','180°','40 像素'])
    assert.ok(corrected>=1.22 && corrected<original,'a new movement must have its own cue')
    assert.match(await earlier.textContent(),/跨步线索/)
    assert.equal(await rows.first().textContent(),labels[0])
    assert.equal(await notes.textContent(),note)
    await earlier.getByRole('button',{name:/^慢放/}).click()
    await page.waitForFunction(()=>!document.getElementById('video').paused &&
      document.getElementById('replayHud').textContent.includes('跨步线索'))
    assert.ok(Math.abs(await still('跨步线索')-corrected)<.002)
    await $('fixUndo').click()
    assert.ok(Math.abs(await still('举拍线索')-original)<.002)
    assert.deepEqual(await rows.allTextContents(),labels)
    assert.equal(await notes.textContent(),note)
    assert.equal(await $('compareEnd').getAttribute('aria-pressed'),'true')
    assert.equal(await $('startElbow').textContent(),'90°')
    assert.equal(await $('endElbow').textContent(),'68°')
    assert.equal(await $('endSpread').textContent(),'—')
    await inspectPair('举拍线索')
    assert.equal((await log()).stale,6)
    assert.deepEqual(errors,[])
    console.log('PASS cancel, 390px, reselect, apply, new cue, replay, undo, adjacent action and handwritten note')
  } finally { await browser.close() }
}
if(require.main===module) run().catch(e=>{console.error(e);process.exitCode=1})
else module.exports=people
