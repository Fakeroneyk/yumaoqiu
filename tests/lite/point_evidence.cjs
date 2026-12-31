// TEST-309. Actual frame timestamps are microseconds, requested times milliseconds.
'use strict'
const test=require('node:test')
const assert=require('node:assert/strict')
require('../../components/rl_lite/digits.js')
const {pointTimes,pointSide}=RallyDigits
const before=[0,0], left=[1,0], right=[0,1]
const frames=(ms,score)=>ms.map(t=>({ms:t,stamp:t*1000,score:score(t)}))

test('keep the original seven instants, bound the tail and include the interval between groups',()=>{
  for (const span of [1200,1201,2999,5999,6000,6001,120000]) {
    const end=500+span
    for(const gap of [1079,1080,1081,1829,1830,1831,2879,2880,2881,60000]){
      const times=pointTimes(500,end,end+gap)
      if(gap<1080){assert.deepEqual(times,[]);continue}
      const tail=end+Math.min(1750,gap-80)
      for (const ms of [580,830,1080,Math.floor((500+end)/2),tail-700,tail-350,tail])
        assert(times.includes(ms))
      assert.equal(times.at(-1),end+Math.min(2800,gap-80))
      assert.equal(times[0],580)
      assert(times.every((t,i)=>!i || t>times[i-1]))
      if (span<6000) assert(times.every((t,i)=>!i || t-times[i-1]<=500))
    }
  }
  for(const span of [-1,1199,120001]) assert.deepEqual(pointTimes(0,span,140000),[])
})

test('a single stable change, regardless of the old midpoint and delayed probes',()=>{
  for(const t of [1249,1250,1251,1999,2000,2001,3049,3050,3051,3499,3500,3501,3749,3750,3751]){
    for(const [side,after] of [left,right].entries()){
      const seq=frames(pointTimes(500,2000,5500),ms=>ms<t?before:after)
      assert.equal(pointSide(seq,before),side,'change at '+t)
      assert.equal(pointSide(seq,[1,1]),-1)
    }
  }
  const marks=Array.from({length:39},(_,i)=>80+i*475)
  assert.equal(pointSide(frames(marks,t=>t<7000?before:right),before),1)
})

test('a transient, conflicting, invalid or reversed reading cannot become a suggestion',()=>{
  const times=pointTimes(500,2470,12000)
  for(const bad of [right,[2,0],[1,1],null,[0.5,0],[31,0]]){
    assert.equal(pointSide(frames(times,t=>t<1400?before:t<2200?bad:left),before),-1)
  }
  assert.equal(pointSide(frames(times,t=>t>=3500 && t<4250?left:before),before),-1)
  assert.equal(pointSide(frames(times,()=>before),before),-1)
  assert.equal(pointSide(frames(times,t=>t<1080?before:left),before),-1)
  for(const [a,b] of [[[21,19],[22,19]],[[29,30],[30,30]],[[20,20],[21,20]],[[29,29],[29,30]]]){
    const expected=a[0]===21 || a[1]===30?-1:(b[0]===a[0]?1:0)
    assert.equal(pointSide(frames(times,t=>t<3000?a:b),a),expected)
  }
})

test('three distinct frames per score, new reading held for a full second',()=>{
  for(const offset of [-1,0,1]){
    const seq=frames([0,250,500,750,1000,1350,1700,2000+offset],t=>t<1000?before:left)
    assert.equal(pointSide(seq,before),offset<0?-1:0)
  }
  const data=()=>frames([0,250,500,750,1000,1350,1700,2050],t=>t<1000?before:left)
  for(const stamps of [[0,0,0,750],[1000,1000,1000,2050],[1000,1350,1300,2050]]){
    const seq=data()
    stamps.forEach((stamp,i)=>seq[(stamps[0]===0?0:4)+i].stamp=stamp*1000)
    assert.equal(pointSide(seq,before),-1)
  }
  const seq=data()
  seq[4].stamp=seq[3].stamp
  assert.equal(pointSide(seq,before),-1)
  delete seq[4].stamp
  assert.equal(pointSide(seq,before),-1)
})
