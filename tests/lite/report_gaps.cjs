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
    for(const r of found) {
      const lo=Math.max(begin,r.start/1000),hi=Math.min(end,r.end/1000)
      if (hi<=lo) continue
      if (!mask.slice(lo,hi).some(Boolean)) {
        if (r.end<=end*1000) expected.push(span(lo*1000,hi*1000))
      } else if (r.end-r.start>30000) {
        let start=lo
        for (let i=lo;i<=hi;i++) if (i===hi || mask[i]) {
          if (i-start>=8) expected.push(rest(start*1000,i*1000))
          start=i+1
        }
      }
    }
    assert.deepEqual(reportGaps(found,rows,begin*1000,end*1000),expected)
  }
})

test('no per-frame allocation and no truncation at the saved interval limit',()=>{
  const found=Array.from({length:180000},(_,i)=>span(i*1000,i*1000+1))
  const rows=[entry(500,179998001)]
  assert.deepEqual(reportGaps(found,rows,0,null),[found[0],found.at(-1)])
})
