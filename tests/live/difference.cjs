// TEST-337. Build actual observations from controlled pixel positions.
// Each ordered pair can be placed at the two chosen anchor observations.
'use strict'
const {test}=require('node:test')
const assert=require('node:assert/strict')
require('../../components/rl_live/form.js')

function record(title,left=false,mirror=false) {
  const form=RallyForm.create(),side=left?'left':'right',h=left?0:1
  const wrists=title==='挥动线索'?[[530,130],[590,155],[625,180]]:
    title==='举拍线索'?[[550,230],[560,200],[530,130]]:Array(3).fill([550,230])
  let event
  for(const [i,[x,y]] of wrists.entries()) {
    const pose=Array(33).fill(null)
    for(const [n,u,v] of [[11+h,500,180],[13+h,550,180],[15+h,x,y],[23+h,500,280],
      [25+h,500,355],[27+h,500+(title==='跨步线索'?35*i:0),430],[28-h,440,430]])
      pose[n]={x:(mirror?960-u:u)/960,y:v/540,visibility:.95}
    event=form.push(pose,1000+120*i,960,540,side,(1000+120*i)*1000).event
  }
  assert.equal(event.title,title)
  return event
}
const angles={'举拍线索':[90,117,68],'挥动线索':[68,148,180],'跨步线索':[180,155,137]}
const compare=(a,b,i=0,j=0)=>RallyForm.contrast(a,b,a.samples[i],b.samples[j])
const titles=Object.keys(angles)

test('every ordered pair uses the correct displayed angle, direction, side and type',()=>{
  const records=titles.flatMap(title=>[false,true].flatMap(left=>[false,true].map(m=>record(title,left,m))))
  let equal=0,greater=0,less=0,skip=0
  for(const a of records) for(const b of records) if(a!==b) {
    for(const i of [0,1,2]) for(const j of [0,1,2]) {
      const {difference,guide}=compare(a,b,i,j)
      assert.doesNotMatch(difference+guide,/得分|正确|错误|触球|好坏|更好|发力|更差|太晚|过早|真实步幅/)
      if(a.title!==b.title || a.side!==b.side) {
        skip++
        assert.match(difference,a.title!==b.title?/动作类型不同/:/持拍手不同/)
        assert.doesNotMatch(difference+guide,/°|像素|比 A/)
        continue
      }
      const joint=(a.side==='left'?'左':'右')+(a.title==='跨步线索'?'膝':'肘')+'投影角'
      const x=angles[a.title][i],y=angles[b.title][j]
      assert(difference.includes(joint))
      if(x===y) {
        equal++
        assert.equal(difference,'A、B 的'+joint+'都显示为 '+x+'°。')
      } else {
        if(y>x) greater++
        else less++
        assert.equal(difference,'A 的'+joint+'为 '+x+'°，B 为 '+y+'°，B 比 A '+(y>x?'大':'小')+' '+Math.abs(x-y)+'°。')
      }
    }
  }
  assert.deepEqual({equal,greater,less,skip},{equal:36,greater:36,less:36,skip:1080})
})

test('occlusion, corrupt metrics and collapsed projections cannot produce a difference',()=>{
  for(const title of titles) for(const side of [false,true]) {
    const h=side?0:1,leg=title==='跨步线索',joint=leg?25+h:13+h
    for(const damage of [
      s=>{s.pose[joint]=null},
      s=>{s.pose[joint].presence=.64},
      s=>{s.pose[joint].visibility=.6499},
      s=>{s.pose[joint].x=Infinity},
      s=>{s.pose[joint].x=-.01},
      s=>{s.pose[joint]=s.pose[joint-2]},
      s=>{s.pose[23+h].visibility=0},
      s=>{s.metrics.splice(leg?1:0,1)},
      s=>{s.metrics[leg?1:0].value='181°'},
      s=>{s.metrics[leg?1:0].label='手肘角度'},
      s=>{s.metrics.push(s.metrics[leg?1:0])},
      s=>{s.width=0},
      s=>{s.height=NaN}
    ]) {
      const a=record(title,side),b=record(title,side,true)
      damage(b.samples[0])
      for(const [one,two] of [[a,b],[b,a]]) {
        const {difference,guide}=compare(one,two)
        assert.doesNotMatch(difference+guide,/°|像素|比 A/)
        assert(difference.includes(one===b?'A':'B'))
      }
    }
  }
  const a=record('举拍线索'),b=record('举拍线索')
  for(const update of [{title:'其它'},{side:'unknown'}]) {
    const {difference}=compare({...a,...update},{...b,...update})
    assert.doesNotMatch(difference,/°|比 A/)
  }
})

test('a zero angle is valid and a 180 degree difference keeps its sign',()=>{
  for(const [i,j] of [[0,180],[180,0],[0,0],[180,180]]) {
    const a=record('挥动线索'),b=record('挥动线索')
    for(const [r,value] of [[a,i],[b,j]]) {
      const s=r.samples[0]
      s.pose[16].x=value===0?505/960:595/960
      s.pose[16].y=s.pose[14].y
      s.metrics[0].value=value+'°'
    }
    const {difference}=compare(a,b)
    assert(difference.includes(i+'°') && difference.includes(j+'°'))
    if(i!==j) assert(difference.includes('B 比 A '+(j>i?'大':'小')+' 180°'))
    else assert(difference.includes('都显示为'))
  }
})

test('wrist height refers to the same shoulder, across both hands and image reflection',()=>{
  for(const left of [false,true]) for(const title of ['举拍线索','挥动线索']) {
    const a=record(title,left),b=record(title,left,true)
    const name=left?'左':'右'
    const levels=title==='举拍线索'?['下方','下方','上方']:['上方','上方','附近']
    for(const [i,one] of levels.entries()) for(const [j,two] of levels.entries()) {
      const {guide}=compare(a,b,i,j)
      assert(guide.includes(name+'腕') && guide.includes(name+'肩'))
      if(one===two) assert(guide.includes('都在'+name+'肩'+one))
      else assert(guide.includes('A 的'+name+'腕在'+name+'肩'+one+'，B 在'+name+'肩'+two))
      assert(guide.includes(title.slice(0,2)))
    }
  }
})

test('near shoulder band includes the boundary and respects the two pixel floor',()=>{
  for(const scale of [30,100,130]) for(const sign of [-1,1]) for(const edge of [-.01,0,.01]) {
    const a=record('举拍线索'),b=record('举拍线索'),s=a.samples[0]
    const joint=(i,x,y)=>Object.assign(s.pose[i],{x:x/960,y:y/540})
    joint(12,500,180)
    joint(24,500,180+scale)
    joint(14,500+scale*.4,180)
    joint(16,500+scale*.8,180-sign*(Math.max(2,.05*scale)+edge))
    const degrees=Math.round(180-Math.atan2(Math.max(2,.05*scale)+edge,scale*.4)*180/Math.PI)
    s.metrics[0].value=degrees+'°'
    const {difference,guide}=compare(a,b)
    assert(difference.includes(degrees+'°'))
    assert(guide.includes('右肩'+(edge<=0?'附近':sign===1?'上方':'下方')),guide)
  }
})

test('step guide needs both ankles on both sides, independent of the knee comparison',()=>{
  for(const left of [false,true]) {
    const a=record('跨步线索',left),b=record('跨步线索',left,true)
    const both=compare(a,b,0,2)
    assert.match(both.guide,/双踝.*膝角/)
    assert.doesNotMatch(both.guide,/像素|步幅|加大|更宽/)
    for(const damage of [r=>{r.pose[left?28:27]=null},
      r=>{r.metrics.pop()},r=>{r.metrics[2].value='999 像素'}]) {
      const copy=structuredClone(b)
      damage(copy.samples[2])
      for(const check of [compare(a,copy,0,2),compare(copy,a,2,0)]) {
        assert(check.difference.includes('43°'))
        assert.match(check.guide,/双踝.*不足/)
        assert.doesNotMatch(check.guide,/增大|变小|像素/)
      }
    }
  }
})

// BUG-506, BUG-507. Encode a real record through the measurement pipeline.
// Keep time and pose evidence independent of the expected rounded outputs.
function mirrorCue(step,mirror,offset) {
  const width=step?960:640,height=360
  const form=RallyForm.create(),rad=(25.5+offset)*Math.PI/180
  let result
  for(let i=0;i<=2;i++) {
    const joints=Array(33).fill(null)
    function at(n,x,y) {
      joints[n]={x:(mirror?width-x:x)/width,y:y/height,visibility:1}
    }
    if(step) {
      at(12,160,80)
      at(24,160,180)
      at(26,160,255)
      at(27,100,330)
      at(28,[160,195,252.5+offset][i],330)
    } else {
      at(12,160,170)
      at(24,160,270)
      at(14,210,170)
      if(i<2) at(16,210,230-40*i)
      else at(16,210-50*Math.cos(rad),170-50*Math.sin(rad))
    }
    result=form.push(joints,i*120,width,height,'right',i*120000)
  }
  assert.equal(result.event?.title,step?'跨步线索':'举拍线索')
  return result.event
}
for(const step of [false,true])test('mirror symmetry at '+(step?'half a pixel':'half a degree'),()=>{
  for(const offset of [0,-1e-6,1e-6,-2e-9,2e-9]) {
    const a=mirrorCue(step,false,offset),b=mirrorCue(step,true,offset)
    const {difference,guide}=compare(a,b,2,2)
    const value=(step?152:25)+(offset>=0?1:0)
    for(const event of [a,b]) {
      assert.equal(event.samples.at(-1).metrics.at(-1).value,value+(step?' 像素':'°'))
      if(step) assert(event.note.includes('增至 '+value+' 像素'))
      else assert(event.summary.endsWith(value+'°'))
    }
    assert(difference.includes('都显示为'))
    assert.equal(a.note,b.note)
    if(step) assert(!guide.includes('不足'))
  }
})

// BUG-508. The visibility score is exact. Lengths are measured after
// remapping normalised points to source pixels; equality is inclusive.
test('projection limits are inclusive for either hand, both orientations and aspect ratios',()=>{
  for(const [width,height] of [[520,1280],[960,540]])
    for(const left of [true,false]) for(const mirror of [true,false]) {
      const h=left?0:1
      function read(scale,length) {
        const pose=Array(33).fill(null)
        const at=(id,x,y)=>{pose[id]={x:(mirror?width-x:x)/width,y:y/height,visibility:.65}}
        at(11+h,260,150)
        at(23+h,260,150+scale)
        at(25+h,260,150+1.7*scale)
        at(27+h,260-length,150+1.7*scale)
        at(13+h,260,150+.55*scale)
        at(15+h,260-length,150+.55*scale)
        at(28-h,260,150+4*scale)
        return RallyForm.create().push(pose,0,width,height,left?'left':'right',0)
      }
      for(const scale of [24,100]) for(const length of [Math.max(6,.14*scale),1.6*scale]) {
        for(const d of [-1e-6,0,1e-6]) {
          const within=d===0 || (length<scale?d>0:d<0)
          const result=read(scale,length+d)
          const angles=result.metrics.filter(m=>m.label.endsWith('角'))
          assert.equal(angles.length,within?2:0,[width,height,left,mirror,scale,length,d].join('/'))
          if(within) assert.deepEqual(angles.map(m=>m.value),['90°','90°'])
          if(scale===24 || height===1280) assert(result.metrics.some(m=>m.label==='双踝横距'))
        }
      }
      assert.equal(read(24-1e-6,15).metrics.length,0)
      assert.equal(read(24+1e-6,15).metrics.length,3)
    }
})
