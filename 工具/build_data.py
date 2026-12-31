#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从 forfudan 的词库、拆分表和本仓库的 Rime 补丁，生成数据表、口诀和练习清单。

    python 工具/build_data.py                    # 自动找 Rime 用户目录
    python 工具/build_data.py --rime-dir D:/Rime

读入：
    <Rime 用户目录>/xuma_forfudan.dict.yaml
    <Rime 用户目录>/opencc/xuma_forfudan_chaifen.txt
    <Rime 用户目录>/lua/xuma/yuhao_char_filter.lua   （用来模拟“常用字前置”后的候选顺序）
    工具/字频.tsv        单字频率
    工具/字根注释.tsv    人工写的字根说明
    工具/键位注释.tsv    人工写的键位特征和口诀主根句
    工具/笔画分组.tsv    人工写的：一个字的每一笔属于哪个字根（可缺：字根图样和拆分图就不生成）
    工具/笔画轮廓.tsv    笔画分组里用到的字的笔画轮廓（来自 Make Me a Hanzi，用 get_strokes.py 补）
    工具/部件.tsv        GB2312 每个字的部件（来自 cjkvi-ids；可缺：拆分特例和部件拆法就不生成）

写出（每次整份重写，不要手改）：
    数据/字根表.md  数据/字根表.tsv  数据/字根图.html  数据/副根分批.md  数据/简码表.md  数据/高频字表.md
    数据/拆分特例.md  数据/部件拆法.md  数据/拆分图解.html  数据/统计.md
    数据/字形/*.svg（没有独立字符的字根的图样）  数据/拆分图/*.svg（教程里引用到的拆分图）
    口诀/字根口诀.md
    练习/*.txt  练习/字根默写表.md  练习/练习数据.js  练习/README.md（这个文件夹的索引）

只用 Python 标准库，3.8 以上即可。
"""
import argparse
import collections
import hashlib
import json
import os
import random
import re
import sys
import unicodedata

import collision_map as collisions

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

DICT_NAME = 'xuma_forfudan.dict.yaml'
CHAIFEN_NAME = os.path.join('opencc', 'xuma_forfudan_chaifen.txt')
CHARSET_NAME = os.path.join('lua', 'xuma', 'yuhao_char_filter.lua')

KEYS = 'abcdefghijklmnopqrstuvwxyz'
ZONES = [('折', 'abcd'), ('横', 'efghij'), ('竖', 'klmno'), ('撇', 'pqrstuv'), ('点', 'wxyz')]
ZONE_OF = {k: z for z, ks in ZONES for k in ks}
# 分区歌里每个键的首主根叫什么（Q 键的首主根是繁体的「魚」，简体用不到，只占个位置）
V_NAMES = dict(zip(KEYS, '丝耳女尸王手石草木土日虫山目口竹鱼禾月人心金宝火言水'))
V_ROOTS = dict(zip(KEYS, ['糸', '阝', '女', '尸', '王', '扌', '石', '艹', '木', '土', '日', '虫', '山',
                          '目', '口', '⺮', '魚', '禾', '月', '亻', '忄', '金', '宀', '火', '言', '氵']))

# 小码不是读音首字母的副根，按口诀第四节的说法分成四组（改这里时，口诀第四节的文字也要跟着改）
EXC_RULES = {
    '读 yi 取 i': '乙已弋乂亦衤',
    '首字母被占，往后取': '厶习矢饣匕也臣辰尤禺舟凡',
    '偏旁按俗名': '纟彳疒冫辶廴',
    '直接记': '卩又音隹',
}

# 分批：第 1 批＝全部主根；副根按使用量排序后切成三段
N_BATCH2 = 50
N_BATCH3 = 60
TOP_COMMON = 3500      # “常用字”口径：按字频排在前 3500 的 GB2312 字
TOP_TABLE = 1500       # 高频字表收多少字
TOP_TRAINER = 2500     # 练习器里收多少字
COMP_MIN_USE = 5       # 部件拆法表：一个部件至少出现在多少个常用字里才收
# 拆分图里第一、二、三……个字根的颜色
SPLIT_COLORS = ['#d1495b', '#1f78b4', '#2e8b57', '#d68910', '#7d3c98', '#5a6570']
SPLIT_COLOR_NAMES = ['红', '蓝', '绿', '橙', '紫', '灰']


# ───────────────────────── 读入 ─────────────────────────

def find_rime_dir(arg):
    cands = []
    if arg:
        cands.append(arg)
    if os.environ.get('XUMA_RIME_DIR'):
        cands.append(os.environ['XUMA_RIME_DIR'])
    if os.environ.get('APPDATA'):
        cands.append(os.path.join(os.environ['APPDATA'], 'Rime'))
    home = os.path.expanduser('~')
    cands += [
        os.path.join(home, 'Library', 'Rime'),
        os.path.join(home, '.local', 'share', 'fcitx5', 'rime'),
        os.path.join(home, '.config', 'ibus', 'rime'),
        os.path.join(home, '.config', 'fcitx', 'rime'),
    ]
    for d in cands:
        if os.path.isfile(os.path.join(d, DICT_NAME)) and os.path.isfile(os.path.join(d, CHAIFEN_NAME)):
            return d
    sys.exit('找不到 %s 和 %s。\n试过的目录：\n  %s\n请用 --rime-dir 指定 Rime 用户目录。'
             % (DICT_NAME, CHAIFEN_NAME, '\n  '.join(cands)))


def sha256_short(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for blk in iter(lambda: f.read(1 << 20), b''):
            h.update(blk)
    return h.hexdigest()[:16]


def load_dict(path):
    """返回 (version, entries)。entries 是 [(分区, 文本, 编码)]，保持文件顺序。"""
    version = '?'
    entries = []
    region = None
    started = False
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.rstrip('\r\n')
            if not started:
                m = re.match(r'version:\s*"?([^"\s]+)"?', line)
                if m:
                    version = m.group(1)
                if line == '...':
                    started = True
                continue
            if line.startswith('#'):
                region = line.lstrip('# ').rstrip(':：')
                continue
            if not line.strip():
                continue
            p = line.split('\t')
            if len(p) >= 2:
                entries.append((region, p[0], p[1]))
    return version, entries


TOKEN_RE = re.compile(r'\{[^}]*\}|.')


def tokens(s):
    return TOKEN_RE.findall(s)


def load_chaifen(path):
    """返回 {字: (字根列表, 全码（大小写区分大小码）, 字集, 标记)}"""
    out = {}
    pat = re.compile(r'〔(.*?)・([A-Za-z]+)・(.*?)〕(.*)')
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.rstrip('\r\n')
            if '\t' not in line:
                continue
            ch, rest = line.split('\t', 1)
            m = pat.match(rest)
            if m:
                out[ch] = (tokens(m.group(1)), m.group(2), m.group(3), m.group(4))
    return out


def load_charset(path):
    """方案自带的“常用字”集合；默认开着“常用字前置”，不在集合里的候选会被挪到后面。"""
    if not os.path.isfile(path):
        return None
    with open(path, encoding='utf-8') as f:
        m = re.search(r'local\s+str\s*=\s*"([^"]+)"', f.read())
    return set(m.group(1)) if m else None


def load_freq(path):
    freq = {}
    with open(path, encoding='utf-8') as f:
        for line in f:
            if line.startswith('#') or '\t' not in line:
                continue
            c, n = line.rstrip('\r\n').split('\t')[:2]
            freq[c] = int(n)
    return freq


def load_tsv(path, ncol, what):
    rows = []
    with open(path, encoding='utf-8') as f:
        for i, line in enumerate(f, 1):
            line = line.rstrip('\r\n')
            if not line.strip() or line.startswith('#'):
                continue
            p = line.split('\t')
            if len(p) != ncol:
                sys.exit('%s 第 %d 行不是 %d 列：%r' % (what, i, ncol, line))
            rows.append((i, p))
    return rows


def gb2312_chars():
    out = []
    for hi in range(0xB0, 0xF8):
        for lo in range(0xA1, 0xFF):
            try:
                out.append(bytes([hi, lo]).decode('gb2312'))
            except UnicodeDecodeError:
                pass
    return out


def parse_groups(text):
    """'1-2,8 3-6 7' → [[1, 2, 8], [3, 4, 5, 6], [7]]。
    一笔被两个字根分用时写成 2<450 和 2>450（这一笔横坐标小于、大于 450 的两截），记成 (2, '<', 450)。"""
    groups = []
    for g in text.split():
        idx = []
        for part in g.split(','):
            m = re.fullmatch(r'(\d+)([<>])(\d+)', part)
            if m:
                idx.append((int(m.group(1)), m.group(2), int(m.group(3))))
            elif '-' in part:
                a, b = part.split('-', 1)
                idx += list(range(int(a), int(b) + 1))
            else:
                idx.append(int(part))
        groups.append(idx)
    return groups


def stroke_no(item):
    return item if isinstance(item, int) else item[0]


def groups_ok(groups, nstrokes):
    """每一笔恰好用一次；被两个字根分用的一笔，必须正好是同一个位置的左右两截。"""
    use = collections.defaultdict(list)
    for g in groups:
        for item in g:
            use[stroke_no(item)].append(item)
    if sorted(use) != list(range(1, nstrokes + 1)):
        return False
    for items in use.values():
        if len(items) == 1 and isinstance(items[0], int):
            continue
        if (len(items) == 2 and all(not isinstance(x, int) for x in items)
                and items[0][2] == items[1][2] and set(x[1] for x in items) == set('<>')):
            continue
        return False
    return True


def load_outlines(path):
    """笔画轮廓：{字: [每一笔的 SVG 路径]}"""
    res = {}
    if not os.path.isfile(path):
        return res
    with open(path, encoding='utf-8') as f:
        for line in f:
            if line.startswith('#') or '\t' not in line:
                continue
            ch, js = line.rstrip('\r\n').split('\t', 1)
            res[ch] = json.loads(js)
    return res


def path_bbox(paths):
    """几条路径合起来的外框 (x0, y0, x1, y1)，坐标是轮廓数据自己的坐标系（y 轴向上）。"""
    xs, ys = [], []
    for d in paths:
        nums = [float(x) for x in re.findall(r'-?\d+(?:\.\d+)?', d)]
        xs += nums[0::2]
        ys += nums[1::2]
    return min(xs), min(ys), max(xs), max(ys)


def half_stroke(d, side, x, color):
    """一笔的左半截或右半截。"""
    cid = 'c%s%d' % ('l' if side == '<' else 'r', x)
    rect = (-300, x + 300) if side == '<' else (x, 1600)
    return ('<clipPath id="%s"><rect x="%d" y="-300" width="%d" height="1500"/></clipPath>'
            '<path d="%s" fill="%s" clip-path="url(#%s)"/>' % (cid, rect[0], rect[1], d, color, cid))


def svg_shape(paths, on, hi='#1f2328', lo='#c9d1d9', crop=False, standalone=True):
    """画一个字：on 里的笔画（从 0 数）用深色，其余用浅色。crop=True 时只画深色的那几笔，并裁到它们的外框。
    on 里的项可以是 (笔画, '<' 或 '>', 横坐标)，表示只取这一笔的半截。"""
    full = set(x for x in on if isinstance(x, int))
    part = [x for x in on if not isinstance(x, int)]
    halves = ''.join(half_stroke(paths[i], side, x, hi) for i, side, x in part)
    if crop:
        boxes = [path_bbox([paths[i]]) for i in sorted(full)]
        for i, side, x in part:
            b = path_bbox([paths[i]])
            boxes.append((b[0], b[1], min(b[2], x), b[3]) if side == '<' else (max(b[0], x), b[1], b[2], b[3]))
        x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
        x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
        side_len = max(x1 - x0, y1 - y0) + 80
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        view = '%d %d %d %d' % (cx - side_len / 2, 900 - cy - side_len / 2, side_len, side_len)
        body = ''.join('<path d="%s" fill="%s"/>' % (paths[i], hi) for i in sorted(full)) + halves
    else:
        view = '0 0 1024 1024'
        body = ''.join('<path d="%s" fill="%s"/>' % (d, hi if i in full else lo) for i, d in enumerate(paths)) + halves
    return '<svg%s viewBox="%s"><g transform="scale(1,-1) translate(0,-900)">%s</g></svg>' % (
        ' xmlns="http://www.w3.org/2000/svg"' if standalone else '', view, body)


def to_zero(group):
    """笔画序号从 1 起改成从 0 起。"""
    return [x - 1 if isinstance(x, int) else (x[0] - 1, x[1], x[2]) for x in group]


# ───────────────────────── 字根编码 ─────────────────────────

def derive_root_codes(entries, chaifen):
    """每个字根 → 两位编码（小写）。先用词库的“字根全码区”，其余从单字编码里反推。"""
    code = {}
    for region, text, c in entries:
        if region == '字根全码区' and len(c) == 2:
            code.setdefault(text, c)
    big = collections.defaultdict(collections.Counter)
    small = collections.defaultdict(collections.Counter)
    for ch, (r, full, _cs, _flag) in chaifen.items():
        n = len(r)
        up = [c for c in full if c.isupper()]
        lo = [c for c in full if c.islower()]
        if n == 1:
            if len(full) == 2:
                big[r[0]][full[0]] += 1
                small[r[0]][full[1]] += 1
        elif len(up) == 4 and n >= 4:
            for t, c in zip([r[0], r[1], r[-2], r[-1]], up):
                big[t][c] += 1
        elif len(up) == 3 and len(lo) == 1 and n >= 3:
            for t, c in zip([r[0], r[1], r[-1]], up):
                big[t][c] += 1
        elif len(up) == 2 and n == 2:
            for t, c in zip(r, up):
                big[t][c] += 1
            if len(lo) == 1:
                small[r[1]][lo[0]] += 1
            elif len(lo) == 2:
                small[r[1]][lo[0]] += 1
                small[r[0]][lo[1]] += 1
    for t in big:
        if t in code:
            continue
        b = big[t].most_common(1)[0][0].lower()
        # 只当首根、后面又总是接满四根的字根，小码从不出现：它只可能是主根，取 u
        s = small[t].most_common(1)[0][0] if small[t] else 'u'
        code[t] = b + s
    return code


def encode(roots, code):
    """按徐码规则由字根序列算出全码（大码大写、小码小写）。"""
    f = [code[t] for t in roots]
    n = len(f)
    if n == 1:
        return f[0][0].upper() + f[0][1]
    if f[0][1] in 'uv':                       # 首根是主根
        if n >= 4:
            return (f[0][0] + f[1][0] + f[-2][0] + f[-1][0]).upper()
        return ''.join(x[0] for x in f).upper() + f[-1][1]
    if n >= 3:                                # 首根是副根
        return (f[0][0] + f[1][0] + f[-1][0]).upper() + f[0][1]
    return (f[0][0] + f[1][0]).upper() + f[1][1] + f[0][1]


# ───────────────────────── 小工具 ─────────────────────────

def pinyin_initial(py):
    s = unicodedata.normalize('NFD', py)
    s = ''.join(c for c in s if not unicodedata.combining(c))
    m = re.search(r'[a-z]', s.lower())
    return m.group(0) if m else ''


def fmt_note(note):
    """〈出击画〉 → 出、击、画"""
    return re.sub(r'〈(.*?)〉', lambda m: '、'.join(m.group(1)), note)


def sentence(*parts):
    """把几段话接成一句，段与段之间补上句号。"""
    out = ''
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if out and out[-1] not in '。：；，！？':
            out += '。'
        out += p
    if out and out[-1] not in '。！？':
        out += '。'
    return out


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)


def pct(x, tot, nd=1):
    return ('%.' + str(nd) + 'f%%') % (100.0 * x / tot)


def chunks(seq, n):
    seq = list(seq)
    return [seq[i:i + n] for i in range(0, len(seq), n)]


def Cap(s):
    return s[0].upper() + s[1:]


# ───────────────────────── 主流程 ─────────────────────────

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--rime-dir', help='Rime 用户目录（里面有 %s）' % DICT_NAME)
    ap.add_argument('--out', default=ROOT, help='输出到哪个仓库根目录（默认是本脚本的上一级）')
    ap.add_argument('--refresh-collisions', action='store_true', help='重新生成 Rime 四码让位表和三码排序字集')
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(errors='replace')
    except Exception:
        pass

    rime = find_rime_dir(args.rime_dir)
    dict_path = os.path.join(rime, DICT_NAME)
    chaifen_path = os.path.join(rime, CHAIFEN_NAME)
    version, entries = load_dict(dict_path)
    chaifen = load_chaifen(chaifen_path)
    charset = load_charset(os.path.join(rime, CHARSET_NAME))
    freq = load_freq(os.path.join(HERE, '字频.tsv'))
    if not charset:
        sys.exit('缺少常用字集：%s，请用完整的上游方案生成教案数据。' % CHARSET_NAME)
    notes = [dict(line=i, slot=p[0].lower(), tok=p[1], role=p[2], name=p[3], pinyin=p[4], note=p[5])
             for i, p in load_tsv(os.path.join(HERE, '字根注释.tsv'), 6, '字根注释.tsv')]
    keynotes = {p[0].lower(): dict(line=i, feature=p[1], hint=p[2], verse=p[3], mapping=p[4], skip=p[5])
                for i, p in load_tsv(os.path.join(HERE, '键位注释.tsv'), 6, '键位注释.tsv')}
    print('词库：%s（版本 %s，%d 条）' % (dict_path, version, len(entries)))
    print('拆分表：%s（%d 字）' % (chaifen_path, len(chaifen)))
    code = derive_root_codes(entries, chaifen)
    # 个别字根只出现在字的中间，编码里从来取不到它，没法反推：按注释里写的码位取
    declared = []
    for n in notes:
        if n['tok'] not in code:
            code[n['tok']] = n['slot']
            declared.append(n['tok'])
    if declared:
        print('以下字根无法从单字编码反推，码位取自字根注释：%s' % ' '.join(declared))

    # ── 自检 1：用字根表 + 编码规则重算全部 GB2312 字的全码 ──
    gb_all = [c for c in gb2312_chars() if c in chaifen]
    bad = []
    for c in gb_all:
        r, full, _cs, _flag = chaifen[c]
        if any(t not in code for t in r):
            bad.append((c, ''.join(r), full, '有未知字根'))
        elif encode(r, code) != full:
            bad.append((c, ''.join(r), full, encode(r, code)))
    if bad:
        for b in bad[:30]:
            print('  规则复算不一致：', b)
        sys.exit('规则复算失败 %d 字，停止。词库可能换了版本，请检查。' % len(bad))
    print('自检：%d 个 GB2312 字按「字根表+编码规则」复算全码，全部一致。' % len(gb_all))

    # ── 字频与排序 ──
    order = {c: i for i, c in enumerate(gb_all)}
    gb = sorted(gb_all, key=lambda c: (-freq.get(c, 0), order[c]))
    rank = {c: i + 1 for i, c in enumerate(gb)}
    total = sum(freq.get(c, 0) for c in gb)
    common = set(gb[:TOP_COMMON])

    # ── 码位统计 ──
    tok_w = collections.Counter()        # 字形出现次数，按字频加权
    tok_n = collections.Counter()        # 含这个字形的 GB2312 字数
    tok_nc = collections.Counter()       # 其中常用字数
    tok_ex = collections.defaultdict(list)
    slot_w = collections.Counter()
    occ_total = 0
    for c in gb:
        r = chaifen[c][0]
        f = freq.get(c, 0)
        for t in r:
            tok_w[t] += f
            slot_w[code[t]] += f
            occ_total += f
        for t in set(r):
            tok_n[t] += 1
            if c in common:
                tok_nc[t] += 1
            if len(tok_ex[t]) < 6:
                tok_ex[t].append(c)
    used_tokens = set(tok_n)
    slots = sorted(slot_w)                       # 简体用到的全部码位
    main_slots = [s for s in slots if s[1] in 'uv']
    sub_slots = sorted([s for s in slots if s[1] not in 'uv'], key=lambda s: (-slot_w[s], s))
    batch = {s: 1 for s in main_slots}
    for i, s in enumerate(sub_slots):
        batch[s] = 2 if i < N_BATCH2 else 3 if i < N_BATCH2 + N_BATCH3 else 4

    # ── 自检 2：字根注释与词库对得上 ──
    note_by_tok = {}
    errs = []
    for n in notes:
        t = n['tok']
        where = '字根注释.tsv 第 %d 行' % n['line']
        if t in note_by_tok:
            errs.append('%s：字根 %s 重复' % (where, t))
        note_by_tok[t] = n
        if code.get(t) != n['slot']:
            errs.append('%s：%s 写的是 %s，词库是 %s' % (where, t, Cap(n['slot']), code.get(t)))
        if t not in used_tokens:
            errs.append('%s：%s 在简体（GB2312）里没用到' % (where, t))
        if n['role'] not in ('主', '变', '形'):
            errs.append('%s：角色只能是 主／变／形' % where)
        for grp in re.findall(r'〈(.*?)〉', n['note']):
            for ch in grp:
                if ch not in chaifen:
                    errs.append('%s：例字 %s 不在拆分表里' % (where, ch))
                elif t not in chaifen[ch][0]:
                    errs.append('%s：例字 %s 的拆分（%s）里没有 %s' % (where, ch, ''.join(chaifen[ch][0]), t))
    for t in sorted(used_tokens - set(note_by_tok)):
        errs.append('字根 %s（%s）没有注释' % (t, code[t]))
    notes_by_slot = collections.defaultdict(list)
    for n in notes:
        notes_by_slot[n['slot']].append(n)
    for s in slots:
        prim = [n for n in notes_by_slot[s] if n['role'] == '主']
        if s[1] != 'u' and len(prim) != 1:
            errs.append('码位 %s 应该恰有一个「主」字形，现在有 %d 个' % (Cap(s), len(prim)))
        if s[1] == 'u' and any(n['role'] != '形' for n in notes_by_slot[s]):
            errs.append('码位 %s 是第二主根，角色都应写「形」' % Cap(s))

    def primary(s):
        return [n for n in notes_by_slot[s] if n['role'] == '主'][0]

    # ── 自检 3：键位注释（口诀主根句）与词库对得上 ──
    key_map = {}                 # 键 → [(名字, [字根…])]
    for k in KEYS:
        if k not in keynotes:
            errs.append('键位注释.tsv 缺少 %s 键' % k.upper())
            continue
        kn = keynotes[k]
        where = '键位注释.tsv 第 %d 行（%s 键）' % (kn['line'], k.upper())
        covered = set()
        items = []
        for item in kn['mapping'].split():
            if '=' not in item:
                errs.append('%s：「%s」不是 名字=字根 的写法' % (where, item))
                continue
            name, rhs = item.split('=', 1)
            shapes = rhs.split('+')
            is_name = name.startswith('~')
            name = name.lstrip('~')
            if name not in kn['verse']:
                errs.append('%s：主根句里没有「%s」' % (where, name))
            for t in shapes:
                if code.get(t, '')[:1] != k or code.get(t, ' ?')[1] not in 'uv':
                    errs.append('%s：%s 不是 %s 键的主根（词库是 %s）' % (where, t, k.upper(), code.get(t)))
                if not is_name:
                    if name not in chaifen:
                        errs.append('%s：例字 %s 不在拆分表里' % (where, name))
                    elif t not in chaifen[name][0]:
                        errs.append('%s：例字 %s 的拆分（%s）里没有 %s'
                                    % (where, name, ''.join(chaifen[name][0]), t))
                covered.add(t)
            items.append((name, shapes))
        key_map[k] = items
        skip = set(kn['skip'].split())
        for s in (k + 'v', k + 'u'):
            for n in notes_by_slot.get(s, []):
                t = n['tok']
                if n['role'] == '变' or tok_nc[t] == 0:
                    continue
                if t not in covered and t not in skip:
                    errs.append('%s：主根句没有提到 %s（%s）' % (where, t, Cap(s)))
    for k in KEYS:
        got = code.get(V_ROOTS[k])
        if got != k + 'v':
            errs.append('分区歌：%s 键的首主根应是 %s，词库里它是 %s' % (k.upper(), V_ROOTS[k], got))
    if errs:
        for e in errs:
            print('  注释问题：', e)
        sys.exit('人工注释有 %d 处和词库对不上，停止。' % len(errs))
    print('自检：字根注释 %d 行、键位注释 %d 行，与词库逐项一致，例字全部核对通过。'
          % (len(notes), len(keynotes)))

    # ── 自检 4：笔画分组（哪几笔属于哪个字根）与拆分表、笔画轮廓对得上 ──
    outlines = load_outlines(os.path.join(HERE, '笔画轮廓.tsv'))
    groups = collections.OrderedDict()          # 字 → [[笔画序号（从 1 起）…] 每个字根一组]
    gpath = os.path.join(HERE, '笔画分组.tsv')
    if os.path.isfile(gpath) and outlines:
        for i, p in load_tsv(gpath, 2, '笔画分组.tsv'):
            ch = p[0]
            where = '笔画分组.tsv 第 %d 行（%s）' % (i, ch)
            try:
                g = parse_groups(p[1])
            except ValueError:
                errs.append('%s：分组的写法不对' % where)
                continue
            if ch not in chaifen:
                errs.append('%s：拆分表里没有这个字' % where)
            elif ch not in outlines:
                errs.append('%s：笔画轮廓.tsv 里没有这个字，先运行 python 工具/get_strokes.py %s' % (where, ch))
            elif len(g) != len(chaifen[ch][0]):
                errs.append('%s：分了 %d 组，但这个字有 %d 个字根（%s）'
                            % (where, len(g), len(chaifen[ch][0]), ' '.join(chaifen[ch][0])))
            elif not groups_ok(g, len(outlines[ch])):
                errs.append('%s：这个字共 %d 笔，每一笔要恰好分给一个字根' % (where, len(outlines[ch])))
            elif [min(map(stroke_no, grp)) for grp in g] != sorted(min(map(stroke_no, grp)) for grp in g):
                errs.append('%s：各组第一笔的先后和字根的顺序不一致' % where)
            else:
                groups[ch] = g
        if errs:
            for e in errs:
                print('  注释问题：', e)
            sys.exit('笔画分组有 %d 处问题，停止。' % len(errs))
    shape = {}                                   # 字根 → (图例字, [高亮的笔画，从 0 数])
    for ch, g in groups.items():
        for t, grp in zip(chaifen[ch][0], g):
            shape.setdefault(t, (ch, to_zero(grp)))
    # 要配图的字根：没有独立字符的（花括号名字），和用了生僻字符（基本平面以外）、很多字体显示不出来的
    named = [t for t in sorted(used_tokens) if (t.startswith('{') or ord(t[0]) >= 0x20000) and tok_nc[t] > 0]
    if groups:
        lack = [t for t in named if t not in shape]
        print('自检：笔画分组 %d 个字，与拆分表、笔画轮廓一致；%d 个没有独立字符或字符生僻的字根里 %d 个有图样%s。'
              % (len(groups), len(named), len(named) - len(lack), ('，还缺：' + ' '.join(lack)) if lack else ''))
    else:
        print('提示：没有 工具/笔画分组.tsv 或 工具/笔画轮廓.tsv，没有独立字符的字根只显示名字。')

    def shape_file(t):
        return (t.strip('{}') if t.startswith('{') else 'u%x' % ord(t)) + '.svg'

    def tok_md(t):
        """Markdown 里显示一个字根：要配图的，在后面跟一张图。"""
        if t in shape and t in named:
            return '%s <img src="字形/%s" width="34" alt="">' % (t, shape_file(t))
        return t

    # ── 候选顺序、简码 ──
    cands = collisions.candidates(entries, charset)
    rules, collision_counts = collisions.derive(cands, {c: chaifen[c][1].lower() for c in gb}, freq)
    short_chars = collisions.short_char_data(gb2312_chars(), charset, chaifen)
    if args.refresh_collisions:
        collisions.write_rules(rules)
        write(collisions.CHARS_FILE, short_chars)
    elif rules != collisions.read_rules() or short_chars != collisions.CHARS_FILE.read_text(encoding='utf-8'):
        sys.exit('Rime 候选排序数据和词库或字频不一致。请核对基础方案，确认后用 --refresh-collisions 重新生成。')
    original_first = {ts[0] for ts in cands.values() if ts}
    collisions.apply(cands, rules)
    best = {}                                    # 字 → 它排第一的最短编码
    for c, lst in cands.items():
        if not lst:
            continue
        t = lst[0]
        if len(t) == 1 and (t not in best or len(c) < len(best[t])):
            best[t] = c
    jian1 = [(c, t) for r, t, c in entries if r == '一简一选区']
    jian2 = [(c, t) for r, t, c in entries if r == '二简一选区']
    jian3 = [(c, t) for r, t, c in entries if r == '三简一选区']
    words2 = collections.defaultdict(list)
    for r, t, c in entries:
        if r in ('二简二选简词区', '二简三选简词区'):
            words2[c].append(t)

    def keystrokes(codestr):
        return len(codestr) + (1 if len(codestr) < 4 else 0)

    def root_typing(t, s):
        """怎么把字根本身打出来：返回 (编码, 第几位)。优先两码，其次替身码（小码再打一次）。"""
        res = []
        for c in (s, s + s[1]):
            if t in cands.get(c, []):
                res.append((cands[c].index(t) + 1, len(c), c))
        if not res:
            return None
        pos, _n, c = min(res)
        return c, pos

    # ── 覆盖率 ──
    def cover(known):
        return sum(freq.get(c, 0) for c in gb if all(code[t] in known for t in chaifen[c][0]))

    cov1 = cover(set(main_slots))
    cov2 = cover(set(s for s in slots if batch[s] <= 2))
    cov3 = cover(set(s for s in slots if batch[s] <= 3))
    len_dist = collections.Counter()
    ks_short = ks_full = 0
    no_first = []
    for c in gb:
        f = freq.get(c, 0)
        full = chaifen[c][1]
        sc = best.get(c)
        if sc is None:
            no_first.append(c)
            sc = full.lower()
        len_dist[len(sc)] += f
        ks_short += f * keystrokes(sc)
        ks_full += f * keystrokes(full)
    first_main = sum(freq.get(c, 0) for c in gb if code[chaifen[c][0][0]][1] in 'uv')
    nroots = collections.Counter()
    for c in gb:
        nroots[min(len(chaifen[c][0]), 5)] += freq.get(c, 0)
    zone_first = collections.Counter()
    zone_slots = collections.Counter()
    for c in gb:
        zone_first[ZONE_OF[code[chaifen[c][0][0]][0]]] += freq.get(c, 0)
    for s in slots:
        zone_slots[ZONE_OF[s[0]]] += 1
    top_cov = {n: sum(freq.get(c, 0) for c in gb[:n]) for n in (100, 300, 500, 1000, 1500, 2500, 3500)}

    def char_batch(ch):
        return max(batch[code[t]] for t in chaifen[ch][0])

    # 小码例外：副根的小码不是读音首字母
    exc = []
    for s in sub_slots:
        p = primary(s)
        if p['pinyin'] and pinyin_initial(p['pinyin']) != s[1]:
            exc.append(s)
    exc.sort()
    exc_set = set(exc)
    # 口诀第四节把这些例外归成了几条规律，这里核对归纳没有漏、也没有多
    got = set(primary(s)['tok'] for s in exc)
    want = set(''.join(EXC_RULES.values()))
    if got != want:
        sys.exit('小码例外和口诀里归纳的规律对不上。多出：%s；缺少：%s。请改 build_data.py 里的 EXC_RULES 和口诀第四节的文字。'
                 % (' '.join(sorted(got - want)) or '无', ' '.join(sorted(want - got)) or '无'))

    # 每个键：副根按使用量排序
    key_subs = {k: sorted([s for s in sub_slots if s[0] == k], key=lambda s: (-slot_w[s], s)) for k in KEYS}

    def is_rare_slot(s):
        return all(tok_nc[n['tok']] == 0 for n in notes_by_slot[s])

    def mark(s):
        t = primary(s)['tok']
        return '%s(%s)' % (t, s[1]) if s in exc_set else t

    def sub_verse(k):
        """副根句：按使用量四个一组；不够四个时用「归＋键名」凑满节拍。小码例外的在括号里标出小码。"""
        toks = [mark(s) for s in key_subs[k] if not is_rare_slot(s)]
        groups = chunks(toks, 4)
        if not groups:
            return ''
        last = groups[-1]
        K = k.upper()
        if len(last) == 3:
            tail = ''.join(last) + ' ' + K
        elif len(last) == 2:
            tail = ''.join(last) + '归 ' + K
        elif len(last) == 1:
            tail = last[0] + '字归 ' + K
        else:
            tail = ''.join(last)
        return '，'.join([''.join(g) for g in groups[:-1]] + [tail])

    out = args.out
    stamp = '\n> 本文件由 `工具/build_data.py` 从词库生成，不要手改。词库版本 %s。\n' % version

    # ───────────── 数据/字根表.md ─────────────
    md = ['# 字根表（简体）\n', stamp, '''
这张表列出简体字（GB2312 的 %d 个字）用到的全部字根，共 %d 个码位、%d 种字形，按键位排列。
每个字根的编码是两个字母：**大码**（所在的键，大写）加**小码**（小写）。

- **首主根**：小码 v，每键一个。
- **第二主根**：小码 u，是一组笔画或零碎形状，同一键上的都算同一个码。
- **副根**：小码是其他字母，一般是字根读音的首字母。

「批」是建议的学习批次：1＝主根（%d 个码位），2＝最常用的 %d 个副根，3＝其次的 %d 个，4＝剩下的 %d 个。
「罕」表示常用 %d 字里用不到这个字形，可以先跳过。

例字按字频从高到低取。花括号如 `{微上}` 表示这个字根没有独立的字符，名字是「例字＋位置」，输入法的拆分提示里也这样写。
这样的字根，还有用了生僻字符、很多字体显示不出来的字根，后面都附了一张小图：深色的几笔就是这个字根，浅色的是它所在的例字。想一眼看全 26 个键，可[打开网页版字根图](https://k1tacy.github.io/xuma-press/数据/字根图.html)，或用浏览器打开 [`字根图.html`](字根图.html)。
''' % (len(gb), len(slots), len(used_tokens), len(main_slots), N_BATCH2, N_BATCH3,
            len(sub_slots) - N_BATCH2 - N_BATCH3, TOP_COMMON)]
    for t in named:                              # 数据/字形/*.svg：没有独立字符的字根的图样
        if t in shape:
            host, on = shape[t]
            write(os.path.join(out, '数据', '字形', shape_file(t)), svg_shape(outlines[host], on) + '\n')
    tsv = ['码位\t字根\t角色\t批次\t使用量占比\t含此字形的字数\t其中常用字数\t打出它的编码\t候选位置\t例字\n']

    def tsv_row(s, n):
        t = n['tok']
        rt = root_typing(t, s) if len(t) == 1 else None
        tsv.append('%s\t%s\t%s\t%s\t%.3f%%\t%d\t%d\t%s\t%s\t%s\n' % (
            Cap(s), t, n['role'], batch[s], 100.0 * tok_w[t] / occ_total, tok_n[t], tok_nc[t],
            rt[0] if rt else '', rt[1] if rt else '', ''.join(tok_ex[t])))

    for zone, ks in ZONES:
        md.append('\n## %s区（%s–%s）\n' % (zone, ks[0].upper(), ks[-1].upper()))
        for k in ks:
            kn = keynotes[k]
            md.append('\n### %s\n\n' % k.upper())
            md.append('%s%s\n\n' % (kn['feature'], ('字母联想：%s。' % kn['hint']) if kn['hint'] else ''))
            md.append('| 码 | 字根 | 说明 | 高频例字 | 批 |\n|:--|:--|:--|:--|:-:|\n')
            for s in [k + 'v', k + 'u'] + key_subs[k]:
                if s not in slot_w:
                    continue
                rows = notes_by_slot[s]
                if s[1] == 'u':
                    for n in rows:
                        t = n['tok']
                        desc = sentence('第二主根', n['name'] if n['name'] not in (t, t.strip('{}')) else '',
                                        fmt_note(n['note']))
                        md.append('| %s | %s | %s | %s | %s |\n' % (
                            Cap(s), tok_md(t), desc, ' '.join(tok_ex[t]), '罕' if tok_nc[t] == 0 else batch[s]))
                        tsv_row(s, n)
                    continue
                p = primary(s)
                vars_ = [n for n in rows if n['role'] != '主']
                shown = [p['tok']] + [n['tok'] for n in vars_ if tok_nc[n['tok']] > 0]
                name = p['name'] if p['name'] != p['tok'] else ''
                note = fmt_note(p['note'])
                if s[1] == 'v':
                    if note.startswith('首主根。'):
                        note = note[len('首主根。'):]
                    desc = sentence('**首主根**' + ('，' + name if name else ''), note)
                else:
                    desc = sentence('，'.join(x for x in (name, '读 ' + p['pinyin'] if p['pinyin'] else '') if x), note)
                for n in vars_:
                    if tok_nc[n['tok']] > 0 and n['note']:
                        desc += '变形 %s：%s' % (n['tok'], sentence(fmt_note(n['note'])))
                exs = [' '.join(tok_ex[t][:6 if len(shown) == 1 else 4]) for t in shown]
                md.append('| %s | %s | %s | %s | %s |\n' % (
                    Cap(s), ' '.join(tok_md(x) for x in shown), desc, ' ／ '.join(exs),
                    '罕' if is_rare_slot(s) else batch[s]))
                for n in rows:
                    tsv_row(s, n)

    def exc_table():
        t = ['| 码 | 字根 | 读音 | 记法 |\n|:--|:--|:--|:--|\n']
        for s in exc:
            p = primary(s)
            why = fmt_note(p['note']).split('。')[0] + '。'
            t.append('| %s | %s | %s | %s |\n' % (Cap(s), p['tok'], p['pinyin'], why))
        return ''.join(t)

    md.append('\n## 小码不是读音首字母的副根（共 %d 个）\n\n其余 %d 个副根的小码都是读音的首字母。\n\n'
              % (len(exc), len(sub_slots) - len(exc)))
    md.append(exc_table())
    write(os.path.join(out, '数据', '字根表.md'), ''.join(md))
    write(os.path.join(out, '数据', '字根表.tsv'), ''.join(tsv))

    # ───────────── 数据/拆分特例.md ─────────────
    # 「不能按部件直觉拆」的常用字：它的拆分不等于各个部件的拆分接起来
    special = []
    comp_path = os.path.join(HERE, '部件.tsv')
    if os.path.isfile(comp_path):
        ids = {p[0]: p[1] for _i, p in load_tsv(comp_path, 2, '部件.tsv')}
        idc = set('⿰⿱⿲⿳⿴⿵⿶⿷⿸⿹⿺⿻')

        def parts(s):
            ps = [c for c in s if c not in idc]
            if s[:1] == '⿺' and len(ps) >= 2 and ps[0] in '辶廴':     # 走之、建之是最后写的
                ps = ps[1:] + ps[:1]
            return ps

        def naive(ch, bamboo):
            res = []
            for c in parts(ids[ch]):
                if c == '竹' and bamboo:                               # 部件数据把竹字头也写成「竹」
                    res.append('⺮')
                elif c in chaifen:
                    res += chaifen[c][0]
                elif c in code:
                    res.append(c)
                else:
                    return None
            return res

        for ch in gb[:TOP_COMMON]:
            real = chaifen[ch][0]
            if len(real) == 1 or ch not in ids:
                continue
            want = [code[t] for t in real]
            if ids[ch] == ch:
                special.append((ch, '独体', ''))
                continue
            guesses = [g for g in (naive(ch, True), naive(ch, False)) if g is not None]
            shown = '＋'.join(parts(ids[ch]))
            if re.search('[\u2460-\u2473]', shown):                    # 圈码数字代表没有编码的部件
                shown = '（含没有名字的部件）'
            if not guesses:
                special.append((ch, '其他', shown))
            elif any([code[t] for t in g] == want for g in guesses):
                continue
            elif any(sorted(code[t] for t in g) == sorted(want) for g in guesses):
                special.append((ch, '顺序', shown))
            else:
                special.append((ch, '重组', shown))
        n500 = sum(1 for ch, _k, _s in special if rank[ch] <= 500)
        md = ['# 拆分特例：不能按部件直觉拆的常用字\n', stamp, '''
绝大多数字的拆法就是「把各个部件的拆法接起来」。下面这 %d 个字不是这样：按部件去拆会拆错，只能单独记。
范围是字频最高的 %d 个字，按字频排列，其中 %d 个在最常用的 500 字里，先看它们。

类型的意思：

- **独体**：整个字没法按部件分开，要直接拆到字根。
- **重组**：按部件拆出来的字根和实际不一样。常见的原因是相邻部件的笔画合成了更大的字根，或者按规则字根要换一种取法。
- **顺序**：字根一样，先后不一样。字根按第一笔落笔的先后排，见第 6 课。
- **其他**：部件本身比较生僻，不好凭直觉拆。

「按部件看」是这个字通常被认作哪几个部件。

| 序 | 字 | 按部件看 | 实际拆分 | 全码 | 类型 |
|--:|:-:|:--|:--|:--|:--|
''' % (len(special), TOP_COMMON, n500)]
        for ch, kind, shown in special:
            md.append('| %d | %s | %s | %s | %s | %s |\n' % (
                rank[ch], ch, shown or '（不再分）', ' '.join(chaifen[ch][0]), chaifen[ch][1], kind))
        write(os.path.join(out, '数据', '拆分特例.md'), ''.join(md))
        print('拆分特例：常用 %d 字里有 %d 个不能按部件直觉拆（前 500 字里 %d 个）。' % (TOP_COMMON, len(special), n500))

        # ── 数据/部件拆法.md：本身不是字根、但到处出现的部件，整个记住它的拆法 ──
        comp_use = collections.defaultdict(list)
        for ch in gb[:TOP_COMMON]:
            if ch not in ids or ids[ch] == ch:
                continue
            real = [code[t] for t in chaifen[ch][0]]
            for c in set(parts(ids[ch])):
                if c == ch or c not in chaifen or len(chaifen[c][0]) < 2:
                    continue
                sub = [code[t] for t in chaifen[c][0]]
                if any(real[i:i + len(sub)] == sub for i in range(len(real) - len(sub) + 1)):
                    comp_use[c].append(ch)
        comps = sorted([c for c in comp_use if len(comp_use[c]) >= COMP_MIN_USE],
                       key=lambda c: (-sum(freq.get(x, 0) for x in comp_use[c]), c))
        md = ['# 部件拆法：不是字根的常见部件\n', stamp, '''
有些部件到处出现，但它本身不是字根，要再拆一次。把它的拆法当成一个整体记住，遇到含有它的字就不用重新想。
下面是常用 %d 字里至少出现在 %d 个字中的这类部件，共 %d 个，按用到它的字的字频排列。

- **拆法**：这个部件拆成哪几个字根。它出现在别的字里时，这几个字根照样按这个顺序出现。
- **单独成字时的全码**：这个部件自己当一个字打时的编码。
- 少数字虽然含有这个部件，拆法却不是这样，它们列在 [拆分特例](拆分特例.md) 里。

| 部件 | 拆法 | 单独成字时的全码 | 含有它的常用字（按字频） | 字数 |
|:-:|:--|:--|:--|--:|
''' % (TOP_COMMON, COMP_MIN_USE, len(comps))]
        for c in comps:
            md.append('| %s | %s | %s | %s | %d |\n' % (
                c, ' '.join(chaifen[c][0]), chaifen[c][1], ' '.join(comp_use[c][:10]), len(comp_use[c])))
        write(os.path.join(out, '数据', '部件拆法.md'), ''.join(md))
        print('部件拆法：%d 个不是字根的常见部件。' % len(comps))
    else:
        print('提示：没有 工具/部件.tsv，不生成 数据/拆分特例.md。')

    # ───────────── 数据/副根分批.md ─────────────
    covs = {2: cov2, 3: cov3, 4: total}
    md = ['# 副根分批学习表\n', stamp, '''
副根共 %d 个，按使用量从高到低分成三批来学（第 1 批是主根，见第 3 课）。每一批里按键位排列，
同一个键上越靠前的越常用。带「※」的是小码不等于读音首字母的，要单独记，规律见 [口诀](../口诀/字根口诀.md) 第四节。
''' % len(sub_slots)]
    for b in (2, 3, 4):
        lst = [s for s in sub_slots if batch[s] == b and not is_rare_slot(s)]
        md.append('\n## 第 %d 批（%d 个）\n\n学完这一批，日常文本里能完整拆出来的字占 %s。\n\n'
                  % (b, len(lst), '100%' if b == 4 else pct(covs[b], total)))
        md.append('| 键 | 副根 |\n|:-:|:--|\n')
        for k in KEYS:
            items = []
            for s in key_subs[k]:
                if batch[s] != b or is_rare_slot(s):
                    continue
                p = primary(s)
                label = p['name'] if p['name'] != p['tok'] and not p['name'].startswith(p['tok']) else ''
                items.append('%s `%s`%s%s' % (p['tok'], Cap(s), '※' if s in exc_set else '',
                                             '（%s）' % label if label else ''))
            if items:
                md.append('| %s | %s |\n' % (k.upper(), '　'.join(items)))
    rare = [primary(s)['tok'] + ' `' + Cap(s) + '`' for s in sub_slots if is_rare_slot(s)]
    if rare:
        md.append('\n不用学的：%s。它们是繁体字根，常用简体字里用不到。\n' % '、'.join(rare))
    write(os.path.join(out, '数据', '副根分批.md'), ''.join(md))

    # ───────────── 口诀/字根口诀.md ─────────────
    md = ['# 徐码字根口诀（简体）\n', stamp, '''
适用于新徐码 2023-01-15 码表和[本仓库的徐码方案](../Rime/README.md)。只收简体字用得到的字根：%d 个码位。
口诀里的每一项都由脚本对照词库核对过。每个字根长什么样、出现在哪些字里，查 [`数据/字根表.md`](../数据/字根表.md)。

## 怎么用

1. 先背**分区歌**：五句话，记住 26 个键各自的首主根，也就记住了五个区。
2. 再一键一键地背**键位口诀**。每个键两句：
   - **主根句**讲首主根和第二主根。第二主根多半没有名字，口诀里用一个含有它的常见字来代表，比如「出」代表「出」字里的 凵 和 屮。
     每个字代表的是哪几笔，[网页版字根图](https://k1tacy.github.io/xuma-press/数据/字根图.html)（[`数据/字根图.html`](../数据/字根图.html)）的第二页画了出来。
   - **副根句**把这个键的副根按常用程度从高到低排，四个一顿。越靠前越常用，背不全时先背前半句。
     句尾的「归 A」「字归 A」和单独的字母只是凑节拍，同时提醒你这是哪个键。
3. 副根的小码一般就是它读音的首字母，所以**念口诀时把字根的本音念出来**，小码就跟着记住了。
   小码不守这条规矩的副根有 %d 个，在口诀里用括号标出小码，例如「厶(i)」，全部列在最后一节。

## 一、分区歌

字根的大码由它的第一笔决定。26 个字母按字母表顺序切成五段，每段管一种起笔：

| 区（起笔） | 键 | 首主根 | 念作 |
|:--|:--|:--|:--|
''' % (len(slots), len(exc))]
    stroke_of = {'折': '折', '横': '横', '竖': '竖', '撇': '撇', '点': '点（点和捺）'}
    for zone, ks in ZONES:
        md.append('| %s | %s | %s | **%s** |\n' % (
            stroke_of[zone], ' '.join(ks.upper()),
            ' '.join(V_ROOTS[k] if (k + 'v') in slot_w else '（%s）' % V_ROOTS[k] for k in ks),
            ''.join(V_NAMES[k] for k in ks)))
    md.append('''
连起来念：**折，丝耳女尸；横，王手石草木土；竖，日虫山目口；撇，竹鱼禾月人心金；点，宝火言水。**

- 这里念的是偏旁的俗名：丝＝糸（绞丝底），耳＝阝，手＝扌，草＝艹，竹＝⺮，人＝亻，心＝忄，宝＝宀，水＝氵。
  成字的「手、人、心、水」另有自己的位置，不要混：偏旁和成字是两个字根，各按各的形状归键。
- Q 键的首主根是繁体的「魚」，简体字用不到，「鱼」在这里只是占个位置。简体的「鱼」是 Q 键的副根。
- 六种单笔画都是第二主根：横 `Gu`、竖 `Ku`、撇 `Pu`、点和捺 `Wu`；顺时针的折（横折、横钩、竖钩等）`Bu`，逆时针的折（竖折、竖弯钩、撇折等）`Cu`。

## 二、键位口诀

| 键 | 主根句 | 副根句 |
|:-:|:--|:--|
''')
    for k in KEYS:
        md.append('| **%s** | %s | %s |\n' % (k.upper(), keynotes[k]['verse'], sub_verse(k)))
    md.append('\n## 三、逐键说明\n')
    for zone, ks in ZONES:
        md.append('\n### %s区\n' % zone)
        for k in ks:
            kn = keynotes[k]
            md.append('\n**%s　%s ‖ %s**\n\n' % (k.upper(), kn['verse'], sub_verse(k)))
            md.append('- 特征：%s%s\n' % (kn['feature'], ('字母联想：%s。' % kn['hint']) if kn['hint'] else ''))
            parts = []
            for name, shapes in key_map[k]:
                cs = sorted(set(Cap(code[t]) for t in shapes))
                parts.append('%s＝%s（%s）' % (name, '、'.join(shapes), '、'.join(cs)))
            md.append('- 主根句：%s。\n' % '；'.join(parts))
            subs = ['%s `%s`' % (primary(s)['tok'], Cap(s)) for s in key_subs[k] if not is_rare_slot(s)]
            md.append('- 副根：%s。\n' % '　'.join(subs))
            rare = [primary(s)['tok'] + ' `' + Cap(s) + '`' for s in key_subs[k] if is_rare_slot(s)]
            if rare:
                md.append('- 口诀没收：%s。它是繁体字根，常用简体字里用不到。\n' % '　'.join(rare))
    md.append('\n## 四、小码不是读音首字母的 %d 个副根\n\n' % len(exc))
    md.append('''规律有三条，记住规律比逐个硬背省事：

1. **读 yi 的字根取 i**：乙、已、弋、乂、亦、衤。同键的「衣」取 y。
2. **首字母被同键别的字根占了，就往后取一个字母**：厶、习、矢、饣、匕取 i，也、臣取 e，辰取 n，尤、禺、舟取 o，凡取 a。
3. **几个偏旁按俗名记**：纟（绞丝旁）取 j，彳（双人旁）取 r，疒（病字旁）取 b，冫（两点水）取 s，辶（走之底）和廴（建之底）取 d。

剩下四个直接记：卩 e、又 o、音 n、隹 w。

''')
    md.append(exc_table())
    write(os.path.join(out, '口诀', '字根口诀.md'), ''.join(md))

    # ───────────── 数据/字根图.html ─────────────
    # 一简字由标题旁有可见标签的复选框（#j1sw）控制，不用脚本；打印时沿用它当时的状态。
    j1 = dict(jian1)

    def hesc(x):
        return x.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

    def glyph(t, color='var(--x-stroke)'):
        if t in shape and (t.startswith('{') or ord(t[0]) >= 0x20000):   # 没有字符或字符生僻的形状：画出来
            host, on = shape[t]
            name = hesc(t).replace('"', '&quot;')
            return '<span class="sv" role="img" aria-label="%s" title="%s">%s</span>' % (
                name, name, svg_shape(outlines[host], on, hi=color, crop=True, standalone=False))
        if t.startswith('{'):                     # 没有图样的就写名字
            return '<span class="nm">%s</span>' % hesc(note_by_tok[t]['name'])
        return hesc(t)

    kb_rows = []
    for ri, row in enumerate(('qwertyuiop', 'asdfghjkl', 'zxcvbnm')):
        cells = []
        for k in row:
            vv = [n for n in notes_by_slot.get(k + 'v', []) if tok_nc[n['tok']] > 0]
            vmain = ''.join(glyph(n['tok']) for n in vv if n['role'] == '主')
            vvar = ' '.join(glyph(n['tok']) for n in vv if n['role'] != '主')
            us = ' '.join(glyph(n['tok']) for n in notes_by_slot.get(k + 'u', []) if tok_nc[n['tok']] > 0)
            subs = []
            for sl in key_subs[k]:
                if is_rare_slot(sl):
                    continue
                pr = primary(sl)
                var = ''.join('<span class="var">%s</span>' % glyph(n['tok']) for n in notes_by_slot[sl]
                              if n['role'] == '变' and tok_nc[n['tok']] > 0)
                subs.append('<span class="r">%s%s<i%s>%s</i></span>' % (
                    glyph(pr['tok']), var, ' class="x"' if sl in exc_set else '', sl[1]))
            cells.append(
                '<div class="key z%s"><div class="hd"><div><b>%s</b><span class="zone-mark">%s区</span></div><span class="j1">%s</span></div>'
                '<div class="v">%s%s<i>v</i></div><div class="u">%s<i>u</i></div><div class="s">%s</div></div>' % (
                    ZONE_OF[k], k.upper(), ZONE_OF[k], hesc(j1.get(k, '')),
                    vmain or '<span class="none">（魚）</span>', ('<span class="var">%s</span>' % vvar) if vvar else '',
                    us, ' '.join(subs)))
        kb_rows.append('<div class="row r%d">%s</div>' % (ri, ''.join(cells)))

    # 第二页：主根句图解。口诀里用一个常见字代表一个没有名字的形状，这里把那几笔标出来
    cards = []
    for zone, ks in ZONES:
        for k in ks:
            items = []
            for name, shapes in key_map[k]:
                cs = '、'.join(sorted(set(Cap(code[t]) for t in shapes)))
                if name in groups and all(t in chaifen[name][0] for t in shapes):
                    on = [x for t, grp in zip(chaifen[name][0], groups[name]) if t in shapes for x in to_zero(grp)]
                    pic = '<span class="pic">%s</span>' % svg_shape(outlines[name], on, hi='var(--zone-ink)',
                                                                      lo='var(--x-stroke-rest)', standalone=False)
                else:
                    pic = '<span class="txt">%s</span>' % ''.join(glyph(t, 'var(--zone-ink)') for t in shapes)
                items.append('<div class="it">%s<div class="cap">%s<i>%s</i></div></div>' % (pic, hesc(name), cs))
            cards.append('<div class="card z%s"><div class="ch"><b>%s</b><span>%s</span></div><div class="its">%s</div></div>' % (
                zone, k.upper(), hesc(keynotes[k]['verse']), ''.join(items)))

    html = '''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>徐码简体字根图</title>
<meta name="darkreader-lock">
<link rel="stylesheet" href="../assets/theme.css"><script src="../assets/theme.js"></script>
<style>
@page { size: A4 landscape; margin: 7mm; }
* { box-sizing: border-box; }
body { margin: 0; padding: 14px 18px; color: var(--x-fg); background:var(--x-bg);
  font: 15px/1.45 "Microsoft YaHei","PingFang SC","Noto Sans CJK SC","Source Han Sans SC","SimSun-ExtB","SimSun-ExtG",sans-serif; }
h1 { display: inline-block; font-size: 22px; margin: 0 0 2px; }
h2 { font-size: 20px; margin: 0 0 2px; }
a { color:var(--x-accent); }
.theme-row { display:flex; justify-content:flex-end; margin-bottom:6px; }
.sub { color: var(--x-muted); font-size: 13px; margin-bottom: 10px; }
.page { width: 1500px; page-break-after: always; margin-bottom: 26px; }
#j1sw { position: absolute; width: 1px; height: 1px; margin: 0; opacity: 0; pointer-events: none; }
.sw { display: inline-flex; align-items: center; min-height: 24px; position: relative; margin-left: 16px; padding-left: 36px; font-size: 13px; color: var(--x-muted); cursor: pointer; user-select: none; }
.sw::before, .sw::after { content: ""; position: absolute; top: 50%%; transform: translateY(-50%%); }
.sw::before { left: 0; width: 30px; height: 16px; border: 1px solid var(--x-muted); border-radius: 8px; background: var(--x-line); }
.sw::after { left: 2px; width: 12px; height: 12px; border-radius: 6px; background: #fff; }
#j1sw:checked ~ .sw::before { background: var(--x-accent); }
#j1sw:checked ~ .sw::after { left: 16px; }
#j1sw:focus-visible ~ .sw, .keyboard-scroll:focus-visible { outline: 2px solid var(--x-accent); outline-offset: 3px; border-radius: 4px; }
#j1sw:checked ~ .keyboard-scroll .j1 { display: inline; }
.j1n { display: none; }
#j1sw:checked ~ .legend .j1n { display: block; }
.scroll-hint { margin: 0 0 6px; color: var(--x-muted); font-size: 13px; }
.keyboard { display: grid; width: max-content; gap: 6px; }
.row { display: grid; grid-auto-flow: column; grid-auto-columns: 140px; justify-content: start; gap: 6px; }
.r1 { margin-left: 48px; } .r2 { margin-left: 120px; }
.key { height: 228px; border: 1px solid var(--x-line); border-radius: 8px; padding: 5px 7px; }
.z折 { --zone-bg:var(--x-zone-a); --zone-ink:var(--x-zone-ink-a); }
.z横 { --zone-bg:var(--x-zone-b); --zone-ink:var(--x-zone-ink-b); }
.z竖 { --zone-bg:var(--x-zone-c); --zone-ink:var(--x-zone-ink-c); }
.z撇 { --zone-bg:var(--x-zone-d); --zone-ink:var(--x-zone-ink-d); }
.z点 { --zone-bg:var(--x-zone-e); --zone-ink:var(--x-zone-ink-e); }
.key, .card { background:var(--zone-bg); border-top:2px solid var(--zone-ink); }
.hd { display: flex; justify-content: space-between; align-items: baseline; line-height: 30px; }
.hd b { font-size: 21px; color:var(--zone-ink); } .j1 { display: none; font-size: 17px; color: var(--x-muted); }
.zone-mark { display:inline-block; margin-inline-start:5px; color:var(--zone-ink); font-size:12px; }
.v { font-size: 25px; line-height: 1.3; text-align: center; }
.u { font-size: 15px; text-align: center; border-bottom: 1px dashed var(--x-line); padding-bottom: 3px; margin-bottom: 4px; word-spacing: 2px; }
.s { font-size: 18px; line-height: 1.5; }
i { font: 13px Consolas, "Courier New", monospace; color: var(--x-accent); margin-left: 1px; font-style: normal; }
i.x { color: var(--x-danger); font-weight: bold; }
.r { white-space: nowrap; margin-right: 5px; }
.var { color: var(--x-muted); font-size: .72em; margin-left: 1px; }
.nm { font-size: .62em; border: 1px dotted var(--x-muted); border-radius: 3px; padding: 0 2px; vertical-align: middle; }
.sv svg { width: 1.15em; height: 1.15em; vertical-align: -0.2em; }
.none { font-size: .55em; color: var(--x-muted); }
.legend { font-size: 13px; color: var(--x-muted); margin-top: 8px; line-height: 1.7; }
.legend span { display: inline-block; padding: 0 9px; border:1px solid var(--zone-ink); border-radius: 999px; margin-right: 5px; background:var(--zone-bg); color:var(--zone-ink); }
.cards { display: grid; grid-template-columns: repeat(4, 1fr); gap: 7px; }
.card { border: 1px solid var(--x-line); border-top:2px solid var(--zone-ink); border-radius: 8px; padding: 5px 8px 4px; }
.ch b { font-size: 20px; margin-right: 8px; color:var(--zone-ink); } .ch span { font-size: 17px; font-weight: bold; letter-spacing: 1px; }
.its { display: flex; flex-wrap: wrap; gap: 2px 6px; margin-top: 2px; }
.it { text-align: center; min-width: 44px; }
.pic svg { width: 44px; height: 44px; display: block; margin: 0 auto; }
.txt { display: block; height: 44px; font-size: 27px; line-height: 44px; white-space: nowrap; }
.txt .sv svg { width: 30px; height: 30px; vertical-align: -5px; }
.cap { font-size: 13px; line-height: 1.2; color: var(--x-muted); }
.cap i { font-size: 11px; }
@media screen {
  .page { width:min(1500px, 100%%); page-break-after:auto; }
  .keyboard-scroll { overflow-x:auto; }
}
@media screen and (max-width:1050px) {
  .cards { grid-template-columns:repeat(auto-fit, minmax(min(100%%, 258px), 1fr)); }
}
@media (forced-colors:active) {
  .sw::before, .sw::after { forced-color-adjust: none; }
  .sw::before { border-color: ButtonText; background: ButtonFace; }
  .sw::after { background: ButtonText; }
  #j1sw:checked ~ .sw::before { border-color: Highlight; background: Highlight; }
  #j1sw:checked ~ .sw::after { background: HighlightText; }
  #j1sw:focus-visible ~ .sw, .keyboard-scroll:focus-visible { outline-color: Highlight; }
}
/* 打印：版面仍按 1500px 排，再整体缩到 A4 横放的可打印宽度（283mm，约 1069px），每一页正好一张纸；底色照常印出来 */
@media print {
  body { padding: 0; background:#fff; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  .page { margin: 0; zoom: .71; }
  .sw, .theme-row, .scroll-hint { display: none; }
}
</style></head><body>
<div class="theme-row"><div data-xuma-theme-switch></div></div>
<main><div class="page">
<input type="checkbox" id="j1sw" autocomplete="off">
<h1 id="chart-title">徐码简体字根图</h1><label class="sw" for="j1sw">显示一简字</label>
<div class="sub">新徐码 2023-01-15 码表 · <a href="../Rime/">本仓库的徐码方案</a>（词库版本 %s）· 只列简体字用得到的字根 · 由 工具/build_data.py 生成</div>
<p id="scroll-hint" class="scroll-hint">键位固定排列。显示不全时，可横向滚动；键盘聚焦此图区后可用左右方向键。</p>
<div class="keyboard-scroll" tabindex="0" role="region" aria-labelledby="chart-title" aria-describedby="scroll-hint"><div class="keyboard">
%s
</div></div>
<div class="legend">
<span class="z折">折区 A–D</span><span class="z横">横区 E–J</span><span class="z竖">竖区 K–O</span><span class="z撇">撇区 P–V</span><span class="z点">点区 W–Z</span><br>
每个键从上到下：键名和分区；首主根（小码 v）；第二主根（小码 u，同一行的形状都算同一个码）；副根，按常用程度从高到低排。<br>
<div class="j1n">键名右边的字是一简字：打这个键再按空格，出来的就是它。教案版沿用 forfudan 的一简，和官方码表、官方字根图上印的不完全相同。</div>
字根后面的小字母是小码，<i class="x">红色粗体</i>表示它不是读音的首字母；灰色小字是变形。没有独立字符的形状是照着例字描出来的，它在哪个字里见第二页。<br>
分区歌：折，丝耳女尸；横，王手石草木土；竖，日虫山目口；撇，竹鱼禾月人心金；点，宝火言水。　单笔画：横 Gu　竖 Ku　撇 Pu　点、捺 Wu　顺时针的折 Bu　逆时针的折 Cu。
</div>
</div>
<div class="page">
<h2>主根句图解</h2>
<div class="sub">口诀的主根句用一个常见字代表一个没有名字的形状。图里有颜色的几笔就是它代表的主根，灰色的是这个字的其余部分；字下面是这个主根的编码。没有图的是直接写得出来的字根。</div>
<div class="cards">
%s
</div>
</div>
</main></body></html>
''' % (version, '\n'.join(kb_rows), '\n'.join(cards))
    write(os.path.join(out, '数据', '字根图.html'), html)

    # ───────────── 数据/拆分图/*.svg、数据/拆分图解.html ─────────────
    # 拆分图：一个字的每个字根涂一种颜色，颜色的先后就是字根的先后
    def split_svg(ch, standalone=True):
        paths = outlines[ch]
        body = []
        for gi, grp in enumerate(groups[ch]):
            color = (SPLIT_COLORS[gi % len(SPLIT_COLORS)] if standalone
                     else 'var(--x-split-%d)' % (gi % len(SPLIT_COLORS) + 1))
            for item in to_zero(grp):
                if isinstance(item, int):
                    body.append('<path d="%s" fill="%s"/>' % (paths[item], color))
                else:
                    body.append(half_stroke(paths[item[0]], item[1], item[2], color))
        return '<svg%s viewBox="0 0 1024 1024"><g transform="scale(1,-1) translate(0,-900)">%s</g></svg>' % (
            ' xmlns="http://www.w3.org/2000/svg"' if standalone else '', ''.join(body))

    if groups:
        # 教程里引用了哪些拆分图，就生成哪些
        want = set()
        for dp, _dn, fn in os.walk(os.path.join(out, '教程')):
            for name in fn:
                if name.endswith('.md'):
                    with open(os.path.join(dp, name), encoding='utf-8') as f:
                        want.update(re.findall(r'拆分图/(.)\.svg', f.read()))
        lack = sorted(c for c in want if c not in groups)
        if lack:
            sys.exit('教程里引用了拆分图 %s，但 工具/笔画分组.tsv 里没有这些字。' % ' '.join(lack))
        fig_dir = os.path.join(out, '数据', '拆分图')
        if os.path.isdir(fig_dir):                # 不再被引用的旧图删掉
            for name in os.listdir(fig_dir):
                if name.endswith('.svg') and name[:-4] not in want:
                    os.remove(os.path.join(fig_dir, name))
        for c in sorted(want):
            write(os.path.join(fig_dir, c + '.svg'), split_svg(c) + '\n')

        cells = []
        for c in sorted(groups, key=lambda c: rank.get(c, 99999)):
            r, full = chaifen[c][0], chaifen[c][1]
            legend = ''.join('<span style="color:var(--x-split-%d)">%s</span>' % (
                 i % len(SPLIT_COLORS) + 1, glyph(t, 'currentColor'))
                for i, t in enumerate(r))
            cells.append('<div class="c">%s<div class="r">%s</div><div class="k">%s<span>%s</span></div></div>' % (
                split_svg(c, standalone=False), legend, hesc(c), full))
        write(os.path.join(out, '数据', '拆分图解.html'), '''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>徐码拆分图解</title>
<meta name="darkreader-lock">
<link rel="stylesheet" href="../assets/theme.css"><script src="../assets/theme.js"></script>
<style>
body { margin: 0; padding: 16px clamp(12px, 3vw, 32px); color: var(--x-fg); background: var(--x-bg);
  font: 15px/1.5 "Microsoft YaHei","PingFang SC","Noto Sans CJK SC","Source Han Sans SC","SimSun-ExtB","SimSun-ExtG",sans-serif; }
h1 { font-size: 22px; margin: 0 0 4px; }
.heading { display:flex; align-items:center; flex-wrap:wrap; justify-content:space-between; gap:8px 18px; margin-bottom:8px; }
p { margin: 0 0 12px; color: var(--x-muted); max-width: 980px; }
.g { display: grid; grid-template-columns: repeat(auto-fill, minmax(132px, 1fr)); gap: 8px; }
.c { background: var(--x-surface); border: 1px solid var(--x-line); border-radius: 10px; padding: 6px 6px 4px; text-align: center; }
.c svg { width: 104px; height: 104px; }
.r { font-size: 17px; font-weight: bold; letter-spacing: 3px; min-height: 26px; }
.r .sv svg { width: 20px; height: 20px; vertical-align: -3px; }
.r .nm { font-size: 12px; border: 1px dotted var(--x-muted); border-radius: 3px; padding: 0 2px; letter-spacing: 0; }
.k { font-size: 15px; color: var(--x-muted); }
.k span { font: 15px Consolas, "Courier New", monospace; color: var(--x-accent); margin-left: 8px; }
@media print { body { background:#fff; } .c { break-inside:avoid; } }
</style></head><body>
<header class="heading"><h1>徐码拆分图解</h1><div data-xuma-theme-switch></div></header>
<p>%d 个字的拆分，一个字根一种颜色，颜色的先后就是字根的先后：%s。字下面依次是字根、这个字、全码。
这些字包括第 6 课里容易拆错的常用字，和口诀主根句里用到的例字。按字频排列。由 工具/build_data.py 生成（词库版本 %s）。</p>
<main class="g" aria-label="拆分示例">
%s
</main>
</body></html>
''' % (len(cells), '、'.join('<b style="color:var(--x-split-%d)">%s</b>' % (i, n) for i, n in enumerate(SPLIT_COLOR_NAMES, 1)),
       version, '\n'.join(cells)))

    # ───────────── 数据/简码表.md ─────────────
    j1 = dict(jian1)
    j2 = dict(jian2)
    j2_all = [(c, t) for c, t in jian2 if len(t) == 1]
    j2_chars = [(c, t) for c, t in j2_all if t in rank]          # 只数简体字；其余码位上是繁体字或符号
    cov_j1 = sum(freq.get(t, 0) for t in set(j1.values()))
    cov_j2 = sum(freq.get(t, 0) for t in set(t for _, t in j2_chars) - set(j1.values()))
    md = ['# 简码表\n', stamp, '''
简码就是全码的前一、二、三位：打到这里按空格，排在第一位的就是这个字。
本表对应[本仓库的徐码方案](../Rime/README.md)。一简、二简沿用 forfudan 的词库；[`归档/`](../归档/) 两张字根图角上印的是官方一简，和本表不完全相同。
[字根图网页版](https://k1tacy.github.io/xuma-press/数据/字根图.html)（[`字根图.html`](字根图.html)）默认不显示一简字，打开页面上的「显示一简字」开关以后，显示的就是本表这 26 个字。

## 一级简码（26 个字，占日常文本约 %s）

一个字母加空格。同一个字母上还挂着两个简词：按 `;` 选第二个，按 `'` 选第三个。

| 键 | 一简字 | 全码 | 二选（;） | 三选（'） |
|:-:|:-:|:--|:--|:--|
''' % pct(cov_j1, total, 0)]
    for k in KEYS:
        ch = j1.get(k, '')
        lst = [t for t in cands.get(k, []) if t != ch]
        md.append('| %s | %s | %s | %s | %s |\n' % (
            k, ch, chaifen[ch][1] if ch in chaifen else '', lst[0] if lst else '', lst[1] if len(lst) > 1 else ''))
    md.append('''
## 二级简码（%d 个简体字，加上一简共占日常文本约 %s）

两个字母加空格。行是第一码，列是第二码。二简一共 %d 个码位，其中 %d 个放的是简体字，其余放的是繁体字或符号。表中只列首选；排在其他位置的标点见[第 9 课](../教程/09-日常使用.md#用二简打标点)。

''' % (len(j2_chars), pct(cov_j1 + cov_j2, total, 0), len(jian2), len(j2_chars)))
    md.append('| | ' + ' | '.join(KEYS) + ' |\n')
    md.append('|:-:|' + ':-:|' * 26 + '\n')
    for a in KEYS:
        md.append('| **%s** | ' % a + ' | '.join(j2.get(a + b, '') for b in KEYS) + ' |\n')
    by_freq = sorted([t for _, t in j2_chars if t in rank and best.get(t) and len(best[t]) == 2],
                     key=lambda t: rank[t])
    md.append('\n### 二简字按字频排列（前 300 个）\n\n先练这些，收益最大。每行 10 个，字后面是它的编码。\n\n```\n')
    for row in chunks(by_freq[:300], 10):
        md.append(' '.join('%s%s' % (t, best[t]) for t in row) + '\n')
    md.append('```\n')
    md.append('''
## 三级简码

三个字母加空格，词库的三简首选区有 %d 条。三简加空格也是四键；它可以省去找第四码或选重的动作。教案版用已有的三简来给部分同码字让出四码首位，见[重码统计](统计.md#四码重码让位)。

## 按最短编码统计（单字，按字频加权）

| 最短编码长度 | 占日常文本 |
|:-:|:-:|
''' % len(jian3))
    for n in (1, 2, 3, 4):
        md.append('| %d | %s |\n' % (n, pct(len_dist[n], total)))
    md.append('\n平均每字击键（含空格）：全打全码 %.2f，用足简码 %.2f。\n' % (ks_full / total, ks_short / total))
    write(os.path.join(out, '数据', '简码表.md'), ''.join(md))

    # ───────────── 数据/高频字表.md ─────────────
    stroke_names = ('横', '竖', '撇', '点', '捺', '提', '横折钩', '横钩、横撇', '横折', '横折折折钩', '竖钩',
                    '竖折', '撇折', '竖弯钩', '竖折折钩', '竖提')
    stroke_like = set(n['tok'] for n in notes
                      if n['role'] == '形' and (len(n['tok']) > 1 or n['name'] in stroke_names))

    def remark(ch):
        r = chaifen[ch][0]
        tags = []
        if len(r) == 1:
            tags.append('字根字')
        if ch not in best:
            tags.append('需选重')
        if len(r) > 1 and any(t in stroke_like for t in r):
            tags.append('※')
        lst = cands.get(chaifen[ch][1].lower(), [])
        if ch in best and ch in lst and lst.index(ch) > 0:
            tags.append('全码排第 %d' % (lst.index(ch) + 1))
        return ' '.join(tags)

    md = ['# 高频字拆分表（前 %d 字）\n' % TOP_TABLE, stamp, '''
按字频从高到低排列，前 %d 字约占日常文本的 %s。

- **拆分**：字根按顺序列出。
- **全码**：大写是大码，小写是小码。
- **最短码**：优先列出这个字排在第一位的最短编码。如果没有首选打法，则列全码并注明「需选重」。
- **备注**：`字根字`＝本身就是字根；`※`＝拆出了单笔画或没有名字的零碎形状，初学时多看一眼；`需选重`＝没有哪个编码能让它排第一；
  `全码排第 2`＝它有更短的简码，打全码时第一位让给了别的字，练全码时看到它排在第二位不算错。
''' % (TOP_TABLE, pct(top_cov[1500], total))]
    for i, grp in enumerate(chunks(gb[:TOP_TABLE], 100)):
        md.append('\n### 第 %d–%d 字\n\n| 序 | 字 | 拆分 | 全码 | 最短码 | 备注 |\n|--:|:-:|:--|:--|:--|:--|\n'
                  % (i * 100 + 1, i * 100 + len(grp)))
        for ch in grp:
            r, full, _cs, _flag = chaifen[ch]
            md.append('| %d | %s | %s | %s | %s | %s |\n' % (
                rank[ch], ch, ' '.join(r), full, best.get(ch) or full.lower(), remark(ch)))
    write(os.path.join(out, '数据', '高频字表.md'), ''.join(md))

    # ───────────── 数据/统计.md ─────────────
    typ2 = typ3 = typn = typ_total = 0
    for s in slots:
        if s[1] == 'u' or is_rare_slot(s):
            continue
        typ_total += 1
        rt = root_typing(primary(s)['tok'], s)
        if rt and rt[1] == 1 and len(rt[0]) == 2:
            typ2 += 1
        elif rt and rt[1] == 1:
            typ3 += 1
        else:
            typn += 1
    nf_common = [c for c in no_first if c in common]
    md = ['# 统计数字\n', stamp, '''
字频用的是 `工具/字频.tsv`，范围是 GB2312 的 %d 个字；「日常文本」指按这份字频加权。
候选顺序按[教案版](../Rime/README.md)的默认设置（常用字前置、四码重码让位）推算，只统计固定词库的精确候选，不计个人用户词库和预测候选。
下文按连续输入估算：不足四码另按一个选词键，满四码用下一码顶屏，按四键计算。不计单独按空格收尾、标点和选非首位的额外操作。

## 来源

| 项目 | 值 |
|:--|:--|
| 词库文件 | %s |
| 词库版本 | %s |
| 词库 SHA256（前 16 位） | %s |
| 拆分表 SHA256（前 16 位） | %s |
| 规则复算 | %d 个字的全码全部能由「字根表＋编码规则」算出 |

## 字根

| 项目 | 值 |
|:--|:--|
| 简体用到的码位 | %d |
| 　首主根（小码 v） | %d |
| 　第二主根（小码 u） | %d 组 |
| 　副根 | %d |
| 简体用到的字形（含变形） | %d |
| 小码不是读音首字母的副根 | %d |
| 每个字平均拆出的字根数（按字频加权） | %.2f |

## 学完每一批字根后，日常文本里有多少字能完整拆出来

| 学到 | 码位数 | 能完整拆出的字占日常文本 |
|:--|--:|--:|
| 第 1 批：主根 | %d | %s |
| 第 2 批：再加 %d 个高频副根 | %d | %s |
| 第 3 批：再加 %d 个副根 | %d | %s |
| 第 4 批：全部 | %d | 100%% |

## 五个区

| 区 | 键 | 码位数 | 首根落在这个区的字占日常文本 |
|:--|:--|--:|--:|
''' % (len(gb), DICT_NAME, version, sha256_short(dict_path), sha256_short(chaifen_path), len(gb),
            len(slots), sum(1 for s in slots if s[1] == 'v'), sum(1 for s in slots if s[1] == 'u'),
            len(sub_slots), len(used_tokens), len(exc), occ_total / total,
            len(main_slots), pct(cov1, total),
            N_BATCH2, len(main_slots) + N_BATCH2, pct(cov2, total),
            N_BATCH3, len(main_slots) + N_BATCH2 + N_BATCH3, pct(cov3, total),
            len(slots))]
    for zone, ks in ZONES:
        md.append('| %s | %s–%s | %d | %s |\n' % (zone, ks[0].upper(), ks[-1].upper(), zone_slots[zone],
                                                 pct(zone_first[zone], total)))
    md.append('''
## 拆分与编码

| 项目 | 值 |
|:--|--:|
| 首根是主根的字（按字频加权） | %s |
| 首根是副根的字（按字频加权） | %s |
| 拆成 1 个字根的字 | %s |
| 拆成 2 个字根的字 | %s |
| 拆成 3 个字根的字 | %s |
| 拆成 4 个字根的字 | %s |
| 拆成 5 个及以上字根的字 | %s |

## 简码（单字，按字频加权）

| 项目 | 值 |
|:--|--:|
| 一简字 %d 个，占日常文本 | %s |
| 二简字（简体）%d 个，占日常文本 | %s |
| 最短码是 1 码的字 | %s |
| 最短码是 2 码的字 | %s |
| 最短码是 3 码的字 | %s |
| 必须打满 4 码的字 | %s |
| 平均每字击键（含空格），全打全码 | %.2f |
| 平均每字击键（含空格），用足简码 | %.2f |

## 把字根本身打出来

首主根和副根共 %d 个（不算罕用的）。打它的两位编码时：

| 情况 | 个数 |
|:--|--:|
| 两码就排在第一位 | %d |
| 两码被别的字占了第一位，再打一次小码（替身码）后排第一 | %d |
| 两种打法都不在第一位，要在候选里找 | %d |

## 高频字覆盖

| 前 N 个字 | 占日常文本 |
|--:|--:|
''' % (pct(first_main, total), pct(total - first_main, total),
       pct(nroots[1], total), pct(nroots[2], total), pct(nroots[3], total), pct(nroots[4], total),
       pct(nroots[5], total),
       len(jian1), pct(cov_j1, total), len(j2_chars), pct(cov_j2, total),
       pct(len_dist[1], total), pct(len_dist[2], total), pct(len_dist[3], total), pct(len_dist[4], total),
       ks_full / total, ks_short / total,
       typ_total, typ2, typ3, typn))
    for n in (100, 300, 500, 1000, 1500, 2500, 3500):
        md.append('| %d | %s |\n' % (n, pct(top_cov[n], total)))
    before_common = sum(c not in original_first for c in common)
    md.append('''
## 四码重码让位

GB2312 里有 %d 组字的规则全码相同且都是四码。其中 %d 组满足教案版的让位条件；另有 %d 组的前三码已被其他候选占用，不做四码让位。没有新增三简条目。对本仓库字频前 %d 的字，没有精确首选打法的字由 %d 个减到 %d 个。这个数字不是全码重码组数，也不是连续输入实测的选重率。三码补全候选可用数字键选，例如 `zds3` 出「诵」、`frj3` 出「堑」；这类四键打法不计入精确首选。

| 三简首选 | 四码 | 原首选 | 教案版前置候选（按顺序） |
|:--|:--|:--|:--|
''' % (collision_counts['groups'], len(rules), collision_counts['prefix_occupied'], TOP_COMMON, before_common, len(nf_common)))
    for full, (current, *promote) in sorted(rules.items(), key=lambda pair: (-freq.get(pair[1][0], 0), pair[0])):
        md.append('| `%s` %s | `%s` | %s | %s |\n' % (full[:3], current, full, current, '、'.join(promote)))
    md.append('''
## 常用 %d 字里没有精确首选打法的字（%d 个）

这些字在统计口径下没有首选打法。打全码后，按 `;` 选第二位、按 `'` 选第三位。括号里标出该字的候选位置和当前首选。

%s
''' % (TOP_COMMON, len(nf_common),
       '　'.join('%s `%s`（第 %d 位，首选%s）' % (c, full, cands[full].index(c) + 1, cands[full][0])
                 for c in nf_common for full in [chaifen[c][1].lower()])
       or '（没有）'))
    write(os.path.join(out, '数据', '统计.md'), ''.join(md))

    # ───────────── 练习 ─────────────
    rnd = random.Random(20230115)

    def lines_of(chars, per=20, group=5):
        res = []
        for row in chunks(chars, per):
            res.append(' '.join(''.join(g) for g in chunks(row, group)))
        return '\n'.join(res) + '\n'

    def shuffled(seq, times=1, r=None):
        res = []
        for _ in range(times):
            s = list(seq)
            (r or rnd).shuffle(s)
            res += s
        return res

    pdir = os.path.join(out, '练习')
    head = '（本文件由 工具/build_data.py 生成，不要手改）\n'

    j1_chars = [j1[k] for k in KEYS]
    write(os.path.join(pdir, '1-一简字.txt'), head + '''
一简字：一个字母加空格。先按 a 到 z 的顺序打三遍，再打下面的乱序行。
验收：乱序行连打两遍不出错。

顺序：
%s
乱序：
%s''' % (lines_of(j1_chars, 26, 26), lines_of(shuffled(j1_chars, 6))))

    only_main = [c for c in gb[:TOP_COMMON] if char_batch(c) == 1][:200]
    write(os.path.join(pdir, '2-只用主根的字.txt'), head + '''
这 %d 个字只用到主根（首主根和第二主根），学完第 1 批字根就能拆。按字频排列。
先看着字说出每个字根，再打出来；打不出时把候选窗里的拆分提示当答案。
验收：前 100 个字，每个都能在 5 秒内说出拆分。

%s''' % (len(only_main), lines_of(only_main)))

    for b, name in ((2, '3-学完第2批字根能打的字.txt'), (3, '4-学完第3批字根能打的字.txt')):
        lst = [c for c in gb[:TOP_COMMON] if char_batch(c) == b][:400]
        write(os.path.join(pdir, name), head + '''
这 %d 个字都要用到第 %d 批字根，而且用不到更后面的字根。按字频排列。
验收：每行 20 个字，连续三行不看拆分提示。

%s''' % (len(lst), b, lines_of(lst)))

    tiers = [(1, 100), (101, 300), (301, 500), (501, 1000), (1001, 1500)]
    for i, (a, b) in enumerate(tiers, 1):
        seg = gb[a - 1:b]
        write(os.path.join(pdir, '5-高频字-第%d级.txt' % i), head + '''
字频第 %d 到 %d 的字。打完这一级，累计覆盖日常文本的 %s。前面按字频排，后面是乱序。
拆分和编码查 数据/高频字表.md，或者看输入法的拆分提示。
验收：乱序部分错字不超过 2%%，每分钟字数比上一次高。

顺序：
%s
乱序：
%s''' % (a, b, pct(top_cov.get(b, sum(freq.get(c, 0) for c in gb[:b])), total),
           lines_of(seg), lines_of(shuffled(seg, 2))))

    if special:
        rnd2 = random.Random(20230116)           # 另用一个随机序列，免得打乱别的练习文件原来的顺序
        sp_a = [ch for ch, _k, _s in special if rank[ch] <= 500]
        sp_b = [ch for ch, _k, _s in special if rank[ch] > 500]
        write(os.path.join(pdir, '5-拆分特例字.txt'), head + '''
不能按部件直觉拆的常用字，共 %d 个，拆法见 数据/拆分特例.md。打全码。
前一段是最常用的 500 字里的 %d 个，先把它们打熟；后一段是其余的。每段后面是乱序。
验收：第一段的乱序部分，不看拆分提示全部打对。

最常用 500 字里的：
%s
乱序：
%s
其余：
%s
乱序：
%s''' % (len(special), len(sp_a), lines_of(sp_a), lines_of(shuffled(sp_a, 2, rnd2)), lines_of(sp_b),
           lines_of(shuffled(sp_b, 1, rnd2))))

    j2_top = by_freq[:300]
    write(os.path.join(pdir, '6-二简字.txt'), head + '''
二简字里字频最高的 300 个：两个字母加空格。每个字后面是它的编码，先对着打，熟了再打下面只有字的乱序版。
验收：乱序版前 100 个字，每分钟 40 字以上。

%s
只有字的版本（乱序）：
%s''' % ('\n'.join(' '.join('%s %s' % (t, best[t]) for t in row) for row in chunks(j2_top, 10)) + '\n',
           lines_of(shuffled(j2_top, 1))))

    w1 = [(k, w, i + 2) for k in KEYS for i, w in enumerate([t for t in cands.get(k, []) if t != j1.get(k)][:2])]
    w2 = []
    for c in sorted(words2):
        lst = cands.get(c, [])
        for w in words2[c]:
            if w in lst and lst.index(w) in (1, 2):
                w2.append((c, w, lst.index(w) + 1))
    sel = {2: ';', 3: "'"}
    write(os.path.join(pdir, '7-简词.txt'), head + '''
简词：挂在一简、二简码位上的词。打出编码后，排第二的按 ; 排第三的按 ' 。
下面每一项是「编码 选择键 词」。

一简词（%d 个）：
%s
二简词（%d 个，按编码排列）：
%s''' % (len(w1), '\n'.join('　'.join('%s%s %s' % (k, sel[p], w) for k, w, p in row) for row in chunks(w1, 6)) + '\n',
           len(w2), '\n'.join('　'.join('%s%s %s' % (c, sel[p], w) for c, w, p in row) for row in chunks(w2, 6)) + '\n'))

    # 字根默写表
    md = ['# 字根默写表\n', stamp, '''
用法：遮住答案，看着字根写出两位编码（或者反过来，看着编码写出字根），再对答案。
花括号里的是没有独立字符的形状，长什么样查 [`数据/字根表.md`](../数据/字根表.md)。
验收：每一批错的不超过 5%。
''']
    bnames = {1: '第 1 批：主根', 2: '第 2 批：高频副根', 3: '第 3 批：中频副根', 4: '第 4 批：低频副根'}
    for b in (1, 2, 3, 4):
        items = []
        for s in slots:
            if batch[s] != b:
                continue
            for n in notes_by_slot[s]:
                if tok_nc[n['tok']] == 0 or n['role'] == '变':
                    continue
                items.append((n['tok'], Cap(s)))
        q = shuffled(items)
        md.append('\n## %s（%d 个字形）\n\n题目：\n\n```\n' % (bnames[b], len(items)))
        for row in chunks(q, 10):
            md.append('  '.join(t for t, _ in row) + '\n')
        md.append('```\n\n<details><summary>答案</summary>\n\n```\n')
        for row in chunks(q, 8):
            md.append('  '.join('%s %s' % (t, c) for t, c in row) + '\n')
        md.append('```\n\n</details>\n')
    write(os.path.join(pdir, '字根默写表.md'), ''.join(md))

    # ───────────── 练习/README.md ─────────────
    # 这个文件夹的索引：在 GitHub 上打开文件夹时显示在文件列表下面，网页版里 练习/ 这个地址打开的也是它
    rows = [
        ('练习器.html', '离线的练习器：字根练习、打字练习，自动计时并统计验收进度。用浏览器打开', '第 3 课起'),
        ('字根默写表.md', '四批字根的默写题，答案折叠在题目下面', '第 3、5 课'),
        ('1-一简字.txt', '%d 个一简字' % len(j1_chars), '第 3 课'),
        ('2-只用主根的字.txt', '只用到主根的常用字', '第 3、4 课'),
        ('3-学完第2批字根能打的字.txt', '要用到第 2 批字根、用不到更后面字根的字', '第 5 课'),
        ('4-学完第3批字根能打的字.txt', '要用到第 3 批字根、用不到更后面字根的字', '第 5 课'),
        ('5-拆分特例字.txt', '不能按部件直觉拆的常用字', '第 6 课'),
    ]
    rows += [('5-高频字-第%d级.txt' % i, '字频第 %d 到 %d 的字' % (a, b), '第 6、7 课' if i <= 3 else '第 7 课')
             for i, (a, b) in enumerate(tiers, 1)]
    rows += [
        ('6-二简字.txt', '字频最高的 %d 个二简字' % len(j2_top), '第 7 课'),
        ('7-简词.txt', '一简、二简码位上挂着的词', '第 7 课'),
        ('8-文章.txt', '测速用的短文', '第 9 课'),
    ]
    md = ['# 练习\n', stamp, '''
按阶段编了号的练习文件，每个文本文件的开头有几行说明。哪一天练哪个，见 [学习路线](../教程/00-学习路线.md)。

## 用手机练

[打开网页版练习器](https://k1tacy.github.io/xuma-press/练习/练习器.html)，或用浏览器打开[练习器文件](练习器.html)。选择「字根练习」，或在「打字练习」中选「直接打编码（不用输入法）」，点「开始」后用题目下方的屏幕键盘。手机会默认展开键盘；如果收起了，点「屏幕键盘」即可展开。电脑也能展开，或继续用实体键盘。

开始后，原位的按钮会变成「结束」。屏幕键盘的空格（字根练习里是「继续」）在最下面居中，竖屏手机较窄，横屏和宽屏较宽。展开键盘下的「调整空格键宽度」可以拖动滑块，两处练习共用这个设置；想恢复默认大小就点「恢复自动」。

「直接打编码」用本仓库教案版的全码和精确首选的最短码判题；没有精确首选时练全码。它不模拟输入法候选窗。要练三码加数字选字、简词或实际候选顺序，请装好教案版输入法，选「用输入法打字」。

自己贴文字时，直接打编码只给练习器内置字表里收录的汉字判题（目前是字频前 %d 个）。录入后会提示哪些字不能练；开始后跳过这些字，不改动原文。标点等只供阅读，不计题。

| 文件 | 内容 | 哪一课用 |
|:--|:--|:--|
''' % TOP_TRAINER]
    for name, what, lesson in rows:
        if os.path.isfile(os.path.join(pdir, name)):         # 练习器和短文是手写的，拆分特例要有 部件.tsv 才生成
            md.append('| [`%s`](%s) | %s | %s |\n' % (name, name, what, lesson))
    md.append('\n`练习数据.js` 是练习器用的数据，不用打开。\n')
    write(os.path.join(pdir, 'README.md'), ''.join(md))

    # ───────────── 练习/练习数据.js ─────────────
    roots = []
    for k in KEYS:
        for s in [k + 'v', k + 'u'] + key_subs[k]:
            for n in notes_by_slot.get(s, []):
                t = n['tok']
                if tok_nc[t] == 0:
                    continue
                roots.append({
                    'c': s, 't': t, 'r': n['role'], 'b': batch[s], 'n': n['name'], 'p': n['pinyin'],
                    'd': fmt_note(n['note']), 'e': ''.join(tok_ex[t][:6]),
                    'w': round(100.0 * tok_w[t] / occ_total, 3), 'x': 1 if s in exc_set else 0,
                })
    chars = []
    for ch in gb[:TOP_TRAINER]:
        r, full, _cs, _flag = chaifen[ch]
        chars.append({'ch': ch, 's': r, 'f': full, 'k': best.get(ch, ''), 'b': char_batch(ch)})
    article = ''
    article_path = os.path.join(pdir, '8-文章.txt')
    if os.path.isfile(article_path):         # 手写的测速短文，第一段括号里是说明，不算正文
        with open(article_path, encoding='utf-8') as f:
            paras = [p.strip() for p in f.read().split('\n') if p.strip()]
        article = '\n'.join(p for p in paras if not (p.startswith('（') and p.endswith('）')))
    data = {
        'version': version,
        'article': article,
        'zones': [[z, ks] for z, ks in ZONES],
        'keys': [{'k': k, 'z': ZONE_OF[k], 'v': V_ROOTS[k] if (k + 'v') in slot_w else '',
                  'f': keynotes[k]['feature'], 'h': keynotes[k]['hint'],
                  'm': keynotes[k]['verse'], 's': sub_verse(k)} for k in KEYS],
        'roots': roots,
        'chars': chars,
        'jian1': [[k, j1[k]] for k in KEYS],
        'jian2': [[best[t], t] for t in j2_top],
        'words1': [[k, w, p] for k, w, p in w1],
        'words2': [[c, w, p] for c, w, p in w2],
        'special': [ch for ch, _k, _s in special if rank[ch] <= TOP_TRAINER],
        'shapes': {t: {'h': shape[t][0], 'p': outlines[shape[t][0]], 'on': shape[t][1]} for t in named if t in shape},
        'stats': {'slots': len(slots), 'cov': [round(100.0 * x / total, 1) for x in (cov1, cov2, cov3, total)]},
    }
    write(os.path.join(pdir, '练习数据.js'),
          '// 由 工具/build_data.py 生成，不要手改。\nwindow.XUMA_DATA = '
          + json.dumps(data, ensure_ascii=False, separators=(',', ':')) + ';\n')

    print('已写出：数据/、口诀/字根口诀.md、练习/。')
    print('码位 %d（首主根 %d，第二主根 %d 组，副根 %d），字形 %d，小码例外 %d。'
          % (len(slots), sum(1 for s in slots if s[1] == 'v'), sum(1 for s in slots if s[1] == 'u'),
             len(sub_slots), len(used_tokens), len(exc)))
    print('分批覆盖：主根 %s → 加第 2 批 %s → 加第 3 批 %s → 全部 100%%。'
          % (pct(cov1, total), pct(cov2, total), pct(cov3, total)))


if __name__ == '__main__':
    main()
