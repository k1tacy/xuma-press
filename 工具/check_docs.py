#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
核对教程里写的拆分、编码、候选位置是否和词库一致，顺带检查文档之间的链接和引用的图片，
以及会让网页版（GitHub Pages）构建出错的写法。

    python 工具/check_docs.py                    # 自动找 Rime 用户目录
    python 工具/check_docs.py --rime-dir D:/Rime

教程里凡是涉及编码的地方都用下面几种写法，本脚本逐条核对：

    〔好＝女子・CBz〕     这个字的拆分和全码（大码大写、小码小写）
    〔亻・Tv〕            这个字根的编码
    〔的⇒u〕              打 u 再按空格，排第一位的是「的」
    〔我们⇒p;〕           打 p 再按分号，选到的是第二位的「我们」（撇号 ' 是第三位）
    〔今天→uwgf〕         词库里有这条：「今天」的编码是 uwgf（不管排第几）

候选位置按方案默认设置（常用字前置）推算。全部通过时退出码为 0。
"""
import argparse
import collections
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True     # 不在 工具/ 下留 __pycache__
import build_data as B  # noqa: E402

PAT = re.compile(r'〔([^〔〕]+)〕')


class Env:
    """词库、拆分表和候选顺序。"""

    def __init__(self, rime_dir=None):
        rime = B.find_rime_dir(rime_dir)
        _version, entries = B.load_dict(os.path.join(rime, B.DICT_NAME))
        self.chaifen = B.load_chaifen(os.path.join(rime, B.CHAIFEN_NAME))
        charset = B.load_charset(os.path.join(rime, B.CHARSET_NAME))
        self.code = B.derive_root_codes(entries, self.chaifen)
        for _i, p in B.load_tsv(os.path.join(HERE, '字根注释.tsv'), 6, '字根注释.tsv'):
            self.code.setdefault(p[1], p[0].lower())
        self.pairs = set()
        self.cands = collections.defaultdict(list)
        for _region, text, c in entries:
            self.pairs.add((text, c))
            if text not in self.cands[c]:
                self.cands[c].append(text)
        if charset:
            for c in self.cands:
                self.cands[c] = [t for t in self.cands[c] if all(x in charset for x in t)]
        self.counts = collections.Counter()

    def check(self, text):
        """核对一段文字里所有〔…〕记号，返回错误说明的列表。"""
        errs = []
        for m in PAT.finditer(text):
            body = m.group(1).strip()
            if '＝' in body and '・' in body:                       # 〔好＝女子・CBz〕
                ch, rest = body.split('＝', 1)
                split, full = rest.rsplit('・', 1)
                self.counts['拆分'] += 1
                if ch not in self.chaifen:
                    errs.append('〔%s〕拆分表里没有「%s」' % (body, ch))
                    continue
                r, real, _cs, _flag = self.chaifen[ch]
                if B.tokens(split.replace(' ', '')) != r:
                    errs.append('〔%s〕拆分不对，词库是 %s' % (body, ''.join(r)))
                if full != real:
                    errs.append('〔%s〕全码不对，词库是 %s' % (body, real))
            elif '⇒' in body:                                       # 〔的⇒u〕〔我们⇒p;〕
                t, c = body.split('⇒', 1)
                pos = 1
                if c.endswith(';'):
                    pos, c = 2, c[:-1]
                elif c.endswith("'"):
                    pos, c = 3, c[:-1]
                self.counts['候选'] += 1
                lst = self.cands.get(c, [])
                if len(lst) < pos or lst[pos - 1] != t:
                    got = lst[pos - 1] if len(lst) >= pos else '（没有）'
                    errs.append('〔%s〕%s 的第 %d 候选是 %s' % (body, c, pos, got))
            elif '→' in body:                                       # 〔今天→uwgf〕
                t, c = body.split('→', 1)
                self.counts['词条'] += 1
                if (t, c) not in self.pairs:
                    errs.append('〔%s〕词库里没有这一条' % body)
            elif '・' in body:                                      # 〔亻・Tv〕
                tok, c = body.rsplit('・', 1)
                if not re.fullmatch(r'[A-Z][a-z]', c):
                    continue
                self.counts['字根'] += 1
                if len(B.tokens(tok)) != 1:
                    errs.append('〔%s〕字根应该是一个字符或一个花括号名' % body)
                elif tok not in self.code:
                    errs.append('〔%s〕词库里没有字根「%s」' % (body, tok))
                elif self.code[tok] != c.lower():
                    errs.append('〔%s〕编码不对，词库是 %s' % (body, B.Cap(self.code[tok])))
        return errs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--rime-dir')
    ap.add_argument('paths', nargs='*', help='要检查的文件或目录，默认是 README.md、教程/、口诀/、数据/、练习/、视频/、归档/')
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(errors='replace')
    except Exception:
        pass

    env = Env(args.rime_dir)
    targets = args.paths or [os.path.join(ROOT, 'README.md')] + [
        os.path.join(ROOT, d) for d in ('教程', '口诀', '数据', '练习', '视频', '归档')]
    files = []
    for t in targets:
        if os.path.isdir(t):
            for dp, _dn, fn in os.walk(t):
                files += [os.path.join(dp, f) for f in sorted(fn) if f.endswith('.md')]
        elif os.path.isfile(t):
            files.append(t)
    files.sort()

    errors = []
    for path in files:
        in_code = False
        with open(path, encoding='utf-8') as f:
            lines = f.read().split('\n')
        for ln, line in enumerate(lines, 1):
            where = '%s:%d  ' % (os.path.relpath(path, ROOT), ln)
            if line.lstrip().startswith('```'):
                in_code = not in_code
            if not in_code:
                hrefs = [(m.group(1), '链接') for m in re.finditer(r'\]\(([^)\s]+)\)', line)]
                hrefs += [(m.group(1), '图片') for m in re.finditer(r'<img\s[^>]*?src="([^"]+)"', line)]
                for href, kind in hrefs:
                    if re.match(r'[a-z]+:', href) or href.startswith('#'):
                        continue
                    target = os.path.normpath(os.path.join(os.path.dirname(path), href.split('#')[0]))
                    env.counts[kind] += 1
                    if not os.path.exists(target):
                        errors.append(where + '%s指向的文件不存在：%s' % (kind, href))
            if '{{' in line or '{%' in line:           # 在代码块里也不行：Jekyll 先处理模板，再解析 Markdown
                errors.append(where + '这一行有 {{ 或 {%，发布成网页时会被当成模板语法，请换一种写法')
            errors += [where + e for e in env.check(line)]

    c = env.counts
    print('检查了 %d 个文件：拆分 %d 处，字根 %d 处，候选位置 %d 处，词条 %d 处，链接 %d 个，图片 %d 张。'
          % (len(files), c['拆分'], c['字根'], c['候选'], c['词条'], c['链接'], c['图片']))
    if errors:
        print('发现 %d 处问题：' % len(errors))
        for e in errors:
            print('  ' + e)
        sys.exit(1)
    print('全部一致。')


if __name__ == '__main__':
    main()
