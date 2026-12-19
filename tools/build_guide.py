"""Build the standalone teaching guide from the two frozen, read-only D3 documents."""
import base64
from collections import Counter
from contextlib import ExitStack
import hashlib
from html import unescape
import json
import os
from pathlib import Path
import re
import sys
import tempfile


ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT / "src/core"))
import rl_files as files


D3 = "docs/06-测试与验收/D3-冻结清单.json"
PIN = "25a3051ca0f27eed734686b2dd6df531d057b4323aa6e57dfb3b6e1bc2b65f16"
PRODUCT = "羽迹-v1.1-产品设计.html"
TECH = "羽迹-v1.1-技术设计.html"
HTML = "羽迹-技术库.html"
UI = "components/rl_guide/"
SOURCES = (D3, PRODUCT, TECH, "tools/build_guide.py", "src/core/rl_files.py",
           UI + "index.html", UI + "guide.css", UI + "guide.js")
CATEGORIES = {"后场技术": 18, "步法": 16, "发接发": 5, "网前技术": 14,
              "中场技术": 4, "反手技术": 7, "进阶技战术": 9}
TIERS = {"自动候选": 42, "需复核": 25, "仅教学": 6}
FIELDS = {"观察点": "look", "易混淆": "risk", "取证条件": "need", "建议机位": "view",
          "动作口令": "cue", "练习": "drill", "复测": "metric"}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "重复键")
    return result


def embedded(text, marker):
    require(text.count(marker) == 1, "产品数据定位失败")
    # The frozen assignments are each a single, complete JSON literal.
    literal = text.partition(marker)[2].partition("\n")[0]
    return json.loads(literal, object_pairs_hook=unique)


# Consume every element in each category, including all seven nonempty fields.
# A skipped or repeated field must not be silently dropped by regex searches.
ENTRY = re.compile(
    r'<details><summary><span class="mono">(T[0-9]{2})</span>　([^<]+)'
    r'<small>([^<]+) · ([^<]+)</small></summary><dl>'
    + "".join(f"<dt>{title}</dt><dd>([^<]+)</dd>" for title in FIELDS)
    + r'</dl></details>'
)


def technical_rows(text):
    require(text.count('<h3 id="cat') == len(CATEGORIES)
            and text.count('<summary><span class="mono">T') == 73, "技术目录数量错误")
    offset = text.index('<h3 id="cat0">')
    footer = '<p><a href="#skills">返回技术分类 ↑</a></p>'
    for i, (category, count) in enumerate(CATEGORIES.items()):
        heading = f'<h3 id="cat{i}">{category}　<small>共 {count} 项</small></h3>'
        require(text.startswith(heading, offset), "类别或顺序错误")
        offset += len(heading)
        for _ in range(count):
            item = ENTRY.match(text, offset)
            require(item is not None, "技术条目结构错误")
            code, name, group, tier, *values = map(unescape, item.groups())
            row = dict(id=code, cat=category, name=name, group=group, tier=tier)
            row.update(zip(FIELDS.values(), values, strict=True))
            require(all(value.strip() for value in row.values()), "空字段")
            yield row
            offset = item.end()
        require(text.startswith(footer, offset), "类别尾部错误")
        offset += len(footer)


def combine(product, technical):
    skills = embedded(product, "const skills=window.coachData=")
    evidence = embedded(product, "const evidence11=")
    require(type(skills) is list and type(evidence) is dict
            and len(skills) == len(evidence) == 73, "条目数量错误")
    rows = list(technical_rows(technical))
    require([row["name"] for row in rows] == list(evidence), "名称重复或顺序不符")
    for i, (row, skill) in enumerate(zip(rows, skills, strict=True), 1):
        code = f"T{i:02}"
        expected = {key: value for key, value in row.items() if key not in ("id", "tier", "need")}
        require(row["id"] == code and skill == expected and
                evidence[row["name"]] == [code, row["tier"], row["need"]], f"{code} 两份设计不一致")
    require(Counter(row["tier"] for row in rows) == TIERS, "档位统计不符")
    return rows


def checked_rows(inputs):
    require(digest(inputs[D3]) == PIN, "冻结清单摘要不符")
    frozen = json.loads(inputs[D3], object_pairs_hook=unique)["frozen"]
    for name in (PRODUCT, TECH):
        require(digest(inputs[name]) == frozen[name], f"{name} 摘要不符")
    return combine(inputs[PRODUCT].decode("utf8"), inputs[TECH].decode("utf8"))


def render(template, css, js, rows):
    def allow(text):
        token = base64.b64encode(hashlib.sha256(text.encode("utf8")).digest()).decode("ascii")
        return f"'sha256-{token}'"

    require(css.strip() and js.strip() and "</style" not in css.lower()
            and "</script" not in js.lower(), "无效的样式或脚本")
    require(not re.search(r"<(?:script|style|base)\b|http-equiv\s*=", template, re.I), "模板重复嵌入")
    # Hash precisely the text that the HTML parser will see, including newlines.
    css, js = (s.replace("\r\n", "\n").replace("\r", "\n") for s in (css, js))
    data = encode(rows).translate(str.maketrans({"<": r"\u003c", ">": r"\u003e", "&": r"\u0026"}))
    policy = (f"default-src 'none'; script-src {allow(js)}; style-src {allow(css)}; "
              "base-uri 'none'; form-action 'none'; connect-src 'none'")
    tags = {
        "CSP": f'<meta http-equiv="Content-Security-Policy" content="{policy}">',
        "STYLE": f"<style>{css}</style>",
        "DATA": f'<script type="application/json" id="skills">{data}</script>',
        "SCRIPT": f"<script>{js}</script>",
    }
    markers = re.compile(r"<!--(CSP|STYLE|DATA|SCRIPT)-->")
    require(markers.findall(template) == list(tags) and
            template.index("<!--CSP-->") < template.index("</head>"), "模板占位错误")
    html = markers.sub(lambda match: tags[match[1]], template)
    return html.encode("utf8"), digest(data.encode("utf8"))


def pin(stack, path, *, create=False):
    if create:
        try:
            files.native(path).mkdir()
        except FileExistsError:
            pass
    stack.enter_context(files.pin(path))
    return path


def verify(directory, contents):
    with files.pin(directory):
        require({p.name for p in files.native(directory).iterdir()} == set(contents), "目录文件不符")
        for name, raw in contents.items():
            require(files.read(directory / name, len(raw)) == raw, "已有文件冲突或写入不完整")


def publish(stack, root, name, contents):
    parent = pin(stack, pin(stack, root / "out", create=True) / "guide", create=True)
    target = parent / name
    try:
        verify(target, contents)
        return
    except FileNotFoundError:
        pass
    # Assemble the pair off to the side. Windows rename never replaces an
    # existing directory, even if another builder wins between check and move.
    work = pin(stack, pin(stack, root / ".local", create=True) / "115a", create=True)
    stage = Path(tempfile.mkdtemp(dir=work))
    with files.pin(stage):
        for filename, raw in contents.items():
            with files.native(stage / filename).open("xb") as stream:
                require(stream.write(raw) == len(raw), "写入不完整")
                stream.flush()
                os.fsync(stream.fileno())
        verify(stage, contents)
    files.native(stage).rename(files.native(target))
    verify(target, contents)


def build():
    require(sys.platform == "win32" and Path.cwd() == ROOT, "请在 Windows 工程根目录执行")
    files.require_local(ROOT)
    with ExitStack() as stack:
        for part in (*reversed(ROOT.parents), ROOT):
            if part != Path(ROOT.anchor):
                pin(stack, part)
        for part in ("docs", "docs/06-测试与验收", "src", "src/core", "tools", "components", UI):
            pin(stack, ROOT / part)
        inputs = {}
        for name in SOURCES:
            source = stack.enter_context(files._file(ROOT / name))
            inputs[name] = source.read(2**21 + 1)
            require(len(inputs[name]) <= 2**21, "输入文件过大")
        rows = checked_rows(inputs)
        template, css, js = (inputs[UI + key].decode("utf8") for key in ("index.html", "guide.css", "guide.js"))
        html, data_hash = render(template, css, js, rows)
        manifest = dict(html=HTML, sha256=digest(html), data_sha256=data_hash, count=len(rows),
                        categories=CATEGORIES, tiers=TIERS,
                        inputs={name: digest(raw) for name, raw in inputs.items()})
        manifest["build"] = digest(encode(manifest).encode("utf8"))[:12]
        publish(stack, ROOT, manifest["build"], {HTML: html, "manifest.json": (encode(manifest) + "\n").encode("utf8")})
        return manifest


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("构建不接受参数")
    try:
        result = build()
    except (OSError, files.UnsafePath, ValueError) as error:
        raise SystemExit("离线技术库构建失败，请检查冻结文件、源码和输出目录。"
                         + (str(error) if type(error) is ValueError else type(error).__name__)) from None
    print(result["build"])
    print(result["sha256"])
