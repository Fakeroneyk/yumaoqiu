"""Reproducible offline review builds. Only reads hash-pinned originals."""
import csv
import hashlib
import json
import os
import re
import sys
import tempfile
from html import escape, unescape
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT/'design'
OUT = ROOT/'out'/'v1.1'
sys.path.insert(0,str(SRC))
PIN = {
    '产品设计': '193f34a1cb5ec3896baaf83232fae9996f0db6b69bcca2cc56203ef264907d2e',
    '技术设计': 'ccd9398f043420e18dbc424a65d5e4d845182dd18c4687e7483a880d55b00cee',
    '交互Demo': 'f2bc9dc4408110311296741380a8891f66e3f7bd4f1a41ab186039663c3796c1',
}
GATES = ('按整场和场馆隔离，双人独立标注后仲裁。单打、双打、训练各至少 20 段，'
         '按每类真值时长计，自动判为三类之一的时长占比 ≥80%，其中正确时长占比 ≥90%。'
         '拒判、未扫与误跳过仍占覆盖分母，训练误计比赛分须为零。'
         '至少 10 局完整人工核对录像，时间交并比 ≥0.5 一一匹配，完整回合召回 ≥90%。'
         '自动定分覆盖 ≥70%（匹配到的自动定分回合数除以全部应计真值回合数），'
         '胜方正确 ≥98%（正确匹配数除以全部自动定分输出，重复或多报也计入分母）。'
         '核前冻结预测，人工复核后逐局对平。20 组定点训练中至少 18 组有效尝试数误差 ≤1。'
         '分母为零时待验证。进阶单测 100 次可见击球，至少 90 次误差 ≤0.1 秒。')
SKILL_NOTE = ('技术卡的组数和球数是计划量。无效喂球和看不清的机会单列，实际达标率按本人可判的有效尝试计算，'
              '真实失败保留。无有效尝试显示暂无样本。仅教学项目没有自动评分，T53 术语待确认，仅留片段。')
def load(name):
    return (SRC/name).read_text(encoding='utf-8')


def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError(f"锚点数量 {s.count(old)}，预期 1：{old[:95]}")
    return s.replace(old,new,1)


def sources():
    docs = {}
    for kind, digest in PIN.items():
        raw = (ROOT/f'羽迹-v1.0-{kind}.html').read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError('基线不一致 '+kind)
        docs[kind] = raw.decode('utf8').replace('\r\n','\n')
    return docs


def skill_index(t):
    index = {}
    for code,name,level,dl in re.findall(r'<summary><span class="mono">(T\d\d)</span>　(.*?)<small>.*? · (.*?)</small></summary><dl>(.*?)</dl>',t):
        fields = dict(re.findall(r'<dt>(.*?)</dt><dd>(.*?)</dd>',dl))
        if len(fields)!=7 or not all(fields.values()):
            raise ValueError(code)
        index[unescape(name)] = [code,level,fields]
    if [item[0] for item in index.values()] != [f'T{i:02}' for i in range(1,74)]:
        raise ValueError('技术索引错位')
    return index


def common(s, index):
    data = json.JSONDecoder().raw_decode(s.split('const skills=window.coachData=',1)[1])[0]
    if [x['name'] for x in data] != list(index):
        raise ValueError('技术字典顺序或内容已变化')
    for row in data:
        code, level, fields = index[row['name']]
        for key,title in zip(['look','risk','view','cue','drill','metric'],['观察点','易混淆','建议机位','动作口令','练习','复测']):
            if row[key] != unescape(fields[title]):
                raise ValueError(f'{code} {key}')
    meta = {name:[code,level,fields['取证条件']] for name,(code,level,fields) in index.items()}
    a,b = s.index('function grade(s){'),s.index("let cat='后场技术'")
    s=s[:a]+'const evidence11='+json.dumps(meta,ensure_ascii=False)+'\nwindow.rallyTier=name=>evidence11[name]?.[1]??"待核"\nfunction grade(s){const [id,level,need]=evidence11[s.name]||["未登记","待核","资料待核"];return id+" · "+level+"　取证要求："+need+"。仅描述规划能力"}\n '+s[b:]
    s=once(s,"<small>NO. '+num(cur)", "<small>T'+num(cur)")
    s=once(s,'按参考图可见项目整理。',SKILL_NOTE)
    s=once(s, "return x.cat+' · '+x.name+'\\n'+x.cue", "return grade(x)+'\\n'+x.cat+' · '+x.name+'\\n'+x.cue")
    s=s.replace('建议每堂课专注一至两项。','收藏可多项。正式计划仅选一个目标，需本人两段正反证据。')
    s=s.replace('我的训练清单','我的训练清单 · 教学收藏')
    s=s.replace('「拨腰」暂按推拨至对手腰位理解','「拨腰」术语待确认')
    s=s.replace('至少 3 场口径相同才给趋势结论','至少 3 个有效日期且首末各 ≥10 次同条件有效机会才提示方向')
    s=s.replace('固定案例 · 林舟','样例 B · 独立课堂记录，与个人记忆样例 A 分开 · 林舟')
    s=s.replace('按一次快捷键，截取前 8 秒至后 3 秒','按 M 保存回合片段（前 8 秒至后 3 秒），关键拍快看另用前 4 秒至后 2 秒')
    s=once(s,"const pass=b*stats.total", """if(stats.total<12){
   $('advice').querySelector('h4').textContent='基线还差 '+(12-stats.total)+' 次有效机会'
   $('advice').querySelector('p').textContent='请先补齐 12 次可比机会，暂不判断达标。'
   return
 }
 const pass=b*stats.total""")
    s=once(s,"sort?(b.rate-a.rate||b.bad-a.bad):(b.bad-a.bad||b.rate-a.rate)",
           "sort?(Number(b.n>=6)-Number(a.n>=6)||b.rate-a.rate||b.bad-a.bad||b.n-a.n||a.name.localeCompare(b.name,'zh-CN')):(b.bad-a.bad||b.n-a.n||a.name.localeCompare(b.name,'zh-CN'))")
    s=once(s,"!t.bad?'保持优势':'训练候选'","!lost||!ok?'缺正反例，仅观察':'训练候选'")
    if s.count('label(r)===names(p)')!=2:
        raise ValueError('末拍身份定位失败')
    s=s.replace('label(r)===names(p)', '!r.pending&&r.events.at(-1)?.[0]===p&&(r.k===1||r.k===2)')
    s=once(s,'Math.round(n/d*100):0\nconst clock','Math.round(n/d*100):null\nconst clock')
    for col in ['a','b']:
        s=once(s,f"stats.p{col}+'%'",f"stats.valid?stats.p{col}+'%':'暂无样本'")
    s=once(s,'  const v=counts(row)\n',"""  const v=counts(row)
  if(!v.valid)return '<button type="button">第 '+(i+1)+' 组 · 暂无样本</button>'
""")
    s=once(s,"set('Change','末组对比首组，'", "set('Change',!first.valid||!last.valid?'首组或末组暂无样本，暂不比较。':'末组对比首组，'")
    s=once(s,'const need=v.pa<75',"""if(!v.valid){
   set('Next','本组暂无样本');set('Advice','仅列排除记录，请补拍或复核。');showSlot(0);return
 }
 const need=v.pa<75""")
    return s


def requirements():
    rows=list(csv.DictReader(load('requirements.tsv').splitlines(),delimiter='\t'))
    if len(set(r['编号'] for r in rows))!=len(rows) or len(rows)!=16:
        raise ValueError('首版需求应有 16 条')
    cards, tech = [], []
    trace=['# 首版追踪矩阵','', '每行是功能开发与验收工作包，均依赖 D3，优先级 P1，隐私、恢复和数据保护 P0。实现前另立子任务。'
           '产品、技术、演示栏是离线三件套中的锚点。用例需要真实实现另验，演示证据不能替代。','',
           '|需求|任务与用例|主责与依赖|产品 / 技术 / 演示|正常验收|异常与边界|状态与证据|',
           '|---|---|---|---|---|---|---|']
    for i,r in enumerate(rows,101):
        code,name,ms,owner,dep,p,t,d,normal,edge=map(escape,r.values())
        cards.append(f'<details class="rlCheck"><summary>{code}　{name}</summary><p>{normal}</p><p>{edge}</p><a href="#{p}">产品说明</a><a href="./羽迹-v1.1-技术设计.html#{code}">TEST-{i}</a><a href="./羽迹-v1.1-交互Demo.html#{d}">查看演示</a></details>')
        tech.append(f'<tr id="{code}"><td data-caption="场景"><a class="ref" href="#{t}">{code}</a><a class="item" href="#{t}">{name}</a></td><td data-caption="正常验收">TEST-{i}　{normal}</td><td data-caption="异常与边界">{edge}</td></tr>')
        trace.append(f'|{code} {name}|{ms} · TASK-{i} · TEST-{i}|{owner} · {dep}|{p} / {t} / {d}|{normal}|{edge}|未实施，待独立验证|')
    return '\n'.join(cards),'\n'.join(tech),'\n'.join(trace)+'\n'


def revise(*, draft_labels=True):
    docs=sources()
    p,t,d=docs.values()
    index=skill_index(t)
    cards, tech, matrix = requirements()
    p,d=common(p,index),common(d,index)
    page=load('product.html').replace('@@CASES@@',load('scoring.html')+cards).replace('@@GATES@@',GATES)
    p=once(p,'<small>产品决策</small>','<a href="#rules11">首版验收 · 16 项</a><small>产品决策</small>')
    p=once(p,'<main class="wrap">','<main class="wrap">'+page)
    p=once(p,'<strong>设计基线</strong>','<strong>产品复审稿　·　<a href="#rules11">核对首版 16 项与异常处理 ↗</a></strong>')
    p=once(p,'未达标时保留人工标记。','未达标仍可人工标记，正式验收保持阻塞。')
    p=p.replace('以下是假设的两次实战记录','样例 A 为独立模拟的两次实战记录')
    p=p.replace('重发、死球、剪断片段不强补比分。','重发不计分，死球仍须核实结束原因，剪断片段不强补比分。')
    for key in ['features','logic','plan']:
        block=r'<section [^>]*id="'+key+r'"[^>]*>.*?</section>'
        match=re.search(block,p,re.S)
        old=re.search(block,d,re.S)
        if not match or not old: raise ValueError(key)
        d=once(d,old.group(),match.group().replace('href="#archive"','href="#localhub"'))
    d=once(d,'羽迹 RallyLens 2.0','羽迹 RallyLens v1.1')
    d=once(d,'b.l-a.l||b.rs.length-a.rs.length)',"b.l-a.l||b.rs.length-a.rs.length||a.k.localeCompare(b.k,'zh-CN'))")
    d=once(d,'b.l/b.rs.length-a.l/a.rs.length||b.l-a.l)',"b.l/b.rs.length-a.l/a.rs.length||b.l-a.l||b.rs.length-a.rs.length||a.k.localeCompare(b.k,'zh-CN'))")
    d=once(d,'<small>我的录像</small>','<small>我的录像 · 复审稿</small>')
    d=once(d,'本机检测场景与骨骼，标记关键球，找出反复丢分的原因。','本机抽样检测人体。原片请手动标记，比分为独立示例。')
    d=once(d,"$('Clear').onclick=()=>{pending=null;", "$('Clear').onclick=()=>{if(!confirm('清除 A、B 两侧全部画线与未完成标注？此操作无法撤销。'))return;pending=null;")
    d=once(d,'events:r.events.map(([i,a])=>[names(i),a])','events:r.events.map(([i,a])=>[names(i),a,i])')
    d=once(d,'const side=people.indexOf(player)\n const own=name=>name===player||Boolean(+d&&side!==-1&&people[side^1]===name)','const own=id=>Number(id)===Number(p)||Boolean(+d&&Number(id)===(Number(p)^1))')
    d=once(d,'findIndex(([name])=>!own(name))','findIndex(([, ,id])=>!own(id))')
    d=once(d,'!own(r.events[ix+1][0])','!own(r.events[ix+1][2])')
    t=once(t,'v1.0 设计基线','v1.1 复审草案')
    t=once(t,'教练卡应至少提供一个可回看的例子，有相反结果时优先成对展示。','单例仅留观察草稿。正式针对性计划须绑定同条件、结果相反的两段本人证据。')
    t=once(t,'<h3>功能验收清单</h3>',load('scoring.html')+f'<h3>首版功能验收清单 · 16 项</h3><p>{GATES}</p>')
    a=t.index('<tr id="L01">')
    t=t[:a]+tech+t[t.index('</tbody>',a):]
    t=t.replace('如何验证</th><th scope="col">建议通过条件','正常验收</th><th scope="col">异常与边界')
    t=once(t,'按可以观察到的证据分为三档。',SKILL_NOTE+'按可以观察到的证据分为三档。')
    t=__import__('technical').apply(t)
    for mod in ['workbench','plan','growth','hub','review_flow']:
        d=__import__(mod).apply(d)
    result={}
    for kind,s in zip(PIN,[p,t,d]):
        s=once(s,'</head>','<style>'+load('common.css')+'</style></head>')
        s=s.replace('v1.0','v1.1')
        if draft_labels:  # Preserve the exact historical review inputs, including BUG-029.
            s=s.replace('</title>',' · 复审草案</title>')
        result['羽迹-v1.1-'+kind+'.html']=s
    return result,matrix


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids=set()
        self.links=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if a.get('id'):self.ids.add(a['id'])
        if tag=='a' and a.get('href','').startswith(('#','./')):
            self.links.append(a['href'])


def validate(result):
    pages={}
    for kind,s in result.items():
        page=Links()
        page.feed(s)
        page.close()
        pages[kind]=page
    errors=[]
    for name,page in pages.items():
        for link in page.links:
            f,_,anchor=link.partition('#')
            target=pages.get(f.removeprefix('./') or name)
            if not target or (anchor and anchor not in target.ids):
                errors.append((name,link))
    if errors:raise ValueError(errors)
    print('links',sum(len(p.links) for p in pages.values()))


def write_derived(target, data):
    if target.exists() and target.read_bytes() == data:
        return
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix='.tmp', delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, target)


if __name__=='__main__':
    result,matrix=revise()
    validate(result)
    OUT.mkdir(parents=True,exist_ok=True)
    for name,text in result.items():
        data=text.encode('utf8')
        write_derived(OUT/name,data)
        print(name,len(data),hashlib.sha256(data).hexdigest()[:16])
    write_derived(ROOT/'docs/06-测试与验收/追踪矩阵.md',matrix.encode('utf8'))
