'use strict'
// REVIEW-013. Purely synthetic scenarios exercised against the generated Demo.
// No camera files, model inference, browser, network, or external dependencies.
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const assert = require('node:assert/strict')
const {createHash} = require('node:crypto')
const folder = path.resolve(__dirname, '../out/v1.1')
const html = fs.readFileSync(path.join(folder,'羽迹-v1.1-交互Demo.html'),'utf8')
console.log('Demo SHA-256',createHash('sha256').update(html).digest('hex'))
const start = html.indexOf("const $=s=>document.getElementById('ws'+s)")
const end = html.lastIndexOf('})()',html.indexOf('</script>',start))
assert.ok(start > 0 && end > start,'missing workspace script')
const workspace = new vm.Script(html.slice(start,end))
const tiers = JSON.parse(html.match(/^const evidence11=(\{.*\})$/m)[1])
const summary = {checks:0, failures:0}
function test(id,run){
  summary.checks++
  try {
    run()
    console.log('PASS',id)
  } catch(e) {
    summary.failures++
    console.error('FAIL',id,e.message)
  }
}
function windowAt(id,start,override,type=0,fine=false){
  return { id,start,end:start+8,primary:id,override,type,fine,reason:'synthetic',near:1,far:1,
    frames:Array.from({length:9},(_,j)=>({t:start+(j+.22)*8/9,people:[{feet:2}]})) }
}
// Only DOM plumbing is stubbed. Use the real renderer, priority, eligibility and queue logic.
function inspect(windows,at=8,chosenIndex=0){
  const ui = {}
  const get = key => ui[key] ??= {value:'',textContent:'',innerHTML:'',addEventListener(){},scrollIntoView(){}}
  get('wsNet').value = '50'
  const scope = vm.createContext({
    document:{getElementById:get,createElement:()=>({getContext:()=>({})}),addEventListener(){},querySelectorAll:()=>[]},
    window:{coachData:[],rallyTier:name=>tiers[name]?.[1]??'待核',addEventListener(){}},
    addEventListener(){}, structuredClone, windows, at, chosenIndex, visits:[]
  })
  workspace.runInContext(scope,{timeout:1000})
  const r=vm.runInContext([
    'segments=windows;chosen=chosenIndex;snap=segment()?.frames[0]',
    'loadSeg=i=>visits.push(segments[i].id);showFrame=()=>{}',
    'render()',
    'const score=eligible({t:at,outcome:"得分"}), train=eligible({t:at,outcome:"练习达标"})',
    'const queue=$("Health").innerHTML.includes("wsQueue")',
    'if (queue) $("Queue").onclick();',
    '({verdict:$("Verdict").textContent,counts:$("Counts").textContent,health:$("Health").innerHTML,',
    'queue,firstVisit:visits[0],owner:ownerAt(at)?.id,score,train})'
  ].join('\n'),scope,{timeout:1000})
  return r
}

test('CV01-1 one-sided motion, stillness and repeated travel never confirm training',()=>{
  const scope=vm.createContext({
    document:{getElementById:()=>({value:'50',addEventListener(){}}),createElement:()=>({getContext:()=>({})}),
      addEventListener(){},querySelectorAll:()=>[]},
    window:{coachData:[],addEventListener(){}},addEventListener(){}
  })
  workspace.runInContext(scope,{timeout:1000})
  const person=(id,x,foot)=>({id,x,foot,y:.55,h:.2,feet:2,k:Array.from({length:17},()=>[x,.5,.6])})
  for(const mode of ['still','single-side','repeated','single-candidate','double-candidate']){
    const frames=Array.from({length:9},(_,j)=>{
      const x=mode==='still'?.45:mode==='repeated'?.4+.1*(j%2):.4+.02*j
      const people=[person(1,x,.7)]
      if(mode.endsWith('candidate'))people.push(person(2,x+.04,.35))
      if(mode==='double-candidate')people.push(person(3,x+.2,.75),person(4,x+.25,.32))
      return {t:j*2/3,people}
    })
    scope.sample={frames}
    vm.runInContext('classify(sample)',scope,{timeout:1000})
    const expected=mode==='single-candidate'?1:mode==='double-candidate'?2:0
    assert.equal(scope.sample.type,expected,mode)
    if(mode==='repeated')assert.match(scope.sample.reason,/重复|往返/)
  }
})
test('CV01-2 mixed automatic labels are provisional and do not count as scores',()=>{
  const r=inspect([windowAt(1,0,undefined,1),windowAt(2,8,undefined,3)])
  assert.match(r.verdict,/候选|待核/)
  assert.match(r.counts,/2 段待确认/)
  assert.equal(r.firstVisit,2)
  assert.ok(!r.train&&!r.score)
})
test('CV01-3 confirmed + skipped do not populate pending queue',()=>{
  const r=inspect([windowAt(1,0,1),windowAt(2,8,4)])
  assert.equal(r.queue,false,r.health)
})
test('CV01-4 the next pending section skips confirmed and ignored sections',()=>{
  const r=inspect([windowAt(1,0,1),windowAt(2,8,4),windowAt(3,16,0)])
  assert.equal(r.firstVisit,3,r.health)
})
test('CV01-5 explicit unknown prevents global confirmation',()=>{
  const r=inspect([windowAt(1,0,1),windowAt(2,8,3),windowAt(3,16,0)])
  assert.doesNotMatch(r.verdict,/已确认混合场景/)
  assert.match(r.verdict,/待核|待确认|未确认|待复核/)
})
test('CV02-1 adjacent manual intervals use [start,end), regardless of selection',()=>{
  const windows=[windowAt(1,0,1),windowAt(2,8,3)]
  for(const list of [windows,[...windows].reverse()]){
    for(const selected of [0,1]){
      for(const [t,id] of [[0,1],[7.999,1],[8,2],[8.001,2],[15.999,2],[16,undefined]]){
        const r=inspect(list,t,selected)
        assert.equal(r.owner,id)
        assert.equal(r.score,id===1)
        assert.equal(r.train,id===2)
        assert.match(r.verdict,/已确认混合场景/)
      }
    }
  }
})
test('CV02-2 same-rank manual conflict rejects both outcomes independent of selection',()=>{
  const windows=[windowAt(1,0,1),windowAt(2,6,3,0,true)]
  for(const list of [windows,[...windows].reverse()]){
    for(const selected of [0,1]){
      const r=inspect(list,7,selected)
      assert.equal(r.owner,undefined)
      assert.ok(!r.train&&!r.score)
    }
  }
})
test('CV02-3 manual conflict cannot show confirmed state, needs reachable review',()=>{
  const r=inspect([windowAt(1,0,1),windowAt(2,6,3,0,true)],7)
  assert.doesNotMatch(r.verdict,/已确认混合场景/)
  assert.match(r.verdict+r.counts+r.health,/冲突|待核|待确认/)
  assert.ok(r.queue && [1,2].includes(r.firstVisit),r.health)
})
test('CV02-4 manual over fine over regular, no contribution before manual verification',()=>{
  const windows=[windowAt(1,0,undefined,1),windowAt(2,6,undefined,2,true),windowAt(3,7,3)]
  const r=inspect(windows,7)
  assert.equal(r.owner,3)
  assert.ok(r.train&&!r.score)
  const f=inspect(windows,6.999)
  assert.equal(f.owner,2)
  assert.ok(!f.train&&!f.score)
})
test('CV02-5 a one-millisecond overlap between sample frames still needs review',()=>{
  const windows=[windowAt(1,0,1),windowAt(2,7.999,3,0,true)]
  const r=inspect(windows,7.999)
  assert.equal(r.owner,undefined)
  assert.ok(!r.train&&!r.score)
  assert.match(r.verdict+r.counts,/冲突/)
  assert.equal(r.firstVisit,2)
  assert.equal(inspect(windows,7.998).owner,1)
  assert.equal(inspect(windows,8).owner,2)
})
test('CV02-6 fully competing manual windows retain a review entry even with no owned frames',()=>{
  const r=inspect([windowAt(1,0,1),windowAt(2,0,3,0,true)],4)
  assert.equal(r.owner,undefined)
  assert.match(r.verdict+r.counts,/冲突/)
  assert.equal(r.firstVisit,2)
  assert.ok(!r.train&&!r.score)
})
test('CV03-1 product and technical gates retain the same denominators',()=>{
  const gates=['产品设计','技术设计'].map(k=>{
    const doc=fs.readFileSync(path.join(folder,'羽迹-v1.1-'+k+'.html'),'utf8')
    return doc.match(/<p>(按整场和场馆隔离，双人独立标注[^<]+)<\/p>/)[1]
  })
  assert.equal(gates[0],gates[1])
  for(const phrase of [
    '各至少 20 段','每类真值时长','时长占比 ≥80%','其中正确时长占比 ≥90%',
    '拒判、未扫与误跳过仍占覆盖分母','训练误计比赛分须为零','至少 10 局','时间交并比 ≥0.5 一一匹配',
    '完整回合召回 ≥90%','自动定分覆盖 ≥70%','全部应计真值回合数','胜方正确 ≥98%',
    '全部自动定分输出，重复或多报也计入分母','核前冻结预测','人工复核后逐局对平',
    '20 组定点训练中至少 18 组有效尝试数误差 ≤1','分母为零时待验证','100 次可见击球，至少 90 次误差 ≤0.1 秒'
  ])assert.ok(gates[0].includes(phrase),phrase)
})
test('CV04-1 visibility ratio identifies its detection denominator',()=>{
  const r=inspect([windowAt(1,0,0)])
  assert.match(r.health,/已检测人次|已检出人次/)
  assert.match(r.health,/漏检/)
})
test('CV04-2 evidence tiers preserve unique IDs and separate human review from instruction',()=>{
  const items=Object.values(tiers)
  assert.equal(items.length,73)
  const ids=items.map(x=>x[0]).sort()
  assert.deepEqual(ids,Array.from({length:73},(_,i)=>'T'+String(i+1).padStart(2,'0')))
  assert.deepEqual(['自动候选','需复核','仅教学'].map(t=>items.filter(row=>row[1]===t).length),[42,25,6])
  assert.ok(items.every(row=>row[2]?.trim()))
  assert.match(items.find(row=>row[0]==='T25')[2],/拍面/)
})
test('CV05-1 denominator excludes unjudgeable events, not observable misses',()=>{
  const p=html.indexOf('const pct=(n,d)=>d?Math.round(n/d*100):null')
  const q=html.indexOf('function press(key,n)',p)
  assert.ok(p>0&&q>p)
  const calc = new vm.Script(html.slice(p,q)+'\ncounts(str)')
  for(const [str,want] of [['BBBBBMM???',[7,5,5,71,71]],['????',[0,0,0,null,null]],['BBAALMM???',[7,4,3,57,43]]]){
    const r=calc.runInNewContext({str},{timeout:1000})
    assert.deepEqual([r.valid,r.a,r.b,r.pa,r.pb],want)
  }
})
console.log(summary)
if(summary.failures)process.exitCode=1
