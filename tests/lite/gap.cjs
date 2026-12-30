// TEST-281. Use the full decoder on silent footage, with the same two
// three-second bursts separated by different kinds of low activity.
'use strict'
const {chromium}=require('playwright')
const path=require('node:path')
const assert=require('node:assert/strict')
const {sample}=require('./gap_fixture.cjs')
async function run() {
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page=await browser.newPage({offline:true,serviceWorkers:'block'})
    const errors=[]
    page.on('pageerror',e=>errors.push(e.message))
    await page.route('**/*',route=>{errors.push('external');return route.abort()})
    await page.addScriptTag({path:path.resolve(__dirname,'../../components/rl_lite/motion.js')})
    const cases={}
    for (const kind of ['slow','mirror','still','turn','away','halt','switch','cut','light','long','repeat','seam']) {
      const data=sample(kind).toString('base64')
      const item=await page.evaluate(async ({kind,data})=>{
        const url=URL.createObjectURL(new Blob([Uint8Array.from(atob(data),c=>c.charCodeAt(0))],{type:'video/mp4'}))
        const {scanAll,reviewQueue,canJoin}=RallyMotion
        try {
          const found=await scanAll(url,{endMs:kind==='seam'?128000:14000})
          const raw=found.map(r=>[r.start,r.end])
          const queue=reviewQueue(found,[])
          const result={raw,review:queue.map(r=>[r.start,r.end]),manual:!!canJoin?.(queue[0],queue[1]),
            replay:!!found[1]?.repeatOf}
          if (kind==='slow' || kind==='still') {
            const row=(start,end,choice='A',id=1)=>({start,end,choice,id,note:'保留'})
            const check=(...rows)=>{
              const q=reviewQueue(found,rows)
              return [q.map(r=>r.id||[r.start,r.end]),!!canJoin?.(q[0],q[1])]
            }
            result.protected=[check(row(2000,3500)),check(row(8500,11000)),check(row(5700,6000,'let')),
              check(row(5700,6000,'pending')),check(row(1600,6000,'pending'),row(6000,10600,'pending',2)),
              check(row(10600,11000,'replay'))]
          }
          return result
        } finally { URL.revokeObjectURL(url) }
      },{kind,data})
      cases[kind]=item
      console.log(kind,JSON.stringify(item))
    }
    const left=[1600,5600],right=[6600,10600],both=[1600,10600]
    for (const [kind,item] of Object.entries(cases)) {
      const moving=['slow','mirror'].includes(kind)
      assert.equal(item.raw.length,2,kind)
      assert.deepEqual(item.review,moving?[both]:item.raw,kind)
      assert.equal(item.manual,['still','turn','away','halt','switch'].includes(kind),kind)
      if (item.protected) {
        assert.deepEqual(item.protected,[[[right],false],[[left],false],[[left,right],false],
          [[left,1,right],false],[[1,2],false],[moving?[both]:[left,right],!moving]],kind)
      }
    }
    assert(cases.repeat.replay)
    assert.deepEqual(errors,[])
  } finally { await browser.close() }
}
run().catch(e=>{console.error(e);process.exitCode=1})
