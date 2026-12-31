'use strict'
const assert=require('node:assert/strict')
const test=require('node:test')
const path=require('node:path')
const fs=require('node:fs')
const {inputs,check}=require('./profile.cjs')

test('check cadence, absent grid, range and activity',()=>{
  const make=()=>({endMs:14000,limit:14000,steps:Array.from({length:27},(_,i)=>
    [(i+1)*500,i===6?40:0,i===6?25:null,true,false])})
  check(make(),'joined')
  for (const corrupt of [
    r=>r.steps.pop(),r=>r.steps[2][0]++,r=>r.steps[6][2]=41,r=>r.steps[0][2]=0,
    r=>r.limit--,r=>r.steps[0][1]=-1,r=>r.steps[0][3]=0,r=>r.steps[6][2]=0
  ]) {
    const r=make()
    corrupt(r)
    assert.throws(()=>check(r,'joined'))
  }
})
test('reject paths, other batches and unverified manifests before reading movies',()=>{
  const dir=fs.mkdtempSync(path.resolve(__dirname,'../../.local/293-input-'))
  const batch='run-00000000'
  const base=path.join(dir,'289-clips',batch)
  fs.mkdirSync(base,{recursive:true})
  fs.writeFileSync(path.join(base,'samples.json'),'{}',{flag:'wx'})
  for (const id of ['','..','../'+batch,'run-00000001',batch]) assert.throws(()=>inputs(dir,id))
})
