"""D2: patch pinned prose and append implementation notes to the existing offline chapters."""
from pathlib import Path
from html import escape
import csv
import re


def commands():
    def rows(name):
        source=Path(__file__).with_name(name+'.tsv').read_text(encoding='utf8')
        return list(csv.reader(source.splitlines(),delimiter='\t'))
    header,*body=rows('contracts')
    if [r[0] for r in body]!=[r[0] for r in rows('requirements')[1:]]:
        raise ValueError('接口和需求编号不一致')
    entries=[]
    names=set()
    for key,method,parameters,effect in body:
        for word in method.split(' / '):
            if not re.fullmatch('[a-z]+[.][a-z]+',word) or word in names:
                raise ValueError(word)
            names.add(word)
        link=f'<a class="ref" href="#{escape(key)}">{escape(key)}</a>'
        fields=[link,escape(method),escape(parameters),escape(effect)]
        entries.append('<tr>'+''.join(f'<td data-caption="{escape(c)}">{f}</td>' for c,f in zip(header,fields))+'</tr>')
    title=''.join(f'<th scope="col">{escape(c)}</th>' for c in header)
    return f'<div class="table"><table><thead><tr>{title}</tr></thead><tbody>{"".join(entries)}</tbody></table></div>'


def apply(text):
    def replace(old,new):
        nonlocal text
        if text.count(old)!=1:
            raise ValueError('技术锚点 '+old[:48])
        text=text.replace(old,new,1)
    replace('候选方案为 Tauri 2 + 系统 WebView。Tauri 负责把界面封装为桌面应用并通过受控命令访问本机文件。',
            'Windows x64 上采用 C# WinForms 与 WebView2。宿主负责窗口、系统选择器和受限媒体流，网页仅使用受控命令。')
    replace('按时间戳抽帧，必要时生成较小的 H.264 预览。','按时间戳抽帧。首帧、音轨或跳转不兼容时，生成可重建的 H.264 预览。')
    replace('独立工作进程加载本机人体姿态、场地与球体模型。','独立工作进程执行本机姿态推理、场地几何和球体候选检测。')
    replace('统一用媒体毫秒时间。裁剪版或变速版需要单独映射。',
            '保留源流序号、原始 PTS 与 time_base。以首个显示帧为原点，减去其 PTS 后用精确有理数判段与定位。仅显示时向下取整到非负毫秒，不从显示值反推帧。手录毫秒标注保留原精度。裁剪版或变速版需要单独映射。')
    replace('连续 3 次失败转入待处理。','首次失败后最多再试 3 次，仍失败转入待处理。')
    replace('只信任连续有效的部分。','连续进度停在首个空缺前。分别保留后续完整段，校验依赖后补缺。')
    replace('再原子替换为正式文件，最后提交任务清单。','再改为唯一正式名。最后发布递增编号清单，禁止原地覆盖。')
    replace('确认原片存在、来源可重新获取且没有活跃写入后才移除。','不属于过期缓存。能续传时保留，先核对源并恢复导入。')
    replace('仅处理应用登记的暂存文件。遇到路径链接或未知目录跳过并提示。','无法续传时隔离并报告。遇到路径链接或未知目录跳过并提示。')
    replace('将来场次很多时可以增加可重建的 SQLite 索引','使用可重建的 SQLite 索引')
    replace('├─ manifest.json                  格式版本、档案编号、清单和校验信息',
            '├─ manifest.json                  不变的档案编号与容器格式\n├─ commits/                        每次提交一个新编号清单，载明生效对象\n├─ matches/                        场次、局、回合、机位对齐与结算修订')
    replace('├─ item.json                    时长、日期、条件、来源方式、选用版本','├─ items/                       时长、日期、条件及来源修订，选用版本见提交清单')
    replace('├─ run.json                  模型摘要、参数、状态与连续检查点','├─ revisions/                模型摘要、参数、状态与检查点的历次修订')
    source=Path(__file__).with_suffix('.html').read_text(encoding='utf8')
    if source.count('@@COMMANDS@@')!=1:
        raise ValueError('缺失核心接口表')
    source=source.replace('@@COMMANDS@@',commands())
    blocks=re.split(r'^<!-- chapter:(\w+) -->[ \t]*$',source,flags=re.M)
    if blocks[0].strip() or blocks[1::2]!=['system','jobs','evidence','memory','models','files','contracts','accept']:
        raise ValueError('技术补充章节顺序或数量错误')
    for key,body in zip(blocks[1::2],blocks[2::2]):
        start=text.index('<section id="'+key+'"')
        end=text.index('</section>',start)
        location=text.index('<footer>',start,end)
        text=text[:location]+body.strip()+'\n'+text[location:]
    return text
