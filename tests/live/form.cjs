// TEST-313. Projected points only, in original video pixels and milliseconds.
'use strict'
const assert = require('node:assert/strict')
const {test} = require('node:test')
require('../../components/rl_live/form.js')
const {create} = RallyForm

const low = [550,230], mid = [560,200], raised = [530,130]
function pose({wrist=low,step=0,dx=0,dy=0,left=false,mirror=false,zoom=1}={}) {
  const points = Array(33).fill(null)
  const set = (id,[x,y]) => {
    points[id] = {x:((mirror?960-x:x)*zoom+dx)/960,y:(y*zoom+dy)/540,visibility:.95,presence:.96}
  }
  const arm = left ? 0 : 1
  set(11+arm,[500,180])
  set(13+arm,[550,180])
  set(15+arm,wrist)
  set(23+arm,[500,280])
  set(25+arm,[500,355])
  set(27+arm,[500+step,430])
  set(28-arm,[440,430])
  return points
}
const push = (form,t,input,side='right') => form.push(input,t,960,540,side)
const idle = result => assert.equal(result.event,null)
function empty(result) {
  idle(result)
  assert.deepEqual(result.metrics,[])
  assert.equal(result.phase,'暂停观察')
  assert(result.note.length>0)
}

test('原图宽高、球员左右和镜像画面，指标不超过三项',()=>{
  for (const left of [false,true]) for (const mirror of [false,true]) {
    const form=create(), name=left?'左':'右', side=left?'left':'right'
    const source=Object.freeze(pose({left,mirror,wrist:[590,220]}).map(Object.freeze))
    const result=push(form,0,source,side)
    assert.deepEqual(result.metrics,[
      {label:name+'肘投影角',value:'135°'},
      {label:name+'膝投影角',value:'180°'},
      {label:'双踝横距',value:'60 像素'}
    ])
    idle(result)
    assert.deepEqual(form.push(source,80,1920,1080,side).metrics.map(m=>m.value),['135°','180°','120 像素'])
    empty(push(form,180,source,left?'right':'left'))
  }
})

test('按原片时间提示抬腕与随后挥动，单帧、重复帧和持续高位不重复记事件',()=>{
  for (const left of [false,true]) for (const mirror of [false,true]) {
    const form=create()
    const add=(t,wrist)=>push(form,t,pose({left,mirror,wrist}),left?'left':'right')
    idle(add(1800,low))
    idle(add(1900,mid))
    const up=add(2000,raised)
    assert.equal(up.phase,'举拍线索')
    assert.equal(up.event.t,2000)
    assert.equal(up.event.title,up.phase)
    assert.equal(up.event.note,up.note)
    assert.equal(up.event.from,1800)
    assert.equal(up.event.side,left?'left':'right')
    assert.deepEqual(up.event.samples.map(s=>s.t),[1800,1900,2000])
    assert.deepEqual(up.event.samples.at(-1).metrics,up.metrics)
    assert.match(up.event.summary,/肘.*90°.*68°/)
    assert.match(up.note,/肩上方 50 像素/)
    idle(add(2000,raised))
    idle(add(2100,raised))
    idle(add(2200,[590,155]))
    const swing=add(2300,[625,180])
    assert.equal(swing.event.title,'挥动线索')
    assert.equal(swing.event.t,2300)
    assert.equal(swing.event.from,swing.event.samples[0].t)
    assert.ok(swing.event.from>=2000)
    assert.match(swing.event.summary,/肘/)
    assert.match(swing.note,/相对肩移动/)
    idle(add(2370,[640,180]))
    for(const note of [up.note,swing.note]) assert.doesNotMatch(note,/触球|扣杀|球种|受力|受伤|好坏/)
  }
})

test('跨步同时要求双踝拉开和持拍侧膝角减小，单有站距变化不算',()=>{
  for (const left of [false,true]) for (const mirror of [false,true]) {
    const form=create(),side=left?'left':'right'
    const rows=[0,35,70].map((step,i)=>push(form,120*i,pose({step,left,mirror}),side))
    idle(rows[0]); idle(rows[1])
    assert.equal(rows[2].event.title,'跨步线索')
    assert.equal(rows[2].event.t,240)
    assert.equal(rows[2].event.from,0)
    assert.match(rows[2].event.summary,/膝.*180°.*137°/)
    assert.match(rows[2].event.note,/60 增至 130 像素/)
    assert.match(rows[2].event.note,/180° 变为 137°/)
  }
  const form=create()
  for(const [i,dx] of [0,35,70].entries()){
    const points=pose()
    points[27].x-=dx/960
    idle(push(form,120*i,points))
  }
})

test('书签保留原来的关节和读数，不依赖后续帧或当前选人',()=>{
  const form=create()
  const a=pose(), b=pose({wrist:mid}), c=pose({wrist:raised})
  b[26].visibility=.25
  const first=push(form,0,a)
  push(form,90,b)
  const {event}=push(form,180,c)
  assert.equal(event.samples.length,3)
  form.reset()
  a[16].x=0
  first.metrics[0].value='0°'
  assert.equal(event.samples[0].pose[16].x,550/960)
  assert.equal(event.samples[0].metrics[0].value,'90°')
  assert.equal(event.samples[1].pose[26],null)
  assert.equal(event.samples[1].metrics.some(m=>m.label.includes('膝')),false)
  assert.ok(event.samples.every(s=>s.pose.slice(0,11).every(p=>!p)))
})

test('肩髋不足则暂停，腕、膝、踝分别失效时只显示有依据的指标',()=>{
  const form=create()
  for(const x of [null,undefined,{},[],Array(33)]) empty(push(form,100,x))
  for(const bad of [{x:NaN},{x:-.01},{y:1.01},{visibility:.32},{presence:0},{visibility:Infinity}]){
    const points=pose()
    Object.assign(points[12],bad)
    empty(push(form,100,points))
  }
  const small=pose({zoom:.2})
  empty(push(form,120,small))
  const folded=pose({wrist:[551,180]})
  assert.deepEqual(push(form,150,folded).metrics.map(m=>m.label),['右膝投影角','双踝横距'])
  for(const [joint,labels] of [[16,['右膝投影角','双踝横距']],[26,['右肘投影角','双踝横距']],
                                 [28,['右肘投影角']],[27,['右肘投影角','右膝投影角']]]){
    const points=pose()
    points[joint].presence=.4
    assert.deepEqual(push(form,180,points).metrics.map(m=>m.label),labels)
  }
  const points=pose()
  for(const p of points) if(p) delete p.presence
  assert.equal(push(form,210,points).metrics.length,3)
  for(const args of [[-1,960,540,'right'],[NaN,960,540,'left'],[0,0,0,'left'],[0,960,540,'unknown']]){
    empty(form.push(pose(),...args))
  }
})

test('目标丢失、局部遮挡、跳时、换手、尺寸变化及重置不能跨段形成提示',()=>{
  for(const mode of ['lost','wrist','skip','back','hand','size','jump','reset']){
    const form=create()
    idle(push(form,1000,pose()))
    idle(push(form,1100,pose({wrist:mid})))
    if(mode==='lost') empty(push(form,1150,null))
    if(mode==='wrist') {
      const partial=pose({wrist:mid})
      partial[16].visibility=.1
      idle(push(form,1150,partial))
    }
    if(mode==='hand') idle(push(form,1150,pose({left:true}),'left'))
    if(mode==='size') idle(form.push(pose(),1150,1920,1080,'right'))
    if(mode==='reset') form.reset()
    const t=mode==='skip'?1451:mode==='back'?1050:1200
    idle(push(form,t,pose({wrist:raised,dx:mode==='jump'?200:0})))
  }
})

test('平移、缩放和单帧跳点不会凭空产生动作，实例之间互不串联',()=>{
  const form=create(), second=create()
  for(let i=0;i<30;i++) {
    idle(push(form,i*60,pose({dx:i*4,dy:-i*3,zoom:1-i*.008})))
    idle(push(second,i*60,pose({wrist:i===9?raised:low})))
  }
  form.reset()
  idle(push(form,0,pose()))
  idle(push(second,100,pose({wrist:mid})))
  idle(push(form,200,pose({wrist:raised})))
  form.reset()
  for(let i=0;i<60;i++) idle(push(form,10*i,pose({wrist:raised})))
})

test('暂停说明区分持拍肩髋、画面太小和局部缺失，不补角度',()=>{
  const view=source=>push(create(),0,source)
  const hidden=pose()
  hidden[12].visibility=.6
  assert.match(view(hidden).note,/右肩/)
  const tiny=view(pose({zoom:.22}))
  empty(tiny)
  assert.match(tiny.note,/太小/)
  assert(!view(pose()).hint)
  for(const [joint,name] of [[16,'右腕'],[14,'右肘'],[26,'右膝'],[28,'右踝'],[27,'左踝']]) {
    const points=pose()
    points[joint].visibility=.64
    const result=view(points)
    assert.match(result.hint,new RegExp(name))
    assert(result.metrics.length>0)
  }
  assert.match(view(pose({wrist:[551,180]})).hint,/太短/)
  const incomplete=pose()
  incomplete[16]=incomplete[28]=null
  const none=view(incomplete)
  empty(none)
  assert.match(none.note,/右腕/)
  assert.match(none.note,/右踝/)
  const left=pose({left:true})
  left[15]=null
  assert.match(push(create(),0,left,'left').hint,/左腕/)
})
