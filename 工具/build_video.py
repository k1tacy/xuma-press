#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把 视频/脚本/ 里的分镜脚本编译成动画的时间轴、字幕和录音稿，并且可以把动画渲染成视频。

    python 工具/build_video.py                 # 编译全部课：核对、算时间轴、写 视频/输出/
    python 工具/build_video.py --fonts         # 下载 视频/字体/清单.tsv 里的字体并核对
    python 工具/build_video.py --render        # 编译后把每一课渲染成 视频/输出/第N课.mp4
    python 工具/build_video.py --render 3 6    # 只渲染第 3、6 课
    python 工具/build_video.py --mark-synced   # 脚本已经按教程的改动更新好了，记下教程现在的样子

编译时做的核对（任何一项不过就停下，不写文件）：
    1. 画面指令的写法、用到的字和词在词库里都有。
    2. 「核」后面的〔…〕记号、候选窗里的候选、拆字用到的拆分，全部和词库一致。
    3. 旁白里念到的编码，必须是同一节的画面或「核」里出现过的。
    4. 屏幕上会出现的每个字，字体里都有（下载了字体才查）。
另外会报告（不算错）：
    - 对应的教程课文在上次同步以后改过没有，改了哪些行。
    - 配音录完以后旁白又改过的句子，这些句子要重录。

渲染需要：一个 Chromium 内核的浏览器（Chrome、Edge、Thorium 都行）和 ffmpeg。找不到时用环境变量
XUMA_BROWSER、XUMA_FFMPEG 指定路径。只用 Python 标准库。
"""
import argparse
import base64
import collections
import difflib
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import build_data as B      # noqa: E402
import check_docs as C      # noqa: E402

VDIR = os.path.join(ROOT, '视频')
SCRIPTS = os.path.join(VDIR, '脚本')
OUT = os.path.join(VDIR, '输出')
SYNC = os.path.join(VDIR, '同步')
AUDIO = os.path.join(VDIR, '配音')
FONTS = os.path.join(VDIR, '字体')

FPS = 30
RATE = 4.2            # 语速：每秒多少个汉字
LEAD, TAIL = 0.6, 1.2  # 片头、片尾的留白（秒）
CAP_LEN = 24          # 一行字幕最多多少字

# 每种画面指令可以带哪些「键=值」参数
KW = {
    '清': '', '停': '', '核': '',
    '标题': '', '点': 'x y w 字号 行距', '字': 'x y w 字号 色 齐', '框': 'x y w 字号 色',
    '数': 'x y w', '条': 'x y w 标宽', '表头': 'x y w 宽 字号 行高', '行': '',
    '键盘': 'x y 显示 键宽 键高', '亮': '间隔 留 保持', '歌': 'x y 间隔',
    '拆': 'x y', '拆.根': '', '拆.码': '', '拆.取': '',
    '候': 'x y w 数 选 等 键速 列 补', '根卡': 'x y 宽 注 间隔', '主根句': 'y 间隔', '副根句': 'y',
    '笔': 'x y 大 图例 分 名', '图集': 'y 大 每行 间隔', '词': 'y',
}
SPLIT_NAMES = B.SPLIT_COLOR_NAMES


# ───────────────────────── 读分镜脚本 ─────────────────────────

TOKEN = re.compile(r'(?:[^\s"]+|"[^"]*")+')


def parse_directive(text, where):
    toks = [t for t in TOKEN.findall(text)]
    if not toks:
        raise SystemExit('%s：空的画面指令' % where)
    op = toks[0]
    if op not in KW:
        raise SystemExit('%s：没有「%s」这种画面指令。可用的有：%s' % (where, op, ' '.join(KW)))
    allowed = set(KW[op].split())
    o = {'op': op, 'a': [], 'k': {}}
    for t in toks[1:]:
        m = re.match(r'^@(-?\d+(?:\.\d+)?)$', t)
        if m:
            o['at'] = float(m.group(1))
            continue
        m = re.match(r'^([^\s="]+)=(.*)$', t)
        if m and m.group(1) in allowed:
            o['k'][m.group(1)] = m.group(2).strip('"')
        else:
            o['a'].append(t.replace('"', ''))
    return o


def parse_script(path):
    """返回 {id, title, lessons:[教程文件], cues:[{sec, say, ops, line}]}"""
    name = os.path.basename(path)
    m = re.match(r'第(\d+)课\.md$', name)
    if not m:
        raise SystemExit('脚本文件名应该是「第N课.md」：%s' % name)
    L = {'id': m.group(1), 'title': '', 'lessons': [], 'cues': [], 'path': path}
    sec = None
    cur = None
    with open(path, encoding='utf-8') as f:
        for ln, line in enumerate(f, 1):
            line = line.rstrip('\r\n')
            where = '%s 第 %d 行' % (name, ln)
            s = line.strip()
            if s.startswith('# ') and not L['title']:
                L['title'] = re.sub(r'^第\s*\d+\s*课[\s　]*', '', s[2:].strip())
            elif s.startswith('对应教程：'):
                L['lessons'] += [x.strip() for x in s[len('对应教程：'):].split('、') if x.strip()]
            elif s.startswith('## '):
                sec = s[3:].strip()
                cur = None
            elif s.startswith('>'):
                say = s[1:].strip()
                if sec is None:
                    raise SystemExit('%s：旁白前面要先有一个「## 节标题」' % where)
                cur = {'sec': sec, 'say': say, 'ops': [], 'line': ln}
                L['cues'].append(cur)
            elif s.startswith('- '):
                if sec is None:
                    raise SystemExit('%s：画面指令前面要先有一个「## 节标题」' % where)
                if cur is None:                      # 一节开头没有旁白就先出画面：算一句没有声音的
                    cur = {'sec': sec, 'say': '', 'ops': [], 'line': ln}
                    L['cues'].append(cur)
                cur['ops'].append(parse_directive(s[2:], where))
    if not L['title']:
        raise SystemExit('%s：第一行应该是「# 第 N 课　标题」' % name)
    if not L['cues']:
        raise SystemExit('%s：没有内容' % name)
    return L


# ───────────────────────── 时间轴 ─────────────────────────

def speech_seconds(say, rate=RATE):
    """估计念一句话要多久。汉字按语速算，字母、数字一个一个念，标点处停顿。"""
    if not say:
        return 0.0
    t = 0.3
    for ch in say:
        if '\u3400' <= ch <= '\u9fff':
            t += 1.0 / rate
        elif ch.isascii() and ch.isalpha():
            t += 0.30
        elif ch.isdigit():
            t += 0.22
        elif ch in '，、；：':
            t += 0.22
        elif ch in '。？！':
            t += 0.42
    return t


def captions(say, t0, dur):
    """把一句旁白切成不超过 CAP_LEN 个字的字幕行，时间按字数分。"""
    if not say:
        return []
    text = say.replace('`', '').replace('**', '')
    parts = [p for p in re.split(r'(?<=[，。；：？！、])', text) if p.strip()]
    lines, cur = [], ''
    for p in parts:
        if cur and len(cur) + len(p) > CAP_LEN:
            lines.append(cur)
            cur = p
        else:
            cur += p
    if cur:
        lines.append(cur)
    weight = [max(1, len(re.sub(r'[，。；：？！、\s]', '', x))) for x in lines]
    tot = float(sum(weight))
    out, t = [], t0
    for x, w in zip(lines, weight):
        d = dur * w / tot
        out.append({'t0': round(t, 3), 't1': round(t + d, 3), 'text': re.sub(r'[，。；：、]+$', '', x.strip())})
        t += d
    return out


def min_seconds(o, D):
    """一条画面指令的动画最少要多久才能演完（和 播放器.html 里的节奏对应）。"""
    op, a = o['op'], o['a']
    at = o.get('at', 0.0)
    try:
        if op == '拆' and len(a) > 1 and a[1] == '全':
            n = len(D.chaifen[a[0]][0])
            m = len(D.chaifen[a[0]][1])
            return at + 0.8 + (0.3 + 0.4 * n) + 0.4 + 0.35 * n + 0.6 + (0.3 + 0.5 * m) + 0.8
        if op == '拆.根':
            return at + 1.2
        if op == '拆.码':
            return at + 1.2
        if op == '拆.取':
            return at + 2.6
        if op == '候':
            return at + 0.5 + 0.38 * len(a[0]) + (2.0 if '上屏' in a else 0.8)
        if op == '笔' and '逐根' in a:
            n = len(D.groups[a[0]]) if '分' not in o['k'] else len(o['k']['分'].split('/'))
            return at + 0.8 + 0.6 * n
        if op == '主根句':
            return at + 1.4 + 0.3 * len(D.verse(a[0].lower())['items'])
        if op == '图集':
            return at + 1.2 + 0.1 * len(a[0])
        if op == '歌':
            return at + 3.6
        if op == '词':
            return at + 1.6 + 0.35 * len(a[0])
        if op == '条':
            return at + 1.3
    except (KeyError, IndexError):
        pass
    return 0.0


def load_timing(lid):
    """配音/第N课.时长.json：对轴得到的每一句的实际时长。返回 [(时长, 文)] 或 None。"""
    p = os.path.join(AUDIO, '第%s课.时长.json' % lid)
    if not os.path.isfile(p):
        return None
    with open(p, encoding='utf-8') as f:
        d = json.load(f)
    return [(x.get('时长'), x.get('文', '')) for x in d.get('句', [])]


def schedule(L, D=None):
    """给每一句定起止时间。有对轴的时长、旁白又没改过的句子用实际时长，其余的按字数估。
    一句话念完了动画还没演完的，自动把留白加长到动画演完。"""
    timing = load_timing(L['id'])
    t = LEAD
    stale = []
    for i, cue in enumerate(L['cues']):
        pause = sum(float(o['a'][0]) for o in cue['ops'] if o['op'] == '停' and o['a'])
        est = speech_seconds(cue['say'])
        if not cue['say']:
            est = 0.0
            pause = pause or 1.0
        real = None
        if timing and i < len(timing) and timing[i][0]:
            if timing[i][1] == cue['say']:
                real = float(timing[i][0])
            else:
                stale.append(i)
        elif timing is not None and cue['say']:
            stale.append(i)
        cue['speech'] = round(real if real is not None else est, 3)
        cue['pause'] = round(0.0 if real is not None else pause, 3)   # 对轴的时长已经包含了念完以后的停顿
        need = max([min_seconds(o, D) for o in cue['ops']] or [0.0]) if D else 0.0
        if need > cue['speech'] + cue['pause']:
            cue['pause'] = round(need - cue['speech'], 3)
        cue['dur'] = round(cue['speech'] + cue['pause'], 3)
        cue['t0'] = round(t, 3)
        cue['cap'] = captions(cue['say'], cue['t0'], cue['speech'])
        cue['timed'] = real is not None
        t += cue['dur']
    L['total'] = round(t + TAIL, 3)
    L['stale'] = stale
    L['has_timing'] = timing is not None
    return L


# ───────────────────────── 词库里的数据 ─────────────────────────

class Data:
    def __init__(self, rime_dir=None):
        self.env = C.Env(rime_dir)
        rime = B.find_rime_dir(rime_dir)
        self.version, entries = B.load_dict(os.path.join(rime, B.DICT_NAME))
        self.chaifen = self.env.chaifen
        self.code = self.env.code
        self.cands = self.env.cands
        self.words = collections.defaultdict(list)
        for _r, text, c in entries:
            if len(text) > 1:
                self.words[text].append(c)
        self.jian1 = {c: t for r, t, c in entries if r == '一简一选区'}
        self.best = {}
        for c, lst in self.cands.items():
            if lst and len(lst[0]) == 1 and (lst[0] not in self.best or len(c) < len(self.best[lst[0]])):
                self.best[lst[0]] = c
        self.notes = collections.OrderedDict()
        for _i, p in B.load_tsv(os.path.join(HERE, '字根注释.tsv'), 6, '字根注释.tsv'):
            self.notes[p[1]] = {'slot': p[0].lower(), 'role': p[2], 'name': p[3], 'pinyin': p[4]}
        self.keynotes = {}
        for _i, p in B.load_tsv(os.path.join(HERE, '键位注释.tsv'), 6, '键位注释.tsv'):
            self.keynotes[p[0].lower()] = {'verse': p[3], 'mapping': p[4]}
        self.outlines = B.load_outlines(os.path.join(HERE, '笔画轮廓.tsv'))
        self.groups = collections.OrderedDict()
        gp = os.path.join(HERE, '笔画分组.tsv')
        if os.path.isfile(gp):
            for _i, p in B.load_tsv(gp, 2, '笔画分组.tsv'):
                self.groups[p[0]] = [B.to_zero(g) for g in B.parse_groups(p[1])]
        self.shape = {}                              # 字根 → (图例字, 高亮的笔画)
        for ch, g in self.groups.items():
            for t, grp in zip(self.chaifen[ch][0], g):
                self.shape.setdefault(t, (ch, grp))
        # 每个字根在常用字里用到没有（副根句里不列罕用的）
        freq = B.load_freq(os.path.join(HERE, '字频.tsv'))
        gb = sorted([c for c in B.gb2312_chars() if c in self.chaifen], key=lambda c: -freq.get(c, 0))
        self.use = collections.Counter()
        for c in gb:
            for t in self.chaifen[c][0]:
                self.use[self.code[t]] += freq.get(c, 0)
        self.common_toks = set(t for c in gb[:B.TOP_COMMON] for t in self.chaifen[c][0])

    def need_pic(self, t):
        return t in self.shape and (t.startswith('{') or ord(t[0]) >= 0x20000)

    def cand_item(self, t):
        """候选窗里的一行：单字后面跟拆分提示，和输入法里显示的一样。"""
        if len(t) == 1 and t in self.chaifen:
            r, full, cs, _flag = self.chaifen[t]
            return [t, {'r': r, 'f': full, 's': cs}]         # 播放器把它排成〔拆分・全码・字集〕，字根里画得出来的用图样
        return [t, '']

    def cand_list(self, code, n, manual=None, extra=None):
        """编码的前 n 个候选。manual：反查时候选不在徐码词库里，由脚本写明（用 | 隔开），词后面跟它的徐码编码。
        extra：照着输入法补几行联想出来的候选（只是显示）。"""
        if manual:
            out = []
            for t in manual.split('|')[:n]:
                if len(t) > 1:
                    if t not in self.words:
                        raise ValueError('词库里没有「%s」这个词' % t)
                    out.append([t, max(self.words[t], key=len)])
                elif t not in self.chaifen:
                    raise ValueError('拆分表里没有「%s」' % t)
                else:
                    out.append(self.cand_item(t))
        else:
            out = [self.cand_item(t) for t in self.cands.get(code, [])[:n]]
        for t in (extra.split('|') if extra else []):
            out.append([t, ''])
        return out

    def verse(self, k):
        kn = self.keynotes[k]
        items = []
        for item in kn['mapping'].split():
            name, rhs = item.split('=', 1)
            name = name.lstrip('~')
            shapes = rhs.split('+')
            it = {'name': name, 'shapes': shapes, 'codes': '、'.join(sorted(set(B.Cap(self.code[t]) for t in shapes)))}
            if name in self.groups and all(t in self.chaifen[name][0] for t in shapes):
                it['host'] = name
                it['on'] = [x for t, grp in zip(self.chaifen[name][0], self.groups[name]) if t in shapes for x in grp]
            items.append(it)
        subs = []
        slots = sorted(set(n['slot'] for n in self.notes.values() if n['slot'][0] == k and n['slot'][1] not in 'uv'),
                       key=lambda s: -self.use[s])
        for s in slots:
            prim = [t for t, n in self.notes.items() if n['slot'] == s and n['role'] == '主']
            if not prim or prim[0] not in self.common_toks:
                continue
            n = self.notes[prim[0]]
            exc = bool(n['pinyin']) and B.pinyin_initial(n['pinyin']) != s[1]
            subs.append({'t': prim[0], 'c': s, 'x': 1 if exc else 0})
        return {'m': kn['verse'], 'items': items, 'subs': subs}


# ───────────────────────── 核对并收集数据 ─────────────────────────

def lint_and_collect(lessons, D):
    """核对全部脚本；返回 (错误列表, 播放器要用的数据)。"""
    errs = []
    need_chars, need_strokes, cand_data, need_words, need_verses, need_roots = set(), set(), {}, set(), set(), set()
    for L in lessons:
        name = os.path.basename(L['path'])
        by_sec = collections.OrderedDict()
        for cue in L['cues']:
            by_sec.setdefault(cue['sec'], []).append(cue)
        for sec, cues in by_sec.items():
            known = set()                                   # 这一节的画面里出现过的编码（小写）
            for cue in cues:
                where = '%s 第 %d 行' % (name, cue['line'])
                for o in cue['ops']:
                    op, a, k = o['op'], o['a'], o['k']
                    try:
                        if op in ('拆',):
                            ch = a[0]
                            if ch not in D.chaifen:
                                raise ValueError('拆分表里没有「%s」' % ch)
                            need_chars.add(ch)
                            known.add(D.chaifen[ch][1].lower())
                            known.update(D.code[t] for t in D.chaifen[ch][0])
                        elif op == '笔':
                            ch = a[0]
                            if ch not in D.groups:
                                raise ValueError('工具/笔画分组.tsv 里没有「%s」' % ch)
                            need_chars.add(ch)
                            need_strokes.add(ch)
                            if '分' in k:
                                gs = [B.to_zero(g) for g in B.parse_groups(k['分'].replace('/', ' '))]
                                if not B.groups_ok([[x + 1 for x in g] for g in gs], len(D.outlines[ch])):
                                    raise ValueError('「分=%s」没有把「%s」的 %d 笔恰好各用一次' % (k['分'], ch, len(D.outlines[ch])))
                                if len(k.get('名', '').split('/')) != len(gs):
                                    raise ValueError('「名=」的个数要和「分=」的组数一样')
                            else:
                                known.add(D.chaifen[ch][1].lower())
                                known.update(D.code[t] for t in D.chaifen[ch][0])
                        elif op == '图集':
                            for ch in a[0]:
                                if ch not in D.groups:
                                    raise ValueError('工具/笔画分组.tsv 里没有「%s」' % ch)
                                need_chars.add(ch)
                                need_strokes.add(ch)
                                known.add(D.chaifen[ch][1].lower())
                        elif op == '词':
                            w = a[0]
                            if w not in D.words:
                                raise ValueError('词库里没有「%s」这个词' % w)
                            need_words.add(w)
                            need_chars.update(w)
                            known.update(D.words[w])
                            known.update(D.chaifen[c][1].lower() for c in w)
                        elif op == '候':
                            code = a[0]
                            n = int(k.get('数', 3))
                            lst = D.cand_list(code, n, k.get('列'), k.get('补'))
                            if not lst:
                                raise ValueError('词库里没有编码 %s' % code)
                            if int(k.get('选', 1)) > len(lst):
                                raise ValueError('编码 %s 只有 %d 个候选' % (code, len(lst)))
                            key = code + ('|' + k['列'] if k.get('列') else '') + ('~' + k['补'] if k.get('补') else '') + '#%d' % n
                            cand_data[key] = lst
                            o['k']['_key'] = key
                            known.add(code.lstrip('`'))
                            for t, _c in lst:
                                if len(t) == 1 and t in D.chaifen:
                                    known.add(D.chaifen[t][1].lower())
                                    known.update(D.code[x] for x in D.chaifen[t][0])
                                    need_chars.add(t)
                        elif op == '根卡':
                            for t in a:
                                if t not in D.code:
                                    raise ValueError('词库里没有字根「%s」' % t)
                                need_roots.add(t)
                                known.add(D.code[t])
                        elif op in ('主根句', '副根句'):
                            kk = a[0].lower()
                            if kk not in D.keynotes:
                                raise ValueError('没有 %s 这个键' % a[0])
                            need_verses.add(kk)
                            v = D.verse(kk)
                            known.update(c.lower() for it in v['items'] for c in it['codes'].split('、'))
                            known.update(s['c'] for s in v['subs'])
                        elif op == '亮':
                            if not re.fullmatch(r'[A-Za-z]+', a[0]):
                                raise ValueError('「亮」后面写要点亮的键，例如 abcd')
                        elif op == '核':
                            text = ' '.join(a)
                            for e in D.env.check(text):
                                errs.append('%s：%s' % (where, e))
                            for m in C.PAT.finditer(text):
                                body = m.group(1)
                                for c in re.findall(r'[A-Za-z]{1,4}', body.split('＝')[-1] if '＝' in body else body):
                                    known.add(c.lower())
                                if '＝' in body and '・' in body:
                                    ch = body.split('＝', 1)[0]
                                    if ch in D.chaifen:
                                        known.update(D.code[t] for t in D.chaifen[ch][0])
                        elif op == '停':
                            float(a[0])
                        elif op in ('标题', '点', '字', '框', '数', '条', '表头', '行') and not a:
                            raise ValueError('「%s」后面要写内容' % op)
                    except (ValueError, IndexError) as e:
                        errs.append('%s「%s」：%s' % (where, op, e or '参数不够'))
            # 旁白里念到的编码，必须在这一节的画面或「核」里出现过
            keys = set('abcdefghijklmnopqrstuvwxyz')
            for cue in cues:
                for m in re.finditer(r'`([^`]+)`', cue['say']):
                    c = m.group(1).strip().lower().rstrip(";'")
                    if not re.fullmatch(r'[a-z]{1,4}', c):
                        continue
                    if c in known or (len(c) == 1 and c in keys):
                        continue
                    if any(x.startswith(c) for x in known) and len(c) >= 2:
                        continue
                    errs.append('%s 第 %d 行：旁白里的 `%s` 在这一节的画面和「核」里都没有出现过' % (name, cue['line'], m.group(1)))

    # ── 播放器要用的数据 ──
    for k in need_verses:
        for it in D.verse(k)['items']:
            if it.get('host'):
                need_strokes.add(it['host'])
    roots = {}
    for t, c in D.code.items():
        n = D.notes.get(t, {})
        roots[t] = {'c': c, 'n': n.get('name', ''), 'p': n.get('pinyin', ''), 'r': n.get('role', '')}
    shapes = {}
    for t in D.code:
        if D.need_pic(t):
            host, on = D.shape[t]
            shapes[t] = {'h': host, 'on': on}
            need_strokes.add(host)
    data = {
        'version': D.version,
        'keys': {k: {'z': B.ZONE_OF[k], 'v': B.V_ROOTS[k] if D.use.get(k + 'v') else ''} for k in B.KEYS},
        'jian1': D.jian1,
        'roots': roots,
        'shapes': shapes,
        'strokes': {ch: {'p': D.outlines[ch], 'g': D.groups[ch]} for ch in sorted(need_strokes)},
        'chars': {ch: {'s': D.chaifen[ch][0], 'f': D.chaifen[ch][1], 'k': D.best.get(ch, '')} for ch in sorted(need_chars)},
        'cands': cand_data,
        'words': {w: max(D.words[w], key=len) for w in sorted(need_words)},
        'verses': {k: D.verse(k) for k in sorted(need_verses)},
    }
    return errs, data


def screen_text(lessons, data):
    """屏幕上可能出现的全部字符。"""
    chars = set('→↓✓✗（）〔〕・：，。；、？！「」%0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ ')
    for L in lessons:
        chars.update(L['title'])
        for cue in L['cues']:
            chars.update(cue['say'])
            chars.update(cue['sec'] or '')
            for o in cue['ops']:
                if o['op'] in ('核', '笔', '拆', '图集'):
                    continue
                for a in o['a']:
                    chars.update(a)
    for ch, c in data['chars'].items():
        chars.add(ch)
        chars.update(t for t in c['s'] if len(t) == 1)
    for lst in data['cands'].values():
        for t, cm in lst:
            chars.update(t)
            if isinstance(cm, dict):
                chars.update(x for x in cm['r'] if len(x) == 1)
                chars.update(cm['s'])
            else:
                chars.update(cm)
    for v in data['verses'].values():
        chars.update(v['m'])
        for it in v['items']:
            chars.update(it['name'])
            chars.update(t for t in it['shapes'] if len(t) == 1)
        chars.update(s['t'] for s in v['subs'] if len(s['t']) == 1)
    chars.update(data['jian1'].values())
    chars.update(k['v'] for k in data['keys'].values() if k['v'])
    return set(c for c in chars if c.strip() and c not in data['shapes'])


# ───────────────────────── 字体 ─────────────────────────

def font_list():
    rows = []
    p = os.path.join(FONTS, '清单.tsv')
    if os.path.isfile(p):
        for _i, r in B.load_tsv(p, 5, '字体/清单.tsv'):
            rows.append({'file': r[0], 'use': r[1], 'url': r[2], 'sha': r[3], 'license': r[4]})
    return rows


def font_cmap(path):
    """读 TrueType/OpenType 字体的 cmap 表，返回它有的全部码点。"""
    with open(path, 'rb') as f:
        d = f.read()
    n = struct.unpack('>H', d[4:6])[0]
    off = None
    for i in range(n):
        tag, _cs, o, _ln = struct.unpack('>4sIII', d[12 + 16 * i:28 + 16 * i])
        if tag == b'cmap':
            off = o
    cps = set()
    if off is None:
        return cps
    ntab = struct.unpack('>H', d[off + 2:off + 4])[0]
    for i in range(ntab):
        _pid, _eid, so = struct.unpack('>HHI', d[off + 4 + 8 * i:off + 12 + 8 * i])
        s = off + so
        fmt = struct.unpack('>H', d[s:s + 2])[0]
        if fmt == 4:
            segx2 = struct.unpack('>H', d[s + 6:s + 8])[0]
            seg = segx2 // 2
            ends = struct.unpack('>%dH' % seg, d[s + 14:s + 14 + segx2])
            starts = struct.unpack('>%dH' % seg, d[s + 16 + segx2:s + 16 + 2 * segx2])
            for a, b in zip(starts, ends):
                if a <= b and b != 0xFFFF:
                    cps.update(range(a, b + 1))
        elif fmt == 12:
            ng = struct.unpack('>I', d[s + 12:s + 16])[0]
            for g in range(ng):
                a, b, _gid = struct.unpack('>III', d[s + 16 + 12 * g:s + 28 + 12 * g])
                cps.update(range(a, b + 1))
    return cps


def fetch_fonts():
    """把清单里的字体下载到 视频/字体/。一个字体可以写几个下载地址，前面的连不上就试后面的。"""
    os.makedirs(FONTS, exist_ok=True)
    ok = True
    for r in font_list():
        p = os.path.join(FONTS, r['file'])
        if not os.path.isfile(p):
            for url in r['url'].split():
                print('下载 %s …' % url)
                try:
                    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
                    with urllib.request.urlopen(req, timeout=40) as resp, open(p + '.part', 'wb') as f:
                        shutil.copyfileobj(resp, f)
                    os.replace(p + '.part', p)
                    break
                except Exception as e:                  # noqa: BLE001
                    print('  这个地址下载失败：%s' % str(e)[:80])
                    if os.path.isfile(p + '.part'):
                        os.remove(p + '.part')
            else:
                print('  %s 没有下载下来。可以手工下载后放进 视频/字体/。' % r['file'])
                ok = False
                continue
        got = hashlib.sha256(open(p, 'rb').read()).hexdigest()
        if got != r['sha']:
            print('  %s 的校验值和清单不一样（%s…）。它可能是另一个版本，或者是同一套字形的另一个发行名，'
                  '渲染出来的字形可能有细微差别。' % (r['file'], got[:16]))
        else:
            print('  %s 已就绪（%s，%s）。' % (r['file'], r['use'], r['license']))
    return ok


def check_fonts(chars):
    """屏幕上的每个字，字体里要有。返回缺的字；字体还没下载时返回 None。"""
    files = [os.path.join(FONTS, r['file']) for r in font_list()]
    files = [p for p in files if os.path.isfile(p)]
    if len(files) < len(font_list()) or not files:
        return None
    have = set()
    for p in files:
        have |= font_cmap(p)
    return sorted(c for c in chars if ord(c) not in have)


# ───────────────────────── 写输出 ─────────────────────────

def ts(sec, sep=','):
    ms = int(round(sec * 1000))
    return '%02d:%02d:%02d%s%03d' % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, sep, ms % 1000)


def describe(o):
    a = ' '.join(o['a'])
    op = o['op']
    return {
        '清': '清屏', '拆': '拆字「%s」' % a.replace(' 全', '，连着演完'), '拆.根': '拆出字根', '拆.码': '标出每个字根的编码',
        '拆.取': '取码', '候': '候选窗：打 %s' % a, '键盘': '键盘图', '亮': '点亮 %s 键' % a.upper(), '歌': '分区歌',
        '笔': '笔画图「%s」' % (o['a'][0] if o['a'] else ''), '图集': '拆分图：%s' % a, '词': '词组「%s」的取码' % a,
        '主根句': '%s 键的主根句' % a.upper(), '副根句': '%s 键的副根' % a.upper(), '根卡': '字根卡：%s' % a,
        '标题': '标题：%s' % a, '点': '要点：%s' % a, '字': '文字：%s' % a, '框': '提示框：%s' % a,
        '数': '大数字 %s' % a, '条': '条形：%s' % a, '表头': '表格：%s' % a, '行': '表格加一行：%s' % a,
    }.get(op, '')


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)


def write_outputs(lessons, data):
    write(os.path.join(OUT, '数据.js'), '// 由 工具/build_video.py 生成，不要手改。\nwindow.XUMA_VDATA = '
          + json.dumps(data, ensure_ascii=False, separators=(',', ':')) + ';\n')
    index = []
    for L in lessons:
        cues = []
        for cue in L['cues']:
            sec = cue['sec']
            if sec.startswith('（') and sec.endswith('）'):
                sec = ''                                  # 括号里的节标题只给人看，不上屏
            cues.append({'sec': sec, 't0': cue['t0'], 'dur': cue['dur'], 'pause': cue['pause'], 'say': cue['say'], 'cap': cue['cap'],
                         'ops': [dict(op=o['op'], a=o['a'], k=o['k'], **({'at': o['at']} if 'at' in o else {})) for o in cue['ops']
                                 if o['op'] not in ('核', '停')]})
        js = {'id': L['id'], 'title': L['title'], 'total': L['total'], 'cues': cues}
        write(os.path.join(OUT, '第%s课.js' % L['id']), '// 由 工具/build_video.py 生成，不要手改。\nwindow.XUMA_VIDEO = window.XUMA_VIDEO || {};\n'
              'window.XUMA_VIDEO[%s] = %s;\n' % (json.dumps(L['id']), json.dumps(js, ensure_ascii=False, separators=(',', ':'))))
        index.append({'id': L['id'], 'title': L['title'], 'total': L['total'], 'cues': len(cues)})
        # 字幕
        srt, n = [], 0
        for cue in L['cues']:
            for c in cue['cap']:
                n += 1
                srt.append('%d\n%s --> %s\n%s\n' % (n, ts(c['t0']), ts(c['t1']), c['text']))
        write(os.path.join(OUT, '第%s课.srt' % L['id']), '\n'.join(srt))
        # 录音稿
        md = ['# 第 %s 课　%s　录音稿\n\n' % (L['id'], L['title']),
              '> 由 `工具/build_video.py` 从 `视频/脚本/第%s课.md` 生成，不要手改；要改旁白去改脚本。\n\n' % L['id'],
              '全长 %s，%d 句。语速按每秒 %.1f 个字估算%s。\n\n' % (
                  ts(L['total'], '.')[3:-2], len(L['cues']), RATE,
                  '；标了「实」的句子用的是对轴得到的实际时长' if L['has_timing'] else ''),
              '- **起**：这一句从什么时候开始念。**念**：念这一句的时间。**留**：念完以后的留白，给观众看画面的时间，不要抢。\n'
              '- 字母一个一个念，不要连读成单词。`CBz` 念作「C、B、z」。\n\n']
        sec = None
        for i, cue in enumerate(L['cues'], 1):
            if cue['sec'] != sec:
                sec = cue['sec']
                md.append('\n## %s\n\n| 句 | 起 | 念 | 留 | 旁白 | 画面 |\n|--:|:--|--:|--:|:--|:--|\n' % sec)
            pic = '；'.join(x for x in (describe(o) for o in cue['ops']) if x)
            md.append('| %d | %s | %.1f%s | %s | %s | %s |\n' % (
                i, ts(cue['t0'], '.')[3:-2], cue['speech'], ' 实' if cue['timed'] else '', ('%.1f' % cue['pause']) if cue['pause'] else '',
                cue['say'].replace('|', '｜') or '（无声）', pic.replace('|', '｜')))
        write(os.path.join(OUT, '第%s课-录音稿.md' % L['id']), ''.join(md))
    write(os.path.join(OUT, '目录.js'), '// 由 工具/build_video.py 生成，不要手改。\nwindow.XUMA_VINDEX = '
          + json.dumps(index, ensure_ascii=False) + ';\n')


# ───────────────────────── 和教程课文同步 ─────────────────────────

def sync_report(lessons, mark=False):
    """教程课文在上次同步以后改过没有。mark=True 时把现在的课文记成已同步。"""
    changed = []
    for L in lessons:
        for rel in L['lessons']:
            src = os.path.join(ROOT, rel.replace('/', os.sep))
            snap = os.path.join(SYNC, rel.replace('/', '__') + '.txt')      # 加 .txt：免得被当成文档去查链接
            if not os.path.isfile(src):
                changed.append((L['id'], rel, '找不到这个教程文件'))
                continue
            cur = open(src, encoding='utf-8').read()
            if mark or not os.path.isfile(snap):
                write(snap, cur)
                continue
            old = open(snap, encoding='utf-8').read()
            if old != cur:
                diff = list(difflib.unified_diff(old.split('\n'), cur.split('\n'), '上次同步时', '现在', lineterm='', n=1))
                write(os.path.join(OUT, '教程改动-第%s课.diff' % L['id']), '\n'.join(diff) + '\n')
                changed.append((L['id'], rel, diff))
    return changed


# ───────────────────────── 渲染 ─────────────────────────

class WebSocket:
    """够用的 WebSocket 客户端：只和本机浏览器的调试端口说话。"""

    def __init__(self, url):
        u = urllib.parse.urlparse(url)
        self.s = socket.create_connection((u.hostname, u.port), timeout=120)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall(('GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                        'Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n' % (u.path, u.hostname, u.port, key)).encode())
        buf = b''
        while b'\r\n\r\n' not in buf:
            chunk = self.s.recv(4096)
            if not chunk:
                raise IOError('浏览器的调试端口没有应答')
            buf += chunk
        if b' 101 ' not in buf.split(b'\r\n', 1)[0]:
            raise IOError('浏览器的调试端口拒绝了连接')
        self.buf = buf.split(b'\r\n\r\n', 1)[1]

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.s.recv(1 << 20)
            if not chunk:
                raise IOError('和浏览器的连接断了')
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, text):
        data = text.encode('utf-8')
        mask = os.urandom(4)
        head = b'\x81'
        n = len(data)
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack('>H', n)
        else:
            head += bytes([0x80 | 127]) + struct.pack('>Q', n)
        self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        msg = b''
        while True:
            b0, b1 = self._read(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack('>H', self._read(2))[0]
            elif n == 127:
                n = struct.unpack('>Q', self._read(8))[0]
            mask = self._read(4) if b1 & 0x80 else None
            data = self._read(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            op = b0 & 0x0F
            if op == 0x9:                                    # ping
                self.s.sendall(b'\x8a\x80' + os.urandom(4))
                continue
            if op == 0x8:
                raise IOError('浏览器关闭了连接')
            if op in (0x0, 0x1, 0x2):
                msg += data
                if b0 & 0x80:
                    return msg.decode('utf-8')


class Browser:
    def __init__(self):
        exe = find_browser()
        self.tmp = tempfile.mkdtemp(prefix='xuma-render-')
        args = [exe, '--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + self.tmp, '--no-first-run',
                '--no-default-browser-check', '--hide-scrollbars', '--mute-audio', '--allow-file-access-from-files',
                '--window-size=1920,1080', '--force-device-scale-factor=1', '--disable-gpu', 'about:blank']
        if sys.platform.startswith('linux'):
            args.insert(1, '--no-sandbox')
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port_file = os.path.join(self.tmp, 'DevToolsActivePort')
        for _ in range(150):
            if os.path.isfile(port_file) and open(port_file).read().strip():
                break
            time.sleep(0.1)
        else:
            self.close()
            raise SystemExit('浏览器没有启动起来：%s' % exe)
        port = int(open(port_file).read().split('\n')[0])
        for _ in range(50):
            try:
                targets = json.loads(urllib.request.urlopen('http://127.0.0.1:%d/json' % port, timeout=5).read().decode())
                pages = [t for t in targets if t.get('type') == 'page']
                if pages:
                    break
            except Exception:                              # noqa: BLE001
                pass
            time.sleep(0.1)
        else:
            self.close()
            raise SystemExit('连不上浏览器的调试端口。')
        self.ws = WebSocket(pages[0]['webSocketDebuggerUrl'])
        self.n = 0
        self.call('Emulation.setDeviceMetricsOverride', width=1920, height=1080, deviceScaleFactor=1, mobile=False)
        self.call('Page.enable')

    def call(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps({'id': self.n, 'method': method, 'params': params}))
        while True:
            r = json.loads(self.ws.recv())
            if r.get('id') == self.n:
                if 'error' in r:
                    raise IOError('%s：%s' % (method, r['error'].get('message')))
                return r.get('result', {})

    def js(self, expr, wait=False):
        r = self.call('Runtime.evaluate', expression=expr, returnByValue=True, awaitPromise=wait)
        if 'exceptionDetails' in r:
            raise IOError('页面里的脚本出错：%s' % r['exceptionDetails'].get('text'))
        return r.get('result', {}).get('value')

    def close(self):
        try:
            self.proc.terminate()
            self.proc.wait(timeout=10)
        except Exception:                                  # noqa: BLE001
            try:
                self.proc.kill()
            except Exception:                              # noqa: BLE001
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)


def find_browser():
    cands = [os.environ.get('XUMA_BROWSER')]
    pf = [os.environ.get(k) for k in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA')]
    for base in pf:
        if base:
            cands += [os.path.join(base, 'Google', 'Chrome', 'Application', 'chrome.exe'),
                      os.path.join(base, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
                      os.path.join(base, 'Microsoft', 'Edge Dev', 'Application', 'msedge.exe'),
                      os.path.join(base, 'Microsoft', 'Edge Beta', 'Application', 'msedge.exe'),
                      os.path.join(base, 'Chromium', 'Application', 'chrome.exe')]
    cands += ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
              '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge']
    cands += [shutil.which(n) for n in ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', 'chrome', 'msedge', 'thorium')]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    raise SystemExit('找不到 Chromium 内核的浏览器。请把 Chrome、Edge 或 Thorium 的可执行文件路径写进环境变量 XUMA_BROWSER。')


def find_ffmpeg():
    c = os.environ.get('XUMA_FFMPEG') or shutil.which('ffmpeg')
    if c and os.path.isfile(c):
        return c
    raise SystemExit('找不到 ffmpeg。请安装它，或者把它的路径写进环境变量 XUMA_FFMPEG。')


def render(L, burn_sub=False, fps=FPS, limit=None):
    """把一课渲染成 mp4。只有画面在动的时间段逐帧截图，静止的时间段复用上一帧。"""
    ffmpeg = find_ffmpeg()
    out = os.path.join(OUT, '第%s课.mp4' % L['id'])
    audio = None
    for ext in ('wav', 'flac', 'm4a', 'mp3', 'aac', 'ogg'):
        p = os.path.join(AUDIO, '第%s课.%s' % (L['id'], ext))
        if os.path.isfile(p):
            audio = p
            break
    br = Browser()
    try:
        url = 'file:///' + urllib.parse.quote(os.path.join(VDIR, '播放器.html').replace(os.sep, '/').lstrip('/'), safe='/:')
        url += '?%s=%s&rec=1&sub=%d' % (urllib.parse.quote('课'), L['id'], 1 if burn_sub else 0)
        br.call('Page.navigate', url=url)
        for _ in range(300):
            st = br.js('window.__error ? "ERR:" + window.__error : (window.__video ? "ok" : "")')
            if st:
                break
            time.sleep(0.1)
        if st != 'ok':
            raise SystemExit('第 %s 课：播放器没有准备好。%s' % (L['id'], st or ''))
        info = json.loads(br.js('JSON.stringify({total: __video.total, spans: __video.spans, fontOk: __video.fontOk})'))
        if not info['fontOk']:
            print('  注意：没有加载到 视频/字体/ 里的字体，这次用的是系统字体。先运行 python 工具/build_video.py --fonts。')
        total = min(info['total'], limit) if limit else info['total']
        nframes = int(round(total * fps))
        spans = info['spans']
        cmd = [ffmpeg, '-y', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', str(fps), '-c:v', 'mjpeg', '-i', '-']
        if audio:
            cmd += ['-i', audio, '-c:a', 'aac', '-b:a', '192k']
        cmd += ['-c:v', 'libx264', '-preset', 'medium', '-crf', '18', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', out]
        ff = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        last, shots, si, t_start = None, 0, 0, time.time()
        was_dyn = True
        for i in range(nframes):
            t = i / fps
            while si < len(spans) and spans[si][1] < t - 1.0 / fps:
                si += 1
            dyn = si < len(spans) and spans[si][0] - 1.0 / fps <= t <= spans[si][1] + 1.0 / fps
            if dyn or was_dyn or last is None:
                br.js('__video.seek(%.4f)' % t, wait=True)
                last = base64.b64decode(br.call('Page.captureScreenshot', format='jpeg', quality=94)['data'])
                shots += 1
            was_dyn = dyn
            ff.stdin.write(last)
            if i % (fps * 20) == 0 and i:
                print('  第 %s 课：%d%%' % (L['id'], 100 * i // nframes))
        ff.stdin.close()
        if ff.wait() != 0:
            raise SystemExit('ffmpeg 出错了。')
        print('  第 %s 课：%s，%d 帧里截了 %d 帧，用时 %.0f 秒%s。' % (
            L['id'], ts(total, '.')[3:-2], nframes, shots, time.time() - t_start, '，已合入配音 ' + os.path.basename(audio) if audio else ''))
    finally:
        br.close()
    return out


# ───────────────────────── 主流程 ─────────────────────────

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--rime-dir')
    ap.add_argument('--fonts', action='store_true', help='下载并核对字体')
    ap.add_argument('--render', nargs='*', metavar='课', help='渲染成视频；不写课号就是全部')
    ap.add_argument('--burn-sub', action='store_true', help='渲染时把字幕烧进画面（默认不烧，字幕另给 .srt）')
    ap.add_argument('--seconds', type=float, help='只渲染每一课开头的这么多秒（试渲染用）')
    ap.add_argument('--mark-synced', action='store_true', help='把教程课文现在的样子记成「脚本已经同步」')
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(errors='replace', line_buffering=True)
    except Exception:                                      # noqa: BLE001
        pass

    if args.fonts:
        fetch_fonts()

    files = sorted([f for f in os.listdir(SCRIPTS) if re.match(r'第\d+课\.md$', f)], key=lambda f: int(re.findall(r'\d+', f)[0]))
    if not files:
        sys.exit('视频/脚本/ 里没有「第N课.md」。')
    lessons = [parse_script(os.path.join(SCRIPTS, f)) for f in files]
    D = Data(args.rime_dir)
    errs, data = lint_and_collect(lessons, D)
    if errs:
        print('脚本里有 %d 处问题：' % len(errs))
        for e in errs:
            print('  ' + e)
        sys.exit(1)
    for L in lessons:
        schedule(L, D)
    missing = check_fonts(screen_text(lessons, data))
    if missing:
        print('屏幕上要显示、但字体里没有的字（%d 个）：%s' % (len(missing), ' '.join(missing)))
        print('把它们换成别的写法，或者在 工具/笔画分组.tsv 里给它配一个图例字。')
        sys.exit(1)
    write_outputs(lessons, data)

    tot = sum(L['total'] for L in lessons)
    ncue = sum(len(L['cues']) for L in lessons)
    nchar = sum(len(re.findall(r'[\u3400-\u9fff]', c['say'])) for L in lessons for c in L['cues'])
    print('编译了 %d 课：共 %d 句、旁白 %d 字、全长 %d 分 %d 秒。核对全部通过%s。' % (
        len(lessons), ncue, nchar, tot // 60, tot % 60, '' if missing is not None else '（字体还没下载，没有查字体里缺不缺字）'))
    for L in lessons:
        note = ''
        if L['has_timing']:
            note = '　按配音的时长排' + ('，其中 %d 句旁白改过，要重录' % len(L['stale']) if L['stale'] else '')
        print('  第 %s 课　%s　%d 句　%s%s' % (L['id'], L['title'], len(L['cues']), ts(L['total'], '.')[3:-4], note))
        for i in L['stale'][:8]:
            print('      要重录：第 %d 句　%s' % (i + 1, L['cues'][i]['say'][:40]))

    changed = sync_report(lessons, mark=args.mark_synced)
    if args.mark_synced:
        print('已把教程课文现在的样子记成同步。')
    for lid, rel, diff in changed:
        if isinstance(diff, str):
            print('第 %s 课：%s（%s）' % (lid, diff, rel))
            continue
        body = [d for d in diff if d[:1] in '+-' and not d.startswith(('+++', '---'))]
        print('第 %s 课对应的 %s 在上次同步以后改过（%d 行）。请对照下面的改动检查 视频/脚本/第%s课.md，'
              '改完后运行 python 工具/build_video.py --mark-synced。完整的改动在 视频/输出/教程改动-第%s课.diff。' % (lid, rel, len(body), lid, lid))
        for d in body[:12]:
            print('    ' + d[:110])
        if len(body) > 12:
            print('    ……')

    if args.render is not None:
        want = set(args.render) or set(L['id'] for L in lessons)
        for L in lessons:
            if L['id'] in want:
                render(L, burn_sub=args.burn_sub, limit=args.seconds)


if __name__ == '__main__':
    main()
