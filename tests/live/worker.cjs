// Isolate coordinate conversion from model behaviour. No video or model needed.
'use strict'
const {test}=require('node:test')
const assert=require('node:assert/strict')
const {readFileSync}=require('node:fs')
const {join}=require('node:path')
const vm=require('node:vm')
require('../../components/rl_live/focus.js')

async function experiment(players=null) {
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
  async function frame(tone,epoch=0,target=null) {
    let closed=0
    const frame={width:1280,height:720,close(){closed++},tone}
    const r=await send({frame,ms:150,epoch,target,crop:{x:.25,y:.25,w:.375,h:.5}})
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
