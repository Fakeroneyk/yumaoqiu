// TEST-335. The H.264 marks encode the frame index, wrist and ankle. Only the
// synthetic input joints are controlled. Use real bookmarks, seeks and rendering.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const {movie,control,inspect}=require('./compare.cjs')
const people=require('./correct.cjs')
const time=t=>'00:0'+(t/1000).toFixed(3)

// Swap B's anatomical labels only. Its left foot stays on the encoded mark.
function opposite(people) {
  return ms=>{
    const [arm,leg]=people(ms)
    for(const i of [11,23,25,27]) [leg[i],leg[i+1]]=[leg[i+1],leg[i]]
    return [arm,leg]
  }
}

function readCanvas(canvas,marks) {
  const ctx=canvas.getContext('2d')
  const white=(x,y)=>ctx.getImageData(x,y,1,1).data[0]>140
  function gold(x,y) {
    const data=ctx.getImageData(x-4,y-4,9,9).data
    for(let i=0;i<data.length;i+=4) {
      if(data[i]>240 && data[i+1]>205 && data[i+1]<245 && data[i+2]<155 && data[i+3]>190) return true
    }
    return false
  }
  let frame=0
  for(let b=0;b<7;b++) if(white(20+18*b,20)) frame+=1<<b
  const r=canvas.getBoundingClientRect()
  return {size:[canvas.width,canvas.height],ratio:r.width/r.height,frame,
    white:marks.map(p=>white(...p)),gold:marks.map(p=>gold(...p))}
}

async function run() {
  assert.equal(process.argv.length,3,'node tests/live/pair.cjs <standalone.html>')
  const url=pathToFileURL(path.resolve(process.argv[2])).href,clip=movie()
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const ctx=await browser.newContext({serviceWorkers:'block',offline:true,acceptDownloads:false,
      viewport:{width:1366,height:900}})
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
    const spec=JSON.stringify({name:clip.name,size:clip.buffer.length})
    await page.addInitScript({content:'('+control+')('+spec+',('+opposite+')('+people+'))'})
    await page.goto(url)
    const $=id=>page.locator('#'+id),rows=page.locator('#events>div')
    const choices=page.locator('#pairChoices button[data-row]')
    const dialog=page.locator('dialog#pair')
    const locate=title=>rows.filter({hasText:title}).getByRole('button',{name:/^定位/}).click()
    const still=key=>page.locator('#compare'+key+'[aria-pressed=true]').waitFor()
    await $('file').setInputFiles(clip)
    await $('rate').selectOption('0.5')
    for(const [i,x] of [185,455].entries()) {
      if(i) await $('video').evaluate(v=>{v.currentTime=0})
      await page.waitForFunction(()=>{
        const $=id=>document.getElementById(id),v=$('video')
        return v.paused && !v.seeking && v.currentTime===0 && +$('overlay').dataset.poseMs===0 &&
          $('playerCount').textContent==='2'
      },null,{timeout:60000})
      if(i) await $('side').selectOption('left')
      await $('overlay').scrollIntoViewIfNeeded()
      const r=await $('overlay').boundingBox(),s=Math.min(r.width/640,r.height/360)
      await page.mouse.click(r.x+r.width/2+(x-320)*s,r.y+r.height/2-30*s)
      await $('badge').waitFor({state:'visible'})
      await $('play').click()
      await page.waitForFunction(n=>document.getElementById('events').childElementCount===n,i+1)
      assert(await $('pairOpen').isHidden())
      await $('play').click()
      if(!i) {
        await locate('举拍线索')
        await still('End')
        assert(await $('pairOpen').isHidden(),'one action cannot compare with itself')
      }
    }
    const labels=await rows.allTextContents()
    const [b,a]=await rows.evaluateAll(rows=>rows.map(row=>row.current.samples.map(s=>({
      t:s.t,pts:s.pts,values:s.metrics.map(m=>m.value)
    }))))
    assert.deepEqual(a[0].values,['90°'])
    assert.deepEqual(a.at(-1).values,['68°'])
    assert.deepEqual(b[0].values,['180°','40 像素'])
    assert.deepEqual(b.at(-1).values,['133°','94 像素'])
    assert(a[0].t<b.at(-1).t && b[0].t<a.at(-1).t)
    await locate('举拍线索')
    await still('End')
    await $('compareStart').click()
    await still('Start')
    await $('trail').uncheck()
    await $('addNote').click()
    await $('noteText').fill('对照前的举拍观察')
    const draft=await $('noteAt').textContent(),original=await page.evaluate(inspect)
    assert(draft.includes('举拍线索') && draft.includes(time(a.at(-1).t)))
    assert(original.bones[0] && original.pressed[0]==='true')
    async function restored() {
      await dialog.waitFor({state:'hidden'})
      await still('Start')
      assert.deepEqual(await page.evaluate(inspect),original)
      assert.deepEqual(await rows.allTextContents(),labels)
      assert.equal(await $('noteAt').textContent(),draft)
      assert.equal(await $('noteText').inputValue(),'对照前的举拍观察')
      for(const id of ['bones','analysis','speed','trail']) assert.equal(await $(id).isChecked(),id!=='trail')
      assert(await $('video').evaluate(v=>v.paused && v.playbackRate===.5))
      assert.equal(await $('pairDifference').textContent(),'')
      assert.equal(await $('pairGuide').textContent(),'')
    }
    async function choose() {
      await dialog.waitFor()
      assert(await dialog.evaluate(d=>d.open && d.matches(':modal')))
      assert.equal(await choices.count(),1)
      const text=await choices.textContent()
      assert(text.includes('跨步线索') && text.includes('左手') && !text.includes('举拍线索'))
      await choices.click()
      await $('pairView').waitFor()
    }
    async function verify(i,j,bones=true) {
      await page.waitForFunction(times=>['A','B'].every((k,index)=>
        document.getElementById('pair'+k+'Info').textContent.includes(times[index])),
      [time(a[i].t),time(b[j].t)],{timeout:10000}).catch(async()=>{
        throw Error(JSON.stringify([i,j,await $('pairStatus').textContent(),
          await $('pairAInfo').textContent(),await $('pairBInfo').textContent()]))
      })
      assert.match(await $('pairDifference').textContent(),/动作类型不同、持拍手不同/)
      assert.doesNotMatch(await $('pairExplanation').textContent(),/°|像素|比 A/)
      for(const [id,sample,title,hand] of [['A',a[i],'举拍线索','右手'],['B',b[j],'跨步线索','左手']]) {
        const key='pair'+id,info=(await $(key+'Info').textContent()).replace(/\s/g,'')
        assert((await $(key+'Title').textContent()).includes(title))
        assert(info.includes(hand) && sample.values.every(v=>info.includes(v.replace(/\s/g,''))),info)
        const [arm,leg]=people(sample.t)
        const marks=[arm[16],leg[28]].map(p=>[Math.round(p.x*640),Math.round(p.y*360)])
        const image=await $(key).evaluate(readCanvas,marks)
        assert.deepEqual(image.size,[640,360])
        assert(Math.abs(image.ratio-16/9)<.03)
        assert.equal(image.frame,Math.round(sample.pts*30/1e6),key+' frame number')
        assert.deepEqual(image.gold,[bones && id==='A',bones && id==='B'],key+' selected joints')
        if(!bones) assert.deepEqual(image.white,[true,true],key+' source wrist and ankle')
      }
    }
    const lastA=a.length-1,lastB=b.length-1
    await $('pairOpen').click()
    await choose()
    await verify(lastA,lastB)
    assert.equal(await $('pairAnchorA').inputValue(),String(lastA))
    assert.equal(await $('pairAnchorB').inputValue(),String(lastB))
    await $('pairBones').uncheck()
    await verify(lastA,lastB,false)
    await $('pairBones').check()
    await verify(lastA,lastB)
    await $('pairAnchorA').selectOption('0')
    await verify(0,lastB)
    await $('pairAnchorB').selectOption('0')
    await verify(0,0)
    // Playback inference may skip observations. A steps once, but B may skip
    // additional observations to arrive at the same relative source time.
    function matchingStep() {
      for(const tolerance of [0,1]) for(let i=0;i<lastA;i++) {
        const dt=a[i+1].pts-a[i].pts
        for(let j=0;j<lastB;j++) for(let next=j+1;next<=lastB;next++) {
          const other=b[next].pts-b[j].pts
          if(dt>b[lastB].pts-b[j].pts || other>a[lastA].pts-a[i].pts) continue
          if(Math.abs(dt-other)<=tolerance) return {i,j,next}
        }
      }
      assert.fail('no matching consecutive intervals in fixture')
    }
    const {i,j,next}=matchingStep()
    if(i) {await $('pairAnchorA').selectOption(String(i));await verify(i,0)}
    if(j) {await $('pairAnchorB').selectOption(String(j));await verify(i,j)}
    await $('pairNext').click()
    await verify(i+1,next)
    await $('pairPrev').click()
    await verify(i,j)
    await $('pairNext').click()
    await verify(i+1,next)
    await $('pairZero').click()
    await verify(i,j)
    // A single wrong source timestamp blocks the entire pair. Restore the
    // decoder and retry both, then supersede a pending seek and close mid-read.
    await page.evaluate(()=>{
      const decoders=window.detachedDecoders=[]
      const Native=window.VideoFrame
      window.VideoFrame=class extends Native {
        constructor(src,...args) {
          super(src,...args)
          if(src instanceof HTMLVideoElement && !src.id) {
            if(!decoders.includes(src)) decoders.push(src)
            this.decoder=src
          }
        }
        get timestamp() {
          if(this.decoder && window.wrong===this.decoder) {
            window.wrongCount++
            return super.timestamp+1
          }
          return super.timestamp
        }
      }
      window.wrongCount=0
    })
    await $('pairChange').click()
    await choose()
    await verify(lastA,lastB)
    await page.evaluate(()=>{
      const pts=document.getElementById('pairB').dataset.pts
      window.wrong=window.detachedDecoders.find(v=>Math.abs(v.currentTime*1e6-Number(pts))<1000)
      if(!window.wrong) throw Error('cannot find B decoder')
    })
    await $('pairAnchorA').selectOption('0')
    assert.match(await $('pairOffset').textContent(),/仍显示上次/)
    assert(!(await $('pairOffset').textContent()).includes('毫秒'))
    await verify(lastA,lastB)
    await $('pairRetry').waitFor({timeout:8000})
    assert((await page.evaluate(()=>window.wrongCount))>0)
    assert((await $('pairOffset').textContent()).includes('毫秒'))
    assert.equal(await $('pairAnchorA').inputValue(),String(lastA))
    await verify(lastA,lastB)
    await page.evaluate(()=>{
      window.wrong=null
      // The failed pair must be discarded. Reuse of either instance fails.
      for(const d of window.detachedDecoders) Object.defineProperty(d,'error',{value:{code:3}})
    })
    await $('pairRetry').click()
    await verify(0,lastB)
    await page.evaluate(()=>{
      const change=(k,i)=>{
        const select=document.getElementById('pairAnchor'+k)
        select.value=String(i)
        select.dispatchEvent(new Event('change'))
      }
      change('B',0)
      change('A',1)
      change('A',0)
    })
    await verify(0,0)
    await page.evaluate(()=>{
      const $=id=>document.getElementById(id)
      $('pairAnchorB').selectedIndex=1
      $('pairAnchorB').dispatchEvent(new Event('change'))
      $('pairClose').click()
    })
    await restored()
    assert(await page.evaluate(()=>window.detachedDecoders.length===4 &&
      window.detachedDecoders.every(v=>!v.hasAttribute('src')) &&
      ['A','B'].every(k=>document.getElementById('pair'+k).width===0)))
    console.log('PASS +1 us one-sided timeout, atomic retry, superseded seeks and decoder release')
    console.log('PASS overlapping actions, opposite hands, frame IDs, skeleton pixels, both anchors, next/previous')
    await page.setViewportSize({width:390,height:844})
    await $('pairOpen').press('Enter')
    await choose()
    await verify(lastA,lastB)
    assert(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth+1 &&
      ['pairA','pairB','pairAInfo','pairBInfo','pairAnchorA','pairAnchorB','pairClose'].every(id=>{
        const r=document.getElementById(id).getBoundingClientRect()
        return r.width>0 && r.left>=-1 && r.right<=innerWidth+1
      })))
    await $('pairChange').click()
    await choices.waitFor()
    assert.equal(await choices.count(),1)
    await page.keyboard.press('Escape')
    await restored()
    await $('saveNote').click()
    assert.equal(await page.locator('#noteList .locateNote').textContent(),time(a.at(-1).t))
    await $('play').click()
    await page.waitForFunction(()=>!document.getElementById('video').paused)
    assert(await $('pairOpen').isHidden())
    await $('play').click()
    assert.deepEqual(errors,[])
    console.log('PASS 390px, change, Escape, return to A start, original note and playback settings')
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
