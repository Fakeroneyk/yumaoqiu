"""TASK-006. Keep the baseline's offline layout, skill defaults and card renderer."""
from html import unescape
import json
from pathlib import Path
import re

SOURCE = Path(__file__).resolve().parent


def _replace(text, anchor, new):
    if text.count(anchor) != 1:
        raise ValueError(f"成长档案锚点已变化 {anchor[:55]}")
    return text.replace(anchor, new, 1)


def _catalog():
    # The main builder has already checked the digest and the full 73-card index.
    tech = (SOURCE.parent / '羽迹-v1.0-技术设计.html').read_text(encoding='utf8')
    tags = re.findall(r'<summary><span class="mono">(T\d\d)</span>　(.*?)<small>.*? · (.*?)</small></summary>', tech)
    if len(tags) != 73:
        raise ValueError('缺少技术级别')
    return json.dumps({unescape(name): [code, tier] for code, name, tier in tags}, ensure_ascii=False)


def apply(d):
    start = d.index('<section id="growth">')
    end = d.index('</section>', start)
    before, section, after = d[:start], d[start:end], d[end:]
    page, script = section.split('<script>', 1)
    tail = script[script.index('</script>'):]
    page = _replace(page, '</style>', """
#gp4 .gp4Fields{grid-template-columns:repeat(2,minmax(0,1fr))}
#gp4 .gp4Goal>label{grid-column:1 / -1}
#gp4 .gp4Goal .gp4Actions{grid-column:1 / -1;justify-content:flex-start}
#gp4 #gp4Rules{max-width:min(100%,340px)}
#gp4 .gp4Stats{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
#gp4 .gp4Stats div{font-size:13px;line-height:1.7}
#gp4 .gp4Stats b{font-size:clamp(15px,1.3vw,20px);white-space:normal;overflow-wrap:anywhere}
#gp4 .gp4Stats small,#gp4 .gp4Record strong{color:#24493d;overflow-wrap:anywhere}
#gp4 #gp4Graph{min-height:0}
#gp4 #gp4Graph table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}
#gp4 #gp4Graph :is(td,th){padding:6px 2px;border-bottom:1px solid var(--line);text-align:right;color:#193b30}
#gp4 #gp4Graph :is(td,th):first-child{text-align:left}
#gp4 #gp4Graph .gp4Meter{display:block;margin:3px 0 0 auto;height:3px;border-radius:3px;background:#007755}
#gp4 #gp4Graph td:last-child .gp4Meter{background:#355fbd}
#gp4 .gp4Record b,#gp4 .gp4Record p{overflow-wrap:anywhere}
#gp4 #gp4Advice[data-neutral]{background:#f3f5f4;color:#435b52}
@media(max-width:500px){#gp4 #gp4Graph table{font-size:12px}#gp4 .gp4Stats small{font-size:11px}}
</style>""")
    page = _replace(page, '这次怎么算达标<input', '动作判据<input')
    page = _replace(page, '<div class="gp4Actions"><select aria-label="切换历史判据"',
                    '<label>结果判据<input id="gp4ResultRule" maxlength="120" autocomplete="off" required></label>\n  '
                    '<div class="gp4Actions"><select aria-label="切换历史判据"')
    page = _replace(page, '>保存计划<', '>保存手填草稿<')
    page = _replace(page, '下载随身练习卡', '下载练习草稿')
    page = _replace(page, '达标次数<input id="gp4OK"', '动作达标<input id="gp4OK"')
    page = _replace(page, '<label>有效次数<input', '<label>结果达标<input id="gp4Result" type="number" min="0" max="99999" inputmode="numeric" required placeholder="如 7"></label>\n      <label>有效次数<input')
    page = _replace(page, '有效次数含达标和未达标。看不清、喂球不合要求的另记排除，不计入分母。',
                    '两项用同一批有效机会。任一项看不清、喂球不合要求或参与者在等待时，整次排除并记录原因。可判定的失误计入有效次数。')
    page = _replace(page, '回看线索或排除原因（选填）', '回看线索或排除原因（有排除时必填）')
    page = _replace(page, '>日期<input', '>活动当地日期<input')
    page = _replace(page, '<p id="gp4Storage"', '<p id="gp4Storage" aria-live="polite"')
    page = _replace(page, '<div id="gp4Advice" class="gp4Sum">', '<div id="gp4Advice" class="gp4Sum" role="status">')
    page = _replace(page, '<h3 id="gp4LogTitle">本项记录</h3>',
                    '<h3 id="gp4LogTitle">本项记录</h3><button type="button" id="gp4Undo" class="gp4Link" hidden>撤销上一步</button>')

    # Data and text layout are not scattered through the new rendering code.
    rules = script[script.index('const rules={'):script.index('let mine=')]
    rules = _replace(rules, "'拨腰':'对方不移动脚步即可在腰位附近接到球'", "'拨腰':''")
    rules = _replace(rules, "'吊上网':'后场吊直线，对手直线放网前已向场内迈步'", "'吊上网':'对手触球前已向场内迈步，训练还需未提前扑网'")
    canvas = script[script.index(" const ctx=document.createElement('canvas')"):script.index('\nfunction init(){')]
    canvas = _replace(canvas, "if(b)download(b,", "if(!b)return alertUser('练习卡导出失败，请稍后重试。');download(b,")
    canvas = _replace(canvas, "'-练习卡.png'", "'-手填草稿.png'")
    controller = (SOURCE / 'growth_ui.js').read_text(encoding='utf8')
    controller = _replace(controller, '/* SKILL_RULES */', rules)
    controller = _replace(controller, '/* SKILL_TIERS */', _catalog())
    controller = _replace(controller, '/* CARD_CANVAS */', canvas.rstrip().removesuffix('}'))
    d = before + page + '<script>\n' + controller + '\n' + tail + after

    # The fixed memory series uses one verified denominator per date. Do not
    # use the switch itself as evidence for a direction or a long-term effect.
    d = _replace(d, "s.extra?'三个日期的同条件记录呈上升趋势。组数仍少，不能据此认定进步来自某次训练。':'目前只有两个日期，先看具体片段，暂不判断长期趋势。'",
                 """new Set(dates.slice(0,a.length)).size>=3&&den>=10?
   '样例 A · 三个有效日期，首末各 '+den+' 次。'+['回动及时','下一拍过网'].map((title,i)=>title+(last[i]===a[0][i]?'持平':last[i]>a[0][i]?'首末比较增加 '+(last[i]-a[0][i])+' 次':'首末比较减少 '+(a[0][i]-last[i])+' 次')).join('，')+'。不能据此认定训练有效。':
   '样例 A · 目前只有两个日期。至少 3 个有效日期且首末各满 10 次，才提示变化方向。'""")
    d = _replace(d, '${prev}/${den} → ${hi}/${den}', '${prev}/${den}　${hi}/${den}')
    return d
