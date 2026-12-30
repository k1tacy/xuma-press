"""教案版四码重码让位；生成 Lua 数据，也供教程工具推算候选。"""

import re
from collections import Counter, defaultdict
from pathlib import Path


MAP_FILE = Path(__file__).resolve().parents[1] / 'Rime' / 'lua' / 'xuma_press_collisions.lua'
ROW = re.compile(r"    ([a-z]{4}) = \{'(.)', '(.)'\},")


def candidates(entries, charset):
    """上游默认的常用字部分，只算固定词库的精确候选。"""
    out = defaultdict(list)
    for _, text, code in entries:
        if (not charset or all(ch in charset for ch in text)) and text not in out[code]:
            out[code].append(text)
    return out


def derive(cands, full_codes, freq):
    """只在最高频字已有前三码首选、次字原本无首选时让位。"""
    first = defaultdict(set)
    for code, chars in cands.items():
        if chars:
            first[chars[0]].add(code)
    rules = {}
    counts = Counter()
    for code, chars in sorted(cands.items()):
        if not re.fullmatch(r'[a-z]{4}', code):
            continue
        group = sorted((ch for ch in chars if full_codes.get(ch) == code),
                       key=lambda ch: (-freq.get(ch, 0), ch))
        if len(group) < 2:
            continue
        high, other = group[:2]
        counts['groups'] += 1
        if freq.get(high, 0) == freq.get(other, 0) or chars[0] != high:
            counts['not_first'] += 1
        elif any(len(c) < 3 for c in first[high]):
            counts['already_shorter'] += 1
        elif first[other]:
            counts['other_has_first'] += 1
        elif code[:3] not in first[high]:
            counts['prefix_occupied' if cands.get(code[:3]) else 'prefix_empty'] += 1
        else:
            rules[code] = (high, other)
    return rules, counts


def read_rules(path=MAP_FILE):
    rules = {}
    lines = path.read_text(encoding='utf-8').splitlines()
    if len(lines) < 3 or not lines[0].startswith('--') or lines[1] != 'return {' or lines[-1] != '}':
        raise ValueError('四码让位表格式有误：%s' % path)
    for number, line in enumerate(lines[2:-1], 3):
        item = ROW.fullmatch(line)
        if not item or item[1] in rules or item[2] == item[3]:
            raise ValueError('四码让位表第 %d 行格式有误或重复：%s' % (number, line))
        code, high, other = item.groups()
        rules[code] = (high, other)
    return rules


def write_rules(rules):
    lines = ['-- 由 python 工具/build_data.py --refresh-collisions 生成，不要手改。', 'return {']
    lines.extend("    %s = {'%s', '%s'}," % (code, high, other)
                 for code, (high, other) in sorted(rules.items()))
    with MAP_FILE.open('w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(lines + ['}', '']))


def apply(cands, rules):
    for code, (high, other) in rules.items():
        chars = cands.get(code, [])
        if chars and chars[0] == high and other in chars:
            chars.insert(0, chars.pop(chars.index(other)))
