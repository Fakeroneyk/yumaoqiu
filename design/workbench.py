from pathlib import Path


def apply(d):
    a=d.index("const $=s=>document.getElementById('ws'+s)")
    b=d.index('</script>',a)
    s=d[a:b]
    def one(old,new):
        nonlocal s
        if s.count(old)!=1: raise ValueError('工作台锚点 '+old[:50])
        s=s.replace(old,new)
    start=s.index(' const canonical=[],claimed=[],owned=new Map()')
    s=s[:start]+""" const {canonical,owned,conflicts}=windowsForReview()
 const pending=s=>conflicts.has(s)||s.override==null||!fmt(s)
 const unique=[...new Set(canonical.filter(s=>owned.get(s).length).map(fmt).filter(k=>k>0&&k<4))]
 const unclear=canonical.filter(pending).length
 health(canonical,owned,pending)
 const a=segment()
 set('Verdict',conflicts.size?'重叠冲突 · 待核':unique.length>1?(unclear?'多类候选 · 待核':'已确认混合场景'):unique.length?name[unique[0]]+(unclear?' · 有待确认片段':''):unclear?'场景待确认':segments.length?'已跳过':'准备分析')
 """+s[s.index("set('Explain',a?",start):]
    one("段待确认'+(segments.some", "段待确认'+(conflicts.size?'　·　'+conflicts.size+' 段有重叠冲突。重叠处不汇总，请将一侧改回自动，必要时手动确认另一侧。':'')+(segments.some")
    one("><b>'+clock(s.start)", "><b>'+(conflicts.has(s)?'冲突 · ':'')+clock(s.start)")
    one("function health(pool,owned){","function health(pool,owned,pending){")
    one("rows.filter(r=>!fmt(r))","rows.filter(r=>pending(r.s))")
    one("if(!owned.get(next).includes(snap))","if(owned.get(next).length&&!owned.get(next).includes(snap))")
    one("else if(rep.length&&", """else if(!near.length||!far.length){
  reason=rep.length?'观察到单侧重复移动。可能为训练或远端漏检，请核对。':'仅见单侧活动，请检查漏检或遮挡。'
 }else if(rep.length&&""")
    one("""}else if(!near.length||!far.length){
  reason='只有一侧在活动且缺乏重复练习证据，无法区分训练与拍摄不全。'
 ""","")
    one("（按人次）","（仅按已检测人次，不能反映漏检）")
    one("function stop(){","function stop(){\n stopAtLoad=true;cancelProbe()")
    one("function remove(){","function remove(){\n mediaReady=false;changes.length=0;mediaControls()")
    start=s.index('function importFile(f){')
    s=s[:start]+Path(__file__).with_suffix('.js').read_text(encoding='utf8')+'\n'+s[s.index("$('Drop').ondragover",start):]
    one("if(!fine){segments=[];", "if(!fine){if(segments.length){changes.length=0;marks.forEach(m=>m.review=true)}segments=[];")
    one("if(kind==='fine'&&segments.some", "const requestedTime=v.currentTime\n if(kind==='fine'&&segments.some")
    one("const startAt=Math.min(v.currentTime,", "const startAt=Math.min(requestedTime,")
    one("if(i>=0){seg.override=segments[i].override;", "remember(true);invalidate(seg)\n   if(i>=0){invalidate(segments[i]);seg.override=segments[i].override;")
    one("精扫完成，保留已有片段。","精扫完成，区间内旧记录待核。可撤销本次精扫。")
    one("!marks.length&&!segments.some(edited)||confirm('继续将清空本次手动记录，建议先导出 JSON。是否继续？')","!marks.length&&!changes.length&&!segments.some(edited)||confirm('继续将清空本次手动记录和撤销历史。JSON 只能恢复已导出的标记。是否继续？')")
    one("set('Status',fine?", "markList();mediaControls();set('Status',fine?")
    one("重新抽样将替换片段、选人和改判，保留标记。是否继续？", "重扫将重置片段、选人、改判与撤销历史，保留标记并列为待核。JSON 仅能恢复标记。继续吗？")
    one("!segments.some(edited)||confirm('重扫", "!(segments.some(edited)||marks.length||changes.length)||confirm('重扫")
    one("segments[i].override=e.target.value===''?undefined:+e.target.value;loadSeg(i)", "remember();invalidate(segments[i]);segments[i].override=e.target.value===''?undefined:+e.target.value;loadSeg(i);markList();set('ReadMsg','片段已改判，区间内旧记录待核，可撤销。')")
    one("b.onclick=()=>{fn();classify(a);", "b.onclick=()=>{remember();invalidate(a);fn();classify(a);markList();set('ReadMsg','身份已变更，旧标记待核。可撤销。');")
    one("for(const m of marks)if(m.skill", "for(const m of marks)if(eligible(m)&&m.skill")
    one("b.textContent=[m.player,m.skill", "b.textContent=[labelFor(m),m.player,m.skill")
    one("del.onclick=()=>{marks.splice(i,1);markList()}", """del.onclick=()=>{remember();marks.splice(i,1);markList();set('ReadMsg','已移除标记，可撤销。')}""")
    one("item.append(del);marksEl.append(item)", "item.append(del,clipEditor(m));marksEl.append(item)")
    one("function markList(){", "function markList(){\n mediaControls()")
    one("marks.forEach(a=>group[a.outcome]=(group[a.outcome]||0)+1)", "marks.forEach(a=>{const key=window.rallyTier(a.skill)==='仅教学'?'仅教学片段':a.outcome;group[key]=(group[key]||0)+1})")
    one("Object.entries(group).map", "'手工观察 · 非比分　'+Object.entries(group).map")
    start=s.index(" seqToken++;v.pause()\n const t=v.currentTime,f=snap")
    s=s[:start]+""" if(!validMedia())return set('ReadMsg','请先载入可播放的原片。')
 seqToken++;v.pause()
 const t=Math.min(v.duration,ms(v.currentTime)/1000),owner=ownerAt(t)
 const player=owner?.primary?(owner.fine?'精扫 ':'片段 ')+clock(owner.start)+' 主角 P'+owner.primary:''
 """+s[s.index("const outcome=$('Outcome')",start):]
    start=s.index(" if(reasons[outcome]){\n  const existing")
    s=s[:start]+""" Object.assign(item,{start:Math.max(0,t-8),end:Math.min(v.duration,t+3),tag:'想重看'})
 const overlaps=reasons[outcome]?marks.filter(x=>reasons[x.outcome]&&nearMark(x.t,t)):[]
 if(overlaps.length>1)return set('ReadMsg','与多条标记冲突，保留原记录。请分别核对 '+overlaps.map(m=>m.t.toFixed(3)+' 秒').join('、'))
 if(overlaps.length&&!confirm('同一时刻已有比赛观察，是否替换？可撤销。'))return
 if(!overlaps.length&&marks.some(x=>Math.abs(x.t-t)<.04&&x.skill===item.skill&&x.outcome===item.outcome&&x.player===item.player&&x.note===item.note))return set('ReadMsg','重复标记已跳过。')
 if(!overlaps.length&&marks.length>=6000)return set('ReadMsg','本页最多 6000 条，请先导出。')
 remember()
 if(overlaps.length)marks.splice(marks.indexOf(overlaps[0]),1)
 marks.push(item);set('ReadMsg','已保存手工观察 · '+labelFor(item)+'。可撤销。')
 """+s[s.index('marks.sort((a,b)=>a.t-b.t)',start):]
    one("marks.filter(m=>reasons[m.outcome])", "marks.filter(m=>reasons[m.outcome]&&eligible(m))")
    one("const skillSet=[...new Set(marks.map(x=>x.skill))]", "const skillSet=[...new Set(marks.flatMap(x=>[x.skill,x.tag]))]")
    one("if(!a.length){set('Summary','');return}", "if(!a.length){set('Summary',marks.length?'仅手工观察。未确认比赛、归属变更或恢复的记录不汇总，不计比分。':'');return}")
    one("每分只标一次 · 不自动补全比分","仅展示已确认比赛区间的观察条数 · 未绑定回合，不是比分")
    one("until=Math.min(v.duration,mark.t+2)","until=reviewWindow(mark)[1]")
    one("v.currentTime=Math.max(0,mark.t-4)", "v.currentTime=reviewWindow(mark)[0]")
    one("x==='全部'||x===m.skill||x===m.outcome","(x==='全部'||x===m.skill||x===m.outcome||x===m.tag)&&(m.tag!=='跳过'||x==='跳过')")
    one("$('Live').scrollIntoView({block:'start'});playAt(0)", "if(!playlist.length)return set('ReadMsg','当前筛选没有可播放的片段。');$('Live').scrollIntoView({block:'start'});playAt(0)")
    one("if(!source)return\n try{","if(!source||!validMedia())return\n try{")
    one("map(({t,player,skill,outcome,note,situation,reason})=>{","map(({t,player,skill,outcome,note,situation,reason,start,end,tag})=>{")
    one("t>v.duration+.1","t>v.duration")
    one("return {t,player:player.slice", """start??=Math.max(0,t-8);end??=Math.min(v.duration,t+3);tag??='想重看'
  if(!Number.isFinite(start)||!Number.isFinite(end)||start<0||start>=end||start>t||end<t||end>v.duration||!['好球','想重看','跳过'].includes(tag))throw Error('片段区间或标签无效，已保留原标记。')
  return {t,start,end,tag,review:true,player:player.slice""")
    one("m.t-scoring[i-1].t<.44999","nearMark(m.t,scoring[i-1].t)")
    one("if(marks.length&&!confirm('用文件中的 '+recovered.length+' 条标记替换当前标记？'))return", """if(!confirm('本演示未验证完整内容指纹。同名、同大小和时长仍可能是不同原片。请核对原片，确认用 '+recovered.length+' 条待核观察替换当前 '+marks.length+' 条？'))return set('ReadMsg','已取消恢复，保留当前记录。')
 remember()""")
    one("window.addEventListener('pagehide',()=>v.pause())", "window.addEventListener('pagehide',()=>v.pause());mediaControls()")
    one("typeof v==='number'?+v.toFixed(5):v","typeof v==='number'&&!['start','end','t','duration'].includes(k)?+v.toFixed(5):v")
    d=d[:a]+s+d[b:]
    d=d.replace('<p id="wsError"', '<button id="wsCancelProbe" class="plain" hidden>取消读取</button><p id="wsError"')
    d=d.replace('<b>我的标记</b>', '<b>我的标记</b><button class="plain" id="wsUndoMark" disabled>撤销上一步</button>')
    d=d.replace('下方仅汇总已标记片段，比赛得失与训练达标分开计算。刷新前请导出 JSON。','按 M 保存当前回合（前 8 后 3 秒）。手标只作观察，先在片段中确认用途。改类或换人后旧标记待核。可撤销最近 40 步。刷新前请导出 JSON，恢复仅带回待核标记。')
    d=d.replace('<span class="wsQuiet">每球前 4 秒至后 2 秒</span>', '<select id="wsWindow" aria-label="连播范围"><option value="quick">关键拍快看 · 前 4 后 2 秒</option><option value="rally">回合片段 · 使用已保存区间</option></select>')
    return d
