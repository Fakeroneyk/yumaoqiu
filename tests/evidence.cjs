'use strict'
// Boundary tests against generated JavaScript with synthetic state only.
const assert=require('node:assert/strict')
const path=require('node:path')
const fs=require('node:fs')
const vm=require('node:vm')
const {chromium}=require('playwright')
const {pathToFileURL}=require('node:url')
const build=path.resolve(__dirname,'../out/v1.1')
const file=name=>path.join(build,'羽迹-v1.1-'+name+'.html')
for (const kind of ['产品设计','交互Demo']){
 const code=fs.readFileSync(file(kind),'utf8')
 const scripts=[...code.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(x=>x[1])
 for(const s of scripts)new vm.Script(s)
 const match=scripts.find(s=>s.includes('本人末拍失误'))
 const predicate=match.match(/if\(filt==='own'\)return (.*)/)[1]
 const expr=match.match(/kpi\('本人末拍失误',list.filter\(r=>(.*?)\).length/)[1]
 assert.equal(predicate,expr)
 const sub=match.slice(match.indexOf('const players='),match.indexOf('function roster('))
 const values=vm.runInNewContext(sub+'\nd=1;p=0;const count=()=>game().filter(r=>'+expr+').length;const first=count();players[1][0]=players[0][0];[first,count()]')
 assert.deepEqual([...values],[10,10])
 const training=scripts.find(s=>s.includes('function counts(codes)'))
 const zero=vm.runInNewContext(training.slice(training.indexOf('const pct='),training.indexOf('function press('))+'\ncounts("????")')
 assert.equal(zero.valid,0);assert.equal(zero.pa,null);assert.equal(zero.pb,null)
 console.log('PASS',kind,'同名双打末拍、全排除分母、内嵌脚本语法')
}
async function main(){
 const b=await chromium.launch({headless:true,channel:'chrome',args:['--disable-background-networking','--disable-sync']})
 try{
 const c=await b.newContext({offline:true,serviceWorkers:'block'})
 const p=await c.newPage(),bad=[]
 p.setDefaultTimeout(4000)
 p.on('pageerror',e=>bad.push(e.message))
 await c.route(/^https?:/i,r=>{bad.push(r.request().url());return r.abort()})
 const btn=key=>p.locator('#memory [data-rv="'+key+'"]')
 await p.goto(pathToFileURL(file('交互Demo')).href+'#memory')
 assert.ok(await btn('plan').isDisabled())
 await btn('seen0').click()
 assert.ok(await btn('plan').isDisabled())
 await btn('pick1').click();await btn('seen1').click()
 assert.ok(await btn('plan').isEnabled())
 await btn('plan').click()
 assert.match(await btn('plan').innerText(),/撤销/)
 await btn('train').click()
 assert.ok(await btn('plan').isDisabled())
 await btn('match').click()
 assert.match(await btn('plan').innerText(),/撤销/)
 await p.locator('#rvActor').selectOption('1')
 assert.ok(await btn('plan').isDisabled())
 await p.locator('#rvActor').selectOption('0')
 await btn('third').click()
 assert.ok(await btn('plan').isDisabled())
 await btn('third').click()
 await btn('plan').click()
 assert.match(await btn('plan').innerText(),/^加入/)
 console.log('PASS T31 双证据门槛、用途/球员/批次隔离与撤销')
 // In-memory fixture: all attempts occluded, no numerically fabricated zero.
 const src=fs.readFileSync(file('交互Demo'),'utf8')
 const start=src.indexOf('const trRoot=')
 const end=src.indexOf('</script>',start)
 const patch=src.slice(start,end).replace('showSample(0)\n})()', "examples[0].samples[0]=['示例','????','????'];showSample(0)\n})()")
 assert.notEqual(patch,src.slice(start,end))
 await p.setContent(src.slice(0,start)+patch+src.slice(end))
 await p.evaluate(()=>window.openTab('training'))
 for(const id of ['Summary','Change','Next']){
  const text=await p.locator('#tr'+id).innerText()
  assert.match(text,/暂无样本/)
  assert.doesNotMatch(text,/提高|下降|0%|NaN/)
 }
 assert.deepEqual(bad,[])
 console.log('PASS 全遮挡不输出 0% 或升降')
 }finally{await b.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
