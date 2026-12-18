(()=>{
'use strict'
const $=id=>document.getElementById('gp4'+id)
const put=(id,text)=>$(id).textContent=text
const notice=s=>put('Notice',s)
const normalize=s=>s.trim().replace(/\s+/g,' ')
const options=(el,pairs)=>el.replaceChildren(...pairs.map(([v,label])=>new Option(label,v)))
const dateToday=()=>{const d=new Date();return new Date(+d-d.getTimezoneOffset()*60000).toISOString().slice(0,10)}
const schema='rallylens-growth-v2', key='rallylens.progress.v5', oldKey='rallylens.progress.v4'
const example='吊上网'
const catalog=Object.fromEntries(Object.entries(/* SKILL_TIERS */))
/* SKILL_RULES */
let mine=[],sample=[],demo=false,skill=example,plan=null,kind='train',condition='',editing=null,local=false
const changes={mine:[],sample:[]}
const undoList=()=>demo?changes.sample:changes.mine
const db=()=>demo?sample:mine
const entry=()=>window.coachData.find(s=>s.name===skill)
const code=()=>catalog[skill][0]
const tier=()=>catalog[skill][1]
const blocked=()=>code()==='T53'
const trainingOnly=()=>tier()==='仅教学'
const units=()=>['T21','T33','T45'].includes(code())?'对':code()==='T54'?'轮':'次'
const kinds=()=>kind==='train'?'训练':'实战'
const activeRows=()=>plan?plan.rows.filter(r=>r.kind===kind).sort((a,b)=>a.date.localeCompare(b.date)):[]
const paired=r=>r.result!==null
const fraction=(r,k='ok')=>r[k]+' / '+r.total
const counts=r=>!paired(r)?'旧版单指标 '+fraction(r):!r.total?'暂无样本':'动作 '+fraction(r)+' · 结果 '+fraction(r,'result')
const rate=(r,k)=>r[k]/r.total
const pct=(r,k)=>+(100*rate(r,k)).toFixed(1)+'%'
function remember(){
 const stack=undoList()
 stack.push(structuredClone({plans:db(),index:db().indexOf(plan),skill,kind,condition}))
 if(stack.length>20)stack.shift()
}
function undo(){
 const previous=undoList().pop()
 if(!previous)return
 if(demo)sample=previous.plans
 else mine=previous.plans
 kind=previous.kind;condition=previous.condition
 showSkill(previous.skill,db()[previous.index]??null,false)
 notice('已撤销上一步。');persist()
}
function makeSample(){
 const rows=[]
 // Six-week fictional practice diary only. Never copied into the personal store.
 const clips=[[10,20,2,4,12,2],[12,20,1,5,12,0],[14,20,0,4,12,1],[16,20,1,5,12,0],[17,20,2,7,12,1],[18,20,1,8,12,2]]
 clips.forEach(([a,b,c,d,e,f],i)=>{
   const day=n=>new Date(Date.UTC(2026,3,6+7*i+n)).toISOString().slice(0,10)
   rows.push({date:day(0),kind:'train',context:'随机放网与挑后场',ok:a,result:[11,12,12,14,15,16][i],total:b,skip:c,memo:c?'喂偏另列。':'练习中未提前扑网。'})
   rows.push({date:day(3),kind:'play',context:'单打 · 陈峻 · 右后场吊直线后对方直线放网',ok:d,result:[6,6,7,8,6,8][i],total:e,skip:f,memo:f?'脚步被挡的球另列。':'只看同类直线放网。'})
 })
 sample=[{skill:example,rule:rules[example],resultRule:'下一拍成功过网',rows}]
}
function status(){
 if(document.querySelector('#growth.vShow')){
   document.getElementById('vStatus').textContent=demo?'样例 C · 模拟档案':local?'本人手填 · 本机保存':'本人手填 · 暂存'
 }
}
function storageText(){
 $('Keep').checked=local;status()
 put('Storage',demo?'样例 C · 六周模拟记录，独立于个人记忆样例 A 和课堂样例 B。修改只在本页生效。':
 '本人手填 · 观察草稿，未绑定原片，不能作为正式录像证据。正式专项计划须核对本人同条件正反两段原片。'+
 (local?'已保存在此浏览器。请在换机、移动页面或清理缓存前导出备份。':'仅本页暂存，刷新或关闭后清空。可选本机保存或导出备份。'))
}
function pack(){return JSON.stringify({schema,source:'manual',plans:mine})}
function persist(){
 if(demo||!local)return
 try{localStorage.setItem(key,pack())}
 catch{local=false;notice('本机保存失败，当前修改只在本页。请立即导出备份。')}
 storageText()
}
function validDate(d){return typeof d==='string'&&/^\d{4}-\d\d-\d\d$/.test(d)&&d>='0001-01-01'&&Number.isFinite(Date.parse(d))&&new Date(d).toISOString().slice(0,10)===d}
function validNum(n){return Number.isInteger(n)&&n>=0&&n<=99999}
function checkRow(r,legacy=false){
 if(!validDate(r.date)||r.date>dateToday())return '请输入有效的活动日期，不能晚于今天。'
 if(!['train','play'].includes(r.kind)||typeof r.context!=='string'||!r.context.trim()||r.context.length>80)return '请填写对手或训练条件。'
 if(![r.ok,r.total,r.skip].every(validNum)||(!legacy&&!validNum(r.result)))return '请分别填写 0 至 99999 的整数。'
 if(r.ok>r.total||(!legacy&&r.result>r.total))return '两项达标数都不能大于有效次数。'
 if(!r.total&&!r.skip)return '至少记下 1 次有效或被排除的机会。'
 if(typeof r.memo!=='string'||r.memo.length>180)return '备注超过 180 字。'
 if(!legacy&&r.skip&&!r.memo.trim())return '请填写排除原因。'
 return ''
}
function parse(raw){
 const data=JSON.parse(raw),seen=new Set(),v1=data?.schema==='rallylens-growth-v1'
 if((!v1&&(data?.schema!==schema||data.source!=='manual'))||!Array.isArray(data.plans))throw Error()
 const criterion=value=>{if(typeof value!=='string'||!value.trim()||value.length>120)throw Error();return normalize(value)}
 return data.plans.map(p=>{
   if(!Object.hasOwn(catalog,p.skill)||typeof p.skill!=='string'||!Array.isArray(p.rows))throw Error()
   const rule=criterion(p.rule),resultRule=v1?(p.skill===example?'下一拍成功过网':'按旧计划另核对的结果目标'):criterion(p.resultRule)
   const id=JSON.stringify([p.skill,rule,resultRule])
   if(seen.has(id))throw Error()
   seen.add(id)
   return {skill:p.skill,rule,resultRule,rows:p.rows.map(r=>{
     const legacy=v1||r.result===null
     if(checkRow(r,legacy))throw Error()
     return {date:r.date,kind:r.kind,context:normalize(r.context),ok:r.ok,result:legacy?null:r.result,total:r.total,skip:r.skip,memo:r.memo}
   })}
 })
}
function download(blob,name){
 const a=document.createElement('a')
 a.href=URL.createObjectURL(blob);a.download=name;document.body.append(a);a.click();a.remove()
 setTimeout(()=>URL.revokeObjectURL(a.href),30000)
}
function guidance(){
 if(blocked())return 'T53 · 仅教学。术语待确认，仅在工作台保留片段或笔记，旧记录仅供查阅。'
 if(trainingOnly())return code()+' · 仅教学。'+(code()==='T73'?'只记站稳回挡练习，不能推断鱼跃能力。':'只记录手填替代练习。')+'不自动评分或评定技术能力。'
 if(code()==='T31')return 'T31 · 训练随机放网或挑后场，末组目标为 10 次中 8 次及时回动且未提前扑网。实战只取直线吊球后对方直线放网的前 12 次同条件有效机会，未满继续收集。手填汇总不判断专项达标。'
 if(code()==='T68')return 'T68 · 仅统计首次方向走反的机会。未走反时暂无样本。'
 return code()+' · '+tier()+' · 每个统计单位为一'+units()+'。可参考「'+rules[skill]+'」，分别写下可观察动作和对应结果。'+entry().metric
}
function showSkill(value,selected,reset=true){
 skill=value;plan=selected===undefined?db().find(p=>p.skill===skill)||null:selected
 if(reset){kind=plan?.rows.at(-1)?.kind||'train';condition=''}
 editing=null
 const menu=$('Skill'),active=[...new Set(db().map(p=>p.skill))];menu.replaceChildren()
 const add=(label,names)=>{if(!names.length)return;const group=document.createElement('optgroup');group.label=label;for(const name of names)group.append(new Option(name,name));menu.append(group)}
 add('已保存的项目',active)
 if(!demo)for(const cat of new Set(window.coachData.map(s=>s.cat)))add(cat,window.coachData.filter(s=>s.cat===cat&&!active.includes(s.name)).map(s=>s.name))
 menu.value=skill;menu.disabled=demo
 $('Tools').hidden=demo;$('Restart').hidden=!demo;$('Lookup').hidden=demo;$('Carry').hidden=demo||blocked()
 $('').classList.toggle('gp4Demo',demo);put('Ear',demo?'样例 C · 模拟计划':code()+' · '+tier()+' · 手填草稿')
 for(const el of $('Views').children)el.setAttribute('aria-pressed',el.dataset.view===(demo?'sample':'mine'))
 put('Cue',blocked()?'保留原片，等待术语确认':entry().cue)
 put('Drill',blocked()?'请先与教练核对动作定义。':entry().drill)
 $('Rule').value=plan?.rule??(code()==='T31'?rules[skill]:'')
 $('Rule').placeholder='如对手触球前已向场内迈步'
 $('ResultRule').value=plan?.resultRule??(code()==='T31'?'下一拍成功过网':'')
 $('ResultRule').placeholder='另记同批机会的结果，例如回球进界'
 for(const id of ['Rule','ResultRule']){
   $(id).readOnly=!!plan
   $(id).parentElement.hidden=blocked()
 }
 const versions=db().map((p,i)=>p.skill===skill?[String(i),p.rule+' · '+p.resultRule]:null).filter(Boolean)
 if(!plan)versions.unshift(['','新判据'])
 options($('Rules'),versions);$('Rules').hidden=versions.length<2
 $('Rules').value=plan?String(db().indexOf(plan)):''
 $('New').hidden=!plan||demo||blocked();$('Save').hidden=!!plan||blocked();$('Remove').hidden=!plan||demo||blocked()
 $('Form').hidden=blocked()
 put('Metric',guidance()+(blocked()?'':plan?' 已锁定两项判据，换标准请另建草稿。':' 请核对动作与结果判据，保存后锁定。'))
 storageText();showTrend(true)
}
function draft(){
 if(blocked())return null
 if(plan)return plan
 const rule=normalize($('Rule').value),resultRule=normalize($('ResultRule').value)
 if(!rule||!resultRule){notice('请分别填写可核对的动作和结果判据。');$(!rule?'Rule':'ResultRule').focus();return null}
 if(db().some(p=>p.skill===skill&&p.rule===rule&&p.resultRule===resultRule)){notice('已有相同判据，请切换到原草稿。');return null}
 return {skill,rule,resultRule,rows:[]}
}

function dailyCounts(rows){
 const days=new Map()
 for(const r of rows.filter(paired)){
   const day=days.get(r.date)??{date:r.date,total:0,ok:0,result:0,skip:0}
   for(const k of ['total','ok','result','skip'])day[k]+=r[k]
   days.set(r.date,day)
 }
 return [...days.values()].filter(d=>d.total>0)
}
function difference(first,last,k){
 const delta=100*(rate(last,k)-rate(first,k))
 if(delta===0)return '持平'
 const amount=Math.abs(delta)<.05?'不足 0.1':String(+Math.abs(delta).toFixed(1))
 return (delta>0?'增加 ':'减少 ')+amount+' 个百分点'
}
function plot(days,ready){
 const el=$('Graph');el.replaceChildren()
 if(!days.length){
   const msg=document.createElement('div');msg.className='gp4Empty'
   msg.textContent=blocked()?'仅保留历史明细。':'暂无样本。请核对动作和结果，记下同一批有效机会。'
   if(!demo&&!blocked()){
     const go=document.createElement('button');go.type='button';go.textContent='查看 6 周训练与实战样例 →';go.onclick=()=>switchView(true)
     msg.append(go)
   }
   el.append(msg);return
 }
 // Dates have been validated and counts are integers. Free text uses textContent.
 const cell=(row,k)=>'<td>'+fraction(row,k)+(ready?'<span class="gp4Meter" style="width:'+100*rate(row,k)+'%"></span>':'')+'</td>'
 el.innerHTML='<table aria-label="最近六个有效日期"><thead><tr><th>活动日期</th><th>动作 / 有效</th><th>结果 / 有效</th></tr></thead><tbody>'+
 days.slice(-6).map(row=>'<tr><td>'+row.date+'</td>'+cell(row,'ok')+cell(row,'result')+'</tr>').join('')+'</tbody></table>'
}
function showTrend(reset=false){
 const source=activeRows(),contexts=[...new Set(source.map(r=>r.context))],k=kinds()
 if(!contexts.includes(condition))condition=source.at(-1)?.context||''
 for(const b of $('Kinds').children)b.setAttribute('aria-pressed',b.dataset.kind===kind)
 options($('Cond'),contexts.map(v=>[v,v]));$('Cond').value=condition;$('Cond').hidden=!contexts.length
 options($('Known'),contexts.map(v=>[v,v]))
 const rows=source.filter(r=>r.context===condition),days=blocked()?[]:dailyCounts(rows),first=days[0],last=days.at(-1)
 const remaining=plan?.rows.filter(r=>r.kind!==kind).length||0
 const ready=!trainingOnly()&&days.length>=3&&first.total>=10&&last.total>=10
 const skips=rows.filter(paired).reduce((sum,r)=>sum+r.skip,0)
 const missing=rows.filter(r=>!paired(r)).length
 put('Scope',(demo?'模拟':'本人手填')+' · '+k+' '+source.length+' 条，'+(kind==='train'?'实战':'训练')+'另有 '+remaining+' 条。不同条件和判据分开。')
 $('Stats').hidden=!last
 $('Stats').replaceChildren()
 $('Advice').toggleAttribute('data-neutral',!ready)
 let advice=''
 if(last){
   const endpoints=days.length>1?[first,last]:[first]
   $('Stats').innerHTML=endpoints.map(r=>'<div>'+r.date+'<b>动作 '+fraction(r)+(ready?' · '+pct(r,'ok'):'')+'</b><b>结果 '+fraction(r,'result')+(ready?' · '+pct(r,'result'):'')+'</b><small>另排除 '+r.skip+units()+'</small></div>').join('')
   if(trainingOnly())advice='仅教学。这里展示练习明细，不推断专项能力。'
   else if(!ready)advice='可比日期或机会偏少。至少 3 个有效日期，且首末日各有 10 次有效机会，才提示变化方向。'
   else advice='首末有效日对照，动作达标率'+difference(first,last,'ok')+'，结果达标率'+difference(first,last,'result')+'。只能描述差异，不能推断原因。'
 }else if(blocked())advice='术语待核，不作判定。'
 else if(rows.length)advice='暂无样本。请补充可判的双指标记录。'
 else if(kind==='play'&&remaining)advice='训练成绩不能代替比赛结果。请单独建立实战基线。'
 put('Advice',advice)
 put('Explain',blocked()?'':(rows.length?'同日按次数合并，共 '+days.length+' 个有效日期，另排除 '+skips+units()+'。'+(days.length>6?'表格仅列最近 6 个有效日期。':'')+
 (missing?'旧版单指标 '+missing+' 条仅供回看，修改时先核对两项判据。':''):'同一档案只记本人。换搭档、压力、喂球难度、目标区或机位时，请另填条件。'))
 plot(days,ready)
 put('LogTitle','当前条件 · '+k+' '+rows.length+' 条')
 $('Undo').hidden=!undoList().length
 const history=$('History');history.replaceChildren()
 if(!rows.length){const p=document.createElement('p');p.className='gp4Sub';p.textContent='保存后可在这里核对每次记录。';history.append(p)}
 for(const r of rows.slice().reverse()){
   const row=document.createElement('div');row.className='gp4Record'
   row.innerHTML='<div><em>'+r.date+'</em></div><div><b></b><p></p></div><div class="gp4Actions"><button type="button" class="gp4Link">修改</button><button type="button" class="gp4Link">删除</button></div>'
   row.querySelector('b').textContent=(blocked()?'旧记录 · ':'')+counts(r)+' · 排除 '+r.skip+units()
   row.querySelector('p').textContent=r.context+(r.memo?' · '+r.memo:'')
   const [edit,remove]=row.querySelectorAll('button')
   edit.hidden=remove.hidden=blocked()
   edit.onclick=()=>{editing=r;resetForm(r);$('Form').scrollIntoView({block:'center'});$('OK').focus({preventScroll:true})}
   remove.onclick=()=>{if(confirm('删除 '+r.date+' 的这条'+k+'记录？可撤销。')){remember();plan.rows.splice(plan.rows.indexOf(r),1);editing=null;persist();showTrend(true)}}
   history.append(row)
 }
 if(reset){editing=null;resetForm()}
}
function resetForm(row){
 put('Entry',row?'修改'+kinds()+'记录':'记一次'+kinds())
 put('Submit',row?'保存修改':demo?'添加模拟记录':'保存'+kinds()+'记录')
 $('Cancel').hidden=!row;put('FormError','')
 $('Date').max=dateToday();$('Date').value=row?.date||dateToday()
 put('Who',kind==='train'?'训练条件 · 同条件合并':'对手编号与场景 · 同条件合并')
 $('Context').placeholder=kind==='train'?'如定点喂球 · 中速':'如单打 · 对手 02 · 被动接球'
 $('Context').value=row?.context||condition
 $('OK').value=row?.ok??'';$('Result').value=row?.result??'';$('Total').value=row?.total??'';$('Skip').value=row?.skip??0;$('Memo').value=row?.memo||''
 calc()
 if(row&&!paired(row))put('Calc','旧版单指标已暂填在动作栏。请先核对两项判据及原始记录，无法核实请取消修改。')
}
function readForm(){
 return {date:$('Date').value,kind,context:normalize($('Context').value),ok:$('OK').valueAsNumber,result:$('Result').valueAsNumber,total:$('Total').valueAsNumber,skip:$('Skip').valueAsNumber,memo:$('Memo').value.trim()}
}
function calc(){
 const r=readForm()
 put('Calc',[r.ok,r.result,r.total,r.skip].every(validNum)?r.ok>r.total||r.result>r.total?'达标次数超过了有效次数，请检查。':counts(r)+' · 另排除 '+r.skip+units():'')
}
function switchView(toDemo){
 if(toDemo===demo)return
 demo=toDemo;notice('');showSkill(db()[0]?.skill||example)
}
function card(){
 const lines=['羽迹  /  '+code()+' · '+tier()+' · '+skill,entry().cue,'本人手填草稿 · 未绑定正反原片证据','上场练习',entry().drill,'','动作与结果',normalize($('Rule').value),normalize($('ResultRule').value),'复测手记','日期 __________    训练 / 实战','条件或对手 ____________________','动作 ___  结果 ___  共用有效 ___ '+units(),'另排除 ___ '+units()+'   原因 __________','可判失败保留。任一项看不清则整次排除。',guidance()]
 /* CARD_CANVAS */
}

function init(){
 if(!Array.isArray(window.coachData)||!window.coachData.length)return
 try{
   const src=localStorage.getItem(key)
   if(src){mine=parse(src);local=true}
   else if(localStorage.getItem(oldKey))notice('检测到旧版手记。请用旧版导出备份，再通过「恢复备份」核对导入。')
 }catch{notice('无法读取本机档案。可以先在当前页记录，再导出备份。')}
 window.addEventListener('rallypage',event=>{if(event.detail==='growth')status()})
 $('Views').onclick=e=>{if(e.target.dataset.view)switchView(e.target.dataset.view==='sample')}
 $('Restart').onclick=()=>{if(demo&&confirm('将还原六周样例，不影响本人手填记录。确认还原？')){remember();makeSample();showSkill(example);notice('已还原样例 C，可撤销。')}}
 $('Undo').onclick=undo
 $('Skill').onchange=()=>{notice('');showSkill($('Skill').value)}
 $('Rules').onchange=()=>{notice('');showSkill(skill,db()[+$('Rules').value])}
 $('New').onclick=()=>{showSkill(skill,null);$('Rule').value='';$('ResultRule').value='';$('Rule').focus();notice('新判据单独保存。原有记录保留。')}
 $('Save').onclick=()=>{
   notice('');const p=draft();if(!p||plan)return
   const fields=Array.from($('Form').querySelectorAll('input')).map(el=>[el,el.value])
   remember();db().unshift(p);showSkill(skill,p,false)
   for(const [el,value] of fields)el.value=value
   calc();notice('已保存观察草稿。未关联正反原片，不作为正式专项计划。');persist()
 }
 $('Remove').onclick=()=>{if(plan&&!demo&&!blocked()&&confirm('删除所选判据及其全部 '+plan.rows.length+' 条记录？其他草稿会保留。')){remember();mine.splice(mine.indexOf(plan),1);notice('已移除草稿，可撤销。');persist();showSkill(skill)}}
 $('Lookup').onclick=()=>window.openCoachSkill?.(skill)
 $('Carry').onclick=()=>{if(!demo&&draft())card()}
 $('Kinds').onclick=e=>{const to=e.target.dataset.kind;if(to&&kind!==to){kind=to;condition='';notice('');showTrend(true)}}
 $('Cond').onchange=()=>{condition=$('Cond').value;showTrend(true)}
 $('Cancel').onclick=()=>{editing=null;resetForm()}
 $('Form').oninput=()=>{put('FormError','');calc()}
 $('Form').onsubmit=e=>{
   e.preventDefault();notice('')
   const row=readForm(),reason=checkRow(row)
   if(reason){put('FormError',reason);return}
   const p=draft();if(!p)return
   if(p.rows.some(r=>r!==editing&&Object.keys(row).every(k=>r[k]===row[k]))&&!confirm('当天已有一条完全相同的记录。确定是另一组吗？'))return
   remember()
   if(!plan)db().unshift(p)
   if(editing)Object.assign(editing,row);else p.rows.push(row)
   condition=row.context
   showSkill(skill,p,false)
   put('Calc',(demo?'模拟记录已更新':'已记入手填草稿')+'　'+row.date+' · '+counts(row))
   persist()
 }
 $('Keep').onchange=()=>{
   if(demo)return
   if($('Keep').checked){local=true;persist()}
   else if(confirm('关闭后将移除此版浏览器缓存的手填档案，当前页面中的记录仍会保留。请先导出备份。确定关闭吗？')){
     try{localStorage.removeItem(key);local=false}catch{notice('未能移除本机档案，请检查浏览器存储权限。')}
   }
   storageText()
 }
 $('Backup').onclick=()=>{if(!demo){if(!mine.length){notice('先保存一份草稿或一次记录，再导出备份。');return}download(new Blob([pack()],{type:'application/json'}),'羽迹-手填档案-'+dateToday()+'.json')}}
 $('Load').onclick=()=>{if(!demo)$('File').click()}
 $('File').onchange=async()=>{
   const f=$('File').files[0];$('File').value=''
   if(!f||demo)return
   try{
     const data=parse(await f.text())
     if(demo)return
     if(!data.length)throw Error()
     const count=data.reduce((t,p)=>t+p.rows.length,0)
     if(!confirm('备份包含 '+data.length+' 份草稿、'+count+' 条记录。恢复将替换当前全部手填档案。旧版单指标仅作明细。建议先备份。确认恢复？'))return
     remember();mine=data;showSkill(mine[0].skill);notice('已恢复 '+data.length+' 份草稿、'+count+' 条记录，可撤销。');persist()
   }catch{notice('无法读取这份备份。请使用「成长档案」导出的有效 JSON 文件。原记录已保留。')}
 }
 makeSample();showSkill(mine[0]?.skill||example)
}
window.takeToProgress=name=>{
 window.openTab('growth')
 const found=window.coachData.find(s=>s.name===name)
 demo=false;showSkill(found?.name||mine[0]?.skill||example)
 notice(!found?'没有找到该技术，请在列表中选择。':blocked()?'T53 术语待核，仅保留片段。':plan?'已打开已有手填草稿。':'仅带入「'+name+'」教学卡，未导入示例成绩。')
}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init,{once:true});else init()
})()
