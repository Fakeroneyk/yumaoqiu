// TEST-327. Paired measurements from one paused source image, before and
// after a single extra crop. No frame, coordinates or per-file data saved.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const {inputs}=require('../../experiments/exp028/profile.cjs')
const {observe}=require('./paused.cjs')

async function sample({second,app}) {
  const $=id=>document.getElementById(id), v=$('video'), c=$('overlay')
  const {videoWidth:w,videoHeight:h}=v, aspect=w/h
  const wait=async f=>{
    const t=performance.now()
    while(!f()) {
      if(performance.now()-t>9000) throw Error('timeout')
      await new Promise(requestAnimationFrame)
    }
  }
  const before=c.dataset.poseFrames
  v.currentTime=second
  await wait(()=>v.paused && !v.seeking && +c.dataset.poseFrames>+before &&
    Math.abs(+c.dataset.poseMs-1000*second)<60)
  await window.scanReady
  const ms=+c.dataset.poseMs
  let seq=1
  async function scan(crop,search) {
    const frame=await createImageBitmap(v)
    return new Promise((resolve,reject)=>{
      window.scanner.onmessage=({data})=>data.failed?reject(Error('worker')):resolve(data)
      window.scanner.postMessage({frame,ms,epoch:seq++,crop,search},[frame])
    })
  }
  const describe=a=>RallyFocus.describe(a,aspect)
  const wide=describe(window.latest.poses)
  const unique=(list,p)=>RallyFocus.pick(list,{x:p.x,y:p.y},aspect).player===p
  const cases=wide.filter(p=>unique(wide,p)).map(p=>({p,all:wide,kind:'wide'}))
  // Probe a fixed grid for targets not returned in the wide frame. Confirm
  // selection with the same search as a real tap, not with the proposal.
  for(const x of [.25,.5,.75]) for(const y of [.35,.62]) {
    const crop={x:x-.23/aspect,y:y-.23,w:.46/aspect,h:.46}
    const tile=describe((await scan(crop)).zoom)
    for(const proposal of tile) {
      const {x,y}=proposal
      if(!unique(tile,proposal) || cases.some(({p})=>
        Math.hypot((p.x-x)*aspect,p.y-y)<Math.max(p.size,proposal.size))) continue
      const search={x,y,paused:true,ms}
      const result=await scan(RallyFocus.regions(search,aspect)[0],search)
      const all=RallyFocus.merge(describe(result.poses),describe(result.zoom),aspect)
      const p=RallyFocus.pick(all,search,aspect).player
      if(p && !RallyFocus.nearby(wide,p,aspect).length && unique(all,p))
        cases.push({p,all,kind:'local',point:{x,y}})
    }
  }
  const totals={}, durations=[]
  function count(k) { totals[k]=(totals[k]||0)+1 }
  function read(p,side) { return RallyForm.create().push(p.pose,ms,w,h,side).metrics }
  function missing(p,side) {
    const d=side==='left'?0:1, a=p.pose[11+d], b=p.pose[23+d]
    if([a,b].some(q=>q.visibility<.65 || q.presence<.65)) return 'core'
    if(Math.hypot((a.x-b.x)*w,(a.y-b.y)*h)<24) return 'scale'
    const seen=i=>RallyFocus.visible(p.pose[i]) && p.pose[i].visibility>=.65 &&
      (p.pose[i].presence===undefined || p.pose[i].presence>=.65)
    return ([13+d,15+d].every(seen) || [25+d,27+d].every(seen) ||
      [27,28].every(seen))?'geometry':'limbs'
  }
  async function verifyClick(point,side) {
    const old=+c.dataset.poseFrames
    v.currentTime=second
    await wait(()=>v.paused && !v.seeking && +c.dataset.poseFrames>old &&
      Math.abs(+c.dataset.poseMs-1000*second)<60 && $('badge').hidden)
    $('side').value=side
    $('side').dispatchEvent(new Event('change'))
    const rect=c.getBoundingClientRect(), k=Math.min(rect.width/w,rect.height/h)
    window.detailReplies=[]
    const t=performance.now()
    c.dispatchEvent(new MouseEvent('click',{bubbles:true,
      clientX:rect.left+rect.width/2+(point.x-.5)*w*k,clientY:rect.top+rect.height/2+(point.y-.5)*h*k}))
    await wait(()=>!c.hasAttribute('aria-busy') && !$('metrics').hasAttribute('aria-busy'))
    const replies=window.detailReplies
    if(!v.paused || $('events').childElementCount || replies.length>1) throw Error('history')
    if($('badge').hidden) {count('unselected');return}
    const data=window.latest
    const candidates=RallyFocus.merge(describe(data.poses),describe(data.zoom),aspect)
    const a=RallyFocus.pick(candidates,point,aspect).player
    if(!a) throw Error('unconfirmed target')
    const base=read(a,side)
    const values=Array.from($('metrics').querySelectorAll('b'),b=>b.textContent).filter(s=>s!=='—')
    const same=rows=>rows.length===values.length && rows.every((n,i)=>n.value===values[i])
    count('selected')
    if(base.length) {
      if(replies.length || !same(base) || c.dataset.refined==='true') throw Error('changed base')
      count('existing')
      return
    }
    count('empty')
    if(replies.length!==1 || replies[0].ms!==data.ms || replies[0].failed) throw Error('retry')
    durations.push(Math.round(performance.now()-t))
    if(!values.length) {
      if(c.dataset.refined==='true' || !$('note').textContent) throw Error('empty')
      return
    }
    const zoom=describe(replies[0].zoom)
    if(c.dataset.refined!=='true' || !$('badge').textContent.includes('局部') ||
      !zoom.some(q=>same(read(q,side)) && Math.hypot((q.x-a.x)*aspect,q.y-a.y)<=.28*Math.min(q.size,a.size)))
      throw Error('unverified detail')
    count('added')
    count('added_'+side)
  }
  for(const {p,all,kind,point} of cases) {
    count(kind)
    if(app) {
      for(const side of ['right','left']) await verifyClick(point||{x:p.x,y:p.y},side)
      continue
    }
    const H=Math.min(1,Math.max(.12,p.size*5.5)), W=Math.min(1,H/aspect)
    const crop={w:W,h:H,x:Math.max(0,Math.min(1-W,p.x-W/2)),
      y:Math.max(0,Math.min(1-H,p.y+p.size*.4-H/2))}
    const t=performance.now()
    const zoom=describe((await scan(crop)).zoom)
    durations.push(Math.round(performance.now()-t))
    const near=RallyFocus.nearby(zoom,p,aspect)
    const q=near.length===1?near[0].player:null
    const pair=q?RallyFocus.merge([p],[q],aspect):[]
    const one=q && pair.length===1 && !pair[0].conflict &&
      RallyFocus.nearby(all,p,aspect).length===1 && RallyFocus.nearby(all,q,aspect).length===1 &&
      unique(zoom,q)
    if(!one) count(q?'reject':'notUnique')
    for(const side of ['right','left']) {
      const base=read(p,side)
      count('base'+base.length)
      if(!base.length) count('empty_'+missing(p,side))
      if(base.length===3) continue
      if(!one) { count('unresolved'+base.length);continue }
      const extra=read(q,side)
      if(extra.length<=base.length) continue
      const agrees=base.every(m=>extra.some(n=>m.label===n.label &&
        Math.abs(parseInt(m.value)-parseInt(n.value))<=(m.value.endsWith('°')?10:.15*p.size*h)))
      if(!agrees) { count('changed'); continue }
      count('better'+base.length)
      count('better_'+kind)
      if(!base.length) count('recovered_'+missing(p,side))
      for(const n of extra) if(!base.some(m=>m.label===n.label)) count(n.label.includes('肘')?'elbow':n.label.includes('膝')?'knee':'feet')
    }
  }
  if(v.currentTime!==second || !v.paused) throw Error('not still')
  return {totals,durations}
}

async function run() {
  const app=process.argv[4]==='--app'
  assert.equal(process.argv.length,app?5:4)
  const lab=path.resolve(__dirname,'../../.local')
  assert.equal(require('node:fs').realpathSync.native(lab),lab)
  const clips=inputs(lab,process.argv[3]), url=pathToFileURL(path.resolve(process.argv[2])).href
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page=await browser.newPage({offline:true,serviceWorkers:'block',acceptDownloads:false})
    const totals={},times=[]
    let errors=0
    page.on('pageerror',()=>errors++)
    page.on('websocket',()=>errors++)
    await page.route('**/*',route=>{
      const u=route.request().url()
      if(u===url || /^(data|blob):/.test(u)) return route.continue()
      errors++
      return route.abort()
    })
    await page.addInitScript(observe)
    await page.goto(url)
    await page.waitForFunction(()=>document.querySelector('#poseState').dataset.state==='ready')
    for(const clip of clips) {
      await page.locator('#file').setInputFiles(clip.file)
      await page.waitForFunction(()=>document.querySelector('video').readyState>=2 &&
        +document.querySelector('#overlay').dataset.poseFrames>0)
      for(const second of [1.5,4.5,9.5,14.5,19.5,24.5,31.5,34.5,39.5,44.5,49.5,54.5]) {
        const row=await page.evaluate(sample,{second,app})
        for(const [k,v] of Object.entries(row.totals)) totals[k]=(totals[k]||0)+v
        times.push(...row.durations)
      }
    }
    times.sort((a,b)=>a-b)
    console.log(app?'actual taps':'paired',JSON.stringify(totals),'timed',times.length,
      'p50/95 ms',times[Math.floor(times.length*.5)],times[Math.floor(times.length*.95)],'errors',errors)
    assert.equal(errors,0)
    if(app) {
      assert.equal(times.length,totals.empty)
      assert.equal(totals.existing+totals.empty,totals.selected)
      assert(totals.existing && totals.added)
      return
    }
    assert.equal(times.length*2,[0,1,2,3].reduce((sum,k)=>sum+(totals['base'+k]||0),0))
    assert(times.length>0 && totals.base0>0)
  } finally { await browser.close() }
}
run().catch(e=>{console.error('paired check failed',e.name,e.code??'',
  e.stack?.match(/detail\.cjs:(\d+)/)?.[1],e.stack?.match(/at sample .*:(\d+):\d+\)/)?.[1]??'')
  process.exitCode=1})
