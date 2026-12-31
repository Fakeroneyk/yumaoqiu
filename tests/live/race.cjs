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

async function page(gpu=false) {
  const segments=[]
  let start
  const ctx=new Proxy({
    clearRect(){ segments.length=0 },
    moveTo(x,y){ start=[x,y] },
    lineTo(x,y){ segments.push([...start,x,y].map(Math.round)) }
  },{get:(obj,name)=>name==='getExtension'?()=>null:obj[name]??noop})
  const nodes={},workers={}
  const element=()=>({dataset:{},style:{},attributes:new Map(),childNodes:[],focus:noop,
    showModal(){ this.open=true }, close(){ this.open=false },
    append(...nodes){ this.childNodes.push(...nodes) },
    prepend(...nodes){
      for(const node of nodes) node.parentNode=this
      this.childNodes.unshift(...nodes)
    },
    get lastChild(){ return this.childNodes.at(-1) },
    remove(){ this.parentNode.childNodes=this.parentNode.childNodes.filter(n=>n!==this) },
    scrollIntoView:noop,
    replaceChildren(...nodes){ this.childNodes=nodes },
    get children(){ return this.childNodes.filter(n=>typeof n==='object') },
    get childElementCount(){ return this.children.length },
    setAttribute(k,v){ this.attributes.set(k,String(v)) },
    removeAttribute(k){ this.attributes.delete(k) },
    hasAttribute(k){ return this.attributes.has(k) },
    set hidden(v){ if(v) this.setAttribute('hidden',''); else this.removeAttribute('hidden') },
    get hidden(){ return this.hasAttribute('hidden') },
    setPointerCapture(id){ this.capture=id },
    hasPointerCapture(id){ return this.capture===id },
    releasePointerCapture(id){ if(this.hasPointerCapture(id)) delete this.capture },
    set textContent(value) { this.replaceChildren(String(value)) },
    get textContent() { return this.childNodes.map(n=>typeof n==='string'?n:n.textContent).join('') },
    getContext:kind=>gpu && kind==='webgl2'?{
      getExtension:id=>id==='WEBGL_debug_renderer_info'?{UNMASKED_RENDERER_WEBGL:1}:null,
      getParameter:()=>'test GPU'
    }:ctx,checked:true})
  const $=id=>nodes[id]??=element()
  const overlay=$('overlay'),video=$('video')
  $('pauseOnLoss').checked=false
  $('lossHud').hidden=true
  $('selectionBox').hidden=true
  $('replayHud').hidden=true
  $('rate').value='1'
  let watch,uid=0
  Object.assign(overlay,{width:1920,height:1080,clientWidth:1920,clientHeight:1080})
  Object.assign(video,{videoWidth:1920,videoHeight:1080,duration:80,currentTime:0,
    seeking:false,paused:true,readyState:2,playbackRate:1,load:noop,
    pause(){
      if(this.paused) return
      this.paused=true
      queueMicrotask(()=>this.onpause())
    },
    async play(){
      if(!this.paused) return
      this.paused=false
      await Promise.resolve()
      this.onplay()
    },
    requestVideoFrameCallback:f=>{watch=f;return 1},cancelVideoFrameCallback:noop})
  $('side').value='right'
  class Worker {
    frames=[]
    postMessage(d) {
      if(d.kind) workers[d.kind]=this
      else if(d.file) workers.timeline=this
      else if(d.frame) this.frames.push(d)
      else if(d.name==='sample') workers.digest=this
    }
    terminate() { this.stopped=true }
    emit(data) { this.onmessage({data}) }
    reply(result) {
      const frame=this.frames.shift()
      assert.ok(frame,'worker needs a pending frame')
      const {ms,epoch,seq}=frame
      this.emit({ms,epoch,seq,refine:frame.refine,local:Boolean(frame.crop),...result})
    }
  }
  const animations=[]
  let sourceTime=v=>Math.round(v.currentTime*1e6)
  const world=vm.createContext({
    requestAnimationFrame:fn=>animations.push(fn),
    Worker,Blob,atob,AbortController,setTimeout:(fn,ms)=>setTimeout(fn,ms).unref(),clearTimeout,
    VideoFrame:class {
      constructor(v) {
        this.timestamp=sourceTime(v)
        this.rotation=v.rotation||0
        this.displayWidth=v.decodedWidth??v.videoWidth
        this.displayHeight=v.decodedHeight??v.videoHeight
      }
      close() {}
    },console:{warn:noop},devicePixelRatio:1,window:{},performance,
    crypto:require('node:crypto').webcrypto,TextDecoder,TextEncoder,
    document:{getElementById:$,createElement:element,querySelector:element},
    offline:{model:'',wasm:'',vision:'',loader:'',shuttle:'',worker:'',digest:'',timeline:''},
    URL:{createObjectURL:()=>String(++uid),revokeObjectURL:noop},
    ResizeObserver:class { observe() {} },createImageBitmap:async()=>({close:noop})
  })
  for(const name of ['form.js','focus.js','notes.js','correct.js','compare.js','pair.js','step.js','app.js']) {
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
  pose.emit({ready:true,mode:gpu?'GPU':'CPU'})
  shuttle.emit({ready:true,mode:'pixel'})
  await open()
  return {$,video,pose,shuttle,workers,open,next,click,segments,pointer,document:world.document,window:world.window,listener:()=>watch,
    paint:async()=>{for(const fn of animations.splice(0)) fn(0);await tick()},
    sourceTime:fn=>{sourceTime=fn},
    scanner:analyse=>{world.RallyCorrect={...world.RallyCorrect,analyse}},
    bitmapFactory:fn=>{world.createImageBitmap=fn}}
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

// TEST-319. Only the right arm differs once the shoulder/hip centers overlap.
const low=[75,0], mid=[85,-30], high=[55,-100]
function arm(dx,wrist) {
  const points=shifted(dx)
  for(const [i,[x,y]] of [[14,[75,-50]],[16,wrist]]) {
    points[i]={x:.5+(x+dx)/1920,y:.5+y/1080,visibility:.99,presence:.99}
  }
  return points
}
function readings(p) {
  return p.$('metrics').children.map(row=>row.children[0].textContent)
}
function stopped(p,bookmarks=0) {
  const $=p.$
  assert.deepEqual({
    selected:!$('badge').hidden,canRelease:!$('release').disabled,metrics:readings(p),
    raised:$('phase').textContent.includes('举拍线索'),bookmarks:$('events').childElementCount
  },{selected:false,canRelease:false,metrics:['—','—','—'],raised:false,bookmarks})
}
async function startArms(poses) {
  const p=await page()
  p.pose.reply({poses})
  p.shuttle.reply(flight)
  p.click()
  assert.equal(p.$('badge').hidden,false)
  assert.equal(readings(p)[0],'90°')
  p.video.paused=false
  return p
}
async function observeArms(p,ms,poses,zoom=[]) {
  await p.next(ms)
  p.pose.reply({poses,zoom})
  p.shuttle.reply(flight)
}
for(const gap of [false,true]) for(const sign of [1,-1]) {
  test('M3.17/18 reject a shared match, direction '+sign+', gap '+gap,async()=>{
    const a=arm(0,low), b=arm(90*sign,high)
    const p=await startArms(sign===1?[a,b]:[b,a])
    if(gap) await observeArms(p,40,[])
    const incoming=[arm(57*sign,high)]
    if(sign===1) await observeArms(p,90,incoming)
    else await observeArms(p,90,[],incoming)
    stopped(p)
    checkFlight(p)
    assert.equal(p.$('playerCount').textContent,'1')
    p.click(960+57*sign,540)
    assert.equal(p.$('badge').hidden,false)
    assert.equal(readings(p)[0],'68°')
    assert.equal(p.$('events').childElementCount,0)
  })
}

for(const scene of ['B only','B after gap','A then B','B then A']) {
  test('M3.17/18 crossing cannot finish the selected arm movement: '+scene,async()=>{
    const p=await startArms([arm(0,low),arm(166,high)])
    const a=arm(0,mid), b=arm(16,high)
    await observeArms(p,100,[a,arm(94,high)])
    assert.equal(readings(p)[0],'117°')
    if(scene==='B after gap') {
      await observeArms(p,160,[])
      assert.equal(p.$('badge').hidden,true)
      assert.deepEqual(readings(p),['—','—','—'])
    }
    await observeArms(p,200,scene==='A then B'?[a,b]:scene==='B then A'?[b,a]:[b])
    stopped(p)
    checkFlight(p)
    assert.ok(Number(p.$('playerCount').textContent)>=1)
    // Once they separate, never resume automatically. A fresh tap may select B.
    await observeArms(p,260,[a,arm(190,high)])
    stopped(p)
    p.click(1150,540)
    assert.equal(p.$('badge').hidden,false)
    assert.equal(readings(p)[0],'68°')
    assert.equal(p.$('events').childElementCount,0)
    assert.doesNotMatch(p.$('phase').textContent,/举拍线索/)
  })
}

test('M3.18 a real single-player lift stays bookmarked and usable after later ambiguity',async()=>{
  const p=await startArms([arm(0,low)])
  await observeArms(p,100,[arm(0,mid)])
  await observeArms(p,200,[arm(0,high)])
  const events=p.$('events')
  assert.equal(events.childElementCount,1)
  const original=events.children[0]
  assert.match(original.textContent,/00:00\.2.*举拍线索.*右手/)
  await observeArms(p,300,[arm(0,high),arm(94,low)])
  await observeArms(p,400,[arm(16,low)])
  stopped(p,1)
  checkFlight(p)
  assert.equal(events.children[0],original)
  original.children[0].onclick()
  assert.equal(p.video.currentTime,.2)
})

test('M3.18 remember a new neighbour seen only during a gap, then forget it on a new choice',async()=>{
  const p=await startArms([arm(0,low)])
  await observeArms(p,40,[arm(92,high)])
  assert.equal(p.$('badge').hidden,true)
  assert.deepEqual(readings(p),['—','—','—'])
  assert.match(p.$('lock').textContent,/暂停/)
  await observeArms(p,80,[])
  await observeArms(p,140,[arm(54,high)])
  stopped(p)
  checkFlight(p)
  p.click(1014,540)
  await observeArms(p,180,[arm(60,high)])
  assert.equal(p.$('badge').hidden,false)
  assert.equal(readings(p)[0],'68°')
  assert.equal(p.$('events').childElementCount,0)
})

test('M3.18 a distant passerby does not interrupt a real arm movement',async()=>{
  const p=await startArms([arm(0,low),arm(160,low)])
  await observeArms(p,100,[arm(125,low),arm(0,mid)])
  await observeArms(p,200,[arm(0,high),arm(90,low)])
  assert.equal(readings(p)[0],'68°')
  assert.equal(p.$('events').childElementCount,1)
  checkFlight(p)
})

for(const sign of [-1,1]) {
  test('M3.18 two nearby players keep distinct destinations, direction '+sign,async()=>{
    const p=await startArms([arm(0,low),arm(90*sign,high)])
    await observeArms(p,100,[arm(96*sign,high),arm(12*sign,mid)])
    assert.equal(readings(p)[0],'117°')
    assert.equal(p.$('badge').hidden,false)
    await observeArms(p,200,[arm(16*sign,high),arm(102*sign,high)])
    assert.equal(p.$('events').childElementCount,1)
    checkFlight(p)
  })
}

test('M3.18 an unclear or distant second destination cannot prove separation', async()=>{
  for(const extra of [[arm(145,high)],[arm(96,low),arm(97,high)],[arm(94,high),arm(126,low)]]) {
    const p=await startArms([arm(0,low),arm(90,high)])
    await observeArms(p,100,[arm(12,mid),...extra])
    stopped(p)
  }
})

test('M3.18 separated destinations cannot override a gap or a third claimant',async()=>{
  for(const gap of [false,true]) {
    const p=await startArms([arm(0,low),arm(90,high),...(gap?[]:[arm(-68,low)])])
    if(gap) await observeArms(p,40,[])
    await observeArms(p,100,[arm(12,mid),arm(96,high)])
    stopped(p)
  }
})

// TEST-321. Create real bookmarks through the pose callbacks. Each lift starts
// on an exact second and reaches the recorded indication 200 ms later.
async function lifts(n=1,initial=null) {
  const p=await startArms([arm(0,low)])
  if(initial) initial(p)
  for(let i=0;i<n;i++) {
    if(i) {
      await observeArms(p,i*1000,[arm(0,low)])
      p.click()
    }
    await observeArms(p,i*1000+100,[arm(0,mid)])
    await observeArms(p,i*1000+200,[arm(0,high)])
  }
  p.items=p.$('events').children
  assert.equal(p.items.length,Math.min(n,12))
  for(const item of p.items) assert.equal(item.childElementCount,2,'time and slow replay buttons')
  return p
}
function setRate(p,value) {
  const target=p.$('rate')
  target.value=String(value)
  target.onchange({target})
}
async function seeked({video}) {
  video.seeking=true
  video.onseeking()
  video.seeking=false
  video.onseeked()
  await tick()
}
async function slow(p,i=0) {
  p.items[i].children[1].onclick()
  assert.equal(p.video.paused,true,'wait for seeked before playing')
  await seeked(p)
  assert.equal(p.video.paused,false)
  assert.equal(p.video.playbackRate,.5)
  assert.equal(p.$('replayHud').hidden,false)
  assert.match(p.$('replayHud').textContent,/慢放/)
  assert.equal(p.$('badge').hidden,true)
}
async function atCue(p,t,rate=1) {
  assert.equal(p.video.currentTime,t)
  await seeked(p)
  assert.equal(p.video.paused,true)
  assert.equal(p.video.playbackRate,rate)
  assert.equal(Number(p.$('rate').value),rate)
  assert.match(p.$('phase').textContent,/^回看/)
  assert.equal(p.$('replayHud').hidden,false)
  assert.match(p.$('replayHud').textContent,/回看/)
  assert.equal(p.$('badge').hidden,true)
  assert.equal(readings(p)[0],'68°')
  assert.equal(p.$('events').childElementCount,p.items.length)
}

test('M5.09 start padding, recorded readings and automatic return to the exact cue',async()=>{
  const p=await lifts(2)
  setRate(p,1.5)
  await slow(p)
  assert.equal(p.video.currentTime,.65)
  for(const [ms,angle] of [[700,'—'],[1000,'90°'],[1100,'117°'],[1200,'68°'],[1550,'—']]) {
    await p.next(ms)
    assert.equal(readings(p)[0],angle)
    assert.equal(p.$('badge').hidden,true)
    assert.equal(p.video.paused,false)
  }
  await p.next(1650)
  await atCue(p,1.2,1.5)
})

test('M5.09 clip boundaries trim both pads and an ended clip still returns to the indication',async()=>{
  const p=await lifts()
  p.video.duration=.38
  await slow(p)
  assert.equal(p.video.currentTime,0)
  await p.next(320)
  p.video.currentTime=p.video.duration
  p.video.ended=p.video.paused=true
  p.video.onpause()
  p.video.onended?.()
  p.video.ended=false
  await tick()
  await atCue(p,.2)
})

test('M5.10 newest twelve rows keep both controls and the last rapid choice wins',async()=>{
  const p=await lifts(13)
  assert.match(p.items[0].children[0].textContent,/00:12\.2/)
  assert.match(p.items[11].children[0].textContent,/00:01\.2/)
  p.items[0].children[1].onclick()
  p.items[11].children[1].onclick()
  await seeked(p)
  assert.equal(p.video.currentTime,.65)
  assert.equal(p.video.playbackRate,.5)
  p.items[1].children[0].onclick()
  await atCue(p,11.2)
})

test('M5.10 rejection from an earlier play request cannot stop the new replay',async()=>{
  const p=await lifts(2)
  const play=p.video.play
  let rejectOld
  p.video.play=()=>new Promise((_,reject)=>{rejectOld=reject})
  p.items[1].children[1].onclick()
  await seeked(p)
  p.video.play=play
  await slow(p)
  rejectOld(Error('superseded'))
  await tick()
  assert.equal(p.video.playbackRate,.5)
  assert.equal(p.video.paused,false)
  await p.next(1650)
  await atCue(p,1.2)
})

test('M5.10 a failed play restores the user speed without selecting anyone',async()=>{
  const p=await lifts()
  setRate(p,.75)
  p.video.play=async()=>{throw Error('play failed')}
  p.items[0].children[1].onclick()
  await seeked(p)
  assert.equal(p.video.playbackRate,.75)
  assert.equal(p.video.paused,true)
  assert.equal(p.$('replayHud').hidden,true)
  unselected(p)
})

const interruptions={
  pause:p=>p.video.pause(),
  Escape:p=>p.window.onkeydown({key:'Escape',preventDefault:noop}),
  speed:p=>setRate(p,1.5),
  replacement:p=>p.open(),
  pick:p=>p.click(),
  disable:p=>{p.$('analysis').checked=false; p.$('analysis').onchange()},
  seek:async p=>{p.$('seek').oninput({target:{value:'4'}}); await seeked(p)},
  step:async p=>{p.$('forward').onclick(); await seeked(p)}
}
for(const [name,interrupt] of Object.entries(interruptions)) {
  test('M5.10 stop replay on '+name,async()=>{
    const p=await lifts()
    await slow(p)
    await p.next(100)
    await interrupt(p)
    await tick()
    assert.equal(p.$('replayHud').hidden,true)
    assert.equal(p.video.playbackRate,name==='speed'?1.5:1)
    assert.equal(p.$('events').childElementCount,name==='replacement'?0:1)
    if(name==='seek') assert.equal(p.video.currentTime,4)
    if(name==='step') assert.equal(p.video.currentTime,.2)
    if(name==='replacement') assert.equal(p.video.currentTime,0)
    await p.next(800)
    assert.equal(p.video.currentTime,.8,'old replay must not jump back')
    assert.equal(p.$('replayHud').hidden,true)
  })
}

test('M5.09 separate display layers can be changed without losing the recorded movement',async()=>{
  const p=await lifts()
  await slow(p)
  await p.next(100)
  for(const name of ['bones','speed','trail']) {
    const control=p.$(name)
    control.checked=false
    control.onchange()
    assert.equal(p.video.playbackRate,.5)
    assert.equal(readings(p)[0],'117°')
    assert.equal(p.$('badge').hidden,true)
  }
  await p.next(650)
  await atCue(p,.2)
  for(const name of ['bones','speed','trail']) assert.equal(p.$(name).checked,false)
})

test('M5.10 live pose failure cannot erase the recorded analysis',async()=>{
  const p=await lifts()
  p.items[0].children[0].onclick()
  await atCue(p,.2)
  p.pose.emit({failed:true,detail:'controlled failure'})
  assert.equal(p.$('poseState').dataset.state,'failed')
  assert.match(p.$('phase').textContent,/^回看/)
  assert.equal(readings(p)[0],'68°')
  assert.equal(p.$('replayHud').hidden,false)
  assert.equal(p.$('badge').hidden,true)
  p.window.onkeydown({key:'Escape',preventDefault:noop})
  assert.equal(p.$('replayHud').hidden,true)
  assert.deepEqual(readings(p),['—','—','—'])
})

for(const running of [false,true]) {
  test('M5.10 a delayed seeking notification cannot erase an active replay, running '+running,async()=>{
    const p=await lifts(2)
    setRate(p,1.5)
    if(running) await slow(p)
    else {
      p.items[0].children[0].onclick()
      await atCue(p,1.2,1.5)
    }
    assert.equal(p.video.seeking,false)
    p.video.onseeking()
    assert.equal(p.$('replayHud').hidden,false)
    assert.equal(p.video.playbackRate,running ? .5:1.5)
    if(running) {
      await p.next(1100)
      assert.equal(readings(p)[0],'117°')
      p.pose.emit({failed:true,detail:'controlled failure'})
      assert.equal(readings(p)[0],'117°')
      await p.next(1650)
      await atCue(p,1.2,1.5)
    } else assert.equal(readings(p)[0],'68°')
  })
}

test('M5.10 an old video frame cannot move a new replay or start another frame loop',async()=>{
  const p=await lifts()
  const old=p.listener()
  await slow(p)
  const fresh=p.listener()
  assert.equal(readings(p)[0],'90°')
  old(0,{mediaTime:.2})
  assert.equal(readings(p)[0],'90°')
  assert.equal(p.listener(),fresh)
  await p.next(100)
  assert.equal(readings(p)[0],'117°')
  p.listener()(0,{mediaTime:0})
  assert.equal(readings(p)[0],'117°')
  p.listener()(0,{mediaTime:.2})
  assert.equal(readings(p)[0],'117°')
  const late=p.listener()
  await p.open()
  const current=p.listener()
  late(0,{mediaTime:.1})
  assert.equal(p.listener(),current)
  assert.equal(p.$('now').textContent,'00:00.0')
})

// TEST-323. Use actual player callbacks and delay the digest worker at will.
function takeNote(p,text='先观察') {
  const $=p.$
  $('addNote').onclick()
  assert.equal($('noteEditor').hidden,false)
  $('noteText').value=text
  $('saveNote').onclick()
  assert.equal($('noteEditor').hidden,true)
}
function guarded(p) {
  let count=0
  p.window.onbeforeunload({preventDefault(){count++}})
  return count===1
}
test('M5.12 losing the oldest of 13 automatic moments never evicts a manual note',async()=>{
  const p=await lifts(13,p=>{
    takeNote(p)
    p.video.paused=false
  })
  assert.equal(p.items.length,12)
  assert.match(p.$('noteList').textContent,/先观察/)
  p.$('noteList').children[0].children[0].onclick()
  assert.equal(p.video.currentTime,0)
})
test('M5.12 a note made during slow playback belongs to the original cue after reselection',async()=>{
  const p=await lifts(), $=p.$
  await slow(p)
  $('addNote').onclick()
  assert.equal(p.video.paused,true)
  assert.equal(p.video.playbackRate,1)
  await atCue(p,.2)
  $('noteText').value='回收时机'
  p.window.onkeydown({key:'Escape',target:$('noteText')})
  assert.equal($('replayHud').hidden,false)
  $('side').value='left'
  $('side').onchange()
  $('saveNote').onclick()
  assert.match($('noteList').textContent,/00:00.200举拍线索 · 右手.*回收时机/)
  assert(guarded(p))
})
test('M5.14 drafts, failed playback and cancelled deletion preserve the original note',async()=>{
  const p=await page(), $=p.$
  assert(!guarded(p))
  p.window.confirm=()=>false
  $('addNote').onclick()
  $('noteText').value='草稿'
  assert(guarded(p))
  const src=p.video.src
  $('file').onchange({target:{files:[{name:'other'}]}})
  assert.equal($('noteText').value,'草稿')
  assert.equal(p.video.src,src)
  $('saveNote').onclick()
  const [row]=$('noteList').children
  row.children[2].onclick()
  $('noteText').value='修订'
  p.video.onerror()
  assert.equal($('noteText').value,'修订')
  $('deleteNote').onclick()
  assert.equal($('noteText').value,'修订')
  assert.match($('noteList').textContent,/草稿/)
  $('saveNote').onclick()
  assert.match($('noteList').textContent,/修订/)
  assert.equal($('exportNotes').disabled,false)
  assert.equal($('addNote').disabled,true)
  assert.equal($('noteList').children[0].children[0].disabled,true)
  $('noteList').children[0].children[2].onclick()
  p.window.confirm=()=>true
  $('deleteNote').onclick()
  assert.equal($('noteList').childElementCount,0)
  assert(!guarded(p))
})
test('M5.14 a failed or cancelled download cannot clear records or dismiss the exit guard',async()=>{
  const p=await page(), $=p.$
  takeNote(p)
  $('saveNotes').onclick()
  const worker=p.workers.digest
  assert.equal($('addNote').disabled,true)
  assert.equal($('stopNotes').hidden,false)
  $('stopNotes').onclick()
  assert.equal(worker.stopped,true)
  worker.emit({progress:89})
  worker.emit({sha:'a'.repeat(64)})
  await tick()
  assert.match($('notesStatus').textContent,/已取消/)
  $('saveNotes').onclick()
  p.workers.digest.emit({error:true})
  await tick()
  assert.match($('notesStatus').textContent,/无法/)
  assert.equal($('addNote').disabled,false)
  // Simulate a failed download click in the controlled page.
  $('exportNotes').onclick()
  assert.match($('notesStatus').textContent,/未能导出/)
  assert.match($('noteList').textContent,/先观察/)
  assert(guarded(p))
})
test('M5.14 a late response cannot touch a different video or its new notes',async()=>{
  const p=await page(), $=p.$
  takeNote(p)
  $('saveNotes').onclick()
  const stale=p.workers.digest
  p.window.confirm=()=>true
  await p.open()
  assert(stale.stopped)
  takeNote(p,'另一段')
  const before=$('notesStatus').textContent
  stale.emit({progress:100})
  stale.emit({sha:'a'.repeat(64)})
  await tick()
  assert.equal($('notesStatus').textContent,before)
  assert.match($('noteList').textContent,/另一段/)
  assert.doesNotMatch($('noteList').textContent,/先观察/)
})
test('M5.14 cancel during a file read and ignore a late, malformed payload',async()=>{
  const p=await page(), $=p.$
  let resolve,reads=0
  const file={size:1,arrayBuffer:()=>{reads++;return new Promise(r=>{resolve=r})}}
  const load=f=>$('loadNotes').onchange({target:{files:[f]}})
  await load({...file,size:2097153})
  assert.equal(reads,0)
  assert.match($('notesStatus').textContent,/无法打开/)
  const reading=load(file)
  assert.equal($('addNote').disabled,true)
  $('stopNotes').onclick()
  takeNote(p)
  const message=$('notesStatus').textContent
  resolve(Uint8Array.of(255).buffer)
  await reading
  assert.equal($('notesStatus').textContent,message)
  assert.equal(reads,1)
  assert.match($('noteList').textContent,/先观察/)
  assert(!p.workers.digest)
})

// TEST-325. Real player callbacks, controlled pose results and source times.
function armPause(p,on=true) {
  p.$('pauseOnLoss').checked=on
  p.$('pauseOnLoss').onchange?.()
}
function pauses(p) {
  const original=p.video.pause
  let n=0
  p.video.pause=function(){++n; original.call(this)}
  return ()=>n
}
async function tracked(on=true,poses=[arm(0,low)]) {
  const p=await startArms(poses)
  p.pauses=pauses(p)
  armPause(p,on)
  return p
}
for(const on of [false,true]) for(const reason of ['timeout','two nearby','conflict','cut']) {
  test('M3.20 pause '+on+' after losing a selection: '+reason,async()=>{
    const p=await tracked(on,reason==='conflict'?[arm(0,low),arm(90,high)]:undefined)
    setRate(p,.75)
    if(reason==='timeout') {
      await observeArms(p,40,[])
      await observeArms(p,220,[])
      assert.equal(p.pauses(),0)
      await observeArms(p,221,[])
    } else if(reason==='two nearby') await observeArms(p,70,[arm(4,low),arm(72,low)])
    else if(reason==='conflict') {
      await observeArms(p,40,[])
      await observeArms(p,90,[arm(57,high)])
    } else {
      await p.next(90)
      p.pose.reply({poses:[person],cut:true})
      p.shuttle.reply(flight)
    }
    await tick()
    stopped(p)
    checkFlight(p)
    assert.equal(p.pauses(),Number(on))
    assert.equal(p.video.paused,on)
    assert.equal(p.video.playbackRate,.75)
    assert.equal(p.$('lossHud').hidden,!on)
    if(on) {
      assert.match(p.$('lossHud').textContent,/暂停/)
      assert.equal(p.$('overlay').dataset.drag,'on')
      assert.equal(p.$('play').textContent,'▶')
    }
    for(let i=0;i<2 && p.pose.frames.length;i++) {
      p.pose.reply({poses:[]})
      await tick()
    }
    assert.equal(p.pauses(),Number(on),'no repeating pause on a still frame')
  })
}
test('M3.20 a short gap with one clear return does not interrupt playback',async()=>{
  const p=await tracked()
  await observeArms(p,50,[])
  await observeArms(p,220,[arm(5,mid)])
  assert.equal(p.pauses(),0)
  assert.equal(p.$('badge').hidden,false)
  assert.equal(p.$('lossHud').hidden,true)
  await observeArms(p,280,[arm(10,high)])
  assert.equal(p.$('events').childElementCount,0)
})
test('M3.20 an outstanding timely reply can bridge a gap, but not an expired reply',async()=>{
  for(const delay of [120,221]) {
    const p=await tracked()
    await p.next(120)
    await p.next(120+delay)
    assert.equal(p.pauses(),Number(delay>220))
    p.pose.reply({poses:[arm(0,mid)]})
    assert.equal(p.$('badge').hidden,delay>220)
    assert.equal(p.pauses(),Number(delay>220))
  }
})

async function autoStopped() {
  const p=await tracked()
  setRate(p,.5)
  await observeArms(p,221,[arm(180,high)])
  await tick()
  assert.equal(p.pauses(),1)
  assert.equal(p.$('lossHud').hidden,false)
  return p
}
for(const action of ['play','click','box','turn off','analysis','seek','replace','error','dismiss']) {
  test('M3.21 clear the loss notice on '+action,async()=>{
    const p=await autoStopped(), $=p.$
    const t=p.video.currentTime
    if(action==='play') await p.video.play()
    if(action==='click') p.click(1140,540)
    if(action==='box') drawBox(p,[1035,390],[1245,790])
    if(action==='turn off') armPause(p,false)
    if(action==='analysis') { $('analysis').checked=false; $('analysis').onchange() }
    if(action==='seek') {
      $('forward').onclick()
      await seeked(p)
    }
    if(action==='replace') await p.open()
    if(action==='error') p.video.onerror()
    if(action==='dismiss') p.window.onkeydown({key:'Escape',preventDefault:noop})
    assert.equal($('lossHud').hidden,true)
    assert.equal(p.video.paused,action!=='play')
    if(action==='click' || action==='box') {
      assert.equal($('badge').hidden,false)
      assert.equal(readings(p)[0],'68°')
      assert.equal(p.video.currentTime,t)
      assert.equal($('events').childElementCount,0)
      checkFlight(p)
      await p.video.play()
      await observeArms(p,261,[arm(180,high)])
      assert.equal(p.pauses(),1)
      assert.equal(p.video.playbackRate,.5)
    } else unselected(p)
  })
}
test('M3.21 intentional release during a short gap must not pause the video',async()=>{
  const p=await tracked()
  await observeArms(p,90,[])
  p.$('release').onclick()
  await tick()
  if(p.pose.frames.length) p.pose.reply({poses:[]})
  await observeArms(p,440,[])
  assert.equal(p.pauses(),0)
  assert.equal(p.$('lossHud').hidden,true)
})
for(const action of ['release','disable','new target','already paused','ended','seek','failed']) {
  test('M3.21 no loss pause after '+action+' during an in-flight request',async()=>{
    const p=await tracked(), $=p.$
    await p.next(80)
    if(action==='release') $('release').onclick()
    if(action==='disable') { $('analysis').checked=false; $('analysis').onchange() }
    if(action==='new target') p.click()
    if(action==='already paused') p.video.paused=true
    if(action==='ended') p.video.ended=true
    if(action==='seek') { p.video.seeking=true; p.video.onseeking() }
    p.pose.reply(action==='failed'?{failed:true,detail:'test'}:{poses:[arm(0,mid)],cut:true})
    await tick()
    assert.equal(p.pauses(),0)
    assert.equal($('lossHud').hidden,true)
    unselected(p)
  })
}
test('M3.21 initial search and an unrelated cut cannot trigger a loss pause',async()=>{
  const p=await page()
  p.pose.reply({poses:[]})
  p.shuttle.reply(flight)
  await p.video.play()
  armPause(p)
  p.click()
  await tick()
  const count=pauses(p)
  p.pose.reply({poses:[],cut:true})
  await tick()
  assert.equal(count(),0)
  assert.equal(p.$('lossHud').hidden,true)
  unselected(p)
})
test('M3.21 resume without a selection, then select again and allow another stop',async()=>{
  const p=await autoStopped()
  await p.video.play()
  await observeArms(p,310,[arm(0,low)])
  assert.equal(p.pauses(),1)
  unselected(p)
  p.click()
  await observeArms(p,340,[arm(4,low),arm(72,mid)])
  assert.equal(p.pauses(),2)
  assert.equal(p.video.paused,true)
})
test('M3.21 notes and bookmarks survive a loss. Replay can never trigger another stop',async()=>{
  const p=await lifts(), $=p.$
  armPause(p)
  takeNote(p,'待复查')
  await p.video.play()
  const count=pauses(p)
  await observeArms(p,421,[])
  await tick()
  assert.equal(count(),1)
  stopped(p,1)
  assert.match($('noteList').textContent,/待复查/)
  await slow(p)
  assert.equal($('lossHud').hidden,true)
  const before=count()
  await p.next(90)
  p.pose.reply({poses:[person],cut:true})
  await tick()
  assert.equal(count(),before)
  assert.equal(p.video.paused,false)
  assert.equal($('lossHud').hidden,true)
  assert.equal($('replayHud').hidden,false)
})

test('M3.21 direct resume clears the paused notice before the queued play event',async()=>{
  const p=await autoStopped()
  p.$('play').onclick()
  assert.equal(p.video.paused,false)
  assert.equal(p.$('lossHud').hidden,true)
  await tick()
  assert.equal(p.video.playbackRate,.5)
  unselected(p)
})

// REVIEW-325: do not turn model recovery into a tracking decision.
for(const immediate of [true,false]) {
  test('BUG-482 GPU fallback clears selection, CPU immediately ready '+immediate,async()=>{
    const p=await page(true), $=p.$
    p.pose.reply({poses:[arm(0,low)]})
    armPause(p)
    takeNote(p)
    p.click()
    assert.equal(readings(p)[0],'90°')
    await p.video.play()
    const count=pauses(p)
    await p.next(40)
    p.pose.reply({failed:true,detail:'controlled GPU failure'})
    const cpu=p.workers.pose
    assert.notEqual(cpu,p.pose)
    if(!immediate) await p.next(240)
    assert.equal(count(),0)
    assert.equal($('poseState').dataset.state,'loading')
    stopped(p)
    cpu.emit({ready:true,mode:'CPU'})
    await tick()
    p.pose.emit({ready:true,mode:'GPU'})
    p.pose.emit({epoch:cpu.frames[0].epoch,poses:[arm(0,high)],ms:cpu.frames[0].ms})
    assert.match($('poseState').textContent,/CPU/)
    assert.equal($('playerCount').textContent,'0')
    cpu.reply({poses:[arm(0,high)]})
    stopped(p)
    assert.equal(count(),0)
    assert.equal($('lossHud').hidden,true)
    assert.match($('noteList').textContent,/先观察/)
    p.click()
    assert.equal(readings(p)[0],'68°')
  })
}
test('BUG-482 a GPU failure does not erase a bookmarked replay',async()=>{
  const p=await page(true)
  p.pose.reply({poses:[arm(0,low)]})
  p.shuttle.reply(flight)
  p.click()
  await p.video.play()
  await observeArms(p,100,[arm(0,mid)])
  await observeArms(p,200,[arm(0,high)])
  p.items=p.$('events').children
  await slow(p)
  p.pose.emit({failed:true,detail:'controlled GPU failure'})
  assert.equal(p.$('poseState').dataset.state,'loading')
  assert.equal(p.$('replayHud').hidden,false)
  assert.equal(readings(p)[0],'90°')
  assert.equal(p.video.paused,false)
  assert.equal(p.$('events').childElementCount,1)
})

// REVIEW-325: a selection explicitly made on the new paused frame is not
// evidence carried over from before the cut.
for(const sameFrame of [false,true]) for(const gesture of ['click','drag']) {
  test('BUG-483 delayed cut during paused '+gesture+', same frame '+sameFrame,async()=>{
    const p=await tracked()
    if(!sameFrame) await p.next(120)
    await p.next(341)
    assert.equal(p.video.paused,true)
    if(gesture==='click') p.click(1140,540)
    else beginBox(p,[1035,390],[1245,790])
    p.pose.reply({poses:[],cut:true})
    if(gesture==='drag') {
      assert.equal(p.$('selectionBox').hidden,false)
      p.pointer('pointerup',1245,790)
    }
    await tick()
    if(gesture==='drag' && !p.pose.frames[0]?.search) {
      p.pose.reply({poses:[]})
      await tick()
    }
    const query=checkSearch(p)
    assert.equal(query.ms,341)
    assert.equal(!!query.box,gesture==='drag')
    p.pose.reply({poses:[arm(180,high)]})
    assert.equal(p.$('badge').hidden,false)
    assert.equal(readings(p)[0],'68°')
    assert.equal(p.pauses(),1)
    assert.equal(p.$('lossHud').hidden,true)
  })
}
for(const kind of ['visible','retry','repeat cut']) {
  test('BUG-483 paused search on a newly detected cut: '+kind,async()=>{
    const p=await tracked()
    await p.next(120)
    await p.next(341)
    p.click(1140,540)
    p.pose.reply({poses:[]})
    await tick()
    checkSearch(p)
    p.pose.reply({poses:kind==='visible'?[arm(180,high)]:[],cut:true})
    if(kind!=='visible') {
      await tick()
      assert.equal(checkSearch(p).ms,341)
      p.pose.reply(kind==='retry'?{poses:[],zoom:[arm(180,high)]}:{poses:[],cut:true})
    }
    await tick()
    assert.equal(p.$('overlay').hasAttribute('aria-busy'),false)
    assert.equal(p.pose.frames.filter(f=>f.search).length,0)
    assert.equal(p.$('badge').hidden,kind==='repeat cut')
    assert.equal(p.pauses(),1)
  })
}

test('BUG-482 pending image capture cannot enter the replacement worker',async()=>{
  for(const reject of [false,true]) {
    const p=await page(true)
    p.pose.reply({poses:[arm(0,low)]})
    // Leave shuttle busy, so the following request belongs to the GPU.
    p.click()
    await p.video.play()
    armPause(p)
    let finish,closed=0
    p.bitmapFactory(()=>new Promise((ok,fail)=>{
      finish=()=>reject?fail(Error('expired')):ok({close(){closed++}})
    }))
    await p.next(90)
    p.pose.onerror({message:'controlled GPU switch'})
    p.bitmapFactory(async()=>({close:noop}))
    const cpu=p.workers.pose
    cpu.emit({ready:true,mode:'CPU'})
    await tick()
    finish()
    await tick()
    await p.next(120)
    assert.equal(closed,Number(!reject))
    assert.equal(cpu.frames.length,1)
    assert.equal(cpu.frames[0].ms,90)
    assert.equal(cpu.frames[0].target,null)
    assert.equal(p.video.paused,false)
    cpu.reply({poses:[arm(0,high)]})
    stopped(p)
  }
})

// TEST-327. Explicit animation frame control makes the paused-only window
// reproducible without relying on timers or trying real media in this VM.
async function stillCase(first=person) {
  const p=await page()
  p.pose.reply({poses:[first]})
  p.shuttle.reply(flight)
  p.click()
  await p.paint()
  return p
}
function detailRequest(p) {
  const d=p.pose.frames[0]
  assert.ok(d?.refine && d.crop && !d.search && !d.target)
  assert.equal(d.ms,0)
  return d
}
test('M3.25 a still image gets one local pass, measured in source pixels, without a bookmark',async()=>{
  const p=await stillCase(), $=p.$
  detailRequest(p)
  assert.deepEqual(readings(p),['—','—','—'])
  p.pose.reply({zoom:[arm(3,low)]})
  await p.paint()
  assert.equal($('overlay').dataset.refined,'true')
  assert.match($('badge').textContent,/局部/)
  assert.deepEqual(readings(p),['90°','—','—'])
  assert.equal(p.pose.frames.length,0)
  assert.equal($('events').childElementCount,0)
  assert.equal($('playerCount').textContent,'1')
  assert.equal($('measurementHint').hidden,false)
  checkFlight(p)
  await p.video.play()
  assert.deepEqual(readings(p),['—','—','—'])
  assert.equal($('overlay').dataset.refined,'false')
  await observeArms(p,100,[arm(0,mid)])
  await observeArms(p,200,[arm(0,high)])
  assert.equal($('events').childElementCount,0,'a crop cannot start a new movement')
})
test('M3.25 keep any original reading and do not run a local pass during playback',async()=>{
  const ready=await stillCase(arm(0,low))
  assert.equal(readings(ready)[0],'90°')
  assert.equal(ready.pose.frames.length,0)
  assert.match(ready.$('measurementHint').textContent,/右膝/)
  const p=await page()
  p.pose.reply({poses:[person]})
  p.click()
  await p.video.play()
  await p.paint()
  assert.equal(p.pose.frames.length,0)
  assert.equal(p.$('measurementHint').hidden,true)
})
for(const name of ['wrong','conflict','empty','error','cut','tiny','mismatch']) {
  test('M3.25 refuse a local candidate and retain the original selection: '+name,async()=>{
    const p=await stillCase()
    const d=detailRequest(p)
    const x=arm(0,low)
    if(name==='tiny') x[16]={...x[14]}
    const result={zoom:name==='wrong'?[arm(100,low)]:name==='conflict'?[x,arm(48,low)]:name==='empty'?[]:[x]}
    if(name==='error') result.failed=true
    if(name==='cut') result.cut=true
    if(name==='mismatch') result.ms=d.ms+1
    p.pose.reply(result)
    await p.paint()
    assert.equal(p.$('badge').hidden,false)
    assert.equal(p.$('overlay').dataset.refined,'false')
    assert.deepEqual(readings(p),['—','—','—'])
    assert.equal(p.$('metrics').hasAttribute('aria-busy'),false)
    assert.equal(p.pose.frames.length,0)
    assert.equal(p.$('poseState').dataset.state,'ready')
  })
}
for(const name of ['release','escape','hand','seek','replace','resume','disable','new choice']) {
  test('M3.25 invalidate the pending local reading on '+name,async()=>{
    const p=await stillCase(), $=p.$
    detailRequest(p)
    if(name==='release') $('release').onclick()
    if(name==='escape') p.window.onkeydown({key:'Escape',preventDefault:noop})
    if(name==='hand') { $('side').value='left';$('side').onchange() }
    if(name==='seek') { p.video.currentTime=1;await seeked(p) }
    if(name==='replace') await p.open()
    if(name==='resume') await p.video.play()
    if(name==='disable') { $('analysis').checked=false;$('analysis').onchange() }
    if(name==='new choice') p.click(1550,510)
    p.pose.reply({zoom:[arm(0,high)]})
    await p.paint()
    assert.equal($('overlay').dataset.refined,'false')
    assert.deepEqual(readings(p),['—','—','—'])
    assert.equal($('events').childElementCount,0)
    assert.equal($('lossHud').hidden,true)
    if(name==='hand') assert.match($('note').textContent,/左/)
  })
}

test('M3.25 changing hands on a paused selection preserves the original box',async()=>{
  for(const dx of [1,6]) {
    const p=await page()
    p.pose.reply({poses:[arm(0,low)]})
    drawBox(p,[930,400],[989,760])
    assert.equal(readings(p)[0],'90°')
    p.$('side').value='left'
    p.$('side').onchange()
    await p.paint()
    detailRequest(p)
    const left=shifted(dx)
    for(const [i,y] of [[13,-50],[15,0]]) {
      left[i]={x:.5+(-75+dx)/1920,y:.5+y/1080,visibility:.99,presence:.99}
    }
    p.pose.reply({zoom:[left]})
    assert.deepEqual(readings(p),[dx===1?'90°':'—','—','—'])
    assert.equal(p.$('overlay').dataset.refined,String(dx===1))
  }
})

test('BUG-485 the frame clock must still describe the source capture',async()=>{
  for(const clock of [101,340,600]) {
    const p=await page()
    p.pose.reply({poses:[person]})
    p.click()
    await p.video.play()
    await p.next(100)
    p.pose.reply({poses:[person]})
    p.video.currentTime=clock/1000
    p.video.pause()
    await tick()
    await p.paint()
    assert.equal(p.pose.frames.length,0)
    assert.equal(p.$('metrics').hasAttribute('aria-busy'),false)
  }
})
test('BUG-486 a repeated torso may be hiding a contradictory wrist in either view',async()=>{
  for(const order of [false,true]) {
    const wide=arm(0,low)
    delete wide[14]
    const p=await stillCase(wide)
    const leg=shifted(0)
    leg[26]={...leg[24],y:.5+110/1080}
    leg[28]={...leg[24],y:.5+170/1080}
    const wrist=arm(2,high)
    p.pose.reply({zoom:order?[leg,wrist]:[wrist,leg]})
    assert.deepEqual(readings(p),['—','—','—'])
    const q=await page()
    q.pose.reply({poses:order?[person,wrist]:[wrist,person]})
    q.click()
    await q.paint()
    if(q.pose.frames.length) q.pose.reply({zoom:[arm(0,low)]})
    assert.equal(q.$('overlay').dataset.refined,'false')
    assert.deepEqual(readings(q),[order?'—':'68°','—','—'])
  }
})
for(const mode of ['capture','worker','late']) {
  test('BUG-487 a stalled local pass must not report loss during playback: '+mode,async()=>{
    const p=await page()
    p.pose.reply({poses:[person]})
    let finish=()=>p.pose.reply({zoom:[arm(0,low)]})
    if(mode==='capture') p.bitmapFactory(()=>new Promise(ok=>{finish=()=>ok({close:noop})}))
    p.click()
    await p.paint()
    p.bitmapFactory(async()=>({close:noop}))
    armPause(p)
    await p.video.play()
    await p.next(90)
    if(mode==='late') {
      await p.next(218)
      finish()
      await tick()
    }
    await p.next(mode==='late'?450:221)
    assert.equal(p.video.paused,false)
    assert.equal(p.$('lossHud').hidden,true)
    unselected(p)
    if(mode!=='late') finish()
    await tick()
    p.pose.reply({poses:[arm(0,high)]})
    await tick()
    unselected(p)
    assert.equal(p.video.paused,false)
  })
}

// TEST-331. A correction is a draft attached to one exact frozen bookmark.
async function correcting(n=1) {
  const p=await lifts(n)
  const row=p.items[0]
  row.children[0].onclick()
  await atCue(p,n-1+.2)
  assert.equal(p.$('correct').hidden,false)
  assert.equal(p.$('fixUndo').hidden,true)
  p.$('correct').onclick()
  assert.equal(p.$('fixEditor').hidden,false)
  assert.equal(+p.$('fixStart').value,n-1)
  assert.equal(+p.$('fixEnd').value,n-1+.2)
  assert.equal(p.$('fixRun').disabled,true)
  await seeked(p)
  assert.match(p.$('fixStatus').textContent,/点选/)
  return p
}

test('M3.30 only a frozen action can start a correction, cancel returns to the old cue',async()=>{
  const p=await correcting(2),$=p.$
  assert.equal(p.video.currentTime,1)
  assert.equal($('fixApply').disabled,true)
  $('fixCancel').onclick()
  await atCue(p,1.2)
  assert.equal($('fixEditor').hidden,true)
  assert.equal($('fixUndo').hidden,true)
  await slow(p,1)
  assert.equal($('correct').hidden,true)
})
test('M3.30 a draft cannot run on invalid, reversed or too brief intervals',async()=>{
  const p=await correcting(2),$=p.$
  for(const [a,b] of [[1,1.09],[-1,1.2],[1,95],[1.18,1.12],['',1.2]]) {
    $('fixStart').value=String(a)
    $('fixEnd').value=String(b)
    $('fixStart').oninput()
    assert.equal($('fixRun').disabled,true)
    assert.equal($('fixApply').disabled,true)
    assert.match($('fixStatus').textContent,/范围|起止|时长|区间/)
  }
  $('fixStart').value='0.9'
  $('fixEnd').value='1.3'
  $('fixStart').oninput()
  $('fixStart').onchange()
  await seeked(p)
  assert.equal(p.video.currentTime,.9)
  assert.match($('fixStatus').textContent,/点选/)
  p.window.onkeydown({key:'Escape',preventDefault:noop})
  await atCue(p,1.2)
})

async function startCorrection(p) {
  while(p.pose.frames.length) {
    p.pose.reply({poses:[arm(0,low)]})
    await tick()
  }
  p.click()
  assert.equal(p.$('fixRun').disabled,false)
  let finish,fail,request
  p.scanner(options=>{
    request=options
    return new Promise((resolve,reject)=>{finish=resolve;fail=reject})
  })
  const run=p.$('fixRun').onclick()
  assert.ok(request?.signal)
  assert.equal(p.$('fixRun').disabled,true)
  const row=p.items[0],before=row.current
  const result={...before,title:'挥动线索',summary:'另一位球员'}
  return {row,before,result,request,finish:async()=>{finish(result);await run},fail:async()=>{fail(new Error('private'));await run}}
}
for(const mode of ['Escape','replace','hand','release','selection','seek','disable','range','play','neighbour']) {
  test('M3.32 late correction cannot follow '+mode,async()=>{
    const p=await correcting(2),$=p.$
    const job=await startCorrection(p)
    if(mode==='Escape') p.window.onkeydown({key:'Escape',preventDefault:noop})
    if(mode==='replace') await p.open()
    if(mode==='hand') { $('side').value='left';$('side').onchange() }
    if(mode==='release') $('release').onclick()
    if(mode==='selection') p.click()
    if(mode==='seek') { p.video.currentTime=2;await seeked(p) }
    if(mode==='disable') { $('analysis').checked=false;$('analysis').onchange() }
    if(mode==='range') { $('fixEnd').value='1.25';$('fixEnd').oninput() }
    if(mode==='play') await p.video.play()
    if(mode==='neighbour') p.items[1].children[0].onclick()
    assert.equal(job.request.signal.aborted,true)
    await job.finish()
    assert.equal($('fixPreview').hidden,true)
    assert.equal($('fixApply').disabled,true)
    $('fixApply').onclick()
    assert.equal(job.row.current,job.before)
    assert.equal(job.row.history.length,0)
    if(mode==='play') assert.equal($('badge').hidden,true)
  })
}
test('M3.32 analysis errors can be retried and never reveal private details',async()=>{
  const p=await correcting(),$=p.$
  const job=await startCorrection(p)
  await job.fail()
  assert.equal($('fixRun').disabled,false)
  assert.equal($('fixApply').disabled,true)
  assert.doesNotMatch($('fixStatus').textContent,/private/)
  assert.equal(job.row.current,job.before)
})
test('M3.32 two edits and two undos recover the complete original event',async()=>{
  const p=await correcting(2),$=p.$
  const row=p.items[0],original=row.current,next=p.items[1].current
  for(let i=1;i<=2;i++) {
    if(i===2) {
      $('correct').onclick()
      await seeked(p)
    }
    const job=await startCorrection(p)
    await job.finish()
    assert.equal($('fixPreview').hidden,false)
    assert.equal(row.current,job.before)
    $('fixApply').onclick()
    $('fixApply').onclick()
    assert.equal(row.history.length,i)
    await atCue(p,1.2)
    assert.equal(row.current,job.result)
    assert.equal($('fixUndo').hidden,false)
  }
  for(const i of [1,0]) {
    $('fixUndo').onclick()
    await atCue(p,1.2)
    assert.equal(row.history.length,i)
  }
  assert.equal(row.current,original)
  assert.equal(p.items[1].current,next)
  assert.equal($('fixUndo').hidden,true)
})

// TEST-333. Read the two observations of this bookmark only.
const column=(p,prefix)=>['Elbow','Knee','Spread'].map(k=>p.$(prefix+k).textContent)
test('M5.16 only the frozen cue shows the two observations, preserving absent metrics',async()=>{
  const p=await lifts(2),$=p.$
  assert.equal($('compare').hidden,true)
  p.items[0].children[0].onclick()
  await atCue(p,1.2)
  assert.equal($('compare').hidden,false)
  assert.equal($('compareSide').textContent,'右手')
  assert.match($('compareStart').textContent,/起点.*00:01\.000/)
  assert.match($('compareEnd').textContent,/提示时刻.*00:01\.200/)
  assert.deepEqual(column(p,'start'),['90°','—','—'])
  assert.deepEqual(column(p,'end'),['68°','—','—'])
  await slow(p)
  assert.equal($('compare').hidden,true)
  p.items[1].children[0].onclick()
  await atCue(p,.2)
  assert.match($('compareStart').textContent,/00:00\.000/)
  p.window.onkeydown({key:'Escape',preventDefault:noop})
  assert.equal($('compare').hidden,true)
})
test('M5.16 changing a bookmark updates the side and both columns without positional guesses',async()=>{
  const p=await lifts(),row=p.items[0],$=p.$
  const old=row.current
  const samples=old.samples.map((s,i)=>({...s,metrics:[
    {label:'双踝横距',value:(60+i*35)+' 像素'},
    {label:'左膝投影角',value:[180,155,137][i]+'°'},
    ...(i===0?[{label:'左肘投影角',value:'72°'}]:[])]}))
  row.update({...old,side:'left',samples,title:'跨步线索'})
  row.children[0].onclick()
  await seeked(p)
  assert.equal($('compareSide').textContent,'左手')
  assert.deepEqual(column(p,'start'),['72°','180°','60 像素'])
  assert.deepEqual(column(p,'end'),['—','137°','130 像素'])
  row.update(old)
  row.children[0].onclick()
  await atCue(p,.2)
  assert.equal($('compareSide').textContent,'右手')
  assert.deepEqual(column(p,'end'),['68°','—','—'])
})

function pressed(p,which) {
  return p.$('compare'+which).attributes.get('aria-pressed')==='true'
}
test('M5.17 switch between saved endpoints, keep notes tied to the event',async()=>{
  const p=await lifts(2),$=p.$
  p.items[0].children[0].onclick()
  await atCue(p,1.2)
  assert.equal(pressed(p,'End'),true)
  $('compareStart').onclick()
  assert.equal(pressed(p,'End'),false)
  assert.equal($('replayHud').hidden,true)
  assert.deepEqual(readings(p),['—','—','—'])
  await seeked(p)
  assert.equal(p.video.currentTime,1)
  assert.equal(pressed(p,'Start'),true)
  assert.equal(readings(p)[0],'90°')
  assert.match($('replayHud').textContent,/起点/)
  $('addNote').onclick()
  const draft=$('noteAt').textContent
  $('noteText').value='原观察'
  $('compareEnd').onclick()
  await atCue(p,1.2)
  assert.equal($('noteText').value,'原观察')
  assert.ok(draft && draft.includes('举拍线索'))
  assert.equal($('noteAt').textContent,draft)
  $('saveNote').onclick()
  $('compareStart').onclick()
  await seeked(p)
  $('noteList').children[0].children[0].onclick()
  assert.equal(p.video.currentTime,1.2)
  assert.equal($('compare').hidden,true)
})
test('M5.17 rapid choices keep only the newest request and preserve playback speed',async()=>{
  const p=await lifts(2),$=p.$
  setRate(p,.75)
  p.items[1].children[0].onclick()
  await atCue(p,.2,.75)
  $('compareStart').onclick()
  $('compareEnd').onclick()
  $('compareStart').onclick()
  await seeked(p)
  assert.equal(p.video.currentTime,0)
  assert.equal(pressed(p,'Start'),true)
  assert.equal(p.video.playbackRate,.75)
  $('compareEnd').onclick()
  p.items[0].children[0].onclick()
  await atCue(p,1.2,.75)
  assert.match($('compareStart').textContent,/01\.000/)
  $('compareStart').onclick()
  await seeked(p)
  $('correct').onclick()
  assert.equal($('compare').hidden,true)
  $('fixCancel').onclick()
  await atCue(p,1.2,.75)
})
const pauseFor=ms=>new Promise(ok=>setTimeout(ok,ms))
test('M5.17 a stale image delays the selected column and must not paint borrowed joints',async()=>{
  const p=await lifts(2),$=p.$
  p.items[0].children[0].onclick()
  await atCue(p,1.2)
  p.sourceTime(()=>1200000)
  $('compareStart').onclick()
  await seeked(p)
  assert.equal(pressed(p,'Start'),false)
  assert.equal(pressed(p,'End'),false)
  assert.deepEqual(readings(p),['—','—','—'])
  assert.equal(p.segments.length,0)
  p.sourceTime(()=>1000000)
  await pauseFor(75)
  assert.equal(pressed(p,'Start'),true)
  assert.equal(readings(p)[0],'90°')
})
for(const name of ['replacement','disable','Escape','seek','step','speed']) {
  test('M5.17 delayed frame after '+name+' cannot restore the old comparison',async()=>{
    const p=await lifts(2),$=p.$
    p.items[0].children[0].onclick()
    await atCue(p,1.2)
    p.sourceTime(()=>0)
    $('compareStart').onclick()
    await seeked(p)
    await interruptions[name](p)
    p.sourceTime(()=>1000000)
    await pauseFor(160)
    assert.equal($('compare').hidden,true)
    assert.equal(pressed(p,'Start'),false)
    assert.equal($('replayHud').hidden,true)
    assert.equal($('correct').hidden,true)
  })
}
test('M5.17 missing decoded time keeps numbers for comparison but no active column or saved skeleton',async()=>{
  const p=await lifts(),$=p.$
  p.sourceTime(()=>{throw Error('unavailable')})
  p.items[0].children[0].onclick()
  await seeked(p)
  await pauseFor(220)
  assert.equal($('compare').hidden,false)
  assert.match($('compareStatus').textContent,/无法核对|未核对/)
  assert.equal(pressed(p,'End'),false)
  assert.deepEqual(column(p,'end'),['68°','—','—'])
  assert.deepEqual(readings(p),['—','—','—'])
  assert.equal(p.segments.length,0)
})

for(const notify of ['frame','late-frame','seeked','timeupdate']) {
  test('BUG-499 keep the two observations but drop a stale confirmed skeleton on '+notify,async()=>{
    const p=await lifts(2),$=p.$
    p.items[0].children[0].onclick()
    await atCue(p,1.2)
    assert.ok(p.segments.length)
    const fire=()=>{
      if(notify==='seeked') p.video.onseeked()
      else if(notify==='timeupdate') p.video.ontimeupdate()
      else p.listener()(0,{mediaTime:notify==='late-frame' ? .2 : 1.166667})
    }
    p.sourceTime(()=>1166667)
    fire()
    await tick()
    assert.equal(pressed(p,'End'),false)
    assert.equal(pressed(p,'Start'),false)
    assert.equal(p.segments.length,0)
    assert.deepEqual(readings(p),['—','—','—'])
    assert.deepEqual(column(p,'end'),['68°','—','—'])
    assert.match($('compareStatus').textContent,/核对/)
    p.sourceTime(()=>1200000)
    fire()
    await tick()
    assert.equal(pressed(p,'End'),true)
    assert.equal(readings(p)[0],'68°')
    assert.ok(p.segments.length)
  })
}

for(const delta of [-1000,-51,51,1000]) {
  test('BUG-500 reject a separated capture before it can create an action, offset '+delta,async()=>{
    const p=await lifts()
    p.sourceTime(v=>Math.round(v.currentTime*1e6)+delta*1000)
    for(const [i,wrist] of [low,mid,high].entries()) {
      await p.next(1000+i*100)
      if(p.pose.frames.length) p.pose.reply({poses:[arm(0,wrist)]})
      p.shuttle.reply(flight)
      if(!i) p.click()
      await tick()
    }
    assert.equal(p.$('events').childElementCount,1)
    assert.equal(p.$('badge').hidden,true)
    assert.equal(p.$('playerCount').textContent,'0')
  })
}
for(const offset of [33,200]) {
  test('BUG-501 no stale live skeleton before or after endpoint verification, offset '+offset,async()=>{
    const p=await lifts(2),$=p.$
    p.items[0].children[0].onclick()
    await atCue(p,1.2)
    p.sourceTime(()=>1000000+offset*1000)
    $('compareStart').onclick()
    await seeked(p)
    while(p.pose.frames.length) {
      p.pose.reply({poses:[arm(300,high)]})
      await tick()
    }
    assert.equal($('playerCount').textContent,'0')
    assert.equal(p.segments.length,0)
    p.sourceTime(()=>1000000)
    await pauseFor(75)
    assert.equal(pressed(p,'Start'),true)
    assert.equal(readings(p)[0],'90°')
    assert.ok(p.segments.length && !p.segments.some(line=>line[0]>1200))
    assert.equal($('playerCount').textContent,'0')
    p.click(1260,540)
    assert.equal($('badge').hidden,true,'stale skeleton must not be selectable')
  })
}

test('only frozen rows with a second current record offer comparison',async()=>{
  for(const count of [1,2,12,13]) {
    const p=await lifts(count),$=p.$,list=$('events')
    assert($('pairOpen').hidden)
    for(const [index,a] of list.children.entries()) {
      a.children[0].onclick()
      await seeked(p)
      assert.equal($('pairOpen').hidden,count===1)
      if(count===1) continue
      $('compareStart').onclick()
      await seeked(p)
      const target=$('video').currentTime
      $('pairOpen').onclick()
      assert($('pair').open)
      const choices=$('pairChoices').children
      assert.deepEqual(choices.map(b=>+b.dataset.row),
        list.children.map((_,i)=>i+1).filter(i=>i!==index+1))
      for(const b of choices) {
        assert(b.textContent.includes(a.current.title))
        assert(b.textContent.includes('右手'))
      }
      p.window.onkeydown({key:'Escape',preventDefault:noop})
      $('pair').oncancel({preventDefault:noop})
      assert(!$('pair').open)
      assert.equal($('video').currentTime,target)
      assert.equal(a.attributes.get('aria-current'),'true')
      assert.equal($('compareStart').attributes.get('aria-pressed'),'true')
      assert($('video').paused)
    }
  }
})

test('same labels never identify the B record, including undo to the identical object',async()=>{
  for(const where of ['A','B','removed','file','stale']) {
    const p=await lifts(2),$=p.$,[a,b]=$('events').children
    b.update({...a.current})
    a.children[0].onclick()
    await seeked(p)
    $('addNote').onclick()
    $('noteText').value='保留草稿'
    $('pairOpen').onclick()
    const button=$('pairChoices').children[0]
    assert.equal(button.dataset.row,'2')
    if(where==='file') {
      $('pairClose').onclick()
      p.window.confirm=()=>true
      $('cancelNote').onclick()
      await p.open()
    } else if(where==='removed') b.remove()
    else if(where==='stale') {
      $('pairClose').onclick()
      $('pairOpen').onclick()
    } else {
      const row=where==='A'?a:b,version=row.current
      row.update({...version})
      row.update(version)
    }
    button.onclick()
    assert($('pairView').hidden)
    assert.equal(Boolean($('pair').open),where==='stale')
    if(where!=='file') assert.equal($('noteText').value,'保留草稿')
  }
})

// TEST-339. A paused image is evidence for one frame only.
function mark(p) {
  p.$('markFrame').onclick()
  return p.$('events').children[0]
}
test('M5.26 save one verified frame, not a face, detector object or movement',async()=>{
  const p=await page(),sample=arm(0,low)
  sample[0]=sample[12]
  p.pose.reply({poses:[sample]})
  p.click()
  const row=mark(p),e=row.current,s=e.samples[0]
  assert.equal(e.manual,true)
  assert.equal(e.samples.length,1)
  assert.equal(e.side,'right')
  assert.equal(s.pts,0)
  assert.equal(s.pose[0],null)
  assert.equal(s.metrics[0].value,'90°')
  sample[16].x=0
  assert.notEqual(s.pose[16].x,0)
  assert.equal(p.$('noteList').childElementCount,0)
})
test('M5.26 selecting another player on the same frame is different from clicking twice',async()=>{
  const p=await page()
  p.pose.reply({poses:[arm(0,low),arm(400,high)]})
  p.click()
  const a=mark(p)
  assert.equal(mark(p),a)
  p.click(1360)
  const b=mark(p)
  assert.notEqual(a,b)
  assert.equal(mark(p),b)
  assert.equal(p.$('events').childElementCount,2)
  b.children[1].onclick()
  assert.equal(p.$('events').childElementCount,1)
  assert.equal(p.$('events').children[0],a)
})
for(const pts of [1,10000,null,-1,NaN,1.1,80000001]) {
  test('M5.26 never reuse pose against a different decoder time '+pts,async()=>{
    const p=await page()
    p.pose.reply({poses:[arm(0,low)]})
    p.click()
    p.sourceTime(()=>pts)
    const row=mark(p)
    if(pts===1) {
      assert.equal(row.current.samples[0].pts,1)
      assert.equal(row.current.side,null)
      assert.equal(row.current.samples[0].pose,null)
      assert.equal(row.current.samples[0].metrics.length,0)
    } else assert.equal(row,undefined)
  })
}
test('M5.26 no writes while playing, seeking, loading, disabled or failed',async()=>{
  const p=await page()
  for(const patch of [{paused:false},{seeking:true},{readyState:1},{error:{}}]) {
    Object.assign(p.video,patch)
    assert.equal(mark(p),undefined)
    Object.assign(p.video,{paused:true,seeking:false,readyState:2,error:null})
  }
  p.$('analysis').checked=false
  assert.equal(mark(p),undefined)
})
test('M5.27 manual record survives 13 new actions, removal preserves the actions',async()=>{
  const p=await startArms([arm(0,low)])
  p.video.paused=true
  const row=mark(p)
  p.video.paused=false
  for(let i=0;i<13;i++) {
    if(i){await observeArms(p,i*1000,[arm(0,low)]);p.click()}
    await observeArms(p,i*1000+100,[arm(0,mid)])
    await observeArms(p,i*1000+200,[arm(0,high)])
  }
  const list=p.$('events')
  assert.equal(list.childElementCount,13)
  assert.equal(list.lastChild,row)
  row.children[1].onclick()
  assert.equal(list.childElementCount,12)
  assert(list.children.every(r=>!r.current.manual))
})
test('M5.27 location-only still, original milliseconds, removal and file protection',async()=>{
  const p=await page(),$=p.$
  p.video.currentTime=.117
  p.sourceTime(()=>100333)
  const row=mark(p)
  assert.equal(row.current.t,100)
  row.children[0].onclick()
  await seeked(p)
  assert.match($('replayHud').textContent,/手动定格/)
  for(const name of ['compare','correct','fixUndo','pairOpen']) assert($(name).hidden)
  assert(!readings(p).some(x=>x!=='—'))
  $('addNote').onclick()
  assert.match($('noteAt').textContent,/00:00\.100/)
  assert.match($('noteAt').textContent,/手动标记/)
  $('noteText').value='保留'
  p.window.confirm=()=>false
  await p.open()
  assert.equal($('events').children[0],row)
  row.children[1].onclick()
  assert.equal($('events').childElementCount,0)
  assert($('replayHud').hidden)
  assert.equal($('noteText').value,'保留')
  p.window.confirm=()=>true
  await p.open()
  row.children[0].onclick()
  assert($('replayHud').hidden)
})

for(const prop of ['videoWidth','videoHeight','decodedWidth','decodedHeight']) {
  test('BUG-509 do not draw or attach a note when the size changes: '+prop,async()=>{
    const p=await page(),$=p.$
    p.pose.reply({poses:[arm(0,low)]})
    p.click()
    const row=mark(p)
    row.children[0].onclick()
    await seeked(p)
    assert.equal(readings(p)[0],'90°')
    p.video[prop]=720
    p.video.ontimeupdate()
    assert.deepEqual(readings(p),['—','—','—'])
    $('addNote').onclick()
    assert($('noteEditor').hidden)
    assert.match($('replayHud').textContent,/未核对/)
  })
}
for(const variant of ['primary','extra']) {
  test('BUG-509 verify the dimensions of the pose source at capture: '+variant,async()=>{
    const p=await page()
    p.pose.reply({poses:variant==='primary'?[]:[person]})
    p.video.decodedWidth=1280
    if(variant==='primary') {
      await p.next(100)
      p.pose.reply({poses:[arm(0,low)]})
      p.click()
    } else {
      p.click()
      await p.paint()
      p.pose.reply({zoom:[arm(3,low)]})
    }
    p.video.decodedWidth=1920
    assert.equal(mark(p).current.side,null)
  })
}
test('BUG-510 a file error or closing the player cannot silently erase a mark',async()=>{
  const p=await page(),$=p.$
  const row=mark(p)
  let count=0
  const ask=()=>p.window.onbeforeunload({preventDefault(){count++}})
  ask()
  assert.equal(count,1)
  p.video.error={}
  p.video.onerror()
  assert.equal($('events').children[0],row)
  assert(row.children[0].disabled)
  ask()
  assert.equal(count,2)
  p.window.confirm=()=>false
  await p.open()
  assert.equal($('events').children[0],row)
  row.children[1].onclick()
  ask()
  assert.equal(count,2)
})
for(const flip of [true,false]) {
  test('BUG-511 no saved pose from two superimposed candidates: '+flip,async()=>{
    const p=await page(),partial=arm(0,low)
    delete partial[16]
    const poses=[arm(0,low),partial]
    p.pose.reply({poses:flip?poses.reverse():poses})
    p.click()
    const e=mark(p).current
    assert.equal(e.side,null)
    assert.equal(e.samples[0].metrics.length,0)
  })
}

for(const key of ['videoWidth','videoHeight']) for(const phase of ['capture','reply']) {
  test('BUG-509 transient resize at detail '+phase+' of '+key,async()=>{
    const p=await page(),v=p.video,original=v[key]
    p.pose.reply({poses:[person]})
    p.click()
    const resize=()=>{v[key]=key==='videoWidth'?1280:720}
    if(phase==='capture') resize()
    await p.paint()
    v[key]=original
    if(phase==='reply') resize()
    if(p.pose.frames[0]?.refine) p.pose.reply({zoom:[arm(2,low)]})
    v[key]=original
    const e=mark(p).current
    assert.equal(e.side,null)
    assert.equal(e.samples[0].pose,null)
    assert.equal(e.samples[0].metrics.length,0)
    assert(!p.$('metrics').hasAttribute('aria-busy'))
  })
}

// TEST-341. Real callbacks, with independently controlled notification timing.
async function indexed(pts=38450,actual=pts) {
  const p=await page(),$=p.$
  $('file').onchange({target:{files:[new Blob(['movie'])]}})
  p.video.onloadeddata()
  p.workers.timeline.emit(new Float64Array([0,pts,63000,123000]))
  assert.equal($('frameStatus').dataset.index,'0')
  $('frameNext').onclick()
  assert.equal($('frameStatus').dataset.state,'pending')
  assert.equal(mark(p),undefined)
  $('addNote').onclick()
  assert($('noteEditor').hidden)
  p.sourceTime(()=>actual)
  await seeked(p)
  assert.equal($('frameStatus').dataset.index,'1')
  return p
}
for(const fault of ['time','geometry']) {
  test('BUG-513 reject new image while writing verified step: '+fault,async()=>{
    const p=await indexed()
    let n=0
    p.sourceTime(v=>{
      if(++n===1) return 38450
      if(fault==='geometry') {v.videoWidth=1280;v.videoHeight=720;return 38450}
      return 0
    })
    assert.equal(mark(p),undefined)
    assert.equal(p.$('frameStatus').dataset.state,'failed')
  })
}
for(const [table,actual] of [[38500,38499],[38501,38499],[38498,38500],[38450,38450]]) {
  test('BUG-514 exact note follows unique frame at '+[table,actual],async()=>{
    const p=await indexed(table,actual),$=p.$
    $('addNote').onclick()
    const ms=Math.round(actual/1000)
    assert($('noteAt').textContent.includes('00:00.0'+ms))
    $('noteText').value='帧'
    $('saveNote').onclick()
    $('noteList').children[0].children[0].onclick()
    assert(Math.abs(p.video.currentTime*1e6-table-100)<1)
  })
}
test('BUG-516 delayed seeking cannot invalidate a confirmed frame guard',async()=>{
  const p=await indexed()
  p.video.onseeking()
  p.sourceTime(()=>38458)
  assert.equal(mark(p),undefined)
  assert.equal(p.$('frameStatus').dataset.state,'failed')
  p.video.onseeking()
  p.video.onseeked()
  assert.equal(p.$('frameStatus').dataset.state,'failed')
  assert.equal(mark(p),undefined)
  p.$('back').onclick()
  p.sourceTime(()=>0)
  await seeked(p)
  assert.equal(p.$('frameStatus').dataset.index,'0')
})
test('M5.31 obsolete and malformed file index replies do not move a replacement',async()=>{
  const p=await page(),$=p.$
  function open() {
    $('file').onchange({target:{files:[new Blob(['movie'])]}})
    p.video.onloadeddata()
    return p.workers.timeline
  }
  const first=open(),second=open()
  assert(first.stopped)
  first.emit(new Float64Array([0,10]))
  assert.equal($('frameStatus').dataset.state,'loading')
  second.emit(null)
  first.emit(new Float64Array([0,10]))
  assert.equal($('frameStatus').dataset.state,'unsupported')
  assert($('frameNext').disabled && !$('forward').disabled)
  assert(mark(p).current.manual)
})

test('BUG-516 a divergent playhead at seeked is a failed step, not a normal pause',async()=>{
  const p=await indexed()
  p.$('frameNext').onclick()
  p.video.currentTime+=.000010
  p.video.onseeked()
  assert.equal(mark(p),undefined)
  assert.equal(p.$('frameStatus').dataset.state,'failed')
  p.$('addNote').onclick()
  assert(p.$('noteEditor').hidden)
})

for(const fault of ['none','callback','old','width']) {
  test('BUG-518 lock both analysis inputs to the verified image: '+fault,async()=>{
    const p=await page(),v=p.video,$=p.$
    $('file').onchange({target:{files:[new Blob(['movie'])]}})
    v.onloadeddata()
    p.workers.timeline.emit(new Float64Array([0,33333,66000]))
    const drain=async()=>{
      const poses=[],balls=[]
      for(let i=0;i<6;i++) {
        await tick()
        if(p.pose.frames.length) {
          poses.push(p.pose.frames[0].ms)
          p.pose.reply({poses:[arm(0,low)]})
        }
        if(p.shuttle.frames.length) {
          balls.push(p.shuttle.frames[0].ms)
          p.shuttle.reply(flight)
        }
      }
      return [poses,balls]
    }
    await drain()
    $('frameNext').onclick()
    v.seeking=true
    v.onseeking()
    v.seeking=false
    p.sourceTime(v=>{
      const bitmap=new Error().stack.includes('bitmap (compare.js')
      v.decodedWidth=bitmap && fault==='width'?1440:1920
      return bitmap && fault==='old'?0:33333
    })
    v.onseeked()
    await tick()
    if(fault==='callback') {
      p.listener()(0,{mediaTime:0})
      await tick()
    }
    const bad=fault==='width' || fault==='old'
    assert.deepEqual(await drain(),bad?[[],[]]:[[33],[33]])
    assert.equal($('frameStatus').dataset.state,bad?'failed':'ready')
    if(bad) {
      assert.equal(mark(p),undefined)
      assert($('badge').hidden)
    }
  })
}

for(const mode of ['callback','quiet','changed','stale']) {
  test('BUG-520 paused seek retries an old capture at most once: '+mode,async()=>{
    const p=await page(),v=p.video
    p.pose.reply({poses:[person]})
    p.shuttle.reply(flight)
    v.currentTime=.8
    let shots=0
    p.sourceTime(()=>{
      if(new Error().stack.includes('bitmap (compare.js')) shots++
      return 1400000
    })
    await seeked(p)
    assert.equal(shots,1)
    assert.equal(p.pose.frames.length,0)
    if(mode!=='stale') p.sourceTime(v=>Math.round(v.currentTime*1e6))
    if(mode==='callback') {
      await p.next(800)
      assert.equal(p.pose.frames.length,1)
    }
    if(mode==='changed') {
      v.currentTime=1.6
      await seeked(p)
    }
    await pauseFor(130)
    if(mode==='stale') {
      assert.equal(shots,2)
      assert.equal(p.pose.frames.length,0)
    } else {
      assert.deepEqual(p.pose.frames.map(f=>f.ms),[mode==='changed'?1600:800])
      p.pose.reply({poses:[person]})
      assert.equal(p.$('playerCount').textContent,'1')
    }
  })
}

// TEST-343. Controlled fullscreen transitions invoke the actual UI handlers.
function fullscreen(p,active=true) {
  const doc=p.document
  doc.fullscreenElement=active?p.$('deck'):null
  doc.onfullscreenchange()
  assert.equal(p.$('fullBar').hidden,!active)
}
const fullValues=p=>column(p,'full')
const blank=['—','—','—']
test('M5.32 fullscreen follows hand, selection, release and collapsed view',async()=>{
  const p=await page(),$=p.$
  p.pose.reply({poses:[arm(0,low),arm(400,high)]})
  p.click()
  fullscreen(p)
  assert.deepEqual(fullValues(p),['90°','—','—'])
  assert.match($('fullSource').textContent,/暂停/)
  $('fullSide').value='left'
  $('fullSide').onchange()
  assert.equal($('side').value,'left')
  assert.deepEqual(fullValues(p),blank)
  $('fullSide').value='right'
  $('fullSide').onchange()
  $('fullToggle').onclick()
  assert($('fullReadings').hidden)
  p.click(1360)
  $('fullToggle').onclick()
  assert(!$('fullReadings').hidden)
  assert.deepEqual(fullValues(p),['68°','—','—'])
  $('fullRelease').onclick()
  assert.deepEqual(fullValues(p),blank)
  assert($('badge').hidden)
  fullscreen(p,false)
})
for(const id of ['Bones','Trail','Speed','Analysis']) {
  test('M5.32 independent fullscreen switch '+id,async()=>{
    const p=await startArms([arm(0,low)]),$=p.$
    fullscreen(p)
    const toggle=$('full'+id),source=$(id.toLowerCase())
    toggle.onclick()
    assert.equal(toggle.attributes.get('aria-pressed'),'false')
    assert(!source.checked)
    for(const other of ['bones','trail','speed','analysis'])
      if($(other)!==source) assert($(other).checked)
    assert.equal(fullValues(p)[0],id==='Analysis'?'—':'90°')
    fullscreen(p,false)
    source.checked=true
    source.onchange()
    fullscreen(p)
    assert.equal(toggle.attributes.get('aria-pressed'),'true')
    assert.equal(fullValues(p)[0],id==='Analysis'?'—':'90°')
  })
}
test('M5.33 only the current local refinement may be shown',async()=>{
  const p=await page()
  fullscreen(p)
  p.pose.reply({poses:[person]})
  p.click()
  await p.paint()
  p.pose.reply({zoom:[arm(2,low)]})
  assert.match(p.$('fullSource').textContent,/局部复查/)
  assert.equal(fullValues(p)[0],'90°')
  p.sourceTime(()=>1234)
  p.video.ontimeupdate()
  assert.deepEqual(fullValues(p),blank)
  assert.doesNotMatch(p.$('fullSource').textContent,/局部复查/)
})
test('M5.33 fullscreen replay honours recorded hand, empty intervals and exact still',async()=>{
  const p=await lifts(2),$=p.$
  $('side').value='left'
  $('side').onchange()
  fullscreen(p)
  await slow(p)
  assert.equal($('fullSide').value,'right')
  assert($('fullSide').disabled)
  for(const [ms,angle] of [[700,'—'],[1000,'90°'],[1041,'—'],[1100,'117°'],[1200,'68°']]) {
    await p.next(ms)
    assert.equal(fullValues(p)[0],angle)
    assert.match($('fullSource').textContent,/回看/)
  }
  await p.next(1650)
  assert.deepEqual(fullValues(p),blank)
  await atCue(p,1.2)
  assert.equal(fullValues(p)[0],'68°')
  p.sourceTime(()=>1200001)
  fullscreen(p,false)
  fullscreen(p)
  assert.deepEqual(fullValues(p),blank)
  assert.equal($('side').value,'left')
})
for(const mode of ['seek','expired','crossing','missing','replace','failure']) {
  test('M5.33 blank fullscreen on '+mode,async()=>{
    const p=await startArms([arm(0,low)])
    fullscreen(p)
    assert.equal(fullValues(p)[0],'90°')
    if(mode==='seek') {
      p.video.seeking=true
      p.video.onseeking()
    } else if(mode==='replace') await p.open()
    else if(mode==='failure') {
      p.video.error={}
      p.video.onerror()
    } else {
      await p.next(mode==='expired'?221:40)
      if(mode!=='expired') p.pose.reply({poses:mode==='crossing'?[arm(-20,low),arm(20,high)]:[]})
    }
    assert.deepEqual(fullValues(p),blank)
    fullscreen(p,false)
    fullscreen(p)
    assert.deepEqual(fullValues(p),blank)
  })
}

for(const before of [true,false]) {
  test('BUG-521 correction transitions update the fullscreen analysis switch '+before,async()=>{
    const p=await lifts(),$=p.$
    p.items[0].children[0].onclick()
    await atCue(p,.2)
    if(before) fullscreen(p)
    $('correct').onclick()
    if(!before) fullscreen(p)
    assert($('fullAnalysis').disabled)
    $('fullAnalysis').onclick()
    assert.equal($('fixEditor').hidden,false)
    $('fixCancel').onclick()
    await atCue(p,.2)
    assert.equal($('fullAnalysis').disabled,false)
    $('fullAnalysis').onclick()
    assert.equal($('analysis').checked,false)
  })
}
for(const mode of ['paused','clock']) {
  test('BUG-522 stalled frame notification cannot retain a skeleton on '+mode,async()=>{
    const p=await startArms([arm(0,low)]),v=p.video
    fullscreen(p)
    assert.equal(fullValues(p)[0],'90°')
    v.currentTime=mode==='paused'?.04:.35
    p.sourceTime(()=>mode==='paused'?33333:333333)
    if(mode==='paused') v.pause()
    else v.ontimeupdate()
    await tick()
    assert.deepEqual(fullValues(p),blank)
    assert.deepEqual(readings(p),blank)
    assert.equal(p.segments.length,0)
    assert(p.$('badge').hidden)
    assert.equal(p.pose.frames[0]?.ms,mode==='paused'?33:333)
  })
}

for(const paused of [true,false]) {
  test('BUG-522 stale 4K detector reply cannot repopulate a stalled picture '+paused,async()=>{
    const p=await page(),v=p.video
    p.pose.reply({poses:[]})
    p.shuttle.reply(flight)
    v.videoWidth=3840
    v.videoHeight=2160
    v.paused=false
    await p.next(40)
    p.sourceTime(()=>40000)
    v.currentTime=.39
    if(paused) v.pause()
    else v.ontimeupdate()
    await tick()
    p.pose.reply({poses:[arm(0,low)]})
    await tick()
    assert.equal(p.pose.frames.length,0)
    assert.equal(p.$('playerCount').textContent,'0')
    p.sourceTime(()=>400000)
    await p.next(400)
    assert.equal(p.pose.frames[0].ms,400)
    p.pose.reply({poses:[arm(0,low)]})
    assert.equal(p.$('playerCount').textContent,'1')
  })
}
test('BUG-522 discard in-flight first image after the decoder advances on pause',async()=>{
  const p=await page()
  p.video.paused=false
  p.video.currentTime=.033
  p.video.pause()
  await tick()
  p.pose.reply({poses:[arm(0,low)]})
  await tick()
  assert.equal(p.$('playerCount').textContent,'0')
  assert.equal(p.pose.frames[0].ms,33)
  p.pose.reply({poses:[arm(0,low)]})
  assert.equal(p.$('playerCount').textContent,'1')
})

for(const mode of ['normal','rotation','geometry','failed','stale']) {
  test('M3.35 4K direct capture, orientation and fallback '+mode,async()=>{
    const p=await page(),v=p.video
    p.pose.reply({poses:[]})
    p.shuttle.reply(flight)
    v.videoWidth=3840
    v.videoHeight=2160
    v.paused=false
    p.sourceTime(v=>{
      v.decodedWidth=mode==='geometry'?3838:3840
      v.rotation=mode==='rotation'?90:0
      return Math.round(v.currentTime*1e6)
    })
    await p.next(100)
    const direct=!['rotation','geometry'].includes(mode)
    for(const lane of [p.pose,p.shuttle]) assert.equal(lane.frames[0].direct,direct)
    if(mode==='failed' || mode==='stale') {
      if(mode==='stale') {
        v.currentTime=.5
        await seeked(p)
      }
      p.pose.reply({retryBitmap:true})
      await tick()
      assert.equal(p.pose.frames[0].direct,mode==='stale')
    }
  })
}

for(const mode of ['missing','geometry','invalid','stale']) {
  test('BUG-525 only fresh playing frames can recover the bitmap fallback '+mode,async()=>{
    const p=await page(),v=p.video
    p.pose.reply({poses:[]})
    p.shuttle.reply(flight)
    v.videoWidth=3840
    v.videoHeight=2160
    v.paused=false
    p.sourceTime(v=>{
      if(mode==='missing') throw Error('VideoFrame unavailable')
      if(mode==='geometry') v.decodedWidth=3838
      if(mode==='invalid') return null
      return mode==='stale'?40000:Math.round(v.currentTime*1e6)
    })
    await p.next(40)
    const old=p.listener()
    v.currentTime=.39
    v.ontimeupdate()
    p.pose.reply({poses:[arm(0,low)]})
    p.shuttle.reply(flight)
    await tick()
    assert.equal(p.$('playerCount').textContent,'0')
    old(0,{mediaTime:.39})
    await tick()
    assert.equal(p.pose.frames.length,0)
    p.listener()(0,{mediaTime:.25})
    await tick()
    assert.equal(p.pose.frames.length,0)
    v.pause()
    await p.next(400)
    assert.equal(p.pose.frames.length,0)
    await v.play()
    await p.next(440)
    for(const lane of [p.pose,p.shuttle]) {
      if(mode==='stale') assert.equal(lane.frames.length,0)
      else {
        assert.equal(lane.frames[0]?.ms,440)
        assert.equal(lane.frames[0].direct,false)
        assert.equal(lane.frames[0].sourceUs,null)
      }
    }
    if(mode!=='stale') {
      p.pose.reply({poses:[arm(0,low)]})
      p.shuttle.reply(flight)
      assert.equal(p.$('playerCount').textContent,'1')
      await p.next(480)
      for(const lane of [p.pose,p.shuttle]) assert.equal(lane.frames[0]?.ms,480)
    }
  })
}

for(const mode of ['clock','reply','behind']) {
  test('BUG-522 age displayed and arriving poses against the playback clock '+mode,async()=>{
    const p=await page(),v=p.video
    p.pose.reply({poses:[]})
    p.shuttle.reply(flight)
    v.videoWidth=3840
    v.videoHeight=2160
    v.paused=false
    await p.next(40)
    p.pose.reply({poses:[arm(0,low)]})
    p.shuttle.reply(flight)
    p.click()
    fullscreen(p)
    await p.next(mode==='clock'?200:100)
    v.currentTime=.26
    v.ontimeupdate()
    assert.equal(fullValues(p)[0],'90°')
    if(mode==='clock') {
      v.currentTime=.261
      v.ontimeupdate()
    } else {
      if(mode==='behind') await p.next(275)
      v.currentTime=.36
      p.pose.reply({poses:[arm(0,high)]})
    }
    await tick()
    assert.deepEqual(fullValues(p),blank)
    assert.deepEqual(readings(p),blank)
    assert.equal(p.$('playerCount').textContent,'0')
    assert(p.$('badge').hidden)
    if(mode==='clock') {
      p.pose.reply({poses:[arm(0,high)]})
      assert.equal(p.$('playerCount').textContent,'1')
      assert.equal(fullValues(p)[0],'68°')
    }
  })
}
