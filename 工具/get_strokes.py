#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
给 工具/笔画轮廓.tsv 补上新字的笔画轮廓。

    python 工具/get_strokes.py 国这可          # 补上这三个字
    python 工具/get_strokes.py --show 国        # 只看这个字有几笔，不写文件

数据来自 Make Me a Hanzi 的 graphics.txt（Arphic Public License）。第一次运行会把它下载到系统临时目录
（约 30 MB），以后直接用。补完以后在 工具/笔画分组.tsv 里写上这个字的分组，再运行 python 工具/build_data.py。
"""
import argparse
import json
import os
import sys
import tempfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
URL = 'https://raw.githubusercontent.com/skishore/makemeahanzi/master/graphics.txt'
CACHE = os.path.join(tempfile.gettempdir(), 'makemeahanzi-graphics.txt')
OUT = os.path.join(HERE, '笔画轮廓.tsv')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('chars', help='要补的字，连着写')
    ap.add_argument('--show', action='store_true', help='只显示笔画数，不写文件')
    ap.add_argument('--graphics', help='已经下载好的 graphics.txt 的路径')
    args = ap.parse_args()
    src = args.graphics or CACHE
    if not os.path.isfile(src):
        print('下载 %s …' % URL)
        urllib.request.urlretrieve(URL, src)
    want = set(args.chars)
    found = {}
    with open(src, encoding='utf-8') as f:
        for line in f:
            if any(c in line[:24] for c in want):
                d = json.loads(line)
                if d['character'] in want:
                    found[d['character']] = d['strokes']
    for c in args.chars:
        if c not in found:
            print('没有「%s」的笔画数据。' % c)
        else:
            print('%s：%d 笔' % (c, len(found[c])))
    if args.show:
        return
    have = set()
    if os.path.isfile(OUT):
        with open(OUT, encoding='utf-8') as f:
            have = set(line.split('\t')[0] for line in f if line.strip() and not line.startswith('#'))
    add = [c for c in args.chars if c in found and c not in have]
    if add:
        with open(OUT, 'a', encoding='utf-8', newline='\n') as f:
            for c in add:
                f.write('%s\t%s\n' % (c, json.dumps(found[c], ensure_ascii=False, separators=(',', ':'))))
        print('已补上：%s' % ''.join(add))
    else:
        print('没有需要补的字。')


if __name__ == '__main__':
    main()
