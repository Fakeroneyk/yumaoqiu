'use strict'

// TEST-201b/d/f/g. Isolated synthetic WebView bridge, no native or media access.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { createHash } = require('node:crypto')
const { chromium } = require('playwright')

const root = path.resolve(__dirname, '../..')
const scratch = path.join(root, '.local', process.argv.includes('--import') ? '109a-ui' : 'm0ui')
const origin = 'https://studio.invalid/'
const files = new Map([['index.html','text/html'],['app.js','text/javascript'],['app.css','text/css']])
const testId = 'b3f1d2c4108b4f33b9d7de63678fc8de'
const status = (id,rev=0,recordings=0,readOnly=false) =>
  ({id, ok:true, rev, result:{archive:testId, readOnly, recordings}})
const entry = 'archive.status'

async function run() {
  fs.mkdirSync(scratch,{recursive:true})
  const folder = fs.mkdtempSync(path.join(scratch,'run-'))
  console.log(path.relative(root,folder))
  const report = { sources:{}, passed:[], blocked:[], errors:[] }
  const headers = {
    'Content-Security-Policy': "default-src 'none'; style-src 'self'; script-src 'self'; base-uri 'none'; form-action 'none'",
    'X-Content-Type-Options':'nosniff'
  }
  const source = new Map()
  for (const name of ['workspace.cjs','privacy.cjs','import.cjs']) {
    report.sources[name] = createHash('sha256').update(fs.readFileSync(path.join(__dirname,name))).digest('hex')
  }
  for (const file of files.keys()) {
    const data = fs.readFileSync(path.join(root,'src/ui',file))
    report.sources[file] = createHash('sha256').update(data).digest('hex')
    source.set(file, data)
  }
  const pass = name => { report.passed.push(name); console.log('PASS',name) }
  const browser = await chromium.launch({channel:'chrome',headless:true,
    args:['--disable-background-networking','--disable-component-update','--disable-sync']})
  try {
    report.chrome = browser.version()
    const context = await browser.newContext({offline:true,serviceWorkers:'block',locale:'zh-CN',
      viewport:{width:1366,height:820}})
    await context.route('**/*',route=>{
      const url = route.request().url()
      const file = url === origin ? 'index.html' : url.slice(origin.length)
      if (url.startsWith(origin) && source.has(file) && (!url.endsWith('/index.html'))) {
        return route.fulfill({status:200,headers,contentType:files.get(file)+'; charset=utf-8',body:source.get(file)})
      }
      report.blocked.push(route.request().resourceType())
      return route.abort()
    })
    const page = await context.newPage()
    page.on('pageerror',e=>report.errors.push(e.message))
    page.on('console',m=>{ if (m.type()==='error') report.errors.push(m.text()) })
    await page.addInitScript(()=>{
      const bridge = new EventTarget()
      window.sent = []
      bridge.postMessage = command => window.sent.push(command)
      Object.defineProperty(window.chrome,'webview',{value:bridge})
    })
    page.setDefaultTimeout(3500)
    const requests = () => page.evaluate(()=>window.sent)
    const reply = data => page.evaluate(value=>{
      window.chrome.webview.dispatchEvent(new MessageEvent('message',{data:value}))
    },data)
    const visible = () => page.locator('body').innerText()
    const snap = async name => {
      const overflows = await page.evaluate(()=>[...document.querySelectorAll('html,body,main,h1,h2,p,button,footer,dl,dd')]
        .filter(el=>el.scrollWidth > el.clientWidth+1).map(el=>el.tagName))
      assert.deepEqual(overflows,[])
      await page.screenshot({path:path.join(folder,name+'.png'),fullPage:true})
    }
    await page.goto(origin)
    const action = page.locator('.toolbar').getByRole('button')
    assert.equal(await action.count(),1)
    assert.equal(await page.getByRole('button',{name:/隐私/}).isEnabled(),false)
    assert.equal(await page.locator('a,input,form,[style],script:not([src]),style,iframe').count(),0)
    assert.match(await visible(),/离线/)
    assert.match(await visible(),/隐私/)
    assert.match(await visible(),/正在读取/)
    assert.doesNotMatch(await visible(),/0 段|没有录像|可读写|只读/)
    assert.equal(await action.isEnabled(),false)
    assert.deepEqual(await requests(),[entry])
    await snap('loading')
    pass('加载时未显示数量与权限，仅发送一次请求')

    await reply(status('one'))
    assert.deepEqual(await requests(),[entry,'ui.ready'])
    assert.match(await visible(),/没有录像/)
    assert.match(await visible(),/0 段/)
    assert.match(await visible(),/可读写/)
    assert.match(await visible(),/暂不支持导入/)
    assert.doesNotMatch(await visible(),new RegExp(testId))
    assert.equal(await action.isEnabled(),true)
    await snap('empty')
    pass('首次读到空档案，正确握手，缺失的能力无入口')

    await reply(status('outside',1,78,true))
    await page.evaluate(()=>window.postMessage({ok:true},location.origin))
    assert.match(await visible(),/没有录像/)
    await page.keyboard.press('Tab')
    assert.equal(await page.getByRole('button',{name:/隐私/}).evaluate(el=>el === document.activeElement),true)
    await page.keyboard.press('Tab')
    assert.equal(await action.evaluate(el=>el === document.activeElement && el.matches(':focus-visible')),true)
    await page.keyboard.press('Enter')
    await page.keyboard.press('Space')
    assert.deepEqual(await requests(),[entry,'ui.ready',entry])
    assert.equal(await action.isEnabled(),false)
    await reply(status('two',1,17,true))
    assert.match(await visible(),/17 段/)
    assert.match(await visible(),/只读/)
    assert.doesNotMatch(await visible(),/可读写|没有录像/)
    assert.deepEqual(await requests(),[entry,'ui.ready',entry])
    await snap('read-only')
    pass('键盘刷新、阻止重入、忽略无关消息，接收实际只读数量')

    for (const [width,height] of [[390,720],[320,568],[800,460]]) {
      await page.setViewportSize({width,height})
      await snap('width-'+width)
    }
    await action.click()
    await reply(status('three',2147483647,2147483647))
    assert.match(await visible(),/2147483647 段/)
    await page.setViewportSize({width:320,height:700})
    await snap('long-number')
    pass('窄窗、小屏、大整数排版无横向溢出')

    await page.goto(origin)
    await reply({id:'fail',ok:false,error:'BUSY',retry:true,hint:'busy'})
    assert.match(await visible(),/重试/)
    assert.doesNotMatch(await visible(),/0 段|没有录像|可读写|只读/)
    assert.deepEqual(await requests(),[entry])
    await snap('busy')
    await action.click()
    await reply(status('recovered'))
    assert.match(await visible(),/没有录像/)
    assert.deepEqual(await requests(),[entry,entry,'ui.ready'])
    pass('可重试错误不产生就绪，重试成功才握手')

    for (const row of [
      null, 'invalid', {}, {...status('path'),note:'private-file-path'},
      {...status('wrong'),id:' '}, {...status('type'),ok:1},
      status('rev',-1),status('float',0,1.5),status('negative',0,-2),
      status('unsafe',0,Number.MAX_SAFE_INTEGER+1),status('bad-lock',0,0,1),
      {...status('other'),result:{...status('other').result,archive:'private-file-path'}},
      {...status('odd'),result:{...status('odd').result,hidden:'private-file-path'}},
      {ok:false,id:null,error:'INVALID',hint:'private-file-path',retry:false}
    ]) {
      await page.goto(origin)
      await reply(row)
      assert.deepEqual(await requests(),[entry])
      assert.match(await visible(),/无法|失败|未能/)
      assert.doesNotMatch(await visible(),/0 段|没有录像|private-file-path|可读写|只读/)
    }
    await snap('failed')
    pass('14 个无效或不可重试回复均未误报空库、泄漏路径或错误握手')

    for (const data of [
      status('reload',4,1),
      status('before',5,1),
      {...status('other'),result:{...status('other').result,archive:'f'.repeat(32)}},
      {ok:false,id:'rejected',error:'DENIED',hint:'denied',retry:false},
      {ok:false,id:'lost',error:'UNAVAILABLE',hint:'archive',retry:false}
    ]) {
      await page.goto(origin)
      await reply(status('before',5,23))
      assert.match(await visible(),/23 段/)
      await action.click()
      await reply(data)
      assert.deepEqual(await requests(),[entry,'ui.ready',entry])
      assert.match(await visible(),/无法读取/)
      assert.doesNotMatch(await visible(),/ 段|重试|可读写|只读/)
      assert.equal(await action.count(),0)
    }
    pass('刷新拒绝版本倒退、重放、换档和不可重试错误，不展示过期数量')

    await page.goto(origin)
    await reply({id:'space',ok:false,error:'NO_SPACE',retry:true,hint:'space'})
    assert.match(await visible(),/空间不足/)
    await action.click()
    await reply(status('retry',0,0,true))
    assert.match(await visible(),/只读/)
    assert.match(await visible(),/没有录像/)
    assert.deepEqual(await requests(),[entry,entry,'ui.ready'])
    pass('空间不足后重试并打开空的只读档案')

    await page.goto(origin)
    await reply(status('large',0,2147483648))
    assert.deepEqual(await requests(),[entry])
    assert.match(await visible(),/无法读取/)
    await page.goto(origin)
    await reply({id:null,ok:false,error:'BUSY',retry:true,hint:'busy'})
    assert.equal(await action.count(),0)
    pass('录像数不超出宿主 Int32 范围，缺失业务请求编号时拒绝重试')

    const outside = await context.newPage()
    await outside.goto(origin)
    assert.match(await outside.locator('body').innerText(),/桌面/)
    assert.equal(await outside.locator('button:visible').count(),0)
    assert.doesNotMatch(await outside.locator('body').innerText(),/离线|隐私/)
    await outside.close()
    pass('缺少宿主时不伪造状态或提供无效操作')

    // Change the URL only. Even with the same bridge injected, the UI must stay inert.
    await page.route(origin+'untrusted',route=>route.fulfill({
      status:200,headers,contentType:'text/html; charset=utf-8',body:source.get('index.html')
    }))
    await page.goto(origin+'untrusted')
    assert.deepEqual(await requests(),[])
    assert.match(await visible(),/桌面/)
    assert.doesNotMatch(await visible(),/隐私|离线|没有录像/)
    assert.equal(await action.count(),0)
    pass('非授权页面路径即使有宿主桥也不发送任何请求')

    await require('./privacy.cjs')({page,origin,reply,status,requests,visible,action,pass,snap})
    await require('./import.cjs')({page,origin,reply,status,requests,visible,pass,snap})
    await page.setViewportSize({width:1280,height:720})
    assert.deepEqual(await page.evaluate(()=>[localStorage.length,sessionStorage.length,document.cookie]),[0,0,''])
    assert.deepEqual(report.errors,[])
    assert.deepEqual(report.blocked,[])
    pass('无页面异常、外部请求及浏览器持久化')
  } finally {
    fs.writeFileSync(path.join(folder,'result.json'),JSON.stringify(report,null,2)+'\n')
    await browser.close()
  }
}

run().catch(e=>{console.error(e);process.exitCode=1})
