"""Build a separate local video companion from the reviewed single-game scorebook."""
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import re
import stat
import sys
import tempfile


ROOT = Path(__file__).absolute().parents[1]
HTML = "羽迹-看球记分.html"
UI = "components/rl_playbook/"
ASSETS = ("player.html", "player.css", "player.js")
REVIEW = "docs/08-评审记录/REVIEW-098-离线逐分本验收.md"
REVIEW_SHA = "ddc97e5e0012a0245e9c2ea22f3964b229178d4196bcd58bf23cef1c33cd617e"
BASE = "d64d10ef7497"
MANIFEST_SHA = "a9501fb704c9f9bfb88c16763e9268797bbe1d46506080f248b6feab1c69c100"
HELPERS = {
    "src/core/rl_files.py": "439489162623f40438647b90753b3cbfb7ad74393de05342ebfe180601423761",
    "tools/build_scorebook.py": "94ca56a97969fc63bda616c7b2308ca0276cabe8f219f0ab66e79fdec230df7c",
}


def _check_helpers():
    # Catch an accidental substitution before importing either Python dependency.
    # The entire input set, including both helpers, is locked and verified in build().
    if not ROOT.drive.endswith(":"):
        raise ValueError
    for name, expected in HELPERS.items():
        path = ROOT / name
        for item in (*reversed(path.parents), path):
            if item.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError
        info = path.stat()
        if info.st_nlink != 1 or not stat.S_ISREG(info.st_mode) or info.st_size > 1 << 20:
            raise ValueError
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError


try:
    _check_helpers()
except (OSError, ValueError):
    raise SystemExit("请核对构建依赖和本机目录。") from None
sys.path.insert(0, str(ROOT / "tools"))
import build_scorebook as book
from build_scorebook import digest, encode, files, pin, require, verify


SOURCES = (*book.SOURCES, REVIEW, "tools/build_playbook.py", *(UI + name for name in ASSETS))
PARENTS = ("docs", "docs/06-测试与验收", "docs/08-评审记录", "src", "src/core",
           "tools", "components", book.UI, UI)
ROW = "      li.append(info, actions)"
HOOK = "      globalThis.RallyView.addJump(actions, row.id, row.start, row.end)"
COLS = '      <div class="cols">'

# In document order so swaps of otherwise identical controls cannot reverse the
# start/end actions. Each entry specifies tag, nearest named parent and hidden state.
CONTROLS = {
    "player": ("section", None, False),
    "playerTitle": ("h2", "player", False),
    "pickVideo": ("button", "player", False),
    "closeVideo": ("button", "player", True),
    "videoFile": ("input", "player", True),
    "videoIntro": ("p", "player", False),
    "videoStage": ("div", "player", True),
    "videoInfo": ("div", "player", True),
    "videoName": ("bdi", "videoInfo", False),
    "videoDuration": ("span", "videoInfo", False),
    "videoTools": ("div", "player", True),
    "position": ("output", "videoTools", False),
    "takeStart": ("button", "videoTools", False),
    "takeEnd": ("button", "videoTools", False),
    "videoStatus": ("p", "player", False),
    "useVideo": ("button", "player", True),
    "videoHint": ("p", "player", True),
}


def once(text, old, new):
    require(text.count(old) == 1, "逐分本接入位置缺失或重复")
    return text.replace(old, new)


class _Panel(book._Template):
    """Require a self-contained panel fragment, with distinct local control IDs."""

    def __init__(self, reserved):
        super().__init__()
        self.reserved = reserved
        self.ids = []
        self.stack = []

    def handle_startendtag(self, tag, attrs):
        # In HTML, a trailing slash does not close a non-void element.
        require(tag in ("input", "svg", "rect", "path", "use"), "播放器标签不能自闭合")
        self.handle_starttag(tag, attrs)
        if tag != "input":
            self.handle_endtag(tag)

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        fields = dict(attrs)
        require(len(fields) == len(attrs), "播放器属性重复")
        require("disabled" not in fields and "inert" not in fields, "播放器控件不可禁用")
        parent, group = self.stack[-1] if self.stack else (None, None)
        if not self.stack:
            require(not self.ids and fields.get("id") == "player", "播放器应为独立区域")
        require((parent == "svg") == (tag in ("rect", "path", "use")), "播放器图标结构错误")
        require(parent not in ("rect", "path", "use"), "图标内不能嵌入控件")
        if "id" in fields:
            name = fields["id"]
            require(name in CONTROLS and name not in self.reserved and name not in self.ids,
                    "播放器控件编号未知或冲突")
            require(CONTROLS[name] == (tag, group, "hidden" in fields), "播放器控件结构错误")
            if name == "player":
                require(fields.get("aria-labelledby") == "playerTitle", "录像区域标题关联错误")
            elif name == "videoFile":
                require(fields.get("type") == "file" and
                        fields.get("accept") == ".mp4,.webm,video/mp4,video/webm" and
                        not {"multiple", "directory", "webkitdirectory", "capture"}.intersection(fields),
                        "录像输入只允许选择一个文件")
            elif name == "videoStatus":
                require(fields.get("role") == "status" and fields.get("tabindex") == "-1",
                        "录像状态区属性错误")
            elif name == "position":
                require(fields.get("aria-live") == "off" and (fields.get("aria-label") or "").strip(),
                        "播放位置属性错误")
            elif tag == "button":
                require(fields.get("type") == "button", "播放器按钮类型错误")
            self.ids.append(name)
            group = name
        else:
            require(tag in ("div", "svg", "rect", "path", "use") and "hidden" not in fields,
                    "播放器模板含意外标签或隐藏容器")
        if tag != "input":
            self.stack.append((tag, group))

    def handle_endtag(self, tag):
        require(self.stack and self.stack.pop()[0] == tag, "播放器结构不完整")

    def handle_data(self, data):
        require(self.stack or not data.strip(), "播放器区域之外有内容")


def render(template, css, ledger, page, panel, extra_css, player):
    require(all(s.strip() and "\0" not in s for s in (panel, extra_css, player)),
            "播放器输入为空或含空字符")
    require("<!--" not in panel and "<!" not in panel and "<?" not in panel, "播放器含意外标记")
    parser = _Panel(set(re.findall(r'\bid="([^"]+)"', template)))
    parser.feed(panel)
    parser.close()
    require(not parser.stack and parser.ids == list(CONTROLS), "播放器控件缺失或顺序错误")
    template = once(template, "<title>逐分本 · 羽迹 RallyLens</title>",
                    "<title>看球记分 · 羽迹 RallyLens</title>")
    template = once(template, '<span class="product">逐分本</span>',
                    '<span class="product">看球记分</span>')
    template = once(template, "本机浏览器中使用逐分本。", "本机浏览器中使用看球记分。")
    template = once(template, "手录时刻仅供回看参考。本工具不读取录像，不自动判分。",
                    "手录时间仅供查找。请核对录像和场次，本页不自动判分。")
    template = once(template, COLS, COLS + "\n" + panel)
    page = once(page, ROW, HOOK + "\n" + ROW)
    page = once(page, "请使用逐分本下载的完整 JSON 工作稿", "请使用看球记分或逐分本下载的完整 JSON 工作稿")
    # Reuse the reviewed template checks and hash the actual normalized inline blocks.
    body = book.render(template, css + "\n" + extra_css, ledger, player + "\n;\n" + page)
    return once(body, b"connect-src 'none'\">", b"connect-src 'none'; media-src blob:\">")


def assemble(inputs):
    require(set(inputs) == set(SOURCES), "输入清单错误")
    hashes = {name: digest(raw) for name, raw in inputs.items()}
    require(hashes[REVIEW] == REVIEW_SHA, "逐分本验收记录摘要不符")
    original, contents = book.assemble({name: inputs[name] for name in book.SOURCES})
    require(original["build"] == BASE and digest(contents["manifest.json"]) == MANIFEST_SHA,
            "逐分本签署版本不符")
    html = render(*(inputs[book.UI + name].decode() for name in book.ASSETS),
                  *(inputs[UI + name].decode() for name in ASSETS))
    manifest = dict(html=HTML, sha256=digest(html), inputs=hashes)
    manifest["build"] = digest(encode(manifest))[:12]
    return manifest, {HTML: html, "manifest.json": encode(manifest) + b"\n"}


def publish(stack, root, version, contents):
    require(re.fullmatch(r"[a-f0-9]{12}", version) and set(contents) == {HTML, "manifest.json"},
            "输出清单错误")
    out = pin(stack, root / "out", create=True)
    target = pin(stack, out / "playbook", create=True) / version
    try:
        files.native(target).lstat()
    except FileNotFoundError:
        pass
    else:
        verify(target, contents)
        return
    local = pin(stack, root / ".local", create=True)
    work = pin(stack, local / "112b", create=True)
    stage = Path(tempfile.mkdtemp(dir=work))
    with files.pin(stage):
        for name, raw in contents.items():
            with files.native(stage / name).open("xb") as stream:
                require(stream.write(raw) == len(raw), "写入不完整")
                stream.flush()
                os.fsync(stream.fileno())
        verify(stage, contents)
    # Same-volume NTFS rename must fail if another build published in the meantime.
    files.native(stage).rename(files.native(target))
    verify(target, contents)


def build():
    require(sys.platform == "win32" and Path.cwd() == ROOT, "请在 Windows 工程根目录执行")
    require(Path(book.__file__) == ROOT / "tools/build_scorebook.py" and
            Path(files.__file__) == ROOT / "src/core/rl_files.py", "构建依赖目录错误")
    files.require_local(ROOT)
    with ExitStack() as stack:
        for part in (*reversed(ROOT.parents), ROOT):
            if part != Path(ROOT.anchor):
                pin(stack, part)
        for part in PARENTS:
            pin(stack, ROOT / part)
        inputs = {}
        for name in SOURCES:
            source = stack.enter_context(files._file(ROOT / name))
            inputs[name] = source.read(book.LIMIT + 1)
            require(0 < len(inputs[name]) <= book.LIMIT, "输入文件大小错误")
        manifest, contents = assemble(inputs)
        publish(stack, ROOT, manifest["build"], contents)
        return manifest


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("构建不接受参数")
    try:
        result = build()
    except (OSError, files.UnsafePath, ValueError):
        raise SystemExit("看球记分构建失败，请核对签署版本、播放器文件和输出目录。") from None
    print(result["build"])
    print(result["sha256"])
