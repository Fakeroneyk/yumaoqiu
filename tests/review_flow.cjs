'use strict'
// TASK-006. Offline development checks on the simulated doubles scoring page.
const {chromium} = require('playwright')
const {pathToFileURL} = require('node:url')
const {resolve} = require('node:path')
const {readFileSync} = require('node:fs')
const assert = require('node:assert/strict')

async function main() {
  const file = resolve(process.argv[2] || 'out/v1.1/羽迹-v1.1-交互Demo.html')
  const browser = await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking','--disable-sync']})
  let checks=0
  const check=(ok,msg)=>{assert.ok(ok,msg);console.log(++checks,msg)}
  try {
    const context = await browser.newContext({offline:true,serviceWorkers:'block',acceptDownloads:true,viewport:{width:1366,height:900}})
    const faults=[]
    await context.route(/^https?:/i,route=>{faults.push(route.request().url());return route.abort()})
    const p=await context.newPage()
    p.on('pageerror',e=>faults.push(e.message))
    p.setDefaultTimeout(3500)
    let agree=false
    p.on('dialog',d=>agree?d.accept():d.dismiss())
    const el=id=>p.locator('#rf'+id)
    const txt=id=>el(id).innerText(), select=(id,value)=>el(id).selectOption(value)
    const click=id=>el(id).click()
    const choose=id=>p.locator('#rfRibbon button[data-event="'+id+'"]').click()
    const amend=async key=>{await select('Decision',key);await click('Save')}
    const exported=async()=>{
      const pending=p.waitForEvent('download')
      await click('Export')
      return JSON.parse(readFileSync(await(await pending).path(),'utf8'))
    }
    await p.goto(pathToFileURL(file).href+'#match')
    await p.locator('#vNav [href="#reconcile"]').click()
    check(await txt('Score')==='20∶17' && /可见 37 分.*缺 2/.test(await txt('Gap')), '37 分可见，缺 2 分')
    check(/暂定/.test(await txt('Status'))&&/R27/.test(await txt('Current')), '有缺口不宣布本局对平')
    await click('Next')
    check(/R36/.test(await txt('Current'))&&await el('Save').isDisabled()&&await el('Person').inputValue()==='unknown','进入 R36 待核不生成伪修改')
    await click('Next')
    check(/R27/.test(await txt('Current'))&&await el('Save').isDisabled(),'无编辑时直接切换至 R27')
    await select('Decision','A');await click('Cancel')
    check(await txt('Score')==='20∶17'&&await el('Decision').inputValue()==='pending','取消改判')
    await select('Camera','side')
    check(/侧拍/.test(await txt('Evidence'))&&await txt('Score')==='20∶17','机位切换不增分')
    await amend('B')
    check(await txt('Score')==='20∶18'&&/缺 1/.test(await txt('Gap')), '补核 R27')
    await select('Person','A2');await select('Cause','A2');await click('Save')
    check(/本人责任 0/.test(await txt('Responsibility'))&&/搭档责任 1/.test(await txt('Responsibility'))&&await txt('Score')==='20∶18','局部换人，队分不变')
    await select('Person','unknown');await click('Save')
    check(/搭档责任 0/.test(await txt('Responsibility'))&&await txt('Score')==='20∶18','身份待核撤回个人贡献')
    await click('Undo');await click('Next')
    check(/R36/.test(await txt('Current')),'定位下一处冲突')
    await amend('A')
    check(await txt('Score')==='21∶18'&&/对平/.test(await txt('Status')), '补核 R36 对平')
    const report=await exported()
    check(report.simulated&&report.rows.length===39&&new Set(report.rows.map(r=>r.id)).size===39&&report.rows[26].person==='A2'&&report.rows[26].evidence.length===2&&report.rows.at(-1).score==='21∶18', '逐分同步导出，双机位只有一条结算')
    await click('Undo')
    check(await txt('Score')==='20∶18'&&await el('Decision').inputValue()==='pending','撤销核分')
    await amend('A')
    await choose(27)
    for(const kind of ['let','training','replay','pending']){
      await amend(kind)
      check(await txt('Score')==='21∶17'&&/搭档责任 0/.test(await txt('Responsibility'))&&/暂定/.test(await txt('Status')),kind+' 不计比赛分或个人责任')
      if(kind==='training'){
        await p.locator('#vNav [href="#match"]').click()
        await p.locator('#vNav [href="#reconcile"]').click()
        check(/训练/.test(await txt('Window'))&&await txt('Score')==='21∶17','人工改类在切页后有效')
      }
      await click('Undo')
    }
    await choose(1)
    check(/后段 8–16/.test(await txt('Owner')),'第 8 秒属于后一段')
    await click('Fine')
    check(/精扫 6–14/.test(await txt('Owner')),'精扫与普通时段重合')
    await amend('training')
    await click('Fine')
    await click('Fine')
    check(/人工 7–9.*训练/.test(await txt('Owner'))&&await txt('Score')==='20∶18','切换精扫不覆盖人工改判')
    await click('Undo')
    await amend('B')
    check(await txt('Score')==='21∶18' && /未写入/.test(await txt('Notice')),'拒绝证据冲突不改分')
    agree=true
    await click('Save')
    agree=false
    check(/已保留人工判定/.test(await txt('Window'))&&(await exported()).rows[0].evidenceConflict,'人工覆盖不丢冲突记录')
    await click('Undo')
    await select('Start','mid')
    const partial=await exported()
    check(partial.rows.length===15&&partial.start==='13∶11'&&partial.rows[0].id.endsWith('R25')&&await txt('Score')==='21∶18'&&/局中/.test(await txt('Status')), '局中起分不生成额外 24 条记录')
    await select('Start','unknown')
    check(await txt('Score')==='—'&&/暂定/.test(await txt('Status')), '起分未知保留已核明细')
    await select('Start','full')
    await select('Rule','unknown')
    check(/暂定/.test(await txt('Status'))&&await txt('Score')==='21∶18','赛制未知不判局末')
    await select('Rule','15')
    check(/局界/.test(await txt('Status'))&&!/对平/.test(await txt('Status')), '15 分制提前结局冲突')
    await el('Check').locator('summary').click()
    for(const [rule,pairs] of [['15',[[15,14,false],[16,14,true],[21,20,true]]],['21',[[21,20,false],[22,20,true],[30,29,true]]]]){
      await select('Rule',rule)
      for(const [a,b,end] of pairs){
        await el('Left').fill(String(a));await el('Right').fill(String(b))
        check((await txt('CheckResult')).includes(end?'结束':'继续'),rule+' 分制 '+a+'∶'+b)
      }
    }
    await click('Reset')
    check(await txt('Score')==='21∶18','重置取消保留')
    agree=true
    await click('Reset')
    check(await txt('Score')==='20∶17'&&await el('Undo').isDisabled(),'确认重置仅重置独立示例')
    for(const w of [1366,390]){
      await p.setViewportSize({width:w,height:850})
      const overflow=await p.locator('#reconcile').evaluate(x=>x.scrollWidth-x.clientWidth)
      check(overflow<=1,'布局宽度 '+w)
      if(process.env.FLOW_SNAPSHOT)await p.screenshot({path:resolve('.local/flow/check-'+w+'.png')})
    }
    check(!faults.length,'无 JS 异常或外部请求 '+faults.join(', '))
    console.log('PASS',checks)
  }finally{await browser.close()}
}
main().catch(err=>{console.error(err);process.exitCode=1})
