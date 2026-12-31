// Isolate coordinate conversion from model behaviour. No video or model needed.
'use strict'
const {test}=require('node:test')
const assert=require('node:assert/strict')
const {readFileSync}=require('node:fs')
const {join}=require('node:path')
const vm=require('node:vm')
require('../../components/rl_live/focus.js')

async function experiment(players=null,tiles=[]) {
  const events=[]
  const views=[]
  class Canvas {
    constructor(w,h){this.width=w;this.height=h}
    getContext(){
      return {
        drawImage:(image,...args)=>{this.tone=image.tone;this.box=args},
        getImageData:()=>({data:new Uint8ClampedArray(this.width*this.height*4).fill(this.tone)})
      }
    }
  }
  const positions=[-.05,0,.5,1,1.05,NaN]
  const model={detect(view) {
    views.push(view.box)
    if(players && view.box.length===4) return {landmarks:players}
    if(tiles.length && view.box.length===8) return {landmarks:tiles.shift()}
    return {landmarks:[positions.map(x=>({x,y:.25,visibility:.9,presence:.95}))]}
  }}
  const self={exports:{PoseLandmarker:{createFromOptions:async()=>model}}}
  const context=vm.createContext({self,OffscreenCanvas:Canvas,RallyFocus,postMessage:e=>events.push(e)})
  vm.runInContext(readFileSync(join(__dirname,'../../components/rl_live/worker.js'),'utf8'),context)
  const send=async data=>{
    await self.onmessage({data})
    const event=events.shift()
    assert(!event.failed,event.detail)
    return event
  }
  await send({kind:'pose',device:'CPU'})
  async function frame(tone,epoch=0,target=null,search=null,refine=false) {
    let closed=0
    const frame={width:1280,height:720,close(){closed++},tone}
    const r=await send({frame,ms:150,epoch,target,search,refine,crop:{x:.25,y:.25,w:.375,h:.5}})
    assert.equal(closed,1)
    return r
  }
  return {frame,views}
}

test('wide and cropped measurements share source coordinates and discard extrapolations',async()=>{
  const {frame,views}=await experiment()
  const result=await frame(28)
  assert.deepEqual(views,[[0,0,1024,576],[320,180,480,360,0,0,384,288]])
  for(const p of [result.poses[0],result.zoom[0]]) {
    for(const i of [0,4,5]) assert.equal(p[i],null)
    for(const i of [1,2,3]) assert(RallyFocus.visible(p[i]))
  }
  assert.equal(result.poses[0][2].x,.5)
  assert.equal(result.zoom[0][2].x,.4375)
  assert.equal(result.zoom[0][2].y,.375)
})

test('a large scene change drops crop evidence, but resets and small variations do not',async()=>{
  const {frame}=await experiment()
  assert.equal((await frame(20)).cut,false)
  assert.equal((await frame(21)).cut,false)
  const cut=await frame(200)
  assert.equal(cut.cut,true)
  assert.equal(cut.zoom.length,0)
  assert.equal(cut.poses.length,1)
  assert.equal((await frame(25,1)).cut,false)
})

test('reserve a second pass for an unseen target, including one next to a visible person',async()=>{
  const person=Array.from({length:33},(_,i)=>({x:.5,y:i<20?.45:.55,visibility:.95}))
  const {frame,views}=await experiment([person])
  const target={x:.5,y:.5,size:.1}
  const visible=await frame(50,0,target)
  assert.equal(visible.poses.length,1)
  assert.equal(visible.zoom.length,0)
  assert.equal(views.length,1)
  const missing=await frame(50,0,{...target,x:.38})
  assert.equal(missing.poses.length,1)
  assert.equal(missing.zoom.length,1)
  assert.equal(views.length,3)
})

const probe={x:.5,y:.5,ms:150,paused:true}
const at=x=>Array.from({length:33},(_,i)=>({x,y:i<20?.44:.56,visibility:.95}))
test('a paused click tries a tighter field only when still missing and stops on a usable observation',async()=>{
  for(const pass of [0,1,2,3]) {
    const {frame,views}=await experiment(pass?[]:[at(.5)],[...Array(Math.max(0,pass-1)).fill([]),[at(.5)]])
    const result=await frame(42,0,null,probe)
    assert.equal(views.length,1+pass)
    const people=RallyFocus.describe([...result.poses,...result.zoom],1280/720)
    assert.equal(people.length,1)
    assert(RallyFocus.pick(people,probe,1280/720).player)
    assert.equal(result.ms,150)
  }
})

test('two candidates in the first crop prevent a misleading single-person retry',async()=>{
  const {frame,views}=await experiment([],[[at(.46),at(.54)],[at(.5)]])
  const result=await frame(30,0,null,probe)
  const people=RallyFocus.describe(result.zoom,1280/720)
  assert.equal(views.length,2)
  assert(RallyFocus.pick(people,probe,1280/720).ambiguous)
})

test('no observation can be borrowed from an unrelated area or from after a cut',async()=>{
  const {frame,views}=await experiment([],[[at(.7)],[at(.8)],[at(.9)],[at(.5)]])
  assert.equal((await frame(30,0,null,probe)).zoom.length,0)
  assert.equal(views.length,4)
  assert.equal((await frame(200,0,null,probe)).zoom.length,0)
  assert.equal(views.length,5)
})

test('M3.25 paused refinement uses only the provided crop and cannot change cut history',async()=>{
  const {frame,views}=await experiment()
  await frame(20)
  const before=views.length
  const extra=await frame(200,0,null,null,true)
  assert.equal(extra.refine,true)
  assert.equal(extra.poses,undefined)
  assert.equal(extra.zoom.length,1)
  assert.equal(views.length,before+1)
  assert.equal(views.at(-1).length,8)
  assert.equal((await frame(20)).cut,false)
})

// TEST-345. Exercise the real cut and shuttle state across an input change.
async function uhd(kind) {
  let scans=0,reply
  class Canvas {
    constructor(width,height){this.width=width;this.height=height}
    getContext() {
      return {
        drawImage:image=>{this.tone=image.tone;this.x=image.x},
        getImageData:()=>{
          const {width,height,x}=this
          const data=new Uint8ClampedArray(4*width*height).fill(this.tone)
          if(x) for(let i=50;i<55;i++) data.fill(235,4*(i*width+x),4*(i*width+x+5))
          return {width,height,data}
        }
      }
    }
  }
  const detector={detect(){
    if(++scans===2) throw Error('simulated transfer path failure')
    return {landmarks:[]}
  }}
  const self={exports:{PoseLandmarker:{createFromOptions:async()=>detector}}}
  const ctx=vm.createContext({self,OffscreenCanvas:Canvas,RallyFocus,postMessage:d=>{reply=d}})
  for(const name of ['shuttle','worker'])
    vm.runInContext(readFileSync(join(__dirname,'../../components/rl_live',name+'.js'),'utf8'),ctx)
  await self.onmessage({data:{kind,device:'CPU'}})
  return async function send(tone,ms,sourceUs,direct,x) {
    let closed=0
    const frame={tone,x,close(){closed++},...(direct?
      {displayWidth:3840,displayHeight:2160,timestamp:sourceUs}:{width:3840,height:2160})}
    reply=null
    await self.onmessage({data:{frame,epoch:1,seq:ms,ms,direct,sourceUs}})
    assert.equal(closed,1)
    return reply
  }
}
test('BUG-523 fallback preserves a scene cut after a failed direct observation',async()=>{
  const frame=await uhd('pose')
  assert.equal((await frame(10,0,0,true)).cut,false)
  assert.equal((await frame(200,33,33000,true)).retryBitmap,true)
  assert.equal((await frame(200,33,33000,false)).cut,true)
})
for(const mode of ['direct','fallback','missing']) {
  test('BUG-524 4K speed uses original dimensions and one consistent clock: '+mode,async()=>{
    const frame=await uhd('shuttle')
    await frame(35,960,1000000,true)
    await frame(35,1000,1040000,true,50)
    const {ball}=await frame(35,1041,mode==='missing'?null:1080000,mode==='direct',60)
    if(mode==='missing') {
      assert.equal(ball.speed,null)
      assert.equal(ball.trail.length,0)
    } else {
      assert.equal(ball.trail.length,2)
      assert(Math.abs(ball.speed-1000)<.001)
    }
  })
}
