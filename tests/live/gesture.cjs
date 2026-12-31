// TEST-317. Real Edge input on blank in-memory H.264 clips. No pose injection.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {execFileSync}=require('node:child_process')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const ffmpeg=path.resolve(__dirname,'../../out/app/ddadca0cf491/core/media/ffmpeg.exe')

function blank(w,h) {
  const buffer=execFileSync(ffmpeg,['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size',w+'x'+h,'-framerate','30','-i','pipe:0','-an','-pix_fmt','yuv420p',
    '-c:v','libx264','-preset','ultrafast','-g','30','-bf','0',
    '-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:Buffer.alloc(w*h*60,32),maxBuffer:4*1024*1024,windowsHide:true,timeout:20000})
  return {name:'blank-'+w+'.mp4',mimeType:'video/mp4',buffer}
}

function observe() {
  // Forward the original arguments and transfer list. Only copy selection
  // geometry and source time, never a frame or a reply from inference.
  const send=Worker.prototype.postMessage
  const log=window.searchLog=[]
  Worker.prototype.postMessage=function(...args) {
    const result=Reflect.apply(send,this,args)
    const {ms,search}=args[0]
    if(search) log.push({ms,t:search.ms,x:search.x,y:search.y,box:search.box && {...search.box}})
    return result
  }
}

async function run() {
  assert(process.argv[2],'node tests/live/gesture.cjs <standalone.html>')
  const url=pathToFileURL(path.resolve(process.argv[2])).href
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const ctx=await browser.newContext({serviceWorkers:'block',offline:true,hasTouch:true,
      viewport:{width:1366,height:900},deviceScaleFactor:1.5})
    const errors=[]
    await ctx.route('**/*',route=>{
      const src=route.request().url()
      if(src===url || /^(blob|data):/.test(src)) return route.continue()
      errors.push('unexpected request '+new URL(src).protocol)
      return route.abort()
    })
    const page=await ctx.newPage()
    page.on('pageerror',e=>errors.push(e.message))
    page.on('websocket',()=>errors.push('unexpected websocket'))
    page.setDefaultTimeout(20000)
    await page.addInitScript(observe)
    await page.goto(url)
    const $=id=>page.locator('#'+id)
    const box=$('selectionBox'), canvas=$('overlay'), mouse=page.mouse
    const session=await ctx.newCDPSession(page)
    const touch=(type,p)=>session.send('Input.dispatchTouchEvent',{type,
      touchPoints:p?[{id:1,x:p[0],y:p[1]}]:[]})
    let count=0
    async function settled(added=0) {
      count+=added
      await page.waitForFunction(n=>window.searchLog.length>=n &&
        !document.getElementById('overlay').hasAttribute('aria-busy'),count)
      const log=await page.evaluate(async()=>{
        await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))
        return window.searchLog
      })
      assert.equal(log.length,count,'unexpected or duplicate search')
      assert.equal(await box.evaluate(n=>n.hidden),true)
      assert.equal(await box.isVisible(),false)
      assert.equal(await $('badge').evaluate(n=>n.hidden),true)
      assert.equal(await $('release').isDisabled(),true)
      assert.equal(await $('playerCount').textContent(),'0')
      assert.equal(await $('poseState').getAttribute('data-state'),'ready')
      assert.equal(await $('video').evaluate(v=>v.paused && !v.seeking),true)
      if(added) {
        const entry=log.at(-1)
        assert.equal(entry.ms,entry.t)
        assert.ok(Math.abs(entry.ms-await $('video').evaluate(v=>v.currentTime*1000))<45)
        return entry
      }
    }
    const close=(a,b,label)=>assert.ok(Math.abs(a-b)<2.5,label+' offset exceeds CSS pixel tolerance')
    async function visible(a,b) {
      await box.waitFor({state:'visible'})
      assert.equal(await box.evaluate(n=>n.hidden),false)
      const r=await box.boundingBox()
      close(r.x,Math.min(a[0],b[0]),'box left')
      close(r.y,Math.min(a[1],b[1]),'box top')
      close(r.x+r.width,Math.max(a[0],b[0]),'box right')
      close(r.y+r.height,Math.max(a[1],b[1]),'box bottom')
    }
    for(const [w,h] of [[768,320],[360,640]]) {
      await $('file').setInputFiles(blank(w,h))
      await page.waitForFunction(([w,h])=>{
        const v=document.getElementById('video'), c=document.getElementById('overlay')
        return v.paused && v.readyState>=2 && v.videoWidth===w && v.videoHeight===h &&
          Number(c.dataset.poseFrames)>0 && c.dataset.drag==='on'
      },[w,h],{timeout:60000})
      await canvas.scrollIntoViewIfNeeded()
      await settled()
      const stage=await canvas.boundingBox(), media=await $('video').boundingBox()
      const scale=Math.min(media.width/w,media.height/h)
      const width=w*scale,height=h*scale
      const left=media.x+(media.width-width)/2,top=media.y+(media.height-height)/2
      const at=(u,v)=>[Math.round(left+u*width),Math.round(top+v*height)]
      const wide=w>h
      const pad=wide?top-stage.y:left-stage.x
      assert.ok(pad>20,'expected letterboxing')
      for(const d of [pad/2,-pad/2]) {
        const bar=wide?[left+width/2,d>0?stage.y+d:stage.y+stage.height+d]
          :[d>0?stage.x+d:stage.x+stage.width+d,top+height/2]
        if(wide) await mouse.click(...bar)
        else await page.touchscreen.tap(...bar)
      }
      await settled()
      const a=at(.31,.22),b=at(.64,.78)
      async function checkBox(end=b) {
        const {box:r}=await settled(1)
        assert.ok(r,'expected a box, not an extra tap')
        close(left+r.x*width,a[0],'source left')
        close(top+r.y*height,a[1],'source top')
        close(left+(r.x+r.w)*width,end[0],'source right')
        close(top+(r.y+r.h)*height,end[1],'source bottom')
      }
      if(wide) {
        const startDrag=async end=>{
          await mouse.move(...a)
          await mouse.down()
          await mouse.move(...end,{steps:4})
        }
        await startDrag(b)
        await visible(a,b)
        await mouse.up()
        await checkBox()
        // A tiny movement should still produce one ordinary click.
        const p=at(.4,.5), q=[p[0]+2,p[1]+1]
        await mouse.move(...p)
        await mouse.down()
        await mouse.move(...q)
        assert.equal(await box.isVisible(),false)
        await mouse.up()
        const tap=await settled(1)
        assert.ok(!tap.box)
        close(left+tap.x*width,q[0],'tap x')
        close(top+tap.y*height,q[1],'tap y')
        for(const cancel of ['Escape','seek']) {
          await startDrag(b)
          await visible(a,b)
          if(cancel==='Escape') await page.keyboard.press(cancel)
          else {
            await $('video').evaluate(v=>{v.currentTime=1})
            await page.waitForFunction(()=>!document.getElementById('video').seeking &&
              Math.abs(Number(document.getElementById('overlay').dataset.poseMs)-1000)<45)
          }
          await box.waitFor({state:'hidden'})
          await mouse.up()
          await settled()
        }
        // Pointer capture must keep a release below the stage paired with this drag.
        await startDrag([b[0],stage.y+stage.height+6])
        const edge=[b[0],top+height]
        await visible(a,edge)
        await mouse.up()
        await checkBox(edge)
      } else {
        for(const end of ['touchCancel','touchEnd']) {
          await touch('touchStart',b)
          await touch('touchMove',a)
          await visible(a,b)
          await touch(end)
          if(end==='touchEnd') await checkBox()
          else await settled()
        }
      }
      console.log('PASS',wide?'mouse, letterbox, jitter, Escape, seek, outside release':
        'touch, pillarbox, cancellation, reverse drag')
    }
    await settled()
    assert.equal(count,4)
    assert.deepEqual(errors,[])
    console.log('PASS offline selection, 3 boxes and 1 tap, DPR 1.5')
  } finally { await browser.close() }
}

run().catch(e=>{console.error(e);process.exitCode=1})
