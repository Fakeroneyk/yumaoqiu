// TEST-335. Sparse pose observations, not the full source frame table.
'use strict'
const {test}=require('node:test')
const assert=require('node:assert/strict')
require('../../components/rl_live/compare.js')
require('../../components/rl_live/pair.js')
const {ordered,match}=RallyPair
const seq=(...times)=>times.map(pts=>({t:Math.round(pts/1000),pts}))

test('a missing, duplicate, reversed or rounded-away clock is not usable',()=>{
  for(const samples of [[],Array(2),[...seq(1000),,...seq(3000)],seq(1000,1000),seq(50000,49000),seq(-1,555),
    seq(1.2),seq(NaN),seq(Number.MAX_SAFE_INTEGER+1),[{pts:null,t:0}],
    [{pts:29500,t:29}],[...seq(1,1000),{t:2}]]){
    assert(!ordered(samples))
    assert.equal(match(samples,seq(0),0,0,0),null)
    assert.equal(match(seq(0),samples,0,0,0),null)
  }
  assert(ordered(seq(0,29500,49999)))
  for(const bad of [null,NaN,-1,4,.5,'0'])
    for(let slot=0;slot<3;slot++) {
      const args=[0,0,0]
      args[slot]=bad
      assert.equal(match(seq(0),seq(0),...args),null)
    }
})

test('signed offsets include exactly 20 ms, never admit one extra microsecond',()=>{
  for(const d of [-20001,-20000,-19999,0,19999,20000,20001]) {
    const a=seq(100,70100,180100),b=seq(1100000,1170000+d,1310000)
    const p=match(a,b,0,0,1)
    assert.equal(p.skew,d)
    if(Math.abs(d)>20000) {
      assert(p.error)
      assert(!p.samples)
    } else {
      assert.deepEqual(p.samples,[a[1],b[1]])
      assert.equal(p.relative,70000)
    }
  }
})

test('the closest outside sample is excluded, ties go to the earlier, repeats allowed',()=>{
  const a=seq(20000,30000,40000,50000,100000,120000)
  const b=seq(19000,40000,60000,100000,120001)
  for(const i of [0,1,2,3])assert.equal(match(a,b,4,3,i).samples[1],b[1])
  assert.equal(match(a,b,4,3,5).samples[1],b[3])
  assert.equal(match(a,b,0,4,0).first,0)
  assert.equal(match(a,b,0,4,0).last,0)
  assert.equal(match(a,b,0,4,1),null)
})

test('all irregular observation pairs agree with a direct relative-time search',()=>{
  const a=seq(0,33333,66667,90000,116000,155100,172222,212900,233000,287000)
  const b=seq(672000,700900,742900,770000,810001,888888,925000,956040)
  for(const [x,y] of [[a,b],[b,a],[a,a]]) for(const [i,l] of x.entries()) for(const [j,r] of y.entries()) {
    const X=x.map(p=>p.pts-l.pts),Y=y.map(p=>p.pts-r.pts)
    const inside=(t,other)=>t>=other[0] && t<=other.at(-1)
    const allowed=X.map((t,k)=>k).filter(k=>inside(X[k],Y))
    for(const [k,t] of X.entries()) {
      const p=match(x,y,i,j,k)
      if(!allowed.includes(k)){assert.equal(p,null);continue}
      const nearest=Y.filter(u=>inside(u,X)).sort((u,v)=>Math.abs(u-t)-Math.abs(v-t))[0]
      assert.equal(p.skew,nearest-t)
      if(Math.abs(nearest-t)>20000){assert(p.error && !p.samples);continue}
      assert.equal(p.samples[0],x[k])
      assert.equal(p.samples[1],y[Y.indexOf(nearest)])
      assert.equal(p.first,allowed[0])
      assert.equal(p.last,allowed.at(-1))
    }
  }
})
