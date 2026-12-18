"""Link two explicitly reviewed examples to a single simulated T31 practice."""
def apply(d):
    def replace(a,b):
        nonlocal d
        if d.count(a)!=1: raise ValueError('练习计划锚点 '+a)
        d=d.replace(a,b)
    replace("function series(){","""function pair11(){
 const key=[s.actor,s.training?'练习':'实战',s.extra?'08.17':'08.10'].join('/')
 s.pairs11??={}
 return s.pairs11[key]??={seen:[false,false],chosen:false,key}
}
function series(){""")
    replace("function memory(){","""function memory(){
 const pair=pair11(), complete=pair.seen.every(Boolean)
 const confirmPair=pair.seen.map((seen,i)=>btn('seen'+i,(seen?'✓ 已核 ':'核对 ')+'E'+(i+1),'',pair.chosen||s.pick!==i)).join('')
""")
    replace('两图均为虚构示意。','两图均为样例 A 的虚构示意，来自同一人、同一批机会。逐个查看后确认。')
    replace('<span class="rvLabel">NEXT SESSION</span>', '''<div class="rvActions">${confirmPair}</div>
   <p role="status">${pair.chosen?'已锁定本期两段证据与判据。':complete?'正反两例已核，可建立一项示例计划。':'观察草稿 · 还需核对 '+pair.seen.filter(x=>!x).length+' 段证据。'}</p>
   <span class="rvLabel">NEXT SESSION</span>''')
    replace("btn('plan',s.plan?'已加入示例计划 ✓':'加入示例计划','rvDark')","btn('plan',pair.chosen?'撤销加入计划':'加入示例计划','rvDark',!complete)")
    replace("case 'plan':s.plan=!s.plan;s.plans[s.actor]=s.plan;toast(s.plan?'已加入本页示例计划，刷新后复原':'已移出本页示例计划');break", """case 'seen0':case 'seen1':{
  const i=Number(c.at(-1)),pair=pair11()
  if(!pair.chosen&&s.pick===i)pair.seen[i]=!pair.seen[i]
  break
 }
 case 'plan':{
  const pair=pair11()
  if(!pair.seen.every(Boolean))return toast('请先核对两个示例。')
  pair.chosen=!pair.chosen
  toast(pair.chosen?'示例 T31 已绑定 E1 和 E2，不写入个人记录。':'已撤销加入，原判据与示例保留。')
  break
 }""")
    replace('记录前 12 次同类放网，分别看对手触球前是否回动、下一拍是否过网。','取前 12 次同类直线放网，分别看回动与过网。回动至少 8 次，过网率须高于基线。下一次可用上方模拟复测对照。')
    return d
