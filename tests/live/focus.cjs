// TEST-313. Synthetic shoulders and hips in source pixels, no image or model.
'use strict'
const assert = require('node:assert/strict')
const {test} = require('node:test')
require('../../components/rl_live/focus.js')
const {visible, describe, match} = RallyFocus

test('a local click probe expires before a later occupant can be selected',()=>{
  const probe={x:.5,y:.5,ms:500}
  assert.equal(RallyFocus.expired(probe,499),true)
  assert.equal(RallyFocus.expired(probe,720),false)
  assert.equal(RallyFocus.expired(probe,721),true)
  assert.equal(RallyFocus.expired(null,800),false)
})

test('brief recovery needs a single consistent target and never crosses a long gap',()=>{
  const {pose,people}=frame()
  const [anchor]=people(pose())
  const recover=(t,...poses)=>RallyFocus.recover(people(...poses),anchor,1920/1080,t)
  const near=pose(18)
  assert.equal(recover(120,near).pose,near)
  assert.equal(recover(221,near),null)
  assert.equal(recover(100,near,pose(-20)),null)
  assert.equal(recover(120,pose(70)),null)
  assert.equal(recover(100,pose(0,0,130)),null)
  assert.equal(recover(90),null)
})

function frame(width=1920, height=1080) {
  const aspect = width/height
  const point = (x=0,y=0) => ({x:.5+x/width, y:.5+y/height})
  function pose(x=0,y=0,length=100,lean=0) {
    const p = Array(33).fill(null)
    for(const [i,side,row] of [[11,-1,-1],[12,1,-1],[23,-1,1],[24,1,1]]) {
      p[i] = {...point(x+side*length*.25+row*lean/2,y+row*length/2),
        visibility:.95,presence:.95}
    }
    return p
  }
  const people = (...poses) => describe(poses,aspect)
  const pick = (poses, target=point()) => match(people(...poses),target,aspect)
  return {point, pose, people, pick}
}

test('the paused tap must land on the torso, not merely be near a tiny person',()=>{
  const {point,people,pose}=frame()
  const p=pose(27,0,28)
  assert.equal(RallyFocus.match(people(p),point(),1920/1080).pose,p)
  assert(!RallyFocus.pick(people(p),point(),1920/1080).player)
  assert.equal(RallyFocus.pick(people(p),point(25),1920/1080).player.pose,p)
})

test('a manual box constrains the body itself, including scale, conflicts and both shoulders',()=>{
  const {point,people,pose}=frame()
  const region={...point(),box:{...point(-75,-150),w:150/1920,h:400/1080}}
  const pick=(...poses)=>RallyFocus.pick(people(...poses),region,1920/1080)
  const p=pose()
  assert.equal(pick(p,pose(120)).player.pose,p)
  assert.equal(pick(p,pose(50)).ambiguous,true)
  for(const candidate of [pose(90),pose(65),pose(0,0,54),pose(0,0,210)]) {
    assert(!pick(candidate).player)
  }
  const conflict=people(p)[0]
  conflict.conflict=true
  assert(!RallyFocus.pick([conflict],region,1920/1080).player)
})

test('point and box crops stay inside horizontal and vertical video boundaries',()=>{
  for(const aspect of [16/9,9/16]) {
    for(const point of [{x:.02,y:.98},{x:.99,y:.01},{x:.5,y:.5,box:{x:.45,y:.4,w:.1,h:.2}}]) {
      const regions=RallyFocus.regions(point,aspect)
      assert(regions.length>=2 && regions.length<=3)
      for(const b of regions) {
        assert(b.x>=0 && b.y>=0 && b.x+b.w<=1.000001 && b.y+b.h<=1.000001)
        assert(b.x<=point.x && b.x+b.w>=point.x)
        assert(b.y<=point.y && b.y+b.h>=point.y)
      }
    }
  }
})

for(const [w,h] of [[1920,1080],[540,960]]) {
  test(`horizontal and vertical offsets use source pixels, ${w}x${h}`, () => {
    const {point,pose,people,pick} = frame(w,h)
    const [tilted] = people(pose(14,-24,80,60))
    assert.ok(Math.abs(tilted.size*h-100)<1e-6)
    assert.ok(Math.abs(tilted.x-point(14,-24).x)<1e-6)
    assert.ok(Math.abs(tilted.y-point(14,-24).y)<1e-6)
    const p = pose()
    assert.equal(pick([p],point(80,0)).pose,p)
    assert.equal(pick([p],point(90,0)),null)
    assert.equal(pick([p],point(0,120)).pose,p)
    assert.equal(pick([p],point(0,150)),null)
    const lock = pick([p])
    for(const [dx,dy] of [[80,0],[0,80],[48,64]]) {
      const nearby = pose(dx,dy)
      assert.equal(pick([nearby],lock).pose,nearby)
      assert.equal(pick([pose(dx*1.1,dy*1.1)],lock),null)
    }
  })
}

test('a clear tap and later lock select the nearest person regardless of list order', () => {
  const {point,pose,pick} = frame()
  const a = pose(-190), b = pose(35), c = pose(100)
  for(const list of [[a,b,c],[c,b,a]]) {
    const lock = pick(list,point(43,0))
    assert.equal(lock.pose,b)
    assert.equal(pick(list,point(-180,0)).pose,a)
    const moved = pose(48)
    assert.equal(pick([c,a,moved],lock).pose,moved)
    assert.equal(pick(list,point(-400,0)),null)
  }
})

test('equidistant or nearly tied players give neither a fresh selection nor a continued lock', () => {
  const {pose,pick} = frame()
  const lock = pick([pose()])
  for(const dx of [40,56]) {
    const a = pose(-40), b = pose(dx)
    for(const list of [[a,b],[b,a]]) {
      assert.equal(pick(list),null)
      assert.equal(pick(list,lock),null)
    }
  }
})

test('both shoulders and both hips must be visible, present and on screen', () => {
  const {pose,people,pick} = frame()
  const lock = pick([pose()])
  assert.equal(visible({x:1,y:0,visibility:.5}),true)
  assert.equal(visible({x:0,y:1,visibility:.5,presence:.5}),true)
  for(const id of [11,12,23,24]) {
    for(const change of [null,{visibility:.49},{presence:.49},{x:-.01},{y:1.01},{x:NaN}]) {
      const p = pose()
      p[id] = change && {...p[id],...change}
      assert.equal(people(p).length,0)
      assert.equal(pick([p],lock),null)
    }
  }
  const withoutPresence = pose()
  for(const p of withoutPresence.filter(Boolean)) delete p.presence
  assert.equal(pick([withoutPresence]).pose,withoutPresence)
})

test('drop a missing or occluded target even if another person remains on screen', () => {
  const {pose,pick} = frame()
  const lock = pick([pose()])
  const hidden = pose(4)
  hidden[23].visibility = .1
  assert.equal(pick([],lock),null)
  assert.equal(pick([hidden,pose(160)],lock),null)
  assert.equal(pick([pose(0,0,15)]),null)
  assert.equal(pick([pose(0,0,750)]),null)
})

test('near-identical duplicate detections do not make one player ambiguous', () => {
  const {pose,people,pick} = frame()
  const a = pose(), b = pose(8,1,103)
  for(const list of [[a,b],[b,a],[a,a]]) {
    assert.equal(people(...list).length,1)
    assert.ok(pick(list))
    assert.ok(pick(list,pick([a])))
  }
})

test('overlapping but oppositely leaning players are distinct for a click, lock and recovery',()=>{
  const {people,pose,point,pick}=frame()
  const a=pose(0,0,80,60), b=pose(0,0,80,-60)
  for(const list of [[a,b],[b,a]]) {
    const choices=people(...list),lock=pick([a])
    assert.equal(choices.length,2)
    assert.equal(match(choices,point(),1920/1080),null)
    assert.equal(match(choices,lock,1920/1080),null)
    assert.equal(RallyFocus.recover(choices,lock,1920/1080,120),null)
  }
})

test('overlapping players of clearly different scale must not be collapsed into the first detection', () => {
  const {pose,pick} = frame()
  const far = pose(-5,0,100), near = pose(5,0,180)
  for(const list of [[far,near],[near,far]]) {
    assert.ok(pick(list)===null,'a tap between overlapping players must remain ambiguous')
  }
})

test('reject sudden scale changes and cap displacement even for a large close-up', () => {
  const {pose,pick} = frame()
  const lock = pick([pose()])
  for(const size of [60,140]) assert.equal(pick([pose(2,0,size)],lock),null)
  for(const size of [70,130]) assert.ok(pick([pose(2,0,size)],lock))
  const close = pick([pose(0,0,300)])
  assert.ok(pick([pose(130,0,300)],close))
  assert.equal(pick([pose(150,0,300)],close),null)
})

test('M3.17 a sole target may still be reachable from a different previous player',()=>{
  for(const [w,h] of [[1920,1080],[540,960]]) {
    const {people,pose}=frame(w,h)
    for(const side of [-1,1]) {
      const [candidate]=people(pose(side*57))
      const others=people(pose(side*90),pose(side*190))
      for(const order of [others,[...others].reverse()]) {
        assert.equal(RallyFocus.contested(candidate,order,w/h),true)
      }
      assert.equal(RallyFocus.contested(candidate,[],w/h),false)
      assert.equal(RallyFocus.contested(candidate,people(pose(side*160)),w/h),false)
      assert.equal(RallyFocus.contested(candidate,people(pose(side*80,0,60)),w/h),false)
    }
  }
})

test('M3.17 conflicting wrist positions on overlapping torsos invalidate either order',()=>{
  const {people,pose,point}=frame()
  const a=pose(),b=pose(16)
  a[16]={...point(85,-30),visibility:.99}
  b[16]={...point(71,-100),visibility:.99}
  for(const pair of [[a,b],[b,a]]) {
    for(const group of [people(...pair),
        RallyFocus.merge(people(pair[0]),people(pair[1]),1920/1080),
        RallyFocus.merge(people(...pair),people(pose()),1920/1080)]) {
      assert.equal(group.length,1)
      assert.equal(RallyFocus.pick(group,point(),1920/1080).ambiguous,true)
      assert.equal(RallyFocus.match(group,people(a)[0],1920/1080),null)
      assert.equal(RallyFocus.recover(group,people(a)[0],1920/1080,90),null)
    }
  }
  b[16].visibility=.2
  assert.ok(RallyFocus.pick(people(a,b),point(),1920/1080).player)
  b[16]={...point(89,-32),visibility:.99}
  assert.ok(RallyFocus.pick(people(a,b),point(),1920/1080).player)
})

test('M3.18 the 32% separation boundary is inclusive in both directions',()=>{
  const {pose,people}=frame()
  for(const sign of [-1,1]) {
    const [anchor,other]=people(pose(),pose(90*sign))
    for(const [a,b,stop] of [[32,96,false],[12,122,false],[31,117,false],
        [32.01,96,true],[12,122.01,true],[31,117.01,true]]) {
      const pair=people(pose(a*sign),pose(b*sign))
      for(const order of [pair,[...pair].reverse()]) {
        assert.equal(RallyFocus.contested(pair[0],[other],1920/1080,anchor,order),stop)
      }
    }
  }
})

test('M3.24 localized results must describe one consistent complete body',()=>{
  const {point,people,pose}=frame(),aspect=1920/1080
  const source=pose()
  source[16]={...point(55,10),visibility:.7}
  const [a]=people(source), [b]=people(pose(6)),[other]=people(pose(55))
  const check=(list,targets,request)=>RallyFocus.refinement(list,a,targets,aspect,request)
  assert.equal(check([a],[b]),b)
  assert.equal(check([a,other],[b]),null)
  assert.equal(check([a],[b,other]),null)
  assert.equal(check([a],[{...b,conflict:true}]),null)
  assert.equal(check([a],[]),null)
  assert.equal(check([a],people(pose(45))),null)
  assert.equal(check([a],people(pose(0,0,138))),null)
  const lean=pose(0,0,80,96)
  assert.equal(check([a],people(lean)),null)
  const wrong=pose(3)
  wrong[16]={...point(-80,20),visibility:.9}
  assert.equal(check([a],people(wrong)),null)
  const box={...point(-30,-140),w:59/1920,h:360/1080}
  assert.equal(check([a],[b],{box}),null,'a new shoulder falls outside the manual box')
  assert.equal(check([a],people(pose(1)),{box}).pose[16],null,'no limb splicing')
  for(const aspect of [.55,1.78]) {
    const r=RallyFocus.detailRegion({...a,x:.98,y:.08},aspect)
    assert(r.x>=0 && r.y>=0 && r.x+r.w<=1.00001 && r.y+r.h<=1.00001)
  }
})
