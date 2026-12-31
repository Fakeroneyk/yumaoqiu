// EXP-028. Compare the unchanged queue and exercise the visible preview button.
// Both scans use the pinned local page. Skip every row without recording a choice.
'use strict'
const fs=require('node:fs')
const path=require('node:path')
const assert=require('node:assert/strict')
const {createHash}=require('node:crypto')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const {inputs}=require('./profile.cjs')
const root=path.resolve(__dirname,'../..')
const hash=file=>createHash('sha256').update(fs.readFileSync(file)).digest('hex')
const version='4572e9d0f323cc5cf2d67a2aa9b5fecd6767f903aa4081772174f4c217fa990a'
const pack=path.join(root,'out/lite',version.slice(0,12),'羽迹简版.html')
const lab=path.join(root,'.local')
const load=file=>JSON.parse(fs.readFileSync(file))
const profile=path.join(__dirname,'profile.cjs')

async function verify(p,clip) {
  await p.goto(pathToFileURL(pack).href)
  await p.locator('#videoFile').setInputFiles(clip.file ??
    {name:clip.id+'.mp4',mimeType:'video/mp4',buffer:clip.buffer})
  await p.waitForFunction(()=>document.querySelector('video')?.readyState>=2 &&
    !document.querySelector('#fullScan').disabled)
  const result=await p.locator('video').evaluate(async v=>{
    v.pause()
    const endMs=Math.floor(v.duration*1000)
    if (!v.currentSrc.startsWith('blob:')) throw Error('local clip')
    const t=performance.now()
    const found=await RallyMotion.scanAll(v.currentSrc,{endMs})
    const queue=RallyMotion.reviewQueue(found,[])
    return {endMs,ms:Math.round(performance.now()-t),raw:found.length,
      joins:queue.filter((r,i)=>RallyMotion.canJoin(r,queue[i+1])).length,
      rows:queue.map(r=>({start:r.start,end:r.end,walk:!!r.walk,repeat:!!r.repeatOf})),
      hints:queue.filter(r=>!r.walk).map(r=>r.splitAt??null)}
  })
  const rows=result.rows.filter(r=>!r.walk)
  if (clip.file) {
    const old=load(clip.control)
    assert.equal(old.endMs,result.endMs)
    for (const key of ['raw','joins','rows']) assert.deepEqual(result[key],old.first[key])
  } else {
    assert.equal(rows.length,clip.id==='short'?3:1)
    assert(result.hints.every(t=>t===null))
  }
  await p.locator('#fullScan').click()
  const seen=[]
  for (const [i,row] of rows.entries()) {
    await p.waitForFunction(title=>{
      const v=document.querySelector('video')
      return !document.querySelector('#reviewBox').hidden &&
        document.querySelector('#reviewTitle').textContent===title &&
        !document.querySelector('#pending').disabled && v.readyState>=2 && !v.seeking
    },'核分 '+(i+1)+' / '+rows.length)
    const t=result.hints[i]
    const button=p.locator('#lookBreak')
    assert.equal(await button.count(),t===null?0:1)
    if (t!==null) {
      assert(!row.repeat && row.end-row.start>30000 && Number.isSafeInteger(t) &&
        row.start+500<=t && t<=row.end-500)
      await button.click()
      await p.waitForFunction(t=>{
        const v=document.querySelector('video')
        return v.paused && !v.seeking && v.readyState>=2 && Math.abs(v.currentTime*1000-t)<1 &&
          !document.querySelector('#pending').disabled
      },t)
      seen.push(i)
    }
    await p.locator('#pending').click()
  }
  await p.locator('#reviewBox').waitFor({state:'hidden'})
  const clean=await p.evaluate(()=>['home','away'].every(id=>document.getElementById(id).textContent==='0') &&
    !document.querySelector('#rows .game,#lookBreak,#state.dirty,#status.error'))
  assert(clean && rows.length>0)
  return {...result,seen,clean}
}

async function main() {
  assert(process.argv.length<=3)
  assert.equal(fs.realpathSync.native(lab),lab)
  const batch=process.argv[2], clips=inputs(lab,batch)
  const script=hash(__filename), source=hash(profile)
  assert.equal(hash(pack),version)
  if (batch) {
    const control=path.join(lab,'289-scan-qunAeb')
    const index=path.join(control,'index.json')
    assert.equal(hash(index),'7f0e25800b8103e08ea6db4dbe21d0324e23906a8a45bd2c213d1fee7479b942')
    const baseline=load(index)
    for (const [i,clip] of clips.entries()) {
      const prev=baseline.clips[i]
      assert(prev.id===clip.id && prev.source===clip.digest)
      clip.control=path.join(control,clip.id+'.json')
      assert.equal(hash(clip.control),prev.result)
    }
  }
  const dir=fs.mkdtempSync(path.join(lab,'293-verify-'))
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
      const data=await verify(page,clip)
      await page.close()
      assert(!errors && !external)
      if (clip.file) assert.equal(hash(clip.file),clip.digest)
      const out=path.join(dir,clip.id+'.json')
      fs.writeFileSync(out,JSON.stringify(data),{flag:'wx'})
      results.push({id:clip.id,result:hash(out),source:clip.digest})
    }
    assert.equal(hash(pack),version)
    assert.equal(hash(__filename),script)
    assert.equal(hash(profile),source)
    const info={scope:batch?'development-only':'synthetic',batch,script,source,version,results,
      browser:browser.version(),errors,external}
    fs.writeFileSync(path.join(dir,'index.json'),JSON.stringify(info),{flag:'wx'})
    console.log('PASS offline',path.basename(dir),results.length)
  } finally {await browser.close()}
}

main().catch(e=>{
  console.error('verification rejected',e.name,e.code??'')
  process.exitCode=1
})
