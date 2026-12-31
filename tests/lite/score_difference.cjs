// TEST-311. Compare a stable opening with the score before this rally.
'use strict'
const test=require('node:test')
const assert=require('node:assert/strict')
require('../../components/rl_lite/digits.js')
const {scoreDifference:diff}=RallyDigits
const seq=(score,times=[80,330,580,830,1080])=>times.map(ms=>({score,ms,stamp:ms*1000}))

test('both sides are relative to the recorded team, never a number of missing rallies',()=>{
  for(const [seen,logged] of [
    [[21,18],[20,17]],[[6,4],[5,4]],[[4,5],[5,4]],[[3,7],[7,3]],
    [[0,0],[1,0]],[[1,1],[0,2]],[[0,1],[0,0]],[[30,29],[29,29]]
  ]){
    for (const left of [true,false]){
      const raw=left?seen:seen.slice().reverse()
      const input=seq(raw), before=JSON.stringify(input)
      assert.deepEqual(diff(input,logged,left,0,2000),{
        shown:seen,delta:seen.map((n,i)=>n-logged[i])})
      assert.equal(JSON.stringify(input),before)
      assert.equal(diff(input,seen,left,0,2000),null)
    }
  }
})

test('no evidence from a flash, another rally, too few frames or an already closed game',()=>{
  const score=[1,0]
  const check=(data,stop=2100)=>diff(data,[0,0],true,0,stop)
  for(const d of [-1,0,1]){
    const a=seq(score,[80,330,580,830,1080+d])
    assert.equal(!!check(a),d>=0)
    const b=seq(score)
    b[4].stamp+=d
    assert.equal(!!check(b),d>=0)
  }
  const dup=seq(score)
  for(const f of dup.slice(0,-1)) f.stamp=80000
  const conflict=seq(score)
  conflict[1].score=[0,0]
  const flash=seq(score)
  flash[3].score=flash[4].score=[0,0]
  for(const data of [dup,conflict,flash,[],seq(score,[80,580,1081]),seq(score,[80,580,1080,1330]).reverse()]){
    assert.equal(check(data),null)
  }
  assert(check(seq(score,[80,580,1080])))
  assert.equal(check(seq(score),1080),null)
  assert.equal(diff(seq(score),[21,19],true,0,2000),null)
  for(const v of [[31,2],[-1,2],[1.1,0],null,[1,0,0]]) assert.equal(check(seq(v)),null)
})

test('do not ignore conflicts between decoders or a later rollback',()=>{
  const a=seq([1,0])
  for(const bad of [{stamp:undefined},{stamp:80000},{ms:1080,stamp:1079999},{score:[0,1]},{score:[0,0]},{score:[3,0]}]){
    const b=a.concat({ms:1280,stamp:1280000,score:[1,0],...bad})
    assert.equal(diff(b,[0,0],true,0,2000),null)
  }
  const later=a.concat(seq([1,1],[1500,2000,2500]))
  assert.deepEqual(diff(later,[0,1],true,0,3000),{shown:[1,0],delta:[1,-1]})
})
