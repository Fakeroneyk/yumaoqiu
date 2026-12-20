'use strict'

// TEST-109A. Only the embedded UI is under test. All host replies are synthetic.
const assert = require('node:assert/strict')
const file = { name:'双打 练习 & 恢复.mp4', size:3221225472, mode:'managed' }
const row = (n, fields={}) => ({
  ...file, name:'训练 ' + n + '.mp4', fingerprint:n.toString(16).padStart(64,'a'), ...fields
})
const library = (rows=[], rev=4, recordings=rows.length, offset=0) =>
  ({type:'library',rev,recordings,offset,rows})
const update = (seq, state, fields={}) => ({
  type:'import', seq, state, name:'', size:0, free:0, copyBytes:0, mode:'', phase:'', done:0, total:0, hint:'', ...fields
})
const selection = (seq,fields={}) =>
  update(seq,'selected',{...file,free:5*1024**3,copyBytes:fields.size ?? file.size,...fields})
const running = (seq,fields={}) => update(seq,'running',{...file,phase:'copy',done:file.size/2,total:file.size,...fields})
const policy = {type:'privacy',enabled:true,generation:1,canRelax:true,pending:false,saved:true,notice:'ready'}

module.exports = async function testImport({page,origin,reply,status,requests,visible,pass,snap}) {
  const pick = page.locator('#importPick')
  const dialog = page.locator('#importDialog')
  const start = page.locator('#importStart')
  const cancel = page.locator('#importCancel')
  const refresh = page.locator('#refresh')
  const next = page.locator('#libraryNext')
  const prev = page.locator('#libraryPrev')
  const rows = page.locator('#recordings')
  const managed = dialog.locator('input[value=managed]')
  const ref = dialog.locator('input[value=reference]')
  const pickOp = 'library.pick', cancelOp = 'library.cancel'
  const head = ['archive.status','ui.ready']
  const twice = button => button.evaluate(el=>{el.click();el.click()})
  const key = value => page.keyboard.press(value)
  const focused = element => element.evaluate(el=>el===document.activeElement)
  const inView = async target => target.evaluate(el=>{
    const rect = el.getBoundingClientRect()
    return rect.height > 0 && rect.top >= 0 && rect.bottom <= innerHeight
  })
  const load = async (data=library(),readOnly=false) => {
    await page.goto(origin)
    await reply(data)
    assert.equal(await pick.isVisible(),false)
    await reply(status('first',data.rev,data.recordings,readOnly))
    await reply(policy)
    assert.equal(await pick.isVisible(),false)
    await reply(data)
    assert.deepEqual(await requests(),head)
  }

  await page.setViewportSize({width:1260,height:810})
  await load()
  assert.equal(await pick.isVisible(),true)
  assert.match(await visible(),/导入录像/)
  assert.doesNotMatch(await visible(),/暂不支持导入/)
  await snap('import-empty')
  await pick.focus()
  await key('Enter')
  await twice(pick)
  await twice(refresh)
  assert.deepEqual(await requests(),[...head,pickOp])
  await reply(update(1,'cancelled'))
  assert.match(await visible(),/已取消/)
  assert.equal(await focused(pick),true)
  await reply(selection(2))
  assert.equal(await dialog.isVisible(),false)
  pass('a01 仅有效列表启用入口，选择器取消返回焦点，拒绝重入和无请求选片')

  await twice(pick)
  await reply(selection(3))
  assert.equal(await managed.isChecked(),true)
  assert.match(await dialog.innerText(),/双打 练习 & 恢复\.mp4/)
  assert.match(await dialog.innerText(),/保留原片|原片保留|原片不变/)
  assert.match(await dialog.innerText(),/3(?:\.0+)? GiB/)
  assert.match(await dialog.innerText(),/5(?:\.0+)? GiB/)
  assert.match(await dialog.innerText(),/托管/)
  await snap('import-confirm')
  await managed.focus()
  await key('ArrowRight')
  assert.equal(await ref.isChecked(),true)
  assert.match(await dialog.innerText(),/原位置/)
  await key('Escape')
  await reply(update(4,'cancelled'))
  assert.deepEqual(await requests(),[...head,pickOp,pickOp,cancelOp])
  assert.equal(await dialog.isVisible(),false)
  assert.equal(await focused(pick),true)
  pass('a01 确认默认托管、显示容量、键盘切换引用和 Esc 取消，无提前导入')

  await pick.click()
  await reply(selection(5))
  assert.equal(await managed.isChecked(),true)
  await twice(start)
  assert.deepEqual((await requests()).slice(-2),[pickOp,'library.import:managed'])
  assert.equal(await dialog.isVisible(),false)
  assert.doesNotMatch(await visible(),/已导入|已保存|已取消|分析中/)
  await reply(running(6,{phase:'waiting',done:0,total:0}))
  assert.match(await visible(),/稳定|写入完成/)
  assert.equal(await page.locator('progress[value]:visible').count(),0)
  await reply(running(7))
  assert.match(await visible(),/50%/)
  assert.match(await visible(),/1\.5(?:0)? GiB/)
  assert.match(await page.locator('#privacyLabel').innerText(),/已开启/)
  await snap('import-progress')
  await twice(cancel)
  await twice(pick)
  await twice(refresh)
  assert.deepEqual((await requests()).slice(-3),[pickOp,'library.import:managed',cancelOp])
  for (const item of [update(6,'cancelled'),update(7,'added',file),running(8)]) {
    await reply(item)
    await twice(cancel)
    assert.doesNotMatch(await visible(),/已导入|已取消/)
  }
  assert.equal((await requests()).filter(x=>x===cancelOp).length,2)
  await reply(update(9,'cancelled'))
  await reply(running(8))
  assert.match(await visible(),/已取消/)
  assert.match(await visible(),/0 段/)
  pass('a07 大文件进度按阶段显示，取消等待宿主终态，旧事件不可恢复操作')

  await pick.click()
  await reply(selection(10,{free:2048}))
  assert.equal(await start.isEnabled(),false)
  assert.match(await dialog.innerText(),/空间不足/)
  await ref.check()
  assert.equal(await start.isEnabled(),true)
  await twice(start)
  assert.equal((await requests()).at(-1),'library.import:reference')
  await reply(running(11,{mode:'reference',phase:'hash'}))
  await cancel.click()
  await reply(update(12,'added',{...file,mode:'reference'}))
  const item = row(1,{...file,mode:'reference'})
  await reply(library([item],5))
  assert.match(await visible(),/已导入/)
  assert.match(await visible(),/1 段/)
  assert.match(await rows.innerText(),/仅引用/)
  assert.match(await rows.innerText(),/未分析/)
  assert.doesNotMatch(await visible(),/已取消|已排队|分析中/)
  assert.equal(await pick.isEnabled(),true)
  await pick.click()
  await reply(selection(13))
  await start.click()
  await reply(update(14,'duplicate',file))
  await reply(library([row(1,file)],6))
  assert.match(await visible(),/相同|已有|重复|已在/)
  assert.match(await rows.innerText(),/托管/)
  assert.match(await visible(),/1 段/)
  assert.equal((await requests()).filter(x=>x==='archive.status').length,1)
  await snap('import-duplicate')
  pass('a06 a08 空间不足允许改引用，发布先于取消则按入库处理，升级托管不重复计数')

  const hints = {
    busy:/占用|正忙/, space:/空间不足/, missing:/找不到|缺失/, denied:/权限|本机/,
    format:/格式|解码/, changed:/变化|改变|更改/, expired:/过期|失效/, archive:/档案/,
    stale:/刷新/, conflict:/冲突/, tool:/组件|工具/, timeout:/超时/, invalid:/无效/, partial:/临时|中断|未完成/
  }
  let seq=15
  for (const [hint,check] of Object.entries(hints)) {
    await pick.click()
    await reply(selection(seq++))
    await start.click()
    await reply(update(seq++,'failed',{hint}))
    assert.match(await visible(),check)
    assert.match(await rows.innerText(),/双打 练习/)
    assert.equal(await pick.isEnabled(),true)
  }
  await snap('import-error')
  const oldRows = await rows.innerText()
  const unverified = {hint:'unverified'}
  for (const step of ['prepare','import','progress','cancel','abandon']) {
    await pick.click()
    if (step !== 'prepare') {
      await reply(selection(seq++))
      await reply(update(seq,'failed',unverified))
      assert.equal(await dialog.isVisible(),true)
      if (step === 'abandon') await key('Escape')
      else await start.click()
      if (step === 'progress' || step === 'cancel') await reply(running(seq++))
      if (step === 'cancel') await cancel.click()
      if (step === 'progress') {
        for (const extra of [{name:'外来.mp4'},{mode:'reference'},{size:1},{free:1},{phase:'copy'},
          {done:1,total:2},{copyBytes:1},{path:'sensitive-path'}]) {
          await reply(update(seq,'failed',{...unverified,...extra}))
          assert.equal(await cancel.isVisible(),true)
        }
        await reply(update(seq,'added',{...file,...unverified}))
        assert.equal(await cancel.isVisible(),true)
      }
    }
    const issued = await requests()
    await reply(update(seq++,'failed',unverified))
    const text = await visible()
    assert.match(text,/导入未完成/)
    assert.match(text,/无法核验选片后.*是否发生变化/)
    assert.match(text,/重新选择.*本机磁盘/)
    assert.doesNotMatch(text,/原片已发生变化|已导入|sensitive-path|外来\.mp4/)
    assert.equal(await rows.innerText(),oldRows)
    assert.equal(await pick.isEnabled(),true)
    assert.equal(await dialog.isVisible(),false)
    assert.equal(await cancel.isVisible(),false)
    await twice(start)
    assert.deepEqual(await requests(),issued)
  }
  pass('a02 a03 a04 a05 a06 a10 15 种失败原因能辨别，无法核验时保留旧列表、清除选择并可重选')

  await load(library([item]))
  for (const wrong of [
    selection(1,{name:'C:\\sensitive-path.mp4'}),selection(1,{name:'../sensitive-path.mp4'}),
    selection(1,{name:'sensitive-path\u202Eexe.mp4'}), selection(1,{size:0}),
    selection(1,{free:Number.MAX_SAFE_INTEGER+1}), selection(1,{path:'sensitive-path'}),
    selection(1,{mode:'invalid'}), selection(1,{name:false}), selection(1,{size:'yes'}),
    update(1,'failed',{hint:'sensitive-path'}),update(1,'added',file)
  ]) {
    await reply(wrong)
    assert.equal(await dialog.isVisible(),false)
    assert.doesNotMatch(await visible(),/sensitive-path|已导入/)
  }
  await pick.click()
  await reply(selection(2,{name:'D:\\sensitive-path.mp4'}))
  assert.equal(await dialog.isVisible(),false)
  assert.doesNotMatch(await visible(),/sensitive-path/)
  assert.equal(await pick.isEnabled(),true)
  assert.deepEqual(await requests(),[...head,pickOp])
  pass('a02 选片与路径伪造不显示外来数据或确认界面，不披露绝对路径')

  const MiB = 1024**2, reserve = 256*1024, size = 96*MiB, remaining = 32*MiB
  const note = page.locator('#spaceNote'), warning = page.locator('#spaceError')
  await load()
  seq = 1
  for (const copyBytes of [size,remaining,0]) {
    for (const free of [copyBytes,copyBytes+reserve-1,copyBytes+reserve,48*MiB]) {
      await pick.click()
      await reply(selection(seq++,{size,copyBytes,free}))
      assert.match(await page.locator('#selectedSize').innerText(),/96 MiB/)
      const expected = copyBytes === size ? /96 MiB/ : copyBytes ? /32 MiB/ : /0 B/
      assert.match(await note.innerText(),expected)
      assert.match(await note.innerText(),/预留 256 KiB/)
      assert.equal((await note.innerText()).includes('核验'),copyBytes < size)
      const enough = free >= copyBytes + reserve
      assert.equal(await start.isEnabled(),enough)
      assert.equal(await warning.isVisible(),!enough)
      if (free === copyBytes + reserve - 1) assert.match(await warning.innerText(),/差 1 (B|字节)/)
      if (!enough) {
        await twice(start)
        assert.equal((await requests()).at(-1),pickOp)
      }
      await ref.check()
      assert.equal(await start.isEnabled(),true)
      assert.equal(await warning.isVisible(),false)
      assert.match(await note.innerText(),/不占用副本空间/)
      assert.doesNotMatch(await note.innerText(),/核验|预留/)
      await managed.check()
      assert.equal(await start.isEnabled(),enough)
      if (enough) {
        await twice(start)
        assert.deepEqual((await requests()).slice(-2),[pickOp,'library.import:managed'])
        await reply(update(seq++,'failed',{hint:'space'}))
        assert.match(await visible(),/空间不足/)
      } else {
        await key('Escape')
        await reply(update(seq++,'cancelled'))
      }
    }
  }
  pass('a02 a06 a10 首次、续拷和仅待核验按预计新增量与预留空间判断，差一字节也禁止托管，引用不受限')

  const missing = selection(seq++)
  delete missing.copyBytes
  for (const malformed of [missing,selection(seq++,{copybytes:1}),
    ...[-1,0.5,true,null,'0',file.size+1,Number.MAX_SAFE_INTEGER+1].map(copyBytes=>selection(seq++,{copyBytes}))
  ]) {
    await pick.click()
    await reply(malformed)
    assert.equal(await dialog.isVisible(),false)
    assert.match(await visible(),/无效/)
    assert.equal(await pick.isEnabled(),true)
  }
  await pick.click()
  await reply(selection(seq++,{size:Number.MAX_SAFE_INTEGER,copyBytes:Number.MAX_SAFE_INTEGER-reserve+1,
    free:Number.MAX_SAFE_INTEGER}))
  assert.equal(await start.isEnabled(),false)
  assert.match(await warning.innerText(),/差 1 (B|字节)/)
  await ref.check()
  await start.click()
  for (const wrong of [running(seq++,{copyBytes:1}),update(seq++,'added',{...file,copyBytes:1}),
    update(seq++,'cancelled',{copyBytes:1}),update(seq++,'failed',{hint:'space',copyBytes:1})]) {
    await reply(wrong)
    assert.match(await visible(),/正在准备导入/)
  }
  await reply(update(seq++,'cancelled'))
  assert.match(await visible(),/已取消/)
  pass('a02 拒绝缺失、多余、越界、非整数和状态错用的待写量，安全整数边界不溢出')

  const batch = Array.from({length:20},(_,i)=>row(i+1))
  await load(library(batch,25,21),true)
  assert.equal(await pick.isVisible(),false)
  await twice(pick)
  await twice(next)
  await twice(refresh)
  assert.deepEqual(await requests(),[...head,'library.next'])
  await reply(update(1,'failed',unverified))
  assert.doesNotMatch(await visible(),/无法核验选片后/)
  await reply(library([row(21)],25,21,20))
  assert.match(await rows.innerText(),/训练 21\.mp4/)
  assert.equal(await next.isEnabled(),false)
  await twice(prev)
  await reply(update(1,'failed',{hint:'stale'}))
  assert.match(await visible(),/刷新/)
  assert.match(await rows.innerText(),/训练 21\.mp4/)
  await prev.click()
  await reply(library(batch,25,21))
  assert.doesNotMatch(await rows.innerText(),/训练 21\.mp4/)
  await reply(library([row(21)],25,21,20))
  assert.match(await rows.innerText(),/训练 20\.mp4/)
  assert.equal(await prev.isEnabled(),false)
  assert.deepEqual(await requests(),[...head,'library.next','library.prev','library.prev'])
  await snap('import-list')
  await next.click()
  await reply(update(2,'failed',{hint:'timeout'}))
  await reply(library([row(21)],25,21,20))
  assert.match(await visible(),/超时/)
  assert.match(await rows.innerText(),/训练 20\.mp4/)
  assert.equal(await next.isEnabled(),false)
  assert.equal(await refresh.isEnabled(),true)
  pass('a09 只读窗口不可选片，翻页防重，失败保留原页，忽略过时的页')

  for (const bad of [
    library([],3,1),library([],4,1),library([row(1)],4,1,1),library([item,item]),
    library([row(1,{name:'sensitive-path:stream'})]),library([row(1,{name:'sensitive-path\\a.mp4'})]),
    library([row(1,{fingerprint:'not-a-digest'})]),library([row(1,{mode:'unknown'})]),
    library([row(1,{size:false})]),library([row(1,{extra:'sensitive-path'})]),
    {...library([item]),extra:'sensitive-path'},library([...batch,row(21)],4,21)
  ]) {
    await page.goto(origin)
    await reply(status('before',4,bad.recordings))
    await reply(bad)
    assert.equal(await pick.isVisible(),false)
    assert.doesNotMatch(await visible(),/sensitive-path/)
    assert.deepEqual(await requests(),head)
  }
  pass('a02 a09 畸形页、空洞、重复、链接路径、陈旧修订或多余字段不开放导入')

  const long = '双打 & (练习) ' + 'B'.repeat(210) + '.mov'
  await load(library([row(2,{name:long}),row(3,{name:long,mode:'reference'})]))
  assert.equal(await rows.getByText(long,{exact:true}).count(),2)
  await page.setViewportSize({width:320,height:400})
  await snap('import-small')
  await pick.click()
  await reply(selection(1,{name:long}))
  await snap('import-small-confirm')
  await start.focus()
  await key('Enter')
  await reply(running(2,{name:long,phase:'verify'}))
  await snap('import-small-progress')
  await page.locator('#privacyMenu').click()
  assert.match(await page.locator('#privacyStatus').innerText(),/已开启/)
  await reply(update(3,'failed',{hint:'space'}))
  assert.equal(await page.locator('#privacyDialog').isVisible(),true)
  await key('Escape')
  assert.match(await visible(),/空间不足/)
  await snap('import-small-error')
  await refresh.click()
  await reply(status('new',5,0))
  assert.equal(await pick.isVisible(),false)
  await reply(library([],5))
  assert.equal(await pick.isVisible(),true)
  assert.doesNotMatch(await visible(),/练习|空间不足/)
  await snap('import-small-empty')
  pass('a11 窄屏长同名录像与键盘确认，隐私弹窗不被抢焦点，刷新清除旧页和旧错误')

  // Run the visibility probes before asserting, so the first failing run records
  // all measurements. In particular, a 255-character basename must not push the
  // space warning or transfer bar out of view.
  await pick.click()
  await reply(selection(4,{name:long,free:10}))
  const roomVisible = await inView(page.locator('#spaceError'))
  const modeVisible = await inView(managed)
  assert.equal(await page.locator('#selectedFile').innerText(),long)
  await page.locator('#selectedFile').click()
  assert.equal(await page.locator('#fullName').innerText(),long)
  await page.locator('#selectedFile').click()
  await snap('import-small-space')
  await ref.check()
  await start.click()
  await reply(update(5,'running',{phase:'hash',done:file.size/2,total:file.size}))
  const barVisible = await inView(page.locator('#transfer progress'))
  const stopVisible = await inView(cancel)
  console.log('320x400',await page.evaluate(()=>Object.fromEntries(
    ['#importPanel','#transfer','progress','#importCancel'].map(sel=>{
      const {top,bottom,width,height} = document.querySelector(sel).getBoundingClientRect()
      return [sel,[top,bottom,width,height]]
    }))))
  await reply(update(6,'added',{mode:'reference'}))
  const waitingForList = await refresh.isDisabled()
  await reply(library([row(4,{...file,mode:'reference',name:long})],6))
  assert.deepEqual({roomVisible,modeVisible,barVisible,stopVisible,waitingForList},
    {roomVisible:true,modeVisible:true,barVisible:true,stopVisible:true,waitingForList:true})
  pass('a11 窄屏长名称不遮住模式、容量警告和进度，发布后等待列表时刷新不可用')

  await pick.click()
  await reply(selection(7,{name:long,size,copyBytes:remaining,free:remaining+reserve-1}))
  for (const target of [managed,note,warning,start]) assert.equal(await inView(target),true)
  await snap('import-small-resume')
  assert.equal(await ref.evaluate(el=>{
    const radio = el.getBoundingClientRect()
    const panel = el.closest('.panel-body').getBoundingClientRect()
    return radio.top >= panel.top && radio.bottom <= panel.bottom
  }),true)
  await key('Escape')
  await reply(update(8,'cancelled'))
  pass('a11 窄屏同时显示断点核验、容量差额与确认按钮')

  await load()
  await pick.click()
  await reply(selection(1))
  await key('Escape')
  await reply(update(2,'added',file))
  const impossible = (await visible()).includes('已导入')
  await load()
  await pick.click()
  await reply(selection(1))
  await start.click()
  await reply(update(2,'added',{mode:'managed'}))
  await reply(update(3,'failed',{hint:'archive'}))
  const obsolete = /还没有录像|0 段/.test(await visible())
  assert.match(await visible(),/刷新/)
  await snap('import-sync-failed')
  const received = []
  for (const cp of [0x61c,0x7f,0x200e,0x200f,0x202a,0x202e,0x2066,0x2069]) {
    const name = 'sensitive-path' + String.fromCodePoint(cp) + '.mp4'
    await load(library([row(1,{name})]))
    if (await pick.isVisible()) received.push(cp.toString(16))
  }
  assert.deepEqual({impossible,obsolete,received},{impossible:false,obsolete:false,received:[]})
  pass('a02 a07 未确认时拒绝成功，发布后列表失败不误报空库，方向控制字符不得入列表')
}
