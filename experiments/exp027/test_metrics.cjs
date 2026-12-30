'use strict'
const assert = require('node:assert/strict')
const {test} = require('node:test')
const {measure} = require('./metrics.cjs')

const clip = (start, end, flags = {}) => ({start, end, walk:false, repeat:false, ...flags})

test('TEST-289 走动单列，重复提示仍是候选，跨段相交按毫秒汇总', () => {
  const a = [clip(0,150), clip(150,400,{walk:true}), clip(400,850,{repeat:true}), clip(850,1200)]
  const b = [clip(250,400), clip(400,500,{walk:true}), clip(500,950), clip(1000,1300,{repeat:true})]
  assert.deepEqual(measure(a,b,1300), {
    a:{count:3, walk:1, repeat:1, over30:0, longestMs:450, coveredMs:950},
    b:{count:3, walk:1, repeat:1, over30:0, longestMs:450, coveredMs:900},
    common:{startMs:250, endMs:1300, intersectionMs:650, unionMs:1050,
      aOnlyMs:150, bOnlyMs:250, symmetricDiffMs:400, iou:650/1050}
  })
})

test('只裁切公共窗口，超过 30 秒按完整时长严格判断', () => {
  const a = [clip(0,30001), clip(30001,60001), clip(60001,95000,{walk:true})]
  const b = [clip(250,60001)]
  const {a:stats, common} = measure(a,b,95000)
  assert.deepEqual(stats, {count:2, walk:1, repeat:0, over30:1, longestMs:30001, coveredMs:60001})
  assert.equal(common.intersectionMs, 59751)
  assert.equal(common.iou, 1)
})

test('空并集无重合度，单侧有覆盖为零重合度', () => {
  const empty = measure([],[],60000)
  assert.deepEqual(empty.a, {count:0, walk:0, repeat:0, over30:0, longestMs:0, coveredMs:0})
  assert.equal(empty.common.iou, null)
  const {common} = measure([clip(0,250)], [clip(250,60000,{walk:true})], 60000)
  assert.equal(common.unionMs, 0)
  assert.equal(common.iou, null)
  assert.equal(measure([], [clip(250,251)], 251).common.iou, 0)
})

test('以逐毫秒布尔值穷举短区间，核对拆分、相接和错位', () => {
  const rows = mask => [0,1,2,3].filter(t => mask & (1 << t)).map(t => clip(t,t+1))
  for (let a = 0; a < 16; a++) {
    for (let b = 0; b < 16; b++) {
      const {common} = measure(rows(a),rows(b),4,0)
      const size = mask => mask.toString(2).replaceAll('0','').length
      assert.equal(common.intersectionMs, size(a & b))
      assert.equal(common.unionMs, size(a | b))
      assert.equal(common.symmetricDiffMs, size(a ^ b))
      assert.equal(common.aOnlyMs, size(a & ~b))
      assert.equal(common.bOnlyMs, size(b & ~a))
    }
  }
})

test('不完整、越界、重叠或乱序结果一律拒绝，走动也须合法', () => {
  for (const bad of [null, {}, new Array(1), [null], [{start:300,end:400}],
    [clip(300,400,{walk:1})], [clip(300,400,{repeat:null})], [clip(300,400,{extra:true})],
    [clip(300,400,{walk:true,repeat:true})], [clip(300,300)], [clip(400,300)],
    [clip(300.5,400)], [clip(300,NaN)], [clip('300',400)], [clip(300,501)],
    [clip(350,400),clip(250,300)], [clip(250,350,{walk:true}),clip(349,400)]]) {
    assert.throws(() => measure(bad,[],500))
    assert.throws(() => measure([],bad,500))
  }
  assert.throws(() => measure([clip(-1,100)],[],500))
  assert.throws(() => measure([],[clip(249,400)],500))
  assert.throws(() => measure([],[clip(250,400)],500,251))
  for (const [end,start] of [[250,250],[100,250],[500,-1],[500,1.5],[NaN,0],[2**53,0]]) {
    assert.throws(() => measure([],[],end,start))
  }
})
