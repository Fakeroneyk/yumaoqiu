'use strict'

// TEST-106a. Simulate only the host's explicit replies, never a native confirmation.
const assert = require('node:assert/strict')
const event = (generation, overrides = {}) => ({
  type:'privacy', enabled:true, generation, canRelax:true, pending:false, saved:true, notice:'ready', ...overrides
})
const off = { enabled:false, canRelax:false, notice:'changed' }
const updating = { pending:true, canRelax:false }
const unsaved = { saved:false, canRelax:false, notice:'failed' }

module.exports = async function privacyTests({page,origin,reply,status,requests,visible,action,pass,snap}) {
  const menu = page.locator('#privacyMenu')
  const dialog = page.getByRole('dialog',{name:'隐私模式'})
  const check = dialog.getByRole('button',{name:'检查状态'})
  const relax = dialog.getByRole('button',{name:'申请关闭隐私模式'})
  const tighten = dialog.getByRole('button',{name:/开启隐私模式|重新同步保护/})
  const message = () => dialog.locator('[role=status]').innerText()
  const disabled = async button => assert.ok(!(await button.count()) || !(await button.isEnabled()))
  const key = name => page.keyboard.press(name)
  const tapTwice = button => button.evaluate(el=>{el.click();el.click()})
  const first = ['archive.status','ui.ready']
  const inspect = 'privacy.inspect', close = 'privacy.set:off', open = 'privacy.set:on'
  const load = async (readOnly=false) => {
    await page.goto(origin)
    await reply(status('main',4,23,readOnly))
    assert.deepEqual(await requests(),first)
    assert.match(await menu.innerText(),/待核实/)
  }
  await page.setViewportSize({width:1120,height:740})
  await load()
  await key('Tab')
  await key('Enter')
  assert.equal(await dialog.isVisible(),true)
  await disabled(relax)
  await tapTwice(check)
  assert.deepEqual(await requests(),[...first,inspect])
  await reply(event(1))
  assert.match(await message(),/已开启/)
  for (const text of ['录像','声音','姿态','笔记','本机','遥测','更新','外部下载','本次','逐次','授权']) {
    assert.ok((await dialog.innerText()).includes(text),text)
  }
  assert.equal(await relax.isEnabled(),true)
  await snap('privacy-on')
  await key('Escape')
  assert.equal(await dialog.count(),0)
  assert.equal(await menu.evaluate(el=>el===document.activeElement),true)
  assert.deepEqual(await requests(),[...first,inspect])
  pass('未核实前不放宽，键盘检查、隐私边界和返回焦点')

  await menu.click()
  await tapTwice(relax)
  assert.deepEqual(await requests(),[...first,inspect,close])
  assert.doesNotMatch(await message(),/已关闭/)
  await reply(event(2,updating))
  await disabled(relax)
  assert.match(await message(),/确认|更新/)
  await reply(event(3,{notice:'cancelled'}))
  assert.match(await message(),/已取消/)
  assert.match(await message(),/已开启/)
  await relax.click()
  await reply(event(4,updating))
  await reply(event(5,off))
  assert.match(await message(),/已关闭/)
  assert.match(await message(),/离线/)
  assert.equal(await tighten.isEnabled(),true)
  assert.deepEqual(await requests(),[...first,inspect,close,close])
  await snap('privacy-off')
  pass('原生确认取消和成功分开，等待时无重复提交及假授权')

  await tapTwice(tighten)
  assert.deepEqual(await requests(),[...first,inspect,close,close,open])
  assert.doesNotMatch(await message(),/已开启/)
  await reply(event(6,updating))
  await disabled(tighten)
  await reply(event(7,unsaved))
  assert.match(await message(),/已开启/)
  assert.match(await message(),/未同步|未能保存/)
  await disabled(relax)
  await snap('privacy-unsaved')
  await tighten.click()
  await reply(event(8,{notice:'changed'}))
  assert.match(await message(),/已开启/)
  assert.equal(await relax.isEnabled(),true)
  assert.deepEqual(await requests(),[...first,inspect,close,close,open,open])
  pass('开启先等实际保护反馈，保存失败提示与重试收紧')

  await load(true)
  await reply(event(11,{...off,notice:'ready'}))
  await menu.click()
  assert.match(await dialog.innerText(),/只读/)
  assert.equal(await tighten.isEnabled(),true)
  await tighten.click()
  await reply(event(12,{canRelax:false,notice:'changed'}))
  await disabled(relax)
  await reply(event(13))
  await disabled(relax)
  await reply(event(14,{canRelax:false,notice:'denied'}))
  assert.match(await message(),/未获准|未允许|未执行/)
  assert.deepEqual(await requests(),[...first,open])
  await snap('privacy-read-only')
  pass('只读可收紧，收到错误的放宽标志仍按档案只读保护')

  await load()
  await reply(event(8))
  await action.click()
  await reply(event(9,off))
  await reply(status('after',5,26))
  assert.match(await visible(),/26 段/)
  assert.deepEqual(await requests(),[...first,'archive.status'])
  assert.match(await menu.innerText(),/已关闭/)
  await action.click()
  await reply(event(9,{...off,notice:'ready'}))
  await reply(status('same',5,26))
  await reply(event(9,{...off,notice:'ready'}))
  assert.match(await menu.innerText(),/已关闭/)
  assert.match(await visible(),/26 段/)
  await reply(event(10))
  await action.click()
  await reply(event(11))
  await reply({ok:false,id:'blocked',error:'BUSY',hint:'busy',retry:true})
  await menu.click()
  await disabled(relax)
  assert.match(await message(),/档案/)
  await key('Escape')
  await action.click()
  await reply(status('retry',5,26))
  await reply(event(12))
  assert.match(await visible(),/26 段/)
  assert.deepEqual(await requests(),[...first,'archive.status','archive.status','archive.status','archive.status'])
  pass('档案刷新与隐私事件交叉送达互不串台，档案异常禁止放宽')

  await menu.click()
  for (const bad of [
    event(10,off),event(12,off),event(13,{generation:-1}),event(13,{generation:2.3}),
    event(13,{generation:Number.MAX_SAFE_INTEGER+1}),event(13,{notice:'sensitive-path'}),
    event(13,{enabled:1}),event(13,{pending:'true'}),event(13,{canRelax:1}),
    event(13,{saved:0}),event(13,{link:'sensitive-path'}),{type:'privacy'},
    event(13,{enabled:false}),event(13,{...off,saved:false}),event(13,{...off,pending:true}),
    event(13,{type:'unknown'})
  ]) {
    await reply(bad)
    assert.doesNotMatch(await message(),/已关闭|sensitive-path/)
    await disabled(relax)
    assert.match(await visible(),/26 段/)
  }
  await reply(event(14))
  assert.equal(await relax.isEnabled(),true)
  pass('乱序、同代放宽、畸形与矛盾消息全部禁止放宽，不展示外来文本')

  await relax.click()
  await reply(event(15,updating))
  await disabled(relax)
  await tighten.click()
  await reply(event(16,{notice:'changed'}))
  await reply(event(15,off))
  assert.doesNotMatch(await message(),/已关闭/)
  assert.deepEqual((await requests()).slice(-2),[close,open])
  await reply(event(17))
  await check.click()
  await reply(event(17))
  assert.equal(await check.isEnabled(),true)
  await key('Escape')
  assert.match(await menu.innerText(),/已开启/)
  pass('确认中可优先收紧，迟到旧事件不能放宽，同代检查可完成')

  for (const [width,height] of [[390,720],[320,568],[800,445],[320,400]]) {
    await page.setViewportSize({width,height})
    await menu.click()
    if (height === 400) {
      const body = dialog.getByRole('region',{name:'保护状态与使用说明'})
      await key('Tab')
      assert.equal(await body.evaluate(el=>el===document.activeElement),true)
      await key('End')
      await page.waitForFunction(()=> {
        const el=document.activeElement
        return el.scrollTop > 0 && el.scrollTop+el.clientHeight+1 >= el.scrollHeight
      })
      await key('Home')
      await page.waitForFunction(()=>document.activeElement.scrollTop===0)
    }
    for (const control of [check,relax]) {
      await control.focus()
      const reachable = await control.evaluate(el=>{
        const rect=el.getBoundingClientRect()
        return rect.left>=0 && rect.right<=innerWidth && rect.top>=0 && rect.bottom<=innerHeight
          && el.contains(document.elementFromPoint(rect.left+rect.width/2,rect.top+rect.height/2))
      })
      assert.ok(reachable,width+'×'+height)
    }
    await snap('privacy-'+width+'x'+height)
    await key('Escape')
    assert.equal(await menu.evaluate(el=>el===document.activeElement),true)
  }
  pass('四种窄宽及矮窗可键盘操作并返回原位置')

  await page.clock.install()
  await load()
  await reply(event(18,off))
  await menu.click()
  await check.click()
  await tighten.click()
  await reply(event(18,{...off,notice:'ready'}))
  await disabled(tighten)
  await reply(event(19,{...updating,saved:false}))
  await disabled(tighten)
  assert.match(await message(),/保存/)
  await reply(event(20,{notice:'changed'}))
  await page.clock.fastForward(11000)
  assert.match(await message(),/已开启/)
  assert.equal(await relax.isEnabled(),true)
  assert.deepEqual(await requests(),[...first,inspect,open])
  await check.click()
  await page.clock.fastForward(11000)
  assert.match(await message(),/未收到/)
  await disabled(relax)
  assert.equal(await check.isEnabled(),true)
  await key('Escape')
  pass('检查中优先开启，旧回复和计时器不影响新状态，单独超时禁止放宽')

  // REVIEW-031. Capture all four regressions even if an earlier one fails.
  const failures = []
  async function scenario(name, execute) {
    try {
      await execute()
      pass(name)
    } catch (error) {
      console.error('FAIL',name,error.message)
      failures.push(name)
    }
  }
  await scenario('BUG-041 开启收到待保存后，迟到与矛盾消息不能解锁第二次开启', async ()=>{
    await load()
    await reply(event(10,off))
    await menu.click()
    await tighten.click()
    await reply(event(11,updating))
    for (const stale of [event(10,off), event(11,off), event(12,{saved:'yes'}), {type:'other'}]) {
      await reply(stale)
      await tapTwice(tighten)
      assert.deepEqual(await requests(),[...first,open])
      await disabled(tighten)
      await disabled(relax)
    }
    await reply(event(12,{notice:'changed'}))
    assert.match(await message(),/已开启/)
    assert.equal(await relax.isEnabled(),true)
  })
  await scenario('BUG-041 未同步后检查再抢先开启，同代失败不能解锁，超时后恢复检查', async ()=>{
    await load()
    await reply(event(10,unsaved))
    await menu.click()
    await check.click()
    await tighten.click()
    await reply(event(10,unsaved))
    await tapTwice(tighten)
    assert.deepEqual(await requests(),[...first,inspect,open])
    await disabled(tighten)
    await reply(event(10))
    await disabled(relax)
    await page.clock.fastForward(11000)
    assert.match(await message(),/未收到/)
    assert.equal(await check.isEnabled(),true)
    await check.click()
    await reply(event(11,unsaved))
    assert.equal(await tighten.isEnabled(),true)
    await tighten.click()
    await reply(event(12,unsaved))
    assert.match(await message(),/未同步/)
  })
  await scenario('BUG-045 320×400 正文滚到底后键盘操作，提交及失败均可见', async ()=>{
    await page.setViewportSize({width:320,height:400})
    await load()
    await reply(event(10,off))
    await menu.click()
    const body = dialog.getByRole('region',{name:'保护状态与使用说明'})
    const scrollToEnd = () => body.evaluate(el=>{el.scrollTop=el.scrollHeight; return el.scrollTop})
    const bounds = () => dialog.locator('[role=status]').evaluate(el=>{
      const frame = el.closest('[role=region]').getBoundingClientRect()
      const box = el.getBoundingClientRect()
      return [Math.round(box.top-frame.top),Math.round(box.bottom-frame.top),Math.round(frame.height)]
    })
    assert.ok(await scrollToEnd()>0)
    await tighten.focus()
    await key('Enter')
    const during = await bounds()
    assert.ok(await scrollToEnd()>0)
    await reply(event(11,unsaved))
    const after = await bounds()
    assert.match(await message(),/未同步/)
    await snap('privacy-scroll-result')
    for (const [top,end,height] of [during,after]) {
      assert.ok(top>=0 && end<=height,JSON.stringify({during,after}))
    }
  })
  await scenario('BUG-046 档案失效不允许无效检查，主动开启后保留同步未核实和恢复指引', async ()=>{
    for (const [error,hint,retry] of [
      ['BUSY','busy',true],['NO_SPACE','space',true],
      ['DENIED','denied',false],['UNAVAILABLE','archive',false]
    ]) {
      await load()
      await reply(event(10,off))
      await action.click()
      await reply({id:'fault',ok:false,error,hint,retry})
      await reply(event(10,unsaved))
      await menu.click()
      await disabled(relax)
      const before = await message()
      await tapTwice(tighten)
      const sent = await message()
      await reply(event(10,unsaved))
      const result = await message()
      if (error==='BUSY') await snap('privacy-archive-fault')
      assert.notEqual(sent,before)
      assert.match(sent,/请求|等待/)
      assert.match(result,/档案/)
      assert.match(result,/已请求开启保护/)
      assert.match(result,/无法核实同步|尚未确认同步/)
      assert.match(result,retry ? /重试读取档案/ : /权限.*重新打开/)
      assert.doesNotMatch(result,/已开启|已保存|已关闭/)
      await disabled(check)
      await disabled(tighten)
      await disabled(relax)
      assert.deepEqual(await requests(),[...first,'archive.status',open])
      await key('Escape')
      if (retry) {
        await action.click()
        await reply(status('retry',5,26))
        await reply(event(12))
        await menu.click()
        assert.match(await message(),/已开启/)
        assert.equal(await check.isEnabled(),true)
      }
    }
  })
  assert.deepEqual(failures,[])
}
