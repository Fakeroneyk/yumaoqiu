// TEST-313. Exercise the real page callbacks with controlled worker replies.
// No model, media, browser or output files. This does not measure inference.
'use strict'
const {test}=require('node:test')
const assert=require('node:assert/strict')
const {readFileSync}=require('node:fs')
const {join}=require('node:path')
const vm=require('node:vm')

const noop=()=>{}
const tick=()=>new Promise(resolve=>setImmediate(resolve))
const person=Array(33)
for(const [i,x,y] of [[11,-25,-50],[12,25,-50],[23,-25,50],[24,25,50]]) {
  person[i]={x:.5+x/1920,y:.5+y/1080,visibility:.99,presence:.99}
}

async function page() {
  const segments=[]
  let start
  const ctx=new Proxy({
    clearRect(){ segments.length=0 },
    moveTo(x,y){ start=[x,y] },
    lineTo(x,y){ segments.push([...start,x,y].map(Math.round)) }
  },{get:(obj,name)=>name==='getExtension'?()=>null:obj[name]??noop})
  const nodes={},workers={}
  const element=()=>({dataset:{},style:{},attributes:new Map(),append:noop,prepend:noop,replaceChildren:noop,
    setAttribute(k,v){ this.attributes.set(k,String(v)) },
    removeAttribute(k){ this.attributes.delete(k) },
    hasAttribute(k){ return this.attributes.has(k) },
    set hidden(v){ if(v) this.setAttribute('hidden',''); else this.removeAttribute('hidden') },
    get hidden(){ return this.hasAttribute('hidden') },
    setPointerCapture(id){ this.capture=id },
    hasPointerCapture(id){ return this.capture===id },
    releasePointerCapture(id){ if(this.hasPointerCapture(id)) delete this.capture },
    set textContent(value) { this.text=String(value) },
    get textContent() { return this.text??'' },
    getContext:()=>ctx,checked:true})
  const $=id=>nodes[id]??=element()
  const overlay=$('overlay'),video=$('video')
  $('selectionBox').hidden=true
  let watch,uid=0
  Object.assign(overlay,{width:1920,height:1080,clientWidth:1920,clientHeight:1080})
  Object.assign(video,{videoWidth:1920,videoHeight:1080,duration:80,currentTime:0,
    seeking:false,paused:true,readyState:2,pause:noop,load:noop,
    requestVideoFrameCallback:f=>{watch=f;return 1},cancelVideoFrameCallback:noop})
  $('side').value='right'
  class Worker {
    frames=[]
    postMessage(d) {
      if(d.kind) workers[d.kind]=this
      else if(d.frame) this.frames.push(d)
    }
    terminate() { this.stopped=true }
    emit(data) { this.onmessage({data}) }
    reply(result) {
      const frame=this.frames.shift()
      assert.ok(frame,'worker needs a pending frame')
      const {ms,epoch,seq}=frame
      this.emit({ms,epoch,seq,local:Boolean(frame.crop),...result})
    }
  }
  const world=vm.createContext({
    Worker,Blob,atob,console:{warn:noop},devicePixelRatio:1,window:{},performance,
    document:{getElementById:$,createElement:element,querySelector:element},
    offline:{model:'',wasm:'',vision:'',loader:'',shuttle:'',worker:''},
    URL:{createObjectURL:()=>String(++uid),revokeObjectURL:noop},
    ResizeObserver:class { observe() {} },createImageBitmap:async()=>({close:noop})
  })
  for(const name of ['form.js','focus.js','app.js']) {
    const path=join(__dirname,'../../components/rl_live',name)
    vm.runInContext(readFileSync(path,'utf8'),world,{filename:name})
  }
  async function open() {
    video.currentTime=0
    $('file').onchange({target:{files:[{name:'sample'}]}})
    video.onloadeddata()
    await tick()
  }
  async function next(ms) {
    video.currentTime=ms/1000
    watch(0,{mediaTime:ms/1000})
    await tick()
  }
  function pointer(kind,offsetX,offsetY) {
    const handler=overlay['on'+kind]
    assert.equal(typeof handler,'function','missing overlay handler for '+kind)
    handler.call(overlay,{offsetX,offsetY,button:0,pointerId:1,isPrimary:true,preventDefault:noop})
  }
  const click=(x=960,y=540)=>pointer('click',x,y)
  const {pose,shuttle}=workers
  pose.emit({ready:true,mode:'CPU'})
  shuttle.emit({ready:true,mode:'pixel'})
  await open()
  return {$,video,pose,shuttle,open,next,click,segments,pointer}
}

test('a paused hand change updates the badge without waiting for another frame',async()=>{
  const {$,pose,click}=await page()
  pose.reply({poses:[person]})
  click()
  assert.equal($('badge').hidden,false)
  assert.match($('badge').textContent,/右手/)
  $('side').value='left'
  $('side').onchange()
  assert.equal($('badge').hidden,false)
  assert.match($('badge').textContent,/左手/)
})

test('a delayed local search cannot lock a later arrival at the same point',async()=>{
  const {$,video,pose,click,next}=await page()
  pose.reply({poses:[]})
  click()
  await tick()
  assert.ok(pose.frames[0].crop)
  video.paused=false
  await next(400)
  pose.reply({poses:[]})
  await next(440)
  pose.reply({poses:[person]})
  assert.equal($('playerCount').textContent,'1')
  assert.equal($('badge').hidden,true)
  assert.equal($('release').disabled,true)
  click()
  assert.equal($('badge').hidden,false)
})

for(const [ms,count,locks] of [[220,1,true],[221,1,false],[100,2,false]]) {
  test('after an empty pose, '+count+' nearby at '+ms+' ms, lock '+locks,async()=>{
    const {$,video,pose,click,next}=await page()
    const offset=dx=>person.map(p=>({...p,x:p.x+dx/1920}))
    pose.reply({poses:[person]})
    click()
    assert.equal($('badge').hidden,false)
    video.paused=false
    await next(40)
    pose.reply({poses:[]})
    assert.equal($('badge').hidden,true)
    assert.match($('lock').textContent,/暂停/)
    await next(ms)
    assert.equal(Boolean(pose.frames[0].crop),ms<=220)
    pose.reply({poses:[offset(18),offset(-18)].slice(0,count)})
    assert.equal($('playerCount').textContent,String(count))
    assert.equal($('badge').hidden,!locks)
    assert.equal($('release').disabled,!locks)
  })
}

for(const change of ['seek','replace']) for(const failed of [false,true]) {
  test(change+' ignores an old '+(failed?'error':'pose')+' and accepts the new frame',async()=>{
    const {$,video,pose,open}=await page()
    if(change==='replace') await open()
    else {
      video.seeking=true
      video.onseeking()
      video.currentTime=2
      video.seeking=false
      video.onseeked()
    }
    pose.reply(failed ? {failed:true,detail:'old frame'} : {poses:[person]})
    await tick()
    assert.equal($('poseState').dataset.state,'ready')
    assert.equal($('playerCount').textContent,'0')
    assert.ok(!pose.stopped)
    assert.equal(pose.frames[0].ms,video.currentTime*1000)
    pose.reply({poses:[person]})
    assert.equal($('playerCount').textContent,'1')
  })
}

test('disabling both ball layers invalidates an outstanding speed on re-enable',async()=>{
  const {$,shuttle}=await page()
  const speed=value=>({ball:{point:{x:.5,y:.5},trail:[],speed:value}})
  $('trail').checked=$('speed').checked=false
  $('speed').onchange()
  $('speed').checked=true
  $('speed').onchange()
  shuttle.reply(speed(333))
  await tick()
  assert.equal($('hud').hidden,true)
  assert.equal($('speedValue').textContent,'—')
  shuttle.reply(speed(555))
  assert.equal($('hud').hidden,false)
  assert.equal($('speedValue').textContent,'555')
})

// M3.12. Full and local detections share one timestamp and source coordinates.
const shifted=dx=>person.map(p=>({...p,x:p.x+dx/1920}))

test('a click cannot discard an in-flight cut or keep a pre-cut skeleton clickable',async()=>{
  const {$,click,video,pose,next}=await page()
  pose.reply({poses:[person]})
  video.paused=false
  await next(80)
  click()
  assert.equal($('badge').hidden,false)
  pose.reply({poses:[shifted(6)],cut:true})
  assert.equal($('badge').hidden,true)
  assert.equal($('playerCount').textContent,'0')
  await next(120)
  pose.reply({poses:[shifted(7)]})
  assert.equal($('badge').hidden,true)
  assert.equal($('playerCount').textContent,'1')
  assert.equal($('release').disabled,true)
})
for(const sign of [-1,1]) {
  test('a wide detection cannot absorb both local candidates, order '+sign,async()=>{
    const {$,click,pose}=await page()
    pose.reply({poses:[]})
    click()
    await tick()
    pose.reply({poses:[person],zoom:[shifted(20*sign),shifted(-20*sign)]})
    assert.equal($('badge').hidden,true)
    assert.equal($('playerCount').textContent,'2')
    assert.equal($('release').disabled,true)
  })
}
const hasLine=(segments,...coords)=>segments.some(s=>s.every((v,i)=>v===coords[i]))
function checkCrop(frame,x) {
  assert.ok(frame?.crop,'expected a local pose check')
  const {x:left,y:top,w,h}=frame.crop
  assert.ok(Math.abs((left+w/2)*1920-x)<1,'crop follows the selected player')
  assert.ok(Math.abs((top+h/2)*1080-540)<1)
}
async function shortMiss() {
  const p=await page()
  const {pose,click,video,next,$}=p
  pose.reply({poses:[person,shifted(360)]})
  click()
  assert.equal($('badge').hidden,false)
  video.paused=false
  await next(40)
  pose.reply({poses:[shifted(360)]})
  assert.equal($('badge').hidden,true)
  assert.equal($('playerCount').textContent,'1')
  await next(80)
  checkCrop(pose.frames[0],960)
  return p
}

test('M3.12 a short miss recovers from zoom while the other full-frame skeleton keeps moving',async()=>{
  const {$,pose,next,segments}=await shortMiss()
  pose.reply({poses:[shifted(360)],zoom:[shifted(10)]})
  assert.equal($('badge').hidden,false)
  assert.equal($('overlay').dataset.selectedView,'zoom')
  assert.equal($('playerCount').textContent,'2')
  assert.ok(hasLine(segments,945,490,995,490))
  assert.ok(hasLine(segments,1295,490,1345,490))
  await next(120)
  checkCrop(pose.frames[0],970)
  pose.reply({poses:[shifted(400)],zoom:[shifted(20)]})
  assert.equal($('playerCount').textContent,'2')
  assert.ok(hasLine(segments,1335,490,1385,490))
  assert.ok(!hasLine(segments,1295,490,1345,490))
})

test('M3.12 tapping a second full-frame player moves the local check off the old target',async()=>{
  const {$,pose,next,click}=await shortMiss()
  pose.reply({poses:[person,shifted(360)],zoom:[person]})
  assert.equal($('badge').hidden,false)
  click(1320,540)
  assert.equal($('badge').hidden,false)
  await next(120)
  checkCrop(pose.frames[0],1320)
  pose.reply({poses:[person],zoom:[shifted(365)]})
  assert.equal($('badge').hidden,false)
  assert.equal($('playerCount').textContent,'2')
})

test('M3.12 the same shoulders and hips in both views count once',async()=>{
  const {$,pose}=await shortMiss()
  pose.reply({poses:[shifted(360),person],zoom:[shifted(6)]})
  assert.equal($('playerCount').textContent,'2')
  assert.equal($('badge').hidden,false)
})

test('M3.12 two nearby people split across the views cannot revive a lost lock',async()=>{
  const {$,pose}=await shortMiss()
  pose.reply({poses:[shifted(-25)],zoom:[shifted(25)]})
  assert.equal($('badge').hidden,true)
  assert.equal($('release').disabled,true)
  assert.equal($('playerCount').textContent,'2')
})

const flight={ball:{point:{x:.25,y:.25},trail:[{x:.2,y:.25},{x:.25,y:.25}],speed:612}}
function checkFlight({$,segments}) {
  assert.equal($('hud').hidden,false)
  assert.equal($('speedValue').textContent,'612')
  assert.ok(hasLine(segments,384,270,480,270),'ball trail still drawn')
}
test('M3.12 an empty tap and its failed local check preserve the current trail and speed',async()=>{
  const p=await page()
  p.pose.reply({poses:[person]})
  p.shuttle.reply(flight)
  checkFlight(p)
  p.click(520,540)
  await tick()
  checkFlight(p)
  checkCrop(p.pose.frames[0],520)
  p.pose.reply({poses:[person],zoom:[]})
  assert.equal(p.$('badge').hidden,true)
  checkFlight(p)
})

test('M3.12 releasing a localized player preserves the ball layer',async()=>{
  const p=await shortMiss()
  p.pose.reply({poses:[person],zoom:[person]})
  p.shuttle.reply(flight)
  checkFlight(p)
  assert.equal(p.$('release').disabled,false)
  p.$('release').onclick()
  await tick()
  assert.equal(p.$('badge').hidden,true)
  checkFlight(p)
})

for(const delay of [120,221]) {
  test('M3.12 a delayed reply can restore a unique target for '+delay+' ms only when fresh',async()=>{
    const {$,click,video,pose,next}=await page()
    pose.reply({poses:[person]})
    click()
    video.paused=false
    await next(120)
    await next(120+delay)
    assert.equal($('badge').hidden,true)
    assert.equal($('playerCount').textContent,'0')
    pose.reply({poses:[person]})
    assert.equal($('badge').hidden,delay>220)
    assert.equal($('release').disabled,delay>220)
  })
}

for(const cut of [false,true]) {
  test('M3.12 drop selection across '+(cut?'a scene cut':'two incoming people'),async()=>{
    const {$,click,video,pose,next}=await page()
    pose.reply({poses:[person]})
    click()
    video.paused=false
    await next(70)
    pose.reply({poses:cut?[person]:[shifted(4),shifted(72)],cut})
    assert.equal($('badge').hidden,true)
    assert.equal($('release').disabled,true)
    assert.equal($('playerCount').textContent,cut?'1':'2')
  })
}

// TEST-317. The drag is in CSS pixels. Worker replies use the full source frame.
const topLeft=[855,390], bottomRight=[1065,790]
function beginBox(p,from=topLeft,to=bottomRight) {
  p.pointer('pointerdown',...from)
  p.pointer('pointermove',...to)
  assert.equal(p.$('selectionBox').hidden,false)
}
function drawBox(p,from=topLeft,to=bottomRight) {
  beginBox(p,from,to)
  p.pointer('pointerup',...to)
  assert.equal(p.$('selectionBox').hidden,true)
  p.click(...to) // The synthetic click following a completed drag is not a second choice.
}
function checkSearch(p) {
  assert.equal(p.pose.frames.length,1)
  const {search,ms}=p.pose.frames[0]
  assert.ok(search,'a paused retry is tagged with the original selection')
  assert.equal(search.ms,ms)
  return search
}
function unselected(p) {
  assert.equal(p.$('badge').hidden,true)
  assert.equal(p.$('release').disabled,true)
}

test('M3.15 a visible player is selected on release without re-selecting the far corner',async()=>{
  const p=await page()
  p.pose.reply({poses:[person,shifted(350)]})
  p.shuttle.reply(flight)
  drawBox(p)
  await tick()
  assert.equal(p.$('badge').hidden,false)
  assert.equal(p.$('release').disabled,false)
  assert.equal(p.pose.frames.length,0)
  assert.equal(p.$('playerCount').textContent,'2')
  checkFlight(p)
})

test('M3.15 reverse drag for an unseen player sends one normalized full-body box',async()=>{
  const p=await page()
  p.pose.reply({poses:[shifted(350)]})
  drawBox(p,bottomRight,topLeft)
  await tick()
  const {box}=checkSearch(p)
  assert.ok(box)
  for(const [k,v] of Object.entries({x:855/1920,y:390/1080,w:210/1920,h:400/1080})) {
    assert.ok(Math.abs(box[k]-v)<1e-6,'normalized '+k)
  }
  p.pose.reply({poses:[shifted(350)],zoom:[person]})
  await tick()
  assert.equal(p.pose.frames.length,0)
  assert.equal(p.$('badge').hidden,false)
  assert.equal(p.$('overlay').dataset.selectedView,'zoom')
  assert.equal(p.$('playerCount').textContent,'2')
})

for(const [scene,poses] of [['two inside',[shifted(-40),shifted(40)]],
    ['neighbor outside',[shifted(116)]]]) {
  test('M3.15 no box selection for '+scene+' even on a local retry',async()=>{
    const p=await page()
    p.pose.reply({poses})
    drawBox(p)
    await tick()
    unselected(p)
    if(p.pose.frames.length) {
      assert.ok(checkSearch(p).box)
      p.pose.reply({poses,zoom:poses})
      unselected(p)
    }
  })
}

test('M3.15 a small hand motion leaves the choice to the normal click',async()=>{
  const p=await page()
  p.pose.reply({poses:[person]})
  p.pointer('pointerdown',960,540)
  p.pointer('pointermove',962,541)
  assert.equal(p.$('selectionBox').hidden,true)
  p.pointer('pointerup',962,541)
  unselected(p)
  p.click(962,541)
  assert.equal(p.$('badge').hidden,false)
})

for(const pending of [true,false]) {
  test('M3.15 a narrow drag supersedes a '+(pending?'pending':'confirmed')+' choice',async()=>{
    const p=await page()
    p.pose.reply({poses:pending?[]:[person]})
    p.shuttle.reply(flight)
    p.click()
    await tick()
    if(pending) checkSearch(p)
    else assert.equal(p.$('badge').hidden,false)
    drawBox(p,[1300,390],[1308,790])
    assert.match(p.$('lock').textContent,/太小/)
    assert.equal(p.$('overlay').hasAttribute('aria-busy'),false)
    unselected(p)
    if(pending) {
      p.pose.reply({poses:[],zoom:[person]})
      await tick()
      if(p.pose.frames.length) {
        assert(!p.pose.frames[0].search)
        p.pose.reply({poses:[person]})
      }
    }
    assert.match(p.$('lock').textContent,/太小/)
    unselected(p)
    checkFlight(p)
  })
}

for(const action of ['cancel','seek']) {
  test('M3.15 '+action+' during a drag removes the box and invalidates release',async()=>{
    const p=await page()
    p.pose.reply({poses:[person]})
    beginBox(p)
    if(action==='cancel') p.pointer('pointercancel',...bottomRight)
    else {
      p.video.seeking=true
      p.video.onseeking()
    }
    assert.equal(p.$('selectionBox').hidden,true)
    p.pointer('pointerup',...bottomRight)
    await tick()
    unselected(p)
    assert.equal(p.pose.frames.length,0)
  })
}

test('M3.14 an empty paused tap posts a point search for that exact video time',async()=>{
  const p=await page()
  p.pose.reply({poses:[]})
  await p.next(640)
  p.pose.reply({poses:[]})
  p.click(720,540)
  await tick()
  const search=checkSearch(p)
  assert.equal(search.ms,640)
  assert.equal(search.x,720/1920)
  assert.equal(search.y,.5)
  assert.ok(!search.box)
  p.pose.reply({poses:[],zoom:[shifted(-240)]})
  assert.equal(p.$('badge').hidden,false)
})

for(const action of ['play','replace']) {
  test('M3.14 '+action+' invalidates a paused selection even within 220 ms',async()=>{
    const p=await page()
    p.pose.reply({poses:[]})
    p.click()
    await tick()
    assert.equal(p.pose.frames.length,1)
    if(action==='play') {
      p.video.paused=false
      p.video.onplay()
      await p.next(40)
    } else await p.open()
    p.pose.reply({poses:[],zoom:[person]})
    await tick()
    unselected(p)
    if(action==='play') await p.next(80)
    assert.ok(p.pose.frames[0])
    assert.ok(!p.pose.frames[0].search)
    p.pose.reply({poses:[person]})
    unselected(p)
    assert.equal(p.$('playerCount').textContent,'1')
  })
}
