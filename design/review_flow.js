(()=>{
'use strict'
// A separate, intentionally simulated third game. The scoreboard is read only.
const el=id=>document.getElementById('rf'+id)
const put=(id,value)=>el(id).textContent=value
const labels={A:'我方得分',B:'对方得分',pending:'待核',training:'训练',let:'重发',replay:'重放'}
const presets={'21':{goal:21,cap:30,flip:11},'15':{goal:15,cap:21,flip:8}}
const board=[21,18]
const text=score=>score?score.join('∶'):'—'
const point=k=>k==='A'||k==='B'
const seconds=s=>String(Math.floor(s/60)).padStart(2,'0')+':'+String(s%60).padStart(2,'0')
const key=n=>'D01-G3-R'+n
const goals='AB'.repeat(11)+'AA'+'BA'.repeat(7)+'A'
// Two camera descriptions reference one rally ID. Only that ID may contribute.
const fixture=Array.from(goals,(team,i)=>{
 const n=i+1,t=i*19+8
 const primary=n===27?'主机位 · 两人交叉，近网处被挡。记录员标出对方下一拍准备发球。':
   n===36?'主机位 · 记分牌短暂遮挡。下一发球方与机位提示不一致，请核对侧拍。':
   team==='A'?'主机位 · 对方回球未过网，记录员确认我方获分。':'主机位 · 我方回球未过网，记录员确认对方获分。'
 const evidence=[{camera:'main',start:t-8,end:t+8,note:primary}]
 if(n===27||n===36)evidence.push({camera:'side',start:t-7,end:t+7,note:n===27?
  '侧拍 · A2 最后回挡，球触网落在我方。可据此核对对方得分，失分责任仍需另判。':
  '侧拍 · 对方挑球飞出我方底线，未被触及。可据此核对我方得分，复查下一发球方。'})
 return {id:key(n),n,t,evidence,hint:team,initial:evidence.length===2?'pending':team}
})
const seed=()=>({
 start:'full',rule:'21',
 edits:Object.fromEntries(fixture.map(r=>[r.id,{decision:r.initial,person:!point(r.initial)?'unknown':r.n%2?'A1':'A2',cause:'unknown'}]))
})
let state=seed(), selected=27, history=[]
const current=()=>state.edits[key(selected)]
const changed=()=>!el('Save').disabled
const dirtyOK=()=>!changed()||confirm('当前改判尚未确认。放弃本次修改吗？')
const fields=['Decision','Person','Cause']
const read=()=>({decision:el('Decision').value,person:el('Person').value,cause:el('Cause').value})
const finalScore=([a,b],rule)=>Math.max(a,b)===rule.cap||(Math.max(a,b)>=rule.goal&&Math.abs(a-b)>=2)
function check(){
 const a=el('Left').valueAsNumber,b=el('Right').valueAsNumber,rule=presets[state.rule]
 if(!rule)return put('CheckResult','请先选择计分制')
 const hi=Math.max(a,b),lo=Math.min(a,b)
 if(![a,b].every(n=>Number.isInteger(n)&&n>=0&&n<=rule.cap)||lo>=rule.cap||
   (hi>rule.goal&&hi-lo>2))return put('CheckResult','此比分不符合当前规则')
 put('CheckResult',finalScore([a,b],rule)?'本局结束':'继续比赛')
}
function report(draft=null){
 const rule=presets[state.rule], offset=state.start==='full'?0:24
 const score=state.start==='unknown'?null:offset?[13,11]:[0,0]
 const start=text(score)
 let flip=rule&&score&&Math.max(...score)>=rule.flip?'开拍前':null
 let terminal=null,extra=0,pending=0,count=0
 const responsibility={A1:0,A2:0,shared:0,unknown:0}
 const rows=fixture.slice(offset).map(f=>{
   const edit=draft&&f.n===selected?draft:state.edits[f.id]
   const {decision,cause}=edit
   const before=text(score)
   const endConflict=point(decision)&&terminal!==null
   const counted=point(decision)&&!endConflict
   const side=!rule||!score?'待核':flip?'远侧':'近侧'
   if(decision==='pending')pending++
   if(endConflict)extra++
   if(counted){
     count++
     if(decision==='B')responsibility[cause]++
     if(score){
       score[decision==='A'?0:1]++
       if(rule&&!flip&&Math.max(...score)>=rule.flip)flip='R'+f.n+' 后'
       if(rule&&finalScore(score,rule))terminal=f.n
     }
   }
   const evidenceConflict=point(decision)&&decision!==f.hint
   return {...f,...edit,before,score:text(score),side,counted,endConflict,evidenceConflict}
 })
 const missing=score?board[0]+board[1]-score[0]-score[1]:null
 const aligned=score&&score.every((v,i)=>v===board[i])
 let status='暂定 · 请核对缺口'
 if(!score)status='暂定 · 请先核对起分'
 else if(!rule)status='暂定 · 请先核对计分制'
 else if(extra)status='暂定 · 局界冲突，R'+terminal+' 后还有比赛记录'
 else if(!pending&&aligned&&terminal)status=offset?'局中片段对平 · 仅含可见部分':'本局比分对平'
 else if(!pending&&!aligned&&!missing)status='暂定 · 总数相同，得分方冲突'
 const gap='牌面 '+text(board)+'　·　可见 '+count+' 分　·　'+
   (missing===null?'缺口未知':missing>0?'缺 '+missing+' 分':missing<0?'多 '+(-missing)+' 分':'分数总量相符')
 return {simulated:true,game:'D01-G3',board:text(board),start,rule:state.rule,score:text(score),
  count,pending,missing,gap,status,flip,terminal,extra,responsibility,rows}
}
function drawEvidence(){
 const row=report().rows.find(r=>r.n===selected)
 const ev=row.evidence.find(e=>e.camera===el('Camera').value)||row.evidence[0]
 put('Frame',seconds(ev.start)+' – '+seconds(ev.end)+'　·　我方'+row.side+'　·　'+row.before+' → '+row.score)
 put('Evidence',ev.note)
 put('Window',labels[row.decision]+' · '+(row.evidence.length>1?'两机位共用一个回合编号。':'单机位记录。')+
  ' 改判只影响此段，含起点、不含终点。'+(row.evidenceConflict?' 胜方与线索冲突，已保留人工判定。':''))
 const boundary=el('Boundary')
 boundary.hidden=row.n!==1
 if(!boundary.hidden)showBoundary(row)
}
// R1 is a fixed timing example. Changing views must not change a saved decision.
function showBoundary(row){
 const spans=[
  {start:0,end:8,rank:0,name:'前段 0–8 秒'},
  {start:8,end:16,rank:0,name:'后段 8–16 秒'}
 ]
 if(el('Fine').checked)spans.push({start:6,end:14,rank:1,name:'精扫 6–14 秒'})
 if(row.manual)spans.push({start:7,end:9,rank:2,name:'人工 7–9 秒'})
 const active=spans.filter(x=>x.start<=row.t&&row.t<x.end).sort((a,b)=>b.rank-a.rank)[0]
 put('Owner','第 8 秒归属'+active.name+'，沿用'+labels[row.decision]+'。不同窗口共享 R1，仅结算一次。')
}
el('Fine').onchange=drawEvidence
function preview(){
 const {decision,person}=read()
 el('Person').disabled=!point(decision)
 if(!point(decision))el('Person').value='unknown'
 el('Cause').disabled=decision!=='B'||person==='unknown'
 if(el('Cause').disabled)el('Cause').value='unknown'
 const draft=read(),edited=Object.keys(draft).some(k=>draft[k]!==current()[k])
 el('Save').disabled=el('Cancel').disabled=!edited
 const note={pending:'暂不计分。',let:'不计分，由原发球员重发。',training:'撤回本回合队分与个人贡献，不自动增加训练达标数。',replay:'重复镜头不加分。'}[decision]||
  (person==='unknown'?'保留队分，个人归属待核。':'队分和失分责任分别记录。共同责任只记一次。')
 const view=report(draft)
 const conflict=point(decision)&&decision!==fixture[selected-1].hint
 put('Impact',(edited?'确认后从 R'+selected+' 顺推，汇总 '+view.score+'。':'')+note+
   (conflict?' 胜方与证据线索冲突，请再次核对。':'')+
   (view.extra?' 需核对局界后的 '+view.extra+' 条记录。':''))
}
function render(message=''){
 const data=report(),active=data.rows.find(r=>r.n===selected),rule=presets[state.rule]
 put('Score',data.score);put('Gap',data.gap);put('Status',data.status)
 const who=data.responsibility
 put('Responsibility','本人责任 '+who.A1+'　搭档责任 '+who.A2+'　共同 '+who.shared+'　未确认 '+who.unknown)
 el('Start').value=state.start;el('Rule').value=state.rule
 put('RuleHint',rule?'净胜 2 分，'+rule.cap+' 分封顶，决胜局先到 '+rule.flip+' 分时换边。':'仅核对观察，不推断局末或换边。')
 put('Count',data.rows.length+' 段 · 待核 '+data.pending)
 const parent=el('Ribbon')
 parent.replaceChildren(...data.rows.map(r=>{
   const button=document.createElement('button')
   button.dataset.event=r.n;button.dataset.state=r.endConflict?'conflict':r.decision
   button.setAttribute('aria-pressed',String(r.n===selected))
   button.textContent=r.n+(r.decision==='pending'?'?':r.endConflict?'!':'')
   button.title='R'+r.n+' · '+labels[r.decision]+' · '+r.score+(r.endConflict?' · 局界待核':'')
   button.setAttribute('aria-label',button.title)
   return button
 }))
 put('Flip',(data.flip?'我方在'+data.flip+'换边，身份编号保持不变。':'换边点待核。')+
   (state.start==='mid'?'起分 13∶11 的 24 分不进入个人统计。':'')+
   (data.pending?'缺口未核完，分数与换边点按已核记录暂列。':''))
 el('Undo').disabled=!history.length
 el('Next').disabled=!data.pending&&!data.extra
 el('Camera').replaceChildren(...active.evidence.map(e=>new Option(e.camera==='main'?'主机位':'侧拍',e.camera)))
 el('Camera').disabled=active.evidence.length===1
 put('Current','R'+selected+'　'+labels[active.decision])
 el('Decision').value=active.decision;el('Person').value=active.person;el('Cause').value=active.cause
 drawEvidence();preview();check();put('Notice',message)
}
function go(n){
 if(!dirtyOK())return
 selected=n;render()
 el('Ribbon').querySelector('[aria-pressed=true]').focus({preventScroll:true})
 if(el('Current').getBoundingClientRect().bottom>innerHeight-100)el('Current').scrollIntoView({block:'center'})
}
function saveState(){
 history.push({state:structuredClone(state),selected})
}
el('Ribbon').onclick=e=>{
 const b=e.target.closest('button[data-event]')
 if(b)go(+b.dataset.event)
}
el('Camera').onchange=drawEvidence
for(const id of fields)el(id).onchange=()=>{
 if(id!=='Cause')el('Cause').value='unknown'
 preview()
}
for(const id of ['Rule','Start'])el(id).onchange=()=>{
 const key=id.toLowerCase()
 if(!dirtyOK()){el(id).value=state[key];return}
 saveState()
 state[key]=el(id).value
 if(state.start!=='full'&&selected<=24)selected=27
 render('已更新核对范围与汇总，原始记录保留。')
}
el('Left').oninput=el('Right').oninput=check
el('Next').onclick=()=>{
 const conflicts=report().rows.filter(r=>r.decision==='pending'||r.endConflict)
 const next=conflicts.find(r=>r.n>selected)||conflicts[0]
 if(next)go(next.n)
}
el('Save').onclick=()=>{
 if(!changed())return
 const draft=read()
 if(point(draft.decision)&&draft.decision!==fixture[selected-1].hint&&draft.decision!==current().decision&&
    !confirm('胜方与示例证据不一致。确认保留人工改判，并标明与证据线索存在冲突？')){
   put('Notice','未写入这次改判，请核对证据或取消修改。')
   return
 }
 saveState()
 state.edits[key(selected)]={...draft,manual:true}
 render('已更新 R'+selected+'。后续逐分记录已重新计算，可撤销。')
}
el('Cancel').onclick=()=>render('已取消，保留原判。')
el('Undo').onclick=()=>{
 if(!history.length||!dirtyOK())return
 const prev=history.pop();state=prev.state;selected=prev.selected
 render('已撤销，范围、得分和归属已还原。')
}
el('Reset').onclick=()=>{
 if(!confirm('重置这份独立模拟记录及撤销历史？其他页面不受影响。'))return
 state=seed();selected=27;history=[]
 el('Fine').checked=false
 el('Left').value=21;el('Right').value=20
 render('已恢复初始样例。')
}
el('Export').onclick=()=>{
 if(changed())return put('Notice','请先确认或取消修改，再导出。')
 const url=URL.createObjectURL(new Blob([JSON.stringify(report(),null,2)],{type:'application/json'}))
 const a=document.createElement('a');a.href=url;a.download='羽迹-双打核分-独立模拟.json'
 a.click();setTimeout(()=>URL.revokeObjectURL(url),20000)
 put('Notice','已请求下载当前模拟明细，包含起分、原始证据、改判和逐分汇总。')
}
render('先查看 R27 和 R36 的两处待核证据，再决定是否改判。请勿按牌面倒推得分方。')
})()
