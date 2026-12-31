// TEST-317. Compare manual selections with independently cropped views of the
// same verified development frames. This is a consistency check, not ground truth.
'use strict'
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const {inputs}=require('../../experiments/exp028/profile.cjs')

function observe() {
  const Native=Worker
  // A second inference worker gets copies of the model buffers before transfer.
  // No candidate is ever sent to the application.
  window.Worker=class extends Native {
    constructor(url) {
      super(url)
      this.entry=url
      this.addEventListener('message',({data})=>{
        if(data.poses) window.latest=data
        if(data.refine && window.detailReplies) window.detailReplies.push(data)
      })
    }
    postMessage(message,transfer) {
      if(message.kind==='pose') {
        const scan=window.scanner=new Native(this.entry)
        window.scanReady=new Promise((resolve,reject)=>{
          scan.onmessage=e=>e.data.ready?resolve():reject(Error('model'))
          scan.onerror=()=>reject(Error('worker'))
        })
        scan.postMessage(message)
      }
      super.postMessage(message,transfer)
    }
  }
}

async function compare({second,drag}) {
  const $=id=>document.getElementById(id),v=$('video'),canvas=$('overlay')
  const {videoWidth:w,videoHeight:h}=v
  const aspect=w/h
  const wait=async predicate=>{
    const start=performance.now()
    while(!predicate()) {
      if(performance.now()-start>9000) throw Error('wait')
      await new Promise(requestAnimationFrame)
    }
  }
  const position=async()=>{
    const before=canvas.dataset.poseFrames
    v.currentTime=second
    await wait(()=>!v.seeking && Number(canvas.dataset.poseFrames)>Number(before) &&
      Math.abs(Number(canvas.dataset.poseMs)-1000*second)<50 && $('badge').hidden)
  }
  const distance=(a,b)=>Math.hypot((a.x-b.x)*aspect,a.y-b.y)
  const close=(a,b)=>distance(a,b)<.52*a.size && Math.abs(a.size-b.size)<.38*a.size
  await position()
  await window.scanReady
  const proposals=[]
  const d=Math.round(Math.min(h*.45,w*.66))
  for(const cx of [.22,.36,.5,.64,.78]) for(const cy of [.36,.61]) {
    const x=Math.max(0,Math.min(w-d,Math.round(cx*w-d/2)))
    const y=Math.max(0,Math.min(h-d,Math.round(cy*h-d/2)))
    const frame=await createImageBitmap(v,x,y,d,d)
    const observations=await new Promise((resolve,reject)=>{
      window.scanner.onmessage=({data})=>data.poses?resolve(data.poses):reject(Error('scanner'))
      window.scanner.postMessage({frame,epoch:second,ms:second*1000},[frame])
    })
    const poses=observations.map(p=>p.map(q=>q && {...q,x:(x+q.x*d)/w,y:(y+q.y*d)/h}))
    for(const p of RallyFocus.describe(poses,aspect)) {
      if(p.size>.16 || p.size<.026 || [11,12,23,24].some(i=>p.pose[i].visibility<.75)) continue
      if([13,14,15,16,25,26,27,28].filter(i=>RallyFocus.visible(p.pose[i])).length<3) continue
      if(!proposals.some(q=>distance(p,q)<Math.max(p.size,q.size))) proposals.push(p)
    }
  }
  const results=[]
  for(const p of proposals) {
    const s=p.size
    const left=p.x-1.24*s/aspect, right=p.x+1.24*s/aspect, top=p.y-1.45*s,bottom=p.y+2.55*s
    if(left<0 || right>1 || top<0 || bottom>1) continue
    for(const method of drag?['tap','box']:['tap']) {
      await position()
      const visible=RallyFocus.describe(window.latest.poses,aspect).some(q=>close(p,q))
      const rect=canvas.getBoundingClientRect(),k=Math.min(rect.width/w,rect.height/h)
      const point=(x,y)=>({clientX:rect.left+rect.width/2+(x-.5)*w*k,
        clientY:rect.top+rect.height/2+(y-.5)*h*k,bubbles:true,button:0,pointerId:1,isPrimary:true})
      if(method==='tap') canvas.dispatchEvent(new MouseEvent('click',point(p.x,p.y)))
      else {
        for(const [event,x,y] of [['pointerdown',left,top],['pointermove',right,bottom],['pointerup',right,bottom]]) {
          canvas.dispatchEvent(new PointerEvent(event,point(x,y)))
        }
        canvas.dispatchEvent(new MouseEvent('click',point(right,bottom)))
      }
      await wait(()=>!$('lock').textContent.includes('正在') && !canvas.hasAttribute('aria-busy'))
      const selected=!$('badge').hidden
      const {poses,zoom=[]}=window.latest
      const list=RallyFocus.merge(RallyFocus.describe(poses,aspect),RallyFocus.describe(zoom,aspect),aspect)
      const context=canvas.getContext('2d')
      function amber(point) {
        const scale=Math.min(canvas.width/w,canvas.height/h)
        const x=canvas.width/2+(point.x-.5)*w*scale
        const y=canvas.height/2+(point.y-.5)*h*scale
        const [r,g,b,a]=context.getImageData(Math.floor(x),Math.floor(y),1,1).data
        return r>220 && g>170 && b<160 && a>170
      }
      const matched=selected && list.some(q=>close(p,q) &&
        [11,12,23,24].filter(i=>amber(q.pose[i])).length>=3)
      const metrics=matched && /[0-9]/.test($('metrics').textContent)
      results.push([method,p.size<.085?'small':'large',visible,selected,matched,metrics])
    }
  }
  return results
}

async function run() {
  const lab=path.resolve(__dirname,'../../.local')
  assert.equal(fs.realpathSync.native(lab),lab)
  const file=path.resolve(process.argv[2])
  assert(process.argv[3] && (process.argv.length===4 || process.argv.length===5 && process.argv[4]==='--drag'))
  const clips=inputs(lab,process.argv[3])
  const url=pathToFileURL(file).href
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page=await browser.newPage({offline:true,serviceWorkers:'block',acceptDownloads:false,
      viewport:{width:1440,height:900}})
    let external=0,errors=0
    await page.route('**/*',route=>{
      const u=route.request().url()
      if(u===url || /^(data|blob):/.test(u)) return route.continue()
      external++
      return route.abort()
    })
    page.on('pageerror',()=>errors++)
    page.on('websocket',()=>external++)
    await page.addInitScript(observe)
    await page.goto(url)
    await page.waitForFunction(()=>document.querySelector('#poseState').dataset.state==='ready')
    const totals={}
    for(const clip of clips) {
      await page.locator('#file').setInputFiles(clip.file)
      await page.waitForFunction(()=>document.querySelector('#video').readyState>=2 &&
        Number(document.querySelector('#overlay').dataset.poseFrames)>0)
      for(const second of [1.5,4.5,31.5,34.5]) {
        const rows=await page.evaluate(compare,{second,drag:process.argv[4]==='--drag'})
        for(const [method,group,visible,selected,matched,metrics] of rows) {
          const bucket=totals[method+'-'+group]??={cases:0,wide:0,selected:0,matched:0,added:0,metrics:0}
          bucket.cases++
          bucket.wide+=Number(visible)
          bucket.selected+=Number(selected)
          bucket.matched+=Number(matched)
          bucket.added+=Number(matched&&!visible)
          bucket.metrics+=Number(metrics)
        }
      }
    }
    console.log('paused',JSON.stringify(totals),'errors',errors,'external',external)
    assert.equal(errors+external,0)
    assert(totals['tap-small']?.cases>0)
    if(process.argv[4]) assert(totals['box-small']?.matched>0)
  } finally {await browser.close()}
}
module.exports={observe}
if(require.main===module) run().catch(e=>{console.error('paused test failed',e.name,e.code??'',
  e.stack?.match(/paused\.cjs:(\d+)/)?.[1]);process.exitCode=1})
