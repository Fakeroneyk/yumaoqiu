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
  const ctx=new Proxy({},{get:(_,name)=>name==='getExtension'?()=>null:noop})
  const nodes={},workers={}
  const element=()=>({dataset:{},append:noop,prepend:noop,replaceChildren:noop,
    set textContent(value) { this.text=String(value) },
    get textContent() { return this.text??'' },
    getContext:()=>ctx,checked:true})
  const $=id=>nodes[id]??=element()
  const overlay=$('overlay'),video=$('video')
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
  const click=()=>overlay.onclick({offsetX:960,offsetY:540})
  const {pose,shuttle}=workers
  pose.emit({ready:true,mode:'CPU'})
  shuttle.emit({ready:true,mode:'pixel'})
  await open()
  return {$,video,pose,shuttle,open,next,click}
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
