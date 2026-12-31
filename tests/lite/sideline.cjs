// TEST-297. Motion on a neighbouring court can keep the full picture active.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const fs=require('node:fs')
const {chromium}=require('playwright')
const {pathToFileURL}=require('node:url')
const {sample}=require('./sideline_fixture.cjs')
const root=path.resolve(__dirname,'../..')
const lab=path.join(root,'.local/297-side')
fs.mkdirSync(lab,{recursive:true})
const dir=fs.mkdtempSync(path.join(lab,'test-'))
const target=process.argv[2]?path.join(dir,'standalone.html'):path.join(root,'羽迹简版.html')
if (process.argv[2]) fs.copyFileSync(path.resolve(process.argv[2]),target,fs.constants.COPYFILE_EXCL)
console.log(path.basename(dir),path.basename(target))

async function test() {
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page=await browser.newPage({offline:true,serviceWorkers:'block',acceptDownloads:true})
    const errors=[]
    page.on('pageerror',e=>errors.push(e.message))
    page.on('request',r=>{if (!/^(file|blob|data):/.test(r.url())) errors.push('external')})
    const $=id=>page.locator('#'+id)
    const files={}
    const open=async (kind,saved)=>{
      await page.goto(pathToFileURL(target).href)
      if (saved) {
        await $('bookFile').setInputFiles(saved)
        await page.waitForFunction(()=>!document.querySelector('#restore').disabled)
      }
      if (!files[kind]) {
        files[kind]=path.join(dir,kind+'.mp4')
        fs.writeFileSync(files[kind],sample(kind),{flag:'wx'})
      }
      await $('videoFile').setInputFiles(files[kind])
      await $('fullScan').waitFor({state:'visible'})
      await page.waitForFunction(()=>!document.querySelector('#fullScan').disabled)
    }
    for (const kind of ['pause','mirror','brief','continuous','light','cut','solo','seam','twice']) {
      await open(kind)
      const result=await page.locator('video').evaluate(async (v,kind)=>{
        v.pause()
        const {scanAll,scan,reviewQueue,canJoin}=RallyMotion
        const endMs=Math.floor(v.duration*1000)
        const found=await scanAll(v.currentSrc,{endMs})
        const q=reviewQueue(found,[])
        const bounds=rows=>rows.map(r=>r.id??[r.start,r.end])
        const data={raw:bounds(found),offered:bounds(q),links:q.map((r,i)=>canJoin(r,q[i+1]))}
        if (kind==='pause') {
          data.quick=bounds(await scan(v.currentSrc))
          data.offset=bounds(await scanAll(v.currentSrc,{endMs,startMs:250}))
          data.protected=[]
          for (const [start,end,choice] of [[0,19500,'A'],[19500,endMs,'B'],[19000,20000,'let'],
              [19500,20000,'pending'],[0,endMs,'replay']]) {
            const row=Object.freeze({start,end,id:5,choice})
            const queue=reviewQueue(found,[row])
            data.protected.push([bounds(queue),canJoin(queue[0],queue[1])])
          }
        }
        return data
      },kind)
      console.log(kind,JSON.stringify(result))
      if (kind==='cut') {
        assert.deepEqual(result.raw,[[0,19000],[19500,40000]])
        assert(!result.links.some(Boolean))
        continue
      }
      const expected=kind==='twice'?[[0,11500],[11500,27500],[27500,40000]]:
        kind==='seam'?[[99600,119500],[119500,140000]]:
        kind==='pause'||kind==='mirror'?[[0,19500],[19500,40000]]:[[0,40000]]
      assert.deepEqual(result.raw,expected,kind)
      assert.deepEqual(result.offered,expected,kind)
      assert.deepEqual(result.links,expected.map((r,i)=>i+1<expected.length))
      if (kind==='pause') {
        assert.deepEqual(result.quick,[[0,40000]])
        assert.deepEqual(result.offset,[[250,19500],[19500,40000]])
        assert.deepEqual(result.protected,[[[expected[1]],false],[[expected[0]],false],[[],false],
          [[expected[0],5],false],[[],false]])
      }
    }
    const click=id=>$(id).click()
    const step=async title=>{
      await page.waitForFunction(s=>{
        const v=document.querySelector('video')
        return !document.querySelector('#reviewBox').hidden && !document.querySelector('#mark').disabled &&
          document.querySelector('#reviewTitle').textContent==='核分 '+s && !v.seeking && v.readyState>=2
      },title)
      await page.locator('video').evaluate(v=>v.pause())
    }
    const check=async (a,b,...choices)=>{
      assert.deepEqual(await Promise.all(['home','away'].map(id=>$(id).textContent())),[String(a),String(b)])
      assert.deepEqual(await page.locator('.game select:not(.server)').evaluateAll(
        items=>items.map(el=>el.value).reverse()),choices)
    }
    const seek=async time=>{
      await page.locator('video').evaluate((v,t)=>{v.pause();v.currentTime=t},time)
      await page.waitForFunction(()=>!document.querySelector('video').seeking && document.querySelector('video').readyState>=2)
    }
    const save=async name=>{
      const file=path.join(dir,name)
      const output=page.waitForEvent('download')
      await click(name.endsWith('.txt')?'export':'save')
      await (await output).saveAs(file)
      if (await $('confirmSave').isVisible()) await click('confirmSave')
      return file
    }
    const book=f=>JSON.parse(fs.readFileSync(f,'utf8')).book
    const spans=[[0,19500],[19500,40000]]
    await open('pause')
    await click('fullScan');await step('1 / 2')
    const stale=await $('joinRally').elementHandle()
    await click('pending');await step('2 / 2')
    await stale.evaluate(b=>b.onclick())
    await check(0,0)
    await click('pending')
    assert.equal(await page.locator('#gapRows button').count(),2)
    const skipped=await save('skipped.json')
    assert.deepEqual(book(skipped).ops,[])
    assert.deepEqual(book(skipped).scanRanges,spans)
    await open('pause',skipped)
    assert.equal(await page.locator('#gapRows button').count(),2)
    await click('fullScan');await step('1 / 2')
    await click('joinRally');await step('1 / 1')
    await check(0,0,'pending')
    await click('exitReview');await click('undo');await check(0,0)
    assert.equal(await page.locator('#gapRows button').count(),2)
    await click('redo');await check(0,0,'pending')
    await click('fullScan');await step('1 / 1');await click('A')
    await check(1,0,'A')
    assert(await $('gapList').isHidden())
    const merged=await save('merged.json')
    assert.deepEqual(book(merged).scanRanges,spans)
    await open('pause',merged)
    await check(1,0,'A')
    await click('fullScan')
    await page.waitForFunction(()=>document.querySelector('#fullResult').textContent.includes('没有新的待核片段'))
    await check(1,0,'A')

    await open('pause')
    await page.setViewportSize({width:375,height:780})
    await click('fullScan');await step('1 / 2')
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    await click('A');await step('2 / 2')
    await click('exitReview')
    await check(1,0,'A')
    const first=await save('first.json')
    await open('pause',first)
    assert.equal(await page.locator('#gapRows button').count(),1)
    await click('fullScan');await step('1 / 1')
    assert.equal(await $('joinRally').count(),0)
    await click('B');await check(1,1,'A','B')
    const both=await save('both.json')
    assert.deepEqual(book(both).ops.map(o=>[o.action.entry.start,o.action.entry.end]),spans)
    const report=fs.readFileSync(await save('both.txt'),'utf8')
    assert(!report.includes('未核片段') && report.includes('本局共 2 条记录，计分 2 条'))

    // An old mark spanning the new boundary must not hide either margin.
    await open('pause')
    await seek(17.5);await click('mark');await seek(21.5);await click('A')
    await click('fullScan')
    await page.waitForFunction(()=>document.querySelector('#fullResult').textContent.includes('长段空档 2 段'))
    const across=await save('across.json')
    await open('pause',across)
    await check(1,0,'A')
    assert.deepEqual(book(across).scanRanges,spans)
    const gaps=fs.readFileSync(await save('across.txt'),'utf8')
    assert.equal(gaps.match(/长段空档，未核对/g)?.length,2)
    assert.equal(await page.locator('#gapRows button').count(),2)
    await open('pause')
    for (const [a,b] of [[0,13],[26,40]]) {
      await seek(a);await click('mark');await seek(b);await click('A')
    }
    await check(2,0,'A','A')
    await click('fullScan')
    await page.waitForFunction(()=>document.querySelector('#fullResult').textContent.includes('长段空档 1 段'))
    const streak=await save('streak.json')
    await open('pause',streak)
    await check(2,0,'A','A')
    assert.match(await $('metrics').textContent(),/最多连得1 分/)
    assert.equal(await page.locator('#gapRows button').count(),1)
    assert.match(await $('gapRows').textContent(),/00:13.*00:26/)
    const text=fs.readFileSync(await save('streak.txt'),'utf8')
    assert.match(text,/长段空档，未核对.*00:13.*00:26/)
    console.log('PASS 13 s continuous unreviewed across two candidates breaks streak after reopen')
    console.log('PASS skip, join, undo/redo, old mark, partial, reopen, rescan, report and narrow screen')
    assert.deepEqual(errors,[])
    console.log('PASS protected boundaries and sideline controls')
  } finally {await browser.close()}
}
test().catch(e=>{console.error(e);process.exitCode=1})
