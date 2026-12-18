"""Replace only the simulation controller. Preserve the memory and growth views."""
from pathlib import Path


def apply(d: str) -> str:
    src = Path(__file__).resolve().parent

    def script(part):
        return (src / f'hub_{part}.js').read_text(encoding='utf-8') + '\n'

    a = d.index("const popup=by('rvDialog')")
    b = d.index("const modelNames=['本机规则'", a)
    c = d.index('const isExternal=i=>', b)
    end = d.index('})()\n</script>', c)
    return (d[:a] + script('local') + d[b:c]
            + script('models') + script('events') + d[end:])
