// TEST-331. Synthetic source-coordinate observations with the real action detector.
'use strict'
const {test}=require('node:test')
const assert=require('node:assert/strict')
require('../../components/rl_live/form.js')
require('../../components/rl_live/focus.js')
require('../../components/rl_live/correct.js')
function pose(x,t=0,left=false) {
  const p=Array(33),s=left?-1:1
  const xy=(dx,dy)=>({x:(x+dx)/1280,y:(360+dy)/720,visibility:.99,presence:.99})
  for(const [j,dx,dy] of [[11,-25,-50],[12,25,-50],[23,-25,50],[24,25,50]]) p[j]=xy(dx,dy)
  const [dx,dy]=[[75,0],[85,-30],[55,-100]][t]
  p[left?13:14]=xy(75*s,-50)
  p[left?15:16]=xy(dx*s,dy)
  return p
}
const person=x=>RallyFocus.describe([pose(x)],1280/720)[0]
function start(side='right',to=1200) {
  return RallyCorrect.tracker({from:1000,first:1000,to,side,width:1280,height:720,
    focus:person(900),selection:{x:900/1280,y:.5}})
}
function d(ms,x=900,t=0,others=[],left=false) {
  return {ms,poses:[...others,pose(x,t,left)],zoom:[]}
}
test('M3.31 only the reselected hand and player contribute to this action',()=>{
  for(const side of ['left','right']) {
    const r=start(side)
    for(const i of [0,1,2]) r.put(d(1000+i*100,900+i*3,i,[pose(300,2-i)],side==='left'))
    const e=r.finish()
    assert.equal(e.title,'举拍线索')
    assert.equal(e.side,side)
    assert.deepEqual(e.samples.map(s=>s.t),[1000,1100,1200])
    assert.equal(e.t,1200)
    assert.equal(e.from,1000)
    assert.ok(e.samples.every(s=>s.pose[11].x>.6))
  }
})
for(const [key,wrong] of Object.entries({
  duplicate:d(1000),prior:d(999),late:d(1201),cut:{...d(1100),cut:true},
  failure:{...d(1100),failed:true},lost:{ms:1100,poses:[]},
  conflict:d(1100,900,1,[pose(950)]),other:d(1100,800),
  elbow:{ms:1100,poses:[pose(900).slice(0,16)]}
})) test('M3.31 reject the whole interval on '+key,()=>{
  const r=start()
  r.put(d(1000))
  assert.throws(()=>r.put(wrong))
})
test('M3.31 no motion, wrong initial player or missing time cannot produce a correction',()=>{
  for(const row of [d(1000,1000),d(1001),d(1000,900,0,[pose(940)])])
    assert.throws(()=>start().put(row))
  const r=start()
  for(const t of [1000,1100,1200]) r.put(d(t))
  assert.throws(()=>r.finish())
  const gap=start('right',1600)
  gap.put(d(1000))
  assert.throws(()=>gap.put(d(1221,900,1)))
})
test('M3.31 stop if the new choice is also reachable from the previous neighbour',()=>{
  const r=start()
  r.put(d(1000,900,0,[pose(990)]))
  assert.throws(()=>r.put(d(1100,930,1)))
})
test('M3.31 independent targets and multiple movements cannot overwrite the first preview',()=>{
  const r=start('right',2200)
  assert.throws(()=>{
    for(let i=0;i<=12;i++) r.put(d(1000+i*100,900,i%3))
    r.finish()
  })
})

test('BUG-494 the first pose must agree with the paused torso and visible limbs',()=>{
  for(const [x,t] of [[980,0],[900,2]]) {
    const focus=RallyFocus.describe([pose(900,t)],1280/720)[0],selection={x:940/1280,y:.5}
    assert.equal(RallyFocus.pick([focus],selection,1280/720).player,focus)
    const r=RallyCorrect.tracker({from:1000,first:1000,to:1200,side:'right',
      width:1280,height:720,focus,selection})
    assert.throws(()=>r.put(d(1000,x,0)),/区分|一致/)
  }
})

test('BUG-495 cancelling a stuck bitmap closes the source, worker, decoder and late image',async()=>{
  const tick=()=>new Promise(resolve=>setImmediate(resolve))
  const closed=[]
  const decoder={set src(value){queueMicrotask(()=>this.onloadeddata())},
    removeAttribute(){},load(){closed.push('decoder')}}
  const worker={postMessage(){queueMicrotask(()=>this.onmessage({data:{ready:true}}))},
    terminate(){closed.push('worker')}}
  const controller=new AbortController()
  let finish
  const api={document:{createElement:()=>decoder},VideoFrame:class {
    timestamp=1000000;displayWidth=1280;displayHeight=720
    close(){closed.push('source')}
  },createImageBitmap:()=>new Promise(resolve=>{finish=resolve})}
  const old=Object.fromEntries(Object.keys(api).map(k=>[k,globalThis[k]]))
  Object.assign(globalThis,api)
  try {
    const run=RallyCorrect.analyse({from:1000,first:1000,target:1000,to:1200,
      width:1280,height:720,createWorker:()=>worker,signal:controller.signal,bytes:()=>new Uint8Array()})
    const failed=assert.rejects(run)
    await tick()
    assert.equal(typeof finish,'function')
    controller.abort()
    await tick()
    const early=closed.slice()
    finish({close(){closed.push('bitmap')}})
    await failed
    await tick()
    assert.deepEqual(early,['source','worker','decoder'])
    assert.deepEqual(closed,[...early,'bitmap'])
  } finally {
    for(const k in old) {
      if(old[k]===undefined) delete globalThis[k]
      else globalThis[k]=old[k]
    }
  }
})

test('BUG-496 a single new torso cannot be shared by two original players',()=>{
  for(const sign of [1,-1]) {
    const x=n=>sign===1?n:1280-n
    const focus=person(x(900)),neighbour=person(x(938)),selection={x:x(870)/1280,y:.5}
    const original=[focus,neighbour]
    assert.equal(RallyFocus.pick(original,selection,1280/720).player,focus)
    const setup={from:1000,first:1000,to:1200,side:'right',width:1280,height:720,focus,selection,original}
    assert.throws(()=>RallyCorrect.tracker(setup).put(d(1000,x(923))),/一致|区分/)
    const r=RallyCorrect.tracker({...setup,original:[focus]})
    for(const i of [0,1,2]) r.put(d(1000+i*100,x(923),i))
    assert.equal(r.finish().title,'举拍线索')
  }
})

test('BUG-496 a neighbour seen only in the selection can contest the next timestamp',()=>{
  const focus=person(900)
  const r=RallyCorrect.tracker({from:1000,first:1000,to:1200,side:'right',width:1280,height:720,
    focus,selection:{x:900/1280,y:.5},original:[focus,person(990)]})
  r.put(d(1000))
  assert.throws(()=>r.put(d(1100,930,1)),/区分/)
})

test('BUG-497 hidden wrist conflicts cannot depend on duplicate order',()=>{
  const missing=pose(900)
  delete missing[14]
  delete missing[16]
  const both=[missing,pose(902,2)]
  for(const poses of [both,[...both].reverse()]) {
    const original=RallyFocus.describe(poses,1280/720)
    const r=RallyCorrect.tracker({from:1000,first:1000,to:1200,side:'right',width:1280,height:720,
      focus:original[0],selection:{x:900/1280,y:.5},original})
    assert.throws(()=>r.put(d(1000)),/重复|区分|一致/)
    const a=start()
    a.put(d(1000))
    assert.throws(()=>a.put({ms:1100,poses}),/重复|区分|一致/)
    assert.throws(()=>start().put({ms:1000,poses:[pose(900)],zoom:[pose(902)]}),/重复|区分|一致/)
  }
})

test('BUG-498 both previous neighbour positions independently constrain the next frame',()=>{
  for(const sign of [-1,1]) for(const [old,fresh] of [[91,113],[113,91],[113,117]]) {
    const x=dx=>640+sign*dx,focus=person(x(0))
    const r=RallyCorrect.tracker({from:1000,first:1000,to:1200,side:'right',width:1280,height:720,
      focus,selection:{x:.5,y:.5},original:[focus,person(x(old))]})
    r.put(d(1000,x(0),0,[pose(x(fresh))]))
    if(Math.min(old,fresh)===91) assert.throws(()=>r.put(d(1100,x(23),1)),/区分/)
    else {
      r.put(d(1100,x(23),1))
      r.put(d(1200,x(23),2))
      assert.equal(r.finish().title,'举拍线索')
    }
  }
})
