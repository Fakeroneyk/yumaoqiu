"""Build the offline, single-game scorebook on Windows from fixed local inputs."""
import base64
from contextlib import ExitStack
import hashlib
from html.parser import HTMLParser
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
HTML = "羽迹-逐分本.html"
UI = "components/rl_scorebook/"
ASSETS = ("index.html", "book.css", "ledger.js", "page.js")
SOURCES = (D3, PRODUCT, TECH, "tools/build_scorebook.py", "src/core/rl_files.py",
           *(UI + name for name in ASSETS))
LIMIT = 2 << 20
MARKERS = re.compile(r"<!--(CSP|STYLE|LEDGER|PAGE)-->")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def allow(text):
    token = base64.b64encode(hashlib.sha256(text.encode()).digest()).decode("ascii")
    return f"'sha256-{token}'"


class _Template(HTMLParser):
    """Reject unexpected resource tags and inline handlers in the trusted template."""

    def handle_starttag(self, tag, attrs):
        require(tag not in ("script", "style", "base", "link", "embed", "iframe", "object",
                            "frame", "frameset", "noscript"), "模板不允许额外资源")
        for name, value in attrs:
            require(not name.startswith("on") and name not in (
                "style", "http-equiv", "src", "srcset", "srcdoc", "poster", "background",
                "action", "formaction", "ping", "xlink:href",
            ), "模板不允许外部资源或内联处理器")
            if name == "href":
                require(tag == "use" and re.fullmatch(r"#[A-Za-z0-9_-]+", value or ""),
                        "图标只能引用页内编号")


def render(template, css, ledger, page):
    # The HTML parser converts CRLF and CR to LF before computing CSP hashes.
    template, css, ledger, page = (s.replace("\r\n", "\n").replace("\r", "\n")
                                   for s in (template, css, ledger, page))
    require(all(s.strip() and "\0" not in s for s in (template, css, ledger, page)), "输入缺失或含空字符")
    require("</style" not in css.lower() and all("</script" not in s.lower() and "<!--" not in s
                                                for s in (ledger, page)), "脚本或样式边界错误")
    require(re.match(r'\s*<!doctype html>\s*<html lang="zh-CN">\s*<head>\s*'
                     r'<meta charset="utf-8">\s*<!--CSP-->', template, re.I)
            and re.search(r"<!--STYLE-->\s*</head>\s*<body>", template)
            and re.search(r"<!--LEDGER-->\s*<!--PAGE-->\s*</body>\s*</html>\s*\Z", template),
            "模板结构或策略位置错误")
    parser = _Template()
    parser.feed(template)
    parser.close()
    policy = (f"default-src 'none'; script-src {allow(ledger)} {allow(page)}; style-src {allow(css)}; "
              "base-uri 'none'; form-action 'none'; connect-src 'none'")
    tags = {
        "CSP": f'<meta http-equiv="Content-Security-Policy" content="{policy}">',
        "STYLE": f"<style>{css}</style>",
        "LEDGER": f"<script>{ledger}</script>",
        "PAGE": f"<script>{page}</script>",
    }
    require(MARKERS.findall(template) == list(tags), "模板占位错误")
    return MARKERS.sub(lambda match: tags[match[1]], template).encode()


def assemble(inputs):
    require(set(inputs) == set(SOURCES), "输入清单错误")
    hashes = {name: digest(raw) for name, raw in inputs.items()}
    require(hashes[D3] == PIN, "冻结清单摘要不符")
    frozen = json.loads(inputs[D3])["frozen"]
    require(all(hashes[name] == frozen[name] for name in (PRODUCT, TECH)), "冻结来源摘要不符")
    html = render(*(inputs[UI + key].decode() for key in ASSETS))
    manifest = dict(html=HTML, sha256=digest(html), inputs=hashes)
    manifest["build"] = digest(encode(manifest))[:12]
    return manifest, {HTML: html, "manifest.json": encode(manifest) + b"\n"}


def pin(stack, path, *, create=False):
    if create:
        try:
            files.native(path).mkdir()
        except FileExistsError:
            pass
    stack.enter_context(files.pin(path))
    return path


def verify(directory, contents):
    with ExitStack() as stack:
        pin(stack, directory)
        require({p.name for p in files.native(directory).iterdir()} == set(contents), "版本文件集合不符")
        for name, raw in contents.items():
            source = stack.enter_context(files._file(directory / name))
            require(source.read(len(raw) + 1) == raw, "版本冲突或写入不完整")


def publish(stack, root, version, contents):
    require(re.fullmatch(r"[a-f0-9]{12}", version) and set(contents) == {HTML, "manifest.json"},
            "输出清单错误")
    out = pin(stack, root / "out", create=True)
    target = pin(stack, out / "scorebook", create=True) / version
    try:
        verify(target, contents)
        return
    except FileNotFoundError:
        pass
    # Stage on the same local volume. Windows rename never replaces an existing
    # directory, including one created by another process during the build.
    local = pin(stack, root / ".local", create=True)
    work = pin(stack, local / "112a", create=True)
    stage = Path(tempfile.mkdtemp(dir=work))
    with files.pin(stage):
        for name, raw in contents.items():
            with files.native(stage / name).open("xb") as stream:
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
            inputs[name] = source.read(LIMIT + 1)
            require(0 < len(inputs[name]) <= LIMIT, "输入文件大小错误")
        manifest, contents = assemble(inputs)
        publish(stack, ROOT, manifest["build"], contents)
        return manifest


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("构建不接受参数")
    try:
        result = build()
    except (OSError, files.UnsafePath, ValueError):
        raise SystemExit("逐分本构建失败，请核对冻结文件、源码和输出目录。") from None
    print(result["build"])
    print(result["sha256"])
