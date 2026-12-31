// TEST-337. Real offline playback and two independently recorded actions.
// Only landmark replies on the in-memory marked clip are controlled.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const {movie,control}=require('./compare.cjs')
const people=require('./correct.cjs')

// The second person is horizontally mirrored, still right handed. Give the
// first a different endpoint without changing the timing of either movement.
function poses(people,title) {
  const leg=title==='跨步线索'
  return ms=>{
    const base=people(ms)[leg?1:0],center=leg?455:185
    if(title==='挥动线索') {
      const [dx,dy]=ms<960?[44,-80]:ms<1360?[68,-56]:[44,0]
      base[16].x=(185+dx)/640
      base[16].y=(150+dy)/360
    }
    const bodies=[185,455].map((x,i)=>base.map(p=>p && ({
      ...p,x:(x+(i?-1:1)*(640*p.x-center))/640
    })))
    if(leg && ms>=1220) bodies[0][28].x=255/640
    if(!leg && ms>=1360) bodies[0][16].x=245/640
    return bodies
  }
}

// The fixture's projected angles, independent of the application's metrics.
function angle(title,person,t) {
  if(title==='跨步线索') return t<1060?180:t<1220?154:person?133:135
  if(t<960) return title==='挥动线索'?68:90
  return t<1360?117:person?68:90
}

function gold(canvas,[x,y]) {
  const pixels=canvas.getContext('2d').getImageData(x-4,y-4,9,9).data
  for(let i=0;i<pixels.length;i+=4) {
    if(pixels[i]>240 && pixels[i+1]>205 && pixels[i+1]<245 &&
      pixels[i+2]<155 && pixels[i+3]>190) return true
  }
  return false
}

// Pick a step that actually changes A's reading. A dropped observation on B
// may require a different anchor. Use measured source times, not frame counts.
function step(a,b) {
  for(let i=0;i<a.length-1;i++) {
    if(a[i].angle===a[i+1].angle) continue
    for(let j=0;j<b.length-1;j++) {
      const high=Math.min(a.at(-1).pts-a[i].pts,b.at(-1).pts-b[j].pts)
      const dt=a[i+1].pts-a[i].pts
      if(dt>high) continue
      const k=b.findIndex((s,n)=>n>j && s.pts-b[j].pts<=high && Math.abs(s.pts-b[j].pts-dt)<=1)
      if(k>=0) return {i,j,k}
    }
  }
  assert.fail('no matching observation step in fixture')
}

async function exercise(page,url,clip,title) {
  const spec=JSON.stringify({name:clip.name,size:clip.buffer.length})
  await page.addInitScript({content:'('+control+')('+spec+',('+poses+')('+people+','+JSON.stringify(title)+'))'})
  await page.goto(url)
  const $=id=>page.locator('#'+id),rows=page.locator('#events>div')
  const leg=title==='跨步线索',joint=leg?'右膝':'右肘'
  const acts=[]
  await $('file').setInputFiles(clip)
  await $('rate').selectOption('0.5')
  for(const [person,x] of [185,455].entries()) {
    if(person) await $('video').evaluate(v=>{v.currentTime=0})
    await page.waitForFunction(()=>{
      const $=id=>document.getElementById(id),v=$('video')
      return v.paused && !v.seeking && v.currentTime===0 && +$('overlay').dataset.poseMs===0 &&
        $('playerCount').textContent==='2'
    },null,{timeout:60000})
    await $('overlay').scrollIntoViewIfNeeded()
    const r=await $('overlay').boundingBox(),scale=Math.min(r.width/640,r.height/360)
    await page.mouse.click(r.x+r.width/2+(x-320)*scale,r.y+r.height/2-30*scale)
    await $('badge').waitFor({state:'visible'})
    await $('play').click()
    await page.waitForFunction(n=>document.getElementById('events').childElementCount===n,person+1)
    await $('play').click()
    assert((await rows.first().textContent()).includes(title))
    const times=await rows.first().evaluate(row=>row.current.samples.map(({pts,t})=>({pts,t})))
    const samples=times.map(({pts,t})=>{
      const p=poses(people,title)(t)[person][leg?28:16]
      return {pts,t,angle:angle(title,person,t),point:[Math.round(p.x*640),Math.round(p.y*360)]}
    })
    acts.push(samples)
  }
  const [a,b]=acts
  assert.deepEqual(acts.map(s=>s.at(-1).angle),leg?[135,133]:[90,68])
  assert.equal(a[0].angle,b[0].angle)
  async function verify(left,right,bones=true) {
    await page.waitForFunction(pts=>{
      const $=id=>document.getElementById(id)
      return !$('pairView').hidden && !$('pairView').hasAttribute('aria-busy') &&
        ['A','B'].every((k,i)=>+$('pair'+k).dataset.pts===pts[i])
    },[left.pts,right.pts],{timeout:10000}).catch(async()=>{
      throw Error('unconfirmed pair '+await $('pairStatus').textContent())
    })
    assert(await $('pairExplanation').isVisible())
    for(const [id,sample] of [['A',left],['B',right]]) {
      const info=await $('pair'+id+'Info').textContent()
      assert(info.includes('右手') && info.includes(sample.angle+'°'),info)
      if(leg) assert(info.includes('像素'))
      assert.equal(await $('pair'+id).evaluate(gold,sample.point),bones)
    }
    const x=left.angle,y=right.angle,d=y-x
    const expected=d===0?'A、B 的'+joint+'投影角都显示为 '+x+'°。':
      'A 的'+joint+'投影角为 '+x+'°，B 为 '+y+'°，B 比 A '+(d>0?'大':'小')+' '+Math.abs(d)+'°。'
    const compact=s=>s.replace(/\s/g,'')
    const text=await $('pairDifference').textContent()
    assert.equal(compact(text),compact(expected))
    const guide=await $('pairGuide').textContent()
    for(const word of leg?['膝','双踝']:['腕','肩',title.slice(0,2)]) assert(guide.includes(word),guide)
    assert.match(await $('pairLimit').textContent(),/机位/)
  }
  async function open(person) {
    // Rows are newest first. Both have the same title and hand.
    await rows.nth(1-person).getByRole('button',{name:/^定位/}).click()
    await page.locator('#compareEnd[aria-pressed=true]').waitFor()
    await $('pairOpen').click()
    await page.locator('#pairChoices button[data-row]').click()
    await verify(acts[person].at(-1),acts[1-person].at(-1))
  }
  async function close() {
    await $('pairClose').click()
    await $('pair').waitFor({state:'hidden'})
    for(const id of ['pairDifference','pairGuide']) assert.equal((await $(id).textContent()).trim(),'')
    assert(await $('pairLimit').isHidden())
    assert.equal(await rows.count(),2)
  }
  await open(0)
  await $('pairBones').uncheck()
  await verify(a.at(-1),b.at(-1),false)
  await $('pairBones').check()
  await verify(a.at(-1),b.at(-1))
  if(title==='挥动线索') {
    const confirmed=await $('pairExplanation').textContent()
    await page.evaluate(()=>{
      const Frame=window.VideoFrame
      window.hold=true
      window.blocked=0
      window.VideoFrame=class extends Frame {
        constructor(src,...args) {
          super(src,...args)
          this.detached=src instanceof HTMLVideoElement && !src.id
        }
        get timestamp() {
          if(this.detached && window.hold) {
            window.blocked++
            return super.timestamp+1
          }
          return super.timestamp
        }
      }
    })
    await $('pairAnchorA').selectOption('0')
    await page.waitForFunction(()=>window.blocked>1)
    assert.match(await $('pairOffset').textContent(),/仍显示上次/)
    assert.equal(await $('pairExplanation').textContent(),confirmed)
    await $('pairRetry').waitFor({timeout:8000})
    assert.equal(await $('pairExplanation').textContent(),confirmed)
    await verify(a.at(-1),b.at(-1))
    await page.evaluate(()=>{window.hold=false})
    await $('pairRetry').click()
    await verify(a[0],b.at(-1))
    assert.notEqual(await $('pairExplanation').textContent(),confirmed)
    await $('pairAnchorA').selectOption(String(a.length-1))
    await verify(a.at(-1),b.at(-1))
  }
  await $('pairAnchorB').selectOption('0')
  await verify(a.at(-1),b[0])
  await $('pairAnchorA').selectOption('0')
  await verify(a[0],b[0])
  const {i,j,k}=step(a,b)
  if(i) {await $('pairAnchorA').selectOption(String(i));await verify(a[i],b[0])}
  if(j) {await $('pairAnchorB').selectOption(String(j));await verify(a[i],b[j])}
  await $('pairNext').click()
  await verify(a[i+1],b[k])
  await $('pairPrev').click()
  await verify(a[i],b[j])
  await close()
  await page.setViewportSize({width:390,height:844})
  await open(1)
  assert(await page.evaluate(()=>['pair','pairExplanation','pairDifference','pairGuide','pairLimit'].every(id=>{
    const node=document.getElementById(id),r=node.getBoundingClientRect()
    return r.width>0 && r.left>=-1 && r.right<=innerWidth+1 && node.scrollWidth<=node.clientWidth+1
  })))
  await close()
  console.log('PASS',title,'reversed difference, equal readings, re-anchor, step, bones, 390px and close')
}

async function run() {
  assert.equal(process.argv.length,3,'node tests/live/explain.cjs <standalone.html>')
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
    for(const title of ['举拍线索','挥动线索','跨步线索']) {
      const page=await ctx.newPage()
      page.on('pageerror',e=>errors.push(e.message))
      page.on('websocket',()=>errors.push('unexpected websocket'))
      try {await exercise(page,url,clip,title)} finally {await page.close()}
    }
    assert.deepEqual(errors,[])
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
