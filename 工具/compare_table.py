#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把另一份徐码拆分表和 Rime 方案自带的拆分表逐字比对，看两份表差在哪里。

    python 工具/compare_table.py 归档/CJK-J.dict.txt
    python 工具/compare_table.py 归档/CJK-J.dict.txt --all      # 列出全部全码不同的字

要比对的表每行三列，用 TAB 分隔：字、全码（大码大写、小码小写）、拆分。
方案自带的表是 <Rime 用户目录>/opencc/xuma_forfudan_chaifen.txt，也就是本教程的基准。
Rime 用户目录会自动找，找不到时用 --rime-dir 指定。
"""
import argparse
import collections
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import build_data as B  # noqa: E402

BLOCKS = [('基本区', 0x4E00, 0x9FFF), ('扩展A', 0x3400, 0x4DBF), ('扩展B', 0x20000, 0x2A6DF), ('扩展C', 0x2A700, 0x2B73F),
          ('扩展D', 0x2B740, 0x2B81F), ('扩展E', 0x2B820, 0x2CEAF), ('扩展F', 0x2CEB0, 0x2EBEF), ('扩展I', 0x2EBF0, 0x2EE5F),
          ('兼容补充', 0x2F800, 0x2FA1F), ('扩展G', 0x30000, 0x3134F), ('扩展H', 0x31350, 0x323AF), ('扩展J', 0x323B0, 0x3347F),
          ('部首补充', 0x2E80, 0x2EFF), ('康熙部首', 0x2F00, 0x2FDF), ('笔画', 0x31C0, 0x31EF), ('兼容', 0xF900, 0xFAFF)]


def block(c):
    if len(c) != 1:
        return '多字符'
    o = ord(c)
    for name, a, b in BLOCKS:
        if a <= o <= b:
            return name
    return '其他'


def by_block(chars):
    cnt = collections.Counter(block(c) for c in chars)
    return '，'.join('%s %d' % kv for kv in cnt.most_common()) or '无'


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('table', help='要比对的拆分表')
    ap.add_argument('--rime-dir', help='Rime 用户目录（里面有 %s）' % B.CHAIFEN_NAME.replace(os.sep, '/'))
    ap.add_argument('--all', action='store_true', help='列出全部全码不同的字（默认只列前 40 个）')
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(errors='replace')
    except Exception:
        pass

    rime = B.find_rime_dir(args.rime_dir)
    old = B.load_chaifen(os.path.join(rime, B.CHAIFEN_NAME))
    new = {}
    bad = 0
    with open(args.table, encoding='utf-8') as f:
        for line in f:
            p = line.rstrip('\r\n').split('\t')
            if len(p) != 3:
                bad += bool(line.strip())
                continue
            new[p[0]] = (B.tokens(p[2]), p[1])
    print('要比对的表：%d 字%s' % (len(new), '（另有 %d 行不是三列，已跳过）' % bad if bad else ''))
    print('方案自带的表：%d 字' % len(old))

    only_new = [c for c in new if c not in old]
    only_old = [c for c in old if c not in new]
    both = [c for c in new if c in old]
    print('只在要比对的表里：%d 字（%s）' % (len(only_new), by_block(only_new)))
    print('只在方案自带的表里：%d 字（%s）' % (len(only_old), by_block(only_old)))

    code_diff = [c for c in both if new[c][1] != old[c][1]]
    note_diff = [c for c in both if new[c][1] == old[c][1] and new[c][0] != old[c][0]]
    print('两边都有 %d 字：全码不同 %d（%s）；全码相同、只是拆分的写法不同 %d'
          % (len(both), len(code_diff), by_block(code_diff), len(note_diff)))

    gb = [c for c in B.gb2312_chars()]
    gb_missing = [c for c in gb if c not in new]
    gb_diff = [c for c in gb if c in new and c in old and new[c][1] != old[c][1]]
    print('\nGB2312 的 %d 个字：要比对的表缺 %d 个，全码不同 %d 个。' % (len(gb), len(gb_missing), len(gb_diff)))
    for c in gb_diff:
        print('  %s  %s（%s）→ %s（%s）' % (c, old[c][1], ''.join(old[c][0]), new[c][1], ''.join(new[c][0])))
    if not gb_missing and not gb_diff:
        print('  这 %d 个字的全码完全一样：只打简体的话，两份表没有区别。' % len(gb))

    # 写法不同：同一个位置上的字根换了记号
    swap = collections.Counter()
    for c in note_diff:
        a, b = old[c][0], new[c][0]
        if len(a) == len(b):
            for x, y in zip(a, b):
                if x != y:
                    swap[(x, y)] += 1
    if swap:
        print('\n同一个字根的两种写法（方案自带的 → 要比对的，出现次数）：')
        print('  ' + '　'.join('%s → %s（%d）' % (x, y, n) for (x, y), n in swap.most_common(30)))

    if code_diff:
        show = code_diff if args.all else code_diff[:40]
        print('\n全码不同的字%s：' % ('' if args.all else '（前 40 个，加 --all 看全部）'))
        for c in show:
            print('  %s U+%X  %s（%s）→ %s（%s）  %s' % (c, ord(c) if len(c) == 1 else 0, old[c][1], ''.join(old[c][0]),
                                                  new[c][1], ''.join(new[c][0]), old[c][3]))


if __name__ == '__main__':
    main()
