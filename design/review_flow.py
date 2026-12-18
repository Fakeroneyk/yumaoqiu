"""Insert the self-contained doubles reconciliation example after Match."""
from pathlib import Path


def apply(d: str) -> str:
    def asset(ext: str) -> str:
        return Path(__file__).with_suffix('.'+ext).read_text(encoding='utf-8')

    def replace(anchor: str, updated: str):
        nonlocal d
        if d.count(anchor) != 1:
            raise ValueError('比赛核分演示锚点丢失或重复 '+anchor)
        d = d.replace(anchor, updated)

    nav = '<a href="#match"><svg class="i" aria-hidden="true"><use href="#i-grid"/></svg>比赛报告</a>'
    replace(nav, nav+'<a href="#reconcile"><svg class="i" aria-hidden="true"><use href="#i-check"/></svg>比分复核</a>')
    replace('<span class="pill">模拟比赛</span>', '<span class="pill">模拟比赛</span><a href="#reconcile" class="link">另试比分复核 ↗</a>')
    replace('</head>', '<style>'+asset('css')+'</style></head>')
    section = '<section id="match" class="mx">'
    if d.count(section)!=1:
        raise ValueError('找不到比赛报告')
    pos=d.index('</section>',d.index(section))+len('</section>')
    return d[:pos]+'\n'+asset('html')+'\n<script>'+asset('js')+'</script>\n'+d[pos:]
