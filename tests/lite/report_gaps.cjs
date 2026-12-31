// TEST-295. Report-only uncovered times, distinct from the scoring queue.
'use strict'
const test=require('node:test')
const assert=require('node:assert/strict')
require('../../components/rl_lite/motion.js')
const {reportGaps,reviewQueue}=RallyMotion
const span=(start,end)=>({start,end})
const rest=(start,end)=>({start,end,rest:true})
const entry=(start,end,choice='A')=>({...span(start,end),id:start+1,choice})

test('a manual decision protects a whole suggestion, but not the rest of the report',()=>{
  const found=[span(0,40000)]
  const rows=[entry(12000,18000)]
  assert.deepEqual(reviewQueue(found,rows),[])
  assert.deepEqual(reportGaps(found,rows,0,null),[rest(0,12000),rest(18000,40000)])
  for(const choice of ['A','B','pending','replay','let']) {
    assert.deepEqual(reportGaps(found,[entry(8000,32000,choice)],0,null),[rest(0,8000),rest(32000,40000)])
    assert.deepEqual(reportGaps(found,[entry(7999,32001,choice)],0,null),[])
  }
  assert.deepEqual(reportGaps([span(0,30000)],rows,0,null),[])
  assert.deepEqual(reportGaps([span(0,30001)],rows,0,null),[rest(0,12000),rest(18000,30001)])
  assert.deepEqual(reportGaps(found,[],250,null),[span(250,40000)])
  assert.deepEqual(reportGaps(found,rows,250,26000),[rest(250,12000),rest(18000,26000)])
  assert.deepEqual(reportGaps(found,rows,250,18000),[rest(250,12000)])
  assert.deepEqual(reportGaps(found,[],0,10000),[])
  assert.deepEqual(reportGaps(found,[entry(0,40000)],0,null),[])
  assert.deepEqual(reportGaps(found,[entry(40000,41000)],0,null),found)
})

test('one decision across candidates, adjacent and pending rows, left and right edges',()=>{
  const found=[span(1000,41000),span(45000,90000),span(92000,96000),span(100000,130001)]
  const rows=[entry(25000,50000),entry(59500,60000,'let'),entry(60000,65000,'pending'),
    entry(85000,92000,'replay'),entry(96000,100001)]
  for(const a of [found,rows]) {a.forEach(Object.freeze);Object.freeze(a)}
  assert.deepEqual(reportGaps(found,rows,0,null),[rest(1000,25000),rest(50000,59500),
    rest(65000,85000),found[2],rest(100001,130001)])
  assert.deepEqual(reportGaps(found,rows,0,61000),[rest(1000,25000),rest(50000,59500)])
  assert.deepEqual(reportGaps([],rows,0,null),[])
})

test('touching parts keep long unrecorded times even across a manual mark',()=>{
  const parts=[span(0,19500),span(19500,40000)]
  const rows=[entry(17500,21500)]
  assert.deepEqual(reportGaps(parts,rows,0,null),[rest(0,17500),rest(21500,40000)])
  assert.deepEqual(reportGaps(parts,[],0,null),parts)
  assert.deepEqual(reportGaps(parts,[entry(0,19500)],0,null),[parts[1]])
  assert.deepEqual(reportGaps(parts,rows,9000,30000),[rest(9000,17500),rest(21500,30000)])
  assert.deepEqual(reportGaps([parts[0],span(19501,40000)],rows,0,null),[])
  assert.deepEqual(reportGaps([parts[0],span(19500,30000)],rows,0,null),[])
  assert.deepEqual(reportGaps([span(0,10000),span(10000,20000),span(20000,30001)],
    [entry(0,22000)],0,null),[rest(22000,30001)])
})

test('use continuous uncovered time across a split before applying eight seconds',()=>{
  const parts=[span(0,19500),span(19500,40000)]
  for (const [a,b] of [[13000,26000],[15500,23500],[8000,20000],[15500,23499]]) {
    const rows=[entry(0,a),entry(b,40000)]
    assert.deepEqual(reportGaps(parts,rows,0,null),b-a>=8000?[rest(a,b)]:[])
  }
  assert.deepEqual(reportGaps(parts,[entry(0,15000)],0,null),[rest(15000,19500),parts[1]])
  assert.deepEqual(reportGaps(parts,[entry(0,15000),entry(23000,38000)],10000,31000),[rest(15000,23000)])
  assert.deepEqual(reportGaps([span(0,19500),span(19501,40000)],
    [entry(0,13000),entry(26000,40000)],0,null),[])
  const many=[span(0,15000),span(15000,22998),span(22998,39000)]
  assert.deepEqual(reportGaps(many,[entry(0,14999),entry(22999,39000)],0,null),
    [rest(14999,15000),many[1],rest(22998,22999)])
  assert.deepEqual(reportGaps(many,[entry(0,14999),entry(22998,39000)],0,null),[many[1]])
})

test('compare to a cell mask using 1 second cells on 500 generated timelines',()=>{
  let seed=295
  const pick=max=>((seed=Math.imul(1664525,seed)+1013904223>>>0)%max)
  for (let trial=0;trial<500;trial++) {
    const found=[],rows=[]
    for (let i=0;i<240;) {
      const stop=i+1+pick(65)
      found.push(span(i*1000,stop*1000))
      i=stop+pick(6)
    }
    const mask=Array(320).fill(false)
    for (let i=pick(30);i<265;) {
      const stop=i+1+pick(15)
      rows.push(entry(i*1000,stop*1000))
      mask.fill(true,i,stop)
      i=stop+pick(45)
    }
    const begin=pick(31),end=150+pick(150),expected=[]
    // In the independent mask, touching ranges form one active run.
    const active=Array(320).fill(false)
    const partial=Array(320).fill(false),whole=Array(320).fill(false)
    for(const r of found) active.fill(true,r.start/1000,r.end/1000)
    for(const r of found) {
      let a=r.start/1000,b=r.end/1000
      while (active[a-1]) a--
      while (active[b]) b++
      const lo=Math.max(begin,r.start/1000),hi=Math.min(end,r.end/1000)
      if (hi<=lo) continue
      if (!mask.slice(lo,hi).some(Boolean)) {
        if (r.end<=end*1000) {
          expected.push(span(lo*1000,hi*1000))
          whole.fill(true,lo,hi)
        }
      } else if (b-a>30) {
        for (let i=lo;i<hi;i++) if (!mask[i]) partial[i]=true
      }
    }
    for (let i=begin;i<end;) {
      if (!partial[i]) {i++;continue}
      const start=i
      while (partial[i]) i++
      let a=start,b=i
      while (partial[a-1] || whole[a-1]) a--
      while (partial[b] || whole[b]) b++
      if (b-a>=8) expected.push(rest(start*1000,i*1000))
    }
    expected.sort((a,b)=>a.start-b.start)
    assert.deepEqual(reportGaps(found,rows,begin*1000,end*1000),expected)
  }
})

test('no per-frame allocation and no truncation at the saved interval limit',()=>{
  const found=Array.from({length:180000},(_,i)=>span(i*1000,i*1000+1))
  const rows=[entry(500,179998001)]
  assert.deepEqual(reportGaps(found,rows,0,null),[found[0],found.at(-1)])
})

test('TEST-301 clip only the report view at a selected end, preserve the long source',()=>{
  for (const parts of [[span(0,40000)],[span(0,19500),span(19500,40000)]]) {
    const rows=[entry(0,13000),entry(26000,28000)]
    for (const end of [30001,30000,28000]) {
      assert.deepEqual(reportGaps(parts,rows,0,end,true),[rest(13000,26000)])
    }
    assert.deepEqual(reportGaps(parts,[],5000,12000,true),[span(5000,12000)])
    assert.deepEqual(reportGaps(parts,[],5000,12000),[])
  }
  assert.deepEqual(reportGaps([span(0,30000)],[entry(10000,20000)],0,25000,true),[])
})
