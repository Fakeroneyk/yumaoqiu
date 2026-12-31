// TEST-345. Explicit, local, read-only development measurements only.
// Input names, decoded frames, packet tables and individual poses stay local.
'use strict'
const fs=require('node:fs'),path=require('node:path')
const {createHash}=require('node:crypto')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const root=path.resolve(__dirname,'../..')
function check(ok,code){if(!ok)throw Error(code)}
function local(...parts) {
  let p=root
  for(const name of parts) {
    check(name===path.basename(name) && !/[:\\/]/.test(name) && !['.','..'].includes(name),'component')
    p=path.join(p,name)
    check(!fs.lstatSync(p).isSymbolicLink() && fs.realpathSync.native(p)===p,'redirect')
  }
  return p
}
async function verify(id) {
  const meta=name=>JSON.parse(fs.readFileSync(local('.local','media',name),'utf8'))
  const row=meta('manifest.json')[id],proof=meta(id+'.json')
  check(JSON.stringify(row)===JSON.stringify(proof.source) && proof.decode.passed &&
    row.video.index===0 && row.video.width===3840 && row.video.height===2160 &&
    row.video.codec_name==='hevc' && row.video.avg_frame_rate==='60000/1001','inventory')
  const file=local('实验视频',row.name)
  const stat=fs.statSync(file,{bigint:true})
  check(stat.isFile() && Number(stat.size)===row.size && Number(stat.mtimeNs)===row.mtime,'source')
  const hash=createHash('sha256')
  for await(const data of fs.createReadStream(file,{highWaterMark:4*1024*1024})) hash.update(data)
  check(hash.digest('hex')===proof.sha256,'digest')
  return {file,start:Math.floor(Number(row.video.duration)/2-30)}
}
function monitor() {
  const data=window.monitor={pose:[],ball:[],errors:0,round:0}
  const bitmaps=new WeakMap(),create=window.createImageBitmap
  window.createImageBitmap=function(source,...args) {
    const ts=source instanceof VideoFrame?source.timestamp:null
    const result=create.call(window,source,...args)
    if(ts!==null) result.then(bitmap=>bitmaps.set(bitmap,ts),()=>{})
    return result
  }
  window.Worker=class extends Worker {
    constructor(...args) {
      super(...args)
      this.addEventListener('message',({data:d})=>{
        if(d?.failed || d?.retryBitmap) data.errors++
        if(d?.seq!==this.seq || !this.seq) return
        if(!data.active || this.round!==data.round) return
        data[this.kind].push(performance.now()-this.start)
        if(this.direct) data.direct[this.kind]++
        if(this.kind==='pose' && d.poses && !d.refine)
          data.last={ms:d.ms,pts:this.pts,poses:d.poses,zoom:d.zoom}
      })
    }
    postMessage(d,...args) {
      if(d.kind) this.kind=d.kind==='pose'?'pose':'ball'
      if(d.frame) {
        this.start=performance.now()
        this.seq=d.seq
        this.direct=d.frame instanceof VideoFrame
        this.pts=this.direct?d.frame.timestamp:bitmaps.get(d.frame)
        this.round=data.active?data.round:0
      }
      super.postMessage(d,...args)
    }
  }
}
async function sample({start,only,focus}) {
  const $=id=>document.getElementById(id),v=$('video'),c=$('overlay'),m=window.monitor
  const sleep=()=>new Promise(ok=>requestAnimationFrame(ok))
  const wait=async fn=>{
    const t=performance.now()
    while(!fn()) {if(performance.now()-t>15000) throw Error('timeout');await sleep()}
  }
  await wait(()=>v.readyState>=2 || v.error)
  if(v.error || v.videoWidth!==3840 || v.videoHeight!==2160) throw Error('decode')
  for(const id of ['speed','trail']) if($(id).checked===only) $(id).click()
  const offset=Math.max(start,v.seekable.length?v.seekable.start(0):0)
  if(Math.abs(v.currentTime-offset)>.05) v.currentTime=offset
  await wait(()=>!v.seeking && v.readyState>=2 && Math.abs(v.currentTime-offset)<.05)
  const stamp=performance.now()
  await v.play()
  await wait(()=>v.currentTime>=start+2)
  const initial=v.currentTime,before=v.getVideoPlaybackQuality(),begin=performance.now()
  const ages=[],sourceAges=[],jumps=[]
  let count=0,visible=0,people=0,previous=0
  let clicks=0,lastPick=-1000,selected=0,measured=0
  const tracked=[]
  function choose(t) {
    if(!$('release').disabled || t-lastPick<450 || !m.last || m.last.ms!==+c.dataset.poseMs ||
        c.hasAttribute('aria-busy') || !+$('playerCount').textContent) return
    const ar=v.videoWidth/v.videoHeight
    const candidates=RallyFocus.merge(RallyFocus.describe(m.last.poses,ar),RallyFocus.describe(m.last.zoom||[],ar),ar)
    const p=candidates.filter(q=>RallyFocus.pick(candidates,q,ar).player===q).sort((a,b)=>b.size-a.size)[0]
    if(!p) return
    const box=c.getBoundingClientRect(),k=Math.min(box.width/v.videoWidth,box.height/v.videoHeight)
    c.dispatchEvent(new MouseEvent('click',{bubbles:true,
      clientX:box.left+box.width/2+(p.x-.5)*v.videoWidth*k,
      clientY:box.top+box.height/2+(p.y-.5)*v.videoHeight*k}))
    lastPick=t
    clicks++
  }
  m.pose=[];m.ball=[];m.last=null;m.direct={pose:0,ball:0};m.round++;m.active=true
  function frame(_,meta) {
    if(!m.active) return
    id=v.requestVideoFrameCallback(frame)
    const t=meta.mediaTime*1000
    if(t<(start+2)*1000 || t>=(start+8)*1000) return
    count++
    if(previous) jumps.push(t-previous)
    previous=t
    const n=Number($('playerCount').textContent)
    if(focus) {
      choose(t)
      if(!$('badge').hidden) {
        selected++
        if(/[0-9]/.test($('metrics').textContent)) measured++
        if(m.last?.ms===+c.dataset.poseMs && Number.isSafeInteger(m.last.pts))
          tracked.push(t-m.last.pts/1000)
      }
    }
    if(n && c.dataset.poseMs) {
      visible++;people+=n
      ages.push(t-Number(c.dataset.poseMs))
      if(m.last?.ms===Number(c.dataset.poseMs) && Number.isSafeInteger(m.last.pts))
        sourceAges.push(t-m.last.pts/1000)
    }
  }
  let id=v.requestVideoFrameCallback(frame)
  await wait(()=>v.currentTime>=start+8)
  m.active=false
  v.cancelVideoFrameCallback(id)
  const after=v.getVideoPlaybackQuality(),elapsed=performance.now()-begin,seconds=v.currentTime-initial
  v.pause()
  const stats=arr=>{
    const a=arr.slice().sort((x,y)=>x-y)
    return [.5,.95].map(q=>a.length?Math.round(a[Math.floor(q*a.length)]*10)/10:null)
  }
  return {only,clicks,selected,measured,tracked:stats(tracked),seconds:+seconds.toFixed(3),wall:Math.round(elapsed),count,
    total:after.totalVideoFrames-before.totalVideoFrames,dropped:after.droppedVideoFrames-before.droppedVideoFrames,
    visible,people,verified:sourceAges.length,sourceAge:stats(sourceAges),age:stats(ages),interval:stats(jumps),poses:m.pose.length,poseMs:stats(m.pose),
    balls:m.ball.length,ballMs:stats(m.ball),direct:m.direct,failures:m.errors,
    gpu:$('poseState').textContent.includes('GPU'),warmup:Math.round(begin-stamp)}
}
function silentClip(input) {
  // Keep the original resolution, cadence and motion. The test browser may
  // expose only audio for HEVC. No copy on disk and no camera metadata.
  const ff=local('out','app','ddadca0cf491','core','media','ffmpeg.exe')
  check(createHash('sha256').update(fs.readFileSync(ff)).digest('hex')===
    '0458a1c186b23ba7adc9bcfca30d9e681f1ea6d81bd9f7ea957dd7bc9b0e3a0c','tool')
  const env={...process.env}
  delete env.FFREPORT
  const clip=require('node:child_process').execFileSync(ff,[
    '-v','error','-nostdin','-xerror','-protocol_whitelist','file,pipe','-ss',String(input.start),'-i',input.file,'-map','0:V:0',
    '-an','-sn','-dn','-map_metadata','-1','-map_metadata:s:v:0','-1','-map_chapters','-1',
    '-t','9','-fps_mode','passthrough','-c:v','libx264','-threads','6','-pix_fmt','yuv420p',
    '-crf','19','-preset','veryfast','-g','60','-movflags','frag_keyframe+empty_moov+default_base_moof',
    '-f','mp4','pipe:1'],{env,maxBuffer:192*1024*1024,windowsHide:true,timeout:150000,stdio:['ignore','pipe','pipe']})
  return clip
}
async function openSilent(page,clip) {
  const chunks=await page.evaluateHandle(()=>[])
  try {
    for(let i=0;i<clip.length;i+=1024*1024)
      await chunks.evaluate((parts,s)=>parts.push(Uint8Array.from(atob(s),c=>c.charCodeAt(0))),
        clip.subarray(i,i+1024*1024).toString('base64'))
    await chunks.evaluate(parts=>{
      const dt=new DataTransfer(),input=document.getElementById('file')
      dt.items.add(new File(parts,'4k.mp4',{type:'video/mp4'}))
      parts.length=0
      input.files=dt.files
      input.dispatchEvent(new Event('change'))
    })
  } finally {await chunks.dispose()}
}
async function run() {
  const [flag,...versions]=process.argv.slice(2)
  check(['--local-4k','--local-4k-h264','--local-4k-focus'].includes(flag) && versions.length>=1 && versions.length<=6,'usage')
  const pages=versions.map(version=>{
    check(/^[a-f0-9]{12}$/.test(version),'version')
    const p=local('out','live',version,'RallyLens.html')
    check(createHash('sha256').update(fs.readFileSync(p)).digest('hex').startsWith(version),'page')
    return pathToFileURL(p).href
  })
  const key='V01',input=await verify(key)
  const browser=await chromium.launch({channel:'msedge',headless:true,args:[
    '--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND','--mute-audio']})
  let faults=0,clip
  try {
    if(flag!=='--local-4k') clip=silentClip(input)
    for(const url of pages) {
      const page=await browser.newPage({offline:true,serviceWorkers:'block',acceptDownloads:false,
        viewport:{width:1600,height:900}})
      await page.route('**/*',route=>{
        const u=route.request().url()
        if(u===url || /^(blob|data):/.test(u)) return route.continue()
        faults++
        return route.abort()
      })
      page.on('pageerror',()=>faults++)
      page.on('websocket',()=>faults++)
      await page.addInitScript(monitor)
      await page.goto(url)
      await page.waitForFunction(()=>document.getElementById('poseState').dataset.state==='ready')
      await page.locator('#video').evaluate(v=>{v.muted=true})
      const encoded=!!clip,focus=flag==='--local-4k-focus'
      if(encoded) await openSilent(page,clip)
      else await page.locator('#file').setInputFiles(input.file)
      if(focus) {
        await page.locator('#full').click()
        await page.waitForFunction(()=>document.fullscreenElement===document.getElementById('deck'))
      }
      for(const only of focus?[false]:[false,true]) {
        const result=await page.evaluate(sample,{start:encoded?0:input.start,only,focus}).catch(async error=>{
          console.log('decoder state',await page.locator('#video').evaluate(v=>[
            v.readyState,v.error?.code,v.currentTime,v.paused,v.seeking,v.duration,v.videoWidth,v.videoHeight,v.canPlayType('video/mp4; codecs="hvc1.1.6.L153.B0"')]),
            error.message.match(/(timeout|decode|NotSupportedError|TypeError|ReferenceError|SecurityError|AbortError)/)?.[0])
          throw error
        })
        console.log(encoded?'4k-h264':'4k-source',JSON.stringify(result))
        if(focus) check(result.clicks>0 && result.selected>0 && result.tracked[0]!==null,'pipeline')
        check(result.poses>0 && result.visible>0 && result.verified>0 && Math.abs(result.seconds-6)<.1 && !result.failures && (only || result.balls>0),'pipeline')
      }
      await page.close()
    }
    check(!faults,'offline')
  } finally {
    clip?.fill(0)
    try {await browser.close()} finally {await verify(key)}
  }
  console.log('PASS original unchanged, offline')
}
run().catch(e=>{
  console.error('native failed',e.name,e.message?.match(/(?:^|Error: )(usage|component|redirect|inventory|source|digest|version|page|timeout|decode|pipeline|offline)$/)?.[1],
    e.stack?.match(/native\.cjs:(\d+)/)?.[1])
  process.exitCode=1
})
