// TEST-307. Only the live scanner can supply walk, replay and join evidence.
'use strict'
const {test}=require('node:test')
const assert=require('node:assert/strict')
require('../../components/rl_lite/motion.js')
const {openingAfter}=RallyMotion
const part=(start,length=3500)=>({start,end:start+length})
const group=(start=73100)=>[part(start),part(start+6000),part(start+12000)]

test('opening follows the selected end, ignores prior rows and never changes input',()=>{
  const source=Object.freeze([part(1100),...group()].map(Object.freeze))
  assert.deepEqual(openingAfter(source,4600),part(73100))
  assert.equal(openingAfter(source,4599),null)
  for(const end of [null,undefined,0,1.1,73100,88500,90000]) assert.equal(openingAfter(source,end),null)
  for(const distance of [59999,60000,60001]){
    const start=124600+distance
    assert.deepEqual(openingAfter(group(start),124600),distance<60000?null:part(start))
  }
})

test('short breaks, an isolated activity and a later group never justify skipping earlier activity',()=>{
  for(const n of [0,1,2]) assert.equal(openingAfter(group().slice(0,n),4600),null)
  for(const earlier of [part(4500),part(5000),part(11200),part(7000,63000)]) {
    assert.equal(openingAfter([earlier,...group()],4600),null)
  }
  for(const distance of [0,1,59999,60000,60001]){
    const found=[part(73100),...group(76600+distance)]
    assert.deepEqual(openingAfter(found,4600),distance>=1000 && distance<60000?part(73100):null)
  }
})

test('uncertain activity at any of the first three positions suppresses the hint',()=>{
  for(const i of [0,1,2]){
    for(const flags of [{walk:true},{repeatOf:part(1100)},{splitAt:74500},{joinEnd:87000},{id:1}]) {
      const rows=group()
      Object.assign(rows[i],flags)
      assert.equal(openingAfter([...rows,...group(110000)],4600),null)
    }
    for(const duration of [0,999,30001]){
      const rows=group()
      rows[i]=part(rows[i].start,duration)
      assert.equal(openingAfter(rows,4600),null)
    }
  }
  assert.deepEqual(openingAfter([part(73100,30000),part(110000),part(116000)],4600),part(73100,30000))
})
