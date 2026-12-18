'use strict';
// TASK-006. Offline browser self-checks against synthetic hand entries only.
const {chromium}=require('playwright')
const fs=require('node:fs')
const {pathToFileURL}=require('node:url')
const path=require('node:path')
const assert=require('node:assert/strict')
const html=path.resolve(process.argv[2]||'out/v1.1/羽迹-v1.1-交互Demo.html')
const checked=[]
async function run(){
 const browser=await chromium.launch({channel:'chrome',headless:true,
  args:['--disable-background-networking','--disable-component-update','--no-first-run','--disable-sync']})
 try{
  const ctx=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1440,height:1040}})
  let network=0
  await ctx.route(/^https?:/i,route=>{network++;return route.abort()})
  const page=await ctx.newPage()
  page.setDefaultTimeout(5000)
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  let accept=true
  page.on('dialog',d=>accept?d.accept():d.dismiss())
  const get=id=>page.locator('#gp4'+id)
  const read=id=>get(id).innerText()
  const click=id=>get(id).click()
  const nav=k=>page.evaluate(key=>window.openTab(key),k)
  const open=()=>page.goto(pathToFileURL(html).href+'#growth')
  const check=(label,result)=>{assert.ok(result,label);checked.push(label)}
  const fill=async(date,ok,result,total,skip=0,context='A',memo=skip?'喂偏或遮挡':'')=>{
   for(const [id,n] of Object.entries({Date:'2025-04-'+String(date).padStart(2,'0'),OK:ok,Result:result,Total:total,Skip:skip,Context:context,Memo:memo}))await get(id).fill(String(n))
   await click('Submit')
  }
  const add=async(...args)=>{await fill(...args);assert.equal(await read('FormError'),'')}
  const neutral=async()=>{
   const msg=(await read('Advice'))+(await read('Stats'))
   return !/百分点|升高|下降|较首次|提高|持平/.test(msg)&&await get('Stats').locator('.gp4Rise,.gp4Fall').count()===0&&await get('Graph').locator('polyline').count()===0
  }
  const restore=async data=>get('File').setInputFiles({name:'draft.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(data))})
  await open()
  await add(1,2,1,4);await add(1,3,3,6);await add(1,0,0,1)
  check('同日不平均，三场仍一天',/5 \/ 11/.test(await read('Stats'))&&/4 \/ 11/.test(await read('Stats'))&&await neutral())
  await get('History').locator('.gp4Record').first().getByText('删除').click()
  await add(2,0,0,0,9)
  await add(3,8,6,10)
  check('全排除日无效，两天无方向与色彩',/5 \/ 10/.test(await read('Stats'))&&/8 \/ 10/.test(await read('Stats'))&&/机会偏少/.test(await read('Advice'))&&await neutral())
  await add(4,9,6,9)
  check('末日 9 次仍不足',await neutral())
  await add(4,0,0,1)
  check('首末满十，双指标分别变化',/40 个百分点/.test(await read('Advice'))&&/20 个百分点/.test(await read('Advice')))
  await fill(5,2,8,7)
  check('结果超分母拒绝',/有效/.test(await read('FormError')))
  await fill(5,8,2,7)
  check('动作超分母拒绝',/有效/.test(await read('FormError')))
  await fill(5,4,3,7,3,'B','')
  check('排除须留原因',/原因/.test(await read('FormError')))
  await add(5,4,3,7,3,'B')
  check('4/7、3/7 同批分母，条件隔离',/4 \/ 7/.test(await read('Stats'))&&/3 \/ 7/.test(await read('Stats'))&&await neutral())
  await add(6,0,0,0,1,'C')
  check('无有效样本不绘趋势',/暂无样本/.test(await read('Advice'))&&await get('Stats').isHidden()&&await neutral())
  for(const [day,n] of [[1,9],[2,12],[3,10]])await add(day,2,2,n,0,'D')
  check('首日 9 次仍不足',await neutral())
  for(const [day,n] of [[3,10],[1,10],[2,1]])await add(day,1,1,n,0,'E')
  check('按活动日期排序，中间 1 次有效',/持平/.test(await read('Advice')))
  for(let day=4;day<=7;day++)await add(day,8,5,10,0,'E')
  check('超过六日仍对照真实首末日期',/2025-04-01/.test(await read('Stats'))&&/2025-04-07/.test(await read('Stats')))
  await get('Kinds').locator('[data-kind=play]').click()
  check('比赛和训练隔离',await get('Stats').isHidden()&&/训练成绩不能代替比赛结果/.test(await read('Advice')))
  await click('Keep')
  const mine=await page.evaluate(()=>JSON.stringify(localStorage))
  await get('Views').locator('[data-view=sample]').click()
  await nav('memory')
  check('两日模拟记忆不写趋势',/两个日期/.test(await page.locator('#memory').innerText()))
  await page.locator('[data-rv=third]').click()
  check('三日模拟记忆仅述首末变化',/首末/.test(await page.locator('#memory').innerText()))
  await nav('growth')
  check('切回样例顶栏同步',/样例/.test(await page.locator('#vStatus').innerText()))
  await add(8,5,3,7)
  await click('Restart')
  check('样例隔离',mine===await page.evaluate(()=>JSON.stringify(localStorage))&&await get('Tools').isHidden())
  await get('Views').locator('[data-view=mine]').click()
  check('本人来源同步',/手填/.test(await page.locator('#vStatus').innerText()))
  await get('Skill').selectOption('拨腰')
  check('T53 仅教学，禁计划与结论',await get('Form').isHidden()&&await get('Save').isHidden()&&await get('Carry').isHidden()&&/术语/.test(await read('Metric')))
  await get('Skill').selectOption('鱼跃救球')
  check('T73 仅教学，区分替代练习',/站稳/.test(await read('Metric'))&&/仅教学/.test(await read('Metric')))
  await get('Skill').selectOption('正手发小球')
  check('不把命中目标等旧版判据强制用作动作',await get('Rule').inputValue()===''&&await get('ResultRule').inputValue()==='')
  await get('Skill').selectOption('吊上网')
  check('T31 分开提示练习和实战机会',/随机放网或挑后场/.test(await read('Metric'))&&/前 12 次/.test(await read('Metric')))
  const old={schema:'rallylens-growth-v1',plans:[{skill:'吊上网',rule:'观察第一步',rows:[{date:'2025-04-01',kind:'play',context:'旧条件',ok:8,total:10,skip:0,memo:'待复核'}]}]}
  accept=false
  await restore(old)
  check('取消恢复保留原档',mine===await page.evaluate(()=>JSON.stringify(localStorage)))
  accept=true
  await restore(old)
  check('旧档保留明细，不伪造第二项',/8 \/ 10/.test(await read('History'))&&/单指标/.test(await read('History'))&&await get('Stats').isHidden())
  const before=await read('History')
  await restore({schema:'错误',plans:[]})
  check('非法备份不覆盖',before===await read('History')&&/原记录已保留/.test(await read('Notice')))
  await get('History').locator('.gp4Record').first().getByText('修改').click()
  await get('Result').fill('7')
  await click('Submit')
  check('补录后方可双指标比较',/8 \/ 10/.test(await read('Stats'))&&/7 \/ 10/.test(await read('Stats')))
  await get('New').click()
  await get('Rule').fill('第一步朝向场地中心')
  await get('ResultRule').fill('过网')
  await click('Save')
  check('更改判据另存不串档',await get('Stats').isHidden()&&await get('Rules').locator('option').count()===2)
  await page.reload()
  check('本机保存恢复两份判据',await get('Rules').locator('option').count()===2)
  for(const width of [390,1024,1440]){
   await page.setViewportSize({width,height:860})
   check('页面宽度 '+width,await get('').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
  }
  assert.deepEqual(errors,[])
  check('页面无 HTTP(S) 请求',network===0)
  const report={suite:'TASK-006',testedSHA256:require('node:crypto').createHash('sha256').update(fs.readFileSync(html)).digest('hex'),browser:browser.version(),checked}
  const dest=path.resolve('.local/growth')
  fs.mkdirSync(dest,{recursive:true})
  fs.writeFileSync(path.join(dest,'result.json'),JSON.stringify(report,null,2))
  console.log(checked.length+' checks passed · '+report.testedSHA256)
 }finally{await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
