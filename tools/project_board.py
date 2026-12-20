"""Publish the offline project board from the management ledgers."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "management/board/data.js"
STAGES = ["D"] + [f"M{i}" for i in range(9)]
STATES = ("已通过", "进行中", "待验收", "受阻", "待开展")
TESTS = "docs/06-测试与验收"
REVIEWS = "docs/08-评审记录"
SOURCES = {
    "验收账本": "management/ACCEPTANCE.md",
    "项目委托": "docs/01-项目规划/项目委托原文.txt",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def evidence(ref):
    if ref in SOURCES:
        path = ROOT / SOURCES[ref]
    elif re.fullmatch(r"REVIEW-\d{3}[A-Z]?", ref):
        matches = list((ROOT / REVIEWS).glob(ref + "-*.md"))
        require(len(matches) == 1, "评审记录缺失或不唯一 " + ref)
        path = matches[0]
    elif re.fullmatch(r"TASK-1(?:0[1-9]|1[0-6])", ref):
        path = ROOT / TESTS / "追踪矩阵.md"
        require(ref in read(path), "追踪矩阵缺项 " + ref)
    elif re.fullmatch(r"TEST-20[1-8]", ref):
        path = ROOT / "management/BACKLOG.md"
        require(ref in read(path), "待办缺项 " + ref)
    elif re.fullmatch(r"TEST-80[1-5]", ref):
        path = ROOT / SOURCES["验收账本"]
        require(ref in read(path), "验收账本缺项 " + ref)
    else:
        require(re.fullmatch(r"TEST-\d{3}[A-Za-z0-9]*", ref), "非法引用 " + ref)
        paths = list((ROOT / TESTS).glob(ref + "-*.md"))
        path = ROOT / TESTS / (ref + ".md")
        if not path.is_file():
            require(len(paths) == 1, "测试用例缺失或不唯一 " + ref)
            path = paths[0]
    require(path.resolve() == path and path.is_file() and path.stat().st_size, "无法核实 " + ref)
    return path.relative_to(ROOT).as_posix()


def signatures(text):
    start = "<!-- board-signatures -->\n|编号|签署记录|限定范围|\n|---|---|---|\n"
    end = "<!-- /board-signatures -->"
    require(text.count(start) == text.count(end) == 1, "请核对验收索引")
    accepted = {}
    for line in text.split(start)[1].split(end)[0].strip().splitlines():
        key, ref, title = line.strip("|").split("|")
        require(key not in accepted and ref.startswith("REVIEW-"), "签署重复或无效 " + key)
        accepted[key] = (ref, title)
    return accepted


def defects(text):
    last = text.strip().splitlines()[-1]
    match = re.match(r"累计 (\d+) 项，按范围关闭 (\d+) 项。仍开放或待验证 (\d+) 项，编号 ([\d、–]+|无)。", last)
    require(match, "请核对 BUGS 末行结论")
    total, closed, count = map(int, match.groups()[:3])
    ids = []
    for section in ([] if match[4] == "无" else match[4].split("、")):
        limits = list(map(int, section.split("–")))
        require(len(limits) <= 2 and 1 <= limits[0] <= limits[-1] <= total <= 99999, "缺陷范围有误")
        ids.extend(range(limits[0], limits[-1] + 1))
    require(total == closed + count and len(ids) == count == len(set(ids)), "缺陷合计与编号不符")
    known = set(map(int, re.findall(r"BUG-(\d+)", text)))
    require(total <= 99999 and known == set(range(1, total + 1)), "缺陷编号无法核对")
    return {"total": total, "closed": closed, "open": ids}


def snapshot(tasks, roadmap, bugs):
    marker = "## 进度看板\n"
    require(tasks.count(marker) == tasks.count("<!-- /board -->") == 1, "台账边界错误")
    body = tasks.split(marker)[1].split("<!-- /board -->")[0]
    fields = {}
    for key in ("当前步骤", "下一步骤", "阶段签署"):
        values = re.findall("^" + key + " (.+)$", body, re.M)
        require(len(values) == 1, "请核对 " + key)
        fields[key] = values[0]
    focus, following = fields["当前步骤"], fields["下一步骤"]
    active = focus.split(".")[0]
    titles = {"D": ("设计与冻结", "产品、技术与同版三件套均经独立复核")}
    for code, title, gate in re.findall(r"^\|(M\d)\|([^|\n]+)\|([^|\n]+)\|$", roadmap, re.M):
        require(code not in titles, "阶段重复 " + code)
        titles[code] = title, gate
    require(list(titles) == STAGES, "阶段顺序或范围错误")
    signed = signatures(read(SOURCES["验收账本"]))
    passed = {}
    for item in fields["阶段签署"].split():
        code, ref = item.split("=")
        require(code in titles and code not in passed and ref.startswith("REVIEW-"), "签署无效 " + item)
        require(signed.pop(code, None) == (ref, titles[code][0]), "阶段签署不符 " + code)
        passed[code] = evidence(ref)
    steps = {}
    rows = body.split("|---|---|---|---|---|---|\n")
    require(len(rows) == 2, "步骤表头异常")
    for row in rows[1].strip().splitlines():
        require(row.startswith("|") and row.endswith("|"), "步骤不完整")
        values = [value.strip() for value in row[1:-1].split("|")]
        require(len(values) == 6 and all(values), "请核对步骤列")
        key, group, state, title, note, ref = values
        require(re.fullmatch(r"(D|M[0-8])\.\d{2,3}", key) and key not in steps, "步骤编号错误 " + key)
        require(state in STATES, "未知状态 " + key)
        if state == "已通过":
            require(signed.pop(key, None) == (ref, title), "步骤签署不符 " + key)
        steps[key] = dict(id=key, group=group, state=state, title=title, note=note,
                          ref=ref, url=evidence(ref))
    require(not signed, "请同步撤回或补齐台账签署 " + " ".join(signed))
    running = {key for key, item in steps.items() if item["state"] == "进行中"}
    upcoming = {key for key, item in steps.items() if item["state"] in ("待开展", "待验收")}
    require(focus in running if running else focus == "无", "请更新当前步骤")
    require(following in upcoming if upcoming else following == "无", "请更新下一步骤")
    stages = []
    for code in STAGES:
        name, gate = titles[code]
        items = [item for key, item in steps.items() if key.startswith(code + ".")]
        require(len(items) >= 2, "阶段缺步骤 " + code)
        if code in passed:
            require(all(item["state"] == "已通过" for item in items), "阶段仍有未通过项 " + code)
        state = "已通过" if code in passed else "进行中" if code == active else "未验收"
        stages.append(dict(id=code, name=name, gate=gate, state=state, signoff=passed.get(code)))
    return dict(version=1, focus=focus, next=following, stages=stages, steps=list(steps.values()),
                bugs=defects(bugs))


def render(model, published):
    payload = json.dumps(dict(model, published=published), ensure_ascii=False, indent=2)
    return "RallyBoard.load(" + payload.replace("<", "\\u003c") + ");\n"


def publish(model, target, check):
    try:
        old = target.read_text(encoding="utf-8")
        stamp = re.search(r'"published": "(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}[+-]\d\d:\d\d)"', old)
        if stamp and old == render(model, stamp[1]) and datetime.fromisoformat(stamp[1]).isoformat(
                timespec="microseconds") == stamp[1]:
            return "数据已同步"
    except (FileNotFoundError, ValueError):
        # A missing, truncated or malformed projection can be rebuilt from the ledgers.
        pass
    require(not check, "看板未同步，请核对台账后执行 --publish")
    data = render(model, datetime.now().astimezone().isoformat(timespec="microseconds"))
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".board-", delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        except OSError:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return "已发布"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    try:
        model = snapshot(*(read("management/" + f + ".md") for f in ("TASKS", "ROADMAP", "BUGS")))
        result = publish(model, TARGET, args.check)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(result, model["focus"], len(model["steps"]), "步，待核缺陷", len(model["bugs"]["open"]))


if __name__ == "__main__":
    main()
