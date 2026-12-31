// Notes use source milliseconds, independent of the rolling pose history.
;(() => {
  'use strict'
  const limit=500
  const keys=(o,names)=>o!==null && typeof o==='object' && !Array.isArray(o) &&
    Object.keys(o).length===names.length && names.every(k=>Object.hasOwn(o,k))
  function capture(ms,event) {
    const id=crypto.randomUUID()
    if(event?.manual) return {id,from:event.t,t:event.t,action:null,text:''}
    if(!event) return {id,from:ms,t:ms,action:null,text:''}
    const {from,t,title,side,summary}=event
    return {id,from,t,action:{title,side,summary},text:''}
  }
  function valid(n,end) {
    if(!keys(n,['id','from','t','action','text']) ||
        typeof n.id!=='string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(n.id) ||
        !Number.isSafeInteger(end) || !Number.isSafeInteger(n.t) || !Number.isSafeInteger(n.from) ||
        n.from<0 || n.t>end || typeof n.text!=='string' || !n.text.trim() || n.text.length>1000 ||
        /[\x00-\x08\x0b-\x1f\x7f\uD800-\uDFFF]/u.test(n.text)) return false
    const a=n.action
    if(a===null) return n.t===n.from
    if(n.t-n.from<100 || n.t-n.from>650 || !keys(a,['title','side','summary']) ||
        !['举拍线索','挥动线索','跨步线索'].includes(a.title) ||
        !['left','right'].includes(a.side) || typeof a.summary!=='string') return false
    const m=/^([左右])([膝肘]) (\d{1,3})° → (\d{1,3})°$/.exec(a.summary)
    return !!m && m[1]===(a.side==='left'?'左':'右') && m[2]===(a.title==='跨步线索'?'膝':'肘') &&
      +m[3]<=180 && +m[4]<=180
  }
  const time=t=>String(Math.floor(t/60000)).padStart(2,'0')+':'+
    String(Math.floor(t/1000)%60).padStart(2,'0')+'.'+String(t%1000).padStart(3,'0')
  function label(n) {
    const a=n.action
    return !a?'手动标记':a.title+' · '+(a.side==='left'?'左手':'右手')+' · '+a.summary+' · '+(n.t-n.from)+' 毫秒'
  }
  function report(notes) {
    return ['羽迹 · 动作笔记','角度是画面上的二维投影，不同机位不宜直接比较。仅供阅读。','',
      ...notes.map(n=>time(n.t)+'  '+label(n)+'\n'+n.text+'\n')].join('\n')
  }

  const maxBytes=2*1024*1024
  const digestString=s=>typeof s==='string' && /^[0-9a-f]{64}$/.test(s)
  function check(book,end) {
    if(!keys(book,['version','videoSha256','notes']) || book.version!==1 ||
        !digestString(book.videoSha256) || !Array.isArray(book.notes) ||
        !book.notes.length || book.notes.length>limit || !book.notes.every(n=>valid(n,end)) ||
        new Set(book.notes.map(n=>n.id)).size!==book.notes.length) throw Error('invalid book')
  }
  async function checksum(book) {
    const data=new TextEncoder().encode(JSON.stringify(book))
    const buffer=await crypto.subtle.digest('SHA-256',data)
    return Array.from(new Uint8Array(buffer),v=>v.toString(16).padStart(2,'0')).join('')
  }
  async function encode(notes,videoSha256,end) {
    const book={version:1,videoSha256,notes}
    check(book,end)
    return JSON.stringify({...book,checksum:await checksum(book)})
  }
  async function decode(text,sha,end) {
    if(typeof text!=='string' || text.length>maxBytes) throw Error('length')
    const data=JSON.parse(text)
    if(!keys(data,['version','videoSha256','notes','checksum']) || !digestString(data.checksum) ||
        data.videoSha256!==sha) throw Error('source')
    // Re-encoding the complete document also rejects duplicate keys.
    if(await encode(data.notes,sha,end)!==text) throw Error('corrupt')
    return data.notes
  }
  function download(content,ext,type) {
    const link=document.createElement('a')
    link.href=URL.createObjectURL(new Blob([content],{type}))
    link.download='羽迹-动作笔记.'+ext
    try { link.click() }
    finally { setTimeout(()=>URL.revokeObjectURL(link.href),60000) }
  }

  function create(el,digestCode,pauseAtAction,locate,hasMarks=()=>false) {
    const video=el('video'), input=el('noteText'), status=el('notesStatus')
    const message=s=>{status.textContent=s}
    const hint='回看时记录该动作，平时记录当前时刻。'
    const reminder='笔记只在本窗口。换片或关闭前请下载 JSON 并确认保存成功。'
    let source=null, end=null, playable=false, notes=[], draft=null, job=null
    function controls() {
      const count=notes.length, editing=!!draft
      el('notebook').hidden=!playable && !count && !editing
      el('noteCount').textContent=count || ''
      el('noteEditor').hidden=!editing
      el('noteCaution').hidden=!editing && !count
      el('addNote').disabled=!playable || editing || !!job || count>=limit
      el('loadNotes').disabled=!playable || editing || !!job || !!count
      el('openNotes').hidden=!!count
      el('openNotes').disabled=el('loadNotes').disabled
      for(const id of ['saveNotes','exportNotes']) {
        el(id).hidden=!count
        el(id).disabled=editing || !!job
      }
      el('stopNotes').hidden=!job
      el('deleteNote').hidden=!draft?.text
      el('saveNote').textContent=draft?.text?'更新笔记':'记入列表'
    }
    function render() {
      const list=el('noteList')
      list.replaceChildren()
      for(const n of notes) {
        const row=document.createElement('div'), body=document.createElement('p')
        const title=document.createElement('small')
        title.textContent=label(n)
        body.append(title,n.text)
        const at=document.createElement('button'), edit=document.createElement('button')
        at.className='locateNote'
        at.textContent=time(n.t)
        at.setAttribute('aria-label','定位笔记 '+time(n.t))
        at.disabled=!playable
        at.onclick=()=>{if(playable && notes.includes(n)) locate(n.t)}
        edit.className='editNote'
        edit.textContent='修改'
        edit.setAttribute('aria-label','修改笔记 '+time(n.t))
        edit.onclick=()=>{if(notes.includes(n)) begin(n)}
        row.append(at,body,edit)
        list.append(row)
      }
      controls()
    }
    function begin(n) {
      if(job || draft) return message(job?'请先完成或取消核验。':'请先处理正在编辑的笔记。')
      draft=n
      input.value=n.text
      el('noteAt').textContent=time(n.t)+' · '+label(n)
      controls()
      message('已固定原时刻。最多 1000 字。')
      input.focus()
    }
    function finish(text) {
      draft=null
      input.value=''
      render()
      message(text)
      el('addNote').focus()
    }
    el('addNote').onclick=()=>{
      if(el('addNote').disabled || video.error) return
      if(video.seeking) return message('正在定位，请稍后记笔记。')
      const event=pauseAtAction()
      if(event===false) return message('定格画面尚未核对，请点时间重新定位。')
      begin(capture(Math.round(video.currentTime*1000),event))
    }
    el('saveNote').onclick=()=>{
      if(!draft) return
      const next={...draft,text:input.value}
      if(!valid(next,end)) return message('请填写有效文字，最多 1000 字。')
      const i=notes.indexOf(draft)
      if(i<0) notes.unshift(next)
      else notes[i]=next
      finish((notes.length===limit?'已达 500 条上限。':'')+reminder)
    }
    el('cancelNote').onclick=()=>{
      if(!draft || (draft.text!==input.value && !window.confirm('放弃本次编辑？列表中的笔记不变。'))) return
      finish(notes.length?reminder:hint)
    }
    el('deleteNote').onclick=()=>{
      if(!draft?.text || !window.confirm('删除 '+time(draft.t)+' 这条笔记和本次修改？已下载的文件不受影响。')) return
      notes=notes.filter(n=>n!==draft)
      finish(notes.length?reminder:hint)
    }
    window.onbeforeunload=e=>{
      if(!notes.length && !draft && !job && !hasMarks()) return
      e.preventDefault()
      e.returnValue=true
    }
    function replace(file) {
      const marked=hasMarks()
      if((marked || notes.length || draft || job) && !window.confirm(
        (marked?'手动定格仅在本次视频中有效。':'')+
        '换片将清空本窗口的定格、笔记和草稿，并取消正在进行的核验。请先确认所需笔记已下载。仍要换片吗？')) return false
      stop()
      currentHash=null
      source=file
      playable=false
      end=draft=null
      notes=[]
      input.value=''
      message(hint)
      render()
      return true
    }
    function ready(duration) {
      if(!source || video.error) return
      playable=true
      end=Math.round(duration*1000)
      controls()
    }
    function fail() {
      playable=false
      stop()
      render()
      if(notes.length || draft) message('播放中断，仍可保留笔记和导出文本。')
    }
    let currentHash=null
    function stop() {
      job?.worker?.terminate()
      job=null
      controls()
    }
    el('stopNotes').onclick=()=>{
      stop()
      message('已取消核验，列表不变。')
    }
    async function transfer(file) {
      if(job || draft || !source || (file ? notes.length || !playable : !notes.length)) return
      const task=job={}
      controls()
      message('正在核验文件…')
      try {
        let text
        if(file) {
          if(!file.size || file.size>maxBytes) throw Error('size')
          text=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(await file.arrayBuffer())
          if(job!==task) return
        }
        if(!currentHash) {
          const url=URL.createObjectURL(new Blob([digestCode()],{type:'text/javascript'}))
          try { task.worker=new Worker(url) } finally { URL.revokeObjectURL(url) }
          const hash=await new Promise((resolve,reject)=>{
            task.worker.onerror=task.worker.onmessageerror=reject
            task.worker.onmessage=({data})=>{
              if(job!==task) return
              if(Number.isInteger(data.progress)) message('正在核验整段视频 '+data.progress+'%')
              else if(digestString(data.sha)) resolve(data.sha)
              else reject(Error('read failed'))
            }
            task.worker.postMessage(source)
          })
          if(job!==task) return
          currentHash=hash
        }
        if(file) {
          const imported=await decode(text,currentHash,end)
          if(job!==task || !playable) return
          notes=imported
          render()
          message('已打开 '+notes.length+' 条笔记。点时间定位，文件只保留文字和时刻，不含骨架。')
        } else {
          const data=await encode(notes,currentHash,end)
          if(job!==task) return
          download(data,'json','application/json')
          message('已请求下载 JSON。请检查下载结果，保留原视频以便重开。')
        }
      } catch {
        if(job===task) message(file?'无法打开。请核对视频是否相同、笔记是否完整。原列表未改动。':
          '无法核验视频或下载笔记。可重试或先导出文本。')
      } finally {
        if(job===task) stop()
      }
    }
    el('saveNotes').onclick=()=>transfer(null)
    el('openNotes').onclick=()=>el('loadNotes').click()
    el('loadNotes').onchange=e=>{
      const file=e.target.files[0]
      e.target.value=''
      if(file) return transfer(file)
    }
    el('exportNotes').onclick=()=>{
      if(!notes.length || draft || job) return
      try {
        download('\uFEFF'+report(notes),'txt','text/plain;charset=utf-8')
        message('已请求下载文本，仅供阅读。要在羽迹中重开，请再下载笔记。')
      } catch { message('未能导出文本。笔记仍在列表中。') }
    }
    return {replace,ready,fail}
  }
  globalThis.RallyNotes=Object.freeze({capture,valid,report,create,encode,decode})
})()
