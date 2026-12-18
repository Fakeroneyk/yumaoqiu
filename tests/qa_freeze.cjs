'use strict'
// REVIEW-022 / BUG-029. Reuse an isolated QA run or create a fresh one with --new.
// Only the synthetic-video test runs ffmpeg. Never publish or change a signed page.
const path = require('node:path')
const {pathToFileURL} = require('node:url')
const {execFileSync} = require('node:child_process')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const {chromium} = require('playwright')
const {createHash} = require('node:crypto')
const sha = f=>createHash('sha256').update(fs.readFileSync(f)).digest('hex')
const project=path.resolve(__dirname,'..')
const qaBase=path.join(project,'.local','qa')
const kinds=['产品设计','技术设计','交互Demo']
const names=kinds.map(key=>'羽迹-v1.1-'+key+'.html')
function prepare(){
  fs.mkdirSync(qaBase,{recursive:true})
  const root=fs.mkdtempSync(path.join(qaBase,'D3-'))
  function copy(src,dest=src){
    const f=path.join(root,dest)
    fs.mkdirSync(path.dirname(f),{recursive:true})
    fs.copyFileSync(path.join(project,src),f,fs.constants.COPYFILE_EXCL)
    assert.equal(sha(f),sha(path.join(project,src)))
    fs.chmodSync(f,0o444)
  }
  copy('tests/qa_draft.cjs')
  copy('out/freeze/candidate.json','candidate.json')
  for(const kind of kinds) copy('羽迹-v1.0-'+kind+'.html')
  for(const name of names) copy('out/freeze/v1.1/'+name,'out/v1.1/'+name)
  console.error('QA '+path.relative(project,root))
  execFileSync(process.execPath,['tests/qa_draft.cjs'],{cwd:root,stdio:['ignore',2,2]})
  const runs=fs.readdirSync(path.join(root,'.local','qa')).filter(s=>/^draft-[\w-]+$/.test(s))
  assert.equal(runs.length,1)
  console.error('Replay: node tests/qa_freeze.cjs '+path.relative(project,root)+' '+runs[0])
  return [root,runs[0]]
}
const [folder,batch]=process.argv[2]==='--new' ? prepare() : process.argv.slice(2)
assert.ok(folder && /^draft-[\w-]+$/.test(batch),'Use --new or .local/qa/D3-xxx draft-xxx')
const root=fs.realpathSync(path.resolve(project,folder))
assert.match(path.relative(fs.realpathSync(qaBase),root),/^D3-[\w-]+$/)
const dir=path.join(root,'out','v1.1')
const qa=fs.realpathSync(path.join(root,'.local','qa',batch))
assert.equal(path.relative(root,qa),path.join('.local','qa',batch))
const manifest=JSON.parse(fs.readFileSync(path.join(root,'candidate.json'),'utf8'))
assert.equal(manifest.version,'v1.1')
assert.deepEqual(Object.keys(manifest.frozen).sort(),names.slice().sort())
const report=JSON.parse(fs.readFileSync(path.join(qa,'report.json'),'utf8'))
assert.equal(report.checks.length,52)
assert.deepEqual(report.checks.filter(c=>!c.ok),[])
assert.equal(report.networkAttempts,0)
assert.deepEqual(report.pageErrors,[])
const result={deltas:{},old:0,pages:{},labels:{},rendered:0,hover:0,errors:[]}
const url=f=>pathToFileURL(f).href
function checkDeltas(){
  const deltas={
    '产品设计':[['产品复审稿','产品设计基线',2]],
    '技术设计':[['v1.1 复审草案','v1.1 设计基线',1],['设计评审稿','设计基线',11],['设计稿　','设计基线　',9],['本文仅用来评审设计。','本文是首版开发的技术基线。',1]],
    '交互Demo':[['我的录像 · 复审稿','我的录像 · 交互演示',1],[' · 复审草案</title></circle>','</title></circle>',1]]
  }
  assert.equal(sha(path.join(project,'out','freeze','candidate.json')),sha(path.join(root,'candidate.json')))
  assert.equal(sha(path.join(project,'tests','qa_draft.cjs')),sha(path.join(root,'tests','qa_draft.cjs')))
  for(const key of Object.keys(deltas)){
    const name='羽迹-v1.1-'+key+'.html'
    const orig='羽迹-v1.0-'+key+'.html'
    const frozen=path.join(dir,name)
    const reviewed=path.join(project,'out','v1.1',name)
    assert.equal(report.hashes[key],manifest.originals[key])
    assert.equal(report.hashes['v1.1-'+key],manifest.frozen[name])
    assert.equal(sha(reviewed),manifest.reviewed[key])
    assert.equal(sha(path.join(project,orig)),manifest.originals[key])
    assert.equal(sha(path.join(root,orig)),manifest.originals[key])
    assert.equal(sha(path.join(project,'out','freeze','v1.1',name)),manifest.frozen[name])
    assert.equal(sha(frozen),manifest.frozen[name])
    let text=fs.readFileSync(reviewed,'utf8'),count=0
    for(const [a,b,n] of deltas[key].concat([[' · 复审草案</title>',' · 设计基线</title>',1]])){
       assert.equal(text.split(a).length-1,n,key+' '+a)
       text=text.replaceAll(a,b)
       count+=n
    }
    assert.ok(Buffer.from(text,'utf8').equals(fs.readFileSync(frozen)))
    result.deltas[key]=count
  }
}
async function run(){
  checkDeltas()
  const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking','--disable-component-update','--disable-sync']})
  try{
   result.chrome=browser.version()
   const ctx=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1366,height:900}})
   await ctx.route(/^https?:/i,r=>{result.errors.push('http');return r.abort()})
   ctx.on('request',r=>{if(/^https?:/i.test(r.url())) result.errors.push('external')})
   const p=await ctx.newPage()
   p.on('pageerror',e=>result.errors.push(e.message))
   p.on('websocket',()=>result.errors.push('ws'))
   p.setDefaultTimeout(3500)
   const demo='羽迹-v1.1-交互Demo.html'
   const circles=p.locator('#rbStage .rbPlot svg circle')
   await p.goto(url(path.join(project,'out/v1.1',demo))+'#brief')
   const draft=await circles.locator('title').allTextContents()
   result.old=draft.filter(t=>t.endsWith(' · 复审草案')).length
   assert.equal(result.old,78)
   for(const name of Object.keys(manifest.frozen)){
     await p.goto(url(path.join(dir,name))+(name===demo?'#brief':name.includes('产品')?'#rules11':'#overview'))
     assert.equal(await p.locator('head > title').count(),1)
     assert.match(await p.title(),/v1\.1.*设计基线$/u)
     assert.doesNotMatch(await p.locator('body').innerText(),/复审草案|复审稿|设计评审稿/u)
     result.pages[name]=await p.title()
   }
   await p.goto(url(path.join(dir,demo))+'#workspace')
   assert.equal(await p.locator('#vNav > small').first().textContent(),'我的录像 · 交互演示')
   const ids=await p.locator('#vNav a').evaluateAll(l=>l.map(e=>e.hash.slice(1)))
   assert.equal(new Set(ids).size,19)
   for(const id of ids){
     await p.locator('#vNav a[href="#'+id+'"]').click()
     await p.locator('#'+id).waitFor({state:'visible'})
     result.labels[id]=await p.locator('#vStatus').innerText()
     const expected=({workspace:'本机处理',localhub:'模拟管理',memory:'模拟复测',models:'模拟配置',growth:'本人手填 · 暂存',compare:'本机处理',courtplan:'模拟排练',library:'技术指南',anticipate:'本机练习'})[id]||'示例数据'
     assert.equal(result.labels[id],expected,id+' '+result.labels[id])
     const visible=await p.locator('#'+id).innerText()
     assert.doesNotMatch(visible,/复审草案|复审稿|设计评审稿/u)
     if(id==='workspace'){
       assert.ok(visible.includes('本机抽样检测人体。原片请手动标记，比分为独立示例。'))
       assert.ok(visible.includes('选手、逐分统计、训练组次均来自独立样例。'))
     }
   }
   await p.locator('#vNav a[href="#brief"]').click()
   for(const [width,height] of [[1366,900],[390,844]]){
     await p.setViewportSize({width,height})
     for(const who of ['00','02','10','11','12','13']){
       const rows=fs.readFileSync(path.join(qa,'sample-'+who[0]+'-'+who[1]+'.csv'),'utf8').trim().split(/\r?\n/).slice(1).map(s=>s.slice(1,-1).split('","'))
       assert.equal(rows.length,who[0]==='0'?78:77)
       const scores={1:[0,0],2:[0,0]}
       const expected=rows.map((r,i)=>{
         assert.equal(+r[3],i+1)
         assert.ok(['得分','失分'].includes(r[7]))
         const own=r[7]==='得分',s=scores[r[2]]
         s[own?0:1]++
         assert.deepEqual(s,[+r[5],+r[6]])
         return {game:r[2],label:'#'+r[3]+'　'+s.join(' ∶ '),lead:Math.sign(s[0]-s[1]),fill:own?'#00855b':'#dc653c'}
       })
       await p.selectOption('#rbWho',who)
       for(const game of ['0','1','2']){
         await p.selectOption('#rbGame',game)
         const data=await circles.evaluateAll(l=>l.map(e=>({
           label:e.querySelector(':scope > title:only-child')?.textContent,fill:e.getAttribute('fill'),lead:Math.sign(52-e.cy.baseVal.value),
           game:e.closest('.rbPlot').querySelector('b').textContent.match(/第 (\d+) 局/)[1]
         })))
         assert.deepEqual(data,expected.filter(e=>game==='0'||e.game===game))
         result.rendered+=data.length
         for(const pt of [circles.first(),circles.last()]){
           await pt.hover()
           assert.ok(await pt.evaluate(e=>e.matches(':hover')))
           result.hover++
         }
       }
     }
   }
   assert.equal(result.rendered,1856)
   assert.equal(result.hover,72)
   assert.deepEqual(result.errors,[])
   checkDeltas()
   console.log(JSON.stringify(result,null,2))
  }finally{await browser.close()}
}
run().catch(e=>{console.error(result,e);process.exitCode=1})
