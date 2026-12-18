'use strict'
const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const { pathToFileURL } = require('node:url')
const fs = require('node:fs')
const path = require('node:path')

async function run(){
 const root=path.resolve(__dirname,'..')
 const file=path.resolve(process.argv[2]||path.join(root,'out/v1.1/羽迹-v1.1-技术设计.html'))
 const url=pathToFileURL(file).href
 const keys=fs.readFileSync(path.join(root,'design/requirements.tsv'),'utf8').trim().split(/\r?\n/).slice(1).map(r=>r.split('\t')[0])
 const session=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking','--disable-component-update','--disable-sync']})
 const errors=[],attempts=[]
 try{
   const ctx=await session.newContext({offline:true,serviceWorkers:'block'})
   await ctx.route(/^https?:/i,r=>{attempts.push(r.request().url());return r.abort()})
   const p=await ctx.newPage()
   p.setDefaultTimeout(5000)
   p.on('pageerror',e=>errors.push(e.message))
   const open=async key=>{
     await p.goto(url+'#'+key)
     await p.locator('#'+key).waitFor({state:'visible'})
     await p.evaluate(()=>document.fonts.ready)
   }
   await open('overview')
   const sections=await p.locator('main section[id]').evaluateAll(s=>s.map(e=>e.id))
   assert.equal(sections.length,10)
   for(const [width,height] of [[1366,900],[390,844]]){
     await p.setViewportSize({width,height})
     for (const hash of sections){
       await open(hash)
       const state=await p.evaluate(()=>{
         const issues=Array.from(document.querySelectorAll('main td,main p,main pre,main h3,main .flow>div')).filter(el=>
          el.clientWidth>0&&el.scrollWidth>el.clientWidth+2).map(e=>e.textContent.trim().slice(0,28))
         return [document.documentElement.scrollWidth-window.innerWidth,issues]
       })
       assert.ok(state[0]<=2,hash+' page overflow '+width+': '+state[0])
       assert.deepEqual(state[1],[],hash+' contents overflow '+width+' '+state[1].join(','))
     }
     for (const key of keys){
       await open('contracts')
       await p.locator('#contracts table a[href="#'+key+'"]').click()
       await p.locator('#accept tr#'+key).waitFor({state:'visible'})
       assert.equal(new URL(p.url()).hash,'#'+key)
     }
     console.log('PASS',width,'10 chapters and 16 command links')
   }
   await p.emulateMedia({media:'print'})
   assert.equal(await p.locator('main section:visible').count(),10)
   assert.deepEqual(errors,[])
   assert.deepEqual(attempts,[])
   console.log('PASS print sections, no page error or external request')
 } finally {await session.close()}
}
run().catch(e=>{console.error(e.message);process.exitCode=1})
