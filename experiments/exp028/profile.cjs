// EXP-028. Examine only numerical motion measurements of a single scan window.
// No image, grid, path or score is copied into the report.
'use strict'
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const {createHash} = require('node:crypto')
const {pathToFileURL} = require('node:url')
const {chromium} = require('playwright')
const root=path.resolve(__dirname,'../..')
const sha=data=>createHash('sha256').update(data).digest('hex')
const hash=file=>sha(fs.readFileSync(file))
const version='46fb7743feb1801e71870ea47e265f66ed8e1a716708427781b4e7bfb4cffa13'
const manifest='3759f1ab0a87b34f42534e1f49fab038e6b23b87c71498fd4d5c9b7516b1c47b'
const pack=path.join(root,'out/lite',version.slice(0,12),'羽迹简版.html')

function local(parent,name,file=false) {
  const item=path.join(parent,name)
  const s=fs.lstatSync(item)
  assert(!s.isSymbolicLink() && (file ? s.isFile() : s.isDirectory()))
  assert.equal(path.dirname(fs.realpathSync.native(item)),fs.realpathSync.native(parent))
  return item
}

function inputs(lab,batch) {
  if (batch===undefined) {
    const {sample}=require('../../tests/lite/full_fixture.cjs')
    return ['short','joined'].map(id=>({id,buffer:sample(id)}))
  }
  assert(/^run-[a-z0-9_]{8}$/.test(batch))
  const base=local(local(lab,'289-clips'),batch)
  const data=fs.readFileSync(local(base,'samples.json',true))
  assert.equal(sha(data),manifest)
  const info=JSON.parse(data)
  assert.equal(info.scope,'development-only')
  assert.equal(info.script,hash(path.join(__dirname,'../exp027/prepare.py')))
  assert.deepEqual(info.samples.map(s=>s.id),['V01','V02','V03','V04','V05','V06'])
  return info.samples.map(({id,bytes,digest})=>{
    const file=local(base,id+'.mp4',true)
    assert.equal(fs.statSync(file).size,bytes)
    assert.equal(hash(file),digest)
    return {id,file,digest}
  })
}

async function observe(page,clip) {
  await page.goto(pathToFileURL(pack).href)
  await page.locator('#videoFile').setInputFiles(clip.file ??
    {name:clip.id+'.mp4',mimeType:'video/mp4',buffer:clip.buffer})
  await page.waitForFunction(()=>document.querySelector('video')?.readyState>=2 &&
    !document.querySelector('#fullScan').disabled)
  return page.locator('video').evaluate(async video=>{
    video.pause()
    const endMs=Math.floor(video.duration*1000)
    if (!video.currentSrc.startsWith('blob:') || endMs<=0 || endMs>61000) throw Error('bad input')
    const start=performance.now()
    const {trace,limit}=await RallyMotion.scanWindow(video.currentSrc,{endMs,fixedGrid:true},true)
    const steps=trace.map(s=>{
      // The existing descriptor covers only differences in [0.006,0.25).
      // Leave the centre unknown when it is absent.
      let centre=null
      if (s.grid) {
        centre=0
        for (let y=1;y<8;y++) for (let x=3;x<13;x++) {
          const k=2*(16*y+x)
          centre+=s.grid[k]+s.grid[k+1]
        }
      }
      return [s.time,Math.round(s.amount*5184),centre,s.stable,s.x!=null]
    })
    return {endMs,limit,steps,ms:Math.round(performance.now()-start)}
  })
}

function check({endMs,limit,steps},id) {
  assert(Number.isSafeInteger(endMs) && limit===endMs)
  assert(id==='short' ? endMs===18000 : id==='joined' ? endMs===14000 : Math.abs(endMs-60000)<=20)
  assert.equal(steps.length,Math.ceil(endMs/500)-1)
  for (const [i,[t,n,c,stable,localised]] of steps.entries()) {
    assert.equal(t,(i+1)*500)
    assert(Number.isSafeInteger(n) && n>=0 && n<=5184)
    assert(n>=32 && n<1296 ? Number.isSafeInteger(c) && c>=0 && c<=n : c===null)
    assert(typeof stable==='boolean' && typeof localised==='boolean')
  }
  if (id==='short' || id==='joined') {
    assert(steps[0][1]<32)
    assert(steps.some(([t,n,c])=>t>=2500 && t<=4000 && n>=32 && c>0))
    assert(steps.at(-1)[1]<32)
  }
}

async function main() {
  const args=process.argv.slice(2)
  assert(args.length<=1)
  const batch=args[0], lab=local(root,'.local')
  const clips=inputs(lab,batch)
  const script=hash(__filename)
  assert.equal(hash(pack),version)
  const dir=fs.mkdtempSync(path.join(lab,'293-profile-'))
  const results=[]
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const ctx=await browser.newContext({offline:true,serviceWorkers:'block',acceptDownloads:false})
    let errors=0, external=0
    await ctx.route('**/*',route=>{
      const url=route.request().url()
      if (url===pathToFileURL(pack).href || /^(blob|data):/.test(url)) return route.continue()
      external++
      return route.abort()
    })
    for (const clip of clips) {
      const page=await ctx.newPage()
      page.on('pageerror',()=>{errors++})
      page.setDefaultTimeout(100000)
      const result=await observe(page,clip)
      await page.close()
      assert(!errors && !external)
      check(result,clip.id)
      if (clip.file) assert.equal(hash(clip.file),clip.digest)
      const out=path.join(dir,clip.id+'.json')
      fs.writeFileSync(out,JSON.stringify(result),{flag:'wx'})
      results.push({id:clip.id,source:clip.digest??sha(clip.buffer),result:hash(out)})
    }
    assert.equal(hash(pack),version)
    assert.equal(hash(__filename),script)
    const info={scope:batch?'development-only':'synthetic',batch,script,version,results,
      browser:browser.version(),errors,external}
    fs.writeFileSync(path.join(dir,'index.json'),JSON.stringify(info),{flag:'wx'})
    console.log('PASS offline',path.basename(dir),results.length)
  } finally {await browser.close()}
}

if (require.main===module) main().catch(e=>{
  console.error('profile rejected',e.name,e.code??'')
  process.exitCode=1
})
module.exports={check,inputs}
