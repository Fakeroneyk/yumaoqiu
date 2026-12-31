// EXP-029. Compare the public full-scan queue with the signed development run.
'use strict'
const path=require('node:path')
const fs=require('node:fs')
const assert=require('node:assert/strict')
const {createHash}=require('node:crypto')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const {inputs}=require('../exp028/profile.cjs')
const root=path.resolve(__dirname,'../..')
const lab=path.join(root,'.local')
const hash=file=>createHash('sha256').update(fs.readFileSync(file)).digest('hex')
const version='3a06917442ea4fc6a307b6b0afda0a35692e8b6bdae51f1c22faca72490e843b'
const pack=path.join(root,'out/lite',version.slice(0,12),'羽迹简版.html')
const read=f=>JSON.parse(fs.readFileSync(f))
const control=path.join(lab,'293-verify-IqYZHL')

function check(before,now) {
  assert.equal(now.endMs,before.endMs)
  const divisions=[]
  let j=0
  for (const old of before.rows) {
    let cursor=old.start
    while (cursor<old.end) {
      const row=now.rows[j++]
      assert(row && row.start===cursor && row.end>cursor && row.end<=old.end)
      assert.equal(row.walk,old.walk)
      assert.equal(row.repeat,old.repeat)
      cursor=row.end
      if (cursor!==old.end) {
        assert(old.end-old.start>30000 && !row.walk && !row.repeat && row.link)
        divisions.push(cursor)
      }
    }
  }
  assert.equal(now.rows.length,j)
  return divisions
}

async function run() {
  assert(process.argv.length<=3)
  const batch=process.argv[2]
  assert.equal(fs.realpathSync.native(lab),lab)
  assert.equal(hash(pack),version)
  const clips=inputs(lab,batch)
  if (batch) {
    const index=path.join(control,'index.json')
    assert.equal(hash(index),'af91dc8cdb3e7ee66c4fa6c50f16bb69c17a8e3ada053172d7af3ece32c6936e')
    const old=read(index)
    assert(old.batch===batch && old.scope==='development-only' && old.results.length===clips.length)
    for (const [i,c] of clips.entries()) {
      const item=old.results[i], file=path.join(control,c.id+'.json')
      assert(c.id===item.id && c.digest===item.source && hash(file)===item.result)
      c.before=read(file)
    }
  }
  const dir=fs.mkdtempSync(path.join(lab,'297-verify-'))
  const results=[], script=hash(__filename)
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
      const p=await ctx.newPage()
      p.on('pageerror',()=>{errors++})
      p.setDefaultTimeout(100000)
      await p.goto(pathToFileURL(pack).href)
      await p.locator('#videoFile').setInputFiles(clip.file ??
        {name:clip.id+'.mp4',mimeType:'video/mp4',buffer:clip.buffer})
      await p.waitForFunction(()=>document.querySelector('video')?.readyState>=2 && !document.querySelector('#fullScan').disabled)
      const now=await p.locator('video').evaluate(async v=>{
        v.pause()
        const endMs=Math.floor(v.duration*1000)
        if (!v.currentSrc.startsWith('blob:') || endMs<=0 || endMs>61000) throw Error('input')
        const t=performance.now()
        const found=await RallyMotion.scanAll(v.currentSrc,{endMs})
        const q=RallyMotion.reviewQueue(found,[])
        const rows=q.map((r,i)=>({start:r.start,end:r.end,walk:!!r.walk,repeat:!!r.repeatOf,
          hint:r.splitAt??null,link:RallyMotion.canJoin(r,q[i+1])}))
        return {endMs,rows,raw:found.length,ms:Math.round(performance.now()-t)}
      })
      const normal=now.rows.filter(r=>!r.walk)
      if (clip.file) now.divisions=check(clip.before,now)
      else assert.equal(normal.length,clip.id==='short'?3:1)
      // Drive the page independently. Inspect the offered actions and skip
      // every candidate. No score, download, edit or manual label is made.
      await p.locator('#fullScan').click()
      for (const [i,r] of normal.entries()) {
        await p.waitForFunction(title=>{
          const v=document.querySelector('video')
          return !document.querySelector('#reviewBox').hidden && v.readyState>=2 && !v.seeking &&
            document.querySelector('#reviewTitle').textContent===title && !document.querySelector('#pending').disabled
        },'核分 '+(i+1)+' / '+normal.length)
        assert.equal(await p.locator('#joinRally').count(),Number(r.link))
        assert.equal(await p.locator('#lookBreak').count(),Number(r.hint!==null))
        await p.locator('#pending').click()
      }
      await p.locator('#reviewBox').waitFor({state:'hidden'})
      assert(await p.evaluate(()=>['home','away'].every(id=>document.getElementById(id).textContent==='0') &&
        !document.querySelector('#rows .game,#state.dirty,#status.error')))
      assert.equal(await p.locator('#gapRows button').count(),normal.length)
      await p.close()
      assert(!errors && !external)
      if (clip.file) assert.equal(hash(clip.file),clip.digest)
      const file=path.join(dir,clip.id+'.json')
      fs.writeFileSync(file,JSON.stringify(now),{flag:'wx'})
      results.push({id:clip.id,source:clip.digest,result:hash(file)})
    }
    assert.equal(hash(pack),version)
    assert.equal(hash(__filename),script)
    const info={scope:batch?'development-only':'synthetic',batch,script,version,
      browser:browser.version(),results,external,errors}
    fs.writeFileSync(path.join(dir,'index.json'),JSON.stringify(info),{flag:'wx'})
    console.log('PASS offline',path.basename(dir),results.length)
  } finally {await browser.close()}
}
run().catch(e=>{console.error('rejected',e.name,e.code??'',e.stack?.match(/verify\.cjs:\d+/)?.[0]??'');process.exitCode=1})
