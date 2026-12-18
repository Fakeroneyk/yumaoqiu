// Local scratchpad. Only reviewed sample rallies have score identities.
let pendingVideo=null, probeSerial=0, mediaReady=false, stopAtLoad=false
const changes=[]
const ms=t=>Math.round(t*1000)
const nearMark=(a,b)=>Math.abs(ms(a)-ms(b))<450
const validMedia=()=>!!(mediaReady&&file&&Number.isFinite(v.duration)&&v.videoWidth&&!v.error)
function mediaControls(){
 for(const key of ['Add','Resume','Read','PlayClips'])$(key).disabled=!validMedia()
 $('UndoMark').disabled=!changes.length
}
function remember(rescan=false){
 changes.push({marks:structuredClone(marks),rescan,chosen,segments:segments.map(s=>({s,override:s.override,primary:s.primary,omit:s.omit?.slice()}))})
 if(changes.length>40)changes.shift()
 mediaControls()
}
function invalidate(s){
 for(const m of marks)if(m.t>=s.start&&m.t<s.end)m.review=true
}
function undoMark(){
 if(!changes.length)return
 const last=changes.pop();marks=last.marks
 if(last.rescan){
   segments=last.segments.map(item=>item.s)
   chosen=last.chosen;temp=null;draw(null)
 }
 for(const {s,override,primary,omit} of last.segments)Object.assign(s,{override,primary,omit})
 for(const s of segments)classify(s)
 active=-1
 if(last.rescan&&segment())loadSeg(chosen)
 else {draw(snap);picks();render()}
 markList();mediaControls()
 set('ReadMsg','已撤销上一步，标记和判定已还原。')
}
$('UndoMark').onclick=undoMark
function ownerAt(t){
 const pool=priorityPool(segments.filter(s=>s.start<=t&&t<s.end))
 return pool.length===1?pool[0]:null
}
function priorityPool(candidates){
 const manual=candidates.filter(s=>s.override!=null)
 return manual.length?manual:candidates.some(s=>s.fine)?candidates.filter(s=>s.fine):candidates
}
function windowsForReview(){
 // At each endpoint remove ending windows first. A conflict can exist between sampled frames.
 const owned=new Map(segments.map(s=>[s,[]])),conflicts=new Set(),live=new Set()
 const events=segments.flatMap(s=>[[s.start,1,s],[s.end,0,s]])
 events.sort((a,b)=>a[0]-b[0]||a[1]-b[1])
 for(let i=0;i<events.length;i++){
   const [t,begin,s]=events[i],end=events[i+1]?.[0]
   if(begin)live.add(s);else live.delete(s)
   if(!(end>t))continue
   const pool=priorityPool([...live])
   if(pool.length>1)pool.forEach(o=>conflicts.add(o))
   else if(pool.length===1){
     const winner=pool[0]
     for(const f of winner.frames)if(f.t>=t&&f.t<end)owned.get(winner).push(f)
   }
 }
 const canonical=segments.filter(s=>owned.get(s).length||conflicts.has(s))
 return {canonical,owned,conflicts}
}
function eligible(m){
 if(m.review||window.rallyTier(m.skill)==='仅教学')return false
 const s=ownerAt(m.t)
 if(!s)return false
 return reasons[m.outcome]?[1,2].includes(s.override):s.override===3
}
function labelFor(m){
 if(window.rallyTier(m.skill)==='仅教学')return '仅教学，不汇总'
 if(!reasons[m.outcome]&&!m.outcome.startsWith('练习'))return '观察'
 return eligible(m)?'手标观察':'待核 · 不汇总'
}
function reviewWindow(m){
 return $('Window').value==='rally'?[m.start,m.end]:[Math.max(0,m.t-4),Math.min(v.duration,m.t+2)]
}
function clipEditor(m){
 const box=document.createElement('details'),title=document.createElement('summary')
 title.textContent='回合片段 '+m.start.toFixed(2)+' – '+m.end.toFixed(2)+' 秒 · '+m.tag
 box.append(title)
 const inputs=['起点','终点'].map((label,i)=>{
   const el=document.createElement('input')
   el.type='number';el.min='0';el.max=v.duration;el.step='0.001';el.value=i?m.end:m.start
   el.setAttribute('aria-label',label+'秒');box.append(label,el);return el
 })
 const tag=document.createElement('select');tag.setAttribute('aria-label','回合标签')
 for(const text of ['好球','想重看','跳过'])tag.add(new Option(text,text))
 tag.value=m.tag;box.append(tag)
 function action(text,handler){
   const b=document.createElement('button');b.className='link';b.textContent=text;b.onclick=handler;box.append(b)
 }
 action('保存区间',()=>{
   const [a,b]=inputs.map(el=>el.valueAsNumber)
   if(!(a>=0&&a<=m.t&&m.t<=b&&a<b&&b<=v.duration))return set('ReadMsg','请让区间包含标记点，起点早于终点，且不超出原片。')
   remember();Object.assign(m,{start:a,end:b,tag:tag.value});markList();set('ReadMsg','已保存，回合连播按新边界播放。')
 })
 action('取消编辑',()=>{markList();set('ReadMsg','已取消，原区间保留。')})
 return box
}
function cancelProbe(){
 probeSerial++
 if(pendingVideo){
   pendingVideo.dispose();pendingVideo=null
   set('Error','已取消读取，原工作区保留。')
 }
 $('CancelProbe').hidden=true
}
$('CancelProbe').onclick=cancelProbe
function importFile(f){
 if(!f)return
 cancelProbe()
 const my=probeSerial, probe=document.createElement('video'),src=URL.createObjectURL(f)
 const timer=setTimeout(()=>finish(false),15000)
 function dispose(){
   clearTimeout(timer);probe.onloadeddata=probe.onerror=null
   probe.removeAttribute('src');probe.load();URL.revokeObjectURL(src)
 }
 function finish(ok){
   if(my!==probeSerial||!pendingVideo)return
   pendingVideo=null;$('CancelProbe').hidden=true
   dispose()
   if(!ok)return set('Error','此浏览器不能读取该录像。请重选视频或使用 H.264 MP4，原工作区保留。')
   if(!safe())return set('Error','已取消换片，当前记录保留。')
   remove();file=f;url=URL.createObjectURL(f);stopAtLoad=false
   set('Name',f.name);$('Loaded').hidden=false;document.getElementById('emptyStudio').hidden=true
   set('Meta','正在读取本地文件…');state(true);render()
   v.src=url;v.load()
 }
 pendingVideo={dispose}
 set('Error','正在验证新录像，将保留当前工作区直至验证成功。')
 $('CancelProbe').hidden=false
 probe.muted=true;probe.preload='auto'
 probe.onloadeddata=()=>finish(probe.videoWidth&&probe.videoHeight&&Number.isFinite(probe.duration)&&probe.duration>=.15)
 probe.onerror=()=>finish(false)
 probe.src=src
}
v.onloadeddata=()=>{
 if(!file||v.currentSrc!==url)return
 mediaReady=!!(v.videoWidth&&Number.isFinite(v.duration));mediaControls()
 set('Meta',clock(v.duration)+'　·　'+v.videoWidth+' × '+v.videoHeight+'　/　原片仅在此设备')
 if(!stopAtLoad)scan()
 else state(false)
}
v.onerror=()=>{if(file){mediaReady=false;mediaControls();fail(Error('此浏览器不能读取该录像，请重选 H.264 编码的 MP4。'))}}
$('Window').onchange=endPlay
document.addEventListener('keydown',e=>{
 if(e.key.toLowerCase()!=='m'||e.repeat||e.ctrlKey||e.shiftKey||e.metaKey||e.altKey||
  e.target.closest('input,textarea,select,[contenteditable],dialog')||document.querySelector('dialog[open]')||
  !validMedia()||!$('Live').getClientRects().length)return
 e.preventDefault();$('Add').click()
})
window.addEventListener('beforeunload',e=>{
 if(marks.length||changes.length||segments.some(edited)){e.preventDefault();e.returnValue=''}
})
