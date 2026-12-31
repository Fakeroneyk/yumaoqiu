// EXP-027. Offline browser on anonymized clips, no scores or training labels.
'use strict'
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const {createHash} = require('node:crypto')
const {pathToFileURL} = require('node:url')
const {chromium} = require('playwright')
const {measure} = require('./metrics.cjs')
const root = path.resolve(__dirname,'../..')
const sha = buffer=>createHash('sha256').update(buffer).digest('hex')
const hash = f=>sha(fs.readFileSync(f))
// Keep the original EXP-027 control available after changing the sampler.
const fixed = process.argv.at(-1)==='--fixed'
const expected = fixed ? '46fb7743feb1801e71870ea47e265f66ed8e1a716708427781b4e7bfb4cffa13'
  : 'ccb64642650eff0f37611122dab0ffbf8eb354a87dedf50fd2316f4fde88917e'
const pack = path.join(root,'out/lite',expected.slice(0,12),'羽迹简版.html')
const load = file=>JSON.parse(fs.readFileSync(file,'utf8'))

function local(parent, name, file=false) {
  const item=path.join(parent,name)
  const s=fs.lstatSync(item)
  assert(!s.isSymbolicLink() && (file ? s.isFile() : s.isDirectory()))
  assert.equal(path.dirname(fs.realpathSync.native(item)),fs.realpathSync.native(parent))
  return item
}

function inputs(batch) {
  if (!batch) {
    const sample=require('../../tests/lite/full_fixture.cjs').sample
    return ['short','multi'].map(id=>({id,buffer:sample(id)}))
  }
  assert(/^run-[a-z0-9_]{8}$/.test(batch))
  const base=local(local(local(root,'.local'),'289-clips'),batch)
  const info=load(local(base,'samples.json',true))
  assert.equal(info.scope,'development-only')
  assert.equal(info.script,hash(path.join(__dirname,'prepare.py')))
  assert.deepEqual(info.samples.map(s=>s.id),['V01','V02','V03','V04','V05','V06'])
  return info.samples.map(s=>{
    const file=local(base,s.id+'.mp4',true)
    assert([3596,3597].includes(s.frames) && s.delta_us>=0 && s.delta_us<=2)
    assert.equal(fs.statSync(file).size,s.bytes)
    assert.equal(hash(file),s.digest)
    return {...s,file}
  })
}

function checkReview(ui, expectedCount) {
  assert(ui.complete && ui.clean && Number.isSafeInteger(ui.total) && ui.total>=0,
    'incomplete review')
  assert.equal(ui.total, expectedCount, 'review count differs from scan')
}

async function run(page, clip) {
  await page.goto(pathToFileURL(pack).href)
  await page.locator('#videoFile').setInputFiles(clip.file ??
    {name:clip.id+'.mp4',mimeType:'video/mp4',buffer:clip.buffer})
  await page.waitForFunction(()=>document.querySelector('video')?.readyState>=2 &&
    !document.querySelector('#fullScan').hidden && !document.querySelector('#fullScan').disabled)
  const result=await page.evaluate(async()=>{
    const v=document.querySelector('video')
    v.pause()
    const endMs=Math.floor(v.duration*1000)
    if (!v.currentSrc.startsWith('blob:')) throw Error('local media required')
    async function scan(startMs,limit=endMs) {
      const before=performance.now()
      const found=await RallyMotion.scanAll(v.currentSrc,{startMs,endMs:limit})
      // Keep the actual objects until the production queue has applied joins.
      const queue=RallyMotion.reviewQueue(found,[])
      return {ms:Math.round(performance.now()-before),raw:found.length,
        joins:queue.filter((r,i)=>RallyMotion.canJoin(r,queue[i+1])).length,
        rows:queue.map(r=>({start:r.start,end:r.end,walk:!!r.walk,repeat:!!r.repeatOf}))}
    }
    const first=await scan(0)
    const shifted=await scan(250)
    const again=await scan(0)
    if (endMs===18000 && (await scan(0,1000)).rows.length!==0) throw Error('quiet control')
    return {endMs,first,shifted,again}
  })
  const {endMs,first,shifted,again}=result
  if (clip.file) assert(Math.abs(endMs-60000)<=20)
  const stats=measure(first.rows,shifted.rows,endMs)
  const repeated=measure(first.rows,again.rows,endMs,0)
  const equal=first.raw===again.raw && first.joins===again.joins &&
    JSON.stringify(first.rows)===JSON.stringify(again.rows)
  // Also exercise the normal button and read back the unedited queue on screen.
  await page.locator('#fullScan').click()
  await page.waitForFunction(()=>!document.querySelector('#reviewBox').hidden ||
    (!document.querySelector('#fullResult').hidden &&
     !document.querySelector('#fullScan').textContent.includes('取消')))
  const ui=await page.evaluate(()=>{
    const el=id=>document.getElementById(id)
    const empty=el('reviewBox').hidden
    const total=empty ? 0 : Number(el('reviewTitle').textContent.split('/').at(-1))
    const complete=!el('status').classList.contains('error') &&
      (empty ? el('fullResult').textContent.startsWith('已查到片尾') : total>0)
    if (!el('reviewBox').hidden) el('exitReview').click()
    return {total,complete,clean:el('home').textContent==='0' && el('away').textContent==='0' &&
        !el('rows').querySelector('.game')}
  })
  checkReview(ui,stats.a.count)
  const report={id:clip.id, ...result, stats, repeated, equal, ui}
  if (!clip.file) {
    const centers=clip.id==='short' ? [3000,9000,15000] : [3000,120000,139000,243000]
    for (const {rows} of [first,shifted,again]) {
      assert.equal(rows.length,centers.length)
      assert(rows.every((r,i)=>r.start<centers[i] && r.end>centers[i] && !r.walk && !r.repeat))
    }
    assert(equal && ui.total===centers.length)
    if (fixed) assert.deepEqual(shifted.rows,first.rows)
  }
  return report
}

async function main() {
  const args=process.argv.slice(2)
  if (fixed) args.pop()
  assert(args.length<=1 && args[0]!=='')
  const batch=args[0]
  if (!batch) {
    const ok={total:0,complete:true,clean:true}
    checkReview(ok,0)
    for (const bad of [{complete:false},{total:1},{clean:false},{total:NaN}]) {
      assert.throws(()=>checkReview({...ok,...bad},0))
    }
  }
  const clips=inputs(batch)
  const script=hash(__filename), metrics=hash(path.join(__dirname,'metrics.cjs'))
  assert.equal(hash(pack),expected)
  const lab=local(root,'.local')
  const dir=fs.mkdtempSync(path.join(lab,'289-scan-'))
  console.log('results',path.basename(dir))
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const ctx=await browser.newContext({offline:true,serviceWorkers:'block',acceptDownloads:false})
    let external=0,errors=0
    await ctx.route('**/*',route=>{
      if (['file:','blob:','data:'].includes(new URL(route.request().url()).protocol)) return route.continue()
      external++
      return route.abort()
    })
    for (const clip of clips) {
      const p=await ctx.newPage()
      p.on('pageerror',()=>{errors++})
      p.setDefaultTimeout(100000)
      const data=await run(p,clip)
      await p.close()
      assert(!errors && !external)
      if (clip.file) assert.equal(hash(clip.file),clip.digest)
      fs.writeFileSync(path.join(dir,clip.id+'.json'),JSON.stringify(data),{flag:'wx'})
      console.log(clip.id, data.stats.a.count, data.stats.b.count, data.ui.total, data.equal)
    }
    assert.equal(hash(pack),expected)
    assert.equal(hash(__filename),script)
    assert.equal(hash(path.join(__dirname,'metrics.cjs')),metrics)
    const info={scope:batch?'development-only':'synthetic', batch, browser:browser.version(),
      external,errors,pack:expected,script,metrics,
      clips:clips.map(c=>({id:c.id,source:c.digest??sha(c.buffer),result:hash(path.join(dir,c.id+'.json'))}))}
    fs.writeFileSync(path.join(dir,'index.json'),JSON.stringify(info,null,2),{flag:'wx'})
    console.log('PASS offline',clips.length,'no scores')
  } finally {await browser.close()}
}

main().catch(e=>{
  // Do not include local paths, source filenames or media data in the console.
  console.error(e.name,e.code??'',String(e.message).split('\n')[0].replace(/([A-Z]:[\\/]|file:).*/i,'[local]'))
  process.exitCode=1
})
