// EXP-029. Sum the existing compact motion features on the local machine.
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
const version='de4936a4ab02de8c82ca44de789d1b9024279795e069c0721c9b36cfccd6a290'
const pack=path.join(root,'out/lite',version.slice(0,12),'羽迹简版.html')

async function run() {
  assert(process.argv.length<=3)
  const batch=process.argv[2]
  assert.equal(fs.realpathSync.native(lab),lab)
  assert.equal(hash(pack),version)
  const clips=inputs(lab,batch)
  const dir=fs.mkdtempSync(path.join(lab,'297-profile-'))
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
      const p=await ctx.newPage()
      p.on('pageerror',()=>{errors++})
      p.setDefaultTimeout(100000)
      await p.goto(pathToFileURL(pack).href)
      await p.locator('#videoFile').setInputFiles(clip.file ??
        {name:clip.id+'.mp4',mimeType:'video/mp4',buffer:clip.buffer})
      await p.waitForFunction(()=>document.querySelector('video')?.readyState>=2 && !document.querySelector('#fullScan').disabled)
      const result=await p.locator('video').evaluate(async v=>{
        v.pause()
        const endMs=Math.floor(v.duration*1000)
        if (!v.currentSrc.startsWith('blob:') || endMs<=0 || endMs>61000) throw Error('input')
        const {trace}=await RallyMotion.scanWindow(v.currentSrc,{endMs,fixedGrid:true},true)
        return trace.map(s=>{
          // Left/right sidelines, outer rows, upper and lower court, middle row.
          const zones=[0,0,0,0,0,0]
          if (s.grid) for (let y=0;y<9;y++) for(let x=0;x<16;x++) {
            const i=(y*16+x)*2
            const region=x<3?0:x>=13?1:y===0||y===8?2:y<4?3:y>4?4:5
            zones[region]+=s.grid[i]+s.grid[i+1]
          }
          return [s.time,Math.round(s.amount*5184),s.stable,...zones]
        })
      })
      await p.close()
      assert(!errors && !external)
      if (clip.file) assert.equal(hash(clip.file),clip.digest)
      assert(result.every(([t,n,ok,...zones],i)=>t===(i+1)*500 && typeof ok==='boolean' &&
        zones.reduce((a,b)=>a+b,0)===(n>=32&&n<1296?n:0)))
      const file=path.join(dir,clip.id+'.json')
      fs.writeFileSync(file,JSON.stringify(result),{flag:'wx'})
      results.push({id:clip.id,source:clip.digest,result:hash(file)})
    }
    assert.equal(hash(pack),version)
    const info={scope:batch?'development-only':'synthetic',batch,script:hash(__filename),version,
      browser:browser.version(),results,external,errors}
    fs.writeFileSync(path.join(dir,'index.json'),JSON.stringify(info),{flag:'wx'})
    console.log('PASS offline',path.basename(dir),results.length)
  } finally {await browser.close()}
}
run().catch(e=>{console.error('rejected',e.name,e.code??'');process.exitCode=1})
