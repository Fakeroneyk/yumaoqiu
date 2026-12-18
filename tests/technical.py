"""D2. Verify cross-page references, command vocabulary and design evidence boundaries."""
import csv
import hashlib
from html import unescape
from pathlib import Path
import re
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
import build_design as builder
import technical


def table(name):
    with (ROOT/'design'/f'{name}.tsv').open(encoding='utf-8',newline='') as lines:
        return list(csv.reader(lines,delimiter='\t'))[1:]


class DesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pages,cls.matrix=builder.revise()
        cls.tech=cls.pages['羽迹-v1.1-技术设计.html']
        cls.product=cls.pages['羽迹-v1.1-产品设计.html']
        cls.spec=table('requirements')
        cls.commands=table('contracts')

    def test_originals_and_reviewed_scope(self):
        for kind,old in builder.PIN.items():
            self.assertEqual(hashlib.sha256((ROOT/f'羽迹-v1.0-{kind}.html').read_bytes()).hexdigest(),old)
        # D3 can replace the draft labels after an independent check of the exact diff.
        for name,expected in {'产品设计':'df18b6896a192ce29ab2be26c52d8d0d056aaf8f2dc5b3481d9a192a47e07701',
                              '交互Demo':'50a7e59689a92aba62e99b2be4939f5b74ddff9e8bd63ef73530636da7acd914'}.items():
            self.assertEqual(hashlib.sha256(self.pages[f'羽迹-v1.1-{name}.html'].encode()).hexdigest(),expected)

    def test_hashes_and_links(self):
        builder.validate(self.pages)
        for name,html in self.pages.items():
            self.assertEqual((builder.OUT/name).read_bytes(),html.encode())
            self.assertNotIn('@@',re.sub(r'<script.*?</script>','',html,flags=re.S))
        self.assertEqual((ROOT/'docs/06-测试与验收/追踪矩阵.md').read_bytes(),self.matrix.encode())

    def test_bijection_and_dependencies(self):
        self.assertEqual(len(self.spec),16)
        self.assertEqual([r[0] for r in self.commands],[r[0] for r in self.spec])
        known={'TASK-012'}
        for _ in self.spec:
            for row in self.spec:
                if set(row[4].split(','))<=known:
                    known.add(row[0])
        self.assertEqual(len(known),17,'cycle or missing dependency')
        for index,row in enumerate(self.spec,101):
            key=row[0]
            self.assertIn(f'TASK-{index} · TEST-{index}',self.matrix)
            self.assertEqual(self.tech.count(f'<tr id="{key}">'),1)
            self.assertEqual(self.product.count(f'TEST-{index}</a>'),1)
            self.assertIn(f'#{row[6]}"',self.tech)
            for rule in row[-2:]:
                self.assertIn(rule,unescape(self.product))
                self.assertIn(rule,unescape(self.tech))

    def test_implemented_design_path(self):
        vocabulary=set()
        self.assertIn(technical.commands(),self.tech)
        for key,commands,io,edge in self.commands:
            self.assertTrue(io and '→' in io and edge)
            for method in commands.split(' / '):
                self.assertNotIn(method,vocabulary)
                vocabulary.add(method)
                self.assertRegex(method,r'^[a-z]+[.][a-z]+$')
        self.assertTrue({'review.correct','privacy.set','coach.ask','run.adopt','archive.restore'}<=vocabulary)
        for obsolete in ('候选方案为 Tauri','只信任连续有效的部分','确认原片存在、来源可重新获取且没有活跃写入后才移除'):
            self.assertNotIn(obsolete,self.tech)

    def test_pts_segment_boundary(self):
        from fractions import Fraction
        sys.path.insert(0,str(ROOT/'experiments'/'exp008'))
        from timebase import check_index
        self.assertIn("用精确有理数判段与定位",self.tech)
        self.assertNotIn("统一用媒体毫秒时间。",self.tech)
        for origin in (-12000, 0, 90001):
            raw=[Fraction(origin+t,60000) for t in (0,11999988,11999999,12000000)]
            relative=[p-raw[0] for p in raw]
            index=check_index(raw,list(zip(raw,relative)),relative)
            self.assertEqual([index[t] for t in relative],raw)
            self.assertEqual([t//8 for t in relative],[0,24,24,25])
            self.assertEqual([int(t*1000) for t in relative],[0,199999,199999,200000])
            self.assertEqual(round(relative[1]*1000),200000)  # Old rounding crosses the boundary.

    def test_design_only(self):
        self.assertIn(builder.GATES,self.tech)
        self.assertIn(builder.GATES,self.product)
        for text in ('首个应用字节','25 毫秒','SQLite','不可变','独占','受控'):
            self.assertTrue(text in self.tech, text)
        for src,href in re.findall(r'<(script|link|img|iframe)\\b[^>]*?\\b(?:src|href)="([^"]+)"',self.tech):
            self.assertFalse(href.startswith(('http:','https:','//')),(src,href))


if __name__=='__main__':
    unittest.main(verbosity=2)
