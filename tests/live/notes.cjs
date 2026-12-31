// TEST-323. Only in-memory H.264 and controlled joints for one initial lift.
// The player handles all clicks, timestamps, notes, downloads and file checks.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {execFileSync}=require('node:child_process')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const ffmpeg=path.resolve(__dirname,'../../out/app/ddadca0cf491/core/media/ffmpeg.exe')

function blank() {
  const video=execFileSync(ffmpeg,['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size','640x360','-framerate','30','-i','pipe:0','-an','-pix_fmt','yuv420p',
    '-c:v','libx264','-preset','ultrafast','-g','30','-bf','0',
    '-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:Buffer.alloc(640*360*150,32),maxBuffer:4*1024*1024,windowsHide:true,timeout:20000})
  // A valid padding box allows one byte to change without altering any frame.
  const pad=Buffer.alloc(32)
  pad.writeUInt32BE(pad.length)
  pad.write('free',4)
  return {name:'TEST-323-blank.mp4',mimeType:'video/mp4',buffer:Buffer.concat([video,pad])}
}

function syntheticLift({name,size}) {
  const create=URL.createObjectURL.bind(URL)
  let initial
  URL.createObjectURL=file=>{
    const src=create(file)
    if(!initial && file instanceof File && file.name===name && file.size===size &&
       file.type==='video/mp4') initial=src
    return src
  }
  window.Worker=class extends Worker {
    constructor(...args) {
      super(...args)
      this.addEventListener('message',({data})=>{
        const v=document.getElementById('video')
        if(!data.poses || !initial || v.currentSrc!==initial || v.videoWidth!==640 ||
          v.videoHeight!==360 || document.getElementById('events').childElementCount) return
        const wrist=data.ms<950?[75,0]:data.ms<1250?[85,-30]:[55,-100]
        const pose=Array(33).fill(null)
        for(const [i,x,y] of [[11,-25,-50],[12,25,-50],[23,-25,50],[24,25,50],
          [14,75,-50],[16,...wrist]]) {
          pose[i]={x:(320+x)/640,y:(180+y)/360,visibility:.99,presence:.99}
        }
        data.poses=[pose]
      })
    }
  }
}

async function run() {
  assert.equal(process.argv.length,3,'node tests/live/notes.cjs <standalone.html>')
  const url=pathToFileURL(path.resolve(process.argv[2])).href, clip=blank()
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const ctx=await browser.newContext({serviceWorkers:'block',offline:true,acceptDownloads:true,
      viewport:{width:1366,height:900}})
    const errors=[]
    await ctx.route('**/*',route=>{
      const src=route.request().url()
      if(src===url || /^(blob|data):/.test(src)) return route.continue()
      errors.push('unexpected request '+new URL(src).protocol)
      return route.abort()
    })
    const page=await ctx.newPage()
    page.setDefaultTimeout(20000)
    page.on('pageerror',e=>errors.push(e.message))
    page.on('websocket',()=>errors.push('unexpected websocket'))
    const $=id=>page.locator('#'+id)
    const video=$('video'),editor=$('noteEditor'),input=$('noteText')
    const notes=page.locator('#noteList > div')
    const row=text=>notes.filter({hasText:text})
    const first='举腕 复查 <b data-note-check>原样</b> & 起点'
    const second='普通暂停位置'
    const current=()=>video.evaluate(v=>v.currentTime)
    async function confirm(accept,action) {
      const dialog=page.waitForEvent('dialog').then(async d=>{
        if(accept) await d.accept()
        else await d.dismiss()
        assert.equal(d.type(),'confirm')
      })
      await Promise.all([dialog,action()])
    }
    async function download(id,ext) {
      const [d]=await Promise.all([page.waitForEvent('download'),$(id).click()])
      assert.equal(path.extname(d.suggestedFilename()).toLowerCase(),ext)
      const chunks=[]
      for await(const chunk of await d.createReadStream()) chunks.push(chunk)
      const buffer=Buffer.concat(chunks)
      const text=buffer.toString('utf8').replace(/^\uFEFF/,'')
      assert.ok(text.includes(second) && text.includes('举拍线索'))
      assert.doesNotMatch(text,/https?:\/\/|file:\/\/|data:image|[A-Za-z]:\\|"(?:pose|landmarks|samples|joints)"\s*:/i)
      return {buffer,text}
    }
    async function save(count) {
      await $('saveNote').click()
      await editor.waitFor({state:'hidden'})
      assert.equal(await notes.count(),count)
    }
    async function arrived(t) {
      await page.waitForFunction(t=>{
        const v=document.getElementById('video')
        return v.paused && !v.seeking && Math.abs(v.currentTime-t)<.045
      },t)
    }
    await page.addInitScript(syntheticLift,{name:clip.name,size:clip.buffer.length})
    await page.goto(url)
    await $('file').setInputFiles(clip)
    await page.waitForFunction(()=>document.getElementById('playerCount').textContent==='1',
      null,{timeout:60000})
    await $('overlay').click()
    await $('badge').waitFor({state:'visible'})
    await $('rate').selectOption('0.75')
    await $('play').click()
    await page.waitForFunction(()=>document.getElementById('events').childElementCount===1)
    await $('play').click()
    const buttons=page.locator('#events > div button')
    assert.equal(await buttons.count(),2)
    await buttons.first().click()
    await page.waitForFunction(()=>document.getElementById('phase').textContent.startsWith('回看'))
    const cue=await current()
    assert.ok(cue>=1.25 && cue<1.6)
    await $('addNote').click()
    await editor.waitFor()
    await input.fill('举腕')
    await input.press('End')
    await input.press('Space')
    await page.keyboard.insertText(first.slice(3))
    assert.equal(await input.inputValue(),first)
    await arrived(cue)
    await save(1)
    assert.equal(await row('举腕').count(),1)
    assert.equal(await $('noteList').locator('[data-note-check],a,script').count(),0)

    await row('举腕').locator('button.editNote').click()
    assert.equal(await input.inputValue(),first)
    await input.fill('取消这次变更')
    await confirm(false,()=>$('cancelNote').click())
    assert.equal(await input.inputValue(),'取消这次变更')
    await confirm(true,()=>$('cancelNote').click())
    await editor.waitFor({state:'hidden'})
    assert.equal(await row('举腕').count(),1)
    await $('analysis').uncheck()
    await video.evaluate(v=>{v.currentTime=2.5})
    await arrived(2.5)
    await $('play').click()
    await page.waitForFunction(()=>document.getElementById('video').currentTime>2.7)
    await $('addNote').click()
    await editor.waitFor()
    assert.equal(await video.evaluate(v=>v.paused),true)
    const ordinary=await current()
    await input.fill('待修改的笔记')
    await save(2)
    await row('待修改').locator('button.editNote').click()
    await input.fill(second)
    await save(2)
    await row('举腕').locator('button.locateNote').click()
    await arrived(cue)
    assert.equal(await $('badge').isHidden(),true)
    assert.equal(await notes.count(),2)
    console.log('PASS frozen movement, Space, cancel/keep editing, ordinary time, revision, analysis off')

    const json=await download('saveNotes','.json')
    const txt=await download('exportNotes','.txt')
    assert.ok(txt.text.includes(first) && !txt.text.includes('待修改'))
    const parsed=JSON.parse(json.text)
    assert.equal(parsed.videoSha256,require('node:crypto').createHash('sha256').update(clip.buffer).digest('hex'))
    assert.ok(JSON.stringify(parsed).includes(first))
    assert.match(json.text,/[a-f0-9]{64}/i)
    const book={name:'restored.json',mimeType:'application/json',buffer:json.buffer}
    const before=await $('noteList').textContent()
    async function blockedImport() {
      if(await $('loadNotes').isDisabled()) return
      const old=await $('notesStatus').textContent()
      await $('loadNotes').setInputFiles(book)
      await page.waitForFunction(old=>{
        const el=document.getElementById('notesStatus')
        return el.textContent!==old && !/正在/.test(el.textContent)
      },old)
    }
    await blockedImport()
    assert.equal(await $('noteList').textContent(),before)
    const different={...clip,buffer:Buffer.from(clip.buffer)}
    different.buffer[different.buffer.length-1]^=1
    const src=await video.evaluate(v=>v.currentSrc)
    const change=()=>$('file').setInputFiles(different)
    await confirm(false,change)
    assert.equal(await video.evaluate(v=>v.currentSrc),src)
    assert.equal(await $('noteList').textContent(),before)
    await confirm(true,change)
    await page.waitForFunction(src=>{
      const v=document.getElementById('video')
      return v.currentSrc!==src && v.readyState>=2 && v.videoWidth===640
    },src)
    assert.equal(await notes.count(),0)
    await $('loadNotes').setInputFiles(book)
    await page.waitForFunction(()=>/不符|不同|不匹配|不一致|不是|不属于|无法|失败|拒绝/.test(
      document.getElementById('notesStatus').textContent))
    assert.equal(await notes.count(),0)
    console.log('PASS JSON and text, switch cancelled, same name/length with changed bytes rejected')

    // Reopen with a new document and a renamed file. No controlled poses here.
    await page.reload()
    await page.setViewportSize({width:390,height:844})
    await $('file').setInputFiles({...clip,name:'同一条录像.mp4'})
    await page.waitForFunction(()=>document.getElementById('video').readyState>=2 &&
      Number(document.getElementById('overlay').dataset.poseFrames)>0,null,{timeout:60000})
    await $('addNote').click()
    await input.fill('不能覆盖这份草稿')
    await blockedImport()
    assert.equal(await notes.count(),0)
    assert.equal(await input.inputValue(),'不能覆盖这份草稿')
    await confirm(true,()=>$('cancelNote').click())
    await editor.waitFor({state:'hidden'})
    await $('loadNotes').setInputFiles(book)
    await notes.nth(1).waitFor()
    assert.equal(await notes.count(),2)
    assert.equal(await $('noteList').locator('[data-note-check],a,script').count(),0)
    assert.ok((await $('noteList').textContent()).includes('举拍线索'))
    for(const [label,t] of [[second,ordinary],['举腕',cue]]) {
      await row(label).locator('button.locateNote').click()
      await arrived(t)
      await page.waitForFunction(t=>Math.abs(Number(document.getElementById('overlay').dataset.poseMs)-t*1000)<55,t)
      assert.equal(await $('badge').isHidden(),true)
      assert.equal(await $('playerCount').textContent(),'0')
      assert.equal(await buttons.count(),0)
      assert.equal(await $('metrics').locator('b').first().textContent(),'—')
      assert.ok(await $('overlay').evaluate(c=>{
        const pixels=c.getContext('2d').getImageData(0,0,c.width,c.height).data
        for(let i=3;i<pixels.length;i+=4) if(pixels[i]) return false
        return true
      }),'a text note must not recreate a skeleton')
    }
    await row('举腕').locator('button.editNote').click()
    assert.equal(await input.inputValue(),first)
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
    assert.deepEqual(errors,[])
    console.log('PASS new session, renamed video, independent note times, plain text, no reconstructed pose, 390px')
  } finally { await browser.close() }
}

run().catch(e=>{console.error(e);process.exitCode=1})
