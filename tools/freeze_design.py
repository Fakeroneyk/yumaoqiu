"""D3 reproducible stage. Publish only content pinned by the independent review record."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import os
import tempfile

import build_design as design

ROOT = design.ROOT
STAGE = ROOT / 'out' / 'freeze' / 'v1.1'
APPROVAL = ROOT / 'docs' / '06-测试与验收' / 'D3-冻结清单.json'
D2 = {
    '产品设计': 'df18b6896a192ce29ab2be26c52d8d0d056aaf8f2dc5b3481d9a192a47e07701',
    '技术设计': '8d29884c9c34871211b76bc4402515589358b8a970df0d96686e50d0157af737',
    '交互Demo': '50a7e59689a92aba62e99b2be4939f5b74ddff9e8bd63ef73530636da7acd914',
}
CHANGES = {
    '产品设计': [('产品复审稿', '产品设计基线', 2)],
    '技术设计': [('v1.1 复审草案', 'v1.1 设计基线', 1),
                 ('设计评审稿', '设计基线', 11),
                 ('设计稿　', '设计基线　', 9),
                 ('本文仅用来评审设计。', '本文是首版开发的技术基线。', 1)],
    '交互Demo': [('我的录像 · 复审稿', '我的录像 · 交互演示', 1)],
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def assemble():
    signed, matrix = design.revise()
    plain, same_matrix = design.revise(draft_labels=False)
    if matrix != same_matrix:
        raise ValueError('追踪矩阵漂移')
    result = {}
    for kind, digest in D2.items():
        name = f'羽迹-v1.1-{kind}.html'
        if sha(signed[name].encode()) != digest:
            raise ValueError('送审摘要变化 ' + kind)
        doc = plain[name]
        if doc.replace('</title>', ' · 复审草案</title>') != signed[name]:
            raise ValueError('标题以外的非预期改动')
        if doc.index('</title>') > doc.index('</head>'):
            raise ValueError('文档标题位置错误')
        doc = doc.replace('</title>', ' · 设计基线</title>', 1)
        for old, new, count in CHANGES[kind]:
            if doc.count(old) != count:
                raise ValueError('设计标识数量变化 ' + old)
            doc = doc.replace(old, new)
        if any(w in doc for w in ('复审草案', '复审稿', '设计评审稿', 'v1.0')):
            raise ValueError('版本或状态不统一 ' + name)
        result[name] = doc
    design.validate(result)
    return {k: v.encode('utf8') for k, v in result.items()}


def manifest(files):
    return dict(version='v1.1', originals=design.PIN, reviewed=D2,
                frozen={k: sha(v) for k, v in files.items()})


def publish(files, directory, approval):
    # Never overwrite a local change. Same bytes are safe to verify or resume.
    if manifest(files) != json.loads(approval.read_text(encoding='utf8')):
        raise ValueError('冻结清单未签署或不匹配')
    missing = {}
    for name, data in files.items():
        dest = directory / name
        if Path(name).name != name or dest.is_symlink():
            raise ValueError('非法目标')
        if dest.exists():
            if dest.read_bytes() != data:
                raise FileExistsError(name)
        else:
            missing[dest] = data
    if missing:
        # Prepare every file first. An interrupted publication can resume without
        # overwriting a current file or leaving a truncated HTML in the root.
        with tempfile.TemporaryDirectory(dir=directory, prefix='.d3-') as scratch:
            for path, data in missing.items():
                source = Path(scratch) / path.name
                with source.open('xb') as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                if source.read_bytes() != data:
                    raise OSError('暂存校验失败')
            for path in missing:
                # Windows rename fails if a destination appeared mid-run.
                source = Path(scratch) / path.name
                if os.name == 'nt':
                    os.rename(source, path)
                else:
                    os.link(source, path)
    if any((directory / k).read_bytes() != v for k, v in files.items()):
        raise OSError('文件校验失败')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--publish', action='store_true')
    args = parser.parse_args()
    files = assemble()
    if files != assemble():
        sys.exit('构建结果不一致')
    if args.publish:
        publish(files, ROOT, APPROVAL)
    else:
        STAGE.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            design.write_derived(STAGE / name, data)
        design.write_derived(STAGE.parent / 'candidate.json',
                             (json.dumps(manifest(files), ensure_ascii=False, indent=2) + '\n').encode())
    for name, data in files.items():
        print(sha(data), name)


if __name__ == '__main__':
    main()
