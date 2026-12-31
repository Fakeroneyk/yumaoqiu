'use strict'
const test=require('node:test')
const assert=require('node:assert/strict')
require('../../components/rl_lite/digits.js')
const {sequence}=RallyDigits
function samples(scores,n=4) {
  return scores.flatMap((score,j)=>Array.from({length:n},(_,k)=>({ms:200+500*(j*n+k),score,motion:20})))
}
test('stable consecutive increments on either side, ties and game limits',()=>{
  for (const scores of [
    [[0,0],[1,0],[1,1]],[[0,0],[0,1],[0,2]],[[9,8],[10,8],[11,8]],
    [[20,20],[21,20],[21,21],[22,21],[23,21]],[[28,29],[29,29],[29,30]]
  ]) {
    const data=samples(scores,3)
    assert.deepEqual(sequence(data,scores[0]),{runs:scores.map((s,i)=>i*3),index:3})
    assert.equal(sequence(data,[1,9]),null)
  }
  for (const scores of [
    [[0,0],[2,0],[2,1]],[[0,0],[1,1],[2,1]],[[0,0],[1,0],[0,0],[0,1]],
    [[20,19],[21,19],[21,20]],[[29,29],[30,29],[30,30]],[[29,29],[30,29],[31,29]],
    [[0,0],[1,0],null],[[0,0],[1,.5],[1,1]]
  ]) assert.equal(sequence(samples(scores),scores[0]),null)
})
test('dropouts, flashes and intervals outside the sampling grid are rejected',()=>{
  const scores=[[0,0],[1,0],[1,1]]
  for (let j=0;j<3;j++) {
    const frames=samples(scores)
    frames.splice(j*4,2)
    frames.forEach((f,i)=>{f.ms=500*i})
    assert.equal(sequence(frames,[0,0]),null)
  }
  for (const shift of [-500,-76,1,500]) {
    const frames=samples(scores)
    for (const f of frames.slice(4)) f.ms+=shift
    assert.equal(sequence(frames,[0,0]),null)
  }
  assert.equal(sequence(samples(scores,81),[0,0]),null)
  assert.deepEqual(sequence(samples([[0,0]]),[0,0]),{runs:[0]})
  assert.deepEqual(sequence(samples([[0,0],[0,1]]),[0,0]),{runs:[0,4]})
})
test('prefer a nearby lull, ignore single dips and activity beyond the next update',()=>{
  const frames=samples([[0,0],[0,1],[1,1]],12)
  for(const i of [3,13,21,22,23,24,25]) frames[i].motion=0
  assert.equal(sequence(frames,[0,0]).index,12)
  frames[15].motion=frames[16].motion=5
  assert.equal(sequence(frames,[0,0]).index,15)
  frames[15].motion=11
  assert.equal(sequence(frames,[0,0]).index,12)
})
