// TEST-303. A boundary is a suggestion in original media time, never a score.
'use strict'
const test=require('node:test')
const assert=require('node:assert/strict')
require('../../components/rl_lite/motion.js')
const {breakBefore,reportGaps}=RallyMotion
const span=(start,end)=>({start,end})
const point=(start,end,choice='A')=>({...span(start,end),choice,id:1})
const ask=(start,lastSkip,rows=[],gaps=[],walks=[])=>breakBefore(span(start,start+2500),lastSkip,rows,gaps,walks)

test('TEST-303 last known activity determines both eligibility and the proposed end',()=>{
  const a=point(1100,4600), b=span(137100,140600)
  assert.equal(ask(241100,b,[a]),140600)
  assert.equal(ask(241100,b),140600)
  assert.equal(ask(241100,b,[point(150000,159000)]),159000)
  assert.equal(ask(241100,b,[point(150000,183000)]),null)
  assert.equal(ask(241100,b,[point(260000,263000)]),null)
  for(const end of [1,4600,118600,124600,140600,6567890]) {
    for(const c of ['A','B','let','pending']) {
      const rows=[point(0,end,c)]
      assert.equal(ask(end+59999,null,rows),null)
      assert.equal(ask(end+60000,null,rows),end)
      assert.equal(ask(end+60001,null,rows),end)
    }
    assert.equal(ask(end+59999,span(0,end)),null)
    assert.equal(ask(end+60000,span(0,end)),end)
  }
})

test('TEST-303 no earlier game inferred solely from a blank lead-in, replay or walk',()=>{
  const early=span(0,2500)
  assert.equal(ask(100000),null)
  assert.equal(ask(100000,null,[point(0,4000,'replay')]),null)
  assert.equal(ask(100000,{...early,repeatOf:span(0,500)}),null)
  assert.equal(ask(100000,null,[],[],[early]),null)
  assert.equal(ask(100000,null,[point(0,12000)],[span(50000,60000)]),null)
  assert.equal(ask(100000,early,[],[],[span(30000,40001)]),null)
  assert.equal(ask(100000,early,[],[],[span(30000,40000)]),40000)
  assert.equal(ask(100000,early,[],[span(100000,102000)],[span(106000,109000)]),2500)
  assert.equal(breakBefore(point(100000,103000,'pending'),early,[],[],[]),null)
})

test('TEST-303 a manual mark cannot hide a long unreviewed tail',()=>{
  for(const parts of [[span(0,40000)],[span(0,19500),span(19500,40000)]]) {
    const rows=[point(0,21000)]
    const gaps=reportGaps(parts,rows,0,null)
    assert.equal(ask(90000,null,rows,gaps),null)
    assert.equal(ask(100000,null,rows,gaps),40000)
    assert.deepEqual(reportGaps(parts,rows,0,40000,true),[{start:21000,end:40000,rest:true}])
  }
})

test('TEST-303 a skipped replay moves the break without erasing prior play',()=>{
  const original=span(1100,4600)
  const repeat={...span(9100,12600),repeatOf:original}
  for(const duration of [59999,60000,60001]) {
    const next=span(12600+duration,15600+duration)
    assert.equal(breakBefore(next,repeat,[],[repeat],[]),null)
    assert.equal(breakBefore(next,repeat,[],[original,repeat],[],true),duration>=60000?12600:null)
  }
})
